# PyInstaller build for the desktop app:  pyinstaller astro.spec
import sys
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

APP = "AstroResearchAssistant"

datas = [("app/static", "app/static")]
datas += collect_data_files("astropy", excludes=["**/tests/**"])
datas += collect_data_files("astroquery", excludes=["**/tests/**"])
datas += collect_data_files("astropy_iers_data")
datas += collect_data_files("pyvo")
no_tests = lambda name: ".tests" not in name and "conftest" not in name
hidden = ["keyring.backends"]
for pkg in ("astroquery.simbad", "astroquery.mast", "astroquery.gaia", "astroquery.vizier", "uvicorn"):
    hidden += collect_submodules(pkg, filter=no_tests)

a = Analysis(["desktop.py"], pathex=["."], datas=datas, hiddenimports=hidden,
             excludes=["matplotlib", "tkinter", "IPython", "pytest"])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name=APP, console=False,
          icon="packaging/icon.ico" if sys.platform.startswith("win") else None)
coll = COLLECT(exe, a.binaries, a.datas, name=APP)

if sys.platform == "darwin":
    app = BUNDLE(coll, name=f"{APP}.app", bundle_identifier="org.astroresearch.assistant",
                 icon="packaging/icon.png",
                 info_plist={"NSHighResolutionCapable": True})
