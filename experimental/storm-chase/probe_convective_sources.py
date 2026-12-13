"""Read-only source discovery for KFS Convective Nowcast.
No publication, no GPS, no operational guidance. Run explicitly on a test host.
Never prints tokens, response bodies, or request headers.
"""
import argparse
import datetime as dt
import json
import os
import re
import urllib.request
import urllib.error
import xml.etree.ElementTree as ET

GII_COLLECTION = "EO:EUM:DAT:0683"
AROME_PI = ("https://public-api.meteofrance.fr/public/aromepi/1.0/wcs/"
            "MF-NWP-HIGHRES-AROMEPI-001-FRANCE-WCS/GetCapabilities"
            "?service=WCS&version=2.0.1&language=fre")
FIELDS = re.compile(r"CAPE|CONVECTIVE_AVAILABLE|CONVECTIVE_INHIBITION|LIFTED|K_INDEX|"
                    r"VERTICAL_VELOCITY|UPWARD|HAIL|REFLECTIVITY|TEMPERATURE|HUMIDITY|"
                    r"DEW_POINT|WIND|GEOPOTENTIAL|MOCON|CONVERGENCE|DIAG_ICA|CONVECTION|HELICITY|TORNADO|SUPERCELL|REFLECTIV|GRELE|DIAG_EHI|DIAG_STP|DIAG_SCP", re.I)

def parse_capabilities(payload):
    root = ET.fromstring(payload)
    if root.tag.rsplit("}", 1)[-1] != "Capabilities":
        raise ValueError("not a WCS capabilities document")
    ids = sorted({e.text.strip() for e in root.iter()
                  if e.tag.rsplit("}", 1)[-1] == "CoverageId" and e.text})
    if not ids:
        raise ValueError("no coverage identifiers")
    names = sorted({x.split("___", 1)[0] for x in ids if FIELDS.search(x.split("___", 1)[0])})
    return {"coverage_count": len(ids), "candidate_fields": names, "sample_ids": [max(x for x in ids if x.split("___",1)[0]==n) for n in names][:80],
            "note": "Candidates only: DescribeCoverage and GRIB metadata required before use."}

def probe_arome():
    token = os.environ.get("MF_AROME_PI_TOKEN") or os.environ.get("MF_API_KEY")
    if not token:
        return {"status": "credentials_not_configured"}
    req = urllib.request.Request(AROME_PI, headers={"apikey": token,
                                                    "Accept": "application/xml"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = resp.read(16 * 1024 * 1024 + 1)
        if len(body) > 16 * 1024 * 1024:
            return {"status": "catalogue_too_large"}
        return {"status": "catalogue_read", **parse_capabilities(body)}
    except urllib.error.HTTPError as exc:
        return {"status": "http_error", "http_status": exc.code}
    except Exception as exc:
        return {"status": "unavailable", "error_type": type(exc).__name__}

def probe_gii():
    key, secret = os.environ.get("EUMETSAT_CONSUMER_KEY"), os.environ.get("EUMETSAT_CONSUMER_SECRET")
    if not key or not secret:
        return {"status": "credentials_not_configured", "collection": GII_COLLECTION}
    try:
        import eumdac
        store = eumdac.DataStore(eumdac.AccessToken((key, secret)))
        collection = store.get_collection(GII_COLLECTION)
        end = dt.datetime.now(dt.timezone.utc)
        products = collection.search(dtstart=end-dt.timedelta(hours=2), dtend=end)
        from itertools import islice
        ids = [str(p) for p in islice(products, 20)]
        return {"status": "products_found" if ids else "no_recent_products",
                "collection": GII_COLLECTION, "sample_product_ids": ids,
                "note": "Catalogue only; file content, observation times, quality flags not verified."}
    except Exception as exc:
        return {"status": "unavailable", "collection": GII_COLLECTION,
                "error_type": type(exc).__name__}

def self_test():
    xml = b'<wcs:Capabilities xmlns:wcs="http://www.opengis.net/wcs/2.0"><wcs:Contents><wcs:CoverageId>CONVECTIVE_AVAILABLE_POTENTIAL_ENERGY__SURFACE___2026-01-01T00.00.00Z</wcs:CoverageId><wcs:CoverageId>OTHER___2026-01-01T00.00.00Z</wcs:CoverageId></wcs:Contents></wcs:Capabilities>'
    r = parse_capabilities(xml)
    assert r["coverage_count"] == 2 and len(r["candidate_fields"]) == 1
    try:
        parse_capabilities(b"<ExceptionReport/>")
    except ValueError:
        pass
    else:
        raise AssertionError("invalid WCS accepted")
    return {"status": "synthetic_parser_tests_passed"}

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--probe", action="store_true", help="explicit read-only network access")
    p.add_argument("--arome-only", action="store_true")
    a = p.parse_args()
    if a.arome_only:
        result=probe_arome()
        print(json.dumps({"self_test":self_test(),"arome_pi":result},indent=2))
        raise SystemExit(0 if result["status"]=="catalogue_read" else 1)
    print(json.dumps({"self_test": self_test(), **({"arome_pi": probe_arome(), "mtg_gii": probe_gii()} if a.probe else {})}, indent=2))
