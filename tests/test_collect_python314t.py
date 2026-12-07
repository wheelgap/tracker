
"""Offline tests for the Python 3.14t pilot collector."""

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
