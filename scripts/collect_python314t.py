
"""Collect preliminary Python 3.14 vs 3.14t wheel-resolution evidence.

Usage:
    python3 scripts/collect_python314t.py \
        --spec 'tensorflow==2.22.0' \
        --regular /usr/bin/python3.14 \
        --threaded /path/to/python3.14t \
        --out /tmp/wheelgap-318-collector/tensorflow

    python3 scripts/collect_python314t.py \
        --requirements /tmp/wheelgap-318-collector/comfyui/requirements.txt \
        --regular /usr/bin/python3.14 \
        --threaded /path/to/python3.14t \
        --out /tmp/wheelgap-318-collector/comfyui

This is diagnostic evidence, not the validated publication snapshot.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import os
import subprocess
from datetime import date
from pathlib import Path

TARGETS = {
    "linux-x86_64": "x86_64-manylinux_2_39",
    "macos-arm64": "aarch64-apple-darwin",
    "win-amd64": "x86_64-pc-windows-msvc",
}

def pip_platforms(target: str) -> list[str]:
    """All compatible wheel platform tags for the target."""
    if target == "linux-x86_64":
        return [
            *(f"manylinux_2_{n}_x86_64" for n in range(39, 4, -1)),
            "manylinux2014_x86_64",
            "manylinux2010_x86_64",
            "manylinux1_x86_64",
        ]

    if target == "macos-arm64":
        tags = [
            f"macosx_{major}_0_{arch}"
            for major in range(14, 10, -1)
            for arch in ("arm64", "universal2")
        ]
        tags.extend(
            f"macosx_10_{minor}_universal2"
            for minor in range(16, 3, -1)
        )
        return tags

    if target == "win-amd64":
        return ["win_amd64"]

    raise ValueError(f"unsupported target: {target}")

def pip_download_command(
    spec: str,
    target: str,
    destination: Path,
    python_version: str,
    pip_python: str = "python",
) -> list[str]:
    """Construct an independent, wheel-only cp314t check."""
    command = [
        pip_python,
        "-m", "pip", "download", spec,
        "--no-deps",
        "--only-binary=:all:",
        "--python-version", python_version,
        "--implementation", "cp",
        "--abi", "cp314t",
    ]

    for platform in pip_platforms(target):
        command.extend(["--platform", platform])

    command.extend([
        "--index-url", "https://pypi.org/simple",
        "--dest", str(destination),
    ])

    return command

def classify_pip(returncode: int, output: str) -> str:
    """Distinguish a pip wheel match, no-match, and execution error."""
    if returncode == 0:
        return "wheel"

    infrastructure_errors = (
        "WARNING: Retrying",
        "Could not fetch URL",
        "Temporary failure in name resolution",
        "ConnectionError",
        "ReadTimeoutError",
        "SSLError",
    )

    if any(message in output for message in infrastructure_errors):
        return "error"

    if "No matching distribution found for" in output:
        return "no-match"

    return "error"


def pip_probe(
    spec: str,
    target: str,
    python_version: str,
    out: Path,
) -> dict:
    """Check a package directly with pip and preserve the evidence."""
    destination = out / f"pip-{target}-wheels"
    destination.mkdir(parents=True, exist_ok=True)

    for wheel in destination.glob("*.whl"):
        wheel.unlink()

    log = out / f"pip-{target}.log"
    command = pip_download_command(
        spec,
        target,
        destination,
        python_version,
        pip_python=sys.executable,
    )

    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            check=False,
            timeout=180,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        log.write_text(str(error) + "\n", encoding="utf-8")
        return {
            "status": "error",
            "command": command,
            "log": log.name,
            "wheels": [],
        }

    output = result.stdout + "\n" + result.stderr
    log.write_text(output, encoding="utf-8")

    status = classify_pip(result.returncode, output)
    wheels = sorted(wheel.name for wheel in destination.glob("*.whl"))

    if status == "wheel" and not wheels:
        status = "error"

    return {
        "status": status,
        "command": command,
        "log": log.name,
        "wheels": wheels,
    }

def compile_command(
    requirements: Path,
    interpreter: Path,
    target: str,
    output: Path,
) -> list[str]:
    """Build a wheel-only uv command for one interpreter and platform."""
    return [
        "uv",
        "pip",
        "compile",
        str(requirements),
        "--no-build",
        "--python",
        str(interpreter),
        "--python-platform",
        TARGETS[target],
        "--index-url",
        "https://pypi.org/simple",
        "--no-config",
        "--output-file",
        str(output),
    ]

PIN = re.compile(
    r"(?P<name>[A-Za-z0-9][A-Za-z0-9_.-]*)=="
    r"(?P<version>[0-9][A-Za-z0-9.+!_-]*)"
)


def read_resolved_pins(path: Path) -> list[str]:
    """Read exact pins from uv's wheel-only resolution output.

    Reject unsupported entries rather than silently omitting dependencies.
    """
    pins = []
    seen = set()

    for number, raw in enumerate(
        path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        line = raw.strip()

        if not line or line.startswith("#"):
            continue

        match = PIN.fullmatch(line)
        if match is None:
            raise ValueError(
                f"{path}:{number}: unsupported resolution entry: {line}"
            )

        name = match.group("name")
        version = match.group("version")
        canonical = re.sub(r"[-_.]+", "-", name).lower()

        if canonical in seen:
            raise ValueError(f"{path}:{number}: duplicate package: {name}")

        seen.add(canonical)
        pins.append(f"{name}=={version}")

    if not pins:
        raise ValueError(f"{path}: no pinned packages found")

    return pins

def verify_resolved_pins(
    resolution: Path,
    target: str,
    python_version: str,
    out: Path,
    names: set[str],
) -> list[dict]:
    """Check selected baseline pins against the free-threaded wheel ABI.

    These are exact-version wheel checks, not definitive dependency
    blockers: another version might satisfy the project's constraints.
    """
    if not names:
        raise ValueError("at least one package name is required")

    selected = {
        re.sub(r"[-_.]+", "-", name).lower()
        for name in names
    }

    pins = read_resolved_pins(resolution)
    available = {
        re.sub(r"[-_.]+", "-", spec.split("==", 1)[0]).lower()
        for spec in pins
    }

    missing = selected - available
    if missing:
        raise ValueError(
            f"packages not present in baseline resolution: {sorted(missing)}"
        )

    results = []

    for spec in pins:
        name = spec.split("==", 1)[0]
        canonical = re.sub(r"[-_.]+", "-", name).lower()

        if canonical not in selected:
            continue

        evidence_dir = out / "pin-checks" / target / canonical
        evidence_dir.mkdir(parents=True, exist_ok=True)

        evidence = pip_probe(
            spec,
            target,
            python_version,
            evidence_dir,
        )

        results.append({
            "spec": spec,
            "target": target,
            "status": evidence["status"],
            "evidence_dir": str(evidence_dir),
            "log": evidence["log"],
            "wheels": evidence["wheels"],
        })

    return results

def classify(returncode: int, output: str) -> str:
    """Distinguish a resolver refusal from an execution error."""
    if returncode == 0:
        return "resolved"
    if "No solution found when resolving dependencies" in output:
        return "no-solution"
    return "error"


def probe(
    requirements: Path,
    interpreter: Path,
    target: str,
    variant: str,
    out: Path,
) -> dict:
    """Run one resolution and preserve its complete diagnostic output."""
    prefix = f"{target}-{variant}"
    lock = out / f"{prefix}.txt"
    log = out / f"{prefix}.log"

    lock.unlink(missing_ok=True)

    env = os.environ.copy()
    env.pop("MACOSX_DEPLOYMENT_TARGET", None)
    if target == "macos-arm64":
        env["MACOSX_DEPLOYMENT_TARGET"] = "14.0"

    result = subprocess.run(
        compile_command(requirements, interpreter, target, lock),
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )

    output = result.stdout + "\n" + result.stderr
    log.write_text(output, encoding="utf-8")

    status = classify(result.returncode, output)
    return {
        "status": status,
        "exit_code": result.returncode,
        "log": log.name,
        "resolution": lock.name if status == "resolved" else None,
    }



def collect(
    spec: str | None,
    regular: Path,
    threaded: Path,
    out: Path,
    requirements: Path | None = None,
) -> dict:
    """Collect resolution evidence for one pinned spec or dependency file.

    A pinned spec is written to requirements.in as before. A repository
    dependency file is copied in under its own name, so uv still detects its
    format (requirements.txt, pyproject.toml). Without a single spec to
    confirm, a candidate blocker from a file is recorded without a direct
    pip check; the blocking package is curated afterwards from the logs.
    """
    if spec is not None and requirements is not None:
        raise ValueError("spec and requirements are mutually exclusive")
    if spec is None and requirements is None:
        raise ValueError("either a pinned spec or a requirements file is required")

    regular_info = interpreter_info(regular)
    threaded_info = interpreter_info(threaded)
    validate_interpreters(regular_info, threaded_info)

    python_version = (
        f"{threaded_info['version'][0]}."
        f"{threaded_info['version'][1]}."
        f"{threaded_info['micro']}"
    )

    out = out.resolve()
    out.mkdir(parents=True, exist_ok=True)

    if requirements is None:
        source = out / "requirements.in"
        source.write_text(spec + "\n", encoding="utf-8")
    else:
        source = out / requirements.name
        source.write_text(
            requirements.read_text(encoding="utf-8"), encoding="utf-8"
        )

    data = {
        "generated": date.today().isoformat(),
        "spec": spec,
        "requirements": (
            {"file": source.name, "source": str(requirements)}
            if requirements is not None
            else None
        ),
        "interpreters": {
            "regular": str(regular),
            "threaded": str(threaded),
        },
        "interpreter_details": {
            "regular": regular_info,
            "threaded": threaded_info,
        },
        "targets": {},
    }

    for target in TARGETS:
        regular_result = probe(source, regular, target, "regular", out)
        threaded_result = probe(source, threaded, target, "threaded", out)

        candidate = (
            regular_result["status"] == "resolved"
            and threaded_result["status"] == "no-solution"
        )

        direct_pip = (
            pip_probe(spec, target, python_version, out)
            if candidate and spec is not None
            else None
        )

        data["targets"][target] = {
            "regular": regular_result,
            "threaded": threaded_result,
            "blocker_candidate": candidate,
            "direct_pip": direct_pip,
        }

        print(
            f"{target}: regular={regular_result['status']} "
            f"threaded={threaded_result['status']} "
            f"candidate={candidate}"
        )

    (out / "pilot.json").write_text(
        json.dumps(data, indent=2) + "\n",
        encoding="utf-8",
    )

    return data


def interpreter_info(interpreter: Path) -> dict:
    """Inspect the actual Python interpreter and record its ABI."""
    probe_code = (
        "import json, sys, sysconfig; "
        "print(json.dumps({"
        "'implementation': sys.implementation.name, "
        "'version': list(sys.version_info[:2]), "
        "'micro': sys.version_info.micro, "
        "'abiflags': sys.abiflags, "
        "'gil_disabled': bool(sysconfig.get_config_var('Py_GIL_DISABLED'))"
        "}))"
    )

    result = subprocess.run(
        [str(interpreter), "-c", probe_code],
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )

    return json.loads(result.stdout)

def validate_interpreters(regular: dict, threaded: dict) -> None:
    """Require GIL-enabled CPython 3.14 and free-threaded CPython 3.14t."""
    if (
        regular.get("implementation") != "cpython"
        or regular.get("version") != [3, 14]
        or regular.get("gil_disabled") is not False
        or not isinstance(regular.get("abiflags"), str)
        or "t" in regular["abiflags"]
    ):
        raise ValueError("regular interpreter must be GIL-enabled CPython 3.14")

    if (
        threaded.get("implementation") != "cpython"
        or threaded.get("version") != [3, 14]
        or threaded.get("gil_disabled") is not True
        or not isinstance(threaded.get("abiflags"), str)
        or "t" not in threaded["abiflags"]
    ):
        raise ValueError("threaded interpreter must be free-threaded CPython 3.14t")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument(
        "--spec",
        help="one pinned requirement, e.g. 'name==version'",
    )
    inputs.add_argument(
        "--requirements",
        type=Path,
        help=(
            "a repository dependency file (requirements.txt or "
            "pyproject.toml) fetched at the project's recorded commit"
        ),
    )
    parser.add_argument("--regular", type=Path, required=True)
    parser.add_argument("--threaded", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    data = collect(
        args.spec,
        args.regular,
        args.threaded,
        args.out,
        requirements=args.requirements,
    )

    if any(
        result[variant]["status"] == "error"
        for result in data["targets"].values()
        for variant in ("regular", "threaded")
    ):
        return 2
    if any(
        result["direct_pip"] is not None
        and result["direct_pip"]["status"] == "error"
        for result in data["targets"].values()
    ):
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
