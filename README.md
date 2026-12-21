# Astro Research Assistant

A desktop app that helps amateur and professional observers do useful research
for space agencies: inspect FITS images, cross-check positions against open
NASA, ESA and CDS archives, see what agencies currently need observed, and
prepare correctly formatted submissions for them.

## What it does

| Section | What you can do |
|---|---|
| **Observe** | Open (or drag in) a FITS file. See the image with zscale and asinh/log/sqrt/linear stretches, the observation metadata, image statistics, the full header, and the sky calibration (WCS). Click any pixel to read its value and its RA/Dec. |
| **Help wanted** | Live lists of what agencies need observed now: unconfirmed near-Earth object candidates (NASA/JPL Scout, from the MPC's NEO Confirmation Page) and asteroids on ESA's impact-risk list. Also points to TNS transients needing classification, AAVSO campaigns and NASA citizen-science projects. One click opens the right submission form, filled in. |
| **Motion** | Blink two or more frames of the same field: they're aligned by sky position and played in turn, with a difference mode that hides the stars and leaves movers and variables. Click a moving object in each frame to measure it; the app works out its speed and direction and sends the positions to the MPC form. Fetch public **ZTF** survey frames of any position to blink without your own images. **Track** a NEO candidate to see JPL Scout's predicted path for the next 24 hours. View **live alerts** from ZTF and the Vera C. Rubin Observatory (via the ALeRCE broker), public minutes after imaging, with new, reference and difference image stamps. |
| **Explore archives** | Search by object name or coordinates. Results are grouped by agency, and each agency and archive can be switched on or off: **NASA** (MAST, Exoplanet Archive, JPL Small-Body Database), **ESA** (Gaia DR3), **CDS** (SIMBAD, VizieR), and **live alerts** (ZTF, Rubin). Names and coordinates have one-click copy buttons. |
| **Submit findings** | Forms that build the exact file each organisation accepts: **MPC** astrometry (ADES PSV), **TNS** transient reports (AT report JSON), **AAVSO** photometry (Extended Format) and a **general report** (Markdown + JSON) for any agency or science team. Every form records your email so the agency can reply to you. |
| **My submissions** | Everything you prepared, its status, and who it was emailed to. |
| **Settings** | Choose data sources, set up email (password kept in your system keychain), and configure updates. |

Nothing is sent anywhere until you press **Send** and confirm the recipients.

### Sending by email

Add your mail account under **Settings → Email** (for Gmail or Outlook, create
an *app password*). The app then sends the submission with the generated file,
and optionally your FITS files, attached. Your address is set as Reply-To and
copied.

MPC astrometry isn't sent by email: the MPC takes ADES files only by upload.
**Test with MPC** runs the MPC's checks without sending the batch for
processing, and **Submit to MPC** (after a confirm) uploads it for real. The
MPC's reply, including your submission ID, is shown in the app and emailed to you.

Without email set up, **Open in my mail app** starts a message in your usual
mail program.

### Updates

Releases are published on GitHub at
[Yuribababuri/Astro-App](https://github.com/Yuribababuri/Astro-App/releases)
(change it under **Settings → Updates** if the project moves). The app checks for a newer release at start-up,
downloads the build for your system, checks it against GitHub's SHA-256
checksum, then closes, swaps in the new version (keeping the old one as a
`.previous` backup) and reopens. Your files and settings are stored separately
and are never touched by an update.

## Installing

Download the zip for your system from the repository's **Releases** page,
unzip it and run `AstroResearchAssistant` (`.exe` on Windows, `.app` on macOS).

Windows needs the Microsoft Edge WebView2 runtime, which is already installed on
Windows 10 and 11.

## Running from source

```bash
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python desktop.py
```

On Linux, install a window toolkit too: `pip install "pywebview[qt]"`.

Run the tests with `pip install -r requirements-dev.txt && pytest`.

## Publishing a new version

1. Bump `__version__` in `app/version.py` (for example to `0.3.0`).
2. Commit and push, then either push a tag (`git tag v0.3.0 && git push --tags`)
   or open **Actions → Release → Run workflow**.
3. The **Release** workflow tests, builds Windows, macOS and Linux zips, and
   publishes them as a GitHub Release. Installed copies pick it up on their next
   start.

For the updater to work without a sign-in, the repository (or at least its
releases) must be public.

## Where data lives

| System | Folder |
|---|---|
| Windows | `%APPDATA%\AstroResearchAssistant` |
| macOS | `~/Library/Application Support/AstroResearchAssistant` |
| Linux | `~/.local/share/AstroResearchAssistant` |

Set `ASTRO_DATA_DIR` to use another folder.

## How it's built

* `desktop.py` starts the engine on a private `127.0.0.1` port protected by a
  per-session token and opens it in a native window (pywebview: WebView2 on
  Windows, WebKit on macOS, Qt on Linux).
* `app/` is a FastAPI engine: `fits_tools.py` (astropy), `lookups.py`
  (astroquery and agency APIs), `research_needs.py` (Help wanted feeds),
  `submissions.py` (file formats), `emailer.py`, `settings.py`, `updater.py`.
* `app/static/` is the interface.
* `sources.py` lists agencies and archives; adding a source is one entry there
  plus its function in `lookups.py`.
