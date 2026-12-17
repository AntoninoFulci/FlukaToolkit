# FlukaToolkit

A toolkit for FLUKA Monte Carlo workflows — grid generation, batch
submission, isotope/activation inventory, and ROOT-format output — in one
installable package.

## Install

Requires Python ≥ 3.10 and FLUKA (`fluka-config` / `rfluka` on `PATH`).

```bash
pip install -e .
```

This registers six console commands and makes every component importable as a
library (`from fluka.isotope_inventory import analysis`, etc.).

## Local smoke test

With FLUKA, `usrsuw` and Task Spooler (`ts` or `tsp`) on `PATH`, run
the [small example](examples/smoke/smoke.yaml) in a fresh directory.

```bash
work=$(mktemp -d)
cp examples/smoke/* "$work/"
fluka-run "$work/smoke.yaml"
fluka-status "$work/smoke.yaml" --watch --collect
```

After confirmation, Task Spooler uses two slots. Each job runs 100
primaries. Check `isotopes.xlsx` under `run_0001` for rows at 0 s and 1 day.
Counts can be zero at this sample size. Use this example to test the
workflow. Quantitative studies require adequate statistics.

## Commands

| Command | Does | Backed by |
|---------|------|-----------|
| `fluka-grid <cfg>` | Expand a parameter grid over a `.inp` template, patch unique seeds, submit each run | `fluka.grid` |
| `fluka-submit <cfg>` | Submit one FLUKA input to a batch backend. `--grid` generates and submits every grid run | `fluka.queue` |
| `fluka-analysis <cfg>` | Post-process `RESNUCLEi` output → per-isotope activity (Bq) / mass (µg) → Excel | `fluka.isotope_inventory` |
| `fluka-compile <cfg>` | Compile a custom FLUKA ROOT-output executable from packaged compiler assets | `fluka.cli.compile` |
| `fluka-run <cfg>` | Orchestrate a whole simulation from one file: bare invocation compiles (if `custom_exe:` is set) then grid/submit; `analyze` collects+analyzes | `fluka.run` |
| `fluka-status <cfg>` | Report PENDING, RUNNING, DONE, FAIL or UNKNOWN. Monitor with `--watch` and analyze with `--collect` | `fluka.cli.status` |

## One config, many tools

Use one `sim.yaml` per simulation. Each tool combines `general` with its
own section. Grid runs inherit `submit` settings before applying `grid`
overrides. Paths are relative to the YAML file.

```yaml
general:
  input: example.inp        # FLUKA .inp (one #define per grid key + RANDOMIZ/START)
  backend: ts                # ts | slurm | lsf | condor  (used by grid + submit)
  output: results/           # per-combo run dirs are created under here
  primaries: 1000

submit:                      # batch resources — used by submit AND grid
  njobs: 2
  max_parallel: 10
  # mem: "1500"
  # time: "1-00:00:00"

grid:                        # fluka-grid reads this (+ submit, for resources)
  parameters:
    irrtime: [86400, 172800]
    mat: [COPPER, TUNGSTEN]
  runs_per_combo: 2

custom_exe:                  # fluka-compile reads this (optional section)
  rntuple: false
  # packaged usrini/usrout/mgdraw defaults are used when routines is omitted

analysis:                    # fluka-analysis reads this
  run: irrtime86400_matCOPPER/run_0001  # relative to general.output
  units: [21, 22]
  volume: 785.3981634       # cm³
  isotopes:
    29: 61                  # Cu-61
  output: isotopes.xlsx
```

See [`examples/simple/example.yaml`](examples/simple/example.yaml) for the
full annotated example (paired with
[`examples/simple/example.inp`](examples/simple/example.inp)), and the
[sim.yaml reference](https://github.com/AntoninoFulci/FlukaToolkit/wiki/sim-yaml)
for the complete schema.

### Typical flow

```bash
# Compile the custom executable if configured, then submit the jobs.
fluka-run sim.yaml

# Wait for every recorded job to succeed, collect ROOT files and analyze one run.
fluka-status sim.yaml --watch --collect
```

Submission returns while jobs run. Use `fluka-status sim.yaml` for one
snapshot or `fluka-run analyze sim.yaml` after completion. Collection asks
for confirmation when there are ROOT files to move. The workbook covers
the directory named by `analysis.run`.

## Documentation

Full per-utility docs live in the [project wiki](https://github.com/AntoninoFulci/FlukaToolkit/wiki):

- [fluka-grid](https://github.com/AntoninoFulci/FlukaToolkit/wiki/fluka-grid) — parameter-grid generation + seeding
- [fluka-submit](https://github.com/AntoninoFulci/FlukaToolkit/wiki/fluka-submit) — batch submission backends
- [fluka-analysis](https://github.com/AntoninoFulci/FlukaToolkit/wiki/fluka-analysis) — RESNUCLEi → isotope activity/mass → Excel
- [fluka-compile](https://github.com/AntoninoFulci/FlukaToolkit/wiki/fluka-compile) — compile a custom FLUKA ROOT-output executable
- [fluka-run](https://github.com/AntoninoFulci/FlukaToolkit/wiki/fluka-run) — one-file orchestrator
- [fluka-status](https://github.com/AntoninoFulci/FlukaToolkit/wiki/fluka-status) — job monitoring + auto-collect
- [sim.yaml reference](https://github.com/AntoninoFulci/FlukaToolkit/wiki/sim-yaml) — full config reference

## Layout

```
src/
  fluka/
    grid/                # parameter-grid generation + seeding
    queue/               # batch submission backends + result collection
    isotope_inventory/   # RESNUCLEi → isotope activity/mass → Excel
    cli/                 # command-line entrypoints
    run/                 # sim.yaml loader + fluka-run orchestrator
    root_output/         # compiler assets packaged with fluka-compile
tests/                   # mirrors src/fluka, plus the wheel installation test
examples/
  smoke/                 # two short local runs without compilation
  simple/                # parameter grid with custom ROOT output
wiki/                    # editable sources for the project wiki
scripts/                 # wiki synchronization
```

## Development

```bash
pip install -e ".[dev]"
ruff check src tests
ruff format --check src tests
mypy
pytest
python -m build
```

Tests in `tests/root_output/` exercise both ROOT formats when `root-config`
and a C++ compiler are available. Run `pytest -rs` to see skipped checks.

The `htcondor` Python bindings are an optional extra: `pip install -e ".[htcondor]"`.
