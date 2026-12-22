"""Blink comparator: align FITS frames on the sky and play them in turn.

Frames are resampled onto the first frame's pixel grid through their WCS, so
fixed stars stay still and anything that moves or changes brightness jumps
out. A difference mode subtracts the median of all frames, which leaves mostly
moving objects and variables.
"""
from __future__ import annotations

import io
import secrets
import warnings
from datetime import timedelta

import numpy as np
from astropy.io import fits
from astropy.time import Time
from astropy.visualization import ZScaleInterval
from astropy.wcs import WCS, FITSFixedWarning
from PIL import Image

from .fits_tools import STRETCHES, AsinhStretch, _image_2d, open_fits

MAX_SIZE = 1000
_SESSIONS: dict[str, dict] = {}
_MAX_SESSIONS = 6


class BlinkError(ValueError):
    pass


def _first_image(raw: bytes):
    with open_fits(raw) as hdul:
        for hdu in hdul:
            img = _image_2d(hdu)
            if img is not None:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", FITSFixedWarning)
                    w = WCS(hdu.header, naxis=2)
                return img, (w if w.has_celestial else None), hdu.header.copy()
    raise BlinkError("No image data in this file")


def frame_time(header) -> str | None:
    """Mid-exposure UTC time from common header keywords."""
    t = None
    for key, fmt in (("DATE-OBS", "isot"), ("MJD-OBS", "mjd"), ("OBSMJD", "mjd"), ("JD", "jd")):
        if key in header:
            try:
                v = header[key]
                if fmt == "isot" and isinstance(v, str) and "T" not in v and "TIME-OBS" in header:
                    v = f"{v}T{header['TIME-OBS']}"
                t = Time(v, format=fmt if fmt != "isot" else None, scale="utc")
                break
            except Exception:
                continue
    if t is None:
        return None
    exp = header.get("EXPTIME") or header.get("EXPOSURE")
    if key == "DATE-OBS" and isinstance(exp, (int, float)):
        t = t + timedelta(seconds=float(exp) / 2)  # DATE-OBS is normally the start
    return t.utc.isot[:23] + "Z"


def _render(arr: np.ndarray, stretch: str, limits=None) -> bytes:
    finite = np.isfinite(arr)
    fill = float(np.nanmedian(arr)) if finite.any() else 0.0
    a = np.where(finite, arr, fill)
    vmin, vmax = limits or ZScaleInterval().get_limits(a)
    if vmax <= vmin:
        vmax = vmin + 1.0
    s = np.clip((a - vmin) / (vmax - vmin), 0, 1)
    s = STRETCHES.get(stretch, AsinhStretch)()(s, clip=True)
    pix = (s * 255).astype(np.uint8)
    pix[~finite] = 0
    buf = io.BytesIO()
    Image.fromarray(np.ascontiguousarray(np.flipud(pix))).save(buf, format="PNG")
    return buf.getvalue()


# Public survey images belong to the survey's own observatory. Positions
# measured on them can't be reported to the MPC under someone else's code.
SURVEYS = {"ZTF": ("Zwicky Transient Facility", "I41"), "PS1": ("Pan-STARRS", "F51"), "LSST": ("Rubin Observatory", "X05"),
           "RUBIN": ("Rubin Observatory", "X05"), "ATLAS": ("ATLAS", "T05"), "CATALINA": ("Catalina Sky Survey", "G96")}


def survey_of(header, name: str = "") -> dict | None:
    text = " ".join(str(header.get(k, "")) for k in ("TELESCOP", "INSTRUME", "ORIGIN", "SURVEY")).upper() + " " + name.upper()
    for key, (label, code) in SURVEYS.items():
        if key in text:
            return {"name": label, "code": code}
    return None


def build(frames: list[tuple[str, str, bytes]], stretch: str = "asinh") -> dict:
    """frames: (id, name, raw FITS bytes). Returns a session description."""
    if len(frames) < 2:
        raise BlinkError("Pick at least two frames")
    loaded = []
    for fid, name, raw in frames:
        img, w, header = _first_image(raw)
        loaded.append({"id": fid, "name": name, "img": img, "wcs": w, "time": frame_time(header),
                       "survey": survey_of(header, name)})
    # Oldest first, so playback runs forward in time.
    loaded.sort(key=lambda f: f["time"] or "9999")
    ref = loaded[0]
    if ref["wcs"] is None:
        raise BlinkError(f"{ref['name']} has no sky calibration (WCS), so frames can't be aligned")
    ny, nx = ref["img"].shape
    step = max(1, int(np.ceil(max(ny, nx) / MAX_SIZE)))
    ys, xs = np.mgrid[0:ny:step, 0:nx:step]
    sky = ref["wcs"].pixel_to_world(xs.ravel(), ys.ravel())

    aligned, skipped = [], []
    for f in loaded:
        if f is ref:
            a = ref["img"][::step, ::step]
        elif f["wcs"] is None:
            skipped.append(f"{f['name']} (no WCS)")
            continue
        else:
            px, py = f["wcs"].world_to_pixel(sky)
            px = np.rint(px).astype(np.int64)
            py = np.rint(py).astype(np.int64)
            fy, fx = f["img"].shape
            ok = (px >= 0) & (px < fx) & (py >= 0) & (py < fy)
            a = np.full(px.shape, np.nan, dtype=np.float32)
            a[ok] = f["img"][py[ok], px[ok]]
            a = a.reshape(xs.shape)
            if ok.mean() < 0.05:
                skipped.append(f"{f['name']} (doesn't overlap the first frame)")
                continue
        # Put every frame on the same background and noise level so blinking
        # shows real changes, not exposure differences.
        med = np.nanmedian(a)
        mad = np.nanmedian(np.abs(a - med)) * 1.4826 or 1.0
        aligned.append({**f, "norm": (a - med) / mad})
    if len(aligned) < 2:
        raise BlinkError("Fewer than two frames could be aligned: " + "; ".join(skipped))

    stack = np.stack([f["norm"] for f in aligned])
    median = np.nanmedian(stack, axis=0)
    lim = ZScaleInterval().get_limits(np.nan_to_num(aligned[0]["norm"]))
    pngs = [_render(f["norm"], stretch, lim) for f in aligned]
    diffs = [_render(f["norm"] - median, "linear", (-4.0, 8.0)) for f in aligned]

    token = secrets.token_hex(8)
    if len(_SESSIONS) >= _MAX_SESSIONS:
        _SESSIONS.pop(next(iter(_SESSIONS)))
    _SESSIONS[token] = {"pngs": pngs, "diffs": diffs, "wcs": ref["wcs"], "step": step, "frames": aligned}
    return {
        "token": token,
        "shape": [int(xs.shape[0]), int(xs.shape[1])],
        "frames": [{"index": i, "id": f["id"], "name": f["name"], "time": f["time"], "survey": f.get("survey")}
                   for i, f in enumerate(aligned)],
        "skipped": skipped,
    }


def image(token: str, index: int, diff: bool) -> bytes:
    s = _SESSIONS.get(token)
    if not s:
        raise KeyError(token)
    return (s["diffs"] if diff else s["pngs"])[index]


def locate(token: str, index: int, x: float, y: float) -> dict:
    """Sky position of a point on the aligned grid (x, y in grid pixels, FITS orientation)."""
    s = _SESSIONS.get(token)
    if not s:
        raise KeyError(token)
    f = s["frames"][index]
    c = s["wcs"].pixel_to_world(x * s["step"], y * s["step"])
    return {"ra": float(c.ra.deg), "dec": float(c.dec.deg), "hms": c.to_string("hmsdms", precision=2),
            "time": f["time"], "frame": f["name"]}
