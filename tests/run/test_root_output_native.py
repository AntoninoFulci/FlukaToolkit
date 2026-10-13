"""Optional native round-trip coverage; requires ROOT and a C++ compiler."""

import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT_OUTPUT = Path(__file__).resolve().parents[2] / "src/fluka/root_output"


@pytest.mark.parametrize("source", ["FluLib.cpp", "FluLibRNTuple.cpp"])
@pytest.mark.parametrize("record", ["Source", "DepEvents"])
def test_root_output_round_trip(tmp_path, source, record):
    root_config = shutil.which("root-config")
    compiler = shutil.which("c++")
    if root_config is None or compiler is None:
        pytest.skip("ROOT and a C++ compiler are required")
    rntuple = source == "FluLibRNTuple.cpp"
    if record == "Source":
        fill = "sourcefill(event, event, value, value, value, value, value, value, value, value, value);"
        field = "Weight"
    else:
        # The same 20-argument call must compile for both output formats.
        fill = (
            "depfill(event, event, event, event, value, value, value, value, value, "
            "value, value, value, value, value, event, event, value, value, value, value);"
        )
        field = "MotherVz"
    if rntuple:
        check = f'  auto data = ROOT::RNTupleReader::Open("{record}", "dump.root");\n'
        if record == "DepEvents":
            check += '  if (data->GetView<double>("UniqueID")(0) != 0.0) return 3;\n'
        check += f'  return data->GetView<double>("{field}")(0) == value ? 0 : 1;\n'
    else:
        check = (
            '  TFile file("dump.root");\n'
            f'  auto data = file.Get<TTree>("{record}");\n'
            f'  if (!data || !data->GetBranch("{field}")) return 1;\n'
            f'  double actual = 0; data->SetBranchAddress("{field}", &actual);\n'
            "  data->GetEntry(0); return actual == value ? 0 : 2;\n"
        )
    driver = tmp_path / "round_trip.cpp"
    driver.write_text(
        "#include <ROOT/RNTupleReader.hxx>\n"
        "int main() {\n"
        "  int event = 1; double value = 2.5;\n"
        "  myusrini();\n"
        f"  {fill}\n"
        "  fileclose(event, value, value);\n" + check + "}\n"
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
