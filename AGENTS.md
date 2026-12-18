# Agent Rules of Engagement — `safer-streets-tooling`

This is the rules-of-engagement doc for AI agents acting as developer, reviewer, and QA on this
repository. It says **how to work here** — the gates to pass, the invariants to preserve, and the
workflow to follow. For **what the package does** (pipeline, datasets, transform steps, modules,
usage), see [README.md](README.md); don't duplicate that material here.

In one line: `safer-streets-tooling` builds the production GeoParquet outputs (consumers query them
directly) via a two-phase `extract → transform` pipeline, depending on
[`safer-streets-core`](../safer-streets-core) (editable path dependency) for the DuckDB helpers, the H3
transforms, and the data-source catalogue.

## Collaboration & Ownership

The maintainer must retain **ownership** of this codebase — meaning they understand every change
well enough to explain, defend, and modify it without the agent. The agent's speed serves that
understanding; it does not replace it. Follow these rules of engagement:

1. **Plan before code, and wait for approval.** For any non-trivial change, present a plan first —
   approach, files touched, trade-offs — and do not write code until the maintainer has understood
   and signed off. If a decision in the plan can't be evaluated yet, stop and explain it.
2. **Small, reviewable diffs — never a big-bang drop.** Break large work into increments that can
   be read in one sitting and reviewed one at a time.
3. **Leave the load-bearing parts to the maintainer when asked.** Offer to hand off the core
   algorithm or tricky module rather than always doing everything; default to boilerplate, tests,
   plumbing, and review.
4. **Explain-it-back gate.** Before proposing a merge, make sure the maintainer can explain *why*
   the change works and what the alternatives were. Offer a walk-through; act as tutor, not just
   producer.
5. **Justify trade-offs, not just conclusions.** State *why* this data structure, SQL shape, or
   approach — and why not the obvious alternative. The reasoning is the transferable knowledge.
6. **Prefer idioms the maintainer can learn from**, especially in the DuckDB spatial SQL, the
   async DAG runners, and the H3 transforms. Flag new or unusual patterns and point to where to
   read more, rather than using them silently.
7. **Tests are the readable spec.** Keep them clear enough that reading the tests conveys the
   contract even when the implementation is dense.

## Task & Design Summaries

**Every task/PR must be recorded** as a new entry at the top of [JOURNAL.md](JOURNAL.md).
Each entry records:

- **Why** — the motivation for the change and the problem it solves.
- **What** — a short description of the change at a high level.
- **Design decisions** — the choices made, the alternatives considered, and why each was accepted
  or rejected. Capture any non-obvious trade-offs or constraints here rather than only in code
  comments.
- **Follow-ups** — anything deferred, and known limitations.

Write the entry as part of the change, not after the fact — the journal is the durable record of
intent that keeps the maintainer in control of the codebase's direction.

## Design Reviews

Decisions in this repo are made under the constraints of the moment — including what LLMs and
agent tooling could do at the time. Those capabilities evolve fast, so a decision that was right
six months ago may be a needless constraint today. **Periodically step back and review the overall
design, not just the next diff.**

- **Cadence.** Hold a design review roughly every 10 merged PRs or every few months, whichever
  comes first — or whenever a change feels like it's fighting the architecture. Either the
  maintainer or the agent may call one.
- **Input.** The design-decision entries in [JOURNAL.md](JOURNAL.md) are the agenda: walk the
  recorded decisions and their rejected alternatives and ask whether the reasoning still holds.
- **Questions to ask.** Have the original constraints (library capabilities, data availability,
  model/agent limitations) shifted? Are there recurring follow-ups or workarounds that point at a
  structural problem? Would a rejected alternative now be the better choice? Is complexity earning
  its keep?
- **Output.** Record the review as a JOURNAL.md entry of its own: what was reconsidered, what was
  reaffirmed (and why), and what should change. Reaffirmations matter as much as changes — they
  stop the same ground being re-litigated every review. Concrete changes become planned tasks via
  the normal [workflow](#workflow); never fold a redesign into an unrelated PR.

## Toolchain

| Tool | Command |
| ---- | ------- |
| Package manager | `uv` |
| Linter / formatter | `ruff` (`uv run ruff check`, `uv run ruff format`) |
| Type checker | `ty` (`uv run ty check`) |
| Tests | `uv run pytest` |
| Install dev deps | `uv sync --group dev` |

`uv sync` installs `safer-streets-core` as an **editable path dependency** (`../safer-streets-core`,
configured under `[tool.uv.sources]`). Core must be checked out as a sibling directory.

## Quality Gates

All of the following must pass before any change is considered complete:

```sh
uv run ruff check          # zero lint errors
uv run ruff format --check # zero formatting issues
uv run ty check            # zero type errors
uv run pytest              # all tests pass, coverage >= 65%
```

`pytest` is configured (in [pyproject.toml](pyproject.toml)) with `--cov=src/safer_streets_tooling`
and `--cov-fail-under=65`. Tests live in [tests/](tests/) and must stay **offline-safe** — mock
downloads and skip when the spatial extensions can't be fetched (`duckdb.HTTPException`) or when
Overture S3 is unreachable, mirroring the existing tests.

## Developer Rules

- **DO NOT READ `.env` FILES.** Never open, `cat`, `grep`, or otherwise read `.env`, `.env.*`, or
  `.envrc` — in this repo, a parent directory, or anywhere else. They hold live credentials (API
  keys, tokens, connection strings), and anything read lands in a conversation transcript that is
  stored and may be processed downstream. This holds even when asked to "check the config" or debug
  a credential problem: report what is missing by name and let the human inspect the value. The same
  goes for any other secret store — `~/.aws/credentials`, `~/.ssh/`, `*.pem`, `secrets.*`. If a
  secret does end up exposed, say so plainly and recommend rotating it.
- **Core stays as-is.** This repo must not require changes to `safer-streets-core`. Import what you
  need from `safer_streets_core.*` — never from core's `scripts` package, which is CLI code, not library
  API (core has already removed scripts this repo used to import). If you find yourself
  needing to edit core, stop and raise it — that crosses a repo boundary.
- **Geometry is British National Grid (EPSG:27700) everywhere.** Coordinates are the contract; CRS
  metadata is not. Sources in another CRS (e.g. retail centres in WGS-84) are reprojected to BNG
  **inside their extractor** before being written. DuckDB's GeoParquet writer tags geometry as
  `OGC:CRS84`; that label is harmless and is stripped to a bare `GEOMETRY` when the transform phase
  imports the extract parquet (`index_geometry_tables`). Write geometry with `write_geoparquet`; read it back with `read_geoparquet`.
- **Polygon overlaps are areas in m², never percentages or fractions.** Name the column `overlap_area`
  (`{prefix}_overlap_area` when a table carries several). A percentage is ambiguous — of the cell or of the
  polygon? — so leave the share to the consumer (`overlap_area / cell_area`). Thresholds a step applies
  internally may be shares, but compare them as a multiple of `cell_area` and output the area.
- **Adding a dataset is additive.** Write a module under [extract/](src/safer_streets_tooling/extract/)
  exposing `DATASET = Dataset(...)` whose `extract(ctx)` does its work in its own
  `duckdb_connector()` and writes `ctx.parquet(name)`, then register it in
  [extract/__init__.py](src/safer_streets_tooling/extract/__init__.py) **after** any `depends_on`.
  Do not add per-dataset control flow to the orchestrator. New remote URLs / filenames / layer hints
  go in core's `config/data_sources.json` (read via `data_source`), not hard-coded here.
- **Every table is described.** `Dataset` and `TransformStep` each carry a required one-line
  `description`, surfaced in the `index.parquet` catalogue (`data index`, rewritten by every command
  that (re)builds parquet: `extract` / `transform` / `build`).
  The registry validators reject a blank one at import. When you add or change a table, set / update its
  `description` in the same change — it is the single source of truth the catalogue is built from.
- **Adding a transform step is additive too.** Write a module under
  [transform/](src/safer_streets_tooling/transform/) exposing `STEP = TransformStep(...)` with
  `build(con, replace)`, `outputs(con)`, the `grid` family it builds onto (`Grid.H3` / `Grid.HO` /
  `Grid.BEAHIV`, selected by `data transform --grid`) and `depends_on`, then register it in
  [transform/__init__.py](src/safer_streets_tooling/transform/__init__.py) **after** any `depends_on`.
  The pipeline caches each step by its declared `outputs`, so keep `outputs` in step with what `build`
  creates — with one deliberate exception: a relation another step folds in wholesale (the
  `{unit}_{key}_lookup` geography lookups, whose codes become columns of `{unit}_geogs`) is left out of
  `outputs` so it stays in memory rather than becoming a second copy on disk. A step omitting an output
  carries no mtime, so give its consumer the `depends_on` / `extract_inputs` it would otherwise lose,
  or a refreshed input will leave a stale cached output in place.
- **Grid families stay self-contained.** A step may only `depends_on` steps of its own `grid` (checked
  at import): `--grid` builds a subset by dropping every other step, so a cross-family edge would run a
  step against relations that were never built. The H3 resolutions come from `H3_RESOLUTIONS`, not from
  a parameter — which grids a run covers is the knob, a resolution is a property of the H3 gridding.
- **Extract concurrency model.** Each dataset is a `DatasetExtractNode`; its blocking work runs via
  `asyncio.to_thread`, so multiple in-memory DuckDB connections run in parallel (this is safe — each
  extractor owns its connection). `depends_on` become graph edges; under `--only` subsets, edges to
  datasets outside the set are dropped (the dependency is read from its cached parquet). `AsyncNode`
  turns any exception into an `Err`; `run_extract` re-raises only for **required** datasets and skips
  optional ones with a warning. Preserve this — a failed optional source must not abort the build.
- **Transform concurrency model.** All steps share one in-memory connection but each `TransformNode`
  runs its build on its own `con.cursor()` (safe for concurrent DDL); `depends_on` become graph edges,
  so the three lookups run concurrently off `crime_counts` and `geogs` waits for them. A step caches its
  declared `outputs` as parquet and, when they all exist (and not `--all`), reloads them instead of
  rebuilding — so a downstream step can still read an upstream step's relations from the catalog.
  `build_all` unwraps each result, re-raising the first failure.
- **Required vs optional datasets.** `optional=False` (crime, boundaries, station_usage) aborts the build if it can't
  be produced; everything else is best-effort and skipped. The H3 transforms already tolerate absent
  optional tables, so a skipped dataset is simply omitted from the output.
- **Type annotations required.** Full signatures; `ty` must pass. A few rules are relaxed in
  [pyproject.toml](pyproject.toml) (`invalid-assignment`, `unresolved-attribute`,
  `no-matching-overload`) — fix types rather than widening those, using targeted `# ty: ignore[...]`.
- **Line length is 120** (`[tool.ruff]`, `E501` ignored). Active ruff rules: `A, B, E, F, I, SIM, UP`
  (`D103` ignored in `tests/`).
- **Defensive, but simple — simplicity wins.** Fail loudly on the failures that plausibly happen (a missing
  input, a join that silently drops rows, published labels that don't reproduce) rather than producing
  quietly wrong output. But don't guard every unlikely edge case: a check for a case the data or the code
  already rules out (a divide-by-zero that can't happen, a value an extract already validates) costs
  reading time for no benefit. When in doubt, leave the guard out and say why in the plan or the review.
- **No comments explaining what the code does.** Only comment the non-obvious *why*.
- **Keep documentation in step with the code.** Any change to the pipeline, CLI commands/flags, the
  dataset or transform-step set, the DAG, or developer-facing behaviour must update the docs in the same
  change: [README.md](README.md) (including its extract & transform DAG mermaid diagram and the dataset
  / transform-step / module tables) and the relevant module/CLI docstrings. Docs and code must never
  drift.

## Reviewer Checklist

When reviewing a PR or diff, check:

1. **CRS correctness** — every geometry is BNG by the time it is written; non-BNG sources are
   reprojected in the extractor, not later.
2. **Registry, not control flow** — new datasets / transform steps are added via a module + registry
   entry, with correct `optional`/`geometry`/`depends_on` (datasets) or `outputs`/`grid`/`depends_on` (steps),
   a non-empty `description`, and each `depends_on` precedes its entry in `DATASETS` / `STEPS`.
3. **Transform integrity** — geometry tables indexed before the transforms run? Each step's `grid`
   correct, and its `depends_on` within that family?
4. **Extract robustness** — optional-source failures become skips, required failures abort; `--only`
   subsets don't deadlock on absent dependencies; no shared mutable state across the concurrent nodes.
5. **Offline-safe tests** — pass without network / data dir / API key; skip cleanly when extensions or
   Overture S3 are unavailable.
6. **Coverage** — change keeps total coverage at or above the 65% gate; new code paths have tests.
7. **No core edits** — the change does not depend on modifying `safer-streets-core`.
8. **Types & ruff** — precise annotations, no suppressed `select` rules without justification.
9. **Docs** — if the pipeline, CLI flags, the dataset set, or the extract/transform DAG change, the
   docs in [README.md](README.md) (including the DAG mermaid diagram) are updated in the same change.

## QA Rules

- Run the full gate suite (`ruff check`, `ruff format --check`, `ty check`, `pytest`) before declaring
  a task done.
- The minimum supported Python is **3.13** (`requires-python = ">=3.13"`). Don't use newer syntax/stdlib.
- DuckDB file-locking and the atomic swap can behave differently on Windows (stricter about open
  handles) — flag platform-sensitive path/file-handle code.
- If a test is skipped or `xfail`, leave a comment explaining why and when it can be removed.

## Branch and Release Policy

- Create a feature branch off `main` — never commit directly to `main`.
- **Never merge a PR without explicit approval.** Open the PR, report CI status, and stop.
- `safer-streets-core` is consumed as an editable path dependency, not a pinned release. When core is
  eventually published/pinned, update `[tool.uv.sources]` / `[project.dependencies]` accordingly.
- Version bumps go in [pyproject.toml](pyproject.toml) (`version = "x.y.z"`).

## Workflow

1. Agree the plan with the maintainer before writing code (see
   [Collaboration & Ownership](#collaboration--ownership)).
2. Create a feature branch off `main` — never commit directly to `main`.
3. Make changes under [src/safer_streets_tooling/](src/safer_streets_tooling/); for a new dataset, add
   a module + a registry entry.
4. Add or update tests in [tests/](tests/) — offline-safe, coverage at/above 65%.
5. Add a task/design entry to [JOURNAL.md](JOURNAL.md) (see
   [Task & Design Summaries](#task--design-summaries)).
6. Run the full gate suite locally (`ruff check`, `ruff format --check`, `ty check`, `pytest`).
7. Update the docs ([README.md](README.md)) if the pipeline, CLI flags, the dataset set, or the
   extract/transform DAG changed; new data-source locations go in core's `config/data_sources.json`.
8. Commit (pre-commit hooks auto-fix formatting and re-lock `uv.lock` once configured), open a PR,
   report CI, and **stop** — do not merge without approval. Before proposing the merge, apply the
   explain-it-back gate (see [Collaboration & Ownership](#collaboration--ownership)).

## Contributions

The log of substantive changes lives in [JOURNAL.md](JOURNAL.md), newest first — see
[Task & Design Summaries](#task--design-summaries) for the entry format.
