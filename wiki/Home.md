# FlukaToolkit

FlukaToolkit is a toolkit for FLUKA Monte Carlo workflows — grid generation,
batch submission, isotope/activation inventory, and ROOT-format output — in
one installable `fluka` Python package plus packaged compiler assets, all
driven from one configuration file per simulation.

## Install

Requires Python ≥ 3.10 and FLUKA (`fluka-config` / `rfluka` on `PATH`).

```bash
pip install -e .
```

This registers six console commands and makes every component importable as
a library (`from fluka.isotope_inventory import analysis`, etc.).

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

A top-level `general:` section is always required — there is no standalone,
`general`-less config in schema v2. See [sim.yaml reference](sim-yaml) for
the full annotated example.

## Commands

| Command | Does | Page |
|---------|------|------|
| `fluka-grid <cfg>` | Expand a parameter grid over a `.inp` template, patch unique seeds, submit each run | [fluka-grid](fluka-grid) |
| `fluka-submit <cfg>` | Submit one FLUKA input to a batch backend. `--grid` generates and submits every grid run | [fluka-submit](fluka-submit) |
| `fluka-analysis <cfg>` | Post-process `RESNUCLEi` output → per-isotope activity (Bq) / mass (µg) → Excel | [fluka-analysis](fluka-analysis) |
| `fluka-compile <cfg>` | Compile a custom FLUKA ROOT-output executable from packaged compiler assets | [fluka-compile](fluka-compile) |
| `fluka-run <cfg>` | Orchestrate a whole simulation from one file: bare invocation compiles (if `custom_exe:` is set) then grid/submit; `analyze` collects+analyzes | [fluka-run](fluka-run) |
| `fluka-status <cfg>` | Report PENDING, RUNNING, DONE, FAIL or UNKNOWN. Monitor with `--watch` and analyze with `--collect` | [fluka-status](fluka-status) |

## Typical flow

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

## Layout

```
src/fluka/
  grid/                # parameter-grid generation + seeding
  queue/               # batch submission backends + result collection
  isotope_inventory/   # RESNUCLEi → isotope activity/mass → Excel
  cli/                 # console-script entrypoints
  run/                 # sim.yaml loader + fluka-run orchestrator
src/fluka/root_output/  # packaged C++/ROOT FLUKA compiler assets
```

## See also

- [fluka-grid](fluka-grid)
- [fluka-submit](fluka-submit)
- [fluka-analysis](fluka-analysis)
- [fluka-compile](fluka-compile)
- [fluka-run](fluka-run)
- [fluka-status](fluka-status)
- [sim.yaml reference](sim-yaml)
