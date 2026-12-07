
"""Collect preliminary Python 3.14 vs 3.14t wheel-resolution evidence.

Usage:
    python3 scripts/collect_python314t.py \
        --spec 'tensorflow==2.22.0' \
        --regular /usr/bin/python3.14 \
        --threaded /path/to/python3.14t \
        --out /tmp/wheelgap-318-collector/tensorflow

This is diagnostic evidence, not the validated publication snapshot.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
from datetime import date
from pathlib import Path

TARGETS = {
    "linux-x86_64": "x86_64-manylinux_2_39",
    "macos-arm64": "aarch64-apple-darwin",
    "win-amd64": "x86_64-pc-windows-msvc",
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


def collect(spec: str, regular: Path, threaded: Path, out: Path) -> dict:
    """Collect resolution evidence for one pinned package specification."""
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=True)

    requirements = out / "requirements.in"
    requirements.write_text(spec + "\n", encoding="utf-8")

    data = {
        "generated": date.today().isoformat(),
        "spec": spec,
        "interpreters": {
            "regular": str(regular),
            "threaded": str(threaded),
        },
        "targets": {},
    }

    for target in TARGETS:
        regular_result = probe(requirements, regular, target, "regular", out)
        threaded_result = probe(requirements, threaded, target, "threaded", out)

        candidate = (
            regular_result["status"] == "resolved"
            and threaded_result["status"] == "no-solution"
        )

        data["targets"][target] = {
            "regular": regular_result,
            "threaded": threaded_result,
            "blocker_candidate": candidate,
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
    parser.add_argument("--spec", required=True)
    parser.add_argument("--regular", type=Path, required=True)
    parser.add_argument("--threaded", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    data = collect(args.spec, args.regular, args.threaded, args.out)

    if any(
        result[variant]["status"] == "error"
        for result in data["targets"].values()
        for variant in ("regular", "threaded")
    ):
        return 2

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
