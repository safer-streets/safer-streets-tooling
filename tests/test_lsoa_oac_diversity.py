"""Tests for the ``lsoa_oac_diversity`` transform step: ``lsoa21cd_oac_diversity``.

Synthetic fixtures only — offline-safe. Two square LSOAs sit side by side: the first split into three OA
strips, the second a single OA. Every coarser layer (MSOA / LAD / PFA) is one square over both, so the
real ``ons_hierarchy`` resolves each OA to its LSOA. Tests that need DuckDB's spatial extension skip when
it can't be fetched.
"""

import duckdb
import numpy as np
import pandas as pd
import pytest
import shapely
from safer_streets_core.database import duckdb_connector, index_geometry_tables

from safer_streets_tooling.transform import BY_NAME, STEPS, lsoa_oac_diversity, ons_hierarchy
from safer_streets_tooling.transform.base import Grid

ORIGIN = (400_000, 300_000)  # somewhere in England, in BNG metres


def _box(x0: float, x1: float) -> str:
    return shapely.box(ORIGIN[0] + x0, ORIGIN[1], ORIGIN[0] + x1, ORIGIN[1] + 1000).wkt


LAYERS = {
    "output_areas_2021": {
        "E00000001": _box(0, 300),
        "E00000002": _box(300, 600),
        "E00000003": _box(600, 1000),
        "E00000004": _box(1000, 2000),
    },
    "lsoa_2021": {"E01000001": _box(0, 1000), "E01000002": _box(1000, 2000)},
    "msoa_2021": {"E02000001": _box(0, 2000)},
    "local_authority_districts": {"E06000001": _box(0, 2000)},
    "police_force_areas": {"E23000001": _box(0, 2000)},
}

# the first LSOA's OAs sit on a line, 5 apart then 5 again (10 end to end); the second LSOA has one OA
FEATURES = {
    "E00000001": [0.0, 0.0],
    "E00000002": [3.0, 4.0],
    "E00000003": [6.0, 8.0],
    "E00000004": [1.0, 1.0],
}


def test_registered_in_the_ons_family():
    step = BY_NAME["lsoa_oac_diversity"]
    assert step.grid is Grid.ONS
    assert step.depends_on == ()
    assert set(step.extract_inputs) == {"oac_features", *ons_hierarchy.required_tables()}
    assert step in STEPS


# --- lsoa_diversity -------------------------------------------------------------------------------


def test_lsoa_diversity_hand_worked():
    X = np.array(list(FEATURES.values()))
    lsoas, diversity, n_oa = lsoa_oac_diversity.lsoa_diversity(
        np.array(["A", "A", "A", "B"]), np.array([0, 1, 2, 3]), X
    )
    assert list(lsoas) == ["A", "B"]
    assert list(n_oa) == [3, 1]
    # the mean of the three distinct pairs, (5 + 5 + 10) / 3; a lone OA has no pairs, and is 0
    np.testing.assert_allclose(diversity, [20 / 3, 0.0])


def test_same_spread_scores_the_same_whatever_the_oa_count():
    # every pair 5 apart, with two OAs and with three (an equilateral triangle): both score 5, where
    # dividing by n² would give 2.5 and 3.33
    two = np.array([[0.0, 0.0], [3.0, 4.0]])
    _, d2, _ = lsoa_oac_diversity.lsoa_diversity(np.array(["A", "A"]), np.array([0, 1]), two)
    np.testing.assert_allclose(d2, [5.0])
    tri = np.array([[0.0, 0.0], [5.0, 0.0], [2.5, 2.5 * np.sqrt(3)]])
    _, d3, _ = lsoa_oac_diversity.lsoa_diversity(np.array(["A"] * 3), np.array([0, 1, 2]), tri)
    np.testing.assert_allclose(d3, [5.0])


# --- the step -------------------------------------------------------------------------------------


def _connect(features: dict[str, list[float]] = FEATURES) -> duckdb.DuckDBPyConnection:
    """The step's input tables as the transform imports them."""
    try:
        con = duckdb_connector(writeable=True)
    except duckdb.HTTPException as e:  # extension download unavailable
        pytest.skip(f"extension download unavailable: {e}")
    for table, polygons in LAYERS.items():
        con.register("polygons", pd.DataFrame({"spatial_id": list(polygons), "wkt": list(polygons.values())}))
        con.execute(f"CREATE TABLE {table} AS SELECT spatial_id, ST_GeomFromText(wkt) AS geom FROM polygons")
        con.unregister("polygons")
    con.register("features", pd.DataFrame(features, index=["v01", "v02"]).T.rename_axis("spatial_id").reset_index())
    con.execute("CREATE TABLE oac_features AS SELECT * FROM features")
    index_geometry_tables(con)  # as the transform does on import: repaired, labelled BNG, RTree-indexed
    return con


def test_diversity_per_lsoa():
    con = _connect()
    lsoa_oac_diversity.build(con, True)
    assert lsoa_oac_diversity.outputs(con) == [lsoa_oac_diversity.TABLE]
    result = con.execute(f"SELECT * FROM {lsoa_oac_diversity.TABLE}").df().set_index("spatial_id")
    assert list(result.columns) == ["diversity", "n_oa"]
    assert list(result.index) == ["E01000001", "E01000002"]
    assert list(result.n_oa) == [3, 1]
    np.testing.assert_allclose(result.diversity, [20 / 3, 0.0])


def test_not_rebuilt_when_cached_and_not_replacing():
    con = _connect()
    lsoa_oac_diversity.build(con, True)
    con.execute(f"UPDATE {lsoa_oac_diversity.TABLE} SET diversity = -1")
    lsoa_oac_diversity.build(con, False)
    assert con.execute(f"SELECT MAX(diversity) FROM {lsoa_oac_diversity.TABLE}").fetchone()[0] == -1  # ty:ignore[not-subscriptable]


def test_oas_without_an_lsoa_are_left_out():
    con = _connect()
    # a pre-built hierarchy with one OA unresolved (a coastal sliver); ensure() keeps it as it is
    con.execute(f"""
        CREATE TABLE {ons_hierarchy.TABLE} AS SELECT * FROM (VALUES
            ('E00000001', 'E01000001'), ('E00000002', 'E01000001'), ('E00000003', NULL), ('E00000004', 'E01000002')
        ) t(oa21cd, lsoa21cd)
    """)
    lsoa_oac_diversity.build(con, True)
    result = con.execute(f"SELECT * FROM {lsoa_oac_diversity.TABLE}").df().set_index("spatial_id")
    assert list(result.n_oa) == [2, 1]
    np.testing.assert_allclose(result.diversity, [5.0, 0.0])


def test_fails_when_an_oa_has_no_features():
    con = _connect({k: v for k, v in FEATURES.items() if k != "E00000002"})
    with pytest.raises(ValueError, match="1 OAs have no OAC features"):
        lsoa_oac_diversity.build(con, True)


def test_skipped_without_its_inputs():
    try:
        con = duckdb_connector(writeable=True)
    except duckdb.HTTPException as e:
        pytest.skip(f"extension download unavailable: {e}")
    lsoa_oac_diversity.build(con, True)
    assert lsoa_oac_diversity.outputs(con) == []
