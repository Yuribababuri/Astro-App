"""Local storage: uploaded FITS files and saved submissions in a data folder."""
from __future__ import annotations

import json
import re
import sqlite3
import uuid
from datetime import datetime, timezone

from .paths import data_dir

DATA_DIR = data_dir()
FITS_DIR = DATA_DIR / "fits"
OUT_DIR = DATA_DIR / "submissions"


def init() -> None:
    FITS_DIR.mkdir(parents=True, exist_ok=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    with _db() as db:
        db.execute("""create table if not exists files (
            id text primary key, name text, size integer, uploaded text)""")
        db.execute("""create table if not exists submissions (
            id text primary key, kind text, title text, status text, created text,
            form_json text, filename text)""")
        db.execute("""create table if not exists emails (
            submission_id text, sent text, recipients text, attachments text)""")


def _db() -> sqlite3.Connection:
    conn = sqlite3.connect(DATA_DIR / "astro.db")
    conn.row_factory = sqlite3.Row
    return conn


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name)[:120] or "file"


# ------------------------------------------------------------------ FITS files

def save_fits(name: str, raw: bytes) -> str:
    fid = uuid.uuid4().hex[:12]
    (FITS_DIR / f"{fid}.fits").write_bytes(raw)
    with _db() as db:
        db.execute("insert into files values (?,?,?,?)", (fid, name, len(raw), _now()))
    return fid


def load_fits(fid: str) -> tuple[str, bytes]:
    if not re.fullmatch(r"[0-9a-f]{12}", fid):
        raise KeyError(fid)
    with _db() as db:
        row = db.execute("select name from files where id=?", (fid,)).fetchone()
    if not row:
        raise KeyError(fid)
    return row["name"], (FITS_DIR / f"{fid}.fits").read_bytes()


def list_fits() -> list[dict]:
    with _db() as db:
        return [dict(r) for r in db.execute("select * from files order by uploaded desc")]


# ----------------------------------------------------------------- Submissions

def save_submission(kind: str, title: str, form: dict, content: str, ext: str) -> dict:
    sid = uuid.uuid4().hex[:12]
    filename = f"{datetime.now(timezone.utc):%Y%m%d}_{kind}_{_safe(title)}_{sid}.{ext}"
    (OUT_DIR / filename).write_text(content, encoding="utf-8")
    rec = {"id": sid, "kind": kind, "title": title, "status": "ready for review", "created": _now(),
           "form_json": json.dumps(form, default=str), "filename": filename}
    with _db() as db:
        db.execute("insert into submissions values (:id,:kind,:title,:status,:created,:form_json,:filename)", rec)
    return rec


def list_submissions() -> list[dict]:
    with _db() as db:
        rows = [dict(r) for r in db.execute("select * from submissions order by created desc")]
    for r in rows:
        r["form"] = json.loads(r.pop("form_json"))
    return rows


def log_email(sid: str, recipients: list[str], attachments: list[str]) -> None:
    with _db() as db:
        db.execute("insert into emails values (?,?,?,?)",
                   (sid, _now(), ", ".join(recipients), ", ".join(attachments)))


def email_log(sid: str) -> list[dict]:
    with _db() as db:
        return [dict(r) for r in db.execute(
            "select sent, recipients, attachments from emails where submission_id=? order by sent", (sid,))]


def get_submission(sid: str) -> dict:
    with _db() as db:
        row = db.execute("select * from submissions where id=?", (sid,)).fetchone()
    if not row:
        raise KeyError(sid)
    rec = dict(row)
    rec["form"] = json.loads(rec.pop("form_json"))
    rec["content"] = (OUT_DIR / rec["filename"]).read_text(encoding="utf-8")
    rec["emails"] = email_log(sid)
    return rec


def set_status(sid: str, status: str) -> None:
    with _db() as db:
        cur = db.execute("update submissions set status=? where id=?", (status, sid))
    if cur.rowcount == 0:
        raise KeyError(sid)
