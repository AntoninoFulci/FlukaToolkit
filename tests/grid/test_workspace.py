import pytest

from fluka.grid.workspace import create_run_workspace, generate_seed, patch_inp, reseed_inp
from fluka.queue.core.fluka import parse_randomiz


def test_reseed_inp_replaces_only_randomiz(tmp_path):
    inp = tmp_path / "simulation_0001.inp"
    inp.write_text(
        "#define beame 0.5\n"
        "BEAM          0.5\n"
        "RANDOMIZ          1.       111\n"
        "START         10000.\n"
        "STOP\n"
    )
    reseed_inp(inp, 424242)
    text = inp.read_text()
    assert parse_randomiz(inp) == 424242
    assert "#define beame 0.5" in text  # other lines untouched
    assert "START         10000." in text


TEMPLATE_INP = """\
#define beame 0.5
#define mat GALLIUM
BEAM          $beame                                                  ELECTRON
ASSIGNMA        $mat    TARGET
RANDOMIZ         1.0
START         10000.
STOP
"""


def test_create_run_workspace(tmp_path):
    ws = create_run_workspace(tmp_path, "beame0.05_matGALLIUM", 1)
    assert ws == tmp_path / "beame0.05_matGALLIUM" / "run_0001"
    assert ws.is_dir()


def test_create_run_workspace_zero_padding(tmp_path):
    ws = create_run_workspace(tmp_path, "combo", 42)
    assert ws.name == "run_0042"


def test_patch_inp_replaces_defines(tmp_path):
    template = tmp_path / "template.inp"
    template.write_text(TEMPLATE_INP)
    out = tmp_path / "patched.inp"
    patch_inp(template, out, {"beame": 0.1, "mat": "TUNGSTEN"}, seed=12345678)
    text = out.read_text()
    assert "#define beame 0.1\n" in text
    assert "#define mat TUNGSTEN\n" in text
    assert "#define beame 0.5" not in text
    assert "#define mat GALLIUM" not in text


def test_patch_inp_replaces_seed(tmp_path):
    template = tmp_path / "template.inp"
    template.write_text(TEMPLATE_INP)
    out = tmp_path / "patched.inp"
    patch_inp(template, out, {"beame": 0.5, "mat": "GALLIUM"}, seed=99999999)
    text = out.read_text()
    assert "RANDOMIZ" in text
    assert "99999999" in text
    assert "RANDOMIZ         1.0" not in text


def test_patch_inp_preserves_other_lines(tmp_path):
    template = tmp_path / "template.inp"
    template.write_text(TEMPLATE_INP)
    out = tmp_path / "patched.inp"
    patch_inp(template, out, {"beame": 0.5, "mat": "GALLIUM"}, seed=1)
    text = out.read_text()
    assert "START         10000." in text
    assert "STOP" in text


def test_patch_inp_does_not_touch_body_refs(tmp_path):
    template = tmp_path / "template.inp"
    template.write_text(TEMPLATE_INP)
    out = tmp_path / "patched.inp"
    patch_inp(template, out, {"beame": 0.1, "mat": "TUNGSTEN"}, seed=1)
    text = out.read_text()
    assert "BEAM          $beame" in text
    assert "ASSIGNMA        $mat" in text


def test_generate_seed_range():
    for _ in range(100):
        s = generate_seed()
        assert 1 <= s <= int(9e7)


@pytest.mark.parametrize("primaries", [10, 100000000])
def test_patch_primaries_preserves_fixed_width_fields(tmp_path, primaries):
    template = tmp_path / "template.inp"
    tail = f"{2:>10}{3:>10}"
    template.write_text(f"{'START':<10}{'10000.':>10}{tail}\n")
    output = tmp_path / "output.inp"
    patch_inp(template, output, {}, seed=1, primaries=primaries)
    line = output.read_text().splitlines()[0]
    assert float(line[10:20]) == primaries
    assert line[20:] == tail


def test_patch_primaries_preserves_free_format_fields(tmp_path):
    template = tmp_path / "template.inp"
    template.write_text("START 10000. 2. 3.\n")
    output = tmp_path / "output.inp"
    patch_inp(template, output, {}, seed=1, primaries=100000000)
    assert output.read_text() == "START 100000000. 2. 3.\n"


def test_patch_primaries_honors_free_and_fixed_mode_changes(tmp_path):
    template = tmp_path / "template.inp"
    template.write_text(
        f"FREE\nSTART          10000. 2. 3.\nFIXED\n{'START':<10}{'10000.':>10}{'2.':>10}\n"
    )
    output = tmp_path / "output.inp"
    patch_inp(template, output, {}, seed=1, primaries=100)
    lines = output.read_text().splitlines()
    assert lines[1].split() == ["START", "100.", "2.", "3."]
    assert lines[3][10:20].strip() == "100."
    assert lines[3][20:30].strip() == "2."


def test_workspace_refuses_symlinked_combo(tmp_path):
    outside = tmp_path / "other"
    outside.mkdir()
    (tmp_path / "combo").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        create_run_workspace(tmp_path, "combo", 1)
    assert not list(outside.iterdir())


def test_define_replacement_preserves_literal_backslashes_and_comments(tmp_path):
    template = tmp_path / "template.inp"
    template.write_text("#define label before ! keep\n#define other value\n")
    output = tmp_path / "output.inp"
    patch_inp(template, output, {"label": r"part\1"}, seed=1)
    assert output.read_text() == "#define label part\\1 ! keep\n#define other value\n"
