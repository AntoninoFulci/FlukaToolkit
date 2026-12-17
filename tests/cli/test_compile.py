import subprocess
from pathlib import Path

import pytest

import fluka.cli.compile as compile_module
from fluka.cli.compile import _exe_path, build_command, compile_exe, resolve_routines
from fluka.run.simconfig import resolve


def test_packaged_root_output_contains_makefile_and_default_routines():
    root_output = compile_module._root_output_dir()
    assert (root_output / "Makefile").is_file()
    assert (root_output / "routines" / "mgdraw.f").is_file()


def test_default_executable_is_project_local(tmp_path):
    sim = tmp_path / "sim.yaml"
    sim.write_text("general:\n  input: example.inp\ncustom_exe: {}\n")

    assert _exe_path(resolve(sim, "custom_exe")) == (tmp_path / ".fluka" / "fluka_custom_exe")


def test_explicit_executable_path_overrides_project_local_default(tmp_path):
    sim = tmp_path / "sim.yaml"
    sim.write_text("general:\n  input: example.inp\ncustom_exe:\n  exe_path: builds/custom-fluka\n")

    assert _exe_path(resolve(sim, "custom_exe")) == (tmp_path / "builds" / "custom-fluka")


def _defaults(tmp_path):
    d = tmp_path / "routines"
    d.mkdir()
    for n in ("usrini.f", "usrout.f", "mgdraw.f"):
        (d / n).write_text(f"* default {n}\n")
    return d


def test_resolve_routines_defaults_only(tmp_path):
    d = _defaults(tmp_path)
    got = {p.name for p in resolve_routines([], d)}
    assert got == {"usrini.f", "usrout.f", "mgdraw.f"}


def test_resolve_routines_override_mgdraw(tmp_path):
    d = _defaults(tmp_path)
    mine = tmp_path / "mgdraw.f"
    mine.write_text("* mine\n")
    resolved = resolve_routines([str(mine)], d)
    names = {p.name for p in resolved}
    assert names == {"usrini.f", "usrout.f", "mgdraw.f"}
    mg = next(p for p in resolved if p.name == "mgdraw.f")
    assert mg.read_text() == "* mine\n"  # override wins


def test_resolve_routines_extra(tmp_path):
    d = _defaults(tmp_path)
    extra = tmp_path / "source.f"
    extra.write_text("* extra\n")
    names = {p.name for p in resolve_routines([str(extra)], d)}
    assert names == {"usrini.f", "usrout.f", "mgdraw.f", "source.f"}


def test_build_command_ttree(tmp_path):
    d = _defaults(tmp_path)
    routines = resolve_routines([], d)
    cmd = build_command({"rntuple": False}, "/tmp/b", routines)
    joined = " ".join(cmd)
    assert cmd[0] == "make" and "-C" in cmd and "/tmp/b" in joined
    assert "USE_RNTUPLE=0" in joined
    assert "OBJS=" in joined and "usrini.o" in joined and "mgdraw.o" in joined


def test_build_command_rntuple_and_name_and_extra(tmp_path):
    d = _defaults(tmp_path)
    routines = resolve_routines([str(tmp_path / "source.f")], d)
    cmd = build_command({"rntuple": True, "name": "myexe"}, "/tmp/b", routines)
    joined = " ".join(cmd)
    assert "USE_RNTUPLE=1" in joined and "NAME=myexe" in joined
    assert "source.o" in joined


def test_resolve_routines_use_defaults_false_only_listed(tmp_path):
    d = _defaults(tmp_path)
    mine = tmp_path / "mine.f"
    mine.write_text("* mine\n")
    got = [p.name for p in resolve_routines([str(mine)], d, use_defaults=False)]
    assert got == ["mine.f"]  # no defaults injected


def test_resolve_routines_false_warns_without_usrini(tmp_path, capsys):
    d = _defaults(tmp_path)
    mine = tmp_path / "mine.f"
    mine.write_text("* mine\n")
    resolve_routines([str(mine)], d, use_defaults=False)
    assert "usrini" in capsys.readouterr().err.lower()  # warning on stderr


def test_build_command_objs_from_resolved(tmp_path):
    d = _defaults(tmp_path)
    routines = resolve_routines([str(tmp_path / "extra.f")], d, use_defaults=True)
    cmd = build_command({"rntuple": True, "name": "myexe"}, "/tmp/b", routines)
    j = " ".join(cmd)
    assert "USE_RNTUPLE=1" in j and "NAME=myexe" in j
    assert "usrini.o" in j and "usrout.o" in j and "mgdraw.o" in j and "extra.o" in j


def test_compile_exe_persists_and_skips(tmp_path, monkeypatch):
    d = _defaults(tmp_path)
    exe = tmp_path / "out" / "fluka_custom_exe"
    calls = {"make": 0}

    def fake_run(cmd, **kw):
        calls["make"] += 1
        bi = cmd.index("-C")
        build_dir = Path(cmd[bi + 1])
        name = next(a.split("=", 1)[1] for a in cmd if a.startswith("NAME="))
        outp = build_dir / "RootFlukaExecutables" / name
        outp.parent.mkdir(parents=True, exist_ok=True)
        outp.write_text("BIN")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr("fluka.cli.compile._DEFAULTS_DIR", d)
    section = {"routines": [], "name": "rootfluka", "exe_path": str(exe)}
    got = compile_exe(section, force=True)
    assert Path(got) == exe and exe.read_text() == "BIN" and calls["make"] == 1
    compile_exe(section, force=False)  # exists, not forced -> skip
    assert calls["make"] == 1
    compile_exe(section, force=True)  # forced -> rebuild
    assert calls["make"] == 2


def test_rejects_unsafe_make_names_before_execution(tmp_path, monkeypatch):
    cases = [
        {"name": "../target"},
        {"name": "bad;name"},
        {"name": "$(MAKE)"},
        {"routines": [str(tmp_path / "Makefile")]},
        {"routines": [str(tmp_path / "two words.f")]},
    ]
    monkeypatch.setattr(subprocess, "run", lambda *_a, **_kw: pytest.fail("unexpected make"))
    for opts in cases:
        with pytest.raises(ValueError):
            compile_exe({"_config_dir": str(tmp_path), **opts})


def test_failed_install_keeps_prior_binary(tmp_path, monkeypatch):
    exe = tmp_path / "bin" / "old"
    exe.parent.mkdir()
    exe.write_bytes(b"old executable")

    def build(cmd, **kwargs):
        out = Path(cmd[2]) / "RootFlukaExecutables" / "rootfluka"
        out.parent.mkdir()
        out.write_bytes(b"new binary")

    def fail_install(self, target):
        assert Path(target) == exe
        raise OSError("no space")

    monkeypatch.setattr(subprocess, "run", build)
    monkeypatch.setattr(Path, "replace", fail_install)
    with pytest.raises(OSError, match="no space"):
        compile_exe({"exe_path": str(exe)}, force=True)
    assert exe.read_bytes() == b"old executable"
    assert list(exe.parent.iterdir()) == [exe]
