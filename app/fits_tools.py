"""FITS parsing, preview rendering and WCS helpers."""
from __future__ import annotations

import io
import warnings
from dataclasses import dataclass, field

import numpy as np
from astropy.io import fits
from astropy.visualization import AsinhStretch, LinearStretch, LogStretch, SqrtStretch, ZScaleInterval
from astropy.wcs import WCS, FITSFixedWarning
from PIL import Image

STRETCHES = {
    "linear": LinearStretch,
    "sqrt": SqrtStretch,
    "log": LogStretch,
    "asinh": AsinhStretch,
}

# Header keywords worth surfacing at the top of the metadata panel.
KEY_FIELDS = [
    "OBJECT", "TELESCOP", "INSTRUME", "OBSERVER", "DATE-OBS", "MJD-OBS", "EXPTIME",
    "FILTER", "RA", "DEC", "OBJCTRA", "OBJCTDEC", "EQUINOX", "RADESYS", "AIRMASS",
    "BUNIT", "GAIN", "CCD-TEMP", "XBINNING", "YBINNING",
]


@dataclass
class LoadedFits:
    name: str
    data: bytes
    hdus: list[dict] = field(default_factory=list)


def _clean(value):
    if isinstance(value, (bool, int, float, str)) or value is None:
        if isinstance(value, float) and not np.isfinite(value):
            return str(value)
        return value
    return str(value)


def _image_2d(hdu) -> np.ndarray | None:
    """Return a 2-D float image from an HDU, taking the first plane of cubes."""
    data = hdu.data
    if data is None or not hasattr(data, "ndim") or data.ndim < 2:
        return None
    while data.ndim > 2:
        data = data[0]
    return np.asarray(data, dtype=np.float32)


def _wcs(header) -> WCS | None:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", FITSFixedWarning)
        try:
            w = WCS(header, naxis=2)
        except Exception:
            return None
    return w if w.has_celestial else None


def open_fits(raw: bytes):
    return fits.open(io.BytesIO(raw), memmap=False, ignore_missing_simple=True)


def summarize(raw: bytes) -> list[dict]:
    """Describe each HDU: header, key fields, image stats, WCS footprint."""
    out = []
    with open_fits(raw) as hdul:
        for i, hdu in enumerate(hdul):
            header = hdu.header
            cards = [
                {"key": c.keyword, "value": _clean(c.value), "comment": c.comment}
                for c in header.cards
                if c.keyword not in ("", "COMMENT", "HISTORY")
            ]
            history = [str(v) for v in header.get("HISTORY", [])]
            comments = [str(v) for v in header.get("COMMENT", [])]
            info = {
                "index": i,
                "name": hdu.name,
                "type": type(hdu).__name__,
                "key_fields": {k: _clean(header[k]) for k in KEY_FIELDS if k in header},
                "header": cards,
                "history": history,
                "comments": comments,
                "is_image": False,
            }
            img = _image_2d(hdu)
            if img is not None:
                finite = img[np.isfinite(img)]
                info["is_image"] = True
                info["shape"] = list(hdu.data.shape)
                if finite.size:
                    info["stats"] = {
                        "min": float(finite.min()),
                        "max": float(finite.max()),
                        "mean": float(finite.mean()),
                        "median": float(np.median(finite)),
                        "std": float(finite.std()),
                        "nan_pixels": int(img.size - finite.size),
                    }
                w = _wcs(header)
                if w is not None:
                    ny, nx = img.shape
                    center = w.pixel_to_world(nx / 2 - 0.5, ny / 2 - 0.5)
                    corners = w.pixel_to_world([0, nx - 1, nx - 1, 0], [0, 0, ny - 1, ny - 1])
                    try:
                        scale = w.proj_plane_pixel_scales()
                        scale_arcsec = [float(s.to("arcsec").value) for s in scale]
                    except Exception:
                        scale_arcsec = None
                    info["wcs"] = {
                        "center": {"ra": float(center.ra.deg), "dec": float(center.dec.deg),
                                    "hms": center.to_string("hmsdms", precision=2)},
                        "corners": [{"ra": float(c.ra.deg), "dec": float(c.dec.deg)} for c in corners],
                        "pixel_scale_arcsec": scale_arcsec,
                        "fov_arcmin": [nx * scale_arcsec[0] / 60, ny * scale_arcsec[1] / 60] if scale_arcsec else None,
                    }
            elif isinstance(hdu, (fits.BinTableHDU, fits.TableHDU)):
                info["table"] = {
                    "rows": int(hdu.data.shape[0]) if hdu.data is not None else 0,
                    "columns": [{"name": c.name, "format": str(c.format), "unit": c.unit} for c in hdu.columns],
                }
            out.append(info)
    return out


def render_png(raw: bytes, hdu_index: int, stretch: str = "asinh", max_size: int = 1600) -> tuple[bytes, int]:
    """Render an image HDU to PNG with zscale limits and the chosen stretch.

    Returns the PNG bytes and the downsampling step used (1 = full resolution).
    """
    with open_fits(raw) as hdul:
        img = _image_2d(hdul[hdu_index])
    if img is None:
        raise ValueError("HDU has no 2-D image data")
    img = np.where(np.isfinite(img), img, np.nan)
    fill = np.nanmedian(img) if np.isfinite(img).any() else 0.0
    img = np.nan_to_num(img, nan=fill)
    # Downsample very large frames by striding so previews stay fast.
    step = max(1, int(np.ceil(max(img.shape) / max_size)))
    img = img[::step, ::step]
    vmin, vmax = ZScaleInterval().get_limits(img)
    if vmax <= vmin:
        vmax = vmin + 1.0
    scaled = np.clip((img - vmin) / (vmax - vmin), 0, 1)
    scaled = STRETCHES.get(stretch, AsinhStretch)()(scaled, clip=True)
    pix = (scaled * 255).astype(np.uint8)
    # FITS origin is bottom-left; images are top-left.
    pil = Image.fromarray(np.ascontiguousarray(np.flipud(pix)))
    buf = io.BytesIO()
    pil.save(buf, format="PNG")
    return buf.getvalue(), step


def pixel_to_world(raw: bytes, hdu_index: int, x: float, y: float) -> dict:
    """Convert a 0-based FITS pixel position to sky coordinates and read its value."""
    with open_fits(raw) as hdul:
        hdu = hdul[hdu_index]
        img = _image_2d(hdu)
        w = _wcs(hdu.header)
    result = {"x": x, "y": y}
    if img is not None:
        xi, yi = int(round(x)), int(round(y))
        if 0 <= yi < img.shape[0] and 0 <= xi < img.shape[1]:
            v = float(img[yi, xi])
            result["value"] = v if np.isfinite(v) else None
    if w is not None:
        c = w.pixel_to_world(x, y)
        result.update({"ra": float(c.ra.deg), "dec": float(c.dec.deg), "hms": c.to_string("hmsdms", precision=2)})
    return result
