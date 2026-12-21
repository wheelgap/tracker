
"""Recheck plan and assembly for the Python 3.14t projects snapshot (issue #378, item 4).

The 3.14t page rechecks the projects the Python 3.15 snapshot counted (data/python-3.15-projects.json):
which of them still install from wheels on free-threaded CPython 3.14t, as they do on regular 3.14.
The snapshot the page reads (data/python-3.14t-projects.json) was assembled by hand; this script commits
that assembly, so the page's method counts come from committed code and the committed 3.15 data.

  plan    from the 3.15 snapshot, the exact work list, one JSON per counted project: the collector
          command for a pinned spec, and for a repository dependency-file project the raw URL of its
          file at the recorded commit.

            python3 scripts/assemble_python314t_snapshot.py plan data/python-3.15-projects.json \\
                --out-dir /tmp/wheelgap-314t/plans

  merge   from the 3.15 snapshot and a results directory — one JSON per counted project: the py314t
          outcome on each target and the curated blockers — the assembled snapshot: the 3.15
          not_counted carried over, a recheck that is null on every target landing in not_counted as
          not_wheels_before, the top-level counts derived, and nothing written unless the result
          passes the page's own check().

            python3 scripts/assemble_python314t_snapshot.py merge data/python-3.15-projects.json \\
                --results-dir /tmp/wheelgap-314t/results --generated 2026-12-10 \\
                --python-released 2025-10-07 --uv 0.13.10 \\
                --out /tmp/wheelgap-314t/python-3.14t-projects.json

Nothing here fetches anything or runs a resolver: the resolutions are collect_python314t.py's (--spec
for a pinned project, --requirements for a repository dependency file fetched at the recorded commit)
against real 3.14 and 3.14t interpreters. A result file carries the repo, its py314t outcome per target
(true, false or null, null meaning the regular-3.14 baseline itself did not resolve from wheels there)
and the curated blockers; everything else the page needs comes from the 3.15 snapshot:

    {"repo": "OWNER/NAME",
     "py314t": {"linux-x86_64": true, "macos-arm64": false, "win-amd64": null},
     "blockers": [{"package": "numpy", "version": "2.5.5", "fixed_in": null, "has_sdist": false,
                   "targets": ["macos-arm64"], "note": "..."}],
     "downloads_last_month": 10017672}
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

if __package__:
    from . import build_python315_page as page
else:
    import build_python315_page as page

PY314T = "3.14t"
BASELINE = ["3.14"]
COLLECTOR = "python3 scripts/collect_python314t.py"
RAW = "https://raw.githubusercontent.com/{repo}/{sha}/{file}"
PINNED = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*==[A-Za-z0-9][A-Za-z0-9.+!_-]*")


def pin(install: str) -> str | None:
    """The pinned specification a project was checked with, if it was."""
    if not install.startswith("pip install "):
        return None
    spec = install[len("pip install "):].strip()
    return spec if PINNED.fullmatch(spec) else None


def requirements_file(install: str) -> str:
    """The dependency file a repository project was checked from."""
    if install.startswith("pip install -r "):
        return install[len("pip install -r "):].strip().split()[0]
    if install.startswith("pip install ."):
        return "pyproject.toml"
    raise ValueError(f"no committed recheck path for install {install!r}")


def slug(repo: str) -> str:
    """A stable file name for one OWNER/NAME."""
    return re.sub(r"[^a-z0-9._-]+", "__", repo.lower())


def plan(data: dict, out_dir: Path) -> int:
    """Write one plan file per counted 3.15 project, plus the manifest."""
    out_dir.mkdir(parents=True, exist_ok=True)
    entries = []
    for p in data["projects"]:
        spec = pin(p["install"])
        if spec is not None:
            details = {"kind": "pinned", "spec": spec}
            run = f"{COLLECTOR} --spec '{spec}'"
        else:
            name = requirements_file(p["install"])
            url = RAW.format(repo=p["repo"], sha=p["sha"], file=name)
            details = {
                "kind": "repo-file",
                "requirements_file": name,
                "requirements_url": url,
            }
            run = (
                f"curl -fsSL '{url}' -o {name} && {COLLECTOR} --requirements {name}"
            )
        entry = {
            "repo": p["repo"],
            **details,
            "collector_command": (
                f"{run} --regular /path/to/python3.14 --threaded /path/to/python3.14t "
                f"--out /tmp/wheelgap-314t/{slug(p['repo'])}"
            ),
        }
        entries.append(entry)
        (out_dir / f"{slug(p['repo'])}.json").write_text(
            json.dumps(entry, indent=2) + "\n", encoding="utf-8"
        )

    manifest = {
        "snapshot": "data/python-3.15-projects.json",
        "projects": len(entries),
        "pinned": sum(entry["kind"] == "pinned" for entry in entries),
        "repo-file": sum(entry["kind"] == "repo-file" for entry in entries),
    }
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    print(
        f"assemble_python314t_snapshot plan: {manifest['projects']} projects "
        f"({manifest['pinned']} pinned, {manifest['repo-file']} repo-file) -> {out_dir}"
    )
    return 0


def load_results(results_dir: Path) -> dict[str, dict]:
    """One result per project, keyed by repo, refusing anything ambiguous."""
    results: dict[str, dict] = {}
    for path in sorted(results_dir.glob("*.json")):
        try:
            result = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            sys.exit(f"assemble_python314t_snapshot merge: {path}: {error}")
        repo = result.get("repo") if isinstance(result, dict) else None
        if not isinstance(repo, str) or not page.safe_repo(repo):
            sys.exit(f"assemble_python314t_snapshot merge: {path}: no OWNER/NAME repo")
        if repo.lower() in results:
            sys.exit(f"assemble_python314t_snapshot merge: {repo} has two result files")
        results[repo.lower()] = result
    return results


def merge(
    data: dict,
    results_dir: Path,
    generated: str,
    python_released: str,
    uv: str,
    out: Path,
) -> int:
    """Assemble the 3.14t snapshot from the 3.15 snapshot and per-project results."""
    results = load_results(results_dir)

    counted = {p["repo"].lower() for p in data["projects"]}
    if missing := sorted(counted - set(results)):
        sys.exit(
            "assemble_python314t_snapshot merge: no result for "
            + ", ".join(missing[:10])
            + ("..." if len(missing) > 10 else "")
        )
    if unknown := sorted(set(results) - counted):
        sys.exit(
            "assemble_python314t_snapshot merge: result for a project the 3.15 snapshot did not "
            "count: " + ", ".join(unknown[:10]) + ("..." if len(unknown) > 10 else "")
        )

    projects = []
    not_counted = [dict(entry) for entry in data["not_counted"]]
    for p in data["projects"]:
        result = results[p["repo"].lower()]
        outcome = result.get("py314t")
        if not (
            isinstance(outcome, dict)
            and set(outcome) == set(page.TARGETS)
            and all(value is None or isinstance(value, bool) for value in outcome.values())
        ):
            sys.exit(
                f"assemble_python314t_snapshot merge: {p['repo']}: "
                "py314t isn't a true, false or null per target"
            )
        if all(value is None for value in outcome.values()):
            not_counted.append(
                {"repo": p["repo"], "stars": p["stars"], "why": "not_wheels_before"}
            )
            continue
        entry = {
            "repo": p["repo"],
            "area": p["area"],
            "stars": p["stars"],
            "sha": p["sha"],
            "install": p["install"],
            "blockers": result.get("blockers", []),
        }
        if "downloads_last_month" in result:
            entry["downloads_last_month"] = result["downloads_last_month"]
        entry["name"] = p["name"]
        entry["py314t"] = {target: outcome[target] for target in page.TARGETS}
        projects.append(entry)

    snapshot = {
        "schema": data["schema"],
        "generated": generated,
        "python": PY314T,
        "python_released": python_released,
        "baselines": list(BASELINE),
        "uv": uv,
        "wheelgap": data["wheelgap"],
        "targets": list(data["targets"]),
        "glibc": data["glibc"],
        "macos": data["macos"],
        "candidates": data["candidates"],
        "candidates_python": data["candidates_python"],
        "candidates_other": data["candidates_other"],
        "projects": projects,
        "not_counted": not_counted,
        "gap_index": data["gap_index"],
    }
    if problems := page.check(snapshot):
        sys.exit(
            "assemble_python314t_snapshot merge: the merged snapshot would not build a page: "
            + "; ".join(problems[:5])
        )
    out.write_text(json.dumps(snapshot, indent=2) + "\n", encoding="utf-8")
    print(
        f"assemble_python314t_snapshot merge: {len(projects)} projects, "
        f"{len(not_counted)} not counted -> {out}"
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    plan_parser = sub.add_parser("plan", help="list every project's recheck work")
    plan_parser.add_argument("snapshot", type=Path)
    plan_parser.add_argument("--out-dir", type=Path, required=True)

    merge_parser = sub.add_parser("merge", help="assemble the snapshot from per-project results")
    merge_parser.add_argument("snapshot", type=Path)
    merge_parser.add_argument("--results-dir", type=Path, required=True)
    merge_parser.add_argument("--generated", required=True)
    merge_parser.add_argument("--python-released", required=True)
    merge_parser.add_argument("--uv", required=True)
    merge_parser.add_argument("--out", type=Path, required=True)

    args = parser.parse_args()
    data = page.load(args.snapshot)
    if args.command == "plan":
        return plan(data, args.out_dir)
    return merge(
        data, args.results_dir, args.generated, args.python_released, args.uv, args.out
    )


if __name__ == "__main__":
    raise SystemExit(main())
