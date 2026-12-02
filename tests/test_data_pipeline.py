import re
import tempfile
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import MagicMock
from zipfile import ZipFile

import duckdb
import geopandas as gpd
import pandas as pd
import pytest
import requests
from safer_streets_core.database import duckdb_connector, read_geoparquet, write_geoparquet
from shapely import LineString, Polygon

from safer_streets_tooling import data_pipeline
from safer_streets_tooling.config import data_source
from safer_streets_tooling.extract import (
    _common,
    cctv,
    food_outlets,
    greenspace,
    hotspots,
    imd,
    land_cover,
    naptan,
    retail_centres,
    roads,
    schools,
    streetlights,
)
from safer_streets_tooling.extract.base import Dataset, ExtractContext
from safer_streets_tooling.local_only import is_local_only
from safer_streets_tooling.transform import ALL_GRIDS, Grid, TransformStep
from safer_streets_tooling.transform.geo_lookups import GEOGRAPHY_MAPPINGS

# source filenames now live in config/data_sources.json (read via data_source); fetch the ones the
# fixtures need so tests stay in step with the catalogue
GREENSPACE_ZIP = data_source("greenspace")["zip"]
LAND_COVER_ZIP = data_source("land_cover")["zip"]
ROADS_ZIP = data_source("roads")["zip"]

# inner path mirrors the real OS bundle layout (…/data/GB_GreenspaceSite.shp)
_INNER_DIR = "OS Open Greenspace (ESRI Shape File) GB/data"


def _connect():
    """A writable in-memory connection, or skip the test if the spatial extensions can't be fetched."""
    try:
        return duckdb_connector(writeable=True)
    except duckdb.HTTPException as e:  # extension download unavailable
        pytest.skip(f"extension download unavailable: {e}")


def _ctx(tmp_path: Path, *, force_download: bool = False) -> ExtractContext:
    return ExtractContext(staging=tmp_path, force_download=force_download)


def _raw(tmp_path: Path) -> Path:
    """Raw-source dir under the (patched) data dir; created so fixtures can write source files into it.

    Extractors read raw inputs from ``raw_dir()`` (``data_dir()/raw``); patch ``_common.data_dir`` to
    ``tmp_path`` so the whole pipeline — every module's ``raw_dir`` — resolves here.
    """
    d = tmp_path / "raw"
    d.mkdir(exist_ok=True)
    return d


def _read_parquet(path: Path):
    """Read a dataset parquet back into a fresh connection (geom returns as GEOMETRY)."""
    con = _connect()
    con.execute(f"CREATE TABLE t AS {read_geoparquet(path)}")
    return con


# --- greenspace ---


def _make_greenspace_zip(zip_path: Path, *, layer: str = "GB_GreenspaceSite") -> None:
    """Build a synthetic OS Open Greenspace bundle zip containing a polygon shapefile."""
    gdf = gpd.GeoDataFrame(
        {"id": ["G1", "G2"], "function": ["Public Park Or Garden", "Play Space"]},
        geometry=[
            Polygon([(0, 0), (100, 0), (100, 100), (0, 100)]),
            Polygon([(200, 200), (300, 200), (300, 300), (200, 300)]),
        ],
        crs="EPSG:27700",
    )
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        gdf.to_file(tmp / f"{layer}.shp")
        with ZipFile(zip_path, "w") as z:
            for f in tmp.iterdir():
                z.write(f, arcname=f"{_INNER_DIR}/{f.name}")


def test_greenspace_raises_when_layer_absent(tmp_path, monkeypatch):
    # a cached zip that lacks the GreenspaceSite layer should raise (before touching a connection)
    monkeypatch.setattr(_common, "data_dir", lambda: tmp_path)
    _make_greenspace_zip(_raw(tmp_path) / GREENSPACE_ZIP, layer="GB_AccessPoint")
    with pytest.raises(FileNotFoundError, match="GB_GreenspaceSite.shp not found"):
        greenspace.extract(_ctx(tmp_path))


def test_greenspace_extracts_to_parquet(tmp_path, monkeypatch):
    monkeypatch.setattr(_common, "data_dir", lambda: tmp_path)
    _make_greenspace_zip(_raw(tmp_path) / GREENSPACE_ZIP)
    _connect().close()  # skip early if extensions unavailable

    greenspace.extract(_ctx(tmp_path))  # zip already cached → no download
    parquet = tmp_path / "open_greenspace.parquet"
    assert parquet.exists()

    con = _read_parquet(parquet)
    cols = [d[0] for d in con.execute("SELECT * FROM t LIMIT 0").description]
    assert "geom" in cols  # ST_Read names the geometry column 'geom', so it gets indexed on assemble
    assert con.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 2
    con.close()


def test_greenspace_downloads_when_zip_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(_common, "data_dir", lambda: tmp_path)
    called = {"n": 0}

    def fake_download(url: str, dest: Path) -> None:
        called["n"] += 1
        _make_greenspace_zip(dest)

    monkeypatch.setattr(greenspace, "download", fake_download)
    _connect().close()

    greenspace.extract(_ctx(tmp_path))
    assert called["n"] == 1  # download triggered because the zip was absent
    assert (tmp_path / "open_greenspace.parquet").exists()


# --- land cover ---


def _gpkg_in_zip(zip_path: Path, gdf: gpd.GeoDataFrame, arcname: str, *, layer: str | None = None) -> None:
    """Write `gdf` to a GeoPackage and pack it into a zip at `arcname` (mirrors the real bundles)."""
    with tempfile.TemporaryDirectory() as td:
        gpkg = Path(td) / "data.gpkg"
        gdf.to_file(gpkg, driver="GPKG", layer=layer) if layer else gdf.to_file(gpkg, driver="GPKG")
        with ZipFile(zip_path, "w") as z:
            z.write(gpkg, arcname=arcname)


def test_land_cover_missing_raises(tmp_path, monkeypatch):
    monkeypatch.setattr(_common, "data_dir", lambda: tmp_path)
    with pytest.raises(FileNotFoundError, match="Land Cover Map GeoPackage not found"):
        land_cover.extract(_ctx(tmp_path))


def test_land_cover_extracts_to_parquet(tmp_path, monkeypatch):
    monkeypatch.setattr(_common, "data_dir", lambda: tmp_path)
    gdf = gpd.GeoDataFrame(
        # two adjacent urban (20) tiles that should dissolve into one polygon, one suburban (21),
        # and a non-built-up class (10) that must be dropped
        {"gid": [1, 2, 3, 4], "_mode": [20, 20, 21, 10]},
        geometry=[
            Polygon([(0, 0), (100, 0), (100, 100), (0, 100)]),
            Polygon([(100, 0), (200, 0), (200, 100), (100, 100)]),
            Polygon([(200, 200), (300, 200), (300, 300), (200, 300)]),
            Polygon([(400, 400), (500, 400), (500, 500), (400, 500)]),
        ],
        crs="EPSG:27700",
    )
    _gpkg_in_zip(_raw(tmp_path) / LAND_COVER_ZIP, gdf, "lcm-2024.gpkg")
    _connect().close()

    land_cover.extract(_ctx(tmp_path))
    con = _read_parquet(tmp_path / "land_cover.parquet")
    cols = [d[0] for d in con.execute("SELECT * FROM t LIMIT 0").description]
    assert {"gid", "urban", "geom"} <= set(cols)
    # non-built-up class dropped; the two urban tiles dissolve to one polygon, suburban stays one
    assert con.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 2
    assert con.execute("SELECT COUNT(*) FROM t WHERE urban").fetchone()[0] == 1
    assert con.execute("SELECT COUNT(*) FROM t WHERE NOT urban").fetchone()[0] == 1
    con.close()


# --- roads ---


def test_roads_extracts_road_link_layer(tmp_path, monkeypatch):
    monkeypatch.setattr(_common, "data_dir", lambda: tmp_path)
    gdf = gpd.GeoDataFrame(
        {"id": ["R1", "R2"], "road_function": ["Local Road", "A Road"]},
        geometry=[LineString([(0, 0), (100, 100)]), LineString([(0, 100), (100, 0)])],
        crs="EPSG:27700",
    )
    # mirror the real bundle: a gpkg at Data/oproad_gb.gpkg with a 'road_link' layer
    _gpkg_in_zip(_raw(tmp_path) / ROADS_ZIP, gdf, "Data/oproad_gb.gpkg", layer="road_link")
    _connect().close()

    roads.extract(_ctx(tmp_path))  # zip cached → no download
    con = _read_parquet(tmp_path / "open_roads.parquet")
    cols = [d[0] for d in con.execute("SELECT * FROM t LIMIT 0").description]
    assert {"id", "road_function", "geom"} <= set(cols)  # geometry column normalised to 'geom'
    assert con.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 2
    con.close()


def test_rename_geom_column_normalises_geometry():
    con = _connect()
    # mimic real OS Open Roads, whose geometry column is named 'geometry'
    con.execute("CREATE TABLE open_roads AS SELECT 1 AS id, ST_Point(0, 0) AS geometry;")
    _common.rename_geom_column(con, "open_roads")
    cols = {d[0] for d in con.execute("SELECT * FROM open_roads LIMIT 0").description}
    assert "geom" in cols and "geometry" not in cols

    # already-'geom' tables are left untouched
    _common.rename_geom_column(con, "open_roads")
    assert "geom" in {d[0] for d in con.execute("SELECT * FROM open_roads LIMIT 0").description}
    con.close()


def test_extract_cached_extracts_reuses_and_refreshes(tmp_path):
    import os
    import time

    zp = tmp_path / "bundle.zip"
    with ZipFile(zp, "w") as z:
        z.writestr("Data/file.gpkg", b"v1")

    out = _common.extract_cached(zp, "Data/file.gpkg")
    assert out == tmp_path / "bundle" / "file.gpkg"
    assert out.read_bytes() == b"v1"

    # second call with an unchanged zip reuses the extracted file (no re-extract)
    mtime = out.stat().st_mtime
    assert _common.extract_cached(zp, "Data/file.gpkg").stat().st_mtime == mtime

    # a newer zip triggers re-extraction
    with ZipFile(zp, "w") as z:
        z.writestr("Data/file.gpkg", b"v2")
    os.utime(zp, (time.time() + 10, time.time() + 10))
    assert _common.extract_cached(zp, "Data/file.gpkg").read_bytes() == b"v2"


# --- streetlights (Overture infrastructure) ---


def test_streetlights_extracts_street_lamps(tmp_path, monkeypatch):
    """Integration: stream a tiny Overture bbox into the streetlights parquet (skipped if S3 down)."""
    _connect().close()
    # a small dense central-London bbox keeps the infrastructure stream manageable
    monkeypatch.setattr(streetlights, "STREETLIGHTS_BBOX", (-0.16, 51.50, -0.12, 51.52))
    try:
        streetlights.extract(_ctx(tmp_path))
    except Exception as e:  # noqa: BLE001 — network/S3 unavailable in this environment
        pytest.skip(f"Overture S3 unavailable: {e}")

    con = _read_parquet(tmp_path / "streetlights.parquet")
    cols = {d[0] for d in con.execute("SELECT * FROM t LIMIT 0").description}
    assert cols == {"streetlight_id", "geom", "h3r9_id", "bh350eef_id"}
    # street lamps exist in central London; geometry reprojected to BNG metres, every row has a h3 id
    assert con.execute("SELECT COUNT(*) FROM t").fetchone()[0] > 0
    assert con.execute("SELECT MIN(ST_X(geom)) FROM t").fetchone()[0] > 1000  # BNG metres, not lon/lat
    assert con.execute("SELECT COUNT(*) FROM t WHERE h3r9_id IS NULL").fetchone()[0] == 0
    con.close()


# --- CCTV (OSM man_made=surveillance via Overpass) ---


class _FakeOverpassResponse:
    """Stand-in for the Overpass requests.post response."""

    def __init__(self, elements):
        self._elements = elements

    def raise_for_status(self):
        pass

    def json(self):
        return {"elements": self._elements}


def test_cctv_extracts_surveillance_nodes(tmp_path, monkeypatch):
    """Overpass nodes are parsed to a BNG point + res-9 h3 id; nodes without coords are dropped."""
    _connect().close()
    elements = [
        {"type": "node", "id": 1, "lon": -0.094462, "lat": 51.517115, "tags": {"man_made": "surveillance"}},
        {"type": "node", "id": 2, "lon": -3.1791, "lat": 51.4816},
        {"type": "way", "id": 3},  # no lon/lat → dropped
    ]
    calls: list[dict] = []

    def fake_post(*args, **kwargs):
        calls.append(kwargs)
        return _FakeOverpassResponse(elements)

    monkeypatch.setattr(cctv.requests, "post", fake_post)

    cctv.extract(_ctx(tmp_path))
    # Overpass 406s the default python-requests UA, so a custom User-Agent must be sent
    user_agent = calls[0]["headers"]["User-Agent"]
    assert user_agent and "python-requests" not in user_agent
    con = _read_parquet(tmp_path / "cctv.parquet")
    cols = {d[0] for d in con.execute("SELECT * FROM t LIMIT 0").description}
    assert cols == {"cctv_id", "geom", "h3r9_id", "bh350eef_id"}  # schema mirrors streetlights

    # only the two nodes with coordinates survive; id carries the node/ prefix
    ids = {r[0] for r in con.execute("SELECT cctv_id FROM t").fetchall()}
    assert ids == {"node/1", "node/2"}
    # geometry reprojected to BNG metres, not left as lon/lat; every row gets a res-9 h3 id
    assert con.execute("SELECT MIN(ST_X(geom)) FROM t").fetchone()[0] > 1000
    assert con.execute("SELECT COUNT(*) FROM t WHERE h3r9_id IS NULL").fetchone()[0] == 0
    con.close()


def test_cctv_raises_when_no_nodes(tmp_path, monkeypatch):
    """An empty Overpass result raises (so the optional dataset is skipped rather than writing empty)."""
    monkeypatch.setattr(cctv.requests, "post", lambda *a, **k: _FakeOverpassResponse([]))
    with pytest.raises(RuntimeError, match="no CCTV"):
        cctv.extract(_ctx(tmp_path))


def test_overpass_query_uses_south_west_north_east_order():
    """The Overpass bbox is (south, west, north, east) = (ymin, xmin, ymax, xmax)."""
    q = cctv._overpass_query((-5.86, 49.75, 1.81, 56.0), "man_made=surveillance")
    assert '["man_made"="surveillance"]' in q
    assert "(49.75,-5.86,56.0,1.81)" in q


# --- NAPTAN transport stops ---

_NAPTAN_HEADER = (
    "ATCOCode,NaptanCode,CommonName,Street,Indicator,Bearing,LocalityName,Town,StopType,Status,"
    "Easting,Northing,Longitude,Latitude"
)


def _write_naptan_csv(path: Path) -> None:
    rows = [
        # active stops across categories; BCT→bus, MET→tram_metro, ZZZ (unknown)→other
        "0100A,bcode,Stop A,High St,o,N,Leeds,Leeds,BCT,active,430000,433000,-1.55,53.80",
        "0100C,mcode,Tram Stop,Tram Rd,,N,Leeds,Leeds,MET,active,430200,433200,-1.55,53.80",
        "0100D,xcode,Odd Stop,Odd Rd,,N,Leeds,Leeds,ZZZ,active,430300,433300,-1.55,53.80",
        # filtered out: inactive status, and a zero-coordinate (placeholder) stop
        "0100E,icode,Closed Stop,Old Rd,,N,Leeds,Leeds,BCT,inactive,430400,433400,-1.55,53.80",
        "0100F,ncode,No Coords,Nowhere,,N,Leeds,Leeds,BCT,active,0,0,0,0",
        # filtered out: national rail (access area, platform, entrance) — station_usage covers rail
        "0100B,rcode,Leeds Rail,Station Rd,,N,Leeds,Leeds,RLY,active,430100,433100,-1.55,53.80",
        "0100G,pcode,Leeds Platform,Station Rd,,N,Leeds,Leeds,RPL,active,430110,433110,-1.55,53.80",
        "0100H,ecode,Leeds Entrance,Station Rd,,N,Leeds,Leeds,RSE,active,430120,433120,-1.55,53.80",
    ]
    path.write_text("\n".join([_NAPTAN_HEADER, *rows]) + "\n")


def test_naptan_extracts_active_stops_and_categorises(tmp_path, monkeypatch):
    monkeypatch.setattr(_common, "data_dir", lambda: tmp_path)
    _write_naptan_csv(_raw(tmp_path) / "naptan.csv")
    _connect().close()

    naptan.extract(_ctx(tmp_path))  # cached CSV → no download
    con = _read_parquet(tmp_path / "naptan.parquet")
    cols = {d[0] for d in con.execute("SELECT * FROM t LIMIT 0").description}
    assert {"atco_code", "naptan_code", "name", "stop_type", "stop_category", "geom", "h3r9_id", "bh350eef_id"} <= cols

    # only the three active, non-rail stops with valid coordinates survive
    assert con.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 3

    cats = dict(con.execute("SELECT stop_type, stop_category FROM t").fetchall())
    assert cats == {"BCT": "bus", "MET": "tram_metro", "ZZZ": "other"}

    # every row gets a lowercase-hex resolution-9 H3 cell id
    h3 = con.execute("SELECT h3r9_id FROM t WHERE atco_code = '0100A'").fetchone()[0]
    assert h3 == h3.lower() and all(c in "0123456789abcdef" for c in h3)
    assert con.execute("SELECT COUNT(*) FROM t WHERE h3r9_id IS NULL").fetchone()[0] == 0

    # coordinates land in BNG metres (Easting/Northing passed straight through, no reprojection)
    east = con.execute("SELECT ST_X(geom) FROM t WHERE atco_code = '0100A'").fetchone()[0]
    assert east == pytest.approx(430000)
    con.close()


def test_download_naptan_uses_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(_common, "data_dir", lambda: tmp_path)
    cached = _raw(tmp_path) / "naptan.csv"
    _write_naptan_csv(cached)
    # a cached file is reused without hitting the network
    monkeypatch.setattr(naptan, "download", lambda *a, **k: pytest.fail("should not download"))
    assert naptan._download_naptan() == cached


def test_download_naptan_downloads_when_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(_common, "data_dir", lambda: tmp_path)
    urls: list[str] = []

    def fake_download(url, path):
        urls.append(url)
        _write_naptan_csv(path)

    monkeypatch.setattr(naptan, "download", fake_download)
    result = naptan._download_naptan()
    assert result == _raw(tmp_path) / "naptan.csv"
    assert urls == [data_source("naptan")["url"]]


# --- food outlets (FSA food hygiene) ---

_FHRS_HEADER = (
    "AddressLine1,AddressLine2,AddressLine3,AddressLine4,BusinessTypeID,BusinessType,FHRSID,BusinessName,"
    "ConfidenceInManagement,Hygiene,Latitude,LocalAuthorityName,Longitude,PostCode,RatingDate,"
    "RatingValue,SchemeType,Structural"
)


def _write_fhrs_csv(path: Path) -> None:
    rows = [
        # England takeaway (FHRS, valid coords) → kept
        "88 Wood Street,London,,,7844,Takeaway/sandwich shop,1,88 Beans,0,0,51.517115,City of London,-0.094462,EC2V 7DA,2025-04-11,5,FHRS,0",
        # Wales takeaway (FHRS) → kept
        "1 High St,Cardiff,,,7844,Takeaway/sandwich shop,2,Cardiff Kebab,5,5,51.4816,Cardiff,-3.1791,CF10 1AA,2024-01-01,4,FHRS,5",
        # England restaurant (BusinessTypeID 1, in the food & drink set) → kept
        "10 Strand,London,,,1,Restaurant/Cafe/Canteen,5,Posh Restaurant,0,0,51.5,Westminster,-0.1,WC2R 1AA,2024-01-01,5,FHRS,0",
        # Scotland (FHIS scheme) → dropped
        "1 Royal Mile,Edinburgh,,,7844,Takeaway/sandwich shop,3,Edin Chippy,,,55.9533,Edinburgh,-3.1883,EH1 1AA,2024-01-01,Pass,FHIS,",
        # Northern Ireland (BT postcode) → dropped
        "1 Falls Rd,Belfast,,,7844,Takeaway/sandwich shop,4,Belfast Bites,0,0,54.5973,Belfast,-5.9301,BT12 4PD,2024-01-01,5,FHRS,0",
        # retailer (BusinessTypeID 4613, not a food & drink venue) → dropped
        "20 Oxford St,London,,,4613,Retailers - other,6,Corner Shop,0,0,51.515,Westminster,-0.14,W1D 1AA,2024-01-01,5,FHRS,0",
        # E&W takeaway but no geocode → dropped
        "3 High St,Leeds,,,7844,Takeaway/sandwich shop,7,No Geo Takeaway,0,0,,Leeds,,LS1 1AA,2024-01-01,5,FHRS,0",
    ]
    path.write_text("\n".join([_FHRS_HEADER, *rows]) + "\n")


def test_food_outlets_extracts_england_and_wales_food_venues(tmp_path, monkeypatch):
    monkeypatch.setattr(_common, "data_dir", lambda: tmp_path)
    _write_fhrs_csv(_raw(tmp_path) / "fhrs_all_en-GB.csv")
    _connect().close()

    food_outlets.extract(_ctx(tmp_path))  # cached CSV → no download
    con = _read_parquet(tmp_path / "food_outlets.parquet")
    cols = {d[0] for d in con.execute("SELECT * FROM t LIMIT 0").description}
    assert {
        "fhrsid",
        "business_name",
        "business_type",
        "postcode",
        "rating_value",
        "geom",
        "h3r9_id",
        "bh350eef_id",
    } <= cols
    # address + all component scores dropped; rating_value is the only hygiene field kept (plus postcode)
    assert {"address", "hygiene_score", "structural_score", "confidence_score"}.isdisjoint(cols)

    # the two E&W takeaways + the E&W restaurant survive; Scotland FHIS, NI BT, retailer, no-geo dropped
    ids = {r[0] for r in con.execute("SELECT fhrsid FROM t").fetchall()}
    assert ids == {1, 2, 5}
    # business_type is carried through (both food & drink types present)
    types = {r[0] for r in con.execute("SELECT DISTINCT business_type FROM t").fetchall()}
    assert types == {"Takeaway/sandwich shop", "Restaurant/Cafe/Canteen"}

    # geometry reprojected to BNG metres; every row gets a res-9 h3 id
    assert con.execute("SELECT MIN(ST_X(geom)) FROM t").fetchone()[0] > 1000  # BNG metres, not lon/lat
    h3 = con.execute("SELECT h3r9_id FROM t WHERE fhrsid = 1").fetchone()[0]
    assert h3 == h3.lower() and all(c in "0123456789abcdef" for c in h3)
    assert con.execute("SELECT COUNT(*) FROM t WHERE h3r9_id IS NULL").fetchone()[0] == 0
    con.close()


def test_download_fhrs_uses_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(_common, "data_dir", lambda: tmp_path)
    cached = _raw(tmp_path) / "fhrs_all_en-GB.csv"
    _write_fhrs_csv(cached)
    monkeypatch.setattr(food_outlets, "download", lambda *a, **k: pytest.fail("should not download"))
    assert food_outlets._download_fhrs() == cached


def test_download_fhrs_downloads_when_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(_common, "data_dir", lambda: tmp_path)
    urls: list[str] = []

    def fake_download(url, path):
        urls.append(url)
        _write_fhrs_csv(path)

    monkeypatch.setattr(food_outlets, "download", fake_download)
    result = food_outlets._download_fhrs()
    assert result == _raw(tmp_path) / "fhrs_all_en-GB.csv"
    assert urls == [data_source("food_outlets")["url"]]


# --- retail centres ---


def test_retail_centres_missing_raises(tmp_path, monkeypatch):
    monkeypatch.setattr(_common, "data_dir", lambda: tmp_path)
    with pytest.raises(FileNotFoundError, match="Retail Centre Boundaries GeoPackage not found"):
        retail_centres.extract(_ctx(tmp_path))


def test_retail_centres_extracts_and_reprojects(tmp_path, monkeypatch):
    monkeypatch.setattr(_common, "data_dir", lambda: tmp_path)
    gdf = gpd.GeoDataFrame(
        {
            "RC_ID": ["RC1", "RC2"],
            "RC_Name": ["Centre A", "Centre B"],
            "Classification": ["Regional Centre", "Local Centre"],
            "Country": ["England", "England"],
            "Region_NM": ["Yorkshire", "Yorkshire"],
            "H3_count": [10, 3],
            "Retail_N": [100, 20],
            "Area_km2": [0.8, 0.2],
        },
        # the GeoDS product is supplied in WGS-84 (lon/lat); use UK coordinates so the
        # reprojection to BNG lands in a valid range
        geometry=[
            Polygon([(-1.5, 53.8), (-1.4, 53.8), (-1.4, 53.9), (-1.5, 53.9)]),
            Polygon([(-1.3, 53.7), (-1.2, 53.7), (-1.2, 53.8)]),
        ],
        crs="EPSG:4326",
    )
    gdf.to_file(_raw(tmp_path) / data_source("retail_centres")["gpkg"], driver="GPKG")
    _connect().close()

    retail_centres.extract(_ctx(tmp_path))
    con = _read_parquet(tmp_path / "retail_centres.parquet")
    cols = {d[0] for d in con.execute("SELECT * FROM t LIMIT 0").description}
    assert {"rc_id", "rc_name", "classification", "geom"} <= cols  # columns lower-cased, geom indexable
    assert con.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 2
    # geometry reprojected to BNG metres (eastings ~400-500 km), not left as lon/lat degrees
    assert con.execute("SELECT MIN(ST_XMin(geom)) FROM t").fetchone()[0] > 1000
    con.close()


# --- hotspot hexes ---


def test_hotspots_missing_raises(tmp_path, monkeypatch):
    monkeypatch.setattr(hotspots, "data_dir", lambda: tmp_path)
    with pytest.raises(FileNotFoundError, match="hotspot hexes not found"):
        hotspots.extract(_ctx(tmp_path))


def test_hotspots_extracts_keyed_by_spatial_id(tmp_path, monkeypatch):
    """The supplied GeoParquet is already BNG, so the extract only renames the hex id to spatial_id —
    the key every hotspot relation (and its consumers) joins on."""
    monkeypatch.setattr(hotspots, "data_dir", lambda: tmp_path)
    source = tmp_path / data_source("hotspots")["path"]
    source.parent.mkdir(parents=True, exist_ok=True)
    gpd.GeoDataFrame(
        {"hex_index": ["hex_1", "hex_2"], "pfa": ["West Yorkshire", "West Yorkshire"]},
        geometry=[
            Polygon([(420000, 430000), (420350, 430000), (420350, 430350), (420000, 430350)]),
            Polygon([(430000, 440000), (430350, 440000), (430350, 440350), (430000, 440350)]),
        ],
        crs="EPSG:27700",
    ).to_parquet(source)
    _connect().close()  # skip early if extensions unavailable

    hotspots.extract(_ctx(tmp_path))

    con = _read_parquet(tmp_path / "hotspots.parquet")
    assert con.execute("SELECT spatial_id, pfa FROM t ORDER BY spatial_id").fetchall() == [
        ("hex_1", "West Yorkshire"),
        ("hex_2", "West Yorkshire"),
    ]
    # geometry carried through as BNG metres (no reprojection)
    assert con.execute("SELECT MIN(ST_XMin(geom)) FROM t").fetchone()[0] == pytest.approx(420000)
    con.close()


# --- schools / isochrones ---

_SQUARE_ROADS = """
    CREATE TABLE open_roads AS SELECT * FROM (VALUES
        ('A','B',100.0, ST_GeomFromText('LINESTRING(0 0,100 0)')),
        ('B','C',100.0, ST_GeomFromText('LINESTRING(100 0,100 100)')),
        ('C','D',100.0, ST_GeomFromText('LINESTRING(100 100,0 100)')),
        ('D','A',100.0, ST_GeomFromText('LINESTRING(0 100,0 0)'))
    ) AS t(start_node, end_node, length, geom);
"""

_GIAS_HEADER = (
    "urn,establishmentnumber,establishmentname,typeofestablishment_code,typeofestablishment_name,"
    "establishmentstatus_code,phaseofeducation_code,phaseofeducation_name,statutorylowage,statutoryhighage,"
    "schoolcapacity,postcode,urbanrural_code,districtadministrative_code,msoa_code,lsoa_code,easting,northing,gor_code"
)


def _write_gias_csv(path: Path) -> None:
    rows = [
        "1,1,School A,1,Community,1,4,Secondary,11,18,500,LS1 1AA,A1,E08000035,E02,E01,10,10,D",
        "2,2,Closed School,1,Community,2,4,Secondary,11,18,500,LS1 1AB,A1,E08000035,E02,E01,50,50,D",  # status 2
        "7,7,Proposed School,1,Community,4,4,Secondary,11,18,500,LS1 1AF,A1,E08000035,E02,E01,60,60,D",  # status 4
        "3,3,Primary School,1,Community,1,2,Primary,4,11,300,LS1 1AC,A1,E08000035,E02,E01,20,20,D",  # oldest 11
        "4,4,Middle School,1,Community,1,3,Middle deemed primary,8,12,400,LS1 1AE,A1,E08000035,E02,E01,25,25,D",  # 12
        # status 3, open but proposed to close, is still open
        "5,5,All-through School,1,Community,3,7,All-through,4,18,900,LS1 1AD,A1,E08000035,E02,E01,30,30,D",
        # a Welsh establishment has no phase or ages in GIAS, so it is dropped only if named as a primary/nursery
        "6,6,Ysgol Gynradd Amlwch,30,Welsh establishment,1,0,Not applicable,,,,LL68 9DU,A1,W06000001,W02,W01,40,40,W",
        "8,8,Ysgol Uwchradd Caergybi,30,Welsh establishment,1,0,Not applicable,,,,LL65 1NP,A1,W06000001,W02,W01,45,45,W",
    ]
    path.write_text("\n".join([_GIAS_HEADER, *rows]) + "\n")


def _write_square_roads_parquet(path: Path) -> None:
    """Materialise the synthetic square road network as an open_roads parquet (schools' dependency)."""
    con = _connect()
    con.execute(_SQUARE_ROADS)
    write_geoparquet(con, "SELECT * FROM open_roads", path)
    con.close()


def test_walk_isochrones_is_convex_hull_of_reachable_nodes():
    # square graph; a school by node A reaches all four corners within the radius
    edges = pd.DataFrame({"start_node": ["A", "B", "C", "D"], "end_node": ["B", "C", "D", "A"], "length": [100.0] * 4})
    nodes = pd.DataFrame({"node": ["A", "B", "C", "D"], "x": [0, 100, 100, 0], "y": [0, 0, 100, 100]})
    pts = pd.DataFrame({"x": [10.0], "y": [10.0]})

    geoms = schools._walk_isochrones(edges, nodes, pts, radius=1000)
    assert len(geoms) == 1
    assert geoms[0].area == 100 * 100  # convex hull of the four corners


@pytest.mark.parametrize(
    ("name", "is_primary"),
    [
        ("Ysgol Gynradd Amlwch", True),  # Cynradd, soft-mutated after "Ysgol"
        ("Ysgol Feithrin Cogan", True),  # Meithrin, soft-mutated
        ("Cogan Nursery School", True),
        ("Groes Primary School", True),
        ("Abernant C.P. School", True),  # county primary
        ("Ferryside VCP", True),  # voluntary controlled primary
        ("Brynaman C P School", True),
        ("Bedwas Infant School", True),
        ("Cwmaber Junior School", True),
        ("Ysgol Babanod Glan Conwy", True),
        ("Ysgol Iau Bodffordd", True),
        ("Ysgol Minafon 3-11 Community School", True),
        ("Ely and Caerau Children's Centre", True),
        ("Ysgol Uwchradd Caergybi", False),  # secondary
        ("Ysgol Gyfun Gymraeg Glantaf", False),  # comprehensive
        ("Cardiff High School", False),
        ("Ysgol Pen Coch", False),  # special
        ("Ysgol Melyd", False),  # a primary with nothing in its name to go on: a known gap
    ],
)
def test_welsh_primary_name_pattern(name, is_primary):
    matched = duckdb.sql("SELECT regexp_matches($1, $2, 'i')", params=[name, schools.WELSH_PRIMARY_NAME_PATTERN])
    assert matched.fetchall() == [(is_primary,)]


def test_download_gias_uses_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(_common, "data_dir", lambda: tmp_path)
    cached = _raw(tmp_path) / "edubasealldata20990101.csv"
    _write_gias_csv(cached)
    # a cached file is reused without hitting the network
    monkeypatch.setattr(schools, "download", lambda *a, **k: pytest.fail("should not download"))
    assert schools._download_gias() == cached


def test_download_gias_downloads_dated_url(tmp_path, monkeypatch):
    monkeypatch.setattr(_common, "data_dir", lambda: tmp_path)
    urls: list[str] = []

    def fake_download(url, path):
        urls.append(url)
        _write_gias_csv(path)

    monkeypatch.setattr(schools, "download", fake_download)
    today = date.today().strftime("%Y%m%d")
    result = schools._download_gias()
    assert result == _raw(tmp_path) / f"edubasealldata{today}.csv"
    assert urls == [f"https://ea-edubase-api-prod.azurewebsites.net/edubase/downloads/public/edubasealldata{today}.csv"]


def test_download_gias_falls_back_to_yesterday(tmp_path, monkeypatch):
    monkeypatch.setattr(_common, "data_dir", lambda: tmp_path)
    yesterday = (date.today() - timedelta(days=1)).strftime("%Y%m%d")

    def fake_download(url, path):
        if yesterday not in url:
            raise requests.HTTPError("not published yet")
        _write_gias_csv(path)

    monkeypatch.setattr(schools, "download", fake_download)
    assert schools._download_gias() == _raw(tmp_path) / f"edubasealldata{yesterday}.csv"


def test_download_gias_failure_raises(tmp_path, monkeypatch):
    monkeypatch.setattr(_common, "data_dir", lambda: tmp_path)
    monkeypatch.setattr(schools, "download", MagicMock(side_effect=requests.ConnectionError("offline")))
    with pytest.raises(FileNotFoundError, match="Could not download the GIAS"):
        schools._download_gias()


def test_schools_requires_open_roads_parquet(tmp_path, monkeypatch):
    monkeypatch.setattr(_common, "data_dir", lambda: tmp_path)
    _write_gias_csv(_raw(tmp_path) / "edubasealldata20990101.csv")
    # no open_roads.parquet in the staging dir → schools cannot build isochrones
    with pytest.raises(RuntimeError, match="require the open_roads parquet"):
        schools.extract(_ctx(tmp_path))


def test_schools_builds_isochrones(tmp_path, monkeypatch):
    monkeypatch.setattr(_common, "data_dir", lambda: tmp_path)
    _write_gias_csv(_raw(tmp_path) / "edubasealldata20990101.csv")
    _connect().close()
    _write_square_roads_parquet(tmp_path / "open_roads.parquet")

    schools.extract(_ctx(tmp_path))
    con = _read_parquet(tmp_path / "schools.parquet")
    cols = {d[0] for d in con.execute("SELECT * FROM t LIMIT 0").description}
    assert {"urn", "geom", "isochrone", "isochrone_area_km2"} <= cols
    # H3 cell ids (resolutions 8-11) derived from the school location
    assert {"h3r9_id", "bh350eef_id"} <= cols
    assert con.execute("SELECT COUNT(*) FROM t WHERE h3r9_id IS NULL").fetchone()[0] == 0
    # schools not currently open and those with no pupil over 12 are dropped; an all-through school has a secondary
    # cohort so it stays; in Wales the primary (Ysgol Gynradd) goes and the secondary (Ysgol Uwchradd) stays
    names = {r[0] for r in con.execute("SELECT establishmentname FROM t").fetchall()}
    assert names == {"School A", "All-through School", "Ysgol Uwchradd Caergybi"}
    # the isochrone is a polygon with positive area (the reachable square)
    assert con.execute("SELECT DISTINCT ST_GeometryType(isochrone) FROM t").fetchall() == [("POLYGON",)]
    assert con.execute("SELECT MIN(isochrone_area_km2) FROM t").fetchone()[0] > 0
    con.close()


# --- IMD (English IoD + Welsh WIMD) ---


def _write_iod_csv(path: Path) -> None:
    import csv

    # csv.writer quotes fields containing commas (some IoD column names contain a comma); seven
    # trailing values cover the seven domain score columns kept in IMD_COLUMNS
    n_scores = len(imd.IMD_COLUMNS) - 5  # minus spatial_id, lad24cd, lad24nm, imd_score, imd_rank
    rows = [
        ["E01000001", "E09000001", "City of London", 5.0, 100, *([0.1] * n_scores)],
        ["E01000002", "E09000001", "City of London", 15.0, 50, *([0.2] * n_scores)],
        ["E01000003", "E09000001", "City of London", 25.0, 10, *([0.3] * n_scores)],
    ]
    with open(path, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(list(imd.IMD_COLUMNS))  # original long IoD column names
        writer.writerows(rows)


def _write_wimd_ods(path: Path) -> None:
    # WIMD "Data" sheet: three preamble rows, then headers, then one row per LSOA. Higher score = more
    # deprived (same convention as the English IoD).
    wimd = pd.DataFrame(
        {
            "LSOA code": ["W01000001", "W01000002", "W01000003"],
            "LSOA name": ["A", "B", "C"],
            "Local Authority name": ["Cardiff", "Cardiff", "Swansea"],
            "WIMD 2025": [10.0, 20.0, 30.0],
            "Income": [1.0, 2.0, 3.0],
            "Employment": [1.0, 2.0, 3.0],
            "Education": [1.0, 2.0, 3.0],
            "Health": [1.0, 2.0, 3.0],
            "Community Safety": [1.0, 2.0, 3.0],
            "Physical Environment": [1.0, 2.0, 3.0],
            "Access to Services": [1.0, 2.0, 3.0],
            "Housing": [1.0, 2.0, 3.0],
        }
    )
    # odfpy writes the .ods the WIMD loader reads back with engine="odf"; pandas' own annotation
    # lists only the xlsx writers, hence the suppression.
    wimd.to_excel(path, sheet_name="Data", startrow=3, index=False, engine="odf")  # ty:ignore[invalid-argument-type]


def test_imd_england_downloads_when_missing(tmp_path, monkeypatch):
    # with no cached CSV present, the English loader fetches it via download (here faked)
    monkeypatch.setattr(_common, "data_dir", lambda: tmp_path)
    monkeypatch.setattr(imd, "download", lambda url, path: _write_iod_csv(path))
    monkeypatch.setattr(imd, "_imd_wales", lambda *a, **k: pd.DataFrame(columns=list(imd.IMD_COLUMNS.values())))
    _connect().close()

    imd.extract(_ctx(tmp_path))
    con = _read_parquet(tmp_path / "imd_scores_pct.parquet")
    assert con.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 3
    assert (_raw(tmp_path) / data_source("imd")["csv"]).exists()  # the (faked) download was cached
    con.close()


def test_imd_extracts_per_lsoa_percentiles(tmp_path, monkeypatch):
    monkeypatch.setattr(_common, "data_dir", lambda: tmp_path)
    # isolate the English path; the Welsh merge is covered separately
    monkeypatch.setattr(imd, "_imd_wales", lambda *a, **k: pd.DataFrame(columns=list(imd.IMD_COLUMNS.values())))
    _write_iod_csv(_raw(tmp_path) / "File_7_IoD2025_All_Ranks_Scores_Deciles_Population_Denominators.csv")
    _connect().close()

    imd.extract(_ctx(tmp_path))
    con = _read_parquet(tmp_path / "imd_scores_pct.parquet")
    cols = {d[0] for d in con.execute("SELECT * FROM t LIMIT 0").description}
    assert {"spatial_id", "imd_rank", "imd_score", "income", "crime"} <= cols
    # the English sub-domains are dropped (Wales has no equivalent)
    assert {"idac", "idaop", "cyp", "indoors", "outdoors"}.isdisjoint(cols)
    assert con.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 3

    # scores become percentile ranks in (0, 1]; the three distinct imd_scores → 1/3, 2/3, 1
    scores = [r[0] for r in con.execute("SELECT imd_score FROM t ORDER BY spatial_id").fetchall()]
    assert scores == pytest.approx([1 / 3, 2 / 3, 1.0])
    # imd_rank is passed through unchanged (not percentiled)
    ranks = [r[0] for r in con.execute("SELECT imd_rank FROM t ORDER BY spatial_id").fetchall()]
    assert ranks == [100, 50, 10]
    con.close()


def test_imd_merges_england_and_wales(tmp_path, monkeypatch):
    monkeypatch.setattr(_common, "data_dir", lambda: tmp_path)
    _write_iod_csv(_raw(tmp_path) / "File_7_IoD2025_All_Ranks_Scores_Deciles_Population_Denominators.csv")
    _write_wimd_ods(_raw(tmp_path) / data_source("wimd")["ods"])
    # the Welsh LA-name→code lookup reads the lad boundary parquet; without it lad24cd is just null
    _connect().close()

    imd.extract(_ctx(tmp_path))
    con = _read_parquet(tmp_path / "imd_scores_pct.parquet")
    # 3 English + 3 Welsh LSOAs, one shared column set
    assert con.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 6
    assert con.execute("SELECT COUNT(*) FROM t WHERE spatial_id LIKE 'W%'").fetchone()[0] == 3

    # Welsh percentiles are ranked within Wales (higher score = more deprived); most-deprived → imd_rank 1
    wales = con.execute("SELECT imd_score, imd_rank, bhs FROM t WHERE spatial_id = 'W01000003'").fetchone()
    assert wales[0] == pytest.approx(1.0)  # highest WIMD score in Wales → top percentile
    assert wales[1] == 1  # …and rank 1 (most deprived)
    assert wales[2] == pytest.approx(1.0)  # bhs = mean(Access, Housing) percentile, also highest
    con.close()


def test_imd_welsh_lad_codes_from_boundary_parquet(tmp_path):
    """When the lad boundary parquet is present, Welsh rows get their lad24cd looked up by LA name."""
    con = _connect()
    con.execute(
        "CREATE TABLE lad AS SELECT * FROM (VALUES "
        "('W06000015','Cardiff'),('W06000011','Swansea')) AS t(spatial_id, lad24nm);"
    )
    write_geoparquet(con, "SELECT * FROM lad", tmp_path / "local_authority_districts.parquet")
    con.close()

    codes = imd._welsh_lad_codes(_ctx(tmp_path))
    assert codes == {"Cardiff": "W06000015", "Swansea": "W06000011"}
    # absent parquet → empty mapping (lad24cd left null)
    assert imd._welsh_lad_codes(_ctx(tmp_path / "empty")) == {}


# --- orchestrator: extract / transform ---


def test_run_extract_skips_cached_unless_rebuild(tmp_path):
    """run_extract keeps a dataset whose parquet exists when rebuild=False, and re-runs when True."""
    calls: list[str] = []

    def fake_extract(ctx):
        calls.append("ran")
        ctx.parquet("d").write_bytes(b"x")

    ds = Dataset(name="d", table="d", extract=fake_extract)
    ctx = _ctx(tmp_path)

    # absent → runs
    data_pipeline.run_extract([ds], ctx, rebuild=False)
    assert calls == ["ran"]
    # present + rebuild False → skipped
    data_pipeline.run_extract([ds], ctx, rebuild=False)
    assert calls == ["ran"]
    # present + rebuild True → re-runs
    data_pipeline.run_extract([ds], ctx, rebuild=True)
    assert calls == ["ran", "ran"]


def test_run_extract_optional_failure_is_skipped_required_propagates(tmp_path):
    ctx = _ctx(tmp_path)
    boom = Dataset(name="opt", table="opt", extract=MagicMock(side_effect=RuntimeError("nope")), optional=True)
    data_pipeline.run_extract([boom], ctx, rebuild=False)  # optional → swallowed

    required = Dataset(name="req", table="req", extract=MagicMock(side_effect=RuntimeError("nope")), optional=False)
    with pytest.raises(RuntimeError, match="nope"):
        data_pipeline.run_extract([required], ctx, rebuild=False)


def test_run_transform_caches_outputs_and_skips_unless_rebuild(tmp_path, monkeypatch):
    """run_transform writes each node's output parquet (not the imported inputs). A second run skips
    nodes whose output parquet already exist (build fn not re-called); ``rebuild`` forces re-execution."""
    con = _connect()
    write_geoparquet(con, "SELECT 1 AS spatial_id, ST_Point(0, 0) AS geom", tmp_path / "req_geom.parquet")
    con.close()

    datasets = (Dataset(name="req_geom", table="req_geom", extract=lambda ctx: None, optional=False),)
    monkeypatch.setattr(data_pipeline, "DATASETS", datasets)

    # stand-in transform steps: each creates the relations it declares as outputs; the overlap/retail
    # steps have no outputs here (so the imported input is never re-written by the transform phase)
    calls: Counter[str] = Counter()

    def fake_step(name, *output_names, depends_on=()):
        def build(con, replace):
            calls[name] += 1
            for out in output_names:
                con.execute(f'CREATE TABLE "{out}" AS SELECT 1 AS spatial_id, 2 AS v')

        return TransformStep(
            name=name, build=build, outputs=lambda con: list(output_names), grid=Grid.H3, depends_on=depends_on
        )

    steps = (
        fake_step("crime_counts", "h3r8_crime_counts"),
        fake_step("geo_lookups", *(f"h3r8_{key}_lookup" for key in GEOGRAPHY_MAPPINGS), depends_on=("crime_counts",)),
        fake_step("overlap_lookups", depends_on=("crime_counts",)),
        fake_step("retail_centre_lookups", depends_on=("crime_counts",)),
        fake_step("geogs", "h3r8_geogs", depends_on=("geo_lookups", "overlap_lookups", "retail_centre_lookups")),
    )
    monkeypatch.setattr(data_pipeline, "STEPS", steps)

    tdir = tmp_path / "transform"
    tdir.mkdir()

    data_pipeline.run_transform(tmp_path, tdir, list(ALL_GRIDS))
    assert (tdir / "h3r8_crime_counts.parquet").exists()  # crime_counts step (now in transform) wrote its output
    assert (tdir / "h3r8_geogs.parquet").exists()  # geogs step wrote its output
    assert (tdir / "h3r8_lad24cd_lookup.parquet").exists()  # a derived lookup is written
    assert not (tdir / "req_geom.parquet").exists()  # imported inputs are not written by transform
    assert calls["crime_counts"] == 1 and calls["geo_lookups"] == 1 and calls["geogs"] == 1

    data_pipeline.run_transform(tmp_path, tdir, list(ALL_GRIDS))  # outputs present → skipped (reloaded)
    assert calls["crime_counts"] == 1 and calls["geo_lookups"] == 1 and calls["geogs"] == 1

    data_pipeline.run_transform(tmp_path, tdir, list(ALL_GRIDS), rebuild=True)  # forced → rebuilt
    assert calls["crime_counts"] == 2 and calls["geo_lookups"] == 2 and calls["geogs"] == 2


# --- sync (Azure Blob reconcile) -------------------------------------------------------------------

import os  # noqa: E402
from datetime import UTC, datetime  # noqa: E402
from io import BytesIO  # noqa: E402

from safer_streets_core.file_storage import SRC_MTIME_KEY, UpdatePolicy  # noqa: E402


class _FakeBlobStorage:
    """Offline stand-in for AzureBlobStorage holding blobs as {name: (bytes, last_modified, metadata)}.

    write_file stamps last-modified with a monotonically increasing time (mirroring Azure setting it to
    the moment of upload) and records the source file's mtime under SRC_MTIME_KEY (as AzureBlobStorage
    does), so blob_mtime() reflects content time rather than upload time.
    """

    def __init__(self):
        self.blobs: dict[str, tuple[bytes, datetime, dict[str, str]]] = {}
        self._clock = 1000.0

    def _now(self) -> datetime:
        self._clock += 10.0
        return datetime.fromtimestamp(self._clock, tz=UTC)

    def put(self, name: str, data: bytes, ts: float) -> None:
        # a pre-existing remote blob: its source mtime is the time it was created
        self.blobs[name] = (data, datetime.fromtimestamp(ts, tz=UTC), {SRC_MTIME_KEY: str(ts)})

    def list(self, startswith=None):
        return [n for n in self.blobs if startswith is None or n.startswith(startswith)]

    def read(self, filename: str) -> BytesIO:
        return BytesIO(self.blobs[filename][0])

    def metadata(self, filename: str):
        if filename not in self.blobs:
            return None
        _, last_modified, metadata = self.blobs[filename]
        return MagicMock(last_modified=last_modified, metadata=metadata)

    def write_file(
        self, root_path: Path, filename: str, *, overwrite: bool = False, metadata: dict[str, str] | None = None
    ) -> bool:
        src = root_path / filename
        meta = {SRC_MTIME_KEY: str(src.stat().st_mtime), **(metadata or {})}
        self.blobs[filename] = (src.read_bytes(), self._now(), meta)
        return True

    def needs_update(self, root_path: Path, filename: str, policy: UpdatePolicy) -> bool:
        return filename not in self.blobs  # only the IGNORE branch is exercised here

    # satisfy the protocol
    def delete_file(self, filename: str) -> bool:
        raise NotImplementedError()

    def write_buffer(self, data: BytesIO, name: str):
        raise NotImplementedError()


def _sync_dirs(monkeypatch, tmp_path: Path) -> tuple[Path, Path]:
    edir, tdir = tmp_path / "extract", tmp_path / "transform"
    edir.mkdir()
    tdir.mkdir()
    monkeypatch.setattr(data_pipeline, "extract_dir", lambda: edir)
    monkeypatch.setattr(data_pipeline, "transform_dir", lambda: tdir)
    return edir, tdir


def _write_local(path: Path, data: bytes, mtime: float) -> None:
    path.write_bytes(data)
    os.utime(path, (mtime, mtime))


def test_sync_newer_uploads_local_only_and_is_idempotent(monkeypatch, tmp_path):
    edir, _ = _sync_dirs(monkeypatch, tmp_path)
    _write_local(edir / "a.parquet", b"local", mtime=5000.0)
    storage = _FakeBlobStorage()

    up, down, skipped = data_pipeline._sync_newer(storage, tmp_path)
    assert (up, down, skipped) == (1, 0, 0)
    assert storage.blobs["extract/a.parquet"][0] == b"local"

    # mtime was aligned to the new blob's, so a second run sees them in sync
    up, down, skipped = data_pipeline._sync_newer(storage, tmp_path)
    assert (up, down, skipped) == (0, 0, 1)


def test_sync_newer_downloads_remote_only(monkeypatch, tmp_path):
    edir, _ = _sync_dirs(monkeypatch, tmp_path)
    storage = _FakeBlobStorage()
    storage.put("extract/b.parquet", b"remote", ts=6000.0)

    up, down, skipped = data_pipeline._sync_newer(storage, tmp_path)
    assert (up, down, skipped) == (0, 1, 0)
    assert (edir / "b.parquet").read_bytes() == b"remote"
    assert (edir / "b.parquet").stat().st_mtime == 6000.0  # stamped with remote time


def test_sync_newer_picks_the_newer_side(monkeypatch, tmp_path):
    edir, tdir = _sync_dirs(monkeypatch, tmp_path)
    storage = _FakeBlobStorage()

    # local newer → upload
    _write_local(edir / "loc.parquet", b"new-local", mtime=9000.0)
    storage.put("extract/loc.parquet", b"old-remote", ts=8000.0)
    # remote newer → download
    _write_local(tdir / "rem.parquet", b"old-local", mtime=8000.0)
    storage.put("transform/rem.parquet", b"new-remote", ts=9000.0)

    up, down, skipped = data_pipeline._sync_newer(storage, tmp_path)
    assert (up, down, skipped) == (1, 1, 0)
    assert storage.blobs["extract/loc.parquet"][0] == b"new-local"
    assert (tdir / "rem.parquet").read_bytes() == b"new-remote"


def test_sync_upload_ignore_skips_existing(monkeypatch, tmp_path):
    edir, _ = _sync_dirs(monkeypatch, tmp_path)
    _write_local(edir / "a.parquet", b"a", mtime=5000.0)
    _write_local(edir / "b.parquet", b"b", mtime=5000.0)
    storage = _FakeBlobStorage()
    storage.put("extract/a.parquet", b"a-remote", ts=4000.0)  # already exists → skipped under IGNORE

    up, skipped = data_pipeline._sync_upload(storage, tmp_path, UpdatePolicy.IGNORE)
    assert (up, skipped) == (1, 1)
    assert storage.blobs["extract/b.parquet"][0] == b"b"
    assert storage.blobs["extract/a.parquet"][0] == b"a-remote"  # untouched


def test_sync_includes_the_root_index_parquet(monkeypatch, tmp_path):
    """The index.parquet catalogue at the data_dir() root is synced by its bare name, both ways."""
    edir, _ = _sync_dirs(monkeypatch, tmp_path)
    storage = _FakeBlobStorage()

    # local-only index → uploaded under its bare name (no extract/ or transform/ prefix)
    _write_local(tmp_path / "index.parquet", b"local-index", mtime=5000.0)
    up, down, skipped = data_pipeline._sync_newer(storage, tmp_path)
    assert (up, down, skipped) == (1, 0, 0)
    assert storage.blobs["index.parquet"][0] == b"local-index"

    # remote newer → downloaded back to the root
    storage.put("index.parquet", b"new-remote-index", ts=9000.0)
    up, down, skipped = data_pipeline._sync_newer(storage, tmp_path)
    assert (up, down, skipped) == (0, 1, 0)
    assert (tmp_path / "index.parquet").read_bytes() == b"new-remote-index"


@pytest.mark.parametrize(
    "name",
    [
        "extract/hotspots.parquet",  # the hexes themselves
        "transform/hotspots_geogs.parquet",  # a relation keyed on the unit
        "transform/hotspots_lad24cd_lookup.parquet",
        "transform/hotspots_crime_counts.parquet",  # counts aggregated onto the unit
        "transform/hotspots_streetlight_counts.parquet",
        "transform/hotspots_descriptions.parquet",  # names the hexes: as confidential as the hexes
    ],
)
def test_local_only_names_are_recognised(name):
    assert is_local_only(name)


@pytest.mark.parametrize(
    "name",
    ["extract/crime_data.parquet", "transform/h3r9_geogs.parquet", "transform/h3r9_crime_counts.parquet"],
)
def test_shareable_names_are_not_local_only(name):
    assert not is_local_only(name)


def test_every_relation_on_the_hotspot_unit_is_excluded():
    """The exclusion follows from the naming convention rather than from a list of table names.

    Every relation is ``{grid key}_{dataset}``, so anything minted on the hotspot unit is caught
    whatever a future step decides to call it — which is the property that keeps confidential data out
    of the container without this module being edited each time. The pre-convention shape (the counts
    trailing the unit) is still in the container and on machines, so it must stay excluded too.
    """
    from safer_streets_tooling.transform.base import relation
    from safer_streets_tooling.transform.hotspots import HOTSPOT_UNIT

    for dataset in ("crime_counts", "geogs", "lad24cd_lookup", "a_dataset_nobody_has_written_yet"):
        assert is_local_only(f"transform/{relation(HOTSPOT_UNIT.key, dataset)}.parquet")
    assert is_local_only("extract/hotspots.parquet")  # the hexes themselves
    assert is_local_only("transform/crime_counts_hotspots.parquet")  # pre-convention, still excluded


def test_sync_never_uploads_local_only_parquet(monkeypatch, tmp_path):
    """The hotspot family stays local under every policy, alongside an ordinary table that does upload."""
    edir, tdir = _sync_dirs(monkeypatch, tmp_path)
    _write_local(edir / "hotspots.parquet", b"hexes", mtime=5000.0)
    _write_local(tdir / "hotspots_crime_counts.parquet", b"counts", mtime=5000.0)
    _write_local(tdir / "hotspots_geogs.parquet", b"geogs", mtime=5000.0)
    _write_local(tdir / "h3r9_crime_counts.parquet", b"h3", mtime=5000.0)

    storage = _FakeBlobStorage()
    up, skipped = data_pipeline._sync_upload(storage, tmp_path, UpdatePolicy.IGNORE)
    assert (up, skipped) == (1, 0)  # the hotspot three were never even considered
    assert set(storage.blobs) == {"transform/h3r9_crime_counts.parquet"}

    storage = _FakeBlobStorage()
    up, down, skipped = data_pipeline._sync_newer(storage, tmp_path)
    assert (up, down, skipped) == (1, 0, 0)
    assert set(storage.blobs) == {"transform/h3r9_crime_counts.parquet"}


def test_sync_newer_leaves_a_pre_existing_local_only_blob_alone(monkeypatch, tmp_path):
    """A blob from before the exclusion is neither downloaded (it would land back on disk) nor re-uploaded
    — and no local copy is created for it."""
    edir, _ = _sync_dirs(monkeypatch, tmp_path)
    storage = _FakeBlobStorage()
    storage.put("extract/hotspots.parquet", b"remote-hexes", ts=6000.0)

    up, down, skipped = data_pipeline._sync_newer(storage, tmp_path)
    assert (up, down, skipped) == (0, 0, 0)
    assert not (edir / "hotspots.parquet").exists()
    assert storage.blobs["extract/hotspots.parquet"][0] == b"remote-hexes"  # untouched, not deleted
    assert data_pipeline._local_only_blobs(storage) == ["extract/hotspots.parquet"]


def test_sync_reports_what_it_held_back(monkeypatch, tmp_path):
    edir, tdir = _sync_dirs(monkeypatch, tmp_path)
    _write_local(edir / "hotspots.parquet", b"hexes", mtime=5000.0)
    _write_local(tdir / "h3r9_crime_counts.parquet", b"h3", mtime=5000.0)

    assert data_pipeline._local_only_files(tmp_path) == ["extract/hotspots.parquet"]


def test_sync_remote_only_index_is_downloaded(monkeypatch, tmp_path):
    _sync_dirs(monkeypatch, tmp_path)
    storage = _FakeBlobStorage()
    storage.put("index.parquet", b"remote-index", ts=6000.0)

    up, down, skipped = data_pipeline._sync_newer(storage, tmp_path)
    assert (up, down, skipped) == (0, 1, 0)
    assert (tmp_path / "index.parquet").read_bytes() == b"remote-index"


# --- CLI wiring --------------------------------------------------------------------------------------


def _cli(monkeypatch, tmp_path, calls):
    """Point the CLI's directories at tmp_path and record which phases a command runs."""
    monkeypatch.setattr(data_pipeline, "extract_dir", lambda: tmp_path / "extract")
    monkeypatch.setattr(data_pipeline, "transform_dir", lambda: tmp_path / "transform")
    monkeypatch.setattr(data_pipeline, "index_path", lambda: tmp_path / "index.parquet")
    monkeypatch.setattr(data_pipeline, "run_extract", lambda *a, **k: calls.append("extract"))
    monkeypatch.setattr(data_pipeline, "run_index", lambda *a, **k: calls.append("index"))


@pytest.mark.parametrize("command", ["extract", "transform", "build", "index"])
def test_parquet_mutating_commands_rewrite_the_index(monkeypatch, tmp_path, command):
    """Every command that (re)builds parquet regenerates index.parquet (and `index` does standalone)."""
    from typer.testing import CliRunner

    calls: list[str] = []
    _cli(monkeypatch, tmp_path, calls)
    monkeypatch.setattr(data_pipeline, "run_transform", lambda *a, **k: calls.append("transform"))

    result = CliRunner().invoke(data_pipeline.app, [command])
    assert result.exit_code == 0, result.output
    assert calls[-1] == "index"


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        ([], list(ALL_GRIDS)),  # every grid family by default
        (["--grid", "beahiv"], [Grid.BEAHIV]),
        (["--grid", "h3", "--grid", "ho"], [Grid.H3, Grid.HO]),
    ],
)
def test_transform_grid_flag_selects_families(monkeypatch, tmp_path, argv, expected):
    """`--grid` is repeatable and reaches run_transform as the list of families to build."""
    from typer.testing import CliRunner

    calls: list[str] = []
    _cli(monkeypatch, tmp_path, calls)
    seen: list[list[Grid]] = []
    monkeypatch.setattr(data_pipeline, "run_transform", lambda edir, tdir, grids, **k: seen.append(grids))

    result = CliRunner().invoke(data_pipeline.app, ["transform", *argv])
    assert result.exit_code == 0, result.output
    assert seen == [expected]


def test_extract_list_prints_every_dataset_and_extracts_nothing(monkeypatch, tmp_path):
    from typer.testing import CliRunner

    calls: list[str] = []
    _cli(monkeypatch, tmp_path, calls)
    (tmp_path / "extract").mkdir()
    (tmp_path / "extract" / "crime_data.parquet").touch()

    result = CliRunner().invoke(data_pipeline.app, ["extract", "--list"])
    assert result.exit_code == 0, result.output
    assert calls == []  # neither run_extract nor the index rewrite

    lines = result.output.splitlines()
    assert lines[0].split()[:4] == ["name", "required", "cached", "depends"]
    rows = {line.split()[0]: line for line in lines[1:]}
    assert list(rows) == [ds.name for ds in data_pipeline.DATASETS]  # registry order, one row each
    assert rows["crime_data"].split()[1:3] == ["yes", "yes"]  # required, cached
    assert rows["imd_scores_pct"].split()[1:4] == ["no", "no", "local_authority_districts"]
    assert data_pipeline.BY_NAME["imd_scores_pct"].description in rows["imd_scores_pct"]


def test_extract_rejects_an_unknown_dataset_pointing_at_list(monkeypatch, tmp_path):
    from typer.testing import CliRunner

    calls: list[str] = []
    _cli(monkeypatch, tmp_path, calls)

    result = CliRunner().invoke(data_pipeline.app, ["extract", "--only", "no_such_dataset"])
    assert result.exit_code != 0
    # Typer forces Rich colour under GITHUB_ACTIONS and styles "--list" as "-" + "-list", so match the plain text.
    output = re.sub(r"\x1b\[[0-9;]*m", "", result.output)
    assert "no_such_dataset" in output
    assert "--list" in output
    assert calls == []


def test_transform_rejects_an_unknown_grid(monkeypatch, tmp_path):
    """A grid outside the enum is refused by the CLI rather than silently building nothing."""
    from typer.testing import CliRunner

    calls: list[str] = []
    _cli(monkeypatch, tmp_path, calls)
    monkeypatch.setattr(data_pipeline, "run_transform", lambda *a, **k: calls.append("transform"))

    result = CliRunner().invoke(data_pipeline.app, ["transform", "--grid", "h3r8"])
    assert result.exit_code != 0
    assert "transform" not in calls
