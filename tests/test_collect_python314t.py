
"""Offline tests for the Python 3.14t pilot collector."""

import json
from pathlib import Path
import pytest

from scripts import collect_python314t as collector


def test_compile_command_uses_explicit_interpreter_and_platform():
    requirements = Path("/tmp/requirements.in")
    regular = Path("/usr/bin/python3.14")
    threaded = Path("/tmp/python3.14t")
    output = Path("/tmp/result.txt")

    regular_cmd = collector.compile_command(
        requirements, regular, "linux-x86_64", output
    )
    threaded_cmd = collector.compile_command(
        requirements, threaded, "linux-x86_64", output
    )

    assert regular_cmd[regular_cmd.index("--python") + 1] == str(regular)
    assert threaded_cmd[threaded_cmd.index("--python") + 1] == str(threaded)

    assert "x86_64-manylinux_2_39" in regular_cmd
    assert "--no-build" in regular_cmd
    assert "--no-config" in regular_cmd

    assert "--python-version" not in regular_cmd
    assert "--python-version" not in threaded_cmd


def test_collector_separates_resolution_refusals_from_errors():
    assert collector.classify(0, "Resolved 1 package") == "resolved"

    assert collector.classify(
        1, "error: No solution found when resolving dependencies"
    ) == "no-solution"

    assert collector.classify(
        1, "error: Failed to fetch package metadata"
    ) == "error"

    assert collector.classify(2, "invalid argument") == "error"


REGULAR_INFO = {
    "implementation": "cpython",
    "version": [3, 14],
    "abiflags": "",
    "gil_disabled": False,
}

THREADED_INFO = {
    "implementation": "cpython",
    "version": [3, 14],
    "abiflags": "t",
    "gil_disabled": True,
}


def test_interpreter_validation_accepts_correct_abis():
    collector.validate_interpreters(REGULAR_INFO, THREADED_INFO)


@pytest.mark.parametrize(
    ("regular", "threaded"),
    [
        ({**REGULAR_INFO, "gil_disabled": True}, THREADED_INFO),
        (REGULAR_INFO, {**THREADED_INFO, "gil_disabled": False}),
        (REGULAR_INFO, {**THREADED_INFO, "version": [3, 15]}),
    ],
)
def test_interpreter_validation_rejects_wrong_configuration(regular, threaded):
    with pytest.raises(ValueError):
        collector.validate_interpreters(regular, threaded)



def test_pip_platforms_include_older_compatible_tags():
    linux = collector.pip_platforms("linux-x86_64")
    macos = collector.pip_platforms("macos-arm64")
    windows = collector.pip_platforms("win-amd64")

    assert linux[0] == "manylinux_2_39_x86_64"
    assert "manylinux_2_17_x86_64" in linux
    assert "manylinux2014_x86_64" in linux

    assert len(macos) == 21
    assert "macosx_14_0_arm64" in macos
    assert "macosx_11_0_universal2" in macos
    assert "macosx_10_4_universal2" in macos

    assert windows == ["win_amd64"]


def test_pip_command_targets_cp314t_without_dependencies():
    command = collector.pip_download_command(
        "tensorflow==2.22.0",
        "linux-x86_64",
        Path("/tmp/wheels"),
        "3.14.10",
    )

    assert command[:4] == [
        "python", "-m", "pip", "download"
    ]
    assert "tensorflow==2.22.0" in command
    assert "--no-deps" in command
    assert "--only-binary=:all:" in command

    assert command[command.index("--abi") + 1] == "cp314t"
    assert command[command.index("--python-version") + 1] == "3.14.10"

    assert command.count("--platform") > 1
    assert "--dest" in command

def test_pip_classification_distinguishes_no_match_from_errors():
    assert collector.classify_pip(0, "Saved package.whl") == "wheel"

    assert collector.classify_pip(
        1,
        "ERROR: No matching distribution found for tensorflow==2.22.0",
    ) == "no-match"

    assert collector.classify_pip(
        1,
        "WARNING: Retrying after connection failure\n"
        "ERROR: No matching distribution found for tensorflow==2.22.0",
    ) == "error"

    assert collector.classify_pip(
        2, "No module named pip"
    ) == "error"


def test_pip_probe_preserves_no_match_evidence(tmp_path, monkeypatch):
    from subprocess import CompletedProcess

    def fake_run(command, **kwargs):
        assert command[command.index("--abi") + 1] == "cp314t"
        assert command[command.index("--python-version") + 1] == "3.14.10"
        assert command[command.index("--platform") + 1] == "win_amd64"

        return CompletedProcess(
            command,
            1,
            stdout="",
            stderr=(
                "ERROR: No matching distribution found "
                "for tensorflow==2.22.0"
            ),
        )

    monkeypatch.setattr(collector.subprocess, "run", fake_run)

    result = collector.pip_probe(
        "tensorflow==2.22.0",
        "win-amd64",
        "3.14.10",
        tmp_path,
    )

    assert result["status"] == "no-match"
    assert result["wheels"] == []
    assert result["command"]
    assert (tmp_path / result["log"]).is_file()

def test_read_resolved_pins_extracts_all_dependencies(tmp_path):
    lock = tmp_path / "resolved.txt"
    lock.write_text(
        "# Autogenerated by uv\n"
        "numpy==2.3.5\n"
        "    # via tensorflow\n"
        "tensorflow==2.22.0\n"
        "    # via -r requirements.in\n"
        "h5py==3.14.0\n",
        encoding="utf-8",
    )

    assert collector.read_resolved_pins(lock) == [
        "numpy==2.3.5",
        "tensorflow==2.22.0",
        "h5py==3.14.0",
    ]


def test_read_resolved_pins_rejects_unsupported_entries(tmp_path):
    lock = tmp_path / "resolved.txt"
    lock.write_text(
        "numpy==2.3.5\n"
        "example @ https://example.org/example.whl\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="unsupported resolution entry"):
        collector.read_resolved_pins(lock)


def test_read_resolved_pins_rejects_duplicate_names(tmp_path):
    lock = tmp_path / "resolved.txt"
    lock.write_text(
        "my_package==1.0\n"
        "my-package==2.0\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="duplicate package"):
        collector.read_resolved_pins(lock)

def test_verify_resolved_pins_checks_selected_packages(tmp_path, monkeypatch):
    resolution = tmp_path / "regular.txt"
    resolution.write_text(
        "tensorflow==2.22.0\n"
        "h5py==3.15.1\n"
        "numpy==2.5.5\n",
        encoding="utf-8",
    )

    calls = []

    def fake_pip_probe(spec, target, python_version, out):
        calls.append((spec, target, python_version, out))
        return {
            "status": "no-match" if spec.startswith("tensorflow") else "wheel",
            "log": "pip-win-amd64.log",
            "wheels": [],
        }

    monkeypatch.setattr(collector, "pip_probe", fake_pip_probe)

    results = collector.verify_resolved_pins(
        resolution,
        "win-amd64",
        "3.14.10",
        tmp_path,
        {"tensorflow", "h5py"},
    )

    assert [result["spec"] for result in results] == [
        "tensorflow==2.22.0",
        "h5py==3.15.1",
    ]
    assert [result["status"] for result in results] == [
        "no-match",
        "wheel",
    ]

    assert len(calls) == 2
    assert calls[0][3] != calls[1][3]


def test_verify_resolved_pins_rejects_unknown_package(tmp_path):
    resolution = tmp_path / "regular.txt"
    resolution.write_text("numpy==2.5.5\n", encoding="utf-8")

    with pytest.raises(ValueError, match="not present"):
        collector.verify_resolved_pins(
            resolution,
            "linux-x86_64",
            "3.14.10",
            tmp_path,
            {"nonexistent-package"},
        )


BASE_ARGS = [
    "--regular", "/usr/bin/python3.14",
    "--threaded", "/tmp/python3.14t",
    "--out", "/tmp/wheelgap-314t/owner__name",
]

PROBED_REGULAR = {**REGULAR_INFO, "micro": 10}
PROBED_THREADED = {**THREADED_INFO, "micro": 10}


def fake_interpreters(monkeypatch):
    monkeypatch.setattr(
        collector,
        "interpreter_info",
        lambda path: PROBED_REGULAR if path == Path("/usr/bin/python3.14") else PROBED_THREADED,
    )
    monkeypatch.setattr(collector, "validate_interpreters", lambda regular, threaded: None)


def test_parse_arguments_accepts_a_spec_or_a_requirements_file():
    args = collector.parse_arguments(["--spec", "tensorflow==2.22.0", *BASE_ARGS])
    assert args.spec == "tensorflow==2.22.0"
    assert args.requirements is None

    args = collector.parse_arguments(
        ["--requirements", "/tmp/requirements.txt", *BASE_ARGS]
    )
    assert args.spec is None
    assert args.requirements == Path("/tmp/requirements.txt")


@pytest.mark.parametrize(
    "argv",
    [
        [*BASE_ARGS],
        ["--spec", "tensorflow==2.22.0", "--requirements", "/tmp/r.txt", *BASE_ARGS],
    ],
)
def test_parse_arguments_requires_exactly_one_input(argv):
    with pytest.raises(SystemExit):
        collector.parse_arguments(argv)


def test_collect_probes_a_requirements_file_without_a_spec(tmp_path, monkeypatch):
    requirements = tmp_path / "requirements.txt"
    requirements.write_text("numpy==2.5.5\n", encoding="utf-8")

    fake_interpreters(monkeypatch)

    seen = []

    def fake_probe(req, interpreter, target, variant, out):
        seen.append(str(req))
        return {
            "status": "resolved",
            "exit_code": 0,
            "log": f"{target}-{variant}.log",
            "resolution": f"{target}-{variant}.txt",
        }

    monkeypatch.setattr(collector, "probe", fake_probe)

    out = tmp_path / "evidence"
    data = collector.collect(
        None,
        Path("/usr/bin/python3.14"),
        Path("/tmp/python3.14t"),
        out,
        requirements=requirements,
    )

    pilot = json.loads((out / "pilot.json").read_text(encoding="utf-8"))
    assert pilot["spec"] is None
    assert pilot["requirements"] == str(requirements.resolve())
    assert seen == [str(requirements.resolve())] * 6
    assert not (out / "requirements.in").exists()
    assert all(target["direct_pip"] is None for target in pilot["targets"].values())


def test_collect_rejects_a_missing_requirements_file(tmp_path, monkeypatch):
    fake_interpreters(monkeypatch)

    with pytest.raises(SystemExit, match="no such requirements file"):
        collector.collect(
            None,
            Path("/usr/bin/python3.14"),
            Path("/tmp/python3.14t"),
            tmp_path / "evidence",
            requirements=tmp_path / "absent.txt",
        )
