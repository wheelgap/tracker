
"""Assemble the Python 3.14t projects snapshot from committed code.

Usage:
    python3 scripts/assemble_python314t_snapshot.py plan \
        --base data/python-3.15-projects.json \
        --out /tmp/wheelgap-314t/plan.json

    python3 scripts/assemble_python314t_snapshot.py merge \
        --base data/python-3.15-projects.json \
        --results /tmp/wheelgap-314t/results.json \
        --generated 2026-12-10 --uv 0.13.10 --wheelgap 0.19.0 \
        --out data/python-3.14t-projects.json

`plan` derives the exact recheck work list from the committed 3.15
snapshot: the collector command per pinned PyPI installation and, for every
project read from a repository dependency file, the raw URL of that file at
the recorded commit. Substitute the two interpreter paths in the emitted
commands (/path/to/python3.14 and /path/to/python3.14t) with the real ones.

`merge` combines the 3.15 snapshot with one py314t outcome per target per
project plus the curated blockers into the assembled snapshot: the 3.15
not-counted entries are carried over unchanged, a recheck that is null on
every target lands in not_counted as `not_wheels_before`, the top-level
candidate counts are derived, and nothing is written unless the assembled
file passes the page's own check().

The results file is keyed by repo and looks like:

    {"owner/name": {"py314t": {"linux-x86_64": true, "macos-arm64": false,
                               "win-amd64": null},
                    "blockers": [...]}}
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

try:
    from . import build_python315_page as page
except ImportError:
    import build_python315_page as page  # noqa: F401  (run as a script)

REGULAR = "/path/to/python3.14"
THREADED = "/path/to/python3.14t"
OUTCOME = "py314t"
NOT_WHEELS_BEFORE = "not_wheels_before"
BASELINE = "3.14"
PYTHON_RELEASED = "2025-10-07"
TARGETS = tuple(page.TARGETS)
NOT_COUNTED_FIELDS = {"repo", "stars", "why"}
BLOCKER_FIELDS = ("package", "version", "fixed_in", "has_sdist", "targets", "note")

PINNED_INSTALL = re.compile(
    r"^pip install (?P<spec>[A-Za-z0-9][A-Za-z0-9_.-]*==[0-9][A-Za-z0-9.+!_-]*)$"
)
REPO_FILES = {
    "pip install -r requirements.txt": "requirements.txt",
    "pip install . (pyproject.toml dependencies)": "pyproject.toml",
}


def safe_name(name: str) -> str:
    """A filesystem-safe directory fragment for a project name."""
    return re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-") or "project"


def collector_command(out: Path, spec: str | None, requirements: Path | None) -> list[str]:
    """The committed collector command for one project recheck."""
    command = ["python3", "scripts/collect_python314t.py"]
    if spec is not None:
        command += ["--spec", spec]
    else:
        assert requirements is not None
        command += ["--requirements", str(requirements)]
    command += [
        "--regular", REGULAR,
        "--threaded", THREADED,
        "--out", str(out),
    ]
    return command


def plan(base: dict) -> dict:
    """The exact recheck work list for every project in the 3.15 snapshot."""
    problems = page.check(base)
    if problems:
        raise ValueError(
            "the base snapshot fails the page's check(): " + "; ".join(problems[:5])
        )

    pinned = []
    repo_files = []
    for index, project in enumerate(base["projects"], start=1):
        repo = project["repo"]
        slug = f"{index:03d}-{safe_name(project['name'])}"
        out = Path("/tmp/wheelgap-314t") / slug
        install = project["install"]

        match = PINNED_INSTALL.fullmatch(install)
        if match is not None:
            pinned.append({
                "repo": repo,
                "spec": match["spec"],
                "command": collector_command(out, match["spec"], None),
            })
            continue

        filename = REPO_FILES.get(install)
        if filename is None:
            raise ValueError(
                f"{repo}: unsupported install string for a recheck: {install!r}"
            )

        raw_url = (
            f"https://raw.githubusercontent.com/{repo}/{project['sha']}/{filename}"
        )
        download = Path("/tmp/wheelgap-314t") / "downloads" / slug / filename
        repo_files.append({
            "repo": repo,
            "file": filename,
            "raw_url": raw_url,
            "download": str(download),
            "download_command": ["curl", "-fsSL", raw_url, "-o", str(download)],
            "command": collector_command(out, None, download),
        })

    return {
        "python": "3.14t",
        "base": "python-3.15-projects.json",
        "regular": REGULAR,
        "threaded": THREADED,
        "pinned": pinned,
        "repo_files": repo_files,
    }


def validate_outcome(repo: str, outcome: dict) -> None:
    """One py314t result per target: true, false or null."""
    if not isinstance(outcome, dict) or set(outcome) != set(TARGETS):
        raise ValueError(
            f"{repo}: py314t must have exactly the targets {list(TARGETS)}"
        )
    for target, value in outcome.items():
        if value is not None and not isinstance(value, bool):
            raise ValueError(f"{repo}: py314t[{target}] must be true, false or null")


def validate_blockers(repo: str, blockers: object) -> None:
    """The curated blockers, in the shape the snapshot carries."""
    if not isinstance(blockers, list):
        raise ValueError(f"{repo}: blockers isn't a list")
    for blocker in blockers:
        if not isinstance(blocker, dict):
            raise ValueError(f"{repo}: blocker isn't an object")
        missing = [field for field in BLOCKER_FIELDS if field not in blocker]
        if missing:
            raise ValueError(f"{repo}: blocker is missing {missing}")
        targets = blocker["targets"]
        if not (isinstance(targets, list) and set(targets) <= set(TARGETS)):
            raise ValueError(
                f"{repo}: blocker targets must be a subset of {list(TARGETS)}"
            )


def merge(
    base: dict,
    results: dict,
    *,
    generated: str,
    uv: str,
    wheelgap: str,
    python_released: str = PYTHON_RELEASED,
) -> dict:
    """Assemble the 3.14t snapshot from the 3.15 base and the recheck results.

    Raises ValueError instead of writing anything the page's check() would
    reject, so the caller only writes a file this function approved.
    """
    base_projects = {p["repo"] for p in base["projects"]}
    unknown = set(results) - base_projects
    if unknown:
        raise ValueError(
            f"results for repos that are not in the base snapshot: {sorted(unknown)}"
        )
    missing = base_projects - set(results)
    if missing:
        raise ValueError(f"missing results for base projects: {sorted(missing)}")

    projects = []
    dropped = []
    for project in base["projects"]:
        repo = project["repo"]
        result = results[repo]
        if not isinstance(result, dict) or set(result) != {OUTCOME, "blockers"}:
            raise ValueError(
                f"{repo}: each result must have exactly py314t and blockers"
            )
        py314t = result[OUTCOME]
        blockers = result["blockers"]
        validate_outcome(repo, py314t)
        validate_blockers(repo, blockers)

        if all(value is None for value in py314t.values()):
            dropped.append({
                "repo": repo,
                "stars": project["stars"],
                "why": NOT_WHEELS_BEFORE,
            })
            continue

        entry = {
            "repo": repo,
            "area": project["area"],
            "stars": project["stars"],
            "sha": project["sha"],
            "install": project["install"],
            "blockers": blockers,
        }
        if "downloads_last_month" in project:
            entry["downloads_last_month"] = project["downloads_last_month"]
        entry["name"] = project["name"]
        entry[OUTCOME] = py314t
        projects.append(entry)

    if not projects:
        raise ValueError("every recheck is null; the snapshot would have no projects")

    not_counted = []
    for entry in base["not_counted"]:
        if not isinstance(entry, dict) or set(entry) != NOT_COUNTED_FIELDS:
            raise ValueError(
                f"{entry.get('repo') if isinstance(entry, dict) else entry}: "
                "base not_counted entry isn't repo, stars and why"
            )
        not_counted.append(dict(entry))
    not_counted += dropped

    candidates = len(projects) + len(not_counted)
    if candidates != base["candidates"]:
        raise ValueError(
            f"derived candidates {candidates} != base candidates "
            f"{base['candidates']}; a recheck must cover the same candidate pool"
        )

    assembled = {
        "schema": 1,
        "generated": generated,
        "python": "3.14t",
        "python_released": python_released,
        "baselines": [BASELINE],
        "uv": uv,
        "wheelgap": wheelgap,
        "targets": list(TARGETS),
        "glibc": base["glibc"],
        "macos": base["macos"],
        "candidates": candidates,
        "candidates_python": base["candidates_python"],
        "candidates_other": base["candidates_other"],
        "projects": projects,
        "not_counted": not_counted,
        "gap_index": base["gap_index"],
    }

    problems = page.check(assembled)
    if problems:
        raise ValueError(
            "the assembled snapshot fails the page's check(): "
            + "; ".join(problems[:5])
        )
    return assembled


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    plan_parser = sub.add_parser(
        "plan", help="print the recheck work list for the 3.15 snapshot"
    )
    plan_parser.add_argument("--base", type=Path, required=True)
    plan_parser.add_argument("--out", type=Path, help="also write the plan JSON here")

    merge_parser = sub.add_parser(
        "merge", help="assemble the 3.14t snapshot from the base and the results"
    )
    merge_parser.add_argument("--base", type=Path, required=True)
    merge_parser.add_argument("--results", type=Path, required=True)
    merge_parser.add_argument("--generated", required=True,
                              help="the recheck date, YYYY-MM-DD")
    merge_parser.add_argument("--uv", required=True)
    merge_parser.add_argument("--wheelgap", required=True)
    merge_parser.add_argument("--python-released", default=PYTHON_RELEASED)
    merge_parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    base = json.loads(args.base.read_text(encoding="utf-8"))

    if args.command == "plan":
        try:
            work = plan(base)
        except ValueError as error:
            print(f"assemble_python314t_snapshot: {error}", file=sys.stderr)
            return 2
        print(
            f"recheck {len(work['pinned'])} pinned installations and "
            f"{len(work['repo_files'])} repository dependency files; "
            f"substitute the regular and threaded interpreter paths first"
        )
        for entry in work["pinned"]:
            print("  " + " ".join(entry["command"]))
        for entry in work["repo_files"]:
            print("  " + " ".join(entry["download_command"]))
            print("  " + " ".join(entry["command"]))
        if args.out:
            args.out.write_text(
                json.dumps(work, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            print(f"wrote {args.out}")
        return 0

    results = json.loads(args.results.read_text(encoding="utf-8"))
    try:
        assembled = merge(
            base,
            results,
            generated=args.generated,
            uv=args.uv,
            wheelgap=args.wheelgap,
            python_released=args.python_released,
        )
    except ValueError as error:
        print(f"assemble_python314t_snapshot: {error}", file=sys.stderr)
        return 2

    dropped = len(assembled["not_counted"]) - len(base["not_counted"])
    print(
        f"assembled {len(assembled['projects'])} projects and "
        f"{len(assembled['not_counted'])} not counted "
        f"({dropped} new not_wheels_before), candidates "
        f"{assembled['candidates']}"
    )
    args.out.write_text(
        json.dumps(assembled, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
