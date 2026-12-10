"""``lsoa21cd_oac`` — the 2021 Output Area Classification per 2021 LSOA, and how mixed it is within each.

One row per LSOA: ``spatial_id`` (the LSOA21 code), ``code``, ``diversity``, ``n_oa`` (the number of its
OAs) and ``embedding``.

``embedding`` is the population-weighted mean of the LSOA's OAs' ``oac_features`` vectors (each OA weighted by
its usual residents in ``residential_population``, household and communal alike), as a 60-element float32 array like
:mod:`.beahiv_oac`'s, and ``code`` is that mean classified the same way: top-down nearest centroid against
``oac_centroids``. It is the class of the LSOA's *average* OA, so in a mixed LSOA it can be a class that
none of its OAs has. Parquet has no fixed-size list type, so the cached parquet reads ``embedding`` back
as ``FLOAT[]``: cast it (``embedding::FLOAT[60]``) where a fixed-size array is needed, e.g. for an HNSW index.

``diversity`` is the population-weighted mean distance between the LSOA's distinct pairs of OAs, measured on
their ``oac_features`` vectors: sum_{i != j} w_i w_j |x_i - x_j| / sum_{i != j} w_i w_j, with w_i each OA's
share of the LSOA's residents. With equal populations it is the plain mean over the n(n-1) ordered pairs. It
is 0 when every OA has the same inputs, and for an LSOA of one OA, which has no pairs. Like :mod:`.beahiv_oac`'s measure it uses the vectors
only, not the labels, so two OAs either side of a class boundary count as close rather than as
"different classes".

It differs from the BEAHIV step in two ways, both because an LSOA holds whole OAs where a cell holds
parts of them:

- Population weights, not residential building counts: an OA lies wholly inside its LSOA, so its census
  population is exactly the people it contributes, with no need for a proxy for where they live in it.
  Area would only let a large rural OA dominate.
- Distinct pairs only (divide by sum_{i != j} w_i w_j = 1 - sum w_i², not 1). The BEAHIV sum includes each
  OA paired with itself, which is right for a cell's partial OAs: a cell with nearly all its homes in one
  OA should score near 0. Within an LSOA OA populations are similar (they are drawn to be), so the
  self-pairs would mostly scale the result by about (n-1)/n, and an LSOA with more OAs would score higher
  for the same spread.

OA → LSOA is read off :mod:`.ons_hierarchy` (each OA's inner point in the LSOA layer). The few coastal OAs
whose point misses every LSOA polygon are left out, and ``n_oa`` counts only the OAs that were used.
"""

import duckdb
import numpy as np
import pyarrow as pa

from safer_streets_tooling.transform import ons_hierarchy
from safer_streets_tooling.transform.base import Grid, TransformStep, create_clause, table_exists
from safer_streets_tooling.transform.beahiv_oac import cell_vectors, classify

TABLE = "lsoa21cd_oac"
INPUTS = ("oac_features", "oac_centroids", *ons_hierarchy.required_tables())
POPULATION = "residential_population"


def _available(con: duckdb.DuckDBPyConnection) -> bool:
    return all(table_exists(con, t) for t in INPUTS)


def lsoa_vectors(
    lsoa: np.ndarray, oa: np.ndarray, population: np.ndarray, X: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Each LSOA's population-weighted mean OA vector, OAC diversity (the weighted mean distance between its
    distinct pairs of OAs) and OA count.

    ``lsoa`` / ``oa`` / ``population`` are the (LSOA, OA) pairs, ``oa`` indexing rows of X, sorted by LSOA.
    Returns ``(lsoas, mean, diversity, n_oa)`` with one entry per distinct LSOA, in sorted order.
    """
    lsoas, mean, over_all_pairs, n_oa = cell_vectors(lsoa, oa, population, X)
    # cell_vectors sums w_i w_j d_ij over all ordered pairs, the zero self-pairs included, whose weights total
    # sum w_i²; dividing by the rest, 1 - sum w_i², averages over the distinct pairs. A lone OA has none, and is 0.
    _, c = np.unique(lsoa, return_inverse=True)
    w = population / np.bincount(c, weights=population)[c]
    distinct = 1 - np.bincount(c, weights=w**2)
    diversity = np.divide(over_all_pairs, distinct, out=np.zeros_like(over_all_pairs), where=n_oa > 1)
    return lsoas, mean, diversity, n_oa


def build(con: duckdb.DuckDBPyConnection, replace: bool) -> None:
    """Create ``lsoa21cd_oac``.

    A no-op unless the OAC features and centroids and the boundary layers are present; with those present but
    no ``residential_population``, an error.
    """
    if not _available(con):
        print(f"  [lsoa_oac] needs {', '.join(INPUTS)} — skipping")
        return
    if not replace and table_exists(con, TABLE):
        return
    if not table_exists(con, POPULATION):
        raise ValueError(f"{TABLE}: the {POPULATION} extract (nomis, needs NOMIS_API_KEY) is needed for the weights")
    ons_hierarchy.ensure(con)
    centroids = con.execute("SELECT * FROM oac_centroids").df().set_index("code")
    features = con.execute("SELECT * FROM oac_features").df().set_index("spatial_id")[centroids.columns]
    pairs = con.execute(f"""
        SELECT h.lsoa21cd, h.oa21cd, p.household_population + p.communal_population AS population
        FROM {ons_hierarchy.TABLE} h
        LEFT JOIN {POPULATION} p ON p.spatial_id = h.oa21cd
        WHERE h.lsoa21cd IS NOT NULL
        ORDER BY h.lsoa21cd, h.oa21cd
    """).df()
    oa = features.index.get_indexer(pairs.oa21cd)
    if (oa < 0).any():
        raise ValueError(f"{TABLE}: {(oa < 0).sum():,} OAs have no OAC features")
    if pairs.population.isna().any():
        raise ValueError(f"{TABLE}: {pairs.population.isna().sum():,} OAs have no population")

    lsoas, mean, diversity, n_oa = lsoa_vectors(
        pairs.lsoa21cd.to_numpy(), oa, pairs.population.to_numpy(dtype=float), features.to_numpy()
    )
    result = pa.table(
        {
            "spatial_id": pa.array(lsoas, type=pa.string()),
            "code": pa.array(classify(mean, centroids), type=pa.string()),
            "diversity": pa.array(diversity, type=pa.float64()),
            "n_oa": pa.array(n_oa, type=pa.int32()),
            # a fixed-size list registers in DuckDB as FLOAT[n], the ARRAY type vss indexes
            "embedding": pa.FixedSizeListArray.from_arrays(pa.array(mean.astype(np.float32).ravel()), mean.shape[1]),
        }
    )
    con.register("oac_lsoas", result)
    try:
        con.execute(f"{create_clause('TABLE', TABLE, replace=replace)} AS SELECT * FROM oac_lsoas;")
    finally:
        con.unregister("oac_lsoas")
    print(f"  {TABLE}: {result.num_rows:,} LSOAs")


def outputs(con: duckdb.DuckDBPyConnection) -> list[str]:
    return [TABLE] if _available(con) else []


STEP = TransformStep(
    name="lsoa_oac",
    build=build,
    outputs=outputs,
    grid=Grid.ONS,
    description="OAC per LSOA: the OAC subgroup of its population-weighted mean OA vector (classified top-down), "
    "the population-weighted mean distance between its distinct pairs of OAs' vectors (0 for one OA), its OA "
    "count, and the mean vector as an embedding array (cast to FLOAT[60] after reading the parquet).",
    extract_inputs=(*INPUTS, POPULATION),
)
