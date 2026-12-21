"""Send ADES reports straight to the Minor Planet Center.

The MPC takes ADES files by HTTPS upload only (email takes just the old
80-column format). Each endpoint has a ``_test`` twin that runs the same
checks without passing the batch on for processing.
See https://docs.minorplanetcenter.net/mpc-ops-docs/observations/command-line-submissions/
"""
from __future__ import annotations

import httpx

SUBMIT_URL = "https://minorplanetcenter.net/submit_psv"
TEST_URL = "https://minorplanetcenter.net/submit_psv_test"

# The MPC's "unusual object" flags; blank for an ordinary known object.
OBJECT_TYPES = {
    "": "Ordinary asteroid (nothing unusual)",
    "NEOCP": "Object on the NEO Confirmation Page",
    "NEO CANDIDATE": "New possible near-Earth object",
    "NEO": "Known near-Earth object",
    "NEW COMET": "New comet",
    "COMET": "Known comet",
    "NEW TNO": "New trans-Neptunian object",
}


class UploadFailed(Exception):
    pass


def upload(psv: str, filename: str, ack: str, email: str, obj_type: str = "", test: bool = True,
           client: httpx.Client | None = None) -> str:
    """Upload a PSV file and return the MPC's reply (it includes the submission ID)."""
    if obj_type not in OBJECT_TYPES:
        raise UploadFailed("Unknown object type.")
    data = {"ack": ack[:80], "ac2": email, "obj_type": obj_type}
    files = {"source": (filename, psv.encode(), "text/plain")}
    own = client is None
    client = client or httpx.Client(timeout=60, follow_redirects=True)
    try:
        r = client.post(TEST_URL if test else SUBMIT_URL, data=data, files=files)
    except httpx.HTTPError as exc:
        raise UploadFailed(f"Couldn't reach the MPC: {exc}") from exc
    finally:
        if own:
            client.close()
    text = r.text.strip()
    if r.status_code >= 400:
        raise UploadFailed(f"The MPC refused the file ({r.status_code}): {text[:500]}")
    return text[:2000]
