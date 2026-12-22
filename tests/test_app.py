import io
import json

import numpy as np
import pytest
from astropy.io import fits
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ASTRO_DATA_DIR", str(tmp_path))
    import importlib
    from app import storage, main
    importlib.reload(storage)
    importlib.reload(main)
    return TestClient(main.app)


def make_fits() -> bytes:
    rng = np.random.default_rng(1)
    data = rng.normal(100, 5, (200, 300)).astype(np.float32)
    data[120, 80] = 5000  # a "star" at x=80, y=120
    h = fits.Header()
    h.update({
        "OBJECT": "TEST FIELD", "TELESCOP": "Test 0.4m", "INSTRUME": "TestCam", "DATE-OBS": "2026-12-20T03:00:00",
        "EXPTIME": 60.0, "FILTER": "R",
        "CTYPE1": "RA---TAN", "CTYPE2": "DEC--TAN", "CRVAL1": 83.6331, "CRVAL2": 22.0145,
        "CRPIX1": 150.5, "CRPIX2": 100.5, "CDELT1": -1 / 3600, "CDELT2": 1 / 3600, "CUNIT1": "deg", "CUNIT2": "deg",
    })
    h["HISTORY"] = "synthetic test frame"
    table = fits.BinTableHDU.from_columns([fits.Column(name="flux", format="E", array=np.arange(5.0))])
    buf = io.BytesIO()
    fits.HDUList([fits.PrimaryHDU(data, h), table]).writeto(buf)
    return buf.getvalue()


def test_fits_upload_preview_and_pixel(client):
    r = client.post("/api/fits", files={"file": ("t.fits", make_fits(), "application/fits")})
    assert r.status_code == 200, r.text
    info = r.json()
    prim, tab = info["hdus"]
    assert prim["is_image"] and prim["shape"] == [200, 300]
    assert prim["key_fields"]["OBJECT"] == "TEST FIELD"
    assert prim["history"] == ["synthetic test frame"]
    assert abs(prim["wcs"]["center"]["ra"] - 83.6331) < 1e-3
    assert abs(prim["wcs"]["pixel_scale_arcsec"][0] - 1.0) < 1e-6
    assert tab["table"]["rows"] == 5

    png = client.get(f"/api/fits/{info['id']}/preview/0?stretch=log")
    assert png.status_code == 200 and png.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert client.get(f"/api/fits/{info['id']}/preview/1").status_code == 400

    px = client.get(f"/api/fits/{info['id']}/pixel/0", params={"x": 80, "y": 120}).json()
    assert px["value"] == 5000
    assert "ra" in px and "dec" in px

    assert client.get("/api/fits").json()[0]["id"] == info["id"]


def test_rejects_non_fits(client):
    r = client.post("/api/fits", files={"file": ("x.fits", b"hello world", "application/fits")})
    assert r.status_code == 400


def test_mpc_psv(client):
    form = {
        "observatory_code": "x12", "submitter_name": "Y. Test", "contact_email": "y@example.org", "observers": ["Y. Test"], "measurers": ["Y. Test"],
        "telescope_aperture_m": 0.4,
        "observations": [
            {"designation": "YT0001", "obs_time": "2026-12-20T03:14:15.926", "ra": "05:34:31.94", "dec": "+22:00:52.2",
             "rms_ra_arcsec": 0.3, "rms_dec_arcsec": 0.3, "mag": 19.42},
            {"designation": "YT0001", "obs_time": "61394.15", "ra": "83.63", "dec": "22.01"},
        ],
    }
    r = client.post("/api/submissions/mpc", json=form)
    assert r.status_code == 200, r.text
    assert r.json()["form"]["contact_email"] == "y@example.org"
    psv = r.json()["content"]
    lines = psv.strip().splitlines()
    assert lines[0] == "# version=2017"
    assert "! mpcCode X12" in lines
    assert "! line Contact: y@example.org" in lines
    head = [c.strip() for c in lines[-3].split("|")]
    assert head[:3] == ["trkSub", "mode", "stn"]
    row = [c.strip() for c in lines[-2].split("|")]
    assert row[head.index("ra")] == "83.633083"
    assert row[head.index("obsTime")] == "2026-12-20T03:14:15.926Z"
    assert row[head.index("mag")] == "19.42"
    # The MJD row converts to an ISO time.
    row2 = [c.strip() for c in lines[-1].split("|")]
    assert row2[head.index("obsTime")] == "2026-12-20T03:36:00.000Z"


def test_tns_report(client):
    form = {
        "reporter": "Y. Test", "contact_email": "y@example.org", "reporting_group": "Test Group", "discovery_data_source": "Test Survey",
        "internal_name": "YT26a", "ra": "10.5", "dec": "-5.25", "discovery_time": "2026-12-20T03:00:00",
        "host_name": "NGC 1", "discovery_photometry": {"obs_time": "2026-12-20T03:00:00", "mag": 18.1,
                                                         "instrument": "TestCam"},
        "last_non_detection": {"obs_time": "2026-12-18T03:00:00", "limiting_mag": 20.5, "instrument": "TestCam"},
    }
    r = client.post("/api/submissions/tns", json=form)
    assert r.status_code == 200, r.text
    rep = json.loads(r.json()["content"])["at_report"]["0"]
    assert rep["ra"]["value"] == "10.500000" and rep["dec"]["value"] == "-5.250000"
    assert rep["at_type"] == 1
    assert rep["photometry"]["photometry_group"]["0"]["flux"] == 18.1
    assert rep["non_detection"]["limiting_flux"] == 20.5


def test_aavso_extended(client):
    form = {"observer_code": "xyz", "observer_name": "Y", "contact_email": "y@example.org", "observations": [
        {"star_id": "SS CYG", "obs_time": "2460000.5", "magnitude": 11.2, "mag_err": 0.02, "comp_mag": 10.5,
         "notes": "clear, calm"},
        {"star_id": "SS CYG", "obs_time": "2023-02-25T00:00:00", "magnitude": 14.0, "fainter_than": True}]}
    r = client.post("/api/submissions/aavso", json=form)
    assert r.status_code == 200, r.text
    lines = r.json()["content"].strip().splitlines()
    assert "#OBSCODE=XYZ" in lines
    assert lines[-2].startswith("SS CYG,2460000.50000,11.200,0.020,V,NO,STD,ENSEMBLE,10.500")
    assert lines[-2].endswith("clear; calm")
    assert lines[-1].split(",")[2] == "<14.000"
    assert len(lines[-1].split(",")) == 15


def test_general_report_and_status(client):
    form = {"recipient": "ESA Gaia Science Alerts", "title": "Brightening source", "reporter_name": "Yuri",
            "contact_email": "me@example.org", "ra": "05:34:31.9", "dec": "+22:00:52", "obs_time": "2026-12-20T03:00",
            "summary": "Source brightened by 2 mag.", "data_files": ["a.fits"]}
    r = client.post("/api/submissions/general", json=form)
    assert r.status_code == 200, r.text
    rec = r.json()
    assert rec["content"].startswith("# Brightening source")
    assert "RA 83.63" in rec["content"] and "- a.fits" in rec["content"]
    assert client.post(f"/api/submissions/{rec['id']}/status", json={"status": "submitted"}).status_code == 200
    assert client.post(f"/api/submissions/{rec['id']}/status", json={"status": "bogus"}).status_code == 400
    lst = client.get("/api/submissions").json()
    assert lst[0]["status"] == "submitted"
    dl = client.get(f"/api/submissions/{rec['id']}/download")
    assert "attachment" in dl.headers["content-disposition"]


def test_bad_form_rejected(client):
    r = client.post("/api/submissions/mpc", json={"observatory_code": "568"})
    assert r.status_code == 422


def test_lookup_errors_are_502(client, monkeypatch):
    from app import lookups

    def boom(*a):
        raise lookups.LookupFailed("service down")
    monkeypatch.setattr(lookups, "simbad_object", boom)
    r = client.get("/api/lookup/simbad", params={"name": "M31"})
    assert r.status_code == 502 and "service down" in r.json()["detail"]
    assert client.get("/api/lookup/simbad").status_code == 400
    assert client.get("/api/lookup/mast", params={"ra": "nonsense", "dec": "x"}).status_code == 400


def test_smallbody_parsing(monkeypatch):
    from app import lookups

    class Resp:
        status_code = 200
        text = ""
        def json(self):
            return {"object": {"fullname": "1 Ceres (A801 AA)", "des": "1", "kind": "an", "neo": False, "pha": False,
                               "orbit_class": {"name": "Main-belt Asteroid"}},
                    "orbit": {"epoch": "2461000.5", "condition_code": "0", "n_obs_used": 1000,
                              "elements": [{"name": "e", "value": "0.079", "title": "eccentricity", "units": None}]},
                    "phys_par": [{"name": "diameter", "value": "939.4", "units": "km", "title": "diameter"}]}
    monkeypatch.setattr(lookups.httpx, "get", lambda *a, **k: Resp())
    d = lookups.jpl_small_body("Ceres")
    assert d["object"]["fullname"].startswith("1 Ceres")
    assert d["orbit"]["elements"]["e"]["value"] == "0.079"
    assert d["physical"]["diameter"]["units"] == "km"


def test_bad_email_rejected(client):
    form = {"recipient": "X", "title": "T", "reporter_name": "Y", "contact_email": "not-an-email", "summary": "s"}
    r = client.post("/api/submissions/general", json=form)
    assert r.status_code == 422 and "valid email" in r.text


class FakeSMTP:
    sent = []

    def __init__(self, host, port, timeout=None):
        self.host = host

    def starttls(self, context=None):
        pass

    def login(self, u, p):
        self.user = u

    def send_message(self, msg):
        FakeSMTP.sent.append(msg)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_email_with_attachments(client, monkeypatch):
    import smtplib
    FakeSMTP.sent = []
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)

    up = client.post("/api/fits", files={"file": ("frame.fits", make_fits(), "application/fits")}).json()
    form = {"recipient": "Team", "title": "Odd source", "reporter_name": "Yuri", "contact_email": "yuri@example.org",
            "summary": "Something odd."}
    rec = client.post("/api/submissions/general", json=form).json()
    body = {"to": ["team@example.org"], "fits_ids": [up["id"]], "note": "Hello", "confirm": True}

    # Not configured: refuses, nothing sent.
    monkeypatch.delenv("SMTP_HOST", raising=False)
    assert client.get("/api/config").json()["email_enabled"] is False
    assert client.post(f"/api/submissions/{rec['id']}/email", json=body).status_code == 503

    monkeypatch.setenv("SMTP_HOST", "smtp.example.org")
    monkeypatch.setenv("SMTP_USER", "app@example.org")
    monkeypatch.setenv("SMTP_PASSWORD", "x")
    assert client.post(f"/api/submissions/{rec['id']}/email", json={**body, "confirm": False}).status_code == 400
    assert client.post(f"/api/submissions/{rec['id']}/email", json={**body, "to": ["bad"]}).status_code == 400
    r = client.post(f"/api/submissions/{rec['id']}/email", json=body)
    assert r.status_code == 200, r.text
    msg = FakeSMTP.sent[-1]
    assert msg["To"] == "team@example.org" and msg["Cc"] == "yuri@example.org"
    assert "yuri@example.org" in msg["Reply-To"]
    names = [p.get_filename() for p in msg.iter_attachments()]
    assert names[0].endswith(".md") and names[1].endswith(".json") and names[2] == "frame.fits"
    assert msg.get_body(("plain",)).get_content().startswith("Hello")
    detail = client.get(f"/api/submissions/{rec['id']}").json()
    assert detail["status"] == "submitted" and detail["emails"][0]["recipients"] == "team@example.org"


def test_mpc_report_goes_by_upload_not_email(client, monkeypatch):
    import httpx
    from app import mpc
    import smtplib
    FakeSMTP.sent = []
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setenv("SMTP_HOST", "smtp.example.org")
    form = {"observatory_code": "X12", "submitter_name": "Y", "contact_email": "y@example.org", "observers": ["Y"],
            "measurers": ["Y"], "telescope_aperture_m": 0.4,
            "observations": [{"designation": "A1", "obs_time": "2026-12-20T03:00:00", "ra": "10", "dec": "10"}]}
    rec = client.post("/api/submissions/mpc", json=form).json()
    # The MPC doesn't take ADES by email, so the app refuses rather than bounce.
    r = client.post(f"/api/submissions/{rec['id']}/email", json={"to": ["obs@minorplanetcenter.net"], "confirm": True})
    assert r.status_code == 400 and "doesn't take" in r.text
    # Sharing with a colleague still works, with the file attached.
    r = client.post(f"/api/submissions/{rec['id']}/email", json={"to": ["team@example.org"], "confirm": True})
    assert r.status_code == 200 and r.json()["attachments"] == [rec["filename"]]

    seen = []
    def handler(request):
        seen.append(request)
        return httpx.Response(200, text="Submission ID: 2026-12-21T22:00:00.000_0000ABCD")
    real = mpc.upload
    monkeypatch.setattr(mpc, "upload", lambda *a, **k: real(*a, client=httpx.Client(transport=httpx.MockTransport(handler)), **k))
    url = f"/api/submissions/{rec['id']}/mpc"
    r = client.post(url, json={"test": True, "obj_type": "NEOCP"})
    assert r.status_code == 200 and "Submission ID" in r.json()["reply"]
    assert str(seen[-1].url) == mpc.TEST_URL
    body = seen[-1].content.decode()
    for part in ('name="ack"', 'name="ac2"', "y@example.org", 'name="obj_type"', "NEOCP", 'name="source"', "# version=2017"):
        assert part in body
    assert client.get(f"/api/submissions/{rec['id']}").json()["status"] != "submitted"
    assert client.post(url, json={"test": False}).status_code == 400          # needs confirmation
    r = client.post(url, json={"test": False, "confirm": True})
    assert r.status_code == 200 and str(seen[-1].url) == mpc.SUBMIT_URL
    assert client.get(f"/api/submissions/{rec['id']}").json()["status"] == "submitted"
    assert client.post(url, json={"test": True, "obj_type": "bogus"}).status_code == 502


# ------------------------------------------------------------------ updater

def _release(tag, digest=None):
    return {"tag_name": tag, "name": tag, "body": "Notes", "html_url": "https://github.com/o/r/releases/tag/" + tag,
            "published_at": "2026-12-21T00:00:00Z",
            "assets": [{"name": f"AstroResearchAssistant-{tag}-{p}.zip", "size": 10, "digest": digest,
                        "browser_download_url": f"https://example.invalid/{p}.zip"} for p in ("windows", "macos", "linux")]}


class _Resp:
    def __init__(self, data, code=200):
        self._d, self.status_code, self.text = data, code, ""

    def json(self):
        return self._d


def test_update_check(client, monkeypatch):
    from app import updater
    monkeypatch.setattr(updater.httpx, "get", lambda *a, **k: _Resp(_release("v9.0.0")))
    monkeypatch.setattr(updater, "UPDATE_REPO", "")
    assert client.get("/api/update/check").status_code == 502  # no repo configured
    client.put("/api/settings", json={"update_repo": "owner/repo"})
    info = client.get("/api/update/check").json()
    assert info["available"] and info["latest"] == "9.0.0"
    assert info["asset"]["name"].endswith(f"-{updater.platform_tag()}.zip")
    assert info["can_install"] is False  # tests run from source
    assert client.post("/api/update/download").status_code == 400

    monkeypatch.setattr(updater.httpx, "get", lambda *a, **k: _Resp(_release("v0.0.1")))
    assert client.get("/api/update/check").json()["available"] is False
    monkeypatch.setattr(updater.httpx, "get", lambda *a, **k: _Resp({}, 404))
    r = client.get("/api/update/check")
    assert r.status_code == 502 and "No published releases" in r.json()["detail"]


def test_update_download_verifies_checksum(tmp_path, monkeypatch):
    import hashlib, contextlib, zipfile as zf
    from app import updater
    monkeypatch.setenv("ASTRO_DATA_DIR", str(tmp_path))
    buf = io.BytesIO()
    with zf.ZipFile(buf, "w") as z:
        z.writestr("AstroResearchAssistant/AstroResearchAssistant.exe", b"binary")
    payload = buf.getvalue()

    class Stream:
        headers = {"content-length": str(len(payload))}
        def raise_for_status(self): pass
        def iter_bytes(self, n): yield payload

    monkeypatch.setattr(updater.httpx, "stream", lambda *a, **k: contextlib.nullcontext(Stream()))
    good = {"asset": {"name": "u-linux.zip", "size": len(payload), "url": "x",
                      "digest": "sha256:" + hashlib.sha256(payload).hexdigest()}}
    path = updater.download(good)
    root = updater.stage(path)
    assert (root / "AstroResearchAssistant.exe").read_bytes() == b"binary"

    bad = {"asset": {**good["asset"], "digest": "sha256:" + "0" * 64}}
    with pytest.raises(updater.UpdateError, match="checksum"):
        updater.download(bad)


def test_update_rejects_path_traversal(tmp_path, monkeypatch):
    import zipfile as zf
    from app import updater
    monkeypatch.setenv("ASTRO_DATA_DIR", str(tmp_path))
    p = tmp_path / "evil.zip"
    with zf.ZipFile(p, "w") as z:
        z.writestr("../../escape.txt", b"x")
    with pytest.raises(updater.UpdateError, match="unsafe"):
        updater.stage(p)


def test_session_token_guard(tmp_path, monkeypatch):
    monkeypatch.setenv("ASTRO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ASTRO_TOKEN", "secret-token")
    import importlib
    from app import main
    importlib.reload(main)
    c = TestClient(main.app, base_url="http://127.0.0.1")
    assert c.get("/api/config").status_code == 403
    assert TestClient(main.app, base_url="http://evil.example").get("/?token=secret-token").status_code == 403
    r = c.get("/?token=secret-token", follow_redirects=False)
    assert r.status_code == 307 and "astro_session" in r.headers["set-cookie"]
    c.cookies.set("astro_session", "secret-token")
    assert c.get("/api/config").status_code == 200
    monkeypatch.delenv("ASTRO_TOKEN")
    importlib.reload(main)


# ----------------------------------------------------------- research needs

def test_needs_feeds(client, monkeypatch):
    from app import research_needs as rn

    scout = {"count": "2", "data": [
        {"objectName": "P21abcd", "neoScore": "40", "phaScore": "0", "rating": "0", "ra": "12:29", "dec": "-11",
         "Vmag": "20.1", "unc": "3", "nObs": "5", "arc": "0.1", "H": "22", "lastRun": "2026-12-21 10:00"},
        {"objectName": "C9XYZ12", "neoScore": "100", "phaScore": "10", "rating": "1", "ra": "02:10", "dec": "+5",
         "Vmag": "19.5", "unc": "40", "nObs": "4", "arc": "0.05", "H": "25", "lastRun": "2026-12-21 11:00"}]}
    risk = """Last Update: 2026-12-21 08:00 UTC
Num/des.       Name     | Diameter | VI Max date/time | IP max | PS max | TS | Vel  | Years     | IP cum | PS cum
                        |   in m   |                  |        |        |    | km/s |           |        |
2023VD3                 |   14*    | 2034-11-08 17:08 | 2.5E-3 | -2.67  |  0 | 21.0 | 2034-2039 | 2.6E-3 | -2.6
29075 1950DA            |  1300    | 2880-03-16 23:47 | 2.9E-4 | -0.93  | n/a| 15.0 | 2880-2880 | 2.9E-4 | -0.93
"""

    class R:
        def __init__(self, url):
            self.url = url
            self.text = risk
        def raise_for_status(self): pass
        def json(self): return scout

    monkeypatch.setattr(rn.httpx, "get", lambda url, **k: R(url))
    feeds = client.get("/api/needs").json()
    assert {f["id"] for f in feeds} >= {"scout", "esa_risk", "tns", "aavso"}
    s = client.get("/api/needs/scout").json()["rows"]
    assert s[0]["designation"] == "C9XYZ12"  # higher impact rating sorts first
    r = client.get("/api/needs/esa_risk").json()
    assert r["updated"].startswith("Last Update")
    assert [x["designation"] for x in r["rows"]] == ["29075 1950DA", "2023VD3"]
    assert r["rows"][1]["diameter_estimated"] and r["rows"][1]["diameter_m"] == 14
    assert client.get("/api/needs/tns").status_code == 404


def test_engine_starts_without_console(tmp_path):
    """Windowed builds have no stdout/stderr; the engine must still start (v0.2.0 crashed)."""
    import subprocess, sys, textwrap
    code = textwrap.dedent(f"""
        import os, sys, urllib.request
        os.environ["ASTRO_DATA_DIR"] = {str(tmp_path)!r}
        sys.stdout = None; sys.stderr = None
        import desktop
        desktop._ensure_streams()
        port = desktop.free_port()
        srv = desktop.start_server(port)
        status = urllib.request.urlopen(f"http://127.0.0.1:{{port}}/static/style.css").status
        srv.should_exit = True
        os._exit(0 if status == 200 else 1)
    """)
    r = subprocess.run([sys.executable, "-c", code], cwd=str(__import__("pathlib").Path(__file__).parents[1]), timeout=60)
    assert r.returncode == 0
    assert (tmp_path / "logs" / "app.log").exists()


# -------------------------------------------------------------------- blink

def _frame(t_iso, mover_xy, crpix_shift=0.0, seed=0):
    rng = np.random.default_rng(seed)
    ny, nx = 120, 160
    y, x = np.mgrid[:ny, :nx]
    img = rng.normal(100, 2, (ny, nx)).astype(np.float32)
    # fixed stars at fixed sky positions: shift pixel positions with the WCS shift
    for sx, sy in [(30, 40), (100, 80), (140, 20)]:
        img += 800 * np.exp(-(((x - sx - crpix_shift) ** 2 + (y - sy) ** 2) / 4))
    mx, my = mover_xy
    img += 800 * np.exp(-(((x - mx - crpix_shift) ** 2 + (y - my) ** 2) / 4))
    h = fits.Header({"DATE-OBS": t_iso, "EXPTIME": 60.0, "CTYPE1": "RA---TAN", "CTYPE2": "DEC--TAN",
                     "CRVAL1": 150.0, "CRVAL2": 20.0, "CRPIX1": 80.5 + crpix_shift, "CRPIX2": 60.5,
                     "CDELT1": -1 / 3600, "CDELT2": 1 / 3600})
    buf = io.BytesIO()
    fits.PrimaryHDU(img, h).writeto(buf)
    return buf.getvalue()


def test_blink_aligns_and_finds_mover(client):
    ids = []
    for i, (t, m, sh) in enumerate([("2026-12-20T03:20:00", (90, 60), 0), ("2026-12-20T03:00:00", (70, 50), 5),
                                    ("2026-12-20T03:10:00", (80, 55), -3)]):
        r = client.post("/api/fits", files={"file": (f"f{i}.fits", _frame(t, m, sh, i), "application/fits")})
        ids.append(r.json()["id"])
    b = client.post("/api/blink", json={"ids": ids})
    assert b.status_code == 200, b.text
    info = b.json()
    # sorted by time, mid-exposure (+30 s)
    assert [f["time"] for f in info["frames"]] == ["2026-12-20T03:00:30.000Z", "2026-12-20T03:10:30.000Z",
                                                  "2026-12-20T03:20:30.000Z"]
    from app import blink
    s = blink._SESSIONS[info["token"]]
    first = s["frames"][0]["norm"]
    # The grid is the first (03:00) frame's pixels, whose WCS is shifted by 5 px.
    # A fixed star (100, 80) lands on the same aligned pixel in every frame...
    for f in s["frames"]:
        assert f["norm"][80, 105] > 50
    # ...while the mover is at (70, 50) in the first frame and gone in the last.
    assert first[50, 75] > 50 and s["frames"][2]["norm"][50, 75] < 10
    png = client.get(f"/api/blink/{info['token']}/1.png?diff=true")
    assert png.status_code == 200 and png.content[:4] == b"\x89PNG"
    loc = client.get(f"/api/blink/{info['token']}/0/locate", params={"x": 84.5, "y": 59.5}).json()
    assert abs(loc["ra"] - 150.0) < 1e-3 and abs(loc["dec"] - 20.0) < 1e-3
    assert loc["time"] == "2026-12-20T03:00:30.000Z"
    assert client.post("/api/blink", json={"ids": ids[:1]}).status_code == 400


def test_ztf_url_and_sequence():
    from app import ztf
    e = {"field": 535, "ccdid": 11, "qid": 3, "filter": "zr", "filefracday": "20180411467847", "obsjd": 2458219.967847}
    assert ztf.image_url(e) == ("https://irsa.ipac.caltech.edu/ibe/data/ztf/products/sci/2018/0411/467847/"
                                "ztf_20180411467847_000535_zr_c11_o_q3_sciimg.fits")
    eps = [{"filefracday": f"20250101{n:06d}", "filter": "zg", "obsjd": 2460676.5 + n / 1e6} for n in range(3)]
    eps += [{"filefracday": f"20250105{n:06d}", "filter": "zr", "obsjd": 2460680.5 + n / 1e6} for n in range(2)]
    eps.sort(key=lambda x: -x["obsjd"])
    seq = ztf.pick_sequence(eps, 3, True)
    assert len(seq) == 3 and all(x["filter"] == "zg" for x in seq) and seq[0]["obsjd"] < seq[-1]["obsjd"]
    assert len(ztf.pick_sequence(eps, 2, False)) == 2


def test_scout_ephemeris(client, monkeypatch):
    from app import research_needs as rn

    class R:
        def raise_for_status(self): pass
        def json(self):
            return {"eph": [{"time": "2026-12-21 17:00:00", "sigma-pos": "12.5",
                             "median": {"ra": "150.1", "dec": "20.2", "rate": "3.4", "pa": "120", "vmag": "20.1",
                                        "elong": "140"}}]}
    seen = {}
    monkeypatch.setattr(rn.httpx, "get", lambda url, params=None, **k: seen.update(params or {}) or R())
    d = client.get("/api/needs/scout/C9XYZ12/ephemeris").json()
    assert seen["tdes"] == "C9XYZ12" and seen["eph-step"] == "60m"
    assert d["rows"][0]["ra"] == 150.1 and d["rows"][0]["sigma_arcmin"] == 12.5


# --------------------------------------------------------------- live alerts

def test_alerts_ztf(client, monkeypatch):
    import gzip as gz
    from app import alerts
    stamp = io.BytesIO()
    fits.PrimaryHDU(np.random.default_rng(0).normal(0, 1, (63, 63)).astype(np.float32)).writeto(stamp)
    stamp_bytes = gz.compress(gz.compress(stamp.getvalue()))
    calls = []

    class R:
        status_code = 200
        text = ""
        def __init__(self, url, params):
            self.url, self.params = url, params or {}
            self.content = stamp_bytes
        def json(self):
            if self.url.endswith("/objects"):
                return {"items": [{"oid": "ZTF26aaaaaaa", "meanra": 150.0, "meandec": 2.0, "firstmjd": 61390.1,
                                   "lastmjd": 61395.2, "ndet": 4, "class": "SNIa", "probability": 0.8}]}
            return [{"candid": 3000000000000000001, "mjd": 61395.2, "fid": 2, "magpsf": 18.5, "sigmapsf": 0.05,
                     "ra": 150.0, "dec": 2.0, "has_stamp": True, "ssnamenr": "null"},
                    {"candid": 3000000000000000000, "mjd": 61390.1, "fid": 1, "magpsf": 19.5, "sigmapsf": 0.1,
                     "ra": 150.0, "dec": 2.0, "has_stamp": True, "ssnamenr": None}]

    def fake_get(url, params=None, **k):
        calls.append((url, params))
        return R(url, params)
    monkeypatch.setattr(alerts.httpx, "get", fake_get)

    near = client.get("/api/lookup/alerts_ztf", params={"ra": "150", "dec": "2", "radius": 30}).json()
    assert near["rows"][0]["oid"] == "ZTF26aaaaaaa" and near["rows"][0]["class"] == "SNIa"
    assert calls[-1][1]["order_by"] == "lastmjd" and calls[-1][1]["radius"] == 30
    det = client.get("/api/alerts/ztf/ZTF26aaaaaaa/detections").json()["rows"]
    assert [d["band"] for d in det] == ["g", "r"]  # oldest first
    assert det[1]["id"] == "3000000000000000001"  # kept as text: too big for JavaScript numbers
    png = client.get("/api/alerts/ztf/ZTF26aaaaaaa/3000000000000000001/difference.png")
    assert png.status_code == 200 and png.content[:4] == b"\x89PNG"
    assert calls[-1][1]["type"] == "difference" and calls[-1][1]["format"] == "fits"
    assert client.get("/api/alerts/xyz/1/detections").status_code == 502


def test_appearance_settings(client):
    s = client.get("/api/settings").json()["appearance"]
    assert s["theme"] == "nebula" and s["stars"] is True
    r = client.put("/api/settings", json={"appearance": {"theme": "custom", "accent": "#FF8800", "glass": 150, "twinkle": False}}).json()
    assert r["appearance"] == {"theme": "custom", "accent": "#ff8800", "stars": True, "twinkle": False, "glass": 100}
    r = client.put("/api/settings", json={"appearance": {"theme": "bogus", "accent": "red"}}).json()
    assert r["appearance"]["theme"] == "custom" and r["appearance"]["accent"] == "#ff8800"


def test_mpc_temporary_designation_limit(client):
    form = {"observatory_code": "X12", "submitter_name": "Y", "contact_email": "y@example.org", "observers": ["Y"],
            "measurers": ["Y"], "telescope_aperture_m": 0.4, "observations": [{"designation": "YurUnd001", "obs_time": "2026-12-20T03:00:00", "ra": "10", "dec": "10"}]}
    r = client.post("/api/submissions/mpc", json=form)
    assert r.status_code == 422 and "1 to 8" in r.text
    form["observations"][0]["designation"] = "YurUnd01"
    assert client.post("/api/submissions/mpc", json=form).status_code == 200
    form["observations"][0].update(designation="2024 AB123", designation_type="provID")
    assert client.post("/api/submissions/mpc", json=form).status_code == 200


def test_survey_frames_are_flagged():
    from astropy.io import fits
    from app import blink
    h = fits.Header({"TELESCOP": "Palomar 48-inch (ZTF)"})
    assert blink.survey_of(h)["code"] == "I41"
    assert blink.survey_of(fits.Header(), "ztf_zr_2026.fits")["name"] == "Zwicky Transient Facility"
    assert blink.survey_of(fits.Header({"TELESCOP": "Celestron C11"}), "m42.fits") is None
