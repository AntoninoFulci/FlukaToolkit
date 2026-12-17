# fluka-status

`fluka-status <cfg>` reports the per-job state of a submission —
PENDING / RUNNING / DONE / FAIL / UNKNOWN — without you having to SSH in
and run `squeue`/`bjobs`/`condor_q` yourself. It closes the no-polling gap
called out in [fluka-run](fluka-run): `fluka-run` (and `fluka-grid`)
hand jobs off to the farm and return immediately, and previously the only
way to know when they were done was to check the batch system by hand.
It is backed by `fluka.run.status` and `fluka.run.manifest`
(`src/fluka/run/`).

## The manifest

Every successfully submitted job is recorded in a manifest file written
next to its run outputs, under the actual output directory:

```
<output_dir>/.fluka_manifest.json
```

Each entry captures the combo, run index/name, run directory, backend,
parsed job ID, input file, submission timestamp, and a small
backend-specific `extra` payload used to locate the job's output later
(see below). `fluka-status` reads this file — nothing else — to know which
jobs exist and where to look for them; if it's missing or empty,
`fluka-status` reports that no jobs were found.

Writers use `flock` on `.fluka_manifest.json.lock` and replace the JSON
atomically. Leave the lock file in place, even when it is empty. On shared
storage, the filesystem must support locking across submission hosts.

## The five states

| State | Meaning |
|-------|---------|
| `PENDING` | Job is queued but not yet running. |
| `RUNNING` | Job is executing (in the queue, active). |
| `DONE` | Job finished with exit code 0. |
| `FAIL` | Job finished with a non-zero exit code. |
| `UNKNOWN` | Job isn't in the queue and no completion sentinel was found. |

## Detection model

For each manifest entry, `fluka-status` asks the matching backend two
questions, in order:

1. **Live queue query** — is the job still known to the scheduler?
   (`squeue -j` for SLURM, `bjobs` for LSF, `condor_q` for HTCondor, `tsp -s`
   or `ts -s` for Task Spooler.) If so, the state is `PENDING` or `RUNNING`.
2. **Completion sentinel** — if the job is no longer in the queue, each
   backend's job script self-emits a one-line sentinel file after the FLUKA
   run exits:
   ```
   FLUKA_STATUS rc=$?
   ```
   `fluka-status` reads that file and reports `DONE` (`rc=0`) or `FAIL`
   (any other code). If neither the queue nor a sentinel gives an answer,
   the state is `UNKNOWN`.

Where the sentinel lives depends on the backend, since each writes to
whatever location is guaranteed accessible for it:

- **`ts`** — `<run_dir>/.fluka_status` (local filesystem, same host).
- **`lsf`** — `<run_dir>/.fluka_status`.
- **`condor`** — `<run_dir>/.fluka_status`, transferred back with the job outputs.
- **`slurm`** — **not** the run directory (compute nodes' local disk isn't
  guaranteed reachable from where you run `fluka-status`). Instead it's
  written under the cluster's shared `farm_out` directory:
  ```
  <farm_out>/<user>/<job_name>-<job_id>.fluka_status
  ```
  `farm_out` defaults to `/farm_out` and is set via the `submit.farm_out`
  config field (`fluka.grid.config.ExecutionConfig.farm_out` internally,
  inherited by `fluka-grid` from `submit:`) or the SLURM backend's
  `--farm-out` CLI override — see
  [fluka-grid](fluka-grid) / [fluka-submit](fluka-submit).

## Usage

```bash
fluka-status sim.yaml               # one-shot table of every job's state
fluka-status sim.yaml --watch 30    # poll every 30s until all jobs are terminal
fluka-status sim.yaml --collect     # once all jobs are terminal, run collect+analyze
fluka-status sim.yaml --json        # emit JSON instead of a table
fluka-status results_1/ --watch     # monitor a specific output directory
```

`--watch` polls every 15 seconds by default. Supply a positive integer
to change the interval. Use `--watch --collect` to wait for completion.
Alone, `--collect` checks once. A failed job prevents collection, and
pending, running or unknown jobs leave results untouched.

Pass a simulation YAML file for the output chosen by `fluka-run`. The
directory follows `general.output`, then `submit.output`, then `grid.output`
when grid parameters are active. Standalone submissions without an explicit
output use the input stem next to the YAML file.

Pass the actual output directory to inspect a particular launch, including
a suffixed directory such as `results_1/` or a job submitted by the legacy
CLI. For `--collect`, use a YAML file pointing to that directory. If you
ran plain `fluka-submit` on a file with different grid and standalone
settings, omit the grid section in that analysis config.

## Submission coverage

Manifest recording covers grid submissions and every standalone submission mode:
`fluka-submit sim.yaml`, legacy YAML, direct backend flags, folder mode, and benchmark
mode. Each successful scheduler submission is recorded immediately, so successful
jobs remain visible even when another job in the same batch fails.

Dry runs and failed scheduler submissions do not create manifest entries. If a
scheduler accepts a job but its manifest entry cannot be written, submission exits
non-zero and reports the recording failure without submitting that job again.
