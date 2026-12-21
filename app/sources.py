"""Registry of open-data sources, grouped by the agency that runs them.

The UI builds its agency sections and on/off switches from this list, so
adding a source means one entry here plus its function in lookups.py.
"""
AGENCIES = [
    {
        "id": "nasa", "name": "NASA", "blurb": "US space agency archives, run by STScI, IPAC and JPL.",
        "sources": [
            {"id": "mast", "name": "MAST", "what": "Hubble, JWST, TESS, Kepler, GALEX and more: observations covering a position.",
             "kind": "cone", "url": "https://mast.stsci.edu/"},
            {"id": "exoplanets", "name": "Exoplanet Archive", "what": "Confirmed exoplanets and their host stars near a position.",
             "kind": "cone", "url": "https://exoplanetarchive.ipac.caltech.edu/"},
            {"id": "smallbody", "name": "JPL Small-Body Database", "what": "Orbits and physical data for asteroids and comets.",
             "kind": "designation", "url": "https://ssd.jpl.nasa.gov/tools/sbdb_lookup.html"},
        ],
    },
    {
        "id": "esa", "name": "ESA", "blurb": "European Space Agency science archives.",
        "sources": [
            {"id": "gaia", "name": "Gaia DR3", "what": "1.8 billion stars: positions, parallaxes, motions, brightness and variability flags.",
             "kind": "cone", "url": "https://gea.esac.esa.int/archive/"},
        ],
    },
    {
        "id": "cds", "name": "CDS Strasbourg", "blurb": "The reference databases for named objects and published catalogues.",
        "sources": [
            {"id": "simbad", "name": "SIMBAD", "what": "Known objects by name or near a position, with type and brightness.",
             "kind": "cone+name", "url": "https://simbad.cds.unistra.fr/"},
            {"id": "vizier", "name": "VizieR", "what": "Entries from 20,000+ published catalogues near a position.",
             "kind": "cone", "url": "https://vizier.cds.unistra.fr/"},
        ],
    },
]

AGENCIES.append({
    "id": "alerts", "name": "Live alerts", "blurb": "Survey telescopes' new detections, public within minutes (via the ALeRCE broker).",
    "sources": [
        {"id": "alerts_ztf", "name": "ZTF alerts", "what": "Zwicky Transient Facility: northern sky every 2 to 3 nights.",
         "kind": "cone", "url": "https://alerce.online/"},
        {"id": "alerts_lsst", "name": "Rubin alerts", "what": "Vera C. Rubin Observatory (LSST): deep southern sky survey.",
         "kind": "cone", "url": "https://alerce.online/"},
    ],
})

ALL_SOURCE_IDS = [s["id"] for a in AGENCIES for s in a["sources"]]
