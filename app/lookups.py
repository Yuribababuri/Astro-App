"""Lookups against free, open astronomy services.

Every function returns plain JSON-friendly dicts so the web layer stays thin.
Network errors are raised as LookupFailed with a readable message.
"""
from __future__ import annotations

import math

import httpx
import numpy as np
import astropy.units as u
from astropy.coordinates import SkyCoord

TIMEOUT = 30.0
USER_AGENT = "astro-research-assistant/0.1"


class LookupFailed(RuntimeError):
    pass


def _table_rows(table, limit: int = 200) -> list[dict]:
    rows = []
    if table is None:
        return rows
    for row in table[:limit]:
        rec = {}
        for name in table.colnames:
            v = row[name]
            if np.ma.is_masked(v):
                v = None
            elif isinstance(v, bytes):
                v = v.decode(errors="replace")
            elif isinstance(v, np.generic):
                v = v.item()
            if isinstance(v, float) and not math.isfinite(v):
                v = None
            if not isinstance(v, (str, int, float, bool, type(None))):
                v = str(v)
            rec[name] = v
        rows.append(rec)
    return rows


def parse_coord(ra: str, dec: str) -> SkyCoord:
    """Accept decimal degrees or sexagesimal (hms / dms) strings."""
    try:
        return SkyCoord(float(ra) * u.deg, float(dec) * u.deg)
    except ValueError:
        return SkyCoord(ra, dec, unit=(u.hourangle, u.deg))


# ---------------------------------------------------------------- SIMBAD (CDS)

def simbad_object(name: str) -> dict:
    from astroquery.simbad import Simbad

    try:
        s = Simbad()
        s.add_votable_fields("otype", "V", "rvz_redshift", "sp")  # may contact SIMBAD
        t = s.query_object(name)
    except Exception as exc:  # astroquery raises many types
        raise LookupFailed(f"SIMBAD query failed: {exc}") from exc
    return {"source": "SIMBAD", "query": name, "rows": _table_rows(t)}


def simbad_cone(coord: SkyCoord, radius_arcsec: float) -> dict:
    from astroquery.simbad import Simbad

    try:
        s = Simbad()
        s.add_votable_fields("otype", "V")
        t = s.query_region(coord, radius=radius_arcsec * u.arcsec)
    except Exception as exc:
        raise LookupFailed(f"SIMBAD cone search failed: {exc}") from exc
    rows = _table_rows(t)
    for r in rows:
        try:
            sep = coord.separation(SkyCoord(float(r["ra"]) * u.deg, float(r["dec"]) * u.deg))
            r["sep_arcsec"] = round(float(sep.arcsec), 2)
        except (KeyError, TypeError, ValueError):
            pass
    rows.sort(key=lambda r: r.get("sep_arcsec", 1e9))
    return {"source": "SIMBAD", "radius_arcsec": radius_arcsec, "rows": rows}


# ---------------------------------------------------------------- MAST (STScI)

def mast_observations(coord: SkyCoord, radius_arcsec: float, limit: int = 200) -> dict:
    """Archive observations (HST, JWST, TESS, Kepler, GALEX, ...) covering a position."""
    from astroquery.mast import Observations

    try:
        t = Observations.query_region(coord, radius=radius_arcsec * u.arcsec)
    except Exception as exc:
        raise LookupFailed(f"MAST query failed: {exc}") from exc
    keep = ["obs_collection", "instrument_name", "filters", "target_name", "t_min", "t_exptime",
            "dataproduct_type", "obs_id", "dataURL", "jpegURL", "s_ra", "s_dec"]
    if t is not None and len(t):
        t = t[[c for c in keep if c in t.colnames]]
    return {"source": "MAST", "radius_arcsec": radius_arcsec, "rows": _table_rows(t, limit)}


# ------------------------------------------------- NASA Exoplanet Archive (TAP)

def exoplanets_near(coord: SkyCoord, radius_arcsec: float) -> dict:
    r_deg = radius_arcsec / 3600.0
    adql = (
        "select pl_name,hostname,discoverymethod,disc_year,pl_orbper,pl_rade,ra,dec,sy_vmag "
        "from pscomppars where contains(point('icrs',ra,dec),"
        f"circle('icrs',{coord.ra.deg:.6f},{coord.dec.deg:.6f},{r_deg:.6f}))=1"
    )
    try:
        resp = httpx.get(
            "https://exoplanetarchive.ipac.caltech.edu/TAP/sync",
            params={"query": adql, "format": "json"},
            timeout=TIMEOUT, headers={"User-Agent": USER_AGENT},
        )
        resp.raise_for_status()
    except httpx.HTTPError as exc:
        raise LookupFailed(f"NASA Exoplanet Archive query failed: {exc}") from exc
    return {"source": "NASA Exoplanet Archive", "radius_arcsec": radius_arcsec, "rows": resp.json()}


# --------------------------------------------- JPL Small-Body Database (SBDB)

def jpl_small_body(designation: str) -> dict:
    """Orbit and physical data for an asteroid or comet (e.g. 'Ceres', '2024 YR4')."""
    try:
        resp = httpx.get(
            "https://ssd-api.jpl.nasa.gov/sbdb.api",
            params={"sstr": designation, "phys-par": "1"},
            timeout=TIMEOUT, headers={"User-Agent": USER_AGENT},
        )
    except httpx.HTTPError as exc:
        raise LookupFailed(f"JPL SBDB query failed: {exc}") from exc
    data = resp.json()
    if resp.status_code >= 400 or "object" not in data:
        msg = data.get("message") or data.get("list") or resp.text[:200]
        raise LookupFailed(f"JPL SBDB: {msg}")
    obj = data["object"]
    orbit = data.get("orbit", {})
    elements = {e["name"]: {"value": e.get("value"), "units": e.get("units"), "title": e.get("title")}
                for e in orbit.get("elements", [])}
    phys = {p["name"]: {"value": p.get("value"), "units": p.get("units"), "title": p.get("title")}
            for p in data.get("phys_par", [])}
    return {
        "source": "JPL SBDB",
        "object": {k: obj.get(k) for k in ("fullname", "des", "kind", "neo", "pha", "orbit_class")},
        "orbit": {"epoch": orbit.get("epoch"), "condition_code": orbit.get("condition_code"),
                  "n_obs_used": orbit.get("n_obs_used"), "elements": elements},
        "physical": phys,
    }


# ------------------------------------------------------------- ESA Gaia DR3

def gaia_cone(coord: SkyCoord, radius_arcsec: float, limit: int = 200) -> dict:
    """Gaia DR3 sources: astrometry, photometry and variability flag."""
    from astroquery.gaia import Gaia

    r_deg = radius_arcsec / 3600.0
    adql = (
        f"select top {int(limit)} source_id, ra, dec, parallax, pmra, pmdec, phot_g_mean_mag, bp_rp, "
        "phot_variable_flag, non_single_star, "
        f"distance(point({coord.ra.deg:.6f},{coord.dec.deg:.6f}), point(ra,dec))*3600 as sep_arcsec "
        "from gaiadr3.gaia_source where 1=contains(point(ra,dec),"
        f"circle({coord.ra.deg:.6f},{coord.dec.deg:.6f},{r_deg:.6f})) order by sep_arcsec"
    )
    try:
        t = Gaia.launch_job(adql).get_results()
    except Exception as exc:
        raise LookupFailed(f"ESA Gaia archive query failed: {exc}") from exc
    rows = _table_rows(t, limit)
    for r in rows:
        if isinstance(r.get("source_id"), int):
            r["source_id"] = str(r["source_id"])  # 64-bit ids lose precision in JavaScript
        if isinstance(r.get("sep_arcsec"), float):
            r["sep_arcsec"] = round(r["sep_arcsec"], 2)
    return {"source": "ESA Gaia DR3", "radius_arcsec": radius_arcsec, "rows": rows}


# ---------------------------------------------------------- CDS VizieR

def vizier_cone(coord: SkyCoord, radius_arcsec: float, catalog: str | None = None, limit: int = 50) -> dict:
    """Catalogue entries near a position, across VizieR or within one catalogue (e.g. 'II/246' 2MASS)."""
    from astroquery.vizier import Vizier

    try:
        v = Vizier(columns=["*", "+_r"], row_limit=limit)
        tables = v.query_region(coord, radius=radius_arcsec * u.arcsec, catalog=catalog)
    except Exception as exc:
        raise LookupFailed(f"VizieR query failed: {exc}") from exc
    out = []
    for name in tables.keys()[:25]:
        t = tables[name]
        out.append({"catalog": name, "title": t.meta.get("description", ""), "rows": _table_rows(t, limit)})
    return {"source": "CDS VizieR", "radius_arcsec": radius_arcsec, "catalogs": out,
            "rows": [{"catalog": c["catalog"], "title": c["title"], "matches": len(c["rows"])} for c in out]}
