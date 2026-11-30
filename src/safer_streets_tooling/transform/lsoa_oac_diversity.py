"""``lsoa21cd_oac_diversity`` — how mixed the 2021 Output Area Classification is within each 2021 LSOA.

One row per LSOA: ``spatial_id`` (the LSOA21 code), ``diversity`` and ``n_oa``, the number of its OAs.

``diversity`` is :mod:`.beahiv_oac`'s measure with every OA weighted equally: the mean pairwise distance
between the LSOA's OA ``oac_features`` vectors, sum_ij |x_i - x_j| / n², over ordered pairs (so the
i = j zeros count, as in the BEAHIV measure). It is 0 when every OA has the same inputs. Like the BEAHIV
measure it uses the vectors only, not the labels, so two OAs either side of a class boundary count as
close rather than as "different classes". It is on the same scale as ``bh350eef_oac.diversity``.

The weights are equal for now. A BEAHIV cell weights its OAs by the area of each inside it, because a
cell holds slivers of OAs; an LSOA holds whole OAs, so area would only let a large rural OA dominate.
Weighting by population is a possible later refinement.

OA → LSOA is read off :mod:`.ons_hierarchy` (each OA's inner point in the LSOA layer). The few coastal OAs
whose point misses every LSOA polygon are left out, and ``n_oa`` counts only the OAs that were used.
"""

import duckdb
import numpy as np
import pyarrow as pa

from safer_streets_tooling.transform import ons_hierarchy
from safer_streets_tooling.transform.base import Grid, TransformStep, create_clause, table_exists
from safer_streets_tooling.transform.beahiv_oac import cell_vectors

TABLE = "lsoa21cd_oac_diversity"
INPUTS = ("oac_features", *ons_hierarchy.required_tables())


def _available(con: duckdb.DuckDBPyConnection) -> bool:
    return all(table_exists(con, t) for t in INPUTS)


def lsoa_diversity(lsoa: np.ndarray, oa: np.ndarray, X: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Each LSOA's unweighted OAC diversity and OA count.

    ``lsoa`` / ``oa`` are the (LSOA, OA) pairs, ``oa`` indexing rows of X, sorted by LSOA. Returns
    ``(lsoas, diversity, n_oa)`` with one entry per distinct LSOA, in sorted order.
    """
    lsoas, _, diversity, n_oa = cell_vectors(lsoa, oa, np.ones(len(lsoa)), X)
    return lsoas, diversity, n_oa


def build(con: duckdb.DuckDBPyConnection, replace: bool) -> None:
    """Create ``lsoa21cd_oac_diversity``; a no-op unless ``oac_features`` and the boundary layers are present."""
    if not _available(con):
        print(f"  [lsoa_oac_diversity] needs {', '.join(INPUTS)} — skipping")
        return
    if not replace and table_exists(con, TABLE):
        return
    ons_hierarchy.ensure(con)
    features = con.execute("SELECT * FROM oac_features").df().set_index("spatial_id")
    pairs = con.execute(f"""
        SELECT lsoa21cd, oa21cd FROM {ons_hierarchy.TABLE}
        WHERE lsoa21cd IS NOT NULL
        ORDER BY lsoa21cd, oa21cd
    """).df()
    oa = features.index.get_indexer(pairs.oa21cd)
    if (oa < 0).any():
        raise ValueError(f"{TABLE}: {(oa < 0).sum():,} OAs have no OAC features")

    lsoas, diversity, n_oa = lsoa_diversity(pairs.lsoa21cd.to_numpy(), oa, features.to_numpy())
    result = pa.table(
        {
            "spatial_id": pa.array(lsoas, type=pa.string()),
            "diversity": pa.array(diversity, type=pa.float64()),
            "n_oa": pa.array(n_oa, type=pa.int32()),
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
    name="lsoa_oac_diversity",
    build=build,
    outputs=outputs,
    grid=Grid.ONS,
    description="OAC diversity per LSOA: the unweighted mean pairwise distance between its OAs' OAC input "
    "vectors, and its OA count.",
    extract_inputs=INPUTS,
)
