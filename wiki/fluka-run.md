# fluka-run

`fluka-run <cfg>` is the whole-simulation orchestrator: a thin sequencer,
backed by `src/fluka/run/orchestrator.py`, that runs the other tools in the
right order from a single `sim.yaml`. It has two entry points: a bare,
one-shot invocation that launches a simulation, and an `analyze` subcommand
that collects and post-processes the results afterward.

```bash
fluka-run sim.yaml
fluka-run analyze sim.yaml
```

There is no `submit` subcommand — `fluka-run sim.yaml` (bare) is the launch
path; see below for exactly what it does.

## Bare `fluka-run <cfg>` (compile + grid/submit)

1. **Compile, if `custom_exe:` is present.** If the config has a top-level
   `custom_exe:` section, `fluka-run` compiles it first (equivalent to
   [`fluka-compile sim.yaml`](fluka-compile)), reusing the cached executable
   at `exe_path` unless `general.recompile: true` forces a rebuild. If
   `custom_exe:` is absent, this step is skipped entirely — no executable is
   compiled, and `general.custom_executable` (if set by hand) is left as-is.
2. **Grid or submit, based on `grid.parameters`.** If the config has a
   `grid:` section with a non-empty `parameters:` map, `fluka-run` runs the
   grid phase (equivalent to [`fluka-grid sim.yaml`](fluka-grid), which
   generates the parameter grid **and** submits it). Omit `grid.parameters` to select the
   plain submit phase (equivalent to [`fluka-submit sim.yaml`](fluka-submit)).
   Either way, if a `custom_exe:` section was compiled in step 1, the
   resulting executable path is passed straight through — as
   `FlukaConfig.custom_executable` for the grid path, or `SubmissionConfig.custom_exe`
   for the submit path — so the job is launched with `rfluka -e <exe_path>`
   without you having to also set `general.custom_executable` by hand.

An explicitly empty parameter grid is an error. The launcher checks
the requested grid before sending jobs.

## Collect and analyze

After the jobs finish, run `fluka-run analyze sim.yaml`. Collection gathers
`.root` files in `root_files/` under each results parent. It keeps run
directories, raw units, inputs and status files for analysis. The
[isotope inventory](fluka-analysis) reads the directory specified by
`analysis.run`.

## Monitor job completion

`fluka-run` returns after submission. [fluka-status](fluka-status) can
monitor the recorded jobs and start collection once they all succeed.

```bash
fluka-run sim.yaml
fluka-status sim.yaml --watch --collect
```

Use `--collect` alone for a single status check. See the
[status page](fluka-status) for output directory selection.

## Equivalence to standalone commands

| `fluka-run` invocation | Equivalent to |
|-------------------------|---------------|
| `fluka-run sim.yaml`, with a `custom_exe:` section | `fluka-compile sim.yaml`, then `fluka-grid sim.yaml` (if `grid.parameters` set) or `fluka-submit sim.yaml`, with the compiled executable passed through as `-e <exe_path>` |
| `fluka-run sim.yaml`, no `custom_exe:`, with `grid.parameters` | `fluka-grid sim.yaml` (generates the grid **and** submits) |
| `fluka-run sim.yaml`, no `custom_exe:`, no `grid.parameters` | `fluka-submit sim.yaml` |
| `fluka-run analyze sim.yaml` | collect results, then `fluka-analysis sim.yaml` |

`fluka-run` always operates on a multi-section `sim.yaml` — see
[sim.yaml reference](sim-yaml) — and hands each phase's own section to the
corresponding tool.
