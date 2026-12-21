"""What agencies are asking observers to help with right now.

Each feed is a published, machine-readable list of objects that need more
observations. Results link straight into the matching submission form.
"""
from __future__ import annotations

import httpx

from .lookups import TIMEOUT, USER_AGENT, LookupFailed


def _get(url: str, **params):
    try:
        r = httpx.get(url, params=params or None, timeout=TIMEOUT, headers={"User-Agent": USER_AGENT},
                      follow_redirects=True)
        r.raise_for_status()
        return r
    except httpx.HTTPError as exc:
        raise LookupFailed(f"Couldn't fetch {url}: {exc}") from exc


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


# ------------------------------------------------ NASA/JPL Scout (NEOCP objects)

def jpl_scout() -> dict:
    """Unconfirmed near-Earth object candidates on the MPC's NEO Confirmation Page,
    with JPL's assessment of how likely each is to be a NEO or an impactor."""
    data = _get("https://ssd-api.jpl.nasa.gov/scout.api").json()
    rows = []
    for d in data.get("data", []):
        rows.append({
            "designation": d.get("objectName"),
            "neo_score": _num(d.get("neoScore")),
            "pha_score": _num(d.get("phaScore")),
            "impact_rating": _num(d.get("rating")),
            "ra": d.get("ra"), "dec": d.get("dec"),
            "vmag": _num(d.get("Vmag")),
            "uncertainty_arcmin": _num(d.get("unc")),
            "n_obs": _num(d.get("nObs")),
            "arc_days": _num(d.get("arc")),
            "H": _num(d.get("H")),
            "updated": d.get("lastRun"),
        })
    # Most useful first: likely NEOs, then the ones a small telescope can reach.
    rows.sort(key=lambda r: (-(r["impact_rating"] or 0), -(r["neo_score"] or 0), r["vmag"] or 99))
    return {"source": "NASA/JPL Scout", "rows": rows}


def scout_ephemeris(tdes: str, hours: int = 24, step_min: int = 60, obs_code: str = "500") -> dict:
    """Predicted path of a NEOCP candidate, with JPL's 1-sigma position uncertainty."""
    from datetime import datetime, timedelta, timezone

    now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    stop = now + timedelta(hours=hours)
    data = _get("https://ssd-api.jpl.nasa.gov/scout.api", tdes=tdes,
                **{"eph-start": now.strftime("%Y-%m-%dT%H:%M:%S"), "eph-stop": stop.strftime("%Y-%m-%dT%H:%M:%S"),
                   "eph-step": f"{step_min}m", "obs-code": obs_code}).json()
    if "eph" not in data:
        raise LookupFailed(data.get("message") or f"No ephemeris for {tdes}")
    rows = []
    for e in data["eph"]:
        m = e.get("median", {})
        rows.append({"time": e.get("time"), "ra": _num(m.get("ra")), "dec": _num(m.get("dec")),
                     "rate_arcsec_min": _num(m.get("rate")), "pa": _num(m.get("pa")), "vmag": _num(m.get("vmag")),
                     "sigma_arcmin": _num(e.get("sigma-pos")), "elong": _num(m.get("elong")),
                     "elevation": _num(m.get("el")), "sky": e.get("sun-flag")})
    return {"source": "NASA/JPL Scout", "designation": tdes, "obs_code": obs_code, "rows": rows}


# ---------------------------------------------------- ESA NEOCC risk list

def esa_risk_list() -> dict:
    """Asteroids with a non-zero chance of hitting Earth, where new astrometry
    directly improves the risk assessment."""
    text = _get("https://neo.ssa.esa.int/PSDB-portlet/download", file="esa_risk_list").text
    lines = [l for l in text.splitlines() if l.strip()]
    updated = lines[0].strip() if lines else ""
    rows = []
    for line in lines[1:]:
        parts = [p.strip() for p in line.split("|")]
        if len(parts) < 8 or not any(ch.isdigit() for ch in parts[0]):
            continue  # header lines
        diam = parts[1].replace("*", "").strip()
        rows.append({
            "designation": parts[0],
            "diameter_m": _num(diam),
            "diameter_estimated": "*" in parts[1],
            "max_risk_date": parts[2],
            "impact_prob_max": _num(parts[3]),
            "palermo_max": _num(parts[4]),
            "torino": _num(parts[5]),
            "velocity_kms": _num(parts[6]),
            "years": parts[7] if len(parts) > 7 else "",
        })
    rows.sort(key=lambda r: -(r["palermo_max"] if r["palermo_max"] is not None else -99))
    return {"source": "ESA NEOCC", "updated": updated, "rows": rows}


# ----------------------------------------------------- Feed catalogue for UI

FEEDS = [
    {
        "id": "scout", "agency": "NASA / IAU MPC", "title": "Unconfirmed near-Earth object candidates",
        "why": "New objects on the Minor Planet Center's NEO Confirmation Page vanish if nobody re-observes them "
               "within a day or two. Follow-up positions confirm or rule them out.",
        "how": "Image the object near the listed position, measure it, and report with the MPC form using the "
               "temporary designation.",
        "submit": "mpc", "live": True,
        "links": [{"label": "MPC NEO Confirmation Page", "url": "https://minorplanetcenter.net/iau/NEO/toconfirm_tabular.html"},
                  {"label": "JPL Scout", "url": "https://cneos.jpl.nasa.gov/scout/"}],
    },
    {
        "id": "esa_risk", "agency": "ESA NEOCC", "title": "Asteroids on the impact-risk list",
        "why": "Every extra measurement of these asteroids shrinks the uncertainty in their orbit and usually removes "
               "the impact possibility.",
        "how": "When one is observable, report its astrometry to the MPC. ESA's priority list shows which ones need "
               "observations most urgently.",
        "submit": "mpc", "live": True,
        "links": [{"label": "ESA priority list", "url": "https://neo.ssa.esa.int/priority-list"},
                  {"label": "ESA risk list", "url": "https://neo.ssa.esa.int/risk-list"}],
    },
    {
        "id": "tns", "agency": "IAU TNS", "title": "Transients waiting for classification",
        "why": "Most newly reported supernova candidates never get a spectrum or follow-up light curve, so their type "
               "stays unknown.",
        "how": "Pick unclassified objects within reach of your telescope, add photometry or spectra, and report them "
               "with the TNS form.",
        "submit": "tns", "live": False,
        "links": [{"label": "TNS search", "url": "https://www.wis-tns.org/search"}],
    },
    {
        "id": "aavso", "agency": "AAVSO", "title": "Variable-star observing campaigns",
        "why": "Professional astronomers request coverage of specific stars to support space-telescope observations "
               "and new discoveries.",
        "how": "Follow the campaign's instructions and submit photometry with the AAVSO form.",
        "submit": "aavso", "live": False,
        "links": [{"label": "AAVSO Alert Notices", "url": "https://archive.aavso.org/alert-notice-archive"}],
    },
    {
        "id": "nasa_cs", "agency": "NASA", "title": "NASA citizen-science projects",
        "why": "NASA teams need people to search their data for brown dwarfs, planets, comets and more than "
               "algorithms can find.",
        "how": "Join a project; findings are reported through the project itself.",
        "submit": "general", "live": False,
        "links": [{"label": "NASA citizen science", "url": "https://science.nasa.gov/citizen-science/"}],
    },
]

LIVE = {"scout": jpl_scout, "esa_risk": esa_risk_list}
