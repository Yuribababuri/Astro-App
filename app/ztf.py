"""Public Zwicky Transient Facility (ZTF) images from NASA/IPAC IRSA.

ZTF scans the whole northern sky every two to three nights and often images
the same field several times a night, so a stack of its frames shows asteroids
and comets moving, and transients appearing. Public data releases lag real
time by a few months; recent nights need a ZTF partnership.
"""
from __future__ import annotations

import csv
import io

import httpx
from astropy.io import fits
from astropy.time import Time

from .lookups import TIMEOUT, USER_AGENT, LookupFailed

IBE = "https://irsa.ipac.caltech.edu/ibe"
COLUMNS = "field,ccdid,qid,filtercode,filefracday,obsjd,maglimit,seeing"


def epochs(ra: float, dec: float, limit: int = 200) -> list[dict]:
    """Science exposures covering a position, newest first."""
    try:
        r = httpx.get(f"{IBE}/search/ztf/products/sci",
                      params={"POS": f"{ra},{dec}", "ct": "csv", "COLUMNS": COLUMNS},
                      timeout=60, headers={"User-Agent": USER_AGENT})
        r.raise_for_status()
    except httpx.HTTPError as exc:
        raise LookupFailed(f"ZTF archive search failed: {exc}") from exc
    rows = list(csv.DictReader(io.StringIO(r.text)))
    out = []
    for row in rows:
        try:
            jd = float(row["obsjd"])
            out.append({
                "field": int(row["field"]), "ccdid": int(row["ccdid"]), "qid": int(row["qid"]),
                "filter": row["filtercode"], "filefracday": row["filefracday"], "obsjd": jd,
                "time": Time(jd, format="jd").utc.isot[:19] + "Z",
                "maglimit": float(row["maglimit"]) if row.get("maglimit") not in (None, "", "null") else None,
                "seeing": float(row["seeing"]) if row.get("seeing") not in (None, "", "null") else None,
            })
        except (KeyError, ValueError):
            continue
    out.sort(key=lambda e: -e["obsjd"])
    return out[:limit]


def image_url(e: dict) -> str:
    ffd = str(e["filefracday"])
    return (f"{IBE}/data/ztf/products/sci/{ffd[0:4]}/{ffd[4:8]}/{ffd[8:]}/"
            f"ztf_{ffd}_{e['field']:06d}_{e['filter']}_c{e['ccdid']:02d}_o_q{e['qid']}_sciimg.fits")


def cutout(e: dict, ra: float, dec: float, size_arcmin: float) -> bytes:
    """A FITS cutout around (ra, dec), with DATE-OBS set from the exposure time."""
    try:
        r = httpx.get(image_url(e), params={"center": f"{ra},{dec}", "size": f"{size_arcmin}arcmin",
                                            "gzip": "false"},
                      timeout=TIMEOUT, headers={"User-Agent": USER_AGENT}, follow_redirects=True)
        r.raise_for_status()
    except httpx.HTTPError as exc:
        raise LookupFailed(f"ZTF cutout failed: {exc}") from exc
    with fits.open(io.BytesIO(r.content)) as hdul:
        h = hdul[0].header
        h.setdefault("TELESCOP", "Palomar 48-inch (ZTF)")
        h.setdefault("INSTRUME", "ZTF")
        h["FILTER"] = h.get("FILTER", e["filter"])
        if "DATE-OBS" not in h:
            h["DATE-OBS"] = Time(e["obsjd"], format="jd").utc.isot
        buf = io.BytesIO()
        hdul.writeto(buf)
    return buf.getvalue()


def pick_sequence(eps: list[dict], count: int, same_night: bool) -> list[dict]:
    """Choose frames to blink: the latest night with the most frames in one
    filter (best for moving objects), or simply the most recent frames."""
    if not same_night:
        return eps[:count]
    nights: dict[tuple, list] = {}
    for e in eps:
        nights.setdefault((str(e["filefracday"])[:8], e["filter"]), []).append(e)
    best = max(nights.values(), key=lambda v: (min(len(v), count), v[0]["obsjd"]), default=[])
    return sorted(best, key=lambda e: e["obsjd"])[:count]
