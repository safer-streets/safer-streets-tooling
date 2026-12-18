# safer-streets-tooling

Data-build tooling for the safer-streets project. Builds the production GeoParquet outputs
(crime + ONS boundaries + supplementary layers + per-cell aggregations) as modular, per-dataset
files — consumers query these directly (in-memory DuckDB, locally or from Azure Blob). Depends on
[`safer-streets-core`](../safer-streets-core) for the database
helpers, H3 transforms, and the data-source catalogue.

## Pipeline

Two phases (extract → transform), driven by a dataset registry
(`safer_streets_tooling.extract.DATASETS`) and a transform-step registry
(`safer_streets_tooling.transform.STEPS`):

Every point layer the extract produces (buildings by centroid, schools, poi, naptan, station_usage,
food_outlets, streetlights, cctv) carries a cell id **per grid** — `h3r9_id` and `bh350eef_id` — minted in one place
([`_common.cell_id_columns`](src/safer_streets_tooling/extract/_common.py)), so the transform can group
by a column instead of joining on geometry, and a consumer can join a feature straight to either grid's
`*_geogs`.

1. **extract** — each dataset is downloaded and preprocessed in its own in-memory DuckDB and dumped to
   a `<name>.parquet` GeoParquet file under `data_dir()/extract` (raw source files are cached under
   `data_dir()/raw`). Extractors run **concurrently** as
   nodes in an `AsyncPipeline`, respecting `depends_on` edges (e.g. `schools` waits for `open_roads`,
   `imd` for `local_authority_districts`). Each parquet is a durable per-dataset cache, so a single
   dataset can be refreshed without rebuilding everything.
2. **transform** — the extracted parquet are loaded into a throwaway in-memory DuckDB, geometry is
   indexed, and the aggregation steps (`safer_streets_tooling.transform.STEPS`) run. The BTP-filtered
   `h3r*_crime_counts` are aggregated from `crime_data` (and `{key}_crime_counts` point-in-polygon per
   ONS geography), then every derived relation (those counts, the
   per-cell lookups and `h3r{res}_geogs`) is written out as its own parquet under `data_dir()/transform`
   — a durable cache, so the aggregations can be rebuilt without re-extracting. The same relations are
   also built on the Home Office hotspot hexes (`hotspots_crime_counts`, `hotspots_geogs`, …) and on
   the BEAHIV grid; see [Spatial units](#spatial-units). `--grid` narrows a run to one or more of the
   three grid families (`h3` / `ho` / `beahiv`); by default all three are built.

The parquet **are** the deliverable: consumers query them directly (an in-memory DuckDB over the
parquet, locally or straight from the Azure blob container `data sync` maintains).

### Extract & transform DAG

In **extract**, every dataset is an `AsyncNode` keyed by its name; `depends_on` are the edges. Nodes
with no incoming edge start immediately and run concurrently (each blocking extractor in a worker
thread); a dependent only starts once its dependencies have produced their parquet. In **transform**
(`safer_streets_tooling.transform`), each step is likewise an `AsyncNode` keyed by
its name with `depends_on` edges: the BTP-filtered `h3rN_crime_counts` are aggregated from `crime_data`
(and `{key}_crime_counts` point-in-polygon against each ONS boundary table);
every H3 cell is keyed off them, then given one ONS code per geography and
the overlapping greenspace / land-cover / road features — all folded into `h3rN_geogs`. (For brevity the
transform nodes collapse the per-resolution `N`, currently just `{9}`; the geography / overlap lookups
all draw their cell set from `h3rN_crime_counts`.)

The nearest-retail-centre lookups (`retail_centre_lookups` and their hotspot / BEAHIV twins, dotted in the
diagram) are **deprecated and not built by default** (`TransformStep.default=False`): the distance is NULL
beyond 2 km, about a third of H3 cells, and the descriptions intersect the centres directly instead (see
below). Without them the `*_geogs`
have no `retail_centre_id` / `retail_centre_distance` columns. Code can still opt in with
`build_all(..., include={...})`; the `data` CLI never does.

The per-geography lookups (`h3rN_{key}_lookup` and their hotspot / BEAHIV twins) are **build
intermediates**, materialised in the transform's in-memory DuckDB and never written out: `*_geogs`
carries every code as a column over exactly the same cells, so publishing both would be the same data
twice and two places to look for a cell's LSOA. Each grid builds them in a step of its own that declares no
outputs (`geo_lookups`, `hotspot_geo_lookups`, `beahiv_geo_lookups`). Such a step is never served from the
cache, so the tables exist whenever a `*_geogs` rebuild needs them. The overlap lookups *are* published, because `*_geogs`
keeps only an id list and one aggregate measure per layer — the per-feature overlap areas and the
descriptive columns (greenspace function, road type, school name) live only in the lookup.

The same relations are built a second time on the **Home Office hotspot hexes** — the `hotspots`
extract's 350m hex-grid polygons — by the `hotspot_counts` / `hotspot_lookups` / `hotspot_geogs` steps,
giving `hotspots_crime_counts`, `hotspots_*_counts`, `hotspots_*_lookup` and `hotspots_geogs`. That
family is keyed by the hex id in the same `spatial_id` column, so it joins exactly like the H3 one; its
cells come from the polygons rather than from the crime counts, so those steps depend on no other step
(and are a clean no-op when the optional `hotspots` extract is absent).

A third family is built on the **BEAHIV 350m edge-to-edge hex grid** by the `beahiv_counts` / `beahiv_lookups` /
`beahiv_geogs` steps, giving `bh350eef_*_counts`, `bh350eef_*_lookup` and `bh350eef_geogs`. Like the
hotspot family it carries the full set of counts — crime, street light, building, population, road
intersection — but off the `bh350eef_id` the extracts tag on each feature rather than a spatial join;
only the crime counts need the encoder. Each counts every cell holding a feature, exactly as the H3
tables do: the cell is a point-to-cell calculation on both grids, so neither needs the crime grid to
bound it and the two count the same features. The `*_geogs` tables describe the crime cells alone, on
both grids, so a cell counted without crimes has no attributes to join to.
Like the H3 family its cells come from its own crime counts, so the chain has the H3 one's shape on the
other grid; see [Spatial units](#spatial-units) for why the grid is there at all.

The BEAHIV family ends with `beahiv_descriptions`, which resolves the ids in `bh350eef_geogs` and its
lookups to names and gives every cell a human-readable `short_location` (*"Old Steine / East Street, Brighton
and Hove"*, or the LSOA name where no road is named) and a sentence-long `description` (*"Suburban, on Epsom
Road (A24), by Ashtead Park; retail: The Street, Ashtead (small local centre). Mole Valley 001."*). The retail
centre (`retail_centre`, `retail_class`) is the one the cell overlaps, by the largest overlap where it touches
several, found by intersecting the cell with `retail_centres`; a cell overlapping none has no retail clause.
`hotspot_descriptions` runs the same query over `hotspots_geogs` to give `hotspots_descriptions` — without
the school clause, since schools carry no hotspot-hex tag — which, like every hotspot table, never syncs.

`beahiv_osm_landuse` gives `bh350eef_osm_landuse_lookup`: one row per crime cell and OSM land-use polygon
overlapping it, with the polygon's `osm_id`, `overlap_area` (the area, m², of the polygon inside the cell) and its
land-use `category`. A polygon takes the first of `beahiv_osm_landuse.CATEGORIES` it
has a tag of: specific uses (`hospitality`, `station`, `parking`, `shop`, `office`, `education`, `health`,
`pedestrian`, `sport`, `park`, `cemetery`, `transport`) before the zones they sit in (`retail`, `commercial`,
`industrial`, `residential`, `vacant`, `woodland`, `water`, `moorland`, `agriculture`). Polygons in none are left
out. Land-use polygons nest (a car park on retail land), so a cell's areas can sum past its own, and summing them
per category double counts the nesting.

`beahiv_osm_buildings` gives `bh350eef_osm_buildings_lookup`, the same table for `osm_buildings`: one row per crime
cell and OSM building overlapping it, with the building's `osm_id`, `overlap_area` (the area, m², of the footprint
inside the cell) and a `category` that condenses the extract's tag columns to one value.
A building straddling cells has a row in each. It takes the first of `beahiv_osm_buildings.CATEGORIES` it has a tag
of, uses before building types (`hospitality`, `station`, `shop`, `office`, `education`, `health`, `worship`,
`civic`, `leisure`, `parking`, `hotel`, `commercial`, `industrial`, `agricultural`, `residential`, `outbuilding`), so
a pub in a `building=house` is hospitality. Unlike land use, a building in none is kept, as `unspecified` (a bare
`building=yes`, about a third of them) or `other`. Buildings below ground by their `layer` / `level` / `tunnel` /
`location` tags are left out. Footprints barely overlap, so a cell's `overlap_area` summed per category is close to
the area that category covers. OSM has no buildings at all in places (most housing in some towns), so an absent
row is not an absent building: Verisk `buildings` is the complete layer.

```mermaid
flowchart LR
   crime_data
   crime_coverage
   police_force_areas
   local_authority_districts
   msoa_2021
   lsoa_2021
   output_areas_2021
   open_greenspace
   land_cover
   osm_landuse
   osm_buildings
   buildings
   retail_centres
   open_roads
   poi
   naptan
   station_usage
   food_outlets
   streetlights
   cctv
   schools
   imd_scores_pct
   oac
   oac_classification
   oac_features
   oac_centroids
   workplace_population
   residential_population
   bh350eef
   hotspots

   h3r9_crime_counts
   geog_crime_counts["{key}_crime_counts"]
   h3r9_streetlight_counts
   h3r9_building_counts
   h3r9_population_counts
   h3_geogs_lookup["h3rN_{key}_lookup<br/>(in-memory, not published)"]
   h3_greenspace_lookup
   h3_urban_lookup
   h3_suburban_lookup
   h3_road_network_lookup
   h3_retail_centres_lookup["h3rN_retail_centre_lookup<br/>(deprecated, opt-in)"]
   h3r9_geogs
   hotspot_counts["hotspots_*_counts"]
   hotspot_geo_lookups["hotspots_{key}_lookup<br/>(in-memory, not published)"]
   hotspot_lookups["hotspots_{name}_lookup"]
   hotspots_retail_centre_lookup["hotspots_retail_centre_lookup<br/>(deprecated, opt-in)"]
   hotspots_geogs
   hotspots_descriptions
   bh350eef_crime_counts
   beahiv_counts_other["bh350eef_*_counts"]
   beahiv_geo_lookups["bh350eef_{key}_lookup<br/>(in-memory, not published)"]
   beahiv_lookups["bh350eef_{name}_lookup"]
   bh350eef_retail_centre_lookup["bh350eef_retail_centre_lookup<br/>(deprecated, opt-in)"]
   bh350eef_geogs
   bh350eef_descriptions
   bh350eef_osm_landuse_lookup
   bh350eef_osm_buildings_lookup
   bh350eef_oa21
   bh350eef_oac
   lsoa21cd_oac

   direction LR

    %% extract edges
    crime_data --> crime_coverage
    open_roads --> schools
    local_authority_districts --> imd_scores_pct
    output_areas_2021 --> buildings
    osm_landuse --> osm_buildings
    osm_landuse --> poi

    %% transform edges
    crime_data --> h3r9_crime_counts
    crime_data --> geog_crime_counts
    police_force_areas --> geog_crime_counts
    local_authority_districts --> geog_crime_counts
    msoa_2021 --> geog_crime_counts
    lsoa_2021 --> geog_crime_counts
    output_areas_2021 --> geog_crime_counts
    streetlights --> h3r9_streetlight_counts
    buildings --> h3r9_building_counts
    h3r9_crime_counts --> h3r9_building_counts
    buildings --> h3r9_population_counts
    workplace_population --> h3r9_population_counts
    residential_population --> h3r9_population_counts
    police_force_areas --> bh350eef
    h3r9_crime_counts --> h3_geogs_lookup
    police_force_areas --> h3_geogs_lookup
    local_authority_districts --> h3_geogs_lookup
    msoa_2021 --> h3_geogs_lookup
    lsoa_2021 --> h3_geogs_lookup
    output_areas_2021 --> h3_geogs_lookup
    open_greenspace --> h3_greenspace_lookup
    land_cover --> h3_urban_lookup
    land_cover --> h3_suburban_lookup
    open_roads --> h3_road_network_lookup
    retail_centres -.-> h3_retail_centres_lookup
    h3r9_crime_counts -.-> h3_retail_centres_lookup
    h3_geogs_lookup --> h3r9_geogs
    h3_greenspace_lookup --> h3r9_geogs
    h3_urban_lookup --> h3r9_geogs
    h3_suburban_lookup --> h3r9_geogs
    h3_road_network_lookup --> h3r9_geogs
    h3_retail_centres_lookup -.-> h3r9_geogs

    %% transform edges: the same relations on the hotspot hexes (their own grid, so no crime_counts edge)
    hotspots --> hotspot_counts
    crime_data --> hotspot_counts
    streetlights --> hotspot_counts
    buildings --> hotspot_counts
    workplace_population --> hotspot_counts
    residential_population --> hotspot_counts
    hotspots --> hotspot_geo_lookups
    police_force_areas --> hotspot_geo_lookups
    local_authority_districts --> hotspot_geo_lookups
    msoa_2021 --> hotspot_geo_lookups
    lsoa_2021 --> hotspot_geo_lookups
    output_areas_2021 --> hotspot_geo_lookups
    hotspots --> hotspot_lookups
    open_greenspace --> hotspot_lookups
    land_cover --> hotspot_lookups
    open_roads --> hotspot_lookups
    hotspots -.-> hotspots_retail_centre_lookup
    retail_centres -.-> hotspots_retail_centre_lookup
    hotspot_geo_lookups --> hotspots_geogs
    hotspot_lookups --> hotspots_geogs
    hotspots_retail_centre_lookup -.-> hotspots_geogs
    hotspots_geogs --> hotspots_descriptions
    hotspot_lookups --> hotspots_descriptions
    open_roads --> hotspots_descriptions
    open_greenspace --> hotspots_descriptions
    retail_centres --> hotspots_descriptions
    local_authority_districts --> hotspots_descriptions
    msoa_2021 --> hotspots_descriptions
    lsoa_2021 --> hotspots_descriptions

    %% transform edges: the same relations on the BEAHIV grid (its cells come from its own counts)
    crime_data --> bh350eef_crime_counts
    bh350eef_crime_counts --> beahiv_counts_other
    streetlights --> beahiv_counts_other
    buildings --> beahiv_counts_other
    workplace_population --> beahiv_counts_other
    residential_population --> beahiv_counts_other
    road_intersections --> beahiv_counts_other
    bh350eef_crime_counts --> beahiv_geo_lookups
    police_force_areas --> beahiv_geo_lookups
    local_authority_districts --> beahiv_geo_lookups
    msoa_2021 --> beahiv_geo_lookups
    lsoa_2021 --> beahiv_geo_lookups
    output_areas_2021 --> beahiv_geo_lookups
    bh350eef_crime_counts --> beahiv_lookups
    open_greenspace --> beahiv_lookups
    land_cover --> beahiv_lookups
    open_roads --> beahiv_lookups
    bh350eef_crime_counts -.-> bh350eef_retail_centre_lookup
    retail_centres -.-> bh350eef_retail_centre_lookup
    beahiv_geo_lookups --> bh350eef_geogs
    beahiv_lookups --> bh350eef_geogs
    bh350eef_retail_centre_lookup -.-> bh350eef_geogs
    bh350eef_geogs --> bh350eef_descriptions
    beahiv_lookups --> bh350eef_descriptions
    open_roads --> bh350eef_descriptions
    open_greenspace --> bh350eef_descriptions
    retail_centres --> bh350eef_descriptions
    schools --> bh350eef_descriptions
    local_authority_districts --> bh350eef_descriptions
    msoa_2021 --> bh350eef_descriptions
    lsoa_2021 --> bh350eef_descriptions
    bh350eef_crime_counts --> bh350eef_osm_landuse_lookup
    osm_landuse --> bh350eef_osm_landuse_lookup
    bh350eef_crime_counts --> bh350eef_osm_buildings_lookup
    osm_buildings --> bh350eef_osm_buildings_lookup
    bh350eef --> bh350eef_oa21
    output_areas_2021 --> bh350eef_oa21
    buildings --> bh350eef_oa21
    residential_population --> bh350eef_oa21
    bh350eef_oa21 --> bh350eef_oac
    oac_features --> bh350eef_oac
    oac_centroids --> bh350eef_oac
    oac -.-> bh350eef_oac
    oac_features --> lsoa21cd_oac
    oac_centroids --> lsoa21cd_oac
    police_force_areas --> lsoa21cd_oac
    local_authority_districts --> lsoa21cd_oac
    msoa_2021 --> lsoa21cd_oac
    lsoa_2021 --> lsoa21cd_oac
    output_areas_2021 --> lsoa21cd_oac
    residential_population --> lsoa21cd_oac

    %% colour by phase, tuned for dark backgrounds (white text on saturated fills, light strokes)
    classDef extract fill:#1f6feb,stroke:#79c0ff,stroke-width:1px,color:#ffffff;
    classDef transform fill:#8957e5,stroke:#d2a8ff,stroke-width:1px,color:#ffffff;
    classDef deprecated fill:#6e7681,stroke:#d2a8ff,stroke-width:1px,stroke-dasharray:4 3,color:#ffffff;
    class crime_data,crime_coverage,police_force_areas,local_authority_districts,msoa_2021,lsoa_2021,output_areas_2021,open_greenspace,land_cover,osm_landuse,osm_buildings,buildings,retail_centres,open_roads,poi,naptan,station_usage,food_outlets,streetlights,cctv,schools,imd_scores_pct,oac,oac_classification,oac_features,oac_centroids,workplace_population,residential_population,bh350eef,hotspots extract;
    class h3r9_crime_counts,geog_crime_counts,beahiv_counts_other,h3r9_streetlight_counts,h3r9_building_counts,h3r9_population_counts,h3r9_geogs,hotspot_counts,hotspot_geo_lookups,hotspot_lookups,hotspots_geogs,hotspots_descriptions,bh350eef_crime_counts,beahiv_geo_lookups,beahiv_lookups,bh350eef_geogs,bh350eef_descriptions,bh350eef_osm_landuse_lookup,bh350eef_osm_buildings_lookup,bh350eef_oa21,bh350eef_oac,lsoa21cd_oac transform;
    class h3_retail_centres_lookup,hotspots_retail_centre_lookup,bh350eef_retail_centre_lookup deprecated;
```

Each extract node writes `<name>.parquet`; the **transform** phase turns those into the per-cell
aggregation parquet, one per relation. Those parquet are the build's output — a consumer joins the
counts to the `*_geogs` on `spatial_id` and the ONS boundary tables by code. The `streetlight_counts`
transform step aggregates the `streetlights` extract into a per-cell `h3r9_streetlight_counts` (count of
street lights per resolution-9 cell, keyed by `spatial_id`).

The `buildings` extract itself spatially joins each footprint to the 2021 output areas, tagging it with
`oa21cd` (the OA21 code) of the OA containing its **centroid** (a LEFT join, so a footprint whose
centroid falls outside every OA — e.g. Scotland or offshore structures — is kept with a null
`oa21cd` rather than dropped). The same centroid is also indexed to a cell on **each grid** —
`h3r9_id` (lowercase hex) and `bh350eef_id` (the encoded cell id) — so the raw layer joins
straight onto either crime grid, `h3r9_geogs` or `bh350eef_geogs`. Alongside
the premise/use classification each footprint carries its size: `premise_floor_count` (number of floors;
kept verbatim as text since a premise whose floor count varies across its footprint carries a comma-list,
e.g. `"1,2"`), `premise_area` (footprint area, m²) and `gross_area` (total floor area, m² — footprint ×
floors where known).

Likewise the `building_counts` transform step aggregates the `buildings` extract (Verisk UKBuildings
footprints) into `h3r9_building_counts` — the `building_count` and `floor_area` per resolution-9 cell
**split by `map_simple_use`** (Residential / Non Residential / Mixed Use), keyed by `spatial_id`.
`floor_area` is the total floor area in m² (`gross_area`, falling back to the footprint `premise_area`
where the floor count is unknown), with a Mixed Use building's halved — it is taken as 50-50 residential
and non-residential, as in `population_counts`. The intended measures are the count for residential
buildings and the floor area for non-residential ones, whose sizes vary too much for a count to say
much. Each building is
placed by its footprint centroid — the point its `h3r9_id` / `bh350eef_id` are derived from — and
every cell holding a building is counted, on both grids alike (≈83% of footprints fall in a cell that
also carries a crime, and the rest are counted too, with no `*_geogs` row to join to). The per-cell
counts are the useful form for a consumer; the raw `buildings` layer is tens of millions of polygons.

Two attribute-only extracts hold the Census 2021 populations per 2021 output area, both keyed by
`spatial_id` (the OA21 code). `workplace_population` is the **WP001** count (nomis bulk download): the
workplace population is an estimate of the usually resident population aged 16 years and over, working
in an area. It includes people who work mainly at or from home, or do not have a fixed place of work,
in their area of usual residence. `residential_population` is the **TS001** count of usual residents
(nomis API, table `NM_2021_1`; needs a free `NOMIS_API_KEY`), split by residence type into
`household_population` and `communal_population`. A usual resident is anyone who, on Census Day
(21 March 2021), was in the UK and had stayed or intended to stay in the UK for a period of 12 months
or more, or had a permanent UK address and was outside the UK and intended to be outside the UK for
less than 12 months.

The `population_counts` transform step disaggregates both onto the crime grid as
`h3r9_population_counts` (one row per res-9 cell: `spatial_id`, `residential_population`,
`workplace_population`). Each OA's populations are first assigned to that OA's buildings pro rata to a
use weight — the workplace population to **Non Residential** (×1.0) and **Mixed Use** (×0.5) buildings,
further scaled by total floor area (`gross_area`, falling back to the footprint `premise_area` where the
floor count is unknown); the residential population (households + communal establishments) to
**Residential** (×1.0) and **Mixed Use** (×0.5) buildings irrespective of their size — one share per
residential building, half a share per mixed-use one, which sits 50-50 in both pools — then the
per-building assignments are grouped by the building's `h3r9_id` and summed. WP001 counts people who
work mainly at or from home (or have no fixed workplace) in their home OA, so about 12% of OAs have a
workplace population but only Residential buildings; there the workplace population is shared by the
residential weights instead of being dropped. Both populations are conserved onto the grid except where
they cannot be assigned (an OA with no buildings, an OA with only Non Residential buildings for its
residents, or a building whose centroid falls in no OA) — on the current extract 99.9% of each lands;
the step reports the allocated share of each source total. It is bundled in the default minimal DB
(skipped if any of its three input extracts was absent).

> **Possible enhancement:** the fallback only fires where an OA has *no* workplace building, so in a
> mixed OA its home workers still go to the shops and offices. Census 2021 TS058 (distance travelled
> to work, nomis `NM_2075_1`, per OA of residence) counts "works mainly from home" and "no fixed place /
> offshore / outside the UK", which WP001 places in the home OA; subtracting them from WP001 and
> allocating them by the residential weights would place home workers everywhere. Caveat: Census Day
> (21 March 2021) fell in lockdown — 8.7M of 27.8M workers in England & Wales worked mainly from home —
> so either way the 2021 split overstates home working relative to today.

> **TODO:** now that the `buildings` extract carries `h3r9_id` per footprint, `h3r9_building_counts` may
> be surplus to requirements — a consumer can aggregate the counts directly from `buildings` by
> `h3r9_id` / `map_simple_use`. Consider dropping the transform (and its bundled table) once nothing
> depends on the pre-aggregated form.

The OpenStreetMap extract comes as two tables, each with one row per OSM way or relation (`osm_id`:
`way/123`, `relation/456`) and its BNG polygon. `osm_buildings` holds every polygon with a `building` tag
other than `building=no`: about 80% of the rows but under 2% of the area. `osm_landuse` holds the rest.
The two are aggregated differently: land-use polygons nest and overlap, so a per-cell share needs their
union, while building footprints barely overlap and the shops, offices and amenities drawn on them can be
counted. Both are read from Geofabrik's England and Wales PBFs with
[QuackOSM](https://github.com/kraina-ai/quackosm), which assembles polygons from closed ways and
multipolygon relations. A polygon is kept if it has a `landuse`, `leisure`, `amenity`, `building`, `shop`
or `office` tag, a land-cover `natural` value (wood, scrub, water, ...), a `railway` or `public_transport`
value of `station` or `platform`, or marks a pedestrian area (`highway=pedestrian|footway` mapped as an
area, `area:highway=pedestrian|footway`, `place=square`). Roads are left out (OS Open Roads is the road
network), and so are `amenity=parking_space` bays (the car park around them is kept) unless they also
carry another of those keys. Each key is a column holding the raw tag value, and a polygon may have
several (`leisure=park` with `landuse=grass`, `building=retail` with `shop=supermarket`), so the category
a polygon counts towards is decided in the transform. So is the train-station rule: most station
buildings are only `building=yes` or a `building=roof` shed, found by the platforms they touch (in
`osm_landuse`), and `layer`, `level`, `tunnel` and `location` are kept so underground platforms can be
left out. Both tables also carry `name` and `area_m2`. The PBFs are cached under their dated Geofabrik
names (`england-261108.osm.pbf`), and the newest is used until `--force-download` fetches the current
snapshot. QuackOSM caches its parse in `raw/quackosm`. Rebuild both tables together, so they come from
the same snapshot.

`poi` comes from the same QuackOSM parse: every OSM **node** (points only) whose `amenity`, `shop`, `office` or
`leisure` tag puts it in one of `poi.CATEGORIES` — `alcohol` (pub, bar, nightclub, biergarten), `restaurant`,
`food` (cafe, fast food, food court, ice cream), `shop` (any `shop=*` but vacant/disused, plus pharmacies),
`office`, `gambling`, `adult`, `market`, `hospital`, `police`, `atm` and `parking` (car parks mapped as a point;
individual `parking_space` bays are excluded). The first matching category wins, and the raw `amenity`, `shop`,
`office` and `leisure` values are kept alongside `name`, `brand`, `postcode` and `opening_hours`. A venue mapped as
its building or site is a polygon, not a POI: it is in `osm_buildings` or `osm_landuse` with the same tags. This
replaced Overture Maps places (see JOURNAL.md).

OSM coverage of the `streetlights` and `cctv` layers is uneven — see
[Data-quality caveats](#data-quality-caveats) below.

### OAC on the BEAHIV grid

The `oac` extract group has four attribute-only tables. `oac` (the label per OA) and `oac_classification`
(the names per code) are manual GeoDS downloads. `oac_features` (each E&W OA's 60 classification inputs,
asinh + range-standardised) and `oac_centroids` (the k-means centroid of every supergroup, group and
subgroup, one row per code) are both downloaded from the safer-streets fork of the final OAC repository,
pinned to one commit in `config/data_sources.json`.

The published E&W labels are the interim Preview OAC's, copied unchanged into the final OAC, so the
centroids are the Preview's (vendored unchanged in the fork from
[jakubwyszomierski/OAC2021-2](https://github.com/jakubwyszomierski/OAC2021-2)) and the fork's E&W feature
rows were replaced with the Preview inputs: upstream's own E&W inputs were recalculated after
the clustering and reproduce only 70–81% of the published subgroups, depending on the rule
([safer-streets/Output_Area_Classification#1](https://github.com/safer-streets/Output_Area_Classification/issues/1)).

The `beahiv_oac` transform step puts the classification on the BEAHIV grid, for every cell an output area
touches (~1.44m cells from the `bh350eef` extract, not just the crime cells the other BEAHIV steps use):

- `bh350eef_oa21` — one row per (cell, OA): `spatial_id`, `oa21cd`, `overlap_area`, the m² of the OA
  inside the cell, `residential_buildings`, the number of Verisk `buildings` classed Residential or
  Mixed Use whose footprint centroid lies in both the cell and the OA, and `residents`, the estimated
  people living in them: `residential_buildings` times the OA's occupancy (its `residential_population`
  usual residents, household and communal, divided by all its residential buildings).
- `bh350eef_oac` — one row per cell with a home in it (~549k): `spatial_id`, its OAC subgroup `code`
  (decode it with `oac_classification`; the group and supergroup are prefixes), `diversity`, `n_oa` (the
  number of OAs with homes in the cell) and `embedding`, the cell's vector as a 60-element float32 array.

A cell's vector is the weighted mean of its OAs' features, classified **top-down** against
`oac_centroids`: the nearest supergroup, then the nearest group within it, then the nearest subgroup
within that. This is how the published labels were made, and on the OA features it reproduces every
published E&W label; the step checks that against `oac` when that table is present and fails if any label
differs. `diversity` uses the vectors only, not labels: the weighted mean pairwise distance between the
cell's OA vectors (0 for a cell inside one OA).

The weights are the estimated `residents`, so an OA counts by the people it has in the cell, not by its
land. Scaling each home by its OA's occupancy means a home in an OA of large households counts for more
than one in an OA of single-person flats. Communal residents (care homes, student halls, prisons) are
included but mostly live in buildings not tagged Residential, so they inflate the occupancy of their OA's
ordinary homes. Verisk's `Institutional accommodation` class is too patchy to place them (see
[JOURNAL.md](JOURNAL.md)). Area weights would treat an OA's population as spread evenly over it, so a
cell overlapping only the empty part of an OA (e.g. a care home's grounds) would take on its full character. The OAC
describes residents, so an OA with no homes in the cell takes no part in it, and a cell with no homes at
all (~62% of them) has no OAC: no row in `bh350eef_oac`, though its overlaps stay in `bh350eef_oa21`. The
weights need the `buildings` extract (Verisk, a licensed manual download) and `residential_population`
(nomis, needs `NOMIS_API_KEY`): with the OAC inputs present but either of those missing, the step fails.

`embedding` is there for similarity search, e.g. with DuckDB's `vss` HNSW index. Parquet has no fixed-size
array type, so the column reads back from the parquet as `FLOAT[]`; cast it before building an index:

```sql
CREATE TABLE cells AS
SELECT spatial_id, embedding::FLOAT[60] AS embedding FROM read_parquet('…/bh350eef_oac.parquet');
CREATE INDEX cells_cosine ON cells USING HNSW (embedding) WITH (metric = 'cosine');
```

The `lsoa_oac` transform step (`--grid ons`) does the same per LSOA. `lsoa21cd_oac` has one row per LSOA
with `spatial_id` (the LSOA21 code), `code`, `diversity`, `n_oa` and `embedding`. `embedding` is the mean of
the LSOA's OA vectors, weighted by each OA's usual residents in `residential_population` (household and
communal alike, so care homes and student halls count). Like `bh350eef_oac`'s it is a 60-element float32
array, cast to `FLOAT[60]` after reading the parquet. `code` is that mean classified top-down, so it is the class of the LSOA's average OA:
in a mixed LSOA it can be a class none of its OAs has. `diversity`, an indication of how homogeneous each
LSOA is, is the population-weighted mean distance between the LSOA's distinct pairs of OAs on the same
vectors, and 0 for an LSOA of one OA. An LSOA holds whole OAs (about 5 on average), so it differs from the
cell step in two ways:

- OAs are weighted by population rather than residential buildings, in the mean and the diversity. An OA
  lies wholly inside its LSOA, so its census population is exactly the people it contributes; no proxy is
  needed. The step fails if the OAC inputs are present but `residential_population` (which needs
  `NOMIS_API_KEY`) isn't.
- It averages over distinct pairs, dividing the weighted pair sum by 1 − Σwᵢ². Including each OA paired
  with itself (right for a cell's partial OAs) would scale the result by roughly (n−1)/n, so LSOAs with
  more OAs would score higher for the same spread.

OA → LSOA comes from the boundary layers (each OA's inner point in the LSOA layer), so the few coastal OAs
whose point misses every LSOA are left out of `n_oa`.

Geometry is British National Grid (EPSG:27700) by convention; the DuckDB GeoParquet writer tags it
`OGC:CRS84`, which is stripped to a bare `GEOMETRY` when the transform imports it (the coordinates are
the contract).

Polygon overlaps are areas in m² (planar BNG), never percentages or fractions: `overlap_area` in the
lookups and the `bh350eef` extract, `{prefix}_overlap_area` in `*_geogs`, and `urban_overlap_area` /
`suburban_overlap_area` / `greenspace_area` in `*_descriptions`. A percentage leaves open whether it is of the cell or of the polygon; divide by `cell_area` for the share of the cell.

## Datasets

One module per dataset under [src/safer_streets_tooling/extract/](src/safer_streets_tooling/extract/),
each exposing a `DATASET` (or `DATASETS` where one module yields several, e.g. the boundary group). Required datasets abort the build if
they can't be produced; optional ones are best-effort and skipped (the H3 transforms tolerate their
absence). Registry order respects `depends_on`:

| Dataset(s) | Module | Required? | Depends on |
| ---------- | ------ | --------- | ---------- |
| `crime_data` | [crime.py](src/safer_streets_tooling/extract/crime.py) | yes | — |
| `crime_coverage` | [crime.py](src/safer_streets_tooling/extract/crime.py) | no | `crime_data` (counts per force × month × crime type, zero-filled so reporting gaps show; forces from the police.uk API, so absent ones such as GMP are included) |
| 5 ONS boundary tables | [boundaries.py](src/safer_streets_tooling/extract/boundaries.py) | yes | — |
| `open_greenspace` | [greenspace.py](src/safer_streets_tooling/extract/greenspace.py) | no | — |
| `land_cover` | [land_cover.py](src/safer_streets_tooling/extract/land_cover.py) | no | — |
| `osm_landuse`, `osm_buildings` | [osm_landuse.py](src/safer_streets_tooling/extract/osm_landuse.py) | no | `osm_buildings` on `osm_landuse` — not for its parquet, but so it reuses the QuackOSM parse rather than running a second one at the same time |
| `buildings` | [buildings.py](src/safer_streets_tooling/extract/buildings.py) | no | `output_areas_2021` (OA `oa21cd` for each footprint) |
| `retail_centres` | [retail_centres.py](src/safer_streets_tooling/extract/retail_centres.py) | no | — |
| `open_roads` | [roads.py](src/safer_streets_tooling/extract/roads.py) | no | — |
| `poi` | [poi.py](src/safer_streets_tooling/extract/poi.py) | no | `osm_landuse` — not for its parquet, but so it reuses the QuackOSM parse |
| `naptan` | [naptan.py](src/safer_streets_tooling/extract/naptan.py) | no | — (national rail stop types `RLY`/`RPL`/`RSE` are dropped; rail is represented by `station_usage`) |
| `station_usage` | [station_usage.py](src/safer_streets_tooling/extract/station_usage.py) | yes | — (ORR Table 1410 has no coordinates; stations are located by CRS code against NaPTAN's rail XML, fetched by the extractor itself rather than read from the `naptan` parquet) |
| `food_outlets` | [food_outlets.py](src/safer_streets_tooling/extract/food_outlets.py) | no | — |
| `streetlights` | [streetlights.py](src/safer_streets_tooling/extract/streetlights.py) | no | — |
| `cctv` | [cctv.py](src/safer_streets_tooling/extract/cctv.py) | no | — |
| `schools` | [schools.py](src/safer_streets_tooling/extract/schools.py) | no | `open_roads` (walk-isochrone network). Only schools that take pupils aged 13+ (GIAS `statutoryhighage > 12`) are kept, Welsh schools are filtered by name instead — see [Welsh schools](#welsh-schools-are-filtered-by-name) |
| `imd_scores_pct` | [imd.py](src/safer_streets_tooling/extract/imd.py) | no | `local_authority_districts` (Welsh LA-name→code lookup) |
| `oac`, `oac_classification`, `oac_features`, `oac_centroids` | [oac.py](src/safer_streets_tooling/extract/oac.py) | no | — (the labels and names are manual GeoDS downloads; the features and centroids are downloaded — see [OAC on the BEAHIV grid](#oac-on-the-beahiv-grid)) |
| `workplace_population` | [workplace_population.py](src/safer_streets_tooling/extract/workplace_population.py) | no | — |
| `residential_population` | [residential_population.py](src/safer_streets_tooling/extract/residential_population.py) | no | — |
| `bh350eef` | [bh350eef.py](src/safer_streets_tooling/extract/bh350eef.py) | no | `police_force_areas` (the grid is derived from the force boundaries) |
| `hotspots` | [hotspots.py](src/safer_streets_tooling/extract/hotspots.py) | no | — |

## Data-quality caveats

### OSM coverage: `streetlights` & `cctv`

Both layers are sourced from OpenStreetMap and inherit its uneven, volunteer-driven coverage:

- **`streetlights`** — Overture Maps `base/infrastructure`, `subtype = transportation` /
  `class = street_lamp` (OSM `highway=street_lamp`), streamed from S3.
- **`cctv`** — OSM `man_made=surveillance` nodes, via the Overpass API.

OSM tagging of street furniture is **comprehensive in some areas and sparse or entirely absent in
others** — coverage tends to arrive via occasional bulk imports (a council's asset inventory, a local
mapping party) rather than organic, nationwide surveying. So `streetlights`, `cctv` and the derived
`h3r9_streetlight_counts` are best read as a **presence / indicative** signal, **not** a complete or
authoritative inventory.

Concretely, the England & Wales `streetlights` extract holds ~129k lamps spread across only ~13.7k
distinct resolution-9 cells (out of ~1.4M land cells), heavily clustered in a handful of well-mapped
areas. Most cells report zero not because they are unlit but because nobody has tagged their lighting.
This was checked against the raw Overture release — the extract row count matches Overture exactly, and
the BNG reprojection and H3-cell assignment are both correct — so the sparsity is a **source-data
limitation, not a pipeline bug**.

**Authoritative alternative (OS).** For a complete national inventory the authoritative source is
Ordnance Survey — the OS NGD street-lighting collection (`trn-fts-streetlight-1`, Transport theme /
street furniture), which requires a keyed OS Data Hub / NGD API subscription. We should switch
`streetlights` over to the OS dataset **once (a) it can be located and accessed under our OS licence
and (b) that licence permits us to publish the aggregate `h3r9_streetlight_counts` we derive from it**
(per-cell counts, not the raw point locations). Until then the OSM/Overture layer stands as an
indicative placeholder. The same OS caveat applies to `cctv`, for which there is no comparable
authoritative national feed — it remains indicative only.

### Welsh schools are filtered by name

`schools` keeps only schools with a secondary cohort (some pupils aged 13+), using GIAS
`statutoryhighage`. GIAS records Welsh schools as "Welsh establishment", with no phase and no age range,
so in Wales a school is dropped when its name marks it as a primary or nursery, in English or Welsh
(`WELSH_PRIMARY_NAME_PATTERN` in [schools.py](src/safer_streets_tooling/extract/schools.py)). Checked
against the Welsh Government's own sector labels, this drops about 720 of the roughly 1,070 Welsh
primaries and nurseries and no secondary, middle or special school. The other ~350 are named only
for their place (e.g. "Ysgol Melyd") and are kept, so Welsh cells still show somewhat more schools than
comparable English ones. The Welsh Government's maintained-schools list (DataMap Wales) gives each
school's sector and would close the gap.

## Transform steps

One module per step under [src/safer_streets_tooling/transform/](src/safer_streets_tooling/transform/),
each exposing a `STEP`. Each step writes the relations it produces out as parquet under
`data_dir()/transform`; a step whose outputs already exist is skipped unless `--all`. A step with
`default=False` (marked *opt-in* below) is left out of every build unless code names it in
`build_all(..., include=...)`; its dependents then build without it. Registry order respects `depends_on`:

| Step | Module | `--grid` | Outputs | Depends on |
| ---- | ------ | -------- | ------- | ---------- |
| `crime_counts` | [crime_counts.py](src/safer_streets_tooling/transform/crime_counts.py) | `h3` | `h3r{res}_crime_counts`, `{key}_crime_counts` (per ONS geography) | — |
| `streetlight_counts` | [streetlight_counts.py](src/safer_streets_tooling/transform/streetlight_counts.py) | `h3` | `h3r9_streetlight_counts` | — |
| `building_counts` | [building_counts.py](src/safer_streets_tooling/transform/building_counts.py) | `h3` | `h3r9_building_counts` (count + floor area by `map_simple_use`) | `crime_counts` |
| `population_counts` | [population_counts.py](src/safer_streets_tooling/transform/population_counts.py) | `h3` | `h3r9_population_counts` | — |
| `road_intersection_counts` | [road_intersection_counts.py](src/safer_streets_tooling/transform/road_intersection_counts.py) | `h3` | `h3r{res}_road_intersection_counts` | `crime_counts` |
| `geo_lookups` | [geo_lookups.py](src/safer_streets_tooling/transform/geo_lookups.py) | `h3` | *(none — `h3r{res}_{key}_lookup` stays in memory, folded into `h3r{res}_geogs`)* | `crime_counts` |
| `overlap_lookups` | [overlap_lookups.py](src/safer_streets_tooling/transform/overlap_lookups.py) | `h3` | `h3r{res}_{name}_lookup` | `crime_counts` |
| `retail_centre_lookups` *(deprecated, opt-in)* | [retail_centre_lookups.py](src/safer_streets_tooling/transform/retail_centre_lookups.py) | `h3` | `h3r{res}_retail_centre_lookup` | `crime_counts` |
| `geogs` | [geogs.py](src/safer_streets_tooling/transform/geogs.py) | `h3` | `h3r{res}_geogs` (+ `retail_centre_id` / `retail_centre_distance` when the retail lookup is included) | `crime_counts`, `geo_lookups`, `overlap_lookups`, `retail_centre_lookups` |
| `hotspot_counts` | [hotspot_counts.py](src/safer_streets_tooling/transform/hotspot_counts.py) | `ho` | `hotspots_crime_counts`, `hotspots_{streetlight,building,population,road_intersection}_counts` | — |
| `hotspot_geo_lookups` | [hotspot_geo_lookups.py](src/safer_streets_tooling/transform/hotspot_geo_lookups.py) | `ho` | *(none — `hotspots_{key}_lookup` stays in memory, folded into `hotspots_geogs`)* | — |
| `hotspot_lookups` | [hotspot_lookups.py](src/safer_streets_tooling/transform/hotspot_lookups.py) | `ho` | `hotspots_{name}_lookup` | — |
| `hotspot_retail_centre_lookups` *(deprecated, opt-in)* | [hotspot_retail_centre_lookups.py](src/safer_streets_tooling/transform/hotspot_retail_centre_lookups.py) | `ho` | `hotspots_retail_centre_lookup` | — |
| `hotspot_geogs` | [hotspot_geogs.py](src/safer_streets_tooling/transform/hotspot_geogs.py) | `ho` | `hotspots_geogs` | `hotspot_geo_lookups`, `hotspot_lookups`, `hotspot_retail_centre_lookups` |
| `hotspot_descriptions` | [hotspot_descriptions.py](src/safer_streets_tooling/transform/hotspot_descriptions.py) | `ho` | `hotspots_descriptions` (as `bh350eef_descriptions`, without `school`) | `hotspot_lookups`, `hotspot_geogs` |
| `beahiv_counts` | [beahiv_counts.py](src/safer_streets_tooling/transform/beahiv_counts.py) | `beahiv` | `bh350eef_crime_counts`, `bh350eef_{streetlight,building,population,road_intersection}_counts` | — |
| `beahiv_geo_lookups` | [beahiv_geo_lookups.py](src/safer_streets_tooling/transform/beahiv_geo_lookups.py) | `beahiv` | *(none — `bh350eef_{key}_lookup` stays in memory, folded into `bh350eef_geogs`)* | `beahiv_counts` |
| `beahiv_lookups` | [beahiv_lookups.py](src/safer_streets_tooling/transform/beahiv_lookups.py) | `beahiv` | `bh350eef_{name}_lookup` | `beahiv_counts` |
| `beahiv_retail_centre_lookups` *(deprecated, opt-in)* | [beahiv_retail_centre_lookups.py](src/safer_streets_tooling/transform/beahiv_retail_centre_lookups.py) | `beahiv` | `bh350eef_retail_centre_lookup` | `beahiv_counts` |
| `beahiv_geogs` | [beahiv_geogs.py](src/safer_streets_tooling/transform/beahiv_geogs.py) | `beahiv` | `bh350eef_geogs` | `beahiv_counts`, `beahiv_geo_lookups`, `beahiv_lookups`, `beahiv_retail_centre_lookups` |
| `beahiv_descriptions` | [beahiv_descriptions.py](src/safer_streets_tooling/transform/beahiv_descriptions.py) | `beahiv` | `bh350eef_descriptions` (`short_location`, `description` + the named components, including `retail_centre`) | `beahiv_lookups`, `beahiv_geogs` |
| `beahiv_osm_landuse` | [beahiv_osm_landuse.py](src/safer_streets_tooling/transform/beahiv_osm_landuse.py) | `beahiv` | `bh350eef_osm_landuse_lookup` (`spatial_id`, `osm_id`, `overlap_area`, `category`) | `beahiv_counts` |
| `beahiv_osm_buildings` | [beahiv_osm_buildings.py](src/safer_streets_tooling/transform/beahiv_osm_buildings.py) | `beahiv` | `bh350eef_osm_buildings_lookup` (`spatial_id`, `osm_id`, `overlap_area`, `category`) | `beahiv_counts` |
| `beahiv_oac` | [beahiv_oac.py](src/safer_streets_tooling/transform/beahiv_oac.py) | `beahiv` | `bh350eef_oa21` (`spatial_id`, `oa21cd`, `overlap_area`, `residential_buildings`, `residents`), `bh350eef_oac` (`spatial_id`, `code`, `diversity`, `n_oa`, `embedding`) — every cell an OA touches (the OAC only where it has homes), not just the crime cells; see [OAC on the BEAHIV grid](#oac-on-the-beahiv-grid) | — |
| `lsoa_oac` | [lsoa_oac.py](src/safer_streets_tooling/transform/lsoa_oac.py) | `ons` | `lsoa21cd_oac` (`spatial_id`, `code`, `diversity`, `n_oa`, `embedding`) — each LSOA's population-weighted mean OAC vector and its class, and the population-weighted mean OAC distance between its distinct pairs of OAs; see [OAC on the BEAHIV grid](#oac-on-the-beahiv-grid) | — |

### Spatial units

The transform aggregates onto three grids, all keyed by `spatial_id`. Each is a `Grid` family — the
values of `data transform --grid`, repeatable, all three by default:

| Unit | `--grid` | `key` | Cells | Cell area | `spatial_id` |
| ---- | -------- | ----- | ----- | --------- | ------------ |
| H3, per resolution in `H3_RESOLUTIONS` (currently `[9]`) | `h3` | `h3r{res}` | the cells carrying crimes, from `h3r{res}_crime_counts` | `h3_cell_area` (geodesic, m²) | the cell's canonical hex string (`VARCHAR`) |
| Home Office hotspot hexes | `ho` | `hotspots` | every polygon in the `hotspots` extract | `ST_Area` of the polygon (m²) | the supplied hex id (`VARCHAR`) |
| [BEAHIV](https://github.com/safer-streets/beahiv) 350m edge-to-edge flat equal-area hexes | `beahiv` | `bh350eef` | the cells carrying crimes, from `bh350eef_crime_counts` | `√3/2·d²` — a constant, the grid being equal-area (planar m²) | the encoded cell id (`BIGINT`) |

A [`SpatialUnit`](src/safer_streets_tooling/transform/base.py) holds what the per-cell SQL varies on
(the `key` that names its relations, the subquery yielding each cell's `spatial_id` + BNG `cell_geom`,
and its area expression), so `geo_lookups` / `overlap_lookups` / `retail_centre_lookups` / `geogs` each
have one `build_unit` that all three step families call. The counts differ more — placing a *point* in
an H3 cell is an id lookup, in a hotspot hex a point-in-polygon join, in a BEAHIV cell arithmetic on
its BNG coordinates — so each counts module carries a `build_hotspots` alongside its H3 `build`
(`hotspot_counts` wires them together), and `beahiv_counts` is its own step.

Every step declares its family in the `grid` field of its `TransformStep`, and no step depends on one
in another family (checked at import), so `--grid` can build any subset: the unselected steps are left
out of the pipeline entirely and their parquet on disk are untouched. The H3 resolutions are not a CLI
knob — they are a property of the H3 gridding, taken from `H3_RESOLUTIONS`.

#### Why BEAHIV as well as H3

Flat-topped cells 350 m edge-to-edge (a side of 350/√3 ≈ 202.07 m) give a cell of ~0.106 km², within a
percent of an H3 resolution-9 cell, so
`bh350eef_geogs` and `h3r9_geogs` are the same attributes over comparable cells on identical data —
which is the point: it makes the two griddings comparable rather than replacing one with the other.
BEAHIV is natively EPSG:27700 and exactly equal-area there, where H3 cells vary in area and are
reprojected from WGS-84. `bh350eef_geogs` carries the same columns in the same order as
`h3r9_geogs`; only `spatial_id`'s type differs, since the two indexings identify a cell differently.

The BEAHIV grid parameters live once in
[beahiv_grid.py](src/safer_streets_tooling/beahiv_grid.py) — the extract that tiles England & Wales and
the transform that counts onto it must agree on the size, measure (edge-to-edge) and orientation, or they
produce two disjoint grids that still join without error. The grid key `bh350eef` — size, `ee`
edge-to-edge, `f` flat — is derived from all three, so changing any of them renames every table on the
grid rather than silently redefining what an existing name means.

`spatial_id` is a plain `BIGINT`: every beahiv cell id is below 2**52, so every one of them fits a
signed 64-bit column (and survives a float64 exactly) and `int(spatial_id)` is what beahiv's `decode` takes. DuckDB has no
function that decodes one, so the cell geometry comes from a vectorised (`type="arrow"`) UDF over
beahiv's `centroid` plus constant vertex offsets — every cell of a given size, measure and orientation is
the same hexagon translated. Counting uses the matching encoder, `bng_to_cell`, rather than
`lonlat_to_cell`: the crime points are already BNG, and pyproj called from DuckDB's worker threads
segfaults the process.

## Table catalogue (`index.parquet`)

Every command that (re)builds parquet (`extract` / `transform` / `build`) rewrites
`data_dir()/index.parquet` (also available standalone as `data index`): one row per parquet
under `extract/` and `transform/`, with its `phase`, `name`, a one-line `description`, its
`n_rows` / `n_columns` / `columns` schema summary, a `has_geometry` flag, a `local_only` flag and
`last_modified` — the
parquet's mtime (UTC), i.e. when the table was last built (`sync` preserves it across machines). The
descriptions come from
the registries — `Dataset.description` (extract) and `TransformStep.description` (transform) — which are
**required** (validated at import), so every shareable table in the catalogue is described. Keep those
fields current when a table changes and the catalogue follows.

`local_only` is `is_local_only(name)` — the same predicate `sync` filters on, so the flag cannot drift
from what actually reaches the container. The catalogue covers every table that was built and the flag
says which of them exist on this machine only, so a consumer reading the index from the blob container
can tell a table it will not find there from one that was never built (see
[What never syncs](#what-never-syncs)). A flagged row's `description` is left **blank**: the catalogue
travels and the description is the one field that says what the table *is*, so the row records only
that the table exists and is not in the container.

## Key modules

Source lives in [src/safer_streets_tooling/](src/safer_streets_tooling/):

| File | Role |
| ---- | ---- |
| [data_pipeline.py](src/safer_streets_tooling/data_pipeline.py) | `data` CLI: `extract` / `transform` / `build` / `index` / `sync` commands |
| [index.py](src/safer_streets_tooling/index.py) | `build_index`: writes `index.parquet` cataloguing every extract + transform table (name, description, schema) |
| [local_only.py](src/safer_streets_tooling/local_only.py) | `is_local_only`: which tables stay local — the hotspot family, excluded from `sync` and flagged in `index.parquet` |
| [extract/pipeline.py](src/safer_streets_tooling/extract/pipeline.py) | Concurrent extract phase: `DatasetExtractNode`, `build_pipeline`, `run_extract` |
| [transform/pipeline.py](src/safer_streets_tooling/transform/pipeline.py) | Concurrent transform phase: `TransformNode`, `build_pipeline`, `build_all` |
| [async_pipeline.py](src/safer_streets_tooling/async_pipeline.py) | DAG runner over `AsyncNode`s (`graphlib.TopologicalSorter` + `asyncio.gather`) |
| [async_node.py](src/safer_streets_tooling/async_node.py) | `AsyncNode` base: derives `dependency_ids` from `execute`'s kwonly args; `__call__` captures exceptions as `Err` |
| [result.py](src/safer_streets_tooling/result.py) | `Result[T]` / `Ok` / `Err` (`unwrap`, `is_ok`, `is_err`) |
| [extract/base.py](src/safer_streets_tooling/extract/base.py) | `Dataset` spec + `ExtractContext` |
| [extract/__init__.py](src/safer_streets_tooling/extract/__init__.py) | Ordered `DATASETS` registry + `BY_NAME` + dependency validation |
| [extract/_common.py](src/safer_streets_tooling/extract/_common.py) | `download`, `extract_cached`, `rename_geom_column`, `write_geoparquet`, `read_geoparquet` |
| [transform/base.py](src/safer_streets_tooling/transform/base.py) | `TransformStep` + `SpatialUnit` + `Grid` specs, `H3_RESOLUTIONS` / `h3_unit`, `create_clause` / `table_exists` helpers |
| [transform/hotspots.py](src/safer_streets_tooling/transform/hotspots.py) | The hotspot-hex unit: `HOTSPOT_UNIT`, `available`, `placed_points` (point-in-hex join) |
| [transform/beahiv.py](src/safer_streets_tooling/transform/beahiv.py) | The BEAHIV unit: `BEAHIV_UNIT`, `available`, `register_udfs` (cell encode + centre decode) |
| [beahiv_grid.py](src/safer_streets_tooling/beahiv_grid.py) | The BEAHIV grid's size / measure / orientation / key / cell area, shared by the extract and the transform |
| [transform/__init__.py](src/safer_streets_tooling/transform/__init__.py) | Ordered `STEPS` registry + `BY_NAME` + dependency validation |

## Usage

```bash
uv sync
uv run data build                       # extract any missing parquet, then transform
uv run data extract                     # (re)build only missing parquet intermediates
uv run data extract --list              # list the datasets (the names --only takes), whether each is cached; extracts nothing
uv run data extract --only schools      # refresh one dataset (reads open_roads.parquet from cache)
uv run data extract --force-download    # re-fetch every source and rebuild
uv run data transform                   # (re)build every grid's aggregation parquet from the extract parquet
uv run data transform --grid beahiv     # …only the BEAHIV grid (repeatable: --grid h3 --grid ho --grid beahiv)
uv run data index                       # (re)write index.parquet by hand (extract/transform/build do this too)
uv run data sync                        # upload the extract + transform parquet to Azure Blob (phase2)
uv run data sync --update newer         # two-way: upload if local newer, download if remote newer
```

To get started quickly, just sync your `SAFER_STREETS_DATA_DIR` with the cloud (credentials needed):

```sh
uv run data sync --update newer         # two-way: upload if local newer, download if remote newer
```

and query the parquet directly with an in-memory DuckDB (locally, or straight from the blob container
without syncing at all) — the consumer workflow.

`data sync` reconciles every `*.parquet` under `data_dir()/extract` and `data_dir()/transform` — plus
the root `index.parquet` catalogue — with the
`phase2` container, keyed by path relative to `data_dir()` (e.g. `extract/crime_data.parquet`). The
account URL comes from the `SAFER_STREETS_BLOB_STORAGE` env var and authentication uses a service
principal (`AZURE_*` credentials); see `safer_streets_core.file_storage`. A blob absent remotely is
always uploaded; for one that exists on both sides `--update` decides:

- `ignore` *(default)* — upload-only; skip blobs that already exist
- `newer` — **two-way**: upload if the local file is newer, download if the remote blob is newer (and
  pull down blobs that exist only remotely). After each transfer the local mtime is aligned to the
  remote's so repeated runs don't ping-pong.
- `different` — upload-only; overwrite if the md5 sums differ
- `force` — upload-only; always overwrite

### What never syncs

The Home Office hotspot hexes are supplied in confidence, so neither they nor anything derived from
them may reach the shared container. [local_only.py](src/safer_streets_tooling/local_only.py) holds that
rule as a set of spatial-unit keys (currently just `hotspots`) and matches any table named after one —
the bare key (`hotspots`), the `hotspots_*` prefix (`hotspots_geogs`, `hotspots_lad24cd_lookup`, …) and
the `*_hotspots` suffix (`hotspots_crime_counts`, `hotspots_building_counts`, …). Because the whole
family is named off the unit key, a hotspot step added later is excluded without editing anything.

The exclusion applies under **every** `--update` policy and in **both** directions: a matching local
parquet is never uploaded, and a matching blob is never downloaded (so a copy from before this rule
existed cannot be pulled back onto a machine, nor re-uploaded from there). Each run prints what it held
back. `index.parquet` still catalogues these tables, marked `local_only` and with a blank `description`
— the catalogue does travel, so their names, row counts and column names do reach the container even
though no row data and no description ever does.

`sync` never deletes, so blobs uploaded before the exclusion existed are still in the container; a run
lists any it finds under a `local-only blob(s) already in phase2` warning, to be removed by hand.

## Adding a dataset

1. Write a module under `src/safer_streets_tooling/extract/` exposing a `DATASET = Dataset(...)`
   whose `extract(ctx)` writes `ctx.parquet(name)` (use `_common.write_geoparquet`). Give it a one-line
   `description` (required — surfaced in `index.parquet`).
2. Register it in `src/safer_streets_tooling/extract/__init__.py` (after any `depends_on`).
3. `data extract --only <name>` then `data transform` (and `data sync` to publish). `data extract --list`
   should now show it.

## Adding a transform step

1. Write a module under `src/safer_streets_tooling/transform/` exposing a `STEP = TransformStep(...)`
   with a `build(con, replace)`, an `outputs(con)` listing the relations it produces, the `grid` family
   it belongs to (`Grid.H3` / `Grid.HO` / `Grid.BEAHIV`), a one-line `description` (required — surfaced
   in `index.parquet`), and the names of any steps it `depends_on` — which must be in the same family,
   or a `--grid` subset would drop them (checked at import).
2. Register it in `src/safer_streets_tooling/transform/__init__.py` (after any `depends_on`).
3. `data transform` (or `data transform --grid <family>`) then `data sync`.
