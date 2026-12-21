"""Agency submission forms: validation and file generation.

Each form produces a file in the format the receiving organisation accepts,
plus the official place to send it. Nothing is sent automatically: the user
reviews the generated file and submits it through the agency's own channel.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Literal

from astropy.time import Time
import re

from pydantic import BaseModel, Field, field_validator, model_validator

from .emailer import valid_address
from .lookups import parse_coord

SOFTWARE = "Astro Research Assistant 0.1"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _deg(ra: str, dec: str) -> tuple[float, float]:
    c = parse_coord(ra, dec)
    return float(c.ra.deg), float(c.dec.deg)


def _iso_utc(value: str) -> str:
    """Normalise any astropy-readable time (ISO, JD, MJD) to ISO-8601 UTC."""
    t = _parse_time(value)
    return t.utc.isot + "Z"


def _parse_time(value: str) -> Time:
    value = value.strip().rstrip("Z")
    try:
        num = float(value)
    except ValueError:
        return Time(value, scale="utc")
    return Time(num, format="jd" if num > 2_400_000 else "mjd", scale="utc")


# ============================================================ Minor Planet Center

class Contact(BaseModel):
    """Every form carries the submitter's email so agencies can reply to them."""
    contact_email: str = Field(..., description="Submitter's email; used as Reply-To and for acknowledgements")

    @field_validator("contact_email")
    @classmethod
    def _check_email(cls, v: str) -> str:
        v = v.strip()
        if not valid_address(v):
            raise ValueError("not a valid email address")
        return v


class MpcObservation(BaseModel):
    designation: str = Field(..., description="Packed/provisional designation or your temporary trkSub")
    designation_type: Literal["permID", "provID", "trkSub"] = "trkSub"
    obs_time: str = Field(..., description="UTC mid-exposure time (ISO, JD or MJD)")
    ra: str
    dec: str
    rms_ra_arcsec: float | None = None
    rms_dec_arcsec: float | None = None
    mag: float | None = None
    band: str | None = "G"
    ast_cat: str = "Gaia3"
    remarks: str | None = None

    @model_validator(mode="after")
    def _designation(self):
        self.designation = self.designation.strip()
        if not self.designation:
            raise ValueError("enter a designation")
        if self.designation_type == "trkSub" and not re.fullmatch(r"[-A-Za-z0-9_]{1,8}", self.designation):
            # ADES schema: trkSub is at most 8 letters, digits, '-' or '_'.
            raise ValueError(f"temporary designation '{self.designation}' must be 1 to 8 letters or digits "
                             "(the MPC rejects longer ones)")
        return self


class MpcForm(Contact):
    observatory_code: str = Field(..., min_length=3, max_length=4)
    submitter_name: str
    submitter_institution: str | None = None
    observers: list[str] = Field(..., min_length=1)
    measurers: list[str] = Field(..., min_length=1)
    telescope_aperture_m: float = Field(..., gt=0)
    telescope_design: str = "Reflector"
    detector: str = "CCD"
    fratio: float | None = None
    mode: Literal["CCD", "CMO", "VID", "PHO", "ENC"] = "CCD"
    observations: list[MpcObservation] = Field(..., min_length=1)
    comment: str | None = None

    @field_validator("observatory_code")
    @classmethod
    def upper_code(cls, v: str) -> str:
        return v.strip().upper()


def build_mpc_psv(form: MpcForm) -> str:
    """ADES 2017 pipe-separated (PSV) file, the MPC's preferred astrometry format."""
    lines = ["# version=2017", "# observatory", f"! mpcCode {form.observatory_code}", "# submitter",
             f"! name {form.submitter_name}"]
    if form.submitter_institution:
        lines.append(f"! institution {form.submitter_institution}")
    lines.append("# observers")
    lines += [f"! name {n}" for n in form.observers]
    lines.append("# measurers")
    lines += [f"! name {n}" for n in form.measurers]
    lines += ["# telescope", f"! aperture {form.telescope_aperture_m:g}", f"! design {form.telescope_design}",
              f"! detector {form.detector}"]
    if form.fratio:
        lines.append(f"! fRatio {form.fratio:g}")
    comment_lines = [f"Contact: {form.contact_email}"] + ([form.comment] if form.comment else [])
    lines.append("# comment")
    lines += [f"! line {c}" for c in comment_lines]

    cols = ["permID", "provID", "trkSub", "mode", "stn", "obsTime", "ra", "dec", "rmsRA", "rmsDec",
            "astCat", "mag", "band", "remarks"]
    rows = []
    for ob in form.observations:
        ra, dec = _deg(ob.ra, ob.dec)
        t = _parse_time(ob.obs_time).utc.isot
        # ADES wants millisecond-or-better precision, trailing Z.
        t = t[:23] + "Z"
        rows.append({
            "permID": ob.designation if ob.designation_type == "permID" else "",
            "provID": ob.designation if ob.designation_type == "provID" else "",
            "trkSub": ob.designation if ob.designation_type == "trkSub" else "",
            "mode": form.mode, "stn": form.observatory_code, "obsTime": t,
            "ra": f"{ra:.6f}", "dec": f"{dec:+.6f}",
            "rmsRA": f"{ob.rms_ra_arcsec:.3f}" if ob.rms_ra_arcsec is not None else "",
            "rmsDec": f"{ob.rms_dec_arcsec:.3f}" if ob.rms_dec_arcsec is not None else "",
            "astCat": ob.ast_cat,
            "mag": f"{ob.mag:.2f}" if ob.mag is not None else "",
            "band": ob.band or "" if ob.mag is not None else "",
            "remarks": (ob.remarks or "").replace("|", "/"),
        })
    # Leave out optional columns that no row uses.
    required = {"mode", "stn", "obsTime", "ra", "dec", "astCat"}
    used = [c for c in cols if c in required or any(r[c] for r in rows)]
    widths = {c: max(len(c), *(len(r[c]) for r in rows)) for c in used}
    lines.append("|".join(c.ljust(widths[c]) for c in used))
    for r in rows:
        lines.append("|".join(r[c].ljust(widths[c]) for c in used))
    return "\n".join(lines) + "\n"


# =========================================================== Transient Name Server

class TnsPhotometry(BaseModel):
    obs_time: str
    mag: float | None = None
    mag_err: float | None = None
    limiting_mag: float | None = None
    filter_name: str = "r"
    instrument: str
    exptime_s: float | None = None
    observer: str | None = None
    comments: str | None = None


class TnsForm(Contact):
    reporter: str = Field(..., description="Names as they should appear, e.g. 'A. Observer, B. Helper'")
    reporting_group: str = Field(..., description="Your group name as registered on TNS")
    discovery_data_source: str = Field(..., description="Data source / survey name as registered on TNS")
    internal_name: str
    ra: str
    dec: str
    position_error_arcsec: float = 0.5
    discovery_time: str
    at_type: Literal["PSN", "PNV", "AGN", "NUC", "FRB", "Other"] = "PSN"
    host_name: str | None = None
    host_redshift: float | None = None
    discovery_photometry: TnsPhotometry
    last_non_detection: TnsPhotometry | None = None
    non_detection_comment: str | None = None
    remarks: str | None = None

AT_TYPE_IDS = {"Other": 0, "PSN": 1, "PNV": 2, "AGN": 3, "NUC": 4, "FRB": 5}


def build_tns_report(form: TnsForm) -> dict:
    """AT (astronomical transient) report in the TNS bulk-report JSON layout.

    The group / data-source / instrument / filter names must be mapped to the
    numeric IDs on the TNS values page before sending through the API; the web
    form accepts them by name.
    """
    ra, dec = _deg(form.ra, form.dec)
    p = form.discovery_photometry
    report = {
        "ra": {"value": f"{ra:.6f}", "error": form.position_error_arcsec, "units": "arcsec"},
        "dec": {"value": f"{dec:+.6f}", "error": form.position_error_arcsec, "units": "arcsec"},
        "reporting_group": form.reporting_group,
        "discovery_data_source": form.discovery_data_source,
        "reporter": form.reporter,
        "discovery_datetime": _parse_time(form.discovery_time).utc.iso,
        "at_type": AT_TYPE_IDS[form.at_type],
        "at_type_name": form.at_type,
        "internal_name": form.internal_name,
        "host_name": form.host_name or "",
        "host_redshift": form.host_redshift if form.host_redshift is not None else "",
        "remarks": form.remarks or "",
        "photometry": {"photometry_group": {"0": _tns_phot(p)}},
    }
    if form.last_non_detection:
        nd = form.last_non_detection
        report["non_detection"] = {
            "obsdate": _parse_time(nd.obs_time).utc.iso,
            "limiting_flux": nd.limiting_mag if nd.limiting_mag is not None else "",
            "flux_units": "ABMag",
            "filter": nd.filter_name,
            "instrument": nd.instrument,
            "exptime": nd.exptime_s or "",
            "observer": nd.observer or "",
            "comments": nd.comments or "",
        }
    else:
        report["non_detection"] = {"archiveid": "", "archival_remarks": form.non_detection_comment or
                                   "No prior non-detection available"}
    return {"at_report": {"0": report}}


def _tns_phot(p: TnsPhotometry) -> dict:
    return {
        "obsdate": _parse_time(p.obs_time).utc.iso,
        "flux": p.mag if p.mag is not None else "",
        "flux_error": p.mag_err if p.mag_err is not None else "",
        "limiting_flux": p.limiting_mag if p.limiting_mag is not None else "",
        "flux_units": "ABMag",
        "filter": p.filter_name,
        "instrument": p.instrument,
        "exptime": p.exptime_s or "",
        "observer": p.observer or "",
        "comments": p.comments or "",
    }


# ===================================================================== AAVSO

class AavsoObservation(BaseModel):
    star_id: str
    obs_time: str
    magnitude: float | None = None
    mag_err: float | None = None
    fainter_than: bool = False
    filter_name: str = "V"
    transformed: bool = False
    mtype: Literal["STD", "DIF"] = "STD"
    comp_name: str = "ENSEMBLE"
    comp_mag: float | None = None
    check_name: str | None = None
    check_mag: float | None = None
    airmass: float | None = None
    group: str | None = None
    chart: str | None = None
    notes: str | None = None


class AavsoForm(Contact):
    observer_code: str = Field(..., min_length=1, max_length=5)
    observer_name: str
    obs_type: Literal["CCD", "DSLR", "PEP", "CMOS"] = "CCD"
    observations: list[AavsoObservation] = Field(..., min_length=1)


def build_aavso_extended(form: AavsoForm) -> str:
    """AAVSO Extended File Format, uploaded through WebObs."""
    def f(v, fmt="{:.3f}"):
        return "na" if v is None else fmt.format(v)

    lines = ["#TYPE=EXTENDED", f"#OBSCODE={form.observer_code.upper()}", f"#SOFTWARE={SOFTWARE}",
             "#DELIM=,", "#DATE=JD", f"#OBSTYPE={form.obs_type}",
             "#STARID,DATE,MAG,MERR,FILT,TRANS,MTYPE,CNAME,CMAG,KNAME,KMAG,AMASS,GROUP,CHART,NOTES"]
    for o in form.observations:
        mag = f(o.magnitude)
        if o.fainter_than and o.magnitude is not None:
            mag = "<" + mag
        notes = (o.notes or "na").replace(",", ";")
        lines.append(",".join([
            o.star_id.replace(",", " "), f"{_parse_time(o.obs_time).jd:.5f}", mag, f(o.mag_err),
            o.filter_name, "YES" if o.transformed else "NO", o.mtype, o.comp_name, f(o.comp_mag),
            o.check_name or "na", f(o.check_mag), f(o.airmass, "{:.4f}"), o.group or "na", o.chart or "na", notes,
        ]))
    return "\n".join(lines) + "\n"


# ======================================================= General research report

class GeneralReport(Contact):
    recipient: str = Field(..., description="Agency or team the report is for")
    title: str
    category: Literal["Possible new object", "Transient / outburst", "Variable star", "Moving object",
                      "Data quality issue", "Archive cross-match", "Other"] = "Other"
    reporter_name: str
    reporter_affiliation: str | None = None
    ra: str | None = None
    dec: str | None = None
    obs_time: str | None = None
    instrument: str | None = None
    summary: str
    method: str | None = None
    catalog_checks: str | None = None
    data_files: list[str] = []
    confidence: Literal["Low", "Medium", "High"] = "Medium"
    requested_action: str | None = None


def build_general_report(form: GeneralReport) -> tuple[str, dict]:
    pos = ""
    if form.ra and form.dec:
        c = parse_coord(form.ra, form.dec)
        pos = f"RA {c.ra.deg:.6f}°, Dec {c.dec.deg:+.6f}° ({c.to_string('hmsdms', precision=2)}, ICRS)"
    when = _iso_utc(form.obs_time) if form.obs_time else ""
    md = [f"# {form.title}", "",
          f"**To:** {form.recipient}  ", f"**Category:** {form.category}  ",
          f"**Confidence:** {form.confidence}  ", f"**Prepared:** {_now()}", "",
          "## Reporter", f"{form.reporter_name}" + (f", {form.reporter_affiliation}" if form.reporter_affiliation else ""),
          f"Contact: {form.contact_email}", "", "## Summary", form.summary, ""]
    if pos or when or form.instrument:
        md += ["## Observation"]
        if pos:
            md.append(f"- Position: {pos}")
        if when:
            md.append(f"- Time (UTC): {when}")
        if form.instrument:
            md.append(f"- Instrument: {form.instrument}")
        md.append("")
    for heading, body in (("Method", form.method), ("Catalogue and archive checks", form.catalog_checks),
                          ("Requested action", form.requested_action)):
        if body:
            md += [f"## {heading}", body, ""]
    if form.data_files:
        md += ["## Attached data"] + [f"- {d}" for d in form.data_files] + [""]
    md.append(f"_Generated with {SOFTWARE}_")
    payload = form.model_dump()
    payload["generated"] = _now()
    return "\n".join(md) + "\n", payload


# ========================================================== Where to send them

DESTINATIONS = {
    "mpc": {
        "agency": "IAU Minor Planet Center",
        "for": "Astrometry of asteroids, comets and other moving objects",
        "file": "ADES PSV (.psv)",
        "how": "Send it from here with 'Test with MPC' and then 'Submit to MPC', or upload the file on the MPC "
               "submission page. The MPC doesn't take ADES files by email. You need an MPC observatory code first.",
        "url": "https://minorplanetcenter.net/submit_psv",
        "email": "",
        "docs": "https://docs.minorplanetcenter.net/mpc-ops-docs/observations/ades-format/",
    },
    "tns": {
        "agency": "IAU Transient Name Server",
        "for": "New supernovae and other extragalactic or galactic transients",
        "file": "AT report (.json)",
        "how": "Log in to TNS and use 'Report AT', or send the JSON through the TNS bot API with your bot key. "
               "Your group and data source must be registered.",
        "url": "https://www.wis-tns.org/",
        "email": "",
        "docs": "https://www.wis-tns.org/content/tns-getting-started",
    },
    "aavso": {
        "agency": "AAVSO International Database",
        "for": "Variable-star photometry",
        "file": "AAVSO Extended Format (.txt)",
        "how": "Upload through WebObs ('Submit observations' → file upload). Requires an AAVSO observer code.",
        "url": "https://www.aavso.org/webobs",
        "email": "",
        "docs": "https://www.aavso.org/aavso-extended-file-format",
    },
    "general": {
        "agency": "Any agency or science team",
        "for": "Anything else: possible discoveries, archive anomalies, data-quality issues",
        "file": "Report (.md) and machine-readable copy (.json)",
        "how": "Send to the team's published contact or citizen-science channel, e.g. the instrument's helpdesk "
               "(STScI, ESA ESDC, NASA HEASARC) or a project's forum.",
        "url": "",
        "email": "",
        "docs": "",
    },
}
