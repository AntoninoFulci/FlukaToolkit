# fluka-analysis

`fluka-analysis <cfg>` post-processes FLUKA `RESNUCLEi` output for a single
simulation directory: it reads raw `RESNUCLEi` binaries (`fort.21`, …)
and/or already-processed `.rnc` files (e.g. from FLAIR), computes
per-isotope activity (Bq), error, and mass (µg), and writes the result to an
Excel workbook. It is backed by the `fluka.isotope_inventory` package
(`src/fluka/isotope_inventory/`).

`<cfg>` is a `sim.yaml` with a top-level `general:` section plus an
`analysis:` section — a dedicated `analysis.yaml` works too, as long as it
still carries its own `general:` section (the top-level `general` section
is always required — see [sim.yaml reference](sim-yaml)). Unlike the other
tools, `analysis` does **not** inherit `general.output` directly as its own
`output` field — `general.output` is the shared results directory and
`analysis.run` is resolved relative to it, while `analysis.output` is the
Excel filename (the loader keeps the two from colliding).

## The `general:` + `analysis:` config sections

From `examples/simple/example.yaml`:

```yaml
general:
  output: results/          # shared results directory

analysis:
  run: irrtime86400_current6240000000000000.0/run_0001
  units: [21, 22]
  volume: 785.3981634        # cm³
  isotopes:                  # Z: A
    29: 61
  output: isotopes.xlsx
```

Field reference (`fluka.isotope_inventory.config.AnalysisConfig`):

| Section | Field | Required | Meaning |
|---------|-------|----------|---------|
| `general` | `output` | yes | Shared results directory; `analysis.run` is resolved relative to it. |
| `analysis` | `run` | yes | Run subdirectory, relative to `general.output` (e.g. `c1/run_0001` → `results/c1/run_0001`). Must exist. |
| `analysis` | `units` | yes | List of FLUKA RESNUCLEi unit numbers to read (e.g. `[21, 22, 23]`). |
| `analysis` | `volume` | yes | Positive, finite volume in cm³ for the Bq/cm³ column. |
| `analysis` | `isotopes` | yes | Map of atomic number `Z` to mass number(s) `A` to report — either a single `A` (`31: 70`) or a list of masses for the same `Z` (`31: [69, 70]`). |
| `analysis` | `executable` | no (default `usrsuw`) | FLUKA merge tool used to convert raw units into `.rnc` files. |
| `analysis` | `output` | no (default `isotopes.xlsx`) | Excel filename written into the run directory. |

Place each cooling time in a separate unit and associate its detector
using `DCYSCORE`. Analysis reads the first detector per file. A yield in
nuclei per primary cannot be interpreted as Bq, so analysis rejects files
without decay scoring.

The reader reuses existing `.rnc` files for each unit. Otherwise it runs
`usrsuw` in a temporary directory, keeps raw files intact and publishes
the completed `merged_<unit>.rnc`. Check the merge log in the run
directory if processing fails. The `Activity` sheet has one row per
processed unit, sorted by cooling time.

## Running it

```bash
# dedicated analysis config (still needs its own general: section)
fluka-analysis analysis.yaml

# or driving a full sim.yaml (reads general + only the analysis: section)
fluka-analysis sim.yaml
```

## Library use

The underlying modules are importable directly:

```python
from fluka.isotope_inventory.reader import read_resnuclei_file
from fluka.isotope_inventory.physics import isotope_symbol, half_life
```
