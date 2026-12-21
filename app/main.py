"""Astro Research Assistant: web API and static UI."""
from __future__ import annotations

import json
import os
import logging
import secrets
import threading
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import alerts, blink, emailer, fits_tools, mpc, ztf, lookups, research_needs, settings, sources, storage, submissions as sub, updater
from .version import __version__
from .paths import resource_dir

MAX_UPLOAD = 512 * 1024 * 1024
STATIC = resource_dir() / "static"

app = FastAPI(title="Astro Research Assistant", version=__version__)
storage.init()

# The desktop launcher runs this server on 127.0.0.1 with a random session
# token, so web pages open in other programs can't reach the local API.
SESSION_TOKEN = os.environ.get("ASTRO_TOKEN")
LOCAL_HOSTS = {"127.0.0.1", "localhost"}


@app.middleware("http")
async def local_only(request: Request, call_next):
    if SESSION_TOKEN:
        host = (request.headers.get("host") or "").rsplit(":", 1)[0]
        if host not in LOCAL_HOSTS:
            return PlainTextResponse("Forbidden", status_code=403)
        if request.url.path == "/" and request.query_params.get("token") == SESSION_TOKEN:
            resp = RedirectResponse("/")
            resp.set_cookie("astro_session", SESSION_TOKEN, httponly=True, samesite="strict")
            return resp
        if not secrets.compare_digest(request.cookies.get("astro_session", ""), SESSION_TOKEN):
            return PlainTextResponse("Open the app from its desktop window.", status_code=403)
    resp = await call_next(request)
    # The window keeps its storage between runs, so make sure it never shows
    # a stale page or script from an older version after an update.
    resp.headers.setdefault("Cache-Control", "no-cache")
    return resp


def _fits(fid: str) -> tuple[str, bytes]:
    try:
        return storage.load_fits(fid)
    except KeyError:
        raise HTTPException(404, "Unknown file")


def _lookup(fn, *args):
    try:
        return fn(*args)
    except lookups.LookupFailed as exc:
        raise HTTPException(502, str(exc))
    except Exception as exc:  # unexpected service responses shouldn't surface as a bare 500
        raise HTTPException(502, f"{fn.__name__} failed: {exc}")


def _coord(ra: str, dec: str):
    try:
        return lookups.parse_coord(ra, dec)
    except Exception:
        raise HTTPException(400, "Could not read RA/Dec. Use degrees or hh:mm:ss / dd:mm:ss.")


# ------------------------------------------------------------------- FITS

@app.post("/api/fits")
async def upload_fits(file: UploadFile = File(...)):
    raw = await file.read()
    if len(raw) > MAX_UPLOAD:
        raise HTTPException(413, "File too large")
    try:
        hdus = fits_tools.summarize(raw)
    except Exception as exc:
        raise HTTPException(400, f"Not a readable FITS file: {exc}")
    fid = storage.save_fits(file.filename or "upload.fits", raw)
    return {"id": fid, "name": file.filename, "hdus": hdus}


@app.get("/api/fits")
def list_fits():
    return storage.list_fits()


@app.get("/api/fits/{fid}")
def fits_info(fid: str):
    name, raw = _fits(fid)
    return {"id": fid, "name": name, "hdus": fits_tools.summarize(raw)}


@app.get("/api/fits/{fid}/preview/{hdu}")
def fits_preview(fid: str, hdu: int, stretch: str = "asinh"):
    _, raw = _fits(fid)
    try:
        png, step = fits_tools.render_png(raw, hdu, stretch)
    except (ValueError, IndexError) as exc:
        raise HTTPException(400, str(exc))
    return Response(png, media_type="image/png", headers={"X-Downsample": str(step)})


@app.get("/api/fits/{fid}/pixel/{hdu}")
def fits_pixel(fid: str, hdu: int, x: float, y: float):
    _, raw = _fits(fid)
    return fits_tools.pixel_to_world(raw, hdu, x, y)


# ------------------------------------------------------------------ Blink

class BlinkRequest(BaseModel):
    ids: list[str]
    stretch: str = "asinh"


@app.post("/api/blink")
def blink_start(req: BlinkRequest):
    if not 2 <= len(req.ids) <= 40:
        raise HTTPException(400, "Pick between 2 and 40 frames")
    frames = []
    for fid in req.ids:
        name, raw = _fits(fid)
        frames.append((fid, name, raw))
    try:
        return blink.build(frames, req.stretch)
    except blink.BlinkError as exc:
        raise HTTPException(400, str(exc))


@app.get("/api/blink/{token}/{index}.png")
def blink_frame(token: str, index: int, diff: bool = False):
    try:
        return Response(blink.image(token, index, diff), media_type="image/png",
                        headers={"Cache-Control": "max-age=3600"})
    except (KeyError, IndexError):
        raise HTTPException(404, "Blink session expired; start it again")


@app.get("/api/blink/{token}/{index}/locate")
def blink_locate(token: str, index: int, x: float, y: float):
    try:
        return blink.locate(token, index, x, y)
    except (KeyError, IndexError):
        raise HTTPException(404, "Blink session expired; start it again")


# ---------------------------------------------------------- Live alerts

@app.get("/api/alerts/{survey}/near")
def alerts_near(survey: str, ra: str, dec: str, radius: float = Query(60, gt=0, le=3600)):
    c = _coord(ra, dec)
    return _lookup(alerts.objects_near, float(c.ra.deg), float(c.dec.deg), radius, survey)


@app.get("/api/alerts/{survey}/{oid}/detections")
def alert_detections(survey: str, oid: str):
    return _lookup(alerts.detections, oid, survey)


_STAMP_CACHE: dict[tuple, dict] = {}


@app.get("/api/alerts/{survey}/{oid}/{det_id}/{kind}.png")
def alert_stamp(survey: str, oid: str, det_id: str, kind: str):
    if kind not in ("science", "template", "difference"):
        raise HTTPException(404, "Unknown stamp type")
    key = (survey, oid, det_id)
    if key not in _STAMP_CACHE:
        if len(_STAMP_CACHE) > 300:
            _STAMP_CACHE.pop(next(iter(_STAMP_CACHE)))
        _STAMP_CACHE[key] = _lookup(alerts.stamps_png, oid, det_id, survey)
    return Response(_STAMP_CACHE[key][kind], media_type="image/png", headers={"Cache-Control": "max-age=86400"})


# -------------------------------------------------------------------- ZTF

@app.get("/api/ztf/epochs")
def ztf_epochs(ra: str, dec: str):
    c = _coord(ra, dec)
    eps = _lookup(ztf.epochs, float(c.ra.deg), float(c.dec.deg))
    return {"count": len(eps), "rows": eps}


class ZtfFetch(BaseModel):
    ra: str
    dec: str
    count: int = 6
    size_arcmin: float = 10.0
    same_night: bool = True


@app.post("/api/ztf/fetch")
def ztf_fetch(req: ZtfFetch):
    c = _coord(req.ra, req.dec)
    ra, dec = float(c.ra.deg), float(c.dec.deg)
    count = max(2, min(req.count, 20))
    size = max(1.0, min(req.size_arcmin, 30.0))
    eps = _lookup(ztf.epochs, ra, dec)
    if not eps:
        raise HTTPException(404, "ZTF has no public images of this position (it covers Dec above about -30°).")
    chosen = ztf.pick_sequence(eps, count, req.same_night)
    from concurrent.futures import ThreadPoolExecutor

    def one(e):
        raw = ztf.cutout(e, ra, dec, size)
        name = f"ZTF_{e['filter']}_{e['time'][:19].replace(':', '')}_f{e['field']}.fits"
        return {"id": storage.save_fits(name, raw), "name": name, "time": e["time"], "filter": e["filter"]}
    try:
        with ThreadPoolExecutor(4) as pool:
            files = list(pool.map(one, chosen))
    except lookups.LookupFailed as exc:
        raise HTTPException(502, str(exc))
    return {"files": files, "available_epochs": len(eps)}


# ---------------------------------------------------------------- Lookups

@app.get("/api/resolve")
def resolve(q: str):
    """Turn 'M31', '10.68 41.27' or '00:42:44 +41:16:09' into a position."""
    parts = q.replace(",", " ").split()
    if len(parts) == 2 or len(parts) == 6:
        ra, dec = (parts[0], parts[1]) if len(parts) == 2 else (":".join(parts[:3]), ":".join(parts[3:]))
        try:
            c = lookups.parse_coord(ra, dec)
            return {"ra": float(c.ra.deg), "dec": float(c.dec.deg), "name": None}
        except Exception:
            pass
    res = _lookup(lookups.simbad_object, q)
    if not res["rows"]:
        raise HTTPException(404, f"SIMBAD doesn't know '{q}'. Try another name or enter RA and Dec.")
    row = res["rows"][0]
    return {"ra": float(row["ra"]), "dec": float(row["dec"]), "name": row.get("main_id") or q, "simbad": row}


@app.get("/api/lookup/simbad")
def simbad(name: str | None = None, ra: str | None = None, dec: str | None = None,
           radius: float = Query(60, gt=0, le=3600)):
    if name:
        return _lookup(lookups.simbad_object, name)
    if ra and dec:
        return _lookup(lookups.simbad_cone, _coord(ra, dec), radius)
    raise HTTPException(400, "Give a name, or ra and dec")


@app.get("/api/lookup/mast")
def mast(ra: str, dec: str, radius: float = Query(30, gt=0, le=3600)):
    return _lookup(lookups.mast_observations, _coord(ra, dec), radius)


@app.get("/api/lookup/exoplanets")
def exoplanets(ra: str, dec: str, radius: float = Query(60, gt=0, le=36000)):
    return _lookup(lookups.exoplanets_near, _coord(ra, dec), radius)


@app.get("/api/lookup/gaia")
def gaia(ra: str, dec: str, radius: float = Query(60, gt=0, le=1800)):
    return _lookup(lookups.gaia_cone, _coord(ra, dec), radius)


@app.get("/api/lookup/vizier")
def vizier(ra: str, dec: str, radius: float = Query(30, gt=0, le=1800), catalog: str | None = None):
    return _lookup(lookups.vizier_cone, _coord(ra, dec), radius, catalog)


@app.get("/api/lookup/alerts_ztf")
def alerts_ztf(ra: str, dec: str, radius: float = Query(60, gt=0, le=3600)):
    return alerts_near("ztf", ra, dec, radius)


@app.get("/api/lookup/alerts_lsst")
def alerts_lsst(ra: str, dec: str, radius: float = Query(60, gt=0, le=3600)):
    return alerts_near("lsst", ra, dec, radius)


@app.get("/api/lookup/smallbody")
def smallbody(designation: str):
    return _lookup(lookups.jpl_small_body, designation)


# --------------------------------------------------------- Research needs

@app.get("/api/needs")
def needs():
    return research_needs.FEEDS


@app.get("/api/needs/scout/{tdes}/ephemeris")
def scout_ephemeris(tdes: str, hours: int = Query(24, ge=1, le=240), step: int = Query(60, ge=5, le=1440),
                    obs_code: str = "500"):
    return _lookup(research_needs.scout_ephemeris, tdes, hours, step, obs_code)


@app.get("/api/needs/{feed}")
def need_feed(feed: str):
    fn = research_needs.LIVE.get(feed)
    if not fn:
        raise HTTPException(404, "No live list for this feed")
    return _lookup(fn)


# ------------------------------------------------------------ Submissions

@app.get("/api/submissions/destinations")
def destinations():
    return sub.DESTINATIONS


def _store(kind: str, title: str, form: BaseModel, content: str, ext: str):
    rec = storage.save_submission(kind, title, form.model_dump(), content, ext)
    rec["content"] = content
    rec["destination"] = sub.DESTINATIONS[kind]
    rec["form"] = json.loads(rec.pop("form_json"))
    rec["emails"] = []
    return rec


def _build(fn, form):
    try:
        return fn(form)
    except Exception as exc:
        raise HTTPException(422, f"Could not build submission: {exc}")


@app.post("/api/submissions/mpc")
def submit_mpc(form: sub.MpcForm):
    content = _build(sub.build_mpc_psv, form)
    title = f"{form.observations[0].designation} ({len(form.observations)} obs)"
    return _store("mpc", title, form, content, "psv")


@app.post("/api/submissions/tns")
def submit_tns(form: sub.TnsForm):
    content = json.dumps(_build(sub.build_tns_report, form), indent=2)
    return _store("tns", form.internal_name, form, content, "json")


@app.post("/api/submissions/aavso")
def submit_aavso(form: sub.AavsoForm):
    content = _build(sub.build_aavso_extended, form)
    title = f"{form.observations[0].star_id} ({len(form.observations)} obs)"
    return _store("aavso", title, form, content, "txt")


@app.post("/api/submissions/general")
def submit_general(form: sub.GeneralReport):
    md, _ = _build(sub.build_general_report, form)
    return _store("general", form.title, form, md, "md")


@app.get("/api/submissions")
def list_submissions():
    return storage.list_submissions()


@app.get("/api/submissions/{sid}")
def get_submission(sid: str):
    try:
        rec = storage.get_submission(sid)
    except KeyError:
        raise HTTPException(404, "Unknown submission")
    rec["destination"] = sub.DESTINATIONS[rec["kind"]]
    return rec


@app.get("/api/submissions/{sid}/download")
def download_submission(sid: str):
    try:
        rec = storage.get_submission(sid)
    except KeyError:
        raise HTTPException(404, "Unknown submission")
    return PlainTextResponse(rec["content"], headers={
        "Content-Disposition": f'attachment; filename="{rec["filename"]}"'})


class StatusUpdate(BaseModel):
    status: str


@app.post("/api/submissions/{sid}/status")
def update_status(sid: str, body: StatusUpdate):
    allowed = {"draft", "ready for review", "submitted", "acknowledged", "rejected"}
    if body.status not in allowed:
        raise HTTPException(400, f"Status must be one of {sorted(allowed)}")
    try:
        storage.set_status(sid, body.status)
    except KeyError:
        raise HTTPException(404, "Unknown submission")
    return {"id": sid, "status": body.status}


# ------------------------------------------------------------------ Email

SENDER_FIELDS = {"mpc": "submitter_name", "tns": "reporter", "aavso": "observer_name", "general": "reporter_name"}
MIME = {"psv": "text/plain", "txt": "text/plain", "md": "text/markdown", "json": "application/json"}


class ClientError(BaseModel):
    message: str = Field(max_length=4000)


@app.post("/api/client-error")
def client_error(body: ClientError):
    logging.getLogger("astro.ui").error("Window error: %s", body.message)
    return {"ok": True}


@app.get("/api/config")
def config():
    return {"email_enabled": emailer.configured(), "version": __version__}


@app.get("/api/sources")
def list_sources():
    return sources.AGENCIES


@app.get("/api/settings")
def get_settings():
    return settings.public()


class SettingsUpdate(BaseModel):
    enabled_sources: list[str] | None = None
    update_repo: str | None = None
    auto_check_updates: bool | None = None
    appearance: dict | None = None
    default_radius_arcsec: float | None = None
    smtp: dict | None = None
    smtp_password: str | None = None


@app.put("/api/settings")
def put_settings(body: SettingsUpdate):
    data = body.model_dump(exclude_none=True)
    pw = data.pop("smtp_password", None)
    return settings.save(data, pw)


class EmailRequest(BaseModel):
    to: list[str]
    cc_self: bool = True
    note: str | None = None
    fits_ids: list[str] = []
    confirm: bool = False


def _email_body(rec: dict, note: str | None) -> str:
    form = rec["form"]
    d = sub.DESTINATIONS[rec["kind"]]
    name = form.get(SENDER_FIELDS[rec["kind"]], "")
    parts = []
    if note:
        parts += [note.strip(), ""]
    parts += [f"Please find attached: {rec['title']} ({d['file']}).", "",
              f"Submitted by {name} <{form['contact_email']}>. Replies go directly to them.", ""]
    if rec["kind"] == "aavso":
        parts += ["The file is also included inline below.", "", rec["content"]]
    elif rec["kind"] == "general":
        parts += [rec["content"]]
    return "\n".join(parts)


@app.post("/api/submissions/{sid}/email")
def email_submission(sid: str, req: EmailRequest):
    try:
        rec = storage.get_submission(sid)
    except KeyError:
        raise HTTPException(404, "Unknown submission")
    if not req.confirm:
        raise HTTPException(400, "Confirm the recipients before sending.")
    to = [a.strip() for a in req.to if a.strip()]
    if not to or not all(emailer.valid_address(a) for a in to):
        raise HTTPException(400, "Give one or more valid recipient addresses.")
    if not emailer.configured():
        raise HTTPException(503, "Email isn't set up yet. Add your mail server in Settings, or use 'Open in my mail app'.")

    form = rec["form"]
    ext = rec["filename"].rsplit(".", 1)[-1]
    if rec["kind"] == "mpc" and any(a.lower().endswith(("@minorplanetcenter.net", "@cfa.harvard.edu")) for a in to):
        raise HTTPException(400, "The MPC doesn't take ADES files by email. Use 'Test with MPC' and 'Submit to MPC' instead.")
    attachments = [(rec["filename"], rec["content"].encode(), MIME.get(ext, "text/plain"))]
    if rec["kind"] == "general":
        attachments.append((rec["filename"].rsplit(".", 1)[0] + ".json",
                            json.dumps(form, indent=2, default=str).encode(), "application/json"))
    for fid in req.fits_ids:
        name, raw = _fits(fid)
        attachments.append((name, raw, "application/fits"))

    sender = form.get(SENDER_FIELDS[rec["kind"]]) or form["contact_email"]
    subject = {"mpc": f"ADES astrometry from {form.get('observatory_code', '')}: {rec['title']}",
               "tns": f"Transient report: {rec['title']}",
               "aavso": f"AAVSO observations: {rec['title']}",
               "general": f"Research report: {rec['title']}"}[rec["kind"]]
    try:
        msg = emailer.build_message(to=to, reply_to=form["contact_email"], sender_name=sender, subject=subject,
                                    body=_email_body(rec, req.note), attachments=attachments, cc_self=req.cc_self)
        emailer.send(msg)
    except emailer.EmailNotConfigured as exc:
        raise HTTPException(503, str(exc))
    except emailer.EmailFailed as exc:
        raise HTTPException(502, str(exc))
    names = [a[0] for a in attachments] or ["(file in message body)"]
    storage.log_email(sid, to, names)
    if rec["kind"] != "mpc":  # an MPC report is only submitted once it's uploaded to the MPC
        storage.set_status(sid, "submitted")
    return {"sent": True, "to": to, "cc": form["contact_email"] if req.cc_self else None, "attachments": names}


class MpcUpload(BaseModel):
    test: bool = True
    obj_type: str = ""
    ack: str | None = Field(None, max_length=80)
    confirm: bool = False


@app.get("/api/mpc/object-types")
def mpc_object_types():
    return mpc.OBJECT_TYPES


@app.post("/api/submissions/{sid}/mpc")
def upload_to_mpc(sid: str, req: MpcUpload):
    try:
        rec = storage.get_submission(sid)
    except KeyError:
        raise HTTPException(404, "Unknown submission")
    if rec["kind"] != "mpc":
        raise HTTPException(400, "Only MPC astrometry reports can be uploaded to the MPC.")
    if not req.test and not req.confirm:
        raise HTTPException(400, "Confirm before submitting to the MPC.")
    form = rec["form"]
    ack = (req.ack or rec["title"]).strip() or rec["title"]
    try:
        reply = mpc.upload(rec["content"], rec["filename"], ack, form["contact_email"], req.obj_type, test=req.test)
    except mpc.UploadFailed as exc:
        raise HTTPException(502, str(exc))
    if not req.test:
        storage.log_email(sid, ["MPC upload"], [rec["filename"]])
        storage.set_status(sid, "submitted")
    return {"test": req.test, "reply": reply}


# ---------------------------------------------------------------- Updates

UPDATE = {"state": "idle", "info": None, "done": 0, "total": 0, "error": None, "file": None}
_update_lock = threading.Lock()


def _quit_app():
    """Replaced by the desktop launcher with a function that closes the window."""
    os._exit(0)


app.state.quit = _quit_app


@app.get("/api/update/check")
def update_check():
    try:
        info = updater.check(updater.repo(settings.load()["update_repo"]))
    except updater.UpdateError as exc:
        raise HTTPException(502, str(exc))
    UPDATE["info"] = info
    return info


@app.post("/api/update/download")
def update_download():
    info = UPDATE.get("info")
    if not info or not info.get("available"):
        raise HTTPException(400, "Check for updates first.")
    if not info.get("can_install"):
        raise HTTPException(400, "This copy can't update itself" + (
            " (running from source: use git pull)." if not info["packaged"] else f" (no {info['platform']} download in the release)."))
    with _update_lock:
        if UPDATE["state"] == "downloading":
            return update_status()
        UPDATE.update(state="downloading", done=0, total=info["asset"]["size"], error=None, file=None)

    def run():
        try:
            path = updater.download(info, lambda d, t: UPDATE.update(done=d, total=t or UPDATE["total"]))
            UPDATE.update(state="ready", file=str(path))
        except updater.UpdateError as exc:
            UPDATE.update(state="error", error=str(exc))
    threading.Thread(target=run, daemon=True).start()
    return update_status()


@app.get("/api/update/status")
def update_status():
    return {k: UPDATE[k] for k in ("state", "done", "total", "error")}


@app.post("/api/update/install")
def update_install():
    if UPDATE["state"] != "ready" or not UPDATE["file"]:
        raise HTTPException(400, "No downloaded update to install.")
    try:
        updater.install(Path(UPDATE["file"]))
    except updater.UpdateError as exc:
        raise HTTPException(400, str(exc))
    UPDATE["state"] = "installing"
    threading.Timer(1.0, app.state.quit).start()
    return {"restarting": True}


# ---------------------------------------------------------------- UI

@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
