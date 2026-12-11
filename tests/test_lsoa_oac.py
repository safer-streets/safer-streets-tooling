"""Tests for the ``lsoa_oac`` transform step: ``lsoa21cd_oac``.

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

from safer_streets_tooling.transform import BY_NAME, STEPS, lsoa_oac, ons_hierarchy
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

# the first LSOA's OAs sit on a line, 5 apart then 5 again (10 end to end); the second LSOA has one OA,
# out by supergroup 2
FEATURES = {
    "E00000001": [0.0, 0.0],
    "E00000002": [3.0, 4.0],
    "E00000003": [6.0, 8.0],
    "E00000004": [9.0, 9.0],
}

# usual residents (household, communal): the first LSOA's are 1:1:2, the last OA's a quarter communal (halls),
# which counts the same; so its mean is 0.25 (0, 0) + 0.25 (3, 4) + 0.5 (6, 8) = (3.75, 5)
POPULATION = {"E00000001": (100, 0), "E00000002": (100, 0), "E00000003": (150, 50), "E00000004": (300, 0)}

# two supergroups, one group and one subgroup each, at (0, 0) and (10, 10)
CENTROIDS = pd.DataFrame(
    {"v01": [0.0, 0.0, 0.0, 10.0, 10.0, 10.0], "v02": [0.0, 0.0, 0.0, 10.0, 10.0, 10.0]},
    index=pd.Index(["1", "1a", "1a1", "2", "2a", "2a1"], name="code"),
)


def test_registered_in_the_ons_family():
    step = BY_NAME["lsoa_oac"]
    assert step.grid is Grid.ONS
    assert step.depends_on == ()
    assert set(step.extract_inputs) == {
        "oac_features",
        "oac_centroids",
        "residential_population",
        *ons_hierarchy.required_tables(),
    }
    assert step in STEPS


# --- lsoa_vectors ---------------------------------------------------------------------------------


def test_lsoa_vectors_hand_worked():
    X = np.array(list(FEATURES.values()))
    lsoa, oa = np.array(["A", "A", "A", "B"]), np.array([0, 1, 2, 3])
    lsoas, mean, diversity, n_oa = lsoa_oac.lsoa_vectors(lsoa, oa, np.array([100.0, 100.0, 200.0, 300.0]), X)
    assert list(lsoas) == ["A", "B"]
    assert list(n_oa) == [3, 1]
    # weights 0.25, 0.25, 0.5; a lone OA's mean is its own vector
    np.testing.assert_allclose(mean, [[3.75, 5.0], [9.0, 9.0]])
    # the distinct pairs weighted w_i w_j: (1-2: 1/16, 5), (1-3: 1/8, 10), (2-3: 1/8, 5), so
    # (5/16 + 10/8 + 5/8) / (1/16 + 1/8 + 1/8) = 7; a lone OA has no pairs, and is 0
    np.testing.assert_allclose(diversity, [7.0, 0.0])


def test_equal_populations_are_the_plain_means():
    X = np.array(list(FEATURES.values()))
    lsoa, oa = np.array(["A", "A", "A", "B"]), np.array([0, 1, 2, 3])
    _, mean, diversity, _ = lsoa_oac.lsoa_vectors(lsoa, oa, np.full(4, 250.0), X)
    np.testing.assert_allclose(mean, [[3.0, 4.0], [9.0, 9.0]])
    # the mean of the three distinct pairs, (5 + 5 + 10) / 3
    np.testing.assert_allclose(diversity, [20 / 3, 0.0])


def test_same_spread_scores_the_same_whatever_the_oa_count():
    # every pair 5 apart, with two OAs and with three (an equilateral triangle): both score 5, where
    # dividing by n² would give 2.5 and 3.33
    two = np.array([[0.0, 0.0], [3.0, 4.0]])
    _, _, d2, _ = lsoa_oac.lsoa_vectors(np.array(["A", "A"]), np.array([0, 1]), np.ones(2), two)
    np.testing.assert_allclose(d2, [5.0])
    tri = np.array([[0.0, 0.0], [5.0, 0.0], [2.5, 2.5 * np.sqrt(3)]])
    _, _, d3, _ = lsoa_oac.lsoa_vectors(np.array(["A"] * 3), np.array([0, 1, 2]), np.ones(3), tri)
    np.testing.assert_allclose(d3, [5.0])


# --- the step -------------------------------------------------------------------------------------


def _connect(
    features: dict[str, list[float]] = FEATURES,
    centroids: bool = True,
    population: dict[str, tuple[int, int]] | None = POPULATION,
) -> duckdb.DuckDBPyConnection:
    """The step's input tables as the transform imports them, with ``oac_centroids`` only when ``centroids`` and
    ``residential_population`` only when ``population`` is given."""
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
    if centroids:
        con.register("centroids", CENTROIDS.reset_index())
        con.execute("CREATE TABLE oac_centroids AS SELECT * FROM centroids")
    if population is not None:
        rows = pd.DataFrame(population, index=["household_population", "communal_population"]).T
        con.register("population", rows.rename_axis("spatial_id").reset_index())
        con.execute("CREATE TABLE residential_population AS SELECT * FROM population")
    index_geometry_tables(con)  # as the transform does on import: repaired, labelled BNG, RTree-indexed
    return con


def test_oac_per_lsoa():
    con = _connect()
    lsoa_oac.build(con, True)
    assert lsoa_oac.outputs(con) == [lsoa_oac.TABLE]
    result = con.execute(f"SELECT * FROM {lsoa_oac.TABLE}").df().set_index("spatial_id")
    assert list(result.columns) == ["code", "diversity", "n_oa", "embedding"]
    assert list(result.index) == ["E01000001", "E01000002"]
    assert list(result.n_oa) == [3, 1]
    np.testing.assert_allclose(result.diversity, [7.0, 0.0])
    # the population-weighted mean of the three OAs, and the lone OA's own vector; each classified from that
    np.testing.assert_allclose(np.stack(result.embedding), [[3.75, 5.0], [9.0, 9.0]])
    assert list(result.code) == ["1a1", "2a1"]


def test_embedding_is_a_fixed_size_float_array():
    # vss only builds an HNSW index on a fixed-size FLOAT array, one element per OAC variable
    con = _connect()
    lsoa_oac.build(con, True)
    embedding_type = con.execute(f"SELECT typeof(embedding) FROM {lsoa_oac.TABLE} LIMIT 1").fetchone()
    assert embedding_type == (f"FLOAT[{len(CENTROIDS.columns)}]",)


def test_not_rebuilt_when_cached_and_not_replacing():
    con = _connect()
    lsoa_oac.build(con, True)
    con.execute(f"UPDATE {lsoa_oac.TABLE} SET diversity = -1")
    lsoa_oac.build(con, False)
    assert con.execute(f"SELECT MAX(diversity) FROM {lsoa_oac.TABLE}").fetchone()[0] == -1  # ty:ignore[not-subscriptable]


def test_oas_without_an_lsoa_are_left_out():
    con = _connect()
    # a pre-built hierarchy with one OA unresolved (a coastal sliver); ensure() keeps it as it is
    con.execute(f"""
        CREATE TABLE {ons_hierarchy.TABLE} AS SELECT * FROM (VALUES
            ('E00000001', 'E01000001'), ('E00000002', 'E01000001'), ('E00000003', NULL), ('E00000004', 'E01000002')
        ) t(oa21cd, lsoa21cd)
    """)
    lsoa_oac.build(con, True)
    result = con.execute(f"SELECT * FROM {lsoa_oac.TABLE}").df().set_index("spatial_id")
    assert list(result.n_oa) == [2, 1]
    np.testing.assert_allclose(result.diversity, [5.0, 0.0])
    np.testing.assert_allclose(np.stack(result.embedding), [[1.5, 2.0], [9.0, 9.0]])  # 100 residents each


def test_fails_when_an_oa_has_no_features():
    con = _connect({k: v for k, v in FEATURES.items() if k != "E00000002"})
    with pytest.raises(ValueError, match="1 OAs have no OAC features"):
        lsoa_oac.build(con, True)


def test_fails_without_the_population_extract():
    con = _connect(population=None)
    with pytest.raises(ValueError, match="residential_population extract"):
        lsoa_oac.build(con, True)


def test_fails_when_an_oa_has_no_population():
    con = _connect(population={k: v for k, v in POPULATION.items() if k != "E00000002"})
    with pytest.raises(ValueError, match="1 OAs have no population"):
        lsoa_oac.build(con, True)


def test_skipped_without_the_centroids():
    con = _connect(centroids=False)
    lsoa_oac.build(con, True)
    assert lsoa_oac.outputs(con) == []
    assert not con.execute(f"SELECT COUNT(*) FROM duckdb_tables() WHERE table_name = '{lsoa_oac.TABLE}'").fetchone()[0]  # ty:ignore[not-subscriptable]


def test_skipped_without_its_inputs():
    try:
        con = duckdb_connector(writeable=True)
    except duckdb.HTTPException as e:
        pytest.skip(f"extension download unavailable: {e}")
    lsoa_oac.build(con, True)
    assert lsoa_oac.outputs(con) == []
