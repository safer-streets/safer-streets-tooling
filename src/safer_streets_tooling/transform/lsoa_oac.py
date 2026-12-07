"""``lsoa21cd_oac`` — the 2021 Output Area Classification per 2021 LSOA, and how mixed it is within each.

One row per LSOA: ``spatial_id`` (the LSOA21 code), ``code``, ``diversity``, ``n_oa`` (the number of its
OAs) and ``embedding``.

``embedding`` is the mean of the LSOA's OAs' ``oac_features`` vectors, as a 60-element float32 array like
:mod:`.beahiv_oac`'s and averaged the same way (of the raw values, then transformed once), and ``code`` is
that mean classified the same way too: top-down nearest centroid against
``oac_centroids``. It is the class of the LSOA's *average* OA, so in a mixed LSOA it can be a class that
none of its OAs has. Parquet has no fixed-size list type, so the cached parquet reads ``embedding`` back
as ``FLOAT[]``: cast it (``embedding::FLOAT[60]``) where a fixed-size array is needed, e.g. for an HNSW index.

``diversity`` is the mean distance between the LSOA's distinct pairs of OAs, measured on their
``oac_features`` vectors: sum_{i != j} |x_i - x_j| / (n(n-1)). It is 0 when every OA has the same inputs,
and for an LSOA of one OA, which has no pairs. Like :mod:`.beahiv_oac`'s measure it uses the vectors
only, not the labels, so two OAs either side of a class boundary count as close rather than as
"different classes".

It differs from the BEAHIV step in two ways, both because an LSOA holds whole OAs where a cell holds
parts of them:

- Equal weights, not area, for the mean and the diversity. Area would only let a large rural OA dominate.
  Weighting by population is a possible later refinement.
- Distinct pairs only (divide by n(n-1), not n²). The BEAHIV sum includes each OA paired with itself,
  which is right for area shares: a cell that is 99% one OA should score near 0, not the full distance to
  its 1% sliver. With equal weights those self-pairs only scale the result by (n-1)/n, so an LSOA with
  more OAs would score higher for the same spread.

OA → LSOA is read off :mod:`.ons_hierarchy` (each OA's inner point in the LSOA layer). The few coastal OAs
whose point misses every LSOA polygon are left out, and ``n_oa`` counts only the OAs that were used.
"""

import duckdb
import numpy as np
import pyarrow as pa

from safer_streets_tooling.transform import ons_hierarchy
from safer_streets_tooling.transform.base import Grid, TransformStep, create_clause, table_exists
from safer_streets_tooling.transform.beahiv_oac import Range, cell_vectors, classify, raw_ranges

TABLE = "lsoa21cd_oac"
INPUTS = ("oac_features", "oac_centroids", *ons_hierarchy.required_tables())


def _available(con: duckdb.DuckDBPyConnection) -> bool:
    return all(table_exists(con, t) for t in INPUTS)


def lsoa_vectors(
    lsoa: np.ndarray, oa: np.ndarray, X: np.ndarray, raw: Range | None = None
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Each LSOA's mean OA vector, OAC diversity (the mean distance between its distinct pairs of OAs) and OA count.

    ``lsoa`` / ``oa`` are the (LSOA, OA) pairs, ``oa`` indexing rows of X, sorted by LSOA. Returns
    ``(lsoas, mean, diversity, n_oa)`` with one entry per distinct LSOA, in sorted order. Given ``raw``, the
    mean is of the raw values, as in :func:`.beahiv_oac.cell_vectors`.
    """
    lsoas, mean, over_all_pairs, n_oa = cell_vectors(lsoa, oa, np.ones(len(lsoa)), X, raw)
    # cell_vectors averages over all n² ordered pairs, the n zero self-pairs included; rescale to the
    # n(n-1) distinct ones. A lone OA has none, and is 0.
    diversity = np.divide(over_all_pairs * n_oa, n_oa - 1, out=np.zeros_like(over_all_pairs), where=n_oa > 1)
    return lsoas, mean, diversity, n_oa


def build(con: duckdb.DuckDBPyConnection, replace: bool) -> None:
    """Create ``lsoa21cd_oac``; a no-op unless the OAC features and centroids and the boundary layers are present."""
    if not _available(con):
        print(f"  [lsoa_oac] needs {', '.join(INPUTS)} — skipping")
        return
    if not replace and table_exists(con, TABLE):
        return
    ons_hierarchy.ensure(con)
    centroids = con.execute("SELECT * FROM oac_centroids").df().set_index("code")
    features = con.execute("SELECT * FROM oac_features").df().set_index("spatial_id")[centroids.columns]
    pairs = con.execute(f"""
        SELECT lsoa21cd, oa21cd FROM {ons_hierarchy.TABLE}
        WHERE lsoa21cd IS NOT NULL
        ORDER BY lsoa21cd, oa21cd
    """).df()
    oa = features.index.get_indexer(pairs.oa21cd)
    if (oa < 0).any():
        raise ValueError(f"{TABLE}: {(oa < 0).sum():,} OAs have no OAC features")

    lsoas, mean, diversity, n_oa = lsoa_vectors(
        pairs.lsoa21cd.to_numpy(), oa, features.to_numpy(), raw_ranges(centroids.columns)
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
    description="OAC per LSOA: the OAC subgroup of its mean OA vector (equal weights, averaged as raw inputs and "
    "re-transformed, classified top-down), the "
    "mean distance between its distinct pairs of OAs' vectors (0 for one OA), its OA count, and the mean vector "
    "as an embedding array (cast to FLOAT[60] after reading the parquet).",
    extract_inputs=INPUTS,
)
