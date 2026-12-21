"""Live survey alerts through the ALeRCE broker (ZTF and Vera C. Rubin/LSST).

Survey telescopes publish an alert for every new detection within minutes of
the image being taken. ALeRCE collects them and serves the detections and
small image stamps (science, reference and difference) for free. This is the
fastest public view of what changed or moved in the sky.
"""
from __future__ import annotations

import gzip
import io
import math

import httpx
import numpy as np
from astropy.io import fits

from .lookups import TIMEOUT, USER_AGENT, LookupFailed

SURVEYS = {"ztf": "ZTF", "lsst": "Rubin (LSST)"}

# Endpoints as used by ALeRCE's own Python client (alerce 2.x default_config.json).
ZTF_API = "https://api.alerce.online/ztf/v1"
ZTF_STAMP = "https://avro.alerce.online/get_stamp"
MS_API = "https://api-lsst.alerce.online"
MS_STAMP = "https://api-lsst.alerce.online/stamps_api/stamp"
STAMP_TYPES = {"science": "cutoutScience", "template": "cutoutTemplate", "difference": "cutoutDifference"}


def _get(url: str, params: dict | None = None) -> httpx.Response:
    try:
        r = httpx.get(url, params=params, timeout=TIMEOUT, headers={"User-Agent": USER_AGENT},
                      follow_redirects=True)
    except httpx.HTTPError as exc:
        raise LookupFailed(f"ALeRCE request failed: {exc}") from exc
    if r.status_code >= 400:
        raise LookupFailed(f"ALeRCE answered {r.status_code}: {r.text[:200]}")
    return r


def _clean(v):
    if isinstance(v, float) and not math.isfinite(v):
        return None
    return v


def _rows(res) -> list[dict]:
    if isinstance(res, dict):
        res = res.get("items") or res.get("detections") or res.get("data") or []
    return [{k: _clean(v) for k, v in r.items()} for r in (res or []) if isinstance(r, dict)]


def _check(survey: str) -> str:
    if survey not in SURVEYS:
        raise LookupFailed(f"Unknown survey '{survey}'")
    return survey


def objects_near(ra: float, dec: float, radius_arcsec: float, survey: str = "ztf", limit: int = 50) -> dict:
    """Alert objects near a position, most recently detected first."""
    _check(survey)
    params = {"ra": ra, "dec": dec, "radius": radius_arcsec, "page_size": limit,
              "order_by": "lastmjd", "order_mode": "DESC"}
    if survey == "ztf":
        res = _get(f"{ZTF_API}/objects", params).json()
    else:
        res = _get(f"{MS_API}/object_api/list_objects", {"survey": survey, **params}).json()
    rows = []
    for r in _rows(res):
        rows.append({
            "oid": str(r.get("oid")),
            "first_mjd": r.get("firstmjd"), "last_mjd": r.get("lastmjd"),
            "detections": r.get("ndet", r.get("n_det")),
            "class": r.get("class") or r.get("class_name"),
            "probability": r.get("probability"),
            "ra": r.get("meanra", r.get("ra")), "dec": r.get("meandec", r.get("dec")),
        })
    return {"source": f"ALeRCE · {SURVEYS[survey]}", "survey": survey, "rows": rows}


def detections(oid: str, survey: str = "ztf") -> dict:
    _check(survey)
    if survey == "ztf":
        res = _get(f"{ZTF_API}/objects/{oid}/detections").json()
    else:
        res = _get(f"{MS_API}/lightcurve_api/detections", {"survey_id": survey, "oid": oid}).json()
    rows = []
    for d in _rows(res):
        det_id = d.get("candid", d.get("measurement_id"))
        if det_id is None:
            continue
        band = d.get("fid", d.get("band"))
        band = {1: "g", 2: "r", 3: "i"}.get(band, band)
        rows.append({
            "id": str(det_id), "mjd": d.get("mjd"), "band": band,
            "mag": d.get("magpsf", d.get("mag")), "mag_err": d.get("sigmapsf", d.get("e_mag")),
            "ra": d.get("ra"), "dec": d.get("dec"), "has_stamp": d.get("has_stamp", True),
            "known_asteroid": d.get("ssnamenr") if d.get("ssnamenr") not in (None, "null", "") else None,
        })
    rows.sort(key=lambda r: r["mjd"] or 0)
    return {"oid": oid, "survey": survey, "rows": rows}


def _ungzip(data: bytes) -> bytes:
    # ZTF stamps can arrive gzipped twice; LSST once.
    for _ in range(2):
        if data[:2] == b"\x1f\x8b":
            data = gzip.decompress(data)
    return data


def _stamp_fits(oid: str, det_id: str, survey: str, kind: str) -> np.ndarray:
    if survey == "ztf":
        r = _get(ZTF_STAMP, {"oid": oid, "candid": det_id, "type": kind, "format": "fits"})
    else:
        r = _get(MS_STAMP, {"oid": oid, "measurement_id": det_id, "stamp_type": STAMP_TYPES[kind],
                            "file_format": "fits", "survey_id": survey})
    with fits.open(io.BytesIO(_ungzip(r.content)), ignore_missing_simple=True) as hdul:
        for hdu in hdul:
            if hdu.data is not None and getattr(hdu.data, "ndim", 0) >= 2:
                return np.asarray(hdu.data, dtype=np.float32)
    raise LookupFailed("Stamp has no image data")


def stamps_png(oid: str, det_id: str, survey: str = "ztf") -> dict[str, bytes]:
    """Science, reference and difference stamps as PNGs."""
    from .blink import _render

    _check(survey)
    return {kind: _render(_stamp_fits(oid, det_id, survey, kind), "linear" if kind == "difference" else "asinh")
            for kind in ("science", "template", "difference")}
