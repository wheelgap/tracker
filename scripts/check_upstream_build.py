"""Read a GitHub repo's default-branch wheel build config to tell `merged-unreleased` from `none`/`requested`.

For #380 (part of #371's upstream status feed). No cloning: every file comes from the GitHub API at the default
branch's HEAD commit. The feed builder calls `fetch_repo()`, `classify()` and `upstream_state()`:

    from scripts import check_upstream_build as build

    repo = build.fetch_repo("apache/thrift", fetcher)
    verdicts = build.classify(repo["files"], repo["repo"])
    if verdicts["3.15"]["result"] == "built":
        state, url = "merged-unreleased", verdicts["3.15"]["url"]

CLI, for checking a list of repos by hand (one `owner/repo` per line, or a JSON list of strings):

    GITHUB_TOKEN=... python3 scripts/check_upstream_build.py repos.txt --python 3.15 --python 3.14t --out out.json

A verdict is `built`, `not-built` or `unknown`, with the config line's `url` when one could be located.
`unknown` (no config found, a cibuildwheel pin too old for that Python, or an unreadable expression) is never
turned into a feed state: the feed builder keeps `none`/`requested` and only `built` means `merged-unreleased`.

The config read is `[tool.cibuildwheel]` build/skip in pyproject.toml or cibuildwheel.toml, and in
.github/workflows/*.yml: CIBW_BUILD/CIBW_SKIP, a cibuildwheel step's `with:` (including `only:`), pinned
cibuildwheel requirements, maturin-action's `--interpreter` / `--find-interpreter`, and setup-python matrices
where they supply the interpreters a wheel build uses. Parsing reuses scripts/build_upstream_fixes.py (PyYAML for
workflows, tomllib for TOML); untrusted upstream text is parsed, never executed.
"""

from __future__ import annotations

import argparse
import itertools
import json
import os
import re
import sys
import tomllib
import urllib.parse
from collections.abc import Iterable
from pathlib import Path
from typing import Any

if __package__:  # imported as scripts.check_upstream_build (tests)
    from . import build_upstream_fixes as fixes
else:
    import build_upstream_fixes as fixes

SCHEMA = 1
DEFAULT_PYTHONS = ("3.15", "3.14t", "3.15t")
# python -> (cibuildwheel build identifier prefix, first cibuildwheel that builds it by default).
# Sources: cibuildwheel's changelog: v2.20.0 (3.13), v3.1.0 (3.14 and 3.14t), v4.2.0 (3.15 and 3.15t).
PYTHONS = {
    "3.13": ("cp313", (2, 20, 0)),
    "3.14": ("cp314", (3, 1, 0)),
    "3.14t": ("cp314t", (3, 1, 0)),
    "3.15": ("cp315", (4, 2, 0)),
    "3.15t": ("cp315t", (4, 2, 0)),
}
# The platforms the #371 feed covers. A config that only selects an out-of-scope platform (e.g. iOS) is ignored.
PLATFORMS = (
    "manylinux_x86_64",
    "manylinux_aarch64",
    "musllinux_x86_64",
    "musllinux_aarch64",
    "macosx_x86_64",
    "macosx_arm64",
    "win_amd64",
    "win_arm64",
)
API = "https://api.github.com"
WORKFLOW = re.compile(r"\.github/workflows/[^/]+\.ya?ml\Z", re.ASCII)
CIBW_REQ = re.compile(r"(?i)cibuildwheel\s*==\s*v?(\d+(?:\.\d+){0,2})")
REQ_NAME = re.compile(r"(?i)(?<![\w-])requirements[^\s\"']*cibw[^\s\"']*\.txt(?![\w-])")
INTERPRETER = re.compile(r"(?<![\w-])(?:--interpreter|-i)(?:\s+|=)(\S+)")
EXPR_BLOCK = re.compile(r"\$\{\{.*?\}\}")
MATRIX_REF = re.compile(r"\$\{\{\s*matrix\.([A-Za-z_][\w-]*)(?:\.([A-Za-z_][\w-]*)|\[(\d+)\])?\s*\}\}")
FALLBACK = re.compile(r"\$\{\{\s*matrix\.([\w-]+)\s*\|\|\s*['\"]([^'\"]+)['\"]\s*\}\}")
OUT_OF_SCOPE = re.compile(r"(?i)-(ios|pyodide|emscripten|android)\b|-(ios|pyodide|emscripten|android)_")


def default_fetcher(cache: Path) -> fixes.Fetcher:
    """A cached Fetcher with the token from GITHUB_TOKEN/GH_TOKEN (sent to api.github.com only)."""
    token = (os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "").strip() or None
    return fixes.Fetcher(cache, token)


def fetch_repo(repo: str, fetcher: fixes.Fetcher) -> dict:
    """Read one owner/repo's default-branch build config through the GitHub API (no cloning)."""
    bundle: dict[str, Any] = {"repo_full_name": repo, "repo": None, "files": {}, "error": None}
    try:
        if not fixes.FULL_NAME.fullmatch(repo):
            raise ValueError(f"not an owner/repo: {repo}")
        status, body = fetcher.get(f"{API}/repos/{repo}")
        if status != 200:
            raise OSError(f"GET /repos/{repo}: HTTP {status}")
        meta = json.loads(body)
        full, branch = meta.get("full_name"), meta.get("default_branch")
        if not isinstance(full, str) or not fixes.FULL_NAME.fullmatch(full) or not isinstance(branch, str):
            raise ValueError("no usable default branch")
        status, body = fetcher.get(
            f"{API}/repos/{full}/commits/{urllib.parse.quote(branch, safe='')}", accept="application/vnd.github.sha"
        )
        sha = body.strip()
        if status != 200 or not fixes.SHA.fullmatch(sha):
            raise OSError(f"HEAD of {full}@{branch} unreadable")
        bundle["repo"] = {"full_name": full, "default_branch": branch, "sha": sha}

        def read(path: str) -> str | None:
            if not fixes.SAFE_PATH.fullmatch(path) or ".." in path.split("/"):
                return None
            status, text = fetcher.get(
                f"{API}/repos/{full}/contents/{urllib.parse.quote(path)}?ref={sha}",
                accept="application/vnd.github.raw",
            )
            return text[: fixes.MAX_FILE_BYTES] if status == 200 else None

        status, body = fetcher.get(f"{API}/repos/{full}/contents/.github/workflows?ref={sha}")
        listing = json.loads(body) if status == 200 else []
        workflows = sorted(
            item["path"]
            for item in listing
            if isinstance(item, dict)
            and item.get("type") == "file"
            and isinstance(item.get("path"), str)
            and WORKFLOW.fullmatch(item["path"])
            and int(item.get("size") or 0) <= fixes.MAX_FILE_BYTES
        )[: fixes.MAX_WORKFLOWS]
        for path in [*workflows, "pyproject.toml", "cibuildwheel.toml"]:
            text = read(path)
            if text is not None:
                bundle["files"][path] = text
        # cibuildwheel's version is often pinned in a requirements file named by a workflow's run step.
        for path, text in list(bundle["files"].items()):
            for match in REQ_NAME.finditer(text):
                req = match.group(0)
                req_path = req if "/" in req else (".github/workflows/" + req if path.startswith(".github/") else req)
                if req_path not in bundle["files"]:
                    pinned = read(req_path)
                    if pinned is not None:
                        bundle["files"][req_path] = pinned
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        bundle["error"] = f"fetch failed: {error}"[:300]
    return bundle


def _line(text: str, needle: str | re.Pattern[str], start: int = 0, end: int | None = None) -> int | None:
    """1-based line of the first non-comment line matching needle within [start, end) 0-based lines."""
    lines = text.split("\n")
    for i in range(start, min(end if end is not None else len(lines), len(lines))):
        line = lines[i]
        if line.lstrip().startswith("#"):
            continue
        if needle.search(line) if isinstance(needle, re.Pattern) else needle in line:
            return i + 1
    return None


def _url(repo: dict | None, path: str | None, line: int | None) -> str | None:
    if not repo or not path or not repo.get("full_name") or not repo.get("sha"):
        return None
    url = f"https://github.com/{repo['full_name']}/blob/{repo['sha']}/{urllib.parse.quote(path)}"
    return url + (f"#L{line}" if line else "")


def _verdict(result: str, repo: dict | None, path: str | None, line: int | None, builder: str | None, reason: str) -> dict:
    return {
        "result": result,
        "url": _url(repo, path, line),
        "builder": builder,
        "reason": reason,
    }


def _workflows(files: dict[str, str]) -> list[fixes.Workflow]:
    out = []
    for path, text in sorted(files.items()):
        if WORKFLOW.fullmatch(path):
            try:
                out.append(fixes.Workflow(path, text))
            except (ValueError, ImportError):
                continue  # invalid YAML or PyYAML missing: this workflow can't be read
    return out


def _tool_config(files: dict[str, str]) -> dict:
    """[tool.cibuildwheel] merged from pyproject.toml and cibuildwheel.toml (the latter wins)."""
    table: dict = {}
    for path in ("pyproject.toml", "cibuildwheel.toml"):
        text = files.get(path)
        if not text:
            continue
        try:
            data = tomllib.loads(text)
        except tomllib.TOMLDecodeError:
            continue
        found = data.get("tool", {}).get("cibuildwheel") if path == "pyproject.toml" else data
        if isinstance(found, dict):
            table.update(found)
    return table


def _toml_line(files: dict[str, str], key: str) -> tuple[str | None, int | None]:
    for path in ("cibuildwheel.toml", "pyproject.toml"):
        text = files.get(path)
        if text and (line := _line(text, re.compile(rf"^\s*{key}\s*="))):
            return path, line
    return None, None


def _job_env(workflow: fixes.Workflow, job: fixes.Job, step: dict) -> dict:
    env = dict(workflow.data.get("env") or {}) if isinstance(workflow.data.get("env"), dict) else {}
    if isinstance(job.data.get("env"), dict):
        env.update(job.data["env"])
    if isinstance(step.get("env"), dict):
        env.update(step["env"])
    return env


def _pinned_version(
    job: fixes.Job, workflow: fixes.Workflow, files: dict[str, str]
) -> tuple[tuple[int, ...] | None, str | None, str | None, int | None]:
    """(version, label, path, line) of the cibuildwheel version this job runs, as far as the configs say."""
    version = fixes.job_cibw_version(job)
    if version:
        at = fixes.cibw_uses_line(job)
        if at is not None:
            return fixes.version_tuple(version), version, workflow.path, at + 1
        first, last = workflow.job_lines(job.id)
        for step in job.steps:
            run = step.get("run")
            if isinstance(run, str) and fixes.CIBW_PIN.search(run):
                at = _line(workflow.text, fixes.CIBW_PIN, first, last + 1)
                return fixes.version_tuple(version), version, workflow.path, at
        return fixes.version_tuple(version), version, workflow.path, None
    first, last = workflow.job_lines(job.id)
    line = _line(workflow.text, REQ_NAME, first, last + 1)
    if line:
        for path, text in files.items():
            if REQ_NAME.search(path):
                pin = _line(text, CIBW_REQ)
                if pin:
                    match = CIBW_REQ.search(text.split("\n")[pin - 1])
                    if match:
                        return fixes.version_tuple(match.group(1)), match.group(1), path, pin
    return None, None, None, None


def _only_matrix(job: fixes.Job, expr: str) -> list[str] | None:
    """Expand `only: ${{ matrix.python }}-${{ matrix.buildplat[1] }}` into literal build identifiers."""
    refs = list(MATRIX_REF.finditer(expr))
    if not refs or fixes.EXPR.search(MATRIX_REF.sub("", expr)):
        return None
    pieces: list[list[str]] = []
    for ref in refs:
        key, sub, index = ref.groups()
        if index is not None:
            values = [v[int(index)] for v in job._matrix_values(key, None) if isinstance(v, list) and int(index) < len(v)]
        else:
            values = job._matrix_values(key, sub)
        if not values or not all(isinstance(v, str) and not fixes.EXPR.search(v) for v in values):
            return None
        pieces.append([str(v) for v in values])
    out = []
    for combo in itertools.product(*pieces):
        it = iter(combo)
        out.append(MATRIX_REF.sub(lambda _: next(it), expr))
    return out[:400]


def _evidence_line(
    workflow: fixes.Workflow, job: fixes.Job, where: str, key: str, ident: str | None = None
) -> tuple[str, int | None]:
    first, last = workflow.job_lines(job.id)
    pattern = re.compile(rf"^\s*{re.escape(key)}\s*:")
    lines = workflow.lines
    hits = [
        i
        for i in range(first, min(last + 1, len(lines)))
        if pattern.search(lines[i]) and not lines[i].lstrip().startswith("#")
    ]
    if not hits:
        return workflow.path, None
    if ident:
        for i in hits:
            if ident in lines[i]:
                return workflow.path, i + 1
    return workflow.path, hits[0] + 1


def _classify_cibw_job(
    job: fixes.Job,
    workflow: fixes.Workflow,
    tool: dict,
    files: dict[str, str],
    repo: dict | None,
    python: str,
    ident: str,
    min_version: tuple[int, ...],
) -> dict | None:
    """One cibuildwheel job's verdict for one Python, or None if it selects no in-scope platform."""
    env = _job_env(workflow, job, job.cibw_step or {})
    first, last = workflow.job_lines(job.id)
    step = job.cibw_step or {}
    build, skip, build_where, skip_where = [], [], "", ""
    only_line = None
    try:
        only = (step.get("with") or {}).get("only")
        if isinstance(only, str) and fixes.EXPR.search(only):
            expanded = _only_matrix(job, only)
            if expanded is None:
                return _verdict(
                    "unknown",
                    repo,
                    workflow.path,
                    _line(workflow.text, "only:", first, last + 1),
                    "cibuildwheel",
                    "the cibuildwheel `only` input uses an expression this check can't read",
                )
            build, build_where = expanded, "matrix"
            only_line = _line(workflow.text, "only:", first, last + 1)
        else:
            if isinstance(only, str):
                env = dict(env, CIBW_BUILD=only)
                build_where = "only"
            build, skip, build_where, skip_where = fixes.selection(env, tool, job)
    except fixes.Manual as error:
        return _verdict(
            "unknown",
            repo,
            workflow.path,
            _line(workflow.text, "CIBW_BUILD", first, last + 1),
            "cibuildwheel",
            str(error)[:200],
        )

    # Ignore jobs that only build out-of-scope platforms (e.g. an iOS-only extra job).
    if (build or skip) and all(
        OUT_OF_SCOPE.search(p) for p in fixes.expand_braces(" ".join(build) if build else " ".join(skip))
    ):
        return None

    version, version_label, version_path, version_line = _pinned_version(job, workflow, files)
    path, line = (workflow.path, only_line) if only_line else (None, None)
    if build_where and build_where not in ("build", "skip"):
        p, ln = _evidence_line(workflow, job, build_where, "build" if build_where == "matrix" else "CIBW_BUILD", ident)
        path, line = path or p, line or ln
    if skip_where and skip_where not in ("build", "skip") and not line:
        path, line = _evidence_line(workflow, job, skip_where, "CIBW_SKIP", ident)
    for where in (build_where, skip_where):
        if line is None and where in ("build", "skip"):
            path, line = _toml_line(files, where)

    if build or skip:
        chosen = [fixes.chosen(build, skip, f"{ident}-{plat}") for plat in PLATFORMS]
        if all(chosen):
            if version and version < min_version:
                return _verdict(
                    "unknown",
                    repo,
                    version_path,
                    version_line,
                    "cibuildwheel",
                    f"pinned cibuildwheel {version_label} is too old to know about {ident}",
                )
            return _verdict("built", repo, path, line, "cibuildwheel", f"cibuildwheel build/skip selection includes {ident}")
        if not any(chosen):
            return _verdict(
                "not-built", repo, path, line, "cibuildwheel", f"cibuildwheel build/skip selection excludes {ident}"
            )
        return _verdict(
            "unknown", repo, path, line, "cibuildwheel", f"cibuildwheel config selects {ident} on some platforms only"
        )

    if version is None:
        return _verdict("unknown", repo, workflow.path, None, "cibuildwheel", "can't read the pinned cibuildwheel version")
    if version < min_version:
        return _verdict(
            "unknown",
            repo,
            version_path,
            version_line,
            "cibuildwheel",
            f"pinned cibuildwheel {version_label} is too old to know about {ident} by default",
        )
    return _verdict(
        "built", repo, version_path, version_line, "cibuildwheel", f"cibuildwheel {version_label} builds {ident} by default"
    )


def _interpreter_list(job: fixes.Job, args: str) -> list[str] | None:
    """Literal interpreter values from maturin's --interpreter/-i argument, or None if unreadable."""
    match = INTERPRETER.search(args)
    if not match:
        return []
    tail = args[match.start(1) :]
    value = EXPR_BLOCK.match(tail).group(0) if tail.startswith("${{") else match.group(1)
    fallback = FALLBACK.fullmatch(value)
    if fallback:
        key, literal = fallback.groups()
        matrix = job._matrix_values(key, None)
        if matrix:
            if not all(isinstance(v, str) and not fixes.EXPR.search(v) for v in matrix):
                return None
            value = " ".join(str(v) for v in matrix)
        else:
            value = literal
    value = value.strip("'\"")
    if fixes.EXPR.search(value):
        return None
    return fixes.words(value)


def _setup_python_line(job: fixes.Job, workflow: fixes.Workflow) -> int | None:
    first, last = workflow.job_lines(job.id)
    return _line(workflow.text, "python-version:", first, last + 1)


def _classify_maturin_job(job: fixes.Job, workflow: fixes.Workflow, repo: dict | None, python: str, ident: str) -> dict | None:
    step = job.cibw_step or {}
    with_ = step.get("with") or {}
    if str(with_.get("command") or "").strip() == "sdist":
        return None
    first, last = workflow.job_lines(job.id)
    args = str(with_.get("args") or "")
    args_line = _line(workflow.text, "args:", first, last + 1)
    values = _interpreter_list(job, args)
    if values is None:
        return _verdict(
            "unknown",
            repo,
            workflow.path,
            args_line,
            "maturin",
            "maturin-action's interpreter argument uses an expression this check can't read",
        )
    if values:
        names = {v.removeprefix("python") for v in values}
        built = python in names
        return _verdict(
            "built" if built else "not-built",
            repo,
            workflow.path,
            args_line,
            "maturin",
            f"maturin-action builds {python}" if built else f"maturin-action's interpreter list omits {python}",
        )
    if "--find-interpreter" not in args:
        return _verdict(
            "unknown",
            repo,
            workflow.path,
            args_line,
            "maturin",
            "maturin-action has no interpreter selection this check can read",
        )
    # --find-interpreter: setup-python's matrix decides which interpreters exist on the runner.
    versions = [v for v in job._matrix_values("python-version", None) if isinstance(v, str)]
    if not versions or any(fixes.EXPR.search(v) for v in versions):
        return _verdict(
            "unknown",
            repo,
            workflow.path,
            args_line,
            "maturin",
            "--find-interpreter with no readable setup-python interpreter matrix",
        )
    built = python in {v.removeprefix("python") for v in versions}
    return _verdict(
        "built" if built else "not-built",
        repo,
        workflow.path,
        _setup_python_line(job, workflow),
        "setup-python",
        f"setup-python installs {python}" if built else f"setup-python's interpreter matrix omits {python}",
    )


def _classify_custom_job(job: fixes.Job, workflow: fixes.Workflow, repo: dict | None, python: str) -> dict | None:
    """A custom wheel build whose interpreters come from a literal setup-python matrix."""
    first, last = workflow.job_lines(job.id)
    runs = "\n".join(str(s.get("run")) for s in job.steps if isinstance(s.get("run"), str))
    if not re.search(r"(?<![\w-])(python3?\s+-m\s+build|uv\s+build|pip\s+wheel|maturin\s+build)(?![\w-])", runs):
        return None
    values = [v for v in job._matrix_values("python-version", None) if isinstance(v, str)]
    if not values or any(fixes.EXPR.search(v) for v in values):
        return None
    built = python in {v.removeprefix("python") for v in values}
    return _verdict(
        "built" if built else "not-built",
        repo,
        workflow.path,
        _setup_python_line(job, workflow),
        "setup-python",
        f"setup-python installs {python}" if built else f"setup-python's interpreter matrix omits {python}",
    )


def _classify_toml_only(tool: dict, files: dict[str, str], repo: dict | None, ident: str) -> dict | None:
    """A repo whose only wheel config is [tool.cibuildwheel] build/skip (no workflow read)."""
    build = fixes.words(tool.get("build"))
    skip = fixes.words(tool.get("skip"))
    if not build and not skip:
        return None
    chosen = [fixes.chosen(build, skip, f"{ident}-{plat}") for plat in PLATFORMS]
    path, line = _toml_line(files, "build" if build else "skip")
    if not any(chosen):
        return _verdict("not-built", repo, path, line, "cibuildwheel", f"[tool.cibuildwheel] build/skip excludes {ident}")
    # Without a workflow pin we can't know whether the cibuildwheel version supports this Python.
    return _verdict(
        "unknown", repo, path, line, "cibuildwheel", "[tool.cibuildwheel] selects it with no readable cibuildwheel version"
    )


def classify(files: dict[str, str], repo: dict | None = None, pythons: Iterable[str] = DEFAULT_PYTHONS) -> dict[str, dict]:
    """Decide per Python whether the default branch builds it, based only on saved config files.

    Returns {python: {result, url, builder, reason}}. `result` is `built`, `not-built` or `unknown`;
    conflicting or unreadable evidence is always `unknown`, never `built`.
    """
    workflows = _workflows(files)
    tool = _tool_config(files)
    out: dict[str, dict] = {}
    for python in pythons:
        if python not in PYTHONS:
            raise ValueError(f"unknown Python {python!r}; expected one of {', '.join(PYTHONS)}")
        ident, min_version = PYTHONS[python]
        verdicts = []
        for workflow in workflows:
            for job_id in workflow.jobs:
                job = fixes.Job(workflow, job_id)
                if job.builder == "cibuildwheel":
                    verdict = _classify_cibw_job(job, workflow, tool, files, repo, python, ident, min_version)
                elif job.builder == "maturin":
                    verdict = _classify_maturin_job(job, workflow, repo, python, ident)
                else:
                    verdict = _classify_custom_job(job, workflow, repo, python)
                if verdict is not None:
                    verdicts.append(verdict)
        if not verdicts and tool:
            toml_only = _classify_toml_only(tool, files, repo, ident)
            if toml_only is not None:
                verdicts.append(toml_only)
        if not verdicts:
            out[python] = _verdict(
                "unknown", repo, None, None, None, "no cibuildwheel, maturin-action or setup-python wheel-build config found"
            )
            continue
        results = {v["result"] for v in verdicts}
        if results == {"built"}:
            out[python] = verdicts[0]
        elif results == {"not-built"}:
            out[python] = verdicts[0]
        elif results == {"unknown"}:
            out[python] = verdicts[0]
        else:
            first_unknown = next((v for v in verdicts if v["result"] == "unknown"), None)
            out[python] = first_unknown or _verdict(
                "unknown",
                repo,
                verdicts[0]["url"] and verdicts[0]["url"].split("#")[0],
                None,
                None,
                "wheel build configs disagree about this Python",
            )
    return out


def upstream_state(verdict: dict) -> str | None:
    """The #371 feed state this verdict justifies: `merged-unreleased` or nothing (never a guess)."""
    return "merged-unreleased" if verdict["result"] == "built" else None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("repos", type=Path, help="file with one owner/repo per line, or a JSON list of them")
    parser.add_argument(
        "--python",
        action="append",
        choices=sorted(PYTHONS),
        default=None,
        help=f"Pythons to check (default: {', '.join(DEFAULT_PYTHONS)})",
    )
    parser.add_argument("--cache", type=Path, default=Path(".cache/upstream-build"), help="HTTP cache directory")
    parser.add_argument("--out", type=Path, help="write JSON here instead of stdout")
    args = parser.parse_args(argv)
    text = args.repos.read_text(encoding="utf-8")
    if text.lstrip().startswith("["):
        repos = json.loads(text)
    else:
        repos = [line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    pythons = tuple(args.python) if args.python else DEFAULT_PYTHONS
    fetcher = default_fetcher(args.cache)
    results = []
    for repo in repos:
        bundle = fetch_repo(repo, fetcher)
        results.append(
            {
                "repo": bundle["repo"],
                "error": bundle["error"],
                "pythons": classify(bundle["files"], bundle["repo"], pythons),
            }
        )
    payload = json.dumps({"schema": SCHEMA, "pythons": list(pythons), "repos": results}, indent=2) + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(payload, encoding="utf-8")
    else:
        sys.stdout.write(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
