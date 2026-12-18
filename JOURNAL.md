# Journal — `safer-streets-tooling`

The task/design log for this repo, newest first. Every task/PR gets an entry recording **Why**,
**What**, **Design decisions**, and **Follow-ups** — see
[Task & Design Summaries](AGENTS.md#task--design-summaries) in [AGENTS.md](AGENTS.md) for the rules.
Write the entry as part of the change, not after the fact.

<!-- New entries go directly below this line. -->

## OAC on the BEAHIV grid weighted by estimated residents (`bh350eef_oa21.residents`)

**Why**: `bh350eef_oac` weighted each (cell, OA) pair by its residential building count, which treats every
home as holding the same number of people. Occupancy varies a lot between OAs (family houses against
single-person flats), so in a cell that straddles two OAs, the OA with more people per home was
under-weighted.

**What**: `bh350eef_oa21` gains `residents`: `residential_buildings` × the OA's occupancy, where occupancy
is the OA's usual residents (`household_population + communal_population` from `residential_population`)
divided by all its residential buildings in `buildings`. `bh350eef_oac` now uses `residents` as its
weights. `residential_population` joins the step's `extract_inputs`. With the OAC inputs present, the step
fails without the population extract, and fails if any OA with homes has no population. Also adds a
"defensive, but simple" rule to AGENTS.md.

**Design decisions**:
- **Only cells that straddle OAs change.** Weights are normalised within each cell, so a single OA's
  occupancy cancels out: a cell inside one OA still takes that OA's vector exactly, and which cells have a
  row is unchanged.
- **The occupancy denominator counts every residential building in the OA**, straight from `buildings`
  rather than by summing `bh350eef_oa21.residential_buildings`. That sum misses the ~764 buildings whose
  centroid falls in a (cell, OA) pair with no overlap row, and the occupancy should be the OA's true
  people-per-home. So an OA's `residents` sum to its population less that small remainder.
- **Total population, communal included**, as the change asked for, and consistent with `lsoa21cd_oac`
  (which weights each OA by the same total, with no building term). This carries a known bias. Communal
  residents (care homes, student halls, prisons, barracks: ~1.04m people) mostly don't live in buildings
  tagged Residential, so they are spread over their OA's ordinary homes and raise those homes' occupancy.
  The bias is confined to cells straddling such an OA. Getting communal residents right was considered and
  rejected for now, because the buildings data can't place them:
  - Verisk's only communal class is `map_use = 'Institutional accommodation'` (17,564 buildings in 6,405
    OAs; `map_simple_use` Non Residential, so it already carries no weight). Neither `premise_use` nor
    `premise_type` splits it further.
  - It lines up poorly with the census. Only ~34% of communal residents live in an OA with an institutional
    building (295k of the 750k in OAs with 50+ communal residents, where only 1,202 of the 3,930 OAs have
    one). Meanwhile, 2,868 OAs have an institutional building but no communal residents. The rest are
    presumably in buildings tagged Residential (e.g. purpose-built student flats), Educational, Health or
    Defence.
  - So assigning communal residents to institutional buildings would need a fallback for two-thirds of
    them. Rejected: household-only occupancy (household residents ÷ homes). It removes the distortion and
    is simpler, but it departs from the total population the change asked for and that `lsoa21cd_oac`
    uses.
- **Kept `residential_buildings` alongside `residents`.** It is the observed count; `residents` is derived
  from it, and consumers may want either.
- **No divide-by-zero guard.** Occupancy is only used for a pair with homes, whose OA therefore has at least
  one residential building. The missing-population check stays: without it, a missing population would be
  a NULL weight that quietly drops pairs.

**Follow-ups**:
- Communal residents inflate the occupancy of homes in their OA (see above). If cells near care homes, halls
  or prisons look wrong, the cheapest fix is household-only occupancy. Placing communal residents in
  buildings would need a better communal-establishment source than Verisk's `Institutional accommodation`.

## OAC per LSOA weighted by population (`lsoa21cd_oac`)

**Why**: `lsoa_oac` weighted every OA in an LSOA equally, which the step's docstring flagged as a stand-in
until population weighting was added. OAs are drawn to similar sizes, but not identical ones: an LSOA's
largest OA can hold several times the residents of its smallest. The LSOA's character is that of its
residents, so each OA should count by the people in it.

**What**: `lsoa21cd_oac`'s mean (and so its code and embedding) and its diversity are now weighted by each
OA's usual residents from `residential_population` (`household_population + communal_population`).
`residential_population` joins the step's `extract_inputs`. If the OAC inputs are present but the
population extract isn't, the step raises, and it raises if any OA has no population. `n_oa` is unchanged.
On the 2026-12 extract every OA with OAC features has a population, and the smallest OA has 98 residents.

**Design decisions**:
- **Population, not residential building counts (unlike `bh350eef_oac`).** A cell holds parts of OAs, so
  it needs a proxy for how many of an OA's residents live in the part it covers; the building count is
  that proxy. An OA lies wholly inside its LSOA, so its census count is the exact number, with no proxy
  needed.
- **Communal residents count (care homes, student halls, prisons), for now.** They are usual residents, the
  population the OAC itself is built over. They are 1.7% of residents nationally but dominate a few OAs,
  so the choice matters only there. Revisit if communal-heavy LSOAs look wrong.
- **Diversity stays a mean over distinct pairs, now population-weighted:** Σᵢ≠ⱼ wᵢwⱼdᵢⱼ / Σᵢ≠ⱼ wᵢwⱼ, where
  the denominator is 1 − Σwᵢ². With equal weights this is exactly the previous n(n−1) formula, so the
  measure's meaning doesn't change. It reuses `cell_vectors`' weighted sum (which includes the zero
  self-pairs) and rescales it. Rejected: the BEAHIV form, which keeps the self-pairs. It suits a cell,
  where a sliver of a second OA should barely register, but for whole OAs of similar size it scales the
  result by roughly (n−1)/n, so LSOAs with more OAs score higher for the same spread.
- **Fail without the population extract**, as `beahiv_oac` does without `buildings`. Falling back to equal
  weights would make the same table mean different things depending on what had been extracted. This
  makes `residential_population` (optional, needs `NOMIS_API_KEY`) effectively required for a `--grid ons`
  run wherever the OAC inputs exist.

**Follow-ups**:
- Household-only weights, if communal establishments turn out to skew LSOAs that contain them.

## OAC on the BEAHIV grid weighted by residential buildings, not area (`bh350eef_oa21.residential_buildings`)

**Why**: `beahiv_oac` averaged a cell's OA vectors by the area of each OA inside the cell. That treats an
OA's residents as spread evenly over its land, so a cell covering only an OA's empty fringe (a park, a
care home's grounds, farmland around a village) took on that OA's full character. Where the homes are is a
better guide to whose characteristics a cell holds.

**What**: `bh350eef_oa21` gains `residential_buildings`: the number of Verisk `buildings` with
`map_simple_use` Residential or Mixed Use whose footprint centroid lies in both the cell and the OA.
`bh350eef_oac`'s mean, code and diversity now use those counts as the weights, read only from the pairs
with homes. An OA with no homes in the cell drops out (and out of `n_oa`), and a cell with no homes has no
`bh350eef_oac` row. `buildings` joins the step's `extract_inputs`, so a refreshed Verisk extract rebuilds
it. If the OAC inputs are present but `buildings` isn't, the step raises.

Measured against the 2026-12-07 build: of 1,438,807 cells, 890,082 (62%) contain no residential building,
so `bh350eef_oac` shrinks to ~549k cells. 1.00m of the 2.54m (cell, OA) pairs contain at least one home.

**Design decisions**:
- **Count by centroid, from columns the extract already has.** `buildings` tags each footprint's centroid
  with `oa21cd` and `bh350eef_id`, so "in both the hex and the OA" is a `GROUP BY` with no spatial join.
  It also assigns each building to exactly one pair, so the counts partition the buildings, just as the
  areas partition each OA. 21 building pairs nationally (764 buildings) fall in a (cell, OA) pair with no
  overlap area, where a centroid sits on a boundary the polygons disagree about. They're dropped rather
  than forcing an overlap row with zero area.
- **Mixed Use counts as one building.** It is typically a flat over a shop: still homes. Rejected: the 0.5
  that `building_counts` / `population_counts` give it. That split is about floor area, and this is a
  count. Rejected: leaving it out, which would lose the homes above town-centre shops.
- **A cell with no homes has no OAC.** The OAC describes residents, and such a cell has none, so any
  vector it carried would be borrowed from homes elsewhere in the OA. Dropping the row, rather than
  keeping one with a null code and vector, keeps `bh350eef_oac` to cells that have a classification; a
  consumer left-joins it onto the grid and reads a missing match as "no residents". This includes the
  ~599k cells inside a single OA, which previously took that OA's vector whole. Rejected: falling back to
  area weights for these cells (the first draft of this change). It filled the grid, but it gave fields
  and industrial estates the character of the nearest housing, and the output couldn't tell those cells
  from the building-weighted ones. Rejected: blending the count with a little area (count + ε·area),
  which adds a tuning knob and the same problem in a milder form.
- **`n_oa` counts the OAs with homes in the cell**, not every OA that touches it. It then matches the OAs
  the vector and diversity are built from, so `n_oa = 1` still means `diversity = 0`. The full set of
  overlapping OAs is still in `bh350eef_oa21`.
- **Building count, not a population or dwelling estimate.** A building is a crude proxy: a block of flats
  counts the same as a detached house. Verisk's floor counts or `residential_population` could weight by
  people instead, at the cost of more assumptions. The building count is what was asked for, and it is
  easy to explain.
- **Fail without `buildings`.** Without it every cell would have no homes and so no OAC; falling back to
  area weights instead would make the same table mean different things depending on what had been
  extracted. A failure makes a missing licensed download visible. This makes `buildings` (still an optional extract) effectively required for
  a BEAHIV transform run wherever the OAC inputs exist.
- **The filter lives in the SQL that reads the pairs** (`WHERE residential_buildings > 0`). `cell_vectors`
  just takes a weight per pair (its `area` argument is renamed `weight`), so the numpy code stays
  independent of which weighting is chosen. Filtering the pairs drops both the empty OAs and the empty
  cells in one step, with no per-cell window sum.

**Follow-ups**:
- ~~`lsoa_oac` still weights each OA equally within an LSOA.~~ Done, by population rather than buildings: see the entry above.
- Weighting by dwellings or population instead of buildings (see above) remains open.

## Investigation: IMD can't be re-mapped to other geometries

**Why**: `imd_scores_pct` holds within-country percentiles per LSOA. We wanted the raw scores instead, so a
cell or hotspot that overlaps several LSOAs could get an overlap-weighted score. This entry records why that
doesn't work, so the question isn't reopened. No code changed.

**What**: Checked the IoD 2025 File 7 and the WIMD 2025 scores file (`data_source("imd")` / `("wimd")`).
Re-downloading the WIMD file on 2026-12-04 gave the same bytes as the cached copy (last modified
2025-12-09), so it hasn't been corrected since. The checks below reverse-engineer how each published score
is built.

- **Wales.** Each domain score is an exponentially transformed rank:
  `score = −23 · ln(1 − R · (1 − e^(−100/23)))`, with R = rank ÷ 1917 and R = 1 the most deprived. All
  eight domains therefore share one distribution (mean 21.72, sd 19.95, range 0.01–100). The overall
  `WIMD 2025` score fits exactly (residual ~1e-13) as 0.22 income + 0.20 employment + 0.15 health +
  0.14 education + 0.10 access to services + 0.09 housing + 0.05 community safety + 0.05 physical
  environment. The file's guidance sheet says the scores "do not contain any more information" than the
  ranks and that averaging them to larger geographies "is not valid".
- **England, overall score.** Rebuilt by applying the same transform to File 7's domain ranks: 0.225 income +
  0.225 employment + 0.135 education + 0.135 health + 0.093 crime + 0.093 barriers to housing & services +
  0.093 living environment. The largest error is 0.0007, which is the published 3-decimal rounding.
- **England, domain scores.** These split three ways:
  - Income and employment are true rates (deprived people ÷ population). File 7 carries their population
    counts (total population for income, working-age 18–66 for employment).
  - Education, barriers to housing & services and living environment are themselves composites of
    transformed sub-domain ranks: 0.5/0.5, 0.5/0.5 and 0.7 indoors / 0.3 outdoors. Each fits to within
    rounding, and all three share the mean 21.69 that this construction gives.
  - Health and crime are standardised scores (mean 0, sd ≈ 0.85). The published methodology describes
    them as factor-analysis combinations of normalised indicators. Not verified from the data.

**Design decisions**:
- **No averaging of percentiles, ranks or published scores onto other geometries.** A transformed rank is
  a position among LSOAs, not an amount of deprivation. The exponential transform is deliberately
  non-linear, so averaging it changes what the index measures. A rank also has no meaning outside the set
  of LSOAs it was ranked over.
- **Re-ranking is valid; averaging the published scores is not.** The method is sound: combine each
  domain's underlying quantity over the geometry, rank the geometries against each other, transform,
  weight. It needs inputs that can be combined, and the published scores aren't. The result would rank
  each cell against other cells, so it can't be compared with LSOA scores.
- **Only income and employment re-map exactly.** Rate × population = a count of deprived people, and
  counts add up across any geometry. Together these domains carry 45% of the English IMD weight (42% of the
  Welsh). Health and crime can be averaged only as a documented approximation. The other three domains need
  the underlying indicators.
- **Weight overlaps by population, not area.** An area split assumes people are spread evenly across the
  LSOA. `residential_population` could weight the split by where people live instead (dasymetric
  weighting).
- **Rejected: averaging the overall IMD score.** England's local-authority summaries do report a
  population-weighted "average score". By the Welsh guidance's reasoning, which applies to both indices'
  construction, that is a heuristic, not a measurement.
- **How to use IMD on another geometry.** The rule is no arithmetic on ranks; taking one real LSOA's value,
  taking a median and counting people all respect it. Four valid methods:
  - **Largest-overlap LSOA (the default, available now).** `geo_lookups` already gives each cell the LSOA
    with the largest intersection area as `{grid}_geogs.lsoa21cd`, so joining it to the IMD table is
    enough. It hides mixing (a 40/30/30 split reports only the 40%) and goes by area, not people, so
    publishing that LSOA's overlap share alongside would show when the dominant LSOA covers little of
    the cell.
  - **Population-weighted median percentile.** Half the cell's residents live in LSOAs at or above this
    percentile. A median is valid for ranks. It equals the largest-overlap answer when one LSOA holds more
    than half the cell's population, and handles mixed cells better when none does.
  - **Share of residents in each decile** (e.g. % in the most deprived 10%). This counts people, and
    England's local-authority summaries use the same kind of measure. It keeps the mix, which makes it the
    better input for modelling.
  - **Income and employment rates**, exactly, as above (England only).

  The last three need each LSOA's population split across the cells. An area split assumes it is spread
  evenly; `residential_population` could do better.

**Follow-ups**:
- Rework `imd_scores_pct` (as a planned task): stop converting to percentiles and keep `imd_rank`. Output
  English income and employment rates with their population counts. Keep the overall scores, documented
  as unsafe to average, and add a `country` column. Decide whether to rename the table: about 8
  `safer-streets-eda` files and the site's tooling blog post read `imd_scores_pct`.
- Wales: check whether StatsWales publishes WIMD 2025 indicator data (e.g. % income deprived) per LSOA.
  Without it, Welsh income and employment stay null.
- Optionally publish the largest-overlap LSOA's share of each cell, and/or per-cell decile shares or a
  weighted median, as transform steps (planned separately).
- A full re-ranked IMD per cell would need the IoD underlying-indicator files for the other five domains,
  which means re-implementing most of the index. Not worth it unless the full composite is needed.

## OAC code and vector per LSOA (`lsoa_oac_diversity` → `lsoa_oac`, `lsoa21cd_oac`)

**Why**: The LSOA table had only the diversity, so a consumer wanting an LSOA's OAC profile (to compare it
with IMD, or to find similar LSOAs) had to redo the OA → LSOA averaging. `bh350eef_oac` already carries a
`code` and an `embedding` per cell; the LSOA table now matches it.

**What**: The step and its table are renamed (`lsoa_oac_diversity` → `lsoa_oac`, `lsoa21cd_oac_diversity` →
`lsoa21cd_oac`), and the table gains `code` and `embedding`. `embedding` is the mean of the LSOA's OA
vectors as a 60-element float32 array; `code` is that mean classified top-down against `oac_centroids`,
with `beahiv_oac.classify`. Columns: `spatial_id, code, diversity, n_oa, embedding`.

**Design decisions**:
- **Equal weights for the mean, as for the diversity.** Area weighting would let a large rural OA dominate
  its LSOA. `cell_vectors` with unit weights already computed this mean; it was being discarded.
- **Renamed rather than kept as `…_diversity`.** The table now holds the LSOA's OAC, not only its
  diversity, so the name follows `bh350eef_oac`. Consumers reading the old name need updating, and the old
  parquet is left behind in the transform dir (and the Azure container, if synced) until deleted.
- **The code is the average OA's class.** In a mixed LSOA the mean can land in a class none of its OAs
  has, the same as for a cell. Stated in the docstring and README rather than worked around: a modal or
  most-populous OA class would be a different measure, and can be computed from `oac` directly.
- **`oac_centroids` becomes an input.** The step is skipped without it, as without the features.

**Follow-ups**:
- Delete `lsoa21cd_oac_diversity.parquet` and re-run `data transform --grid ons` to build `lsoa21cd_oac`.
- Population weighting (mean and diversity) remains a possible refinement.

## `data extract --list`

**Why**: There was no way to see the valid `--only` names short of reading `extract/__init__.py` or
triggering the error for an unknown name, which dumped every name onto one line.

**What**: `data extract --list` prints each registered dataset and exits without extracting or rewriting
the index. One row per dataset: its name, whether it's required, whether its parquet is cached, its
`depends_on`, and its description. An unknown `--only` name now gives a short error that points to
`--list`.

**Design decisions**:
- **A flag on `extract`, not a separate command.** The list is the menu for `extract --only`, so it lives
  next to it. A top-level `data datasets` command would also work, but it separates the names from the
  flag that takes them.
- **Read entirely from `DATASETS`.** The rows follow registry order, so each dataset comes after its
  dependencies, and the description is the same one `index.parquet` uses. Nothing is maintained by hand,
  so the list can't drift from the code.
- **Show whether each dataset is cached.** A plain `data extract` builds only the uncached datasets, so
  this column also shows what a default run would do. It only checks whether the parquet exists, not
  whether it is up to date (extract has no staleness check).
- **Plain aligned text, no table library.** The rest of the CLI prints plain lines. The description
  column is left unpadded and unwrapped, so long ones run off a narrow terminal rather than breaking the
  layout.

**Follow-ups**:
- `data transform --list` for the steps (name, grid, outputs, depends_on), if wanted.
- Shell completion of dataset names for `--only` (typer `autocompletion=`).

## OAC vector on the BEAHIV grid (`bh350eef_oac.embedding`)

**Why**: To search for cells with similar OAC profiles (nearest neighbours under cosine distance).
`beahiv_oac` already computed each cell's vector to classify it, then dropped it, so consumers had to redo
the cell x OA weighting themselves.

**What**: `bh350eef_oac` gains an `embedding` column: the cell's overlap-area-weighted mean of its OAs'
`oac_features`, exactly the vector the `code` is classified from, as a 60-element float32 array.

**Design decisions**:
- **One array column rather than 60 `v01`–`v60` columns.** An HNSW index needs a single fixed-size
  array column, so wide columns would leave every consumer to pack them again. The cost is that a
  consumer wanting one variable indexes into the array (`embedding[7]`) instead of naming a column.
- **float32, not float64.** `vss` only indexes `FLOAT` arrays, and float32 halves the size (~345 MB
  uncompressed for the ~1.44m cells). The OAC inputs are given to 4 decimal places, so no precision that
  matters is lost.
- **Parquet doesn't keep the fixed size.** It has no fixed-size list type, so DuckDB writes the column
  as a list and reads it back as `FLOAT[]`. Consumers cast with `embedding::FLOAT[60]` before indexing;
  the README and the step description say so. Not cast in the step itself, since the in-memory table is
  already `FLOAT[60]` and the problem only arises after the parquet round trip.
- **No index built in the step.** The pipeline's output is parquet, which can't hold a DuckDB index;
  building one (~35 s nationally) is left to the consumer, who also picks the metric and parameters.
- **For interactive use, no index is needed at all.** A brute-force nearest-neighbour query
  (`ORDER BY ... LIMIT k`) over all ~1.44m cells, measured on the regenerated parquet:

  | Approach | Setup per session | Per query |
  | --- | --- | --- |
  | Directly on the parquet (or a view over it), `list_cosine_distance` | none | ~0.15–0.2 s |
  | In-memory table, `embedding::FLOAT[60]`, `array_cosine_distance` | ~3 s load, ~2.5 GB | ~0.04 s |
  | In-memory table plus HNSW index | + ~35–60 s build | ~0.004 s |
  | HNSW index saved in a `.duckdb` file (experimental persistence) | ~0.7 s open, 1.2 GB file | ~0.003 s |

  `list_cosine_distance` works on the `FLOAT[]` list the parquet returns, so the direct query needs no
  cast. The query cell's vector can come from a subquery
  (`(SELECT embedding FROM ... WHERE spatial_id = $cell)`), which is fine without an index; the HNSW
  index is only used when the query vector is a constant. A query of a few hundred ms is fine for
  looking up a cell or mapping its neighbours, so the EDA reads the parquet directly and builds no index.
  The index is worth building only for bulk queries, e.g. the neighbours of every cell. Its experimental
  persistence is held back because a crash while writing can corrupt the index.

**Follow-ups**:
- `bh350eef_oac.parquet` grows from 12 MB to 201 MB, since the floats barely compress. Re-run the
  BEAHIV transform to regenerate it. The transform cache compares file dates only, so after a change to
  the step's code, delete `bh350eef_oac.parquet` first; otherwise the old file is reused.
- If bulk similarity queries are needed (e.g. the k nearest neighbours of every cell), build the HNSW
  index then, or use a batch approach such as a matrix product over the vectors in numpy.

## OAC diversity per LSOA (`lsoa_oac_diversity` → `lsoa21cd_oac_diversity`)

**Why**: To indicate how homogeneous each LSOA is, i.e. whether its OAs are alike or mixed. LSOA-level
attributes such as IMD describe the whole LSOA, and the diversity shows how far that summary fits each part.

**What**: A new `Grid.ONS` transform step, `lsoa_oac_diversity`, builds `lsoa21cd_oac_diversity`: one row
per LSOA with `spatial_id` (LSOA21 code), `diversity` and `n_oa`. `diversity` is the mean distance between
the LSOA's distinct pairs of OAs on their `oac_features` vectors, sum_{i≠j} |x_i − x_j| / (n(n−1)), and 0
for an LSOA of one OA.

*Real run* (national): 2 s on top of the ~seconds `ons_hierarchy` build. 35,672 LSOAs, and all 188,880
OAs resolved to an LSOA (none dropped). `n_oa` is 5 at the median (range 1–16; 2 LSOAs have a single OA, so
diversity 0). Diversity has median 1.00, IQR 0.89–1.12 and maximum 2.57, against ~1.57 between two random
OAs nationally.

**Design decisions**:
- **The BEAHIV measure's vectors and distance, unweighted.** It reuses `beahiv_oac.cell_vectors` with unit
  weights rather than a second implementation of the pairwise distances. A cell weights by overlap area
  because it holds slivers of OAs; an LSOA holds whole OAs, and area weights would let one large rural OA
  dominate. Population weighting was considered and deferred.
- **Distinct pairs, n(n−1), not the BEAHIV n².** The first version kept the BEAHIV sum over all ordered
  pairs including i = j. With equal weights those self-pairs only scale the result by (n−1)/n. On the real
  data that pushed the median from 0.71 at 4 OAs to 0.92 at 7, and the correlation with `n_oa` was 0.45;
  distinct pairs bring it to 0.24, which is plausibly real (LSOAs with more OAs are more mixed). A lone OA
  has no pairs; it is defined as 0, since no spread is observed. **The BEAHIV measure keeps n²**: there the
  weights are area shares and the self-pairs are what keep a cell that is 99% one OA near 0. The
  distinct-pair version for weights (dividing by 1 − Σw²) would score that cell the full distance to its
  1% sliver, the same as a 50/50 cell. So the two diversities are no longer on the same scale.
- **Vectors, not labels.** A count of distinct classes or a Simpson index over the subgroup codes was
  considered. With ~5 OAs per LSOA those are coarse, and they treat two OAs either side of a class
  boundary as completely different. The vector distance sees how similar they actually are.
- **The `ons` family, OA → LSOA from `ons_hierarchy`.** It is the only OA → LSOA relation the pipeline
  has, and it is only available in the transform. Downloading the ONS lookup as an extract was rejected:
  it would duplicate a relation the boundaries already give exactly, here with no OA unresolved.
- **The step reads only `oac_features`**, not `oac` or the centroids. The labels aren't needed, and
  `beahiv_oac` already checks that the features reproduce them.
- **Raw features, so differences within a class are kept on purpose.** Most of the score is variation
  between OAs of the *same* class:
  - LSOAs whose OAs all share one supergroup have median diversity 0.89 (IQR 0.80–1.01). Those spanning
    three have 1.08 (0.98–1.18). Even LSOAs whose OAs all share one group score 0.84, against 1.00 overall.
  - The ranking agrees only loosely with distances between the OAs' supergroup or group centroids (rank
    correlation 0.48 / 0.56).

  Some of that is sampling noise in census percentages for ~300 people, which is why the ranking can look
  random when eyeballed. But differences the classification smooths over are exactly what this measure is
  meant to capture, so it was kept. Replacing each OA by its group centroid (0 when every OA shares a
  group) was considered and rejected for that reason.
- **No population weighting.** OAs are already roughly equal in population (5th–95th percentile
  190–475), so weighting by `residential_population` gave rank correlation 0.985 with the unweighted
  score. It only reshuffled the top 1% (66% kept). That top 1% leans on communal establishments: for 29%
  of those LSOAs the most outlying OA is mostly communal (care homes, student halls), against 1% overall.
  Population weights would make the largest of those OAs count *more*.

**Follow-ups**:
- The same step could cover MSOA / LAD / PFA by iterating `ons_hierarchy.above("oa21cd")`.

## OAC on the BEAHIV grid (`oac_features`, `oac_centroids`; `beahiv_oac` → `bh350eef_oa21`, `bh350eef_oac`)

**Why**: The OAC labels OAs, but the analysis unit is the BEAHIV cell. A cell needs its own OAC subgroup,
consistent with the published classification, and a measure of how mixed the OAs it covers are. The
working version was `oa-classification.ipynb` in safer-streets-eda; this moves it into the pipeline.

**What**:
- `extract/oac.py` gains two attribute-only tables, downloaded from the safer-streets fork of the OAC
  repository pinned to one commit (`oac` in `config/data_sources.json`) and cached in `raw`:
  - `oac_features`: each E&W OA's 60 classification inputs (`v01`–`v60`, asinh + range-standardised).
  - `oac_centroids`: the k-means centroid of every supergroup, group and subgroup, one row per `code`.
- A new `Grid.BEAHIV` transform step, `beahiv_oac`, builds:
  - `bh350eef_oa21`: one row per (cell, OA) with `overlap_area` (m²), a spatial join of the `bh350eef`
    extract's cells against `output_areas_2021`.
  - `bh350eef_oac`: one row per cell with `code` (OAC subgroup), `diversity` and `n_oa`.

*Real run* (national, the transform's 4 threads, under a 10 GB memory cap): the two extracts take seconds
(188,880 feature rows; 81 centroids = 8 + 21 + 52). The step takes 22 s with a 4.1 GB peak: 2,541,154
overlaps and 1,438,807 cells. All 188,880 published OA labels are reproduced. 52 subgroups appear. Half the
cells lie inside one OA (diversity 0); the maximum is 1.73, against ~1.57 between two random OAs nationally.
The results match the notebook exactly.

**Design decisions**:
- **Inputs in the `oac` extract, the grid work in a transform step.** The features and centroids are
  properties of the OAC, alongside its labels and names; projecting them onto a grid is transform work.
  The step reads only extracted tables, so it never downloads.
- **Every cell an OA touches, not just the crime cells.** The OAC describes where people live, which
  matters for cells without crime too. The cells come from the `bh350eef` extract (the whole grid), so the
  step needs neither `beahiv_counts` nor the BEAHIV UDFs and depends on no other step. Its cells are
  therefore a superset of `bh350eef_geogs`'s.
- **The overlaps as an SQL spatial join**, like the other lookups, rather than polyfilling each OA in
  Python (the first draft of this PR): 14 s against 88 s, and areas identical to 1e-11 m². The join can only
  find cells the `bh350eef` extract has, which is built from the force boundaries; 5 coastal cells where an
  OA pokes past them (6,181 m² in all) are missed. `bh350eef` has a row per (cell, force), so `ANY_VALUE`
  keeps one area for a cell straddling two forces.
- **Classification and diversity in numpy**, on the step's cursor, with the result registered back as a
  table. They're vector arithmetic over 60 variables, which as SQL would mean generated 60-term
  expressions.
- **The fork's features, not upstream's.** The upstream repo's published E&W labels are the Preview OAC,
  copied unchanged, but its E&W inputs were recalculated afterwards and reproduce only 70–81% of them. Our
  fork replaces the E&W rows with the Preview inputs (safer-streets/Output_Area_Classification#1, #2), which
  reproduce 100%. Scotland/NI rows are dropped: no OA there is on the grid, and they lack v40/v41.
- **Centroids from the fork too, not the Preview repo.** The Preview centroids were first downloaded from
  jakubwyszomierski/OAC2021-2; the fork now vendors them unchanged in `data/preview/`
  (safer-streets/Output_Area_Classification#3; byte-identical to OAC2021-2 at `c058eee`). All four URLs now
  pin the same fork commit, so one repository we control is the only source, and the inputs can't drift
  apart. The file names are unchanged, so cached raw copies are still used.
- **Top-down classification.** The Preview OAC was k-means at each level within the parent, so assigning a
  vector to the nearest supergroup, then group, then subgroup reproduces the labels exactly. A flat
  nearest-subgroup rule agrees for only ~82% of OAs on the same inputs. One centroid table holds all three
  levels; a code's length gives its level and its prefix its parent.
- **A cell vector is the overlap-weighted mean of its OAs' vectors**, then classified. Averaging the
  transformed vectors (rather than pooling raw counts and transforming) matches how the centroids
  themselves are formed, and needs no raw counts or the unpublished Preview min/max.
- **Diversity from the vectors only**: the weighted mean pairwise distance, sum_ij w_i w_j |x_i - x_j|.
  Alternatives considered in the notebook: the weighted variance (the same with squared distances) let a
  single extreme OA dominate (a care home's OA scored highest nationally); measures over the labels (entropy,
  Rao's Q, a hierarchy-weighted Gini-Simpson) were rejected because OAC labels both split near-identical OAs
  that sit near a boundary and lump socially mixed ones (Pimlico: one supergroup, but council estates beside
  private flats). The pairs are enumerated as rows (r, r+k) of the cell-sorted overlaps, one vectorised pass
  per offset, chunked to bound memory.
- **Area weights.** They assume an OA's population is spread evenly. Building-based resident weights (each
  OA's residents shared over its residential floor area, as `population_counts` does with building counts)
  fix the care-home case but were left for now.
- **Self-check against `oac`.** When `oac` is present, classifying the OA features must reproduce every
  published label or the step fails. `oac` is in `extract_inputs`, so a refreshed `oac` re-runs the check; a
  missing one (a manual GeoDS download) just skips it.
- **`code`**, as in `oac`, so the result joins straight onto `oac_classification`.

**Follow-ups**:
- Resident weights from `buildings` (floor area rather than counts, so a tower block isn't one home), for
  the diversity and possibly the label.
- `v23` ("Other religion") in the Preview E&W rows is all non-Christian religions; `v42` (SIR) uses a
  different age standardisation from the Final S/NI rows. Neither affects the E&W classification, but a
  consumer reading `oac_features` should know.

## Polygon overlaps in m², never percentages (#45)

**Why**: Overlap measures were mixed. The overlap lookups and `*_geogs` gave m² (`overlap_area`,
`{prefix}_overlap_area`), but the OSM lookups gave `overlap_pct` (0–100), the descriptions gave `prop_urban`,
`prop_suburban` and `greenspace_share` (0–1), and the `bh350eef` extract gave `proportion` (0–1). A percentage
is ambiguous: of the cell or of the polygon? The README and the docstring of the land-use lookup had in fact
described `overlap_pct` differently.

**What**: Every polygon overlap a table outputs is now an area in m² (planar BNG):
- `bh350eef_osm_landuse_lookup`, `bh350eef_osm_buildings_lookup`: `overlap_pct` → `overlap_area`, set in the shared
  `build_lookup`.
- `bh350eef_descriptions`, `hotspots_descriptions`: `prop_urban` / `prop_suburban` → `urban_overlap_area` /
  `suburban_overlap_area`; `greenspace_share` → `greenspace_area`.
- `bh350eef` extract: `proportion` → `overlap_area` (`cell_proportions` → `cell_overlap_areas`).

The rule is written into AGENTS.md (Developer Rules) and README.

**Design decisions**:
- **m², not a share of the cell.** The share stays one division away (`overlap_area / cell_area`), and an area
  says what it is. A percentage could also have been made unambiguous by naming (`cell_pct`), but m² matches
  what the overlap lookups and geogs already carry, so one convention covers every table.
- **`overlap_area` as the name**, as in the overlap lookups. Where a table has several, `{prefix}_overlap_area`, as
  in the geogs. The exception is the descriptions' `greenspace_area`: it is the named greenspace's sites summed,
  which is not the geogs' `greenspace_overlap_area` (its largest single site), so it doesn't take that name.
- **Thresholds may stay shares.** The descriptions' wording ("Urban" at half the cell, a greenspace mentioned at a
  fifth) is defined by shares, so `GREENSPACE_*_SHARE` stay as they are. They are now compared as a multiple of
  `cell_area`, and only the areas are output.
- **Descriptions classify in a later CTE.** `character` moved from `parts` to `labelled`. In `parts` an unqualified
  `urban_overlap_area` resolves to `h`'s own uncoalesced column, not the alias, so a cell with no urban land would
  read NULL ("unknown") instead of 0.
- **The descriptions' areas kept rather than dropped**, though `urban_overlap_area` / `suburban_overlap_area`
  repeat the geogs. A consumer of the labels can see why a cell was called "Suburban" without a join.
- **One PR in three commits** (OSM lookups, descriptions, `bh350eef`) rather than three PRs, so the convention
  lands in one go; each commit can be reviewed on its own.

**Follow-ups**:
- `bh350eef` must be re-extracted (no download: it is derived from `police_force_areas`), and the two OSM lookups
  and the descriptions rebuilt.
- safer-streets-eda reads the old columns: `overlap_pct` in `osm-landuse.ipynb` and `etl.ipynb`, `greenspace_share`
  in `hex_labels_batch.py` (its 0.2 threshold becomes `greenspace_area >= 0.2 * cell_area`), and `proportion` in
  `beahiv-characterisation.ipynb`. peer-hex-explorer reads only `description`, so it is unaffected.
- The domain feature tables (#37–#43) follow the rule from the start.

## OSM buildings per BEAHIV cell (`beahiv_osm_buildings`)

**Why**: `osm_buildings` was extracted but nothing used it. A building's use is spread over eight tag columns and
its level over four more, which the land-use transform's follow-ups left for a buildings step. The aim beyond this
PR is to enrich Verisk UKBuildings (`buildings`) with OSM's detail, so this entry also records how the two compare.

**What**: A new `Grid.BEAHIV` step, `transform/beahiv_osm_buildings.py`, builds `bh350eef_osm_buildings_lookup`,
the buildings' counterpart of `bh350eef_osm_landuse_lookup` with the same columns: `spatial_id`, `osm_id`,
`overlap_pct` (the part of the footprint inside the cell, as a percentage of the cell's area) and `category`. One
row per crime cell and building overlapping it. `category` condenses the tag columns to one value: 16 categories in
`CATEGORIES`, plus `unspecified` (bare `building=yes`) and `other`. The intersection SQL moved into
`beahiv_osm_landuse.build_lookup`, which both steps call. The step depends on `beahiv_counts` and skips cleanly
without the extract. No extract change, so no re-extract.

*Real run* (2026-11-08 snapshot, the transform's DuckDB settings: 4 threads, 15 GB limit): the build takes 78 s,
after 15 s to load and index the extract, with a 9.2 GB peak for the whole process. It gives 13,675,120 rows, 188 MB
of parquet, for 12,828,826 buildings in 177,238 of the 221,323 crime cells. A covered cell has 77 rows on average
and 905 at most, and buildings cover 8.4% of it on average. 816,035 buildings straddle cells (7 at most). One cell
sums past 100% (100.5), so overlapping footprints are negligible.

| category | rows | buildings | footprint in crime cells, km² |
| --- | ---: | ---: | ---: |
| residential | 7,808,557 | 7,344,536 | 659.7 |
| unspecified | 4,705,730 | 4,409,442 | 597.4 |
| outbuilding | 639,718 | 616,637 | 22.8 |
| shop | 148,161 | 131,816 | 65.2 |
| industrial | 60,084 | 51,181 | 68.0 |
| education | 59,031 | 48,104 | 54.2 |
| hospitality | 54,980 | 50,275 | 10.6 |
| worship | 33,601 | 29,473 | 12.4 |
| commercial | 31,220 | 27,438 | 17.1 |
| agricultural | 29,068 | 28,072 | 10.6 |
| civic | 25,584 | 21,949 | 13.3 |
| other | 24,584 | 23,117 | 6.6 |
| office | 24,457 | 21,500 | 12.0 |
| leisure | 11,337 | 9,649 | 9.7 |
| health | 10,746 | 8,817 | 10.7 |
| parking | 3,154 | 2,518 | 4.5 |
| hotel | 2,718 | 2,269 | 2.1 |
| station | 2,390 | 2,033 | 1.6 |

Nationally (all 14.9M buildings, not only those in crime cells) 54.1% are residential and 36.7% `unspecified`;
1,733 are underground; the largest `other` values are `construction` (10.4k), `beach_hut` (6.3k) and `ruins`
(6.3k).

**OSM against Verisk** (spot comparisons, run ad hoc; nothing in the pipeline depends on them)

- *Coverage.* OSM has 14.9M buildings and 2,161 km² of footprint; Verisk has 26.8M premises and 3,044 km² (OSM is
  71% by area). By 10 km square the median OSM / Verisk area ratio is 0.71 and the 5th percentile 0.28; squares
  under 50% hold about 4.8M Verisk premises (18%). Of the 221,323 crime cells, 200,390 hold a Verisk building's
  centroid and 174,350 an OSM building's; 26,213 have Verisk only and 173 OSM only.
- *Eight 2 km squares* (Verisk premises / OSM buildings / share of Verisk footprint that OSM overlaps / Verisk
  premises touching no OSM building): Manchester centre 2,698 / 2,655 / 93% / 5%; Leeds centre 1,791 / 1,543 / 92%
  / 10%; Soho 7,297 / 6,685 / 89% / 2%; Headingley 7,735 / 5,597 / 80% / 14%; Skipton 5,746 / 2,386 / 75% / 5%;
  Reepham (Norfolk) 991 / 910 / 64% / 24%; Middlesbrough centre 8,931 / 2,271 / 55% / 72%; Brecon 1,585 / 1,090 /
  48% / 66%. In Middlesbrough 5,800 of 7,538 residential premises have no OSM building.
- *Granularity.* OSM often draws a terrace or block as one polygon: in Soho 1,126 OSM buildings each hold two or
  more Verisk premises (3,269 between them), and Skipton has 2.4 Verisk premises per OSM building. Counts aren't
  comparable; areas roughly are.
- *Detail.* Of Soho's 3,516 Verisk "Complex use" premises, 48% sit on an OSM building with something more specific
  (restaurant 138, pub 59, clothes shop 56, theatre 33, and `building=retail|commercial|office|apartments`). The
  rest sit on a bare `building=yes`. Use tags on building polygons are thin nationally (98k `shop`, 17k `office`,
  153k `amenity`) against Verisk's 168k Retail, 486k "Commercial - mixed use" and 417k "Complex use"; `poi` nodes
  hold more (155k shops, 26k offices, about 94k food and drink).
- *Disagreement.* Of Soho's 1,281 Verisk "Office" premises, OSM calls 136 residential, so combining them needs a
  precedence rule.
- *Not examined.* Each square has 18 to 73 OSM buildings touching no Verisk premise.

**Design decisions**

- **A lookup like land use, not counts.** The first version of this PR placed each building in one cell by its
  centroid and published a per-building category table plus per-cell counts. The maintainer wanted the building ids
  that intersect each cell, as the land-use lookup gives them: every building stays traceable by `osm_id`, a
  straddling building appears in each of its cells, and counts or areas per category are a group-by on the lookup.
  The centroid version needed cell ids on the extract (and a re-extract); this doesn't.
- **Same columns and the same SQL as the land-use lookup** (`build_lookup`), so a consumer can union the two. The
  cost is the intersection: 78 s against 2 s for the centroid group-by.
- **Crime cells only**, as for every lookup on this grid, where the centroid counts covered every cell.
- **Use before building type, first match wins**, with `osm_tags.category_case`. `building=house` + `amenity=pub`
  is hospitality. Where `beahiv_osm_landuse` has the same category its tags are reused (a test holds them to it),
  so the two lookups can't drift on what a pub or a school is.
- **Every building gets a category** (land use drops the uncategorised). `unspecified` and `other` are kept apart:
  the first is OSM saying nothing, which Verisk can fill; the second is a value with no category here.
- **Level tags filter, they don't categorise.** They say where a building is, not what it is for. Buildings below
  ground (1,733 nationally) are left out, having no footprint at street level; a column for them would break the
  shared schema. Only a plain negative `layer` / `level` counts (`-1;0` spans the ground floor).
- **Stations by tag only.** The platform and train-shed rules need a spatial join to `osm_landuse`.
- **BEAHIV only**, as for land use. Another grid is the same query over that unit's cells.

**Follow-ups**

- **Verisk + OSM enrichment**: a per-premise lookup from each Verisk premise to its best-overlapping OSM building
  (and the `poi` nodes inside it), giving a combined category with Verisk as the base. A national 26.8M x 14.9M
  spatial join, and a precedence rule to design.
- **Station rules**: a building touched by 3+ platforms, or a roof over one. Until then most station buildings are
  `unspecified` or `outbuilding` (`building=roof`).
- **`other`**: `terraced`, `mobile_home`, `houseboat` and `glasshouse` could join existing categories.
- **Other grids**: `build_lookup` takes the BEAHIV cells; the H3 or hotspot units would need it to take a unit.

## OSM land use per BEAHIV cell (`beahiv_osm_landuse`)

**Why**: The `osm_landuse` extract left the category decision to the transform. This step makes it, and puts the
polygons on the BEAHIV grid so a cell can be described by what its ground is used for.

**What**: A new `Grid.BEAHIV` step, `transform/beahiv_osm_landuse.py`, builds `bh350eef_osm_landuse_lookup`. It has
one row per crime cell and categorised land-use polygon that overlaps it. The columns are `spatial_id`, `osm_id`,
`overlap_pct` and `category`, where `overlap_pct` is the part of the polygon inside the cell as a percentage of the
cell's area (0–100). There are 21 categories in `CATEGORIES`, drafted in safer-streets-eda's `osm-landuse.ipynb`.
The step depends on `beahiv_counts` and skips cleanly when `osm_landuse` wasn't extracted. The tag-to-category
`CASE` builder moved out of `extract/poi.py` into a shared `osm_tags.py`, so `poi` and this step agree on what
having a tag means (`shop=vacant` isn't a shop).

*Real run* (2026-11-08 snapshot, the transform's DuckDB settings: 4 threads, 15 GB limit): the build takes 22 s
with a 4.5 GB peak for the whole process, loading the extract included. It gives 1,954,175 rows, 34 MB of parquet,
covering 206,334 of the 221,320 crime cells. A covered cell has 9.5 rows on average and 250 at most. The most common
categories are residential (509k rows), woodland (338k), agriculture (289k) and parking (228k). In 20.8% of cells
the percentages add up to more than 100.

Tests in `tests/test_beahiv_osm_landuse.py` cover the percentages (polygons drawn relative to beahiv's own cell
outline), the category order, uncategorised and zero-overlap polygons being dropped, crime cells only, the skip
without the extract, and that every category key is an extract column. README updated (step table, DAG, a paragraph).

**Design decisions**

- **One row per (cell, polygon), not a union per (cell, category).** The maintainer asked for the long table, which
  keeps every polygon traceable by `osm_id`. Its cost is that land-use polygons nest (a car park on retail land, a
  pitch in a park), so summing `overlap_pct` per category double counts. The exact share needs a union of each
  category's polygons per cell, which can't be recovered from the table. That's deferred (Follow-ups). The earlier
  journal estimate for the union (51 s, 14 GB peak) is for all 1.46M grid cells, not the crime cells.
- **One category per polygon, first match wins**, as for `poi`. The notebook let a polygon fall in several
  categories. With one, (cell, `osm_id`) is unique and a polygon is never counted twice across categories. The order
  puts specific uses before the zones they sit in: `amenity=parking` + `landuse=retail` is parking, and a school's
  `amenity=school` + `landuse=residential` is education. Polygons in no category are dropped (`leisure=garden`, verge
  `landuse=grass`, `nature_reserve`, ...). The extract still has them.
- **The notebook's categories, less what needs `osm_buildings`.** `osm_landuse` has no buildings, so the `building`
  category goes, `shop` and `office` keep only their tags (not `building=retail|office|...`), and `station` is only
  the `railway` / `public_transport = station` tag. The notebook's platform and train-shed rules join to buildings.
  Platforms alone are uncategorised.
- **Percentage of the cell, not of the polygon.** It describes the cell. A polygon's share of itself would serve
  spreading a polygon's attributes over cells, which nothing here needs.
- **Crime cells only** (`BEAHIV_UNIT`), the convention for every lookup on this grid.
- **A step of its own, not an `OverlapFeature`.** Overlap features are built on every grid (each H3 resolution, the
  hotspot hexes) and folded into `*_geogs` as one MAX per cell. This is a long table on the BEAHIV grid only.
- **A table, not a view** (the overlap lookups are views). The intersections are the costly part, and a view would
  recompute them on every read, including the parquet write.
- **Zero-overlap rows are dropped.** `ST_Intersects` is true for a polygon touching a cell's edge, which would give
  a 0% row.
- **`osm_tags.py` at the package root**, as for `grids.py` and `beahiv_grid.py`: both phases need the rule, and the
  transform shouldn't import from an extract module's internals.

**Follow-ups**

- **Per-category shares**: a `bh350eef_osm_landuse_shares` relation (`spatial_id`, `category`, union share), if
  consumers need exact category coverage rather than per-polygon rows.
- **Stations and building uses**: the platform and train-shed station rules, and building-type shops and offices,
  need `osm_buildings` (with per-cell building counts and footprint share, as the extract's entry planned).
- **Uncategorised area**: the notebook listed the largest uncategorised values. Recheck them nationally before
  adding categories.

## Points of interest from OpenStreetMap instead of Overture (`poi`)

**Why**: `poi` came from Overture Maps places, which is built mostly from business listings. Checked
against the FSA food hygiene register (`food_outlets`, every registered food business), Overture lists
many venues that aren't there, and OSM, which we now parse anyway for `osm_landuse`, does better.

*National counts* (OSM nodes and polygons, 2026-11-08 snapshot; Overture as extracted on 2026-10-16):

| | Register | OSM | Overture |
| --- | --- | --- | --- |
| Pubs, bars, nightclubs | 40,467 | 43,289 | 68,023 |
| Hospitals | — | 1,603 | 8,822 (includes clinics) |
| Car parks | — | 254,700 | 23,567 |
| Shops | — | 261,496 | 487,199 |

*Venue-by-venue on the test boxes* (central Cardiff and Leeds, and Ilkley). A match is a similar name
(Jaro-Winkler ≥ 0.85, or one name contains the other) within 200 m, since the register's points are
postcode-based. Both directions are lower bounds, because the register uses operator names, files some
bars as restaurants and misplaces some venues. That affects both sources alike, so the comparison holds.

| Box | Register venues found: OSM / Overture | Source venues on the register: OSM / Overture |
| --- | --- | --- |
| Cardiff drink | 78% / 76% | 73% / 42% |
| Cardiff eat | 53% / 50% | 63% / 44% |
| Leeds drink | 75% / 63% | 69% / 37% |
| Leeds eat | 56% / 41% | 61% / 43% |
| Ilkley drink | 52% / 43% | 86% / 46% |
| Ilkley eat | 74% / 51% | 78% / 54% |

So OSM finds at least as many of the registered venues, and far fewer of its own are missing from the
register. Overture's unmatched Leeds bars include "Budweiser" (twice), "Barbour" (a clothes shop), a
mobile bar-hire firm, a Christmas-market stall, "Clarence Dock" and "Be At One" three times. OSM's
unmatched ones are mostly real pubs that the register files elsewhere or misplaces.

**What**: `extract/poi.py` now reads QuackOSM's cached parse of the Geofabrik PBFs (shared with
`osm_landuse` and `osm_buildings`). It keeps every OSM node whose tags put it in one of `CATEGORIES`:
`alcohol`, `restaurant`, `food`, `shop`, `office`, `gambling`, `adult`, `market`, `hospital`, `police`,
`atm` and `parking`. The columns are `osm_id`, `category`, the raw `amenity`, `shop`, `office` and
`leisure` values, `name`, `brand`, `postcode` (`addr:postcode`), `opening_hours`, the BNG point `geom`,
and `h3r9_id` and `bh350eef_id`. The 2026-11-08 snapshot gives 305,144 rows. The run takes 14 s with a
1.4 GB peak, because it reuses the cached parse. The Overture `poi` entry is gone from
`config/data_sources.json`. `overturemaps` stays, as `streetlights` still uses it. Tests in
`tests/test_poi.py` cover the categories and their precedence, nodes only, the columns and the grid
cells. The Overture integration test is removed. README updated (dataset table, DAG, a paragraph).

**Design decisions**

- **Our own `category`, not Overture's taxonomy.** OSM's tags don't map onto Overture's
  `basic_category` without inventing a correspondence (which of 25 `*_store` values is
  `shop=newsagent`?). A short list of categories, each a set of tag values, matches what consumers
  actually count. The raw tag columns are kept so a consumer can refine a category (`shop=supermarket`).
  `basic_category`, `primary_category`, `alternate_category` and `poi_id` are gone: **this is a breaking
  schema change** for the consumers listed under Follow-ups.
- **One category per POI, first match wins.** The order settles features with several tags: a cafe
  tagged `shop=bakery` is `food`, a bookmaker is `gambling` rather than `shop`. `shop=vacant`,
  `shop=disused` and `=no` aren't shops. `amenity=pharmacy` counts as a shop, as Overture's
  `pharmacy_and_drug_store` did. `amenity=parking_space` (a single bay) is in no category.
- **Nodes only.** A POI is literally a point. A venue mapped as its building or site is a polygon, and
  it's already in `osm_buildings` or `osm_landuse` with the same `amenity` / `shop` / `office` tags.
  Folding polygons in as points inside them was tried first: it needed a dedup rule for a venue drawn
  both ways (about 2.5k node/polygon pairs nationally with matching or missing names), and it duplicated
  the polygon tables. The cost is that `poi` alone undercounts any category often drawn as an area:
  - pubs, bars and nightclubs: 19,490 nodes against 23,798 polygons;
  - hospitals: 225 nodes against about 1,400 site polygons;
  - car parks: 15,933 nodes against 238,751 polygons.

  A count per cell has to take the polygons from the other two tables.
- **The category keys must be ones QuackOSM already selects** (`osm_landuse.TAGS_FILTER`; a test
  checks). Adding a key such as `tourism` (hotels) or `healthcare` changes QuackOSM's cache key and
  forces a cold parse, the one that peaked at 15.6 GB.
- **`depends_on=("osm_landuse",)`**, as for `osm_buildings`: it doesn't read that parquet, but running
  second means it reuses QuackOSM's cache instead of a concurrent parse.

**Follow-ups**

- **Consumers to update** (not in this repo). Each counts with Overture's `basic_category`:
  - peer-hex-explorer `data.py` (`CHARACTERISATION_QUERY`, and `SHOP_CATEGORIES`);
  - safer-streets-eda `generate_hotspots.py`, `hotspot_archetype.py` and `hex_features.py`
    (`SHOP_CATEGORIES`), plus the characterisation notebooks.

  The mapping:
  - `n_alcohol` (`bar`, `alcoholic_beverage_venue`, `lounge`, `inn`) → `category = 'alcohol'`. Inns
    (hotels) have no equivalent: `tourism` isn't parsed.
  - `n_food` (`casual_eatery`, `fast_food_restaurant`, `food_service`) → `category = 'food'`.
  - `n_shops` (`SHOP_CATEGORIES`) → `category = 'shop'`.
  - `n_hospital` (`hospital`, `emergency_department`) → `category = 'hospital'`.

  Because `poi` is nodes only, the alcohol, hospital and parking counts should add the polygons in
  `osm_buildings` / `osm_landuse` with the same tags (by centroid, or `ST_PointOnSurface`). Hospitals
  need this most. Expect every count feature's scale to change, and models fitted on the Overture
  features to need refitting.
- **Shops are unvalidated.** There's no register to check them against, unlike food and drink.
- **`food_outlets` keeps 26 Northern Ireland venues.** Their postcodes are lower case (`bt33 0AL`), and
  the `BT` filter is case-sensitive.

## Extract OpenStreetMap land use and buildings (`osm_landuse`, `osm_buildings`)

**Why**: Our land-use layers are UKCEH land cover (urban/suburban) and OS Open Greenspace. Neither says
which ground is retail, commercial, industrial, a car park, school grounds or a pedestrianised square.
OSM does. The plan is to work out per-cell overlap areas on the BEAHIV grid for chosen categories, and
that transform comes next. The exploration is in safer-streets-eda's `osm-landuse.ipynb`: OSM's tags,
read from the raw PBFs, cover more of a city centre than Overture's `land_use` (76–79% against 71–75%
on the Cardiff and Leeds test boxes). They also have more classes.

**What**: A new optional extract module, `extract/osm_landuse.py`, yields two datasets, each with one
row per OSM way or relation (`osm_id`: `way/123`, `relation/456`), a column per tag holding its raw
value, `name`, `area_m2` and the BNG `geom`:

- `osm_landuse` holds the land use: the `landuse`, `leisure`, `amenity`, `natural`, `shop`, `office`,
  station, `highway`, `area_highway` and `place` columns.
- `osm_buildings` holds every polygon with a `building` tag other than `no`: the `building`, `shop`,
  `office`, `amenity`, station, `landuse` and `leisure` columns.

Both also carry the `layer`, `level`, `tunnel` and `location` tags. (The first version split
attributes from geometry instead, as `osm_landuse` and `osm_landuse_geom`; see below.)

The source is Geofabrik's England and Wales PBFs, read with QuackOSM (new dependency), with the URL
and regions in `config/data_sources.json` under `osm`. On the 2026-11-08 snapshot this gives
3,886,198 polygons, 5,162 of them pedestrian areas. Tests cover the tag filter, the two-table split,
BNG areas and coordinates, and choosing a PBF snapshot. They run offline: QuackOSM's output is replaced
by a fixture in its schema. README updated (dataset table, DAG, a paragraph on the tables).

**Design decisions**

- **QuackOSM over DuckDB's `ST_ReadOSM` or Geofabrik's free GeoPackage.** `ST_ReadOSM` returns raw
  nodes, ways and relations, so we'd have to assemble multipolygons ourselves. The free GeoPackage's
  `landuse_a` layer only has `landuse=*` and drops pedestrian areas, which leaves about 15 points less
  coverage in the test boxes. QuackOSM builds polygons from closed ways and relations and caches its
  parse in `raw/quackosm`. The cost is a heavy dependency (it pulls in arro3, geoarrow, osmfinder and
  rq-geo-toolkit) and the memory use below.
- **Two tables, split by geometry role** (replacing a first split into attributes and geometry). On
  the 2026-11-08 snapshot buildings are 14,930,556 polygons and 2,161 km²; land use is 3,709,478
  polygons and 114,025 km². They need different transforms. Land-use polygons nest and overlap, so a
  per-cell share needs a union per (cell, category), which costs in proportion to the polygons, and at
  3.7M it is back to the benchmarked size (51 s, 14 GB peak, batched, for all 1.46M `bh350eef` cells).
  Buildings barely overlap: summing their intersection areas overstates the union by 6.2% on the
  central Leeds box (`building=retail` shopping centres drawn round the shops inside them) and 0.08% on
  the Ilkley box. Their shops, offices and amenities can be counted per cell rather than measured.
  - The attribute/geometry split bought nothing for reading: parquet is columnar, so a query on tag
    columns never reads `geom`. It also didn't shrink the transform, which imports every extract table
    into memory and indexes every `geom` column, whichever table it's in.
  - `building=no` means "not a building" (881 polygons, half of them shops or amenities drawn as
    areas), so those polygons are land use. `building: True` had been selecting them as buildings.
  - The 9,878 buildings that also carry `landuse`, `leisure` or `natural`, and the 809 with a station
    tag, are buildings with those columns kept. Platforms (6,698) are land use, so the station rule is
    a join across the two tables.
  - Both come from one QuackOSM parse. `osm_buildings` declares `depends_on=("osm_landuse",)` even
    though it doesn't read that parquet: the edge makes it run second and hit QuackOSM's cache,
    rather than both parsing at once.
- **Every filter key is a column; no primary class.** A polygon can be `leisure=park` and
  `landuse=grass`. Choosing one class would be a category decision, which belongs in the transform, so
  the extract stays lossless for the keys it selects on. Values are raw OSM, typos included (there is a
  `landuse=residnecial`).
- **The tag filter lives in code, not the catalogue.** Unlike `poi`'s categories, the filter is tied to
  the SQL gate and to the output columns, so changing it in JSON alone would break the schema. The
  URL and regions, which are the source, are in the catalogue.
- **A SQL gate keeps footway lines out of QuackOSM.** Pedestrian areas need
  `highway=pedestrian|footway` in the filter, but nearly all such ways are lines. A Wales-only trial
  with the lines left in was killed (exit 137), while the gated one peaked at 2 GB. The gate drops
  those highway ways unless they have `area=yes`, `type=multipolygon` or another land-use key (it
  dropped buildings too until they were added; see below). The first version
  missed that last case and lost 106 polygons, e.g. `amenity=marketplace` streets. Checking against an
  independent run of the notebook's filter caught it, and the final output contains every polygon
  that run had.
- **The PBF is cached under its dated name** (`england-261108.osm.pbf`, resolved from `-latest`'s
  redirect), so the snapshot in use is visible. The newest cached one is used until `--force-download`.
- **No `ST_MakeValid` in the extract.** `index_geometry_tables` already repairs geometry when the
  transform imports the table.
- **`amenity=parking_space` is dropped** (added after the first extract). These are single bays:
  198,559 polygons, median 12 m², each inside an `amenity=parking` car park that the extract keeps.
  They were 5% of the rows and add almost no area. A bay that also has a `landuse`, `leisure` or
  `natural` tag is kept (6 polygons on the 2026-11-08 snapshot). The rule is `POLYGON_FILTER`, applied
  to QuackOSM's output rather than added to `SQL_FILTER`. Changing `SQL_FILTER` would change
  QuackOSM's cache key and force a cold parse, with its 15 GB peak; this way a re-extract reuses the
  cached parse. Every other `amenity`, `landuse` and `leisure` value is still selected (`quarry`,
  `orchard`, `railway`, `religious`, `garages`, `swimming_pool`, `outdoor_seating`, ...). The
  categories are the transform's decision. The parking-space-only extract has 3,687,645 polygons.
- **Buildings, shops, offices and train stations are selected** (added after the first extract).
  Comparing with the separate `osm_land_use` project's build showed the gap. Of its 13.4M OSM
  objects, 3.3M are buildings and 139k are `shop`, `office`, station, `tourism` or `museum` polygons.
  Another 116k amenity polygons (32k places of worship, 20k pubs, 13k takeaways, ...) are buildings
  that the `NOT building` gate removed. Shops, offices and stations matter most for crime. `building`,
  `shop` and `office` take any value, and `railway` / `public_transport` take `station` or
  `platform`. Each is a column, as before.
  - **Station rule in the transform.** Most station buildings are only `building=yes`, and the big
    ones are a `building=roof` train shed. `osm_land_use` finds them with three rules: a station tag,
    a building touched by 3+ platforms, or a roof over a platform. That's a category decision, so it
    goes in the transform. The extract keeps the platforms and also `layer`, `level`, `tunnel` and
    `location` as columns (`LEVEL_TAGS`), so underground platforms (tube stations) can be excluded.
  - **Roads stay out.** OS Open Roads (`open_roads`) is the road network. `osm_land_use` buffers 6.65M
    OSM highway lines to their width, which is most of its rows.
  - **Verisk overlaps.** `buildings` (Verisk UKBuildings, 26.8M premises with `premise_use`) is a more
    complete building layer. What OSM adds is its tags (`shop=*`, `office=*`, `amenity=*`, station
    and platform), which the extract keeps together with the outlines.
  - **Cost.** `SQL_FILTER` changed, so QuackOSM's cache key changed and the next run is a cold parse.
    That run is bigger than the measured one below, since it adds several million buildings. Run it on
    its own and under a memory cap. It gave 18,640,034 polygons; its peak hasn't been measured.

**Peak memory (unresolved)**

*Measured.* These are from one cold run of `data extract --only osm_landuse --only osm_landuse_geom` (the
first version, before buildings)
over England and Wales. The process tree was sampled every second. The run took 213 s.

| Process | Peak RSS |
| --- | --- |
| Whole tree | **15.6 GB** |
| Main `data` process | 12.5 GB |
| QuackOSM workers | up to 15.1 GB |

The three peaks needn't coincide. An earlier run, timed with `/usr/bin/time`, had a 12.7 GB peak for
its largest process. Wales alone peaks at 2 GB and takes about 20 s. The machine has 30 GB of RAM,
with about 14 GB free before the run. Warm runs, which read QuackOSM's cache, haven't been measured
on their own, so it's unknown how much of the main process's 12.5 GB is the parse.

*What happens.* QuackOSM runs its heavy SQL in a worker process, started with multiprocessing `spawn`
(hence the `__main__` guard the `data` script already has).

- **Memory limit.** Each worker opens DuckDB with DuckDB's default limit of 80% of RAM: 24.3 GiB
  here. That's sized against total memory, not what is free.
- **Failure.** A worker reaching the limit fails with "failed to pin block of size 256 KiB (24.3
  GiB/24.3 GiB used)", aborts (the `terminate called after throwing ... OutOfMemoryException` lines)
  and exits non-zero.
- **Recovery.** QuackOSM treats the non-zero exit as a `MemoryError` and retries the step. It tries
  another grouping method first, then fewer rows per group. For steps in its own process, it halves
  the threads.
- **Watchdog.** QuackOSM also kills a worker when machine-wide memory use passes about 97%, or when
  the machine is swapping heavily.

Each cold run prints two or three of these tracebacks. The output is still complete: it was checked
against an independent run. The retries add time, but how much hasn't been measured.

*Why it matters.*

- **A full build could lose everything.** In a full `data build` the parse competes with every other
  extractor in the same process. If the kernel's OOM killer fires, it picks the largest process, which
  is the whole `data` run. A SIGKILL can't be caught, so the rule that a failed *optional* dataset is
  skipped doesn't protect the build, and every extract in flight dies with it.
- **Shared machines.** Other users and sessions on the same box compete for the same memory.
- **Smaller machines are untested.** QuackOSM picks a smaller group size from total RAM, so a 16 GB
  machine may cope, just more slowly.

*Options* (none implemented yet):

1. **Cap QuackOSM's DuckDB through `duckdb_conn_kwargs`** (untested), e.g.
   `{"config_kwargs": {"memory_limit": "6GB"}}`. QuackOSM passes these settings to its main connection
   and to its worker, so this works on any platform and is a one-line change. The unknowns:
   - Not every DuckDB operator can spill to disk, so it may only turn into more retries, or into a
     failure.
   - Memory outside DuckDB (Python, Arrow) isn't capped.
   - The worker pool runs one process at a time, so expect about twice the limit (main connection plus
     worker).

   **This is the first thing to try**, using the same sampler.
2. **QuackOSM's own `memory_limit=` argument isn't a cap.** It replaces the total that QuackOSM
   sizes its row groups and watchdog against, but the usage it compares that total with is still
   machine-wide. Set it below what the machine is already using and the watchdog kills every worker
   at once, which the notebook found. It might help alongside option 1, to make QuackOSM pick smaller
   row groups.
3. **A cgroup cap: `systemd-run --user --scope -p MemoryMax=… -p MemorySwapMax=0`.** This is what
   the notebook does. It's a hard kernel limit, and DuckDB and QuackOSM both read the cgroup and size
   themselves to it. Going over the cap kills only the child, so the failure comes back as an ordinary
   error and the optional dataset is skipped as designed.
   - It means running QuackOSM in a subprocess with its arguments passed as JSON.
   - It only works on Linux with a user systemd session: not on Windows or macOS, and not in most
     containers or CI.
4. **Run the parse in a plain child process.** This doesn't lower the peak, but an OOM kill then hits
   the child rather than the build, so a failure is a skip again. It works on any platform, and
   combines naturally with option 1. It's the fallback where option 3 isn't available.
5. **Fewer threads** (`cpu_limit=`). DuckDB's hash tables shrink with the thread count, at the cost of
   time. Untested.
6. **Keep the cold parse out of the concurrent build.** This could be a generic `Dataset` flag that
   makes the pipeline run a dataset alone (AGENTS.md rules out per-dataset control flow in the
   orchestrator), or just guidance to run `data extract --only osm_landuse` by itself after a new
   snapshot. It avoids the contention but slows the build, and it doesn't lower the peak.
7. **Shrink the input** with `osmium tags-filter` before QuackOSM sees it. This adds an external
   binary. Parsing England and Wales separately gains little, because England is about 90% of the
   input.

Suggested order: try option 1 (perhaps with option 5) and measure. If the peak doesn't come down
enough, use option 3 on Linux, with option 4 everywhere else so a failure is at least a skip.

**Follow-ups**

- Settle the peak-memory issue (above) before this runs inside a full `data build`.
- Old PBF snapshots and their QuackOSM caches (about 2.5 GB per snapshot) accumulate in `raw/`.
  Nothing prunes them.
- The BEAHIV overlap-area transform per land-use category is next, with per-cell building counts and
  footprint share alongside.
- The transform imports every extract table into its in-memory DuckDB, so `osm_buildings` (14.9M
  polygons) is loaded and RTree-indexed on every run, used or not. A per-dataset way to leave a table
  in parquet and read it in batches would avoid that.

## Place workplace population in residential-only OAs

**Why**: `population_counts` dropped an OA's whole workplace population when the OA had no Non
Residential or Mixed Use building. 22,224 OAs (about 12%) contain only Residential buildings, so 1.38M
of WP001's 27.67M workers (5.0%) never reached the grid. WP001 counts people who work mainly at or from
home, or have no fixed workplace, in their home OA. In a residential-only OA these are most of the
workplace population, and they really are in the Residential buildings that had a weight of 0.

**What**: In `_allocation_sql`, an OA whose summed workplace weight is zero (or NULL) shares its
workplace population by the residential weights instead. Every other OA is allocated as before. The
H3, hotspot and BEAHIV tables all pick this up, since they share the SQL. On the current extract, the
workplace population allocated to `h3r9_population_counts` rises from 94.9% to 99.9% (26,270,394 →
27,655,194). The residential allocation is unchanged at 99.9%. The H3 test fixture gains a third OA
with populations but no buildings, which are still unassigned. OA2, which is residential only, now
receives its workers. The hotspot test now expects the fallback's two-thirds share of workers. The
docstrings and README are updated.

**Design decisions**

- **The fallback uses the residential weights.** Home workers live where residents live, so they are
  spread the same way: one share per Residential building. Mixed Use buildings don't come into it,
  because an OA containing one already has a positive workplace weight. The alternative was floor area
  of the residential buildings. That would bring back the large-footprint bias the residential
  allocation dropped in the previous entry.
- **The fallback only applies when an OA has no workplace weight.** A mixed OA still sends all of its
  WP001 count, home workers included, to its shops and offices. Splitting home workers out properly
  needs another Census table (see Follow-ups). The user chose the simple fix for now.
- **The fallback lives in the share, not as a second pass.** It is a `CASE` on the OA's window sum
  (a named `WINDOW oa`, so the partition is written once), so the shares still sum to 1 per OA and the
  per-cell `SUM` is unchanged. Named windows are standard SQL; see DuckDB's
  [WINDOW clause](https://duckdb.org/docs/sql/query_syntax/window).

**Follow-ups**

- **Split home workers out of WP001 using TS058.** Census 2021 TS058 (distance travelled to work, nomis
  `NM_2075_1`, per OA of residence) has "Works mainly from home" (8.67M in England & Wales) and "offshore,
  no fixed place or outside the UK" (4.01M). WP001 places both in the home OA, so per OA,
  `WP001 = those two + people commuting in`. The enhancement would be a new optional extract, fetched
  from the nomis API like `residential_population` (it needs `NOMIS_API_KEY`). Home workers would go by
  the residential weights and only the commuters by floor area. Caveats:
  - Census Day (21 March 2021) fell during lockdown, so 31% working mainly from home overstates today's
    figure. Placing them correctly makes the 2021 data internally consistent, not current.
  - "No fixed place" workers aren't really at home during the day. They are placed there only because
    WP001 puts them there.
  - Statistical disclosure control means `WP001 − home workers` can go slightly negative in an OA, so it
    would need flooring at 0.
- Two cases are still unassigned. The 148 OAs with no buildings (36.9k residents, 16.3k workers) are
  probably new-build estates missing from the Verisk data. The 84 OAs with only Non Residential
  buildings hold 21.4k residents.

## Switch the BEAHIV grid to 350m edge-to-edge (`bh350eef`); move to beahiv 0.1.0

**Why**: The BEAHIV grid was sized by its side (202 m, flat). Cells are better stated by their width
across (350 m edge-to-edge), the figure a reader can check on a map. beahiv 0.1.0 adds that measure. It
also made sizes keyword-only, so tooling no longer imported against the sibling checkout
(`encode() takes 2 positional arguments`). It moved the grid origin and changed the id layout too, so
every stored `beahiv202` id is unusable: beahiv 0.1.0 rejects them as "reserved bits set".

**What**: Two commits. The first moves to the 0.1.0 API (`size=` / `orientation=` by keyword,
`beahiv[arrow]>=0.1.0`, re-locked) and corrects the id-width comments: every id is now below 2**52,
not 2**61. The second sets `beahiv_grid` to `SIZE = 350`, `MEASURE = Measure.EDGE_TO_EDGE`,
`ORIENTATION = FLAT`. The grid key becomes `bh350eef`, which renames every relation on the grid
(`bh350eef_crime_counts`, `_geogs`, `_descriptions`, the lookups), the `bh350eef_id` column on every
point extract, and the grid extract itself (`extract/bh350eef.py`, dataset and parquet `bh350eef`).
Descriptions, docstrings, the `--grid` help, README (prose, tables, DAG) and tests follow.

**Design decisions**

- **The geometry barely moves.** 350/√3 ≈ 202.07 m per side, against 202 m, so the cell area goes from
  106,012 m² to 106,088 m² (+0.07%). It is still within a percent of H3 res 9, so the reason the grid
  exists is unchanged. What changes is which figure is a whole metre, the ids, and the names.
- **The key is derived from all three parameters**: `bh{SIZE}{ee|el}{f|p}`, through two small tag
  maps. beahiv treats a different measure or orientation at the same size as a different lattice, so a
  key built from the size alone (`beahiv350`) could name two incompatible grids. Deriving the key keeps
  the existing rule that changing the grid renames its tables. The alternative was a literal
  `KEY = "bh350eef"`, simpler to read but able to drift from the parameters without anything failing.
  `el` / `p` name the unused cases only so the maps are total.
- **The extract is renamed with the transform outputs.** Its ids are incompatible with the old
  `beahiv202.parquet` anyway, and a kept name would let a stale file be read as the new grid. A
  size-neutral name (`beahiv`) would have avoided renaming the module on the next resize, but it would
  give up exactly that protection. The module, dataset and table now take their name from `KEY`, so the
  only literal left is the module filename.
- **The step / family names are not renamed** (`beahiv_*` steps, `Grid.BEAHIV`, `--grid beahiv`). They
  name the family, which a resize doesn't change.
- **`SIDE_LENGTH` becomes `SIZE`.** With an edge-to-edge measure the stored size is no longer a side
  length (beahiv's `CellIndex.side_length` is the geometric one, ≈ 202.07), so keeping the old name
  would mislead.
- **The tests restate the closed form for edge-to-edge (`√3/2·d²`) and assert the measure first.** So
  the analytic check stays independent of beahiv's own geometry. A size read as a side length would be
  out by a factor of 3, which the test would catch.

**Follow-ups**

- **Every extract must be re-run** (`data extract --all`). Until a point layer is re-extracted it has no
  `bh350eef_id`, and its BEAHIV counts are skipped without any error (`beahiv.tagged`).
- **The old `beahiv202*` parquet files (and `beahiv_202_england_wales.zip`) are orphaned in the data
  directory.** Nothing reads them and they can't be decoded; delete them by hand.

## Keep only secondary-age schools

**Why**: The `schools` layer is meant to mark places where secondary-age young people gather, but it held
every open GIAS establishment. Primaries, infant and nursery schools made up most of it.

**What**: The schools extract now keeps a school only if it takes pupils aged 13 or over
(`statutoryhighage > MAX_PRIMARY_AGE`, 12). GIAS has no ages for Welsh schools, so in Wales a school is
dropped instead when its name marks it as a primary or nursery, in English or Welsh
(`WELSH_PRIMARY_NAME_PATTERN`). On the 2026-09-04 export this cuts the table from 26,489 rows to 7,775.
The 7,121 English schools are 3,172 secondaries, 289 sixth-form colleges, 160 all-through schools, 87
middle schools, and 3,413 independent, special and alternative-provision schools; the other 654 are
Welsh, down from 1,393. The descriptions follow it: `near <school>` in `beahiv202_descriptions` now only
names a school with a secondary cohort. The dataset `description`, docstrings and README (including a
new data-quality caveat) are updated. The test fixture now has a primary (oldest pupils 11), an 8–12
middle school, an all-through school, and a Welsh primary and secondary. A parametrised test lists the
names the Welsh pattern must and must not match.

**Design decisions**

- **`statutoryhighage > 12`: the school has a secondary cohort.** The layer marks where teenagers gather,
  and a 4–18 academy or a 3–18 independent school with a prep department has a full secondary cohort on
  site. The alternatives considered:
  - `statutorylowage >= 11` (every pupil 11+, 4,699 English schools) drops those schools just because
    they also teach younger children: 160 all-through schools and about 2,170 independent or special
    schools.
  - `statutoryhighage > 11` keeps about 30 more schools whose oldest pupils are 12: three primaries, two
    8–12 middle schools and some small independents. These have no teenagers.
  - `statutoryhighage >= 11` keeps nearly every primary, since a primary's high age is 11.
- **Age rather than `phaseofeducation_name`.** About 4,300 English independent, special and PRU
  establishments have phase "Not applicable", but every one has an age range. Filtering by phase would
  drop all of them, including independent secondaries.
- **Welsh primaries are dropped by name.** The pattern matches Nursery and Primary, Infant(s), Junior(s),
  "C.P."/"VCP" (county primary), "3-11" and children's centres. In Welsh it matches the stems of Cynradd
  (primary) and Meithrin (nursery), since they mutate after "Ysgol" (Ysgol Gynradd, Ysgol Feithrin), plus
  Babanod (infants) and Iau (juniors). Checked against the Welsh Government's sector labels, it drops
  722 of the 1,071 Welsh primaries and nurseries and no secondary, middle or special school. Nursery and
  Primary alone would have caught only 561. The alternatives considered:
  - Keeping every Welsh school leaves Wales full of primaries, unlike England.
  - Joining the Welsh Government's DataMap list would label every maintained school correctly, but it
    adds a second download and a join. The name filter is a stopgap; the cross-reference is the proper
    solution (see Follow-ups).
- **Wales is identified by `gor_code = 'W'`.** This is GIAS's "Wales (pseudo)" region and covers all
  1,393 open Welsh schools. Matching the "Welsh establishment" type would miss one Welsh special post-16
  institution.
- **Filtering happens in the extract.** Downstream steps only read the name, capacity, cell id and
  catchment, so nothing else changes. Dropping rows before the isochrones are built also cuts the
  extract's slowest step (one bounded Dijkstra per school) by more than 3×.

**Follow-ups**

- **The proper solution for Wales is to cross-reference the Welsh Government's schools data.** The name
  filter is a stopgap: about 350 Welsh primaries are still kept because they are named only for their
  place (e.g. "Ysgol Melyd"). The Welsh Government publishes its maintained schools on DataMap Wales (WFS layer
  `geonode:maintained_schools_wg`, OGL), with a `sector` (secondary 173, middle 31, special 39, primary
  1,192, nursery 5), BNG points and pupil numbers. It joins to GIAS on
  `la_code * 10000 + establishmentnumber` (1,291 of 1,393 match), and filtering on its sector would close
  the gap. The 102 that don't match are mostly independents and PRUs, for which no Welsh source gives a
  phase, so the name filter would remain their fallback.
- **GIAS drops Welsh schools with no coordinates.** 142 Welsh schools that GIAS marks as open have no
  easting/northing, so they're dropped today; 8 secondary, 8 middle and 7 special among them. The
  DataMap layer has coordinates for all of them.

## Assign residential population per building, not by floor area

**Why**: Weighting residents by floor area sent too much of an OA's population to a few large
residential footprints and too little to ordinary houses. Floor area is a reasonable stand-in for
workplace capacity, but a poor one for how many people live in a building.

**What**: In `population_counts`, a building's share of its OA's residential population is now just its
use weight: 1 for Residential, 0.5 for Mixed Use, normalised within the OA. The workplace allocation is
unchanged (floor area × use weight). This applies to the H3, hotspot and BEAHIV tables, which all share
`_allocation_sql`. The docstrings, the step `description` and the README are updated. The test fixture
now gives a residential building a larger floor area, so the test fails under area weighting.

**Design decisions**

- **"Unit" means a Verisk premise (building).** The buildings extract has no dwelling or address count,
  only a single `uprn` per premise, so a building is the finest unit available.
- **Mixed Use keeps half a share.** It still sits 50-50 between the two pools, as before; only the area
  factor was removed from the residential side.
- **A residential building with no size data now gets a share.** Before, a missing `gross_area` and
  `premise_area` made its weight NULL and excluded it.

**Follow-ups**

- A block of flats counts the same as a detached house. A per-building dwelling count (e.g. UPRNs
  from AddressBase) would let residents be weighted per dwelling.

## Add floor area to the building counts

**Why**: A count of non-residential buildings treats a kiosk and a shopping centre as equal. Floor
area is a better measure of how much commercial activity a cell holds. For residential buildings the
count is still the measure we want.

**What**: Every row of `{h3r9,beahiv202,hotspots}_building_counts` now has a `floor_area` column next to
`building_count`. It sums `COALESCE(gross_area, premise_area)`, so total floor area falls back to the
footprint where the floor count is unknown, and a Mixed Use building contributes half its area. A new
H3 test pins down both measures, and the hotspot and BEAHIV tests check `floor_area` too. The README,
docstrings and step `description` are updated.

The PR also tidies one thing up. `building_counts`, `population_counts` and `streetlight_counts` each
had their own `RESOLUTION = 9`; they now import `H3_RESOLUTION` from `grids`, the constant `H3_ID` is
built from, so the `h3r9_*` table name and the id column it reads can't disagree. An unused duplicate in
`extract/buildings.py` is removed.

**Design decisions**

- **A new column rather than replacing the count.** Putting area into `building_count` on Non
  Residential rows would mix units in one column. Making the count NULL there would silently break
  peer-hex-explorer, which sums `building_count` over Non Residential + Mixed Use rows. The extra
  column costs one SUM and leaves consumers to pick a measure for each class.
- **Mixed Use is halved.** This matches the 50-50 residential/non-residential split in
  `population_counts`. It applies to the Mixed Use row's `floor_area` only; its `building_count` is
  unchanged.
- **The same floor-area rule as `population_counts`**: `gross_area`, falling back to `premise_area`.
  Both are in the buildings extract since #13, so there is no guard for an older cached parquet. One
  that lacks them makes the step fail, and the fix is to re-extract buildings.
- **`map_simple_use` is still the classifier.** Whether `premise_use` would classify buildings better
  is deferred.

**Follow-ups**

- peer-hex-explorer's `n_nonres_buildings` should move to `SUM(floor_area)` over Non Residential +
  Mixed Use rows. That change belongs in its own repo.
- Revisit `map_simple_use` vs `premise_use` (TODO.md).

## Make `station_usage` a required dataset

**Why**: Once `naptan` drops rail stop types (entry below), `station_usage` is the only place rail
stations appear. As an optional dataset, a failed ORR or NaPTAN-XML download would be skipped with a
warning, and the build would carry on with no rail stations at all.

**What**: `station_usage` is now `optional=False`. A failed extract aborts `data extract`, and a
missing `station_usage.parquet` aborts the transform's import, the same as crime and boundaries.
README's dataset table and AGENTS.md's list of required datasets are updated.

**Design decisions**

- **Required rather than a fallback to NaPTAN rail.** The alternative was to keep it optional and
  have `naptan` keep its rail rows whenever `station_usage` is absent. That couples the two
  extractors, and the meaning of `n_stops` would change from build to build. Failing loudly keeps
  the output consistent.
- **The trade-off is that the build now depends on two more remote sources** (the ORR CSV and the NaPTAN
  area-910 XML). Both are cached under `raw/` after the first download, so only a fresh data
  directory or `--force-download` is exposed. Stations that aren't matched are still dropped with a
  warning rather than aborting, because a few missing stations shouldn't block a build.

**Follow-ups**

- When ORR's annual URL changes and the old one is withdrawn, a fresh build will fail until
  `config/data_sources.json` is updated. Previously it would have skipped quietly.

## Drop national rail from `naptan`

**Why**: Issue #28, point 2. Now that `station_usage` gives each mainline station a point and its
footfall, NaPTAN's rail rows double-count stations. Consumers derive `n_stops` from
`COUNT(*) … GROUP BY` cell on `naptan.parquet`. A large station has many `RSE` entrance rows, which
inflate the stop count in exactly the cells where `station_usage` already measures footfall. In the
2026 extract, rail was 6,418 of ~388k rows (2,672 `RLY`, 3,743 `RSE`, 3 `RPL`).

**What**

- The `naptan` extractor drops StopTypes `RLY` / `RPL` / `RSE` (`RAIL_STOP_TYPES`). The `rail`
  `stop_category` no longer appears.
- The test fixture now includes all three rail types and asserts they're dropped. The README dataset
  table, docstrings and `description` are updated to match.

**Design decisions**

- **Filter in the extractor, not in each consumer.** The alternative was to keep rail in the parquet
  and add `WHERE stop_category <> 'rail'` to every consumer's count (peer-hex-explorer and the
  safer-streets-eda notebooks and `generate_hotspots.py`). That keeps the data complete, but it spreads
  edits across repos and every future consumer has to remember the filter. Dropping rail at source
  fixes every existing count on the next extract. Nothing is lost, because `station_usage` holds the
  station locations.
- **Tram / metro / Underground stay.** ORR Table 1410 covers mainline stations only, so
  `MET` / `PLT` / `TMU` remain NaPTAN's job. Interchanges that are both (e.g. Whitechapel) show up in
  both datasets. That's accepted, because one is a stop count and the other is footfall.

**Follow-ups**

- Re-run `data extract --only naptan` so consumers pick up the rail-free counts.
- A transform step rolling `station_usage.entries_exits` onto the grids is still deferred. Consumers
  can `SUM(entries_exits) GROUP BY h3r9_id` / `beahiv202_id` directly.

## Add `station_usage`: ORR passenger entries/exits per rail station

**Why**: Station footfall is a strong driver of street crime nearby. NaPTAN tells us where stations
are, but not how busy they are. ORR's annual *estimates of station usage* give passenger counts for
every GB mainline station.

**What**

- A new optional dataset `station_usage` ([station_usage.py](src/safer_streets_tooling/extract/station_usage.py)),
  built from ORR Table 1410 (2024-25, 2,589 stations). It holds entries and exits by ticket type,
  total, rank, interchanges, the main origin/destination station, ORR's quality and closure notes,
  NLC, CRS, region and facility owner, plus a BNG point and `h3r9_id` / `beahiv202_id`.
- A `station_usage` catalogue entry holding the ORR CSV URL, the NaPTAN rail-area XML URL and
  `crs_overrides`.
- Offline tests: [test_station_usage.py](tests/test_station_usage.py).

**Design decisions**

- **Located by CRS against NaPTAN's rail XML (ATCO area 910), not by name against the `naptan`
  parquet.** Table 1410 has no coordinates, in its CSV or its ODS. The national NaPTAN CSV keys rail
  stops by TIPLOC and has no CRS, so joining to it would mean fuzzy name matching across about 2,600
  stations. The area-910 XML (27 MB, no API key) cross-references CRS and TIPLOC, so the join is on a
  code. With the 2024-25 data, 2,585 of 2,589 stations match directly.
  - This costs a second NaPTAN download, and `station_usage` doesn't `depends_on` `naptan`.
- **`crs_overrides` (ORR TLC → NaPTAN TIPLOC) for the other 4.** These are Heathrow T2&3 (HXX),
  Oxford Parkway (OXP), Penychain (PNC) and Whitechapel (ZLW), which NaPTAN files under different CRS
  codes. Whitechapel and Heathrow are busy enough that dropping them would matter.
  - The map is catalogue data, not code, so a future mismatch is a JSON edit. Any station still
    unmatched is printed by name and dropped.
- **Picking one candidate per station.** 28 CRS codes have more than one NaPTAN rail StopPoint.
  Mostly they're duplicates metres apart, but NaPTAN also files Newbury Park (Underground) under
  Newbury Racecourse's NRC, 99 km away. Averaging the candidates would put that point in the
  Chilterns. Instead the order is: active first, then the best `jaro_winkler_similarity` between the
  ORR name and NaPTAN's station name, then the lowest ATCO code for determinism.
- **Position from the StopPoint's `Place/Location`, not `AnnotatedRailRef/Location`.** The latter is
  missing for six Elizabeth-line stations (Bond Street, Canary Wharf, …). `Place/Location` is always
  present.
- **CSV read with the stdlib `csv` module, columns matched by header name.** The header cells contain
  quoted line breaks, which makes DuckDB's line-based `skip=` awkward. Matching by name with
  whitespace collapsed means a reordered release still parses, and a renamed or dropped column raises
  instead of shifting data.
- **The year (`period`) is parsed from the table title, not stored in the catalogue,** so it can't
  drift when the URL is bumped. `[z]` becomes NULL and `[note N]` markers are stripped from names.
  - The three stations closed all year (e.g. Teesside Airport) are kept, with NULL counts and the
    reason in `additional_information`.

**Follow-ups**

- ORR's `/media/<id>/` URL changes with each annual release (next due November 2026). Update `url` and
  `csv` together in `config/data_sources.json`.
- Extract only. Rolling `entries_exits` up to H3/BEAHIV/hotspot cells (e.g. a station-footfall
  column on `*_geogs`) is a separate transform step.
- Only the latest year is extracted. Table 1415 (the time series, ODS only) would give trends.
- AGENTS.md still says new URLs go in *core's* `data_sources.json`, but the extractors read this
  repo's `config/data_sources.json`. That doc fix is left for its own change.

## Longitude before latitude everywhere

**Why**: beahiv 0.0.3 replaced `latlon_to_cell` with `lonlat_to_cell`. Coordinates were ordered
inconsistently across tooling: `ST_Point(lon, lat)` in SQL, but `cell_id_columns(con, lat, lon, …)` and
`(lat, lon)` test fixtures. Mixed conventions make a silent swap easy.

**What**

- `cell_id_columns(con, lon, lat, bng_geom)`, with all seven extractor call sites updated.
- Test fixtures (`_CITIES`, `_LEEDS`, the inline `crime_data` / boundary `VALUES`) are `(lon, lat)`,
  and `crime_data` fixtures are `(longitude, latitude, …)`, matching the police.uk CSV column order.
- Prose (docstrings, the `crime_data` catalogue description) says "lon/lat".

**Design decisions**

- **x-first is the convention** because it matches `ST_Point(x, y)`, GeoJSON, `always_xy`, and beahiv.
- **`h3_latlng_to_cell` stays latitude-first.** It's the H3 extension's fixed signature, so it is the one
  place lat comes first, with a comment in `cell_id_columns`.

## Reinstate the ONS boundary downloader in tooling

**Why**: Core PR #20 deleted `scripts/ons_boundaries.py`, saying tooling now handles it. But
`extract/boundaries.py` still did `from scripts import ons_boundaries`, so importing the extract
registry failed, and with it every `extract` / `transform` / `build`.

**What**

- The ArcGIS paging and the GeoPackage cache writer move into `extract/boundaries.py` as `sources`,
  `fetch_all_features` and `write_geopackage`, plus private `_query` / `_fetch_page`. Layer metadata still
  comes from core's `data_source("boundaries")`.
- Offline tests cover paging, the retry on an ArcGIS error body, and the extract end to end: cached
  GeoPackage, `spatial_id` rename, BNG coordinates untouched, and no network on a cached rerun.
- AGENTS.md no longer allows importing from core's `scripts`, and README/AGENTS no longer list the
  downloader as a core dependency.

**Design decisions**

- **Port into this repo instead of restoring it in core.** Core's removal was deliberate, and `scripts`
  is a top-level CLI package, not library API, so importing it was fragile (as this breakage shows).
- **Only what the extractor uses.** About 80 of the original 544 lines. Dropped: the typer CLI, the
  GeoJSON/shapefile/DuckDB writers, and the WGS-84 option. The extractor only ever asked for BNG, so
  `outSR=27700` is fixed.
- **Inline in `boundaries.py`, not a shared `_ons.py`.** It is the only consumer.
- **Same cache filename (`{filename}_bng.gpkg`) and the same column lower-casing**, so existing caches
  are still reused and `id_field` still matches.

**Follow-ups**

- geopandas is only there to turn GeoJSON into GPKG with lower-cased columns. DuckDB could `ST_Read`
  the GeoJSON directly and lower-case in SQL, which would drop that dependency from the extract path.

## Descriptions name the overlapping retail centre, not a shop count

**Why** — "; 12 shops" is too precise for a location label: the exact count reads as a measured fact, and
it depends on how complete Overture's places are. Whether the cell is part of a recognised retail centre,
and which one, is the information a reader needs.

**What**

- `*_descriptions` drop `n_shops` and the shop clause. They gain `retail_centre` (the cleaned centre name)
  and `retail_class`, with a clause: "…near Big Academy; retail: Briggate, Leeds (major town centre). Leeds 045."
  A cell overlapping no centre, or a build without `retail_centres`, has NULLs and no clause.
- The steps' `extract_inputs` swap `poi` for `retail_centres`. `poi.shop_categories` / `SHOP_CATEGORIES`
  stay: `poi.parquet` is unchanged and it is still the one definition of a shop.

**Design decisions**

- **Overlap, not distance.** On the hotspot hexes, 76% overlap a centre, and 836 of the 3,387 that do
  touch two to five. The centre with the largest overlap area is named (ties to the lower `rc_id`), the same
  rule as the max-overlap geography lookups. Rejected: preferring the higher-tier centre (Town Centre over
  Small Local Centre). It says more about how commercial the cell is, but can name a centre that only clips
  the cell.
- **Intersected inside the descriptions step**, not read from the deprecated `*_retail_centre_lookup`. That
  lookup is opt-in and keeps the *nearest* centre; every overlapping centre is 0 m away, so its pick among
  them is arbitrary. Doing it in the step needs no new step or DAG edge.
- **"in" for any overlap, no minimum.** Centres are mostly far smaller than a cell (a small local centre's
  median is ~0.016 km², a hotspot hex ~0.105 km²), so a share-of-cell threshold would drop most of them.
- **"retail: " prefix, not "in".** "in The Street, Ashtead (small local centre)" doesn't say it is a
  retail centre — "small local centre" could be any kind of centre. The label names the dimension; "in" is
  dropped because "in retail: …" reads awkwardly, and overlap is already the rule.
- **Name cleaning restored from the pre-deprecation clause**: region, inner qualifiers and the " - 1"
  duplicate suffix stripped, repeated parts dropped. `short_location` stays roads plus LAD; the old
  locality in it is not restored.

**Follow-ups**

- Rebuild: delete `beahiv202_descriptions.parquet` and `hotspots_descriptions.parquet`, then
  `data transform --grid beahiv --grid ho`. The step cache doesn't see code changes, and `retail_centres`
  is older than the current outputs.
- If slivers turn out to read badly, add a minimum share of the *centre* covered by the cell.

## Shops replace the retail centre in the descriptions

**Why** — dropping the retail-centre clause from `*_descriptions` lost the one hint of how commercial a cell
is. The `poi` extract now carries shops, so the descriptions can say that from the cell itself, instead of
from the distance to a centre that is NULL beyond 2 km.

**What**

- `config/data_sources.json`: the 27 shop categories move from the end of `poi.categories` into their own
  `poi.shop_categories`, and `extract/poi.py` exposes them as `SHOP_CATEGORIES`. The extract still keeps
  both lists, so `poi.parquet` is unchanged.
- `*_descriptions` gain `n_shops` (shop places in the cell) and a clause: "…near Big Academy; 2 shops.
  Bristol 008." It is left out at zero. `n_shops` is 0 when the cell has none and NULL when there is no
  `poi` table at all, the same known-zero versus unknown split as land cover.

**Design decisions**

- **A separate `shop_categories` key**, not "everything after `restaurant`" as the previous note said. It is
  now the single definition of a shop in this repo, and appending a non-shop category can't make it a shop
  by accident. peer-hex-explorer and safer-streets-eda keep copies of the list, because they deliberately
  don't depend on tooling.
- **BEAHIV counts by `beahiv202_id`, hotspots by point-in-polygon.** Every place is tagged with its BEAHIV
  (and H3) cell at extract, so BEAHIV needs only a `GROUP BY`. Places have no hotspot-hex tag. Unlike the
  school clause (dropped on hotspots because the only hex-level school data is a walking catchment), a shop
  is a point, so `ST_Within` against the hex is exact.
- **A count, not a density or a threshold.** BEAHIV cells are equal-area, so the count already compares
  across cells; hotspot hexes are near enough equal. "1 shop" in a rural cell is a fact worth saying.

**Follow-ups**

- Rebuild the descriptions (`data transform --grid beahiv --grid ho`) after the POI re-extract.

## Lock the on-demand shared tables (`ons_hierarchy`, `crime_locations`)

**Why** — `data transform --all` failed with `Catalog write-write conflict on create with ... ons_hierarchy`.
`ons_hierarchy.ensure` checks whether the table exists and creates it if not. It's called by every step that
needs it (`geography_counts` and the geography lookups on each grid), and those steps run concurrently, in
threads, on cursors of one connection. Two could both find it absent and both create it. The race was
always there, but splitting out `beahiv_geo_lookups` / `hotspot_geo_lookups`, which always build, made it
far more likely.

**What** — `ons_hierarchy.ensure` and `crime_locations.ensure` hold a module-level `threading.Lock` around
the check and the create. The caller that waits then finds the table built. A test calls `ensure` from four
threads with a slowed create, and fails with this exact conflict when the lock is removed.

**Design decisions**

- **A lock, not a step.** The textbook fix is a step that builds the table, with the others depending on it.
  But every grid needs `ons_hierarchy`, and steps can't depend across grids (that rule is what keeps
  `--grid` safe), so it would take one step per grid all building the same table. A lock keeps "build it on
  demand, whoever needs it first" without a new edge. It works because every step runs in this one process;
  it would not protect against two processes, which can't share an in-memory DuckDB anyway.
- **`crime_locations` too**, though `geography_counts` is its only caller today. It has the same
  check-then-create shape, and the next caller would bring the bug back.

**Follow-ups**

- Add to the AGENTS.md transform concurrency notes: a shared table built on demand by several steps must
  be created under a lock.

## BEAHIV / hotspot geography lookups as steps of their own (cache fix)

**Why** — `data transform --grid beahiv` failed with `Table with name beahiv202_lad24cd_lookup does not
exist`. The geography lookups (`{unit}_{key}_lookup`) are deliberately in memory only, and on the BEAHIV
and hotspot grids they were built inside `beahiv_lookups` / `hotspot_lookups`. Those steps also publish the
overlap lookups, so when those parquet were fresh the step was served from the cache and `build` never
ran. When `*_geogs` then had to rebuild (here because `beahiv202_geogs.parquet` was missing), the tables
it reads didn't exist. This had been the case since the grids were added. H3 never hit it, because its
`geo_lookups` is its own step with no outputs.

**What** — new `beahiv_geo_lookups` and `hotspot_geo_lookups` steps, each with no outputs, built from
`geo_lookups.build_unit`. `beahiv_lookups` / `hotspot_lookups` now build only the overlap lookups, and
`*_geogs` depend on both. A regression test runs the BEAHIV chain twice against one cache dir, deleting
`beahiv202_geogs.parquet` in between.

**Design decisions**

- **Mirror H3, with one step and no outputs per grid.** A step with no outputs is never treated as cached
  (`TransformNode._run` only checks freshness when there are outputs), so it always builds. The structure is
  now the same on all three grids. The cost is that the BEAHIV / hotspot max-overlap joins run on every
  transform, even when `*_geogs` is cached, as the H3 ones already do. Rejected: having `*_geogs` build the
  geography lookups itself. That is cheaper (the joins run only when geogs rebuilds), but it hides a
  dependency inside a build function and differs from H3.
- **`beahiv_lookups` / `hotspot_lookups` lose the boundary tables from `extract_inputs`.** The overlap lookups
  don't read them, so a refreshed boundary layer no longer forces the overlap lookups to rebuild. `*_geogs`
  still list the boundaries themselves, as before.

**Follow-ups**

- The general hazard remains: any in-memory relation built inside a cacheable step will be missing on a
  cache hit. The AGENTS.md rule on outputs omitted from `outputs` covers staleness, not this. Worth a line
  there, or a check in `TransformNode`, at the next design review.

## Retail centre distance made opt-in and deprecated (`TransformStep.default`)

**Why** — `retail_centre_distance` is NULL beyond the 2 km search radius, which is 31% of H3 res-9 cells, so
consumers have to treat a third of the column as missing. peer-hex-explorer is replacing it with per-cell shop
counts from the `poi` extract (see the POI shops entry). The lookup should stop being built by default without
being thrown away yet.

**What**

- `TransformStep` gains `default: bool = True`. `build_pipeline` / `build_all` leave out a `default=False`
  step unless its name is in the new `include` argument. A name in `include` that matches no step is an error.
- The nearest-retail-centre lookup is now its own `default=False` step on every grid: `retail_centre_lookups`
  (H3, already a step), plus the new `hotspot_retail_centre_lookups` and `beahiv_retail_centre_lookups`, split
  out of `hotspot_lookups` / `beahiv_lookups`. Each `*_geogs` step lists its grid's one in `depends_on` and adds
  `retail_centre_id` / `retail_centre_distance` only when the `{unit}_retail_centre_lookup` view exists.
- The `*_descriptions` tables no longer describe retail centres: the clause "300 m from …", the retail locality
  in `short_location`, and the `retail_centre`, `retail_locality`, `retail_class` and `retail_centre_distance`
  columns are gone.
- Fixed `TransformNode`: it registered its graph edges from `step.depends_on` rather than from the upstream
  steps actually in the pipeline. A left-out dependency was awaited as a node that never runs. `--grid` never
  hit this, because cross-grid dependencies are rejected at import.

**Design decisions**

- **A generic `default` field, not special-casing retail.** "Registry, not control flow": the pipeline knows
  nothing about retail, and the next deprecated or experimental step uses the same field. Rejected: deleting
  the steps outright (no way back short of a revert while consumers migrate), and a separate `deprecated`
  field with a warning (the maintainer preferred the single field; the deprecation is stated in each step's
  `description`, so the `index.parquet` catalogue shows it).
- **No CLI flag.** The `data` commands never build a `default=False` step. Opting in is a code path
  (`build_all(..., include=...)`), which is what the tests use. A CLI flag can be added if anyone actually
  needs the columns back.
- **One step per grid.** On BEAHIV and HO the retail lookup was part of the combined `*_lookups` step, and a
  step-level flag can't switch off part of a step. Splitting it out follows the existing one-module-per-step
  pattern. The cost is three names to include rather than one.
- **`geogs` checks for the lookup view, not the `retail_centres` table.** The extract is still loaded when the
  lookup is left out, so checking the table would join a view that doesn't exist.
- **Descriptions drop retail completely, rather than using it only when included.** The descriptions read the
  lookup through the geogs columns, so keeping the clause would have made a description's wording depend on
  whether an opt-in step ran. Rejected: giving the descriptions their own nearest-centre query within 800 m,
  which would have kept the labels unchanged (e.g. "Broadmead" in `short_location`) but kept a second copy of
  the logic being deprecated. Kept: the `retail_centres` extract (optional, default), which the opt-in steps
  still need.

**Follow-ups**

- **Run `data transform --all` once after merging.** Staleness is checked by file timestamp, and none of the
  inputs changed, so cached `*_geogs` / `*_descriptions` parquet keep their retail columns until rebuilt.
- The old `*_retail_centre_lookup` parquet stay in the transform dir, and so in `index` and `sync`, until they
  are deleted by hand.
- `*_descriptions` lost four columns, and `*_geogs` two. Check consumers (peer-hex-explorer, the EDA
  notebooks) before syncing.
- Delete the three steps, and possibly `default`, once nothing opts in.

## Shops in the POI extract

**Why** — peer-hex-explorer wants a count of shops per cell, to replace `retail_centre_distance` (NULL beyond 2km
for 31% of cells). No extract had shops: `poi` kept only catering, nightlife, hospitals, ATMs and parking, and
`food_outlets` keeps only catering business types.

**What** — `config/data_sources.json`: 27 Overture shop categories added to `poi.categories`, and the `note`
says which ones they are. Also fixed `"police station"` to `police_station`. Overture has no category with a
space, so the extract has never contained a police station. No code changes: `poi.py` already filters on the
list.

**Design decisions**

- **Every `*_store` basic category, plus `shopping`, `shopping_mall`, `superstore`, `market`,
  `farmers_market` and `kiosk`.** Taken from a scan of the 2026-09-23.1 release over the E&W bbox: about 490k
  places, against about 290k for the existing categories. Left out: `coffee_shop` (catering) and
  `shopping_service` (3 places). `hardware_home_and_garden_store` is the largest (114k) and includes builders'
  merchants and garden centres. It's kept, because it is still retail.
- **Same dataset, not a new `shops` one.** The consumer counts shops with the same `COUNT(*) FILTER` it uses for
  the other POI types, and one extract keeps every POI count on the same Overture release.

**Follow-ups**

- A re-extract pulls the current Overture release, so the existing categories' counts move too. Anything
  pinned to the old counts (peer-hex-explorer's notebook-parity test) needs its reference regenerated.

## A crime coverage table (`crime_coverage`)

**Why** — police.uk coverage is uneven, and nothing in the outputs showed it. In the current archive British
Transport Police has data for 18 of the 36 months, Gloucestershire for 30 and North Yorkshire for 35. A
missing month looks just like a month with no crime, so a per-cell trend can drop for reasons that have
nothing to do with crime. Greater Manchester Police is absent from the archive altogether.

**What** — a `crime_coverage` extract dataset (in `crime.py`, depends on `crime_data`) writes one row per
force × month × crime type with `n_crimes` and `n_located` (crimes with coordinates). Every combination is
present, zero-filled. The forces are the police.uk API's list (`{POLICE_API_BASE_URL}/forces`) combined with
any found in the data, so GMP is included. On the current data that is 45 forces and 22,680 rows, 893 of
them zero, built in about a second.

**Design decisions**

- **List every combination, zero-filled, not only the ones present.** The question is "is there data
  here?", and an absent row can't answer it without the reader rebuilding the full grid. The full grid is
  the cross product of the forces with the distinct months and types seen anywhere in the extract, so an
  all-zero row means "nobody in this force recorded this type this month". That covers a force that didn't
  submit and a type it never records. 22k rows costs nothing.
- **The force list comes from the police.uk API combined with the data.** The archive can't list a force
  that is missing from it altogether, so the list has to come from somewhere else. The API names match
  `falls_within` exactly (checked: 44 each). The API includes GMP but not British Transport Police, which
  is in the archive, hence combining the two. Alternatives rejected:
  - *`police_force_areas` boundaries*: offline, but the ONS names differ from the archive's ("Greater
    Manchester" vs "Greater Manchester Police", "London, City of" vs "City of London Police"), so they need
    a hand-kept crosswalk, and they still miss BTP and PSNI.
  - *Core's `Force` literal*: its names convert exactly to the archive's file names via
    `tokenize_force_name`, but `crime_data` doesn't keep the file name, so this would mean a new `force_id`
    column and a re-extract of the 1.7GB zip.
- **No force list, no table.** If the API call fails the extractor raises, so this optional dataset is
  skipped with a warning. Falling back to the archive's forces would silently drop GMP, which is the
  failure the table exists to expose. The URL is core's `POLICE_API_BASE_URL`, so core needs no edit.
- **A second dataset, not a second file from the `crime_data` extract.** The extract pipeline assumes one
  parquet per dataset: caching checks `ctx.parquet(name)`, the `index.parquet` catalogue comes from the
  registry, and `--only` selects by name. A file written on the side would get none of these. Reading
  `crime_data.parquet` back (rather than the 1.7GB zip) takes about 1s.
- **Not a transform step.** Steps belong to a grid family and `--grid` selects among them; this summary has
  nothing to do with grids.
- **`force` is `falls_within`.** `reported_by` equals it on every row of the current archive; `falls_within`
  is the column the transforms already use, and its names match the API's.
- **`n_located` alongside `n_crimes`.** About 1.5% of crimes have no coordinates and `CRIME_FILTER` drops
  them in the transforms, so the located count is what actually reaches the grids.
- **Outcomes left out.** `last_outcome_category` is about outcomes, not whether data is present.

**Follow-ups**

- Re-extracting `crime_data` on its own (`--only crime_data`) leaves a cached `crime_coverage.parquet`
  stale. Every `depends_on` dataset behaves this way today (e.g. `schools` on `open_roads`); a generic fix
  would compare upstream parquet mtimes in `DatasetExtractNode`, as the transform phase already does with
  outputs.

## Human-readable locations for hotspot hexes (`hotspot_descriptions`)

**Why** — the Home Office hotspot hexes are the grid analysts actually triage, and they were left with ids
and codes only; `beahiv202_descriptions` showed the labels are useful, and nothing in its query is specific
to BEAHIV.

**What** — a `hotspot_descriptions` step (`Grid.HO`, after `hotspot_geogs`) calls the existing
`beahiv_descriptions.build_unit` with `HOTSPOT_UNIT`, building `hotspots_descriptions` from
`hotspots_geogs` and the hotspot lookups — same columns and labels as the BEAHIV table.

**Design decisions**

- **Reuse `build_unit` in place, don't move it.** It reads only `{unit.key}`-named relations, so it was
  already grid-generic; a new step module that calls it mirrors how `hotspot_geogs` reuses
  `geogs.build_unit`. Moving it to a neutral `descriptions.py` was considered and rejected as churn for no
  behavioural gain — revisit if a third grid adopts it.
- **A separate step, not a second grid in the BEAHIV one.** Steps may only depend on their own grid family
  (so `--grid` subsets stay sound), and one module exposes one `STEP`.
- **Read the built `hotspots_geogs`, no spatial join.** Everything the labels need is in the geogs and
  lookups; placing features in hexes again would duplicate the lookups' work.
- **No school clause on hotspots.** The school is the one *sited* in the cell, found via the cell-id tag the
  point extracts carry (`beahiv202_id`); there is no hotspot tag. The `school_ids` in `hotspots_geogs` are
  walking catchments, which would silently change "near X" to "within walking distance of X". The existing
  missing-source path already returns no school, so this needed no code; `schools` is left out of the
  step's `extract_inputs` since it cannot affect the output.
- **Local-only by name.** `hotspots_descriptions` names the confidential hexes, so it must not sync;
  `is_local_only` already matches the `hotspots_` prefix, so a test case pins that rather than new code.

**Follow-ups**

- If school proximity matters on hotspots, a spatial join of school sites to the hexes (or a catchment
  clause worded differently) would restore it.

## Human-readable locations for BEAHIV cells (`beahiv_descriptions`)

**Why** — every BEAHIV cell is identified by a 19-digit id and a set of codes, so an analyst looking at a
hotspot cannot tell where it is without a map. The ids in `beahiv202_geogs` already resolve to names
(roads, parks, schools, retail centres, ONS areas); they were being resolved ad hoc in
`safer-streets-eda` (`hex_descriptions.py`), which is the wrong home for a table other consumers need.

**What** — a `beahiv_descriptions` transform step (`Grid.BEAHIV`, after `beahiv_geogs`) builds
`beahiv202_descriptions`: per cell, the named components (`road`, `road_pair`, `roads`, `greenspace`,
`school`, `retail_centre`, `retail_locality`, `character`, ONS names) and two labels assembled from them —
`short_location` (*"Old Steine / East Street, The Lanes, Brighton and Hove"*, the LSOA name when no road is
named) and `description` (a sentence). Pure SQL over pipeline outputs; 221,453 cells build in about a
second.

**Design decisions**

- **Name the cell's main road by class-weighted length, list the roads by raw length.** Pure length makes
  a long cul-de-sac the "main road" of a high-street cell; weighting by class (motorway 4 … access road
  0.5) picks the road people would name. `roads` stays by length because it is a listing, not a choice.
  Ties break on the name so a rebuild is deterministic.
- **The school is the one sited in the cell, not the geogs' `school_ids`.** Those are walking-isochrone
  catchments — often the whole cell and its neighbours — so they say nothing about where a cell is. The
  extract's `beahiv202_id` tag on each school is the site.
- **The retail centre supplies a locality, the cell supplies its district.** CDRC names read
  "street; locality; district (region)". Only the locality is used in `short_location`: the street slot
  often repeats a road, and the district is the *centre's*, which across a boundary is the wrong one
  (Herne Hill cells were labelled Southwark though they lie in Lambeth). Whether a name has a street slot
  is judged on its part count *before* repeats are removed ("Corporation Road; Middlesbrough;
  Middlesbrough" still has one).
- **"Open space" for parks.** A park inside a town has no built-up land cover, so the urban/suburban
  shares alone called a golf course in Wimbledon "Rural".
- **Missing sources drop their clause, not the build.** Every name source is optional, as it is for the
  lookups; an absent land cover makes `character` NULL (unknown) rather than "Rural", which it would
  otherwise imply.

**Verified**: 14 new offline tests on synthetic tables. On the real data the step reproduces the eda
prototype's `road_pair` and `character` exactly for all 221,453 cells; the `short_location` differences
(~5k) are the district and street-slot fixes above.

**Follow-ups**

- Northern Ireland cells (~12k) get only their district: OS Open Roads and the LSOA names are GB-only,
  and there is no land cover, so `character` is NULL there.
- The step is BEAHIV-only; `build_unit` takes a `SpatialUnit`, so an H3 step is a registry entry away.
- Friendlier MSOA names (House of Commons Library) would improve `description`; not an extract yet.
- Landmark names ("Piccadilly Circus") are not in any extract; an LLM batch labeller built on this table
  was prototyped in `safer-streets-eda` (`hex_labels_batch.py`) and left there.

## The crime extract notices a superseded archive (and stops crashing on uncoordinated crimes)

**Why** — two faults met in one command. `data extract --only crime_data` died with `TypeError: '<'
not supported between instances of 'str' and 'NoneType'`, and the archive it was reading was a month
out of date: the cached `police_uk_crime_data_latest.zip` was reused on sight, so once downloaded it
was never refreshed. police.uk publishes a new archive around the 15th of the month, and a file dated
17 Aug held data only to 2026-06 while 2026-07 had been out since mid-September. Every downstream
output was silently built from last month's crimes.

**What** — two independent changes.

1. *(in [`safer-streets-core`](../safer-streets-core))* `_geo_metadata` no longer sorts NULL among the
   geometry type names. 260,828 of the 17.8M police.uk crimes (~1.5%) carry no coordinates, so their
   `geom` is NULL, `list(DISTINCT ST_GeometryType(geom))` returns a NULL element, and
   `sorted({..., None})` raised. A NULL geometry is legal in GeoParquet and simply contributes no
   type. The rows are kept, as before: `CRIME_FILTER` already excludes them in the transforms, so the
   extract stays a faithful copy of the source.
2. `crime.extract` checks the cached archive is still the published release before reusing it, and
   re-downloads when it isn't. `_release_due` asks whether a 15th has passed since the file was
   written; only then does `_published_month` HEAD `latest.zip` *without following the redirect* and
   read the month out of the `Location` it 302s to (`…/archive/2026-07.zip`), comparing it with the
   newest month directory inside the cached zip.

**Design decisions**

- **The date gates the check; the server gives the verdict.** Calendar arithmetic alone would re-download
  1.7GB whenever a release slipped or was skipped, because "it's past the 15th" is not "a new archive
  exists". Asking the server on every run would be correct but pointlessly chatty. Gating on the 15th
  means the common run makes no network call at all, and the runs that do make one make exactly one
  HEAD. The two signals must agree before anything is downloaded.
- **Identify the cache by what it contains, not by its name or timestamp.** The alternative was to name
  the download after its release (`archive_path("2026-07")` already supports it) and treat "file
  missing" as "stale". That orphans the existing 1.7GB file under the old name and makes the check
  depend on our own naming. Reading the newest `????-??` directory from the zip's central directory
  costs 0.01s even on a 1.7GB archive, compares the *data* rather than a label, and classifies an
  archive downloaded before this check existed correctly.
- **A failed check keeps the cache, an unreadable archive replaces it.** An unreachable server or an
  unparseable redirect is no evidence of a new release, so the build goes on with what it has rather
  than starting a 1.7GB download on a transient network error. A file that won't open as a zip is
  unusable either way, so it is re-downloaded without bothering the server.
- **`--force-download` still bypasses everything**, so the escape hatch is unchanged.

**Verified**: the core fix has a regression test reproducing the exact `TypeError` (checked that it
does fail against the pre-fix line). The currency logic is tested against the real failure — a stub
archive holding 2026-06, written 17 Aug, with the server answering 2026-07 — plus the release-slipped,
unreachable-server, corrupt-file and no-15th-yet cases; the last asserts the network is not touched at
all.

**Follow-ups**

- The staleness check only runs for `crime_data`. Other cached downloads (the ONS boundaries, the OS
  Open Roads and buildings archives) are still reused indefinitely once present, and have no equivalent
  currency signal wired up.
- A re-verified-but-unchanged archive is not re-stamped (no `os.utime`), so between the 15th and an
  actual release every run costs one HEAD. Cheap enough not to warrant the extra state.

## Fix: the four new BEAHIV counts were built but never written to parquet

**Why** — after re-extracting with `beahiv202_id` on every point layer, `data transform --grid beahiv`
produced `beahiv202_crime_counts.parquet` and the lookups/geogs, but no
`beahiv202_building_counts.parquet`, `beahiv202_streetlight_counts.parquet`,
`beahiv202_population_counts.parquet` or `beahiv202_road_intersection_counts.parquet` — silently. No
error, no warning; the tables existed in the in-memory catalog (`beahiv_counts.build` did call each
`build_beahiv`) but were never among the relations `TransformNode` wrote out.

**Root cause** — `TransformNode._run` resolves `step.outputs(cur)` *before* calling `step.build(cur,
replace)`, to decide which relation names to cache/write. `beahiv.tagged()` — the gate `build_beahiv`
and `beahiv_outputs` share on the other three counts modules — was defined as
`available(con) and table_exists(...) and column_exists(...)`, and `available()` tests whether
`beahiv202_crime_counts` exists in the catalog. At the point `outputs()` is called, `beahiv_counts.build`
has not run yet in this pass, so the crime counts don't exist, `available()` is False, `tagged()` is
False, and every one of the four `beahiv_outputs()` returned `[]`. The node then built all five
relations (crime counts plus the four) inside `beahiv_counts.build`, but only ever intended to persist
the one name it had already decided on. `road_intersection_counts.beahiv_outputs` had the identical
bug via a direct `beahiv.available(con)` check.

**Fix** — `beahiv.tagged()` no longer checks `available()`; it tests only that the source table exists
and carries the id column, which is everything a `GROUP BY {grid}_id` actually needs and is knowable
before any BEAHIV step has run. `road_intersection_counts` drops its `beahiv.available()` check
outright, for the same reason — nothing about it reads the crime counts any more since the previous
entry removed that restriction.

**Design decisions**

- **A `TransformStep`'s `outputs()` must be true independent of that step's own `build()` having run.**
  This is the general lesson, not specific to BEAHIV: any gate inside `outputs()` that can only become
  true as a *side effect of `build()`* will read False at exactly the moment the pipeline asks it,
  because `outputs()` always runs first. `available()` was fine for every existing caller (the lookup
  and geogs steps, which run in later, separate steps after `beahiv_counts` has already built and been
  cached) — it only broke for a check inside the *same* step that creates the thing being checked.

**Verified**: a regression test constructs exactly the failing precondition — a connection with the
source layer present and tagged, but `beahiv202_crime_counts` absent — and asserts `beahiv_outputs()`
lists the table anyway. Checked against the pre-fix code that it does fail there
(`[] == ['beahiv202_building_counts']`), confirming the test actually exercises the bug.

## The BEAHIV grid gets the other four counts

**Why** — the grid had crime counts, lookups and geogs, but none of the building / population /
street-light / road-intersection counts the H3 and hotspot grids carry, so `beahiv202_building_counts`
was simply never produced. That was the original scope ("crime counts + geogs") and nothing had
extended it. Now that every point layer is tagged with `beahiv202_id`, the missing counts are the H3
query with one column swapped.

**What** — each counts module gained a `build_beahiv` / `beahiv_outputs` beside its existing
`build_hotspots`, and `beahiv_counts` wires the four in after building the crime counts, exactly as
`hotspot_counts` does for the hexes. The step now emits `beahiv202_{crime,streetlight,building,
population,road_intersection}_counts`.

The H3 and BEAHIV paths collapsed into **one** builder per module rather than two: both grids tag their
cell onto the feature, so counting is a group-and-count on `{grid}_id` either way, and the modules now
carry one id-column builder used twice plus the point-in-polygon one the hotspot hexes need because
they have no id column. Fewer code paths than before, not more.

**Design decisions**

- **Restricted to cells carrying crimes.** The BEAHIV grid *is* its crime cells — `beahiv202_geogs`
  covers no others, since the unit's cells come from `beahiv202_crime_counts` — so a count outside them
  would join to nothing. It also keeps the two grids comparable cell for cell, which is why the grid
  exists.
- **Population is filtered *after* allocation, not before.** Each building's share is normalised within
  its OA, so filtering the buildings going in would redistribute an OA's whole population across only
  those in crime cells and inflate them. Allocating over every building and then keeping the crime
  cells leaves each cell's figure untouched.
- **Road intersections stay an expression, not a column.** That layer is derived from the road network
  rather than extracted as a point layer, so it carries no cell id; the H3 path computes one via the h3
  extension (needing WGS-84) and BEAHIV by arithmetic on the BNG point. The shared builder therefore
  takes a cell *expression*, which the three tagged layers satisfy with a bare column name.
- **A layer without the column is skipped, not fatal.** `beahiv.tagged()` gates on the column existing,
  so parquet extracted before it was added are passed over with no output until they are re-run —
  matching how `population_counts` already handles the buildings size columns.

**Follow-ups**

- The counts only appear once the extracts are re-run: `buildings` and `streetlights` need
  `beahiv202_id` before their BEAHIV counts build at all.

**Superseded, same day** — the crime-cell restriction above was reversed once it was clear the two
grids disagreed. See the entry below.

## One rule for both grids: a cell computed from the point is always counted

**Why** — the entry above restricted the BEAHIV counts to crime-carrying cells, but H3 only did that
for two of its four: `h3r9_streetlight_counts` and `h3r9_population_counts` covered every cell, while
`h3r9_building_counts` and `h3r9_road_intersection_counts` were restricted. The grids exist to be
compared, so counting different features on each defeats the point — and the split within H3 was
itself unexplained.

| counts | H3 before | BEAHIV before | both now |
| --- | --- | --- | --- |
| streetlight | all cells | crime cells | **all cells** |
| population | all cells | crime cells | **all cells** |
| building | crime cells | crime cells | **all cells** |
| road_intersection | crime cells | crime cells | **all cells** |

**What** — the restriction is gone from all four on both grids: every cell holding a feature is
counted. The rule is now statable in one line — *if the cell comes from a point-to-cell calculation,
count every cell* — which is what the shared `_build_on` in each counts module does. The hotspot hexes
keep their point-in-polygon placement, being the one grid with no cell id, and they were never
restricted anyway ("the hexes *are* the grid").

**Design decisions**

- **The restriction was solving nothing.** It read as "so the count grid lines up with the crime grid",
  but the cell comes from the feature's own coordinates — there is no join for the crime grid to bound,
  and no cell can be produced that the grid could not represent. It only ever removed rows.
- **`*_geogs` still covers the crime cells alone**, on both grids, because a unit's cells are taken
  from its crime counts. So a cell counted without crimes has no attributes to join to — the same on
  H3 and BEAHIV, which is the consistency that matters. Worth knowing when joining counts to geogs:
  those rows are outer-join misses by design, not gaps.
- **This widens two published H3 tables.** `h3r9_building_counts` and
  `h3r9_road_intersection_counts` gain rows for cells holding a feature but no crime; consumers
  aggregating over them will see larger totals. That is the point of the change rather than a side
  effect, but it is a change to existing outputs.

## A cell id per grid on every point layer, and one place that names grids

**Why** — the extracts tagged each feature with `h3_9_id` and nothing else, so anything wanting the
BEAHIV grid had to re-derive the cell, and the column disagreed with the `{grid}_{dataset}` convention
the relations had just adopted. Both grids should be joinable straight off a raw layer.

**What** — every point layer (buildings by centroid, schools, poi, naptan, food_outlets, streetlights,
cctv) now carries **`h3r9_id` and `beahiv202_id`**, minted by one helper —
`extract._common.cell_id_columns(con, lat, lon, bng_geom)` — so the seven layers cannot drift in how
they name or derive them. The BEAHIV encoder moved from `transform/beahiv.py` to `beahiv_grid.py`,
which both phases already share, and `register_udf` moved to a neutral `duckdb_udf` module so the
extract phase does not have to import from the transform to use it.

`grids.py` is new and sits above both phases: it owns `h3_key()`, `relation()` and `id_column()`, so a
relation (`h3r9_crime_counts`) and a column (`h3r9_id`) are derived from the same key rather than
spelled out. `transform/base` re-exports them, so the steps still read as before.

A grid key is now a single token with no internal `_` — **`beahiv202`, not `beahiv_202`**, matching
`h3r9` — so exactly one underscore separates the grid from what follows it and a key stays greppable as
one word. That renames the extract module (`extract/beahiv202.py`), its dataset and parquet, and every
`beahiv202_*` relation.

**Design decisions**

- **One helper rather than seven copies of the SQL.** The layers already differ in how they reach a point
  (a footprint centroid, a WGS-84 geometry, an Easting/Northing pair), so the helper takes the lat/lon
  and BNG expressions and emits both columns; each extractor supplies only what is genuinely local to
  it. It registers the BEAHIV UDF as a side effect, mirroring `crime_locations.placed_in`, so a caller
  needs one import and cannot forget the registration.
- **The BNG point must be the same point as the lat/lon.** The H3 id comes from WGS-84 (what the h3
  extension takes) and the BEAHIV id by arithmetic on BNG (pyproj segfaults DuckDB's worker threads),
  so the two ids are derived from different expressions and would silently disagree if a caller passed
  a footprint to one and its centroid to the other. Documented on the helper, and the buildings
  extractor passes the centroid to both.
- **Verified against beahiv's own geometry, not the encoder.** A test asserts the tagged cell
  *contains* the feature (`cell_polygon(beahiv202_id).contains(point)`) — checking the encoder against
  itself would pass even if the whole grid were misaligned. The Overture-backed extract tests
  (poi/streetlights/cctv) exercise the columns end to end against live data.

**Follow-ups**

- The extracts must be re-run for the new column to exist on disk; every existing extract parquet still
  has `h3_9_id` and no BEAHIV id.
- `retail_centres` carries an unrelated `h3_count` column that predates all of this.

## One spatial join for the ONS counts (~180 min → 5s), and a `{grid}_{dataset}` naming convention

**Why** — `data transform --grid h3` ran for over two hours without producing a single parquet. Live
inspection of the process (6h35m CPU on 4 threads, 15.5 GB resident against a 15 GB cap, 4 GB spilled,
no extract parquet still open) put it inside `crime_counts`, which everything in the H3 chain waits on.
The step was rebuilding because `crime_counts_pfa24cd.parquet` was missing — collateral from the
`pfa23cd` → `pfa24cd` rename — and five of its six relations were point-in-polygon passes over 17.5M
crimes that have nothing to do with H3.

Measured, per point, over 20k points:

| layer | polygons | µs/point | 17.5M crimes |
| --- | --- | --- | --- |
| `police_force_areas` | 44 | **592.9** | **≈173 min** |
| `local_authority_districts` | 361 | 10.9 | 3.2 min |
| `msoa_2021` | 7,264 | 2.9 | 0.8 min |
| `lsoa_2021` | 35,672 | 2.8 | 0.8 min |
| `output_areas_2021` | 188,880 | 2.0 | 0.6 min |

Fewer, bigger polygons is the pathological case: 44 forces tile the country in "full extent" geometry
(~1 MB of vertices each), so the RTree prunes almost nothing and GEOS runs exact containment against a
million-vertex polygon every time. One layer was ~173 of the ~179 minutes.

**What** — `geography_counts`, a new step on a new `ons` grid family, taking the five
`{key}_crime_counts` out of `crime_counts` (which is now H3 only, and join-free: `h3_latlng_to_cell` is
arithmetic on the coordinates). It does **one** spatial join, at the finest layer:

- `crime_locations` — police.uk snaps crimes to a fixed point set, so 17.5M crimes sit on **743,990**
  distinct coordinates (23.5 each). Placing a location once and joining the answer back is the same
  result for ~4% of the work; the equi-join is on the source columns copied verbatim, so it is exact
  (asserted: 17,485,799 rows join, exactly the filtered input).
- `ons_hierarchy` — OA → LSOA → MSOA → LAD → PFA, built once from representative points
  (`ST_PointOnSurface`, which a centroid cannot replace on a concave polygon). 188,880 OAs resolve
  through every level, 0 unresolved, in 0.9s.
- a fallback: ~41k locations sit outside the OA layer while still inside a LAD, and funnelling
  everything through the OA would silently drop them. They turned out to be **Northern Ireland** —
  PSNI is on police.uk, and NI has neither an output area nor a police force area in the E&W layers.
  They are placed directly at the LAD level (41k points, not 744k) and their force follows from that.

The same trick fixes `geo_lookups`, where every grid was intersecting its cells against those same 44
polygons: a cell's force is now read off its LAD (`DERIVED_FROM`).

**Verified on the full extract** (17,485,799 countable crimes), not just the fixtures:

- all five geography counts build in **5.2s** (18.6s with the NI fallback), against ~180 minutes;
- `crime_counts_lad24cd` totals **17,483,713** — identical to a direct point-in-polygon;
- per location, derived vs direct: LSOA 3 differ of 702,757, MSOA 0, **PFA 112 of 702,760** (0.016%),
  all boundary-generalisation slivers between the statistical layers and the full-extent PFA layer;
- roll-ups conserve exactly at every level.

**Also: relation names now follow `{grid}_{dataset}`.** The counts trailed the unit
(`building_counts_hotspots`) while the lookups and geogs led with it (`hotspots_geogs`), so a directory
listing interleaved the families. Everything is now minted through `transform.base.relation()`:
`hotspots_building_counts`, `h3r9_crime_counts`, `beahiv_202_geogs`. The H3 key is `h3r9`, not `h3_9`,
so exactly one `_` separates grid from dataset.

**Design decisions**

- **Join the finest layer, derive the rest.** The instinct is to join the layer you want, but the
  cheapest layer is the one with the *most* polygons, and everything coarser is a lookup from it. The
  hierarchy is a property of the geographies, so this is not an approximation — the 112 PFA
  disagreements are the two layers' coastlines being generalised differently, and the derived answer is
  arguably the better one (a crime's force then agrees with its OA rather than contradicting it).
- **Dedupe rather than sample.** 23.5 crimes per point is a property of how police.uk anonymises, not
  of this dataset, so it will hold for every future extract.
- **`ons` as a fourth `Grid`.** The geography counts are not a grid, but they are a self-contained
  family with the same relation shape, and making them one means `--grid h3` no longer drags five
  point-in-polygon passes along with it. `ons_hierarchy` / `crime_locations` are `ensure()` helpers, not
  steps, so no cross-family `depends_on` is needed and the `--grid` filter stays safe.
- **`lsoa_code` was the obvious shortcut, and it is a trap.** police.uk ships an LSOA code per crime, so
  `crime_counts_lsoa21cd` looked like a `GROUP BY`. But 415,137 countable crimes (2.37%) carry no code
  at all, and the archive being 2023-07..2026-06 is the only reason every code is a valid 2021 one —
  extend it back past 2022 and retired 2011 codes appear, which no boundary layer contains. The spatial
  join is vintage-proof; the column is not.

**Follow-ups**

- Every transform parquet is renamed, so **all existing ones are orphaned** — locally and in the
  `phase2` container, which `sync` never deletes — and consumers joining `crime_counts_h3_9` or
  `building_counts_hotspots` must be updated. They need deleting by hand.
- The extract layers still carry an `h3_9_id` **column** (buildings, schools, streetlights, poi). It is
  the same inconsistency one level down, but renaming it means re-running those extracts.
- `crime_counts.build_hotspots` still places all 17.5M crimes rather than the 744k locations; the
  hotspot hexes are small polygons so it is not pathological, but it is the same free 23.5x.
- `_import_datasets` still imports and geometry-indexes all 25 extract datasets whatever `--grid` says;
  8 are read by no transform step at all.

## The per-geography lookups stop being published tables

**Why** — `{unit}_{key}_lookup` (five per grid: `h3_9_lad24cd_lookup`, `hotspots_oa21cd_lookup`, …) is
one row per cell carrying one ONS code, and `{unit}_geogs` carries every one of those codes as a column
over the same cells. Fifteen parquet of duplicated data, and two places to look up a cell's LSOA — with
nothing saying which is authoritative.

**What** — `geo_lookups.build_unit` still builds the lookups (`geogs` joins them), but as tables in the
transform's in-memory DuckDB rather than views, and the step declares no `outputs`, so none of them is
written to parquet or catalogued. `geo_lookups.unit_outputs` is deleted and `hotspot_lookups` /
`beahiv_lookups` drop it from their `outputs` — they still publish their overlap and retail lookups.

Verified before removing, on the built parquet in the data dir: for all five geographies on the
hotspots grid, `hotspots_{key}_lookup` and `hotspots_geogs` agree exactly — 4,433 cells each way, zero
rows on either side of an anti-join, zero differing codes. `*_geogs` takes its cell set from the
`lad24cd` lookup, so the check that matters is whether another key's lookup covers cells LAD's does
not: on both national grids (`h3_9`, 234,921 cells; `beahiv_202`, 221,428) every E&W-only lookup is a
strict subset — 0 cells outside. Nothing is lost. A regression test asserts the same equivalence on the
fixture grid, so this stays true.

**Design decisions**

- **Tables, not views.** Keeping them as views would have removed the second copy just as well, but
  then `geogs`' single query re-runs all five max-overlap joins inline — five spatial joins in one
  query, on a phase already tuned down to `threads = 4` to stay out of the OOM killer. Materialising in
  memory keeps the peak where it is today and actually saves a pass: a cold build used to run each
  join twice (once to write the parquet, once when `geogs` read the view).
- **Staleness had to be re-declared.** A step with no `outputs` has no parquet and therefore no mtime,
  so the chain "boundaries refreshed → `geo_lookups` rebuilt → `geogs` rebuilt" lost its middle link.
  `geogs` now lists the boundary tables in `extract_inputs` and `crime_counts` in `depends_on`
  directly (`beahiv_geogs` likewise on `beahiv_counts`; `hotspot_geogs` on `hotspots` + boundaries) —
  which is honest, since with the lookups unmaterialised those *are* the inputs it reads through.
- **The overlap lookups stay published.** They look like the same case but are not: `*_geogs` keeps
  only `{prefix}_ids` and one aggregate (MAX area / SUM length), so the per-feature overlap areas and
  the descriptive columns (greenspace function, road type, school name) exist only in the lookup.

**Follow-ups**

- `{unit}_retail_centre_lookup` *is* fully reproduced by `*_geogs` (`retail_centre_id` +
  `retail_centre_distance`, one row per cell) — the same argument applies, but it was outside the ask.
- The already-built lookup parquet are now orphaned: they stay in `data_dir()/transform` (and in the
  `phase2` container, which `sync` never deletes) and, since no step claims them any more, `data index`
  will catalogue them with a blank description. They need deleting by hand — the same clean-up the
  `pfa23cd` → `pfa24cd` rename left behind.

## `--grid` replaces `--resolutions`; the `load` phase is removed

**Why** — two things had outlived their design. `--resolutions` dated from when the H3 grid was built
at several resolutions; `H3_RESOLUTIONS` has been `[9]` since r8/10/11 were dropped, so the flag was a
knob that could only be set to its default, while the choice a run actually wants to make — *which of
the three grids to build* — could not be expressed at all. Rebuilding just the BEAHIV grid meant
rebuilding the H3 and hotspot families with it. And the `load` phase bundled the parquet into a
single-file DuckDB that nothing consumes: consumers query the parquet directly, locally or from the
blob container.

**What** — the `resolutions` parameter is gone from the transform contract: steps are now
`build(con, replace)` / `outputs(con)`, and the H3 steps read `H3_RESOLUTIONS` directly. In its place
each `TransformStep` declares a `grid` — `Grid.H3` / `Grid.HO` / `Grid.BEAHIV` — and `build_pipeline`
filters the registry by the requested families, so `data transform --grid beahiv` (repeatable, all
three by default) builds one grid and leaves the others' parquet untouched. `_validate` now rejects a
`depends_on` that crosses families, which is what makes the filter safe.

The `load` command, `assemble`, `run_load`, `_minimal_tables` and the `DEFAULT_FEATURE_TABLES` /
`DEFAULT_TRANSFORM_TABLES` sets are deleted, with their tests; `build` is now extract + transform. The
pipeline is two phases, and `index.parquet` (which catalogues what is on disk, not what was just built)
no longer takes a resolution list either.

**Design decisions**

- **Filter the registry, don't parameterise the steps.** The alternative was to pass the selected
  grids down to every `build` and let each step decide — the shape `resolutions` had. That repeats the
  same guard in fifteen modules and leaves each step free to ignore it; a `grid` field plus one filter
  in `build_pipeline` puts the decision in the registry, where `depends_on` and `outputs` already live.
- **Grid families must be self-contained, and that is now enforced.** Filtering assumes no step reads
  another family's relations. That was already true (the hotspot and BEAHIV steps read the extract
  tables and their own counts), but nothing said so, so a later cross-family `depends_on` would have
  turned a `--grid` subset into a build against relations that were never created. The import-time
  check in `_validate` makes it a rule rather than a coincidence.
- **Resolution is not a run-time knob.** Keeping `resolutions` threaded through as a library parameter
  defaulting to `H3_RESOLUTIONS` would have made a smaller diff, but it leaves a parameter no CLI
  exposes and no caller varies. A resolution is a property of the H3 gridding; if a second resolution
  is ever wanted, `H3_RESOLUTIONS` is the one place to add it and every H3 step follows.
- **`--grid ho`, not `--grid hotspots`.** The flag names the *family* (Home Office), not the relation
  prefix. The unit key stays `hotspots`, so the table names and the `local_only` rule are unchanged.
- **Delete `load` rather than deprecate it.** It has been documented as "optional — not currently
  used" for some time; keeping a deprecated command means keeping its code, its tests and its share of
  the docs current for a feature nobody runs. It is recoverable from git if a single-file bundle is
  ever wanted again.

**Follow-ups**

- `crime_counts` still builds the per-ONS-geography counts (`crime_counts_pfa24cd`, …) alongside the
  H3 counts, so they belong to the `h3` family: `--grid beahiv` alone does not refresh them. They are
  not a grid at all; if that becomes awkward, they want a step (and possibly a family) of their own.
- `data transform --grid` does not prune: narrowing a run leaves the other families' parquet in place,
  stale rather than removed. That is the intended behaviour (the parquet are a cache), but a
  `--grid`-aware `sync` cannot tell a stale family from a current one.

## The BEAHIV grid as a third spatial unit (`crime_counts_beahiv_202`, `beahiv_202_geogs`)

**Why** — the `beahiv_202` extract landed as a grid nothing was counted onto, so the BEAHIV gridding
joined to nothing: no crime counts, no ONS codes, no overlap layers, no nearest retail centre. The
comparison the grid exists for — the same crimes and the same per-cell attributes on an equal-area
hexagonal gridding versus H3 — needs both sides built.

**What** — three steps, `beahiv_counts` → `beahiv_lookups` → `beahiv_geogs`, mirroring the hotspot
trio: `crime_counts_beahiv_202`, `beahiv_202_{key}_lookup`, `beahiv_202_{name}_lookup`,
`beahiv_202_retail_centre_lookup` and `beahiv_202_geogs` — column for column identical to
`h3_9_geogs` apart from `spatial_id`'s type, asserted by a test comparing the two schemas.
[transform/beahiv.py](src/safer_streets_tooling/transform/beahiv.py) holds the unit itself
(`BEAHIV_UNIT`, `available`, `register_udfs`), the BEAHIV counterpart of
[transform/hotspots.py](src/safer_streets_tooling/transform/hotspots.py). `crime_counts._CRIME_FILTER`
and `_expected` become the public `CRIME_FILTER` / `expected_crimes`, so both count paths share one
definition of "a countable crime" rather than duplicating it.

Also folded in: **`pfa23cd` → `pfa24cd`**. The previous entry's PR switched the PFA layer from Dec 2023
BGC to Dec 2024 BFE (`PFA23CD` → `PFA24CD` in `config/data_sources.json`) but left the
`GEOGRAPHY_MAPPINGS` key — and the `boundaries` description — naming the 2023 vintage, so `pfa23cd` has
been labelling 2024 codes ever since. Unrelated to this grid, but this change *mints* new relations
from that key (`beahiv_202_pfa23cd_lookup`, `beahiv_202_geogs.pfa23cd`), and shipping brand-new tables
already carrying the wrong vintage — then renaming them twice — is worse than correcting it here. It
renames `crime_counts_pfa23cd`, `h3_9_pfa23cd_lookup`, `hotspots_pfa23cd_lookup` and the `pfa23cd`
column of all three `*_geogs`, so **consumers joining on `pfa23cd` must be updated** and the
correspondingly-named parquet in the data dir are orphaned.

Verified on the full extract (17,812,176 rows, `threads = 4` as the transform phase actually runs):

| | BEAHIV 202 m | H3 res 9 |
| --- | --- | --- |
| crimes counted | 17,485,799 | 17,485,799 |
| cells | 221,429 | 234,922 |
| build time | 4.8s | 2.2s |

Identical totals, conservation check passes. The Python UDF costs ~2.1x the native C h3 extension —
not the order of magnitude a per-row UDF would. Every id came back between 1.15e18 and 1.16e18 —
just above 2**60, well inside the signed range the `BIGINT` column assumes.

The full chain then runs to `beahiv_202_geogs`: 221,428 rows over 221,428 distinct cells (one row per
cell, as the schema requires), every one with an ONS code, and a single distinct `cell_area` of
106,011.90 m² — the analytic hexagon area. 877s, which is `geogs`' usual cost on this many cells
rather than anything specific to the grid. One cell of the 221,429 doesn't reach `geogs`: it
intersects no LAD polygon, so `geo_lookups`' inner join drops it — the same behaviour the H3 grid has.

Note this run needed `ST_MakeValid` over the ONS boundaries. The 2026-09-04 boundary extracts contain
45 invalid polygons (36 OA, 7 LSOA, 1 MSOA, 1 LAD) and `ST_Intersection` against them raises
`TopologyException: side location conflict`. That is **pre-existing and not specific to this grid** —
`main`'s H3 `geogs` fails identically on the same data — so it is left to its own fix; see Follow-ups.

**Design decisions**

- *A `SpatialUnit`, not a new grid abstraction.* An earlier draft of this work introduced a parallel
  `Grid` dataclass and reworked `geo_lookups` / `overlap_lookups` / `retail_centre_lookups` / `geogs`
  to iterate grids. `SpatialUnit` and its `build_unit` hooks then landed on `main` for the hotspot
  hexes and are the same idea arrived at independently, so BEAHIV is now simply a third unit and none
  of those four modules is touched. One abstraction for "a gridding of Great Britain", not two.
- *Cells from the crime counts, not from the `beahiv_202` extract.* The extract tiles the whole of
  England & Wales (~1.5m cells); the lookups would then do a boundary intersection for every cell in
  the country, the overwhelming majority of which carry no crime. Taking the cells from
  `crime_counts_beahiv_202` makes the grid exactly the crime grid, as it already is for H3, and keeps
  the comparison like for like.
- *`spatial_id` as a plain `BIGINT`.* beahiv reserves the top three bits of a cell id, which puts
  every id below 2**61 — so a signed column holds one and `decode` takes it back with no cast. The
  earlier draft encoded ids as 16-char hex strings to keep one `spatial_id` type across every grid;
  that cost a `bytes.fromhex` decode on the way back and joined to nothing, since the `beahiv_202`
  extract keys on the integer. The extract moved `UBIGINT` → `BIGINT` to match. The consequence is
  that `beahiv_202_geogs.spatial_id` is an integer where `h3_9_geogs.spatial_id` is a hex string —
  a property of the two indexings, not of these tables, and a consumer joining counts to geogs stays
  within one grid.
- *Counting from BNG, not lat/lon.* `latlon_to_cell` reprojects with pyproj, and calling pyproj from
  DuckDB's worker threads **segfaults the process** (reproducible on the full extract; survives only
  at `threads = 1`, and neither a lock nor a thread-local `Transformer` avoids it). The transform runs
  at `threads = 4`, so that path is unusable. `crime_data.geom` is already BNG, so `bng_to_cell` is
  also the cheaper call — no reprojecting coordinates we already hold.
- *The cell geometry comes from beahiv, whole.* DuckDB has no BEAHIV cell function, so the geometry
  has to come from Python. `beahiv_cell_polygon` hands a whole DuckDB vector of ids to beahiv's
  `cell_polygons` and returns WKB for `ST_GeomFromWKB` — vectorised on both sides, no per-row Python,
  and no hexagon constructed in this repo. WKB rather than WKT: shorter, and exact, so nothing is
  lost to decimal rounding in transit. A test asserts the polygon reaching DuckDB is vertex-for-vertex
  `cell_polygon`'s, which catches a wrong CRS, a swapped x/y or a misaligned return vector; on the
  full 221,429-cell grid, zero polygons differ from `cell_polygons`.

  An earlier version instead returned only the cell *centre* and rebuilt the hexagon in SQL from six
  constant vertex offsets, which is ~50x cheaper per evaluation (0.36s vs 19.0s over the full grid,
  and the lookups are views, so `cells` is evaluated ~10 times in a `geogs` build — roughly +190s on
  an 877s build). It was rejected anyway: it generated SQL containing literals like
  `ctr.y + 2.4737865342776535e-14`, and it put this repo in the business of constructing hexagons that
  beahiv already knows how to construct. The cost is real but it buys back the most opaque code in the
  change; if the ~20% ever matters, materialising the polygons once into a `beahiv_202_cells` table
  gets it back without reintroducing the generated SQL (17.5s once, then 0.01s a read).
- *`cell_area` as the analytic `3√3/2·s²`.* A constant, because the grid is equal-area — and
  deliberately the *planar* BNG area, the same measure as the `{prefix}_overlap_area` columns it is
  the denominator for. (The H3 units' `h3_cell_area` is geodesic m², which differs from its own planar
  BNG area by the ~0.08% grid scale factor; that inconsistency is pre-existing.) Cast to `DOUBLE`
  explicitly: DuckDB reads a bare decimal literal as `DECIMAL`, which would give the two `*_geogs`
  tables different `cell_area` types and defeat the point of matching schemas.
- *The grid's parameters live in [beahiv_grid.py](src/safer_streets_tooling/beahiv_grid.py).* The
  extract that tiles the grid and the transform that counts onto it must agree on side length and
  orientation, or they build two disjoint grids that still join on `spatial_id` without error — every
  row simply missing. One definition, imported by both phases, rather than a copy in each. It also
  breaks the import cycle that putting them in `beahiv_counts` would create (`beahiv_counts` →
  `crime_counts` → … ).
- *UDF registration is idempotent and lock-guarded.* The catalog outlives a single `build` and is
  shared by every cursor, so a rebuild or a concurrent step would otherwise fail on the name already
  existing. `remove_function` and re-create looks like the obvious fix but doesn't work: once the UDF
  has *executed* over real data it only deregisters the Python side, and `create_function` then raises
  `CatalogException`. `base.register_udf` tests the catalog and skips instead. Every step touching the
  grid calls `register_udfs`, including the ones that only read the lookups — those are *views*
  carrying the centre-UDF call, so it must be registered whenever one is evaluated.
- *Not local-only.* Unlike the hotspot family, nothing here is supplied in confidence — the grid is
  derived from public boundaries and the counts from public crime data — so the BEAHIV relations sync
  to the shared container like the H3 ones.

**Follow-ups**

- Only *crime* counts are on this grid. The other measures (`streetlight_counts`, `building_counts`,
  `population_counts`, `road_intersection_counts`) have H3 and hotspot paths but no BEAHIV one; each
  would be a `build_beahiv` alongside the existing pair, and they read a precomputed `h3_9_id` column
  the extracts write, so a BEAHIV equivalent needs either a second id column or a join through the
  cell polygons.
- `spatial_id` type now varies by grid (`VARCHAR` for H3 and hotspots, `BIGINT` for BEAHIV). Worth a
  look at whether the H3 tables should carry the id as an integer too, which would make the three
  `*_geogs` schemas identical.
- **`geogs` is currently broken on the live boundary data, for every grid.** The 2026-09-04 ONS
  extracts contain 45 invalid polygons and `ST_Intersection` against them raises a GEOS
  `TopologyException`; `main`'s H3 path fails the same way, and the last successful `h3_9_geogs` build
  (2026-09-03) predates those boundaries. `ST_MakeValid` in the boundary extractors is the likely fix.
  Deliberately not fixed here — it is neither caused by nor confined to this change.

## Drop H3 r8/r10; aggregate onto the Home Office hotspot hexes

**Why** — resolutions 8 and 10 tripled the transform's cost and parquet footprint for grids nobody
consumes. What is wanted instead is the grid the Home Office hotspot analysis uses: the 4,433 350m hex
cells flagged as hotspots (supplied as a GeoParquet, columns `hex_index` / `pfa` / `hits`, BNG). A hex
is ~105,400 m² — near enough an H3 r9 cell (~105,300 m²) that the two grids are directly comparable.

**What** — `H3_RESOLUTIONS` is now `[9]` (and the CLI defaults follow the constant instead of repeating
`[8, 9, 10]`). A new optional `hotspots` extract loads the polygons (renaming `hex_index` →
`spatial_id`), and three new transform steps — `hotspot_counts` → `hotspot_lookups` → `hotspot_geogs` —
rebuild the whole per-cell family on them: `crime_counts_hotspots`,
`{streetlight,building,population,road_intersection}_counts_hotspots`, `hotspots_{key}_lookup`,
`hotspots_{name}_lookup`, `hotspots_retail_centre_lookup` and `hotspots_geogs`. Everything is keyed by
`spatial_id`, so consumers join the hotspot family exactly as they join the H3 one.

**Design decisions**

- *A `SpatialUnit` rather than a parallel set of copied modules.* Every relation name is
  `<family>_h3_{res}` or `h3_{res}_<family>`, so treating `h3_9` as a *unit key* reproduces today's
  names exactly and `hotspots` gives the new ones for free. `SpatialUnit` holds only what the per-cell
  SQL varies on — the key, a subquery yielding each cell's `spatial_id` + BNG `cell_geom`, and the cell
  area expression — so `geo_lookups` / `overlap_lookups` / `retail_centre_lookups` / `geogs` each got one
  `build_unit` that both families call. No lookup or geogs SQL is duplicated.
- *…but the counts keep two code paths.* Placing a *point* differs fundamentally between the units: H3
  uses `h3_latlng_to_cell` or a precomputed `h3_9_id` column, a hex needs a point-in-polygon join. A
  single abstraction would have forced the H3 counts through geometry (slower, and for `crime_counts` a
  WGS-84 → BNG → WGS-84 round trip on the input it currently reads as lat/lon). So each counts module
  keeps its `build` and gained a `build_hotspots`, and `hotspot_counts` only wires them together —
  ~10 lines of SQL each, against rewriting the paths the H3 outputs depend on.
- *Three hotspot steps, not nine.* One step per counts module would have doubled the DAG for no
  concurrency gain (they share one connection anyway) and split `index.parquet` descriptions
  needlessly; one step per *family* (counts / lookups / geogs) mirrors the H3 subgraph's shape and gives
  each hotspot relation an independent parquet cache. `hotspot_geogs` is the only one with a
  `depends_on`: the hex cells come from the extract, not from `crime_counts`, so the counts and lookups
  are independent roots.
- *The hexes enter through the extract phase.* Reading `data_dir()/ho/hotspots.geoparquet` directly from
  a transform step would have bypassed the architecture: as a `Dataset` it is RTree-indexed by
  `index_geometry_tables`, staleness-tracked via `extract_inputs`, catalogued in `index.parquet`, synced
  to blob, and — being `optional` — its absence makes every hotspot step a clean no-op, exactly like the
  other licensed/manual layers. The path lives in `config/data_sources.json`, not in code.
- *The hotspot population allocation places buildings with an **outer** join.* The OA shares are
  normalised over whatever building set the query is given, so filtering to in-hex buildings first would
  hand a hex the *whole* OA's population instead of its share. Buildings outside the grid therefore stay
  in the window and are dropped afterwards (`WHERE spatial_id IS NOT NULL`). The H3 path is unaffected
  (every building has a cell) and now shares the same `_allocation_sql`.
- *Hotspot crime counts reuse the ONS geography count and its check.* The hexes are just another
  non-overlapping polygon layer, so `ST_Contains` + the "counted in more than one area" upper bound
  apply unchanged. Note the limitation: that bound is against the *whole* filtered input, and the
  hotspot grid covers a small fraction of it, so it would only catch gross double-counting. The supplied
  grid was checked for overlaps (none) when this was written.
- *The H3 cells subquery now de-duplicates ids before materialising boundaries* (what
  `retail_centre_lookups` already did) rather than `DISTINCT`-ing over geometry in the geography and
  overlap lookups. Same result, less work — worth having given the recent OOM tuning.
- *Fixed the `geogs` base geography while generalising it.* `_BASE_KEY` was `"lad24"`, which is not a
  key of `GEOGRAPHY_MAPPINGS` (`"lad24cd"` is), so the `else next(iter(...))` fallback silently based
  every `*_geogs` table on the **first** mapping — the E&W-only PFA layer — instead of the full-UK LAD
  layer its docstring promised. Cells covered by a LAD but no PFA were dropped: `h3_9_geogs` gains
  12,524 rows (222,397 → 234,921), all Northern Ireland, now carrying `lad24cd` with the E&W-only codes
  NULL. `hotspots_geogs` is unchanged (the hex grid is E&W-only anyway). The fallback is gone —
  a `_BASE_KEY` that isn't in the mapping now raises at import, the way the other registry
  invariants do — and the column order changes (`lad24cd` now precedes `pfa23cd`; consumers select by
  name). A regression test pins the promise: a Scotland/NI cell present only in the LAD lookup survives
  with the other codes NULL.

**Follow-ups**

- The r8/r10 parquet already written under `data_dir()/transform` (and their blob copies) are now
  orphaned — nothing rebuilds them, but `index.parquet` will keep cataloguing the local ones until they
  are deleted by hand.
- `building_counts` and `population_counts` each spatially join the buildings layer against the hexes;
  if that proves slow at full scale, materialise one building → hex lookup and share it.
- The `hits` letters (which offence classes flagged a hex) are carried through unparsed; if consumers
  need per-class hotspot flags, split them into boolean columns in the extract.

## BEAHIV 202m hex grid extract (`beahiv_202`)

**Why** — evaluation work in `safer-streets-eda` needs the BEAHIV 202m hex grid over England & Wales
as a first-class build output rather than a notebook cell rebuilt by hand each session. Consumers also
need to know *how much* of a cell falls in each police force area, so counts on a boundary cell can be
apportioned instead of double-counted.

**What** — a new extract dataset, `beahiv_202`, derived from the `police_force_areas` boundaries (no
download). One row per (cell, force): `spatial_id` (the beahiv cell id), `proportion` (share of the
cell's area inside that force), `pfa24cd`, `pfa24nm`, `geom` (the hex outline). Roughly 1.5m rows over
~1.46m distinct cells — a cell straddling a boundary appears once per force it touches, and its
proportions sum to 1 (less on a coast, where the remainder is sea).

**Design decisions**

- *Extract, not transform.* The grid is a spatial unit, matching how the Home Office `hotspots` hex
  grid is treated, even though it is derived rather than downloaded. Rejected putting it in
  `transform/` — nothing aggregates onto it yet, and its inputs are boundaries, not counts.
- *`proportion` computed in two stages.* Which cells straddle a boundary comes from one prepared
  `contains_properly` pass (~0.1s for 100k cells). The alternative — a second
  `polyfill(predicate="full")` diffed against the overlap set — gives the identical set but costs
  another full polyfill pass (~10s for the largest force), and the cell polygons are needed anyway.
- *Quadtree tiling before clipping.* Only the ~4% straddling cells need a real clip, but clipping each
  against a force's whole outline is O(its vertices): 44s for Devon & Cornwall's 4,064 edge cells
  against its 813k-vertex boundary. Subdividing the outline once into <=5k-vertex tiles and clipping
  against an STRtree over those is 2.4s, and agrees with the direct clip to 1.3e-9 m². The tiles are
  disjoint, so per-cell areas simply add.
- *Recursion terminates on a progress check, not a depth cap.* Clipping adds vertices along the cut, so
  a quadrant can come back no simpler than its parent (a box is 5 coordinates however finely it is
  split; so is a cluster of near-coincident vertices). Such a part is taken as a leaf, which keeps the
  vertex count strictly decreasing down every recursive path. A depth cap was rejected as it either
  fires too early on real data or still explodes to 4^depth tiles.
- *Rows inserted per force off an Arrow table.* A row-wise `executemany` over ~1.5m rows is far slower,
  and cannot infer the parameter type `ST_GeomFromText` needs.
- *Geometry is stored.* Every hex outline is recoverable from its cell id via `bh.cell_polygon`, so the
  `geom` column is redundant and makes the parquet large. Kept for consistency with every other
  geometry dataset (and so it is RTree-indexed on assemble); dropping it is a cheap change later.
- *beahiv becomes a tooling dependency* (`../beahiv`, editable path source), alongside
  `safer-streets-core`. It could not go in core — AGENTS.md forbids changes there.
- *Optional.* Nothing depends on `beahiv_202` yet, so a failure should not abort the build.

**Follow-ups**

- Not wired into the transform phase: no `crime_counts_beahiv_202` or equivalent. If the grid becomes a
  third spatial unit alongside H3 and the hotspot hexes, that is a separate change.
- The extract is single-threaded per force and takes ~2 minutes for all 43; it holds one
  `asyncio.to_thread` worker for that time but does not block other datasets.
- `SIDE_LENGTH` / `ORIENTATION` are module constants. If other resolutions are wanted, they should
  become dataset parameters (and the name pattern `beahiv_{side_length}` already anticipates that).

## Per-ONS-geography crime counts (`crime_counts_{key}`)

**Why** — the H3 grids are the analysis surface, but consumers also need crime counts on the standard
ONS reporting geographies (PFA / LAD / MSOA / LSOA / OA) without re-deriving them from points.

**What** — the `crime_counts` transform step now also builds one table per ONS geography,
`crime_counts_{key}` (e.g. `crime_counts_lsoa21cd`), with the same schema as the H3 tables
(`spatial_id`, `crime_type`, `month`, `count`) and the same BTP/un-geolocated exclusions, by
point-in-polygon joining each crime's BNG `geom` to the boundary table. The tables are cached as
parquet like every step output and included in the minimal consumer database.

**Design decisions**

- *Point-in-polygon spatial join, not attributes or H3 roll-up.* `falls_within` is the reporting
  force (an attribute, not a location), and aggregating `crime_counts_h3_*` through the
  `h3_*_{key}_lookup` views would be approximate (max-overlap, resolution-dependent) and circular —
  those lookups depend on `crime_counts`. The direct join is exact and treats all five layers
  identically. `crime_data` already carries a BNG point `geom` from the extractor, so no reprojection
  is needed.
- *`ST_Contains(boundary, point)`, not `ST_Intersects`.* The ONS layers tile without overlap, but a
  point exactly on a shared edge would be counted in both areas by `ST_Intersects`; `ST_Contains`
  drops it instead — undercounting by a measure-zero case beats silent inflation.
- *Conservation is an upper bound here, not an equality.* The H3 counts must sum exactly to the
  filtered input (every crime lands in one cell); the geography layers don't cover every crime
  (PFA / MSOA / LSOA / OA are E&W-only while `crime_data` includes NI, and snapped points can sit
  just offshore of generalised boundaries), so the build raises only when a table counts *more*
  crimes than passed the filter (double counting) and prints per-layer coverage otherwise.
- *Same step, not a new one.* The outputs are crime counts with the same schema and filter; a
  separate step would duplicate the filter/conservation logic and add a DAG node for no concurrency
  gain. The step's `extract_inputs` gains the five boundary tables so staleness tracking still works.
- *`GEOGRAPHY_MAPPINGS` stays in `geo_lookups`* and is imported by `crime_counts` (no import cycle;
  smallest diff). Hoisting it to `base.py` was considered and rejected as churn for no behaviour.

**Follow-ups** — none. Note `crime_counts` now hard-requires the five boundary tables (they are
`optional=False` extracts, so this only affects standalone in-memory builds without boundaries).

---

---

## Pre-journal history

The entries below were migrated from the former `Contributions` log in AGENTS.md and predate the
why / what / design-decisions / follow-ups format.

- **Population extracts + `population_counts` transform** (#14) — Census 2021 WP001 workplace
  population and TS001 residential population per OA (nomis), assigned to buildings by floor area ×
  use weight (workplace → Non Residential/Mixed, residential → Residential/Mixed, mixed 50-50) and
  summed per res-9 cell as `population_counts_h3_9` (bundled in the default DB).
- **Table catalogue `index.parquet`** (#11) — a required one-line `description` on every `Dataset` /
  `TransformStep`, and a `data index` command (run by `assemble` / `build`) that writes
  `data_dir()/index.parquet` cataloguing every extract + transform table (phase, name, description,
  schema, geometry flag).
- **Buildings extract + `building_counts_h3_9` transform** (#9) — Verisk UKBuildings footprints, counted
  per resolution-9 cell split by `map_simple_use`, restricted to crime cells.
- **CCTV extract** (#8) — OSM `man_made=surveillance` via Overpass (presence/indicative signal).
- **Streetlights extract + `streetlight_counts_h3_9` transform** (#7) — Overture/OSM `street_lamp`,
  counted per resolution-9 cell.
- **`food_outlets` — drop component scores** (#6) — keep only `rating_value`.
- **`food_outlets` — broaden takeaways to food & drink venues** (#5) — generalised the FSA takeaways
  layer (#4) into `food_outlets`.
- **FSA food-hygiene takeaways (E&W) extract** (#4).
- **NAPTAN transport stops extract** (#3).
- **CI: resolve editable core path dep by sibling checkout** (#2) — plus posix-key normalisation so
  sync works on Windows.
- **OAC + OAC classification, land-cover overlap split, sync refactor** (#1).
- **Initial pipeline** — extract → transform → load with the dataset/transform registries, async DAG
  runner, `data` CLI, cell areas, `load` step, `poi` / `schools` / `imd` layers, and Azure Blob `sync`.
