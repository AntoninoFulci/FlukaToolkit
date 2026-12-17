from __future__ import annotations

import argparse
from pathlib import Path

from fluka.cli._common import cli_errors
from fluka.isotope_inventory.config import load_analysis_config
from fluka.run.simconfig import resolve


def run_sim(path) -> None:
    config = load_analysis_config(resolve(path, "analysis"))
    from fluka.isotope_inventory.analysis import run_analysis

    run_analysis(config)


def main() -> None:
    ap = argparse.ArgumentParser(description="FLUKA RESNUCLEi isotope inventory")
    ap.add_argument("config", type=Path, help="analysis.yaml or sim.yaml")
    with cli_errors():
        run_sim(ap.parse_args().config)
