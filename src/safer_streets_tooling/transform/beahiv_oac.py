"""``bh350eef_oa21`` + ``bh350eef_oac`` — the 2021 Output Area Classification on the BEAHIV grid.

- ``bh350eef_oa21`` — one row per (cell, OA): ``spatial_id``, ``oa21cd``, ``overlap_area``, the area (m²) of
  the OA inside the cell, ``residential_buildings``, the number of Verisk residential or mixed-use
  buildings whose footprint centroid lies in both the cell and the OA, and ``residents``, the estimated
  people living in them: ``residential_buildings`` times the OA's occupancy (its census usual residents
  over its residential buildings).
- ``bh350eef_oac`` — one row per cell with a home in it: ``spatial_id``, its OAC subgroup ``code`` (the group
  and supergroup are prefixes of it, and ``oac_classification`` decodes all three), ``diversity``, ``n_oa``,
  the number of OAs with homes in the cell, and ``embedding``, the cell's OAC input vector as a ``FLOAT[60]``
  array.

Unlike the other BEAHIV steps, the cells are every cell an output area touches (~1.44m in ``bh350eef_oa21``),
not only the crime cells of :data:`~.beahiv.BEAHIV_UNIT`: they come from the ``bh350eef`` extract, which
tiles the whole of E&W, so the step needs neither ``beahiv_counts`` nor its UDFs.

A cell's OAC input vector is the weighted mean of its OAs' ``oac_features``, and its ``code`` is that vector
classified the way the published labels were made: top-down nearest centroid (nearest supergroup, then the
nearest group within it, then the nearest subgroup within that) against ``oac_centroids``. ``diversity``
uses the vectors only — no labels or centroids — as the weighted mean pairwise distance between the cell's
OA vectors, sum_ij w_i w_j |x_i - x_j|: 0 for a cell inside one OA.

The weights are the estimated ``residents``, so an OA counts in proportion to the people it has in the cell
rather than the land: an area weight lets a cell covering only an OA's empty fringe (a park, a care home's
grounds) take that OA's full character. Scaling each building by its OA's occupancy means a home in an OA of
large households counts for more than one in an OA of single-person flats. The population includes communal
residents (care homes, student halls, prisons), who mostly live in buildings not tagged Residential, so they
raise the occupancy of their OA's ordinary homes; the buildings data can't place them (see JOURNAL.md).

The OAC describes residents, so where there are none there is nothing to describe: an OA with no homes in
the cell takes no part in its vector, diversity or ``n_oa``, and a cell with no homes at all (~62% of them)
has no row in ``bh350eef_oac``. The weights need the ``buildings`` extract (Verisk, a licensed manual download) and
``residential_population`` (nomis): the step fails without either rather than weighting some other way.

``embedding`` keeps the vector itself, in the fixed-size float32 array DuckDB's ``vss`` HNSW index
requires, so consumers can search for similar cells without repacking 60 columns. Parquet has no
fixed-size list type, so the cached parquet reads back as ``FLOAT[]``: cast it (``embedding::FLOAT[60]``)
before indexing.

The overlaps are a spatial join in SQL, like the other lookups; the classification and diversity are
vector arithmetic over 60 variables, which is plainer in numpy than as generated SQL. When ``oac`` is
present, the step first checks that classifying the OA features reproduces every published OA label
(the rule is exact with the right inputs, so any difference means the inputs are wrong).
"""

import duckdb
import numpy as np
import pandas as pd
import pyarrow as pa
from scipy import sparse

from safer_streets_tooling.beahiv_grid import KEY
from safer_streets_tooling.grids import BEAHIV_ID
from safer_streets_tooling.transform.base import Grid, TransformStep, create_clause, table_exists

OVERLAPS = f"{KEY}_oa21"
OAC = f"{KEY}_oac"
INPUTS = (KEY, "output_areas_2021", "oac_features", "oac_centroids")
BUILDINGS = "buildings"
POPULATION = "residential_population"

# a Mixed Use building (typically a flat over a shop) still holds homes, so it counts as one
RESIDENTIAL_USES = ("Residential", "Mixed Use")

# rows of pairwise differences materialised at once by `cell_vectors`; each is a 60-float vector
_PAIR_CHUNK = 1_000_000


def _available(con: duckdb.DuckDBPyConnection) -> bool:
    return all(table_exists(con, t) for t in INPUTS)


def build_overlaps(con: duckdb.DuckDBPyConnection, replace: bool) -> None:
    """Create ``bh350eef_oa21``: the area of every OA inside every cell it touches, its residential buildings
    and their estimated residents.

    ``bh350eef`` has a row per (cell, police force), so a cell straddling two forces is joined twice with
    the same outline; ANY_VALUE keeps one of the identical areas. A cell that only touches an OA's
    boundary holds none of it and is dropped.

    The ``buildings`` extract already tags each footprint's centroid with its cell and OA, so the counts
    are a group-by rather than a spatial join. They are left-joined onto the overlaps, so a pair with no
    residential building counts 0; the converse, a centroid in a (cell, OA) pair with no overlap area
    (~20 nationally, a centroid on a boundary the polygons disagree about), has no row to land in and is
    dropped.

    ``residents`` is the pair's residential buildings times its OA's occupancy: the OA's usual residents over
    all its residential buildings. The occupancy counts every residential building in the OA, including any
    dropped above, so an OA's residents sum to its population (less that small remainder). A pair with homes in
    an OA with no population gets a NULL, which ``build_oac`` rejects.
    """
    uses = ", ".join(f"'{use}'" for use in RESIDENTIAL_USES)
    con.execute(f"""
        {create_clause("TABLE", OVERLAPS, replace=replace)} AS
        WITH areas AS (
            SELECT c.spatial_id, oa.spatial_id AS oa21cd, ANY_VALUE(ST_Area(ST_Intersection(c.geom, oa.geom))) AS overlap_area
            FROM output_areas_2021 oa
            JOIN {KEY} c ON ST_Intersects(c.geom, oa.geom)
            GROUP BY ALL
            HAVING overlap_area > 0
        ), residential AS (
            SELECT {BEAHIV_ID} AS spatial_id, oa21cd, COUNT(*) AS residential_buildings
            FROM {BUILDINGS}
            WHERE map_simple_use IN ({uses})
            GROUP BY ALL
        ), occupancy AS (
            SELECT spatial_id AS oa21cd, (household_population + communal_population) / homes AS occupancy
            FROM {POPULATION}
            JOIN (SELECT oa21cd AS spatial_id, SUM(residential_buildings) AS homes FROM residential GROUP BY ALL)
            USING (spatial_id)
        )
        SELECT spatial_id, oa21cd, overlap_area,
            COALESCE(residential_buildings, 0)::INTEGER AS residential_buildings,
            IF(residential_buildings IS NULL, 0, residential_buildings * occupancy) AS residents
        FROM areas
        LEFT JOIN residential USING (spatial_id, oa21cd)
        LEFT JOIN occupancy USING (oa21cd)
        ORDER BY spatial_id, oa21cd;
    """)


def nearest(X: np.ndarray, centroids: pd.DataFrame) -> np.ndarray:
    """The index label of the centroid nearest each row of X (squared Euclidean distance)."""
    C = centroids.to_numpy()
    d2 = (X**2).sum(axis=1)[:, None] - 2 * X @ C.T + (C**2).sum(axis=1)[None, :]
    return centroids.index.to_numpy()[d2.argmin(axis=1)]


def classify(X: np.ndarray, centroids: pd.DataFrame) -> np.ndarray:
    """Top-down nearest-centroid OAC subgroup code for each row of X.

    ``centroids`` holds every level, one row per code: a supergroup's code is one character (``3``), a
    group's two (``3c``) and a subgroup's three (``3c2``), each prefixed by its parent's. The Preview OAC was
    built top-down (k-means into supergroups, then each supergroup into groups, then each group into
    subgroups), so a vector is assigned the same way; a flat nearest-subgroup rule disagrees with the
    published labels for ~18% of OAs.
    """
    codes = centroids.index.str
    sup = nearest(X, centroids[codes.len() == 1])
    grp = np.empty(len(X), dtype=object)
    sub = np.empty(len(X), dtype=object)
    for s in np.unique(sup):
        m = sup == s
        grp[m] = nearest(X[m], centroids[(codes.len() == 2) & (codes[0] == s)])
    for g in np.unique(grp):
        m = grp == g
        sub[m] = nearest(X[m], centroids[(codes.len() == 3) & (codes[:2] == g)])
    return sub


def cell_vectors(cell: np.ndarray, oa: np.ndarray, weight: np.ndarray, X: np.ndarray) -> tuple[np.ndarray, ...]:
    """Each cell's weighted mean OA vector, diversity and OA count.

    ``cell`` / ``oa`` / ``weight`` are the (cell, OA) pairs, ``oa`` indexing rows of X, and must be sorted by
    cell; every cell's weights must have a positive sum. Returns ``(cells, mean, diversity, n_oa)`` with one
    entry per distinct cell, in sorted order.

    Each pair's ``weight`` is normalised to its share of the cell's total. The means are one sparse product of the
    (cell x OA) weight matrix with X, which never materialises a dense (pairs x variables) array (~1.2 GB
    nationally). For the diversity, sum_ij w_i w_j |x_i - x_j|, sorting by cell is what makes the pairs
    cheap to enumerate: the pairs within a cell are exactly the rows (r, r + k) that share a cell, so one
    vectorised pass per offset k covers every cell at once, with no per-cell loop. Unlike the variance, a
    sum of unsquared distances has no closed form in the cell's sums, so the pairs are needed; they're
    computed in chunks to bound memory.
    """
    cells, c, n_oa = np.unique(cell, return_inverse=True, return_counts=True)
    w = weight / np.bincount(c, weights=weight)[c]

    mean = sparse.csr_array((w, (c, oa)), shape=(len(cells), len(X))) @ X

    diversity = np.zeros(len(cells))
    for k in range(1, n_oa.max()):
        r = np.flatnonzero(c[:-k] == c[k:])
        for chunk in np.array_split(r, max(1, len(r) // _PAIR_CHUNK)):
            d = np.linalg.norm(X[oa[chunk]] - X[oa[chunk + k]], axis=1)
            diversity += np.bincount(c[chunk], weights=2 * w[chunk] * w[chunk + k] * d, minlength=len(cells))
    return cells, mean, diversity, n_oa


def _check_against_published(con: duckdb.DuckDBPyConnection, features: pd.DataFrame, centroids: pd.DataFrame) -> None:
    """Raise unless classifying the OA features reproduces every published OA label in ``oac``.

    Skipped when ``oac`` (a manual GeoDS download) hasn't been extracted.
    """
    if not table_exists(con, "oac"):
        print(f"  {OAC}: no oac table, so the published labels aren't checked")
        return
    published = con.execute("SELECT spatial_id, code FROM oac").df().set_index("spatial_id")["code"]
    published = published[published.index.isin(features.index)]
    predicted = classify(features.loc[published.index].to_numpy(), centroids)
    mismatches = int((predicted != published.to_numpy()).sum())
    if mismatches:
        raise ValueError(f"{OAC}: {mismatches:,} of {len(published):,} OAs don't reproduce their published OAC label")
    print(f"  {OAC}: all {len(published):,} published OA labels reproduced")


def build_oac(con: duckdb.DuckDBPyConnection, replace: bool) -> None:
    """Create ``bh350eef_oac`` from ``bh350eef_oa21``: each cell's OAC subgroup, diversity, OA count and vector.

    Only the pairs with homes are read, so an OA without any in the cell drops out and a cell without any has
    no pairs and so no row.
    """
    if not replace and table_exists(con, OAC):
        return
    centroids = con.execute("SELECT * FROM oac_centroids").df().set_index("code")
    features = con.execute("SELECT * FROM oac_features").df().set_index("spatial_id")[centroids.columns]
    _check_against_published(con, features, centroids)

    pairs = con.execute(f"""
        SELECT spatial_id, oa21cd, residents AS weight
        FROM {OVERLAPS}
        WHERE residential_buildings > 0
        ORDER BY spatial_id, oa21cd
    """).df()
    if pairs.weight.isna().any():
        raise ValueError(f"{OAC}: {pairs.oa21cd[pairs.weight.isna()].nunique():,} OAs with homes have no population")
    oa = features.index.get_indexer(pairs.oa21cd)
    if (oa < 0).any():
        raise ValueError(f"{OAC}: {(oa < 0).sum():,} overlaps are with OAs that have no OAC features")
    cells, mean, diversity, n_oa = cell_vectors(
        pairs.spatial_id.to_numpy(), oa, pairs.weight.to_numpy(), features.to_numpy()
    )
    result = pa.table(
        {
            "spatial_id": pa.array(cells, type=pa.int64()),
            "code": pa.array(classify(mean, centroids), type=pa.string()),
            "diversity": pa.array(diversity, type=pa.float64()),
            "n_oa": pa.array(n_oa, type=pa.int32()),
            # a fixed-size list registers in DuckDB as FLOAT[n], the ARRAY type vss indexes
            "embedding": pa.FixedSizeListArray.from_arrays(pa.array(mean.astype(np.float32).ravel()), mean.shape[1]),
        }
    )
    con.register("oac_cells", result)
    try:
        con.execute(f"{create_clause('TABLE', OAC, replace=replace)} AS SELECT * FROM oac_cells;")
    finally:
        con.unregister("oac_cells")
    print(f"  {OAC}: {result.num_rows:,} cells")


def build(con: duckdb.DuckDBPyConnection, replace: bool) -> None:
    """Build ``bh350eef_oa21`` then ``bh350eef_oac``.

    A no-op unless every OAC input extract is present; with those present but no ``buildings`` or
    ``residential_population``, an error.
    """
    if not _available(con):
        print(f"  [beahiv_oac] needs {', '.join(INPUTS)} — skipping")
        return
    if not table_exists(con, BUILDINGS):
        raise ValueError(f"{OAC}: the {BUILDINGS} extract (Verisk) is needed for the residential building weights")
    if not table_exists(con, POPULATION):
        raise ValueError(f"{OAC}: the {POPULATION} extract (nomis, needs NOMIS_API_KEY) is needed for the weights")
    build_overlaps(con, replace)
    build_oac(con, replace)


def outputs(con: duckdb.DuckDBPyConnection) -> list[str]:
    return [OVERLAPS, OAC] if _available(con) else []


STEP = TransformStep(
    name="beahiv_oac",
    build=build,
    outputs=outputs,
    grid=Grid.BEAHIV,
    description="OAC on the BEAHIV grid: every cell x OA overlap (area, residential building count and estimated "
    "residents: buildings x the OA's population per residential building), and for each cell with homes its OAC "
    "subgroup (its OAs' features averaged by estimated residents, classified top-down), diversity, count of OAs "
    "with homes and that mean vector as an embedding array (cast to FLOAT[60] after reading the parquet).",
    extract_inputs=(*INPUTS, BUILDINGS, POPULATION, "oac"),
)
