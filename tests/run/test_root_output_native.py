"""Optional native round-trip coverage; requires ROOT and a C++ compiler."""

import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT_OUTPUT = Path(__file__).resolve().parents[2] / "src/fluka/root_output"


@pytest.mark.parametrize("source", ["FluLib.cpp", "FluLibRNTuple.cpp"])
def test_source_weight_round_trip(tmp_path, source):
    root_config = shutil.which("root-config")
    compiler = shutil.which("c++")
    if root_config is None or compiler is None:
        pytest.skip("ROOT and a C++ compiler are required")
    rntuple = source == "FluLibRNTuple.cpp"
    driver = tmp_path / "round_trip.cpp"
    driver.write_text(
        "#include <ROOT/RNTupleReader.hxx>\n"
        "int main() {\n"
        "  int event = 1; double value = 2.5;\n"
        "  myusrini();\n"
        "  sourcefill(event, event, value, value, value, value, value, value, value, value, value);\n"
        "  fileclose(event, value, value);\n"
        + (
            '  auto source = ROOT::RNTupleReader::Open("Source", "dump.root");\n'
            '  return source->GetView<double>("Weight")(0) == value ? 0 : 1;\n'
            if rntuple
            else '  TFile file("dump.root");\n'
            '  auto source = file.Get<TTree>("Source");\n'
            '  if (!source || !source->GetBranch("Weight")) return 1;\n'
            '  double weight = 0; source->SetBranchAddress("Weight", &weight);\n'
            "  source->GetEntry(0); return weight == value ? 0 : 2;\n"
        )
        + "}\n"
    )
    flags = shlex.split(subprocess.check_output([root_config, "--cflags", "--libs"], text=True))
    executable = tmp_path / "round_trip"
    subprocess.run(
        [
            compiler,
            "-include",
            str(ROOT_OUTPUT / "src" / source),
            str(driver),
            "-o",
            str(executable),
            *flags,
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run([str(executable)], cwd=tmp_path, check=True, capture_output=True, text=True)
