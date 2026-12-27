"""Offline tests for check_upstream_build.py (#380): saved configs from five real projects plus conservative edge cases.

The fixtures in tests/build_config_fixtures/ were read from each project's default branch HEAD on 2026-12-23
(sources.json records the exact commit). No network here. PyYAML (used to read workflow YAML) isn't in the plain
pytest step, so this file is skipped there and run by check.yml's pinned PyYAML step alongside the other YAML tests.
"""

import json
import unittest
from pathlib import Path
from unittest import mock

import pytest

pytest.importorskip("yaml")

from scripts import check_upstream_build as build  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "build_config_fixtures"
SOURCES = json.loads((FIXTURES / "sources.json").read_text(encoding="utf-8"))


def real(slug: str) -> tuple[dict[str, str], dict]:
    src = SOURCES[slug]
    files = {p: (FIXTURES / slug / p).read_text(encoding="utf-8") for p in src["files"]}
    repo = {"full_name": src["repo"], "sha": src["sha"], "default_branch": src["branch"]}
    return files, repo


class RealProjectTests(unittest.TestCase):
    def test_thrift_cibw_build_matrix_excludes_cp315(self):
        """apache/thrift's pypi.yml lists cp310..cp314 in matrix.build: 3.15 is not built, with the line as evidence."""
        files, repo = real("apache__thrift")
        out = build.classify(files, repo, ["3.14", "3.14t", "3.15"])
        self.assertEqual(out["3.14"]["result"], "built")
        self.assertEqual(out["3.14t"]["result"], "not-built")
        self.assertEqual(out["3.15"]["result"], "not-built")
        self.assertEqual(out["3.15"]["builder"], "cibuildwheel")
        # The evidence URL is the exact matrix.build line in the saved file, at the captured commit.
        line = int(out["3.15"]["url"].split("#L")[1])
        self.assertIn("cp314-manylinux_*", files[".github/workflows/pypi.yml"].splitlines()[line - 1])
        self.assertIn(repo["sha"], out["3.15"]["url"])
        self.assertIsNone(build.upstream_state(out["3.15"]))

    def test_numpy_tool_skip_and_only_matrix(self):
        """numpy's pyproject.toml skip plus wheels.yml `only:` matrix; 3.14t is built on one platform only."""
        files, repo = real("numpy__numpy")
        out = build.classify(files, repo, ["3.14", "3.14t", "3.15"])
        self.assertEqual(out["3.14"]["result"], "not-built")
        self.assertEqual(out["3.15"]["result"], "not-built")
        # Only the macosx_x86_64 include has cp314t: partial selection is "can't tell", never a feed state.
        self.assertEqual(out["3.14t"]["result"], "unknown")
        self.assertIsNone(build.upstream_state(out["3.14t"]))
        self.assertIn("wheels.yml#L", out["3.15"]["url"])

    def test_pydantic_core_maturin_interpreter_fallback(self):
        """pydantic-core builds with maturin-action and an interpreter list in a `${{ matrix.X || '...' }}` fallback."""
        files, repo = real("pydantic__pydantic-core")
        out = build.classify(files, repo, ["3.14t", "3.15"])
        self.assertEqual(out["3.14t"]["result"], "built")
        self.assertEqual(out["3.14t"]["builder"], "maturin")
        self.assertEqual(out["3.15"]["result"], "not-built")
        self.assertEqual(build.upstream_state(out["3.14t"]), "merged-unreleased")
        line = int(out["3.14t"]["url"].split("#L")[1])
        self.assertIn("--interpreter", files[".github/workflows/ci.yml"].splitlines()[line - 1])

    def test_flask_has_no_wheel_build_config(self):
        """A pure-Python project whose config says nothing is unknown, with no evidence URL or state."""
        files, repo = real("pallets__flask")
        out = build.classify(files, repo, ["3.15", "3.14t", "3.15t"])
        for verdict in out.values():
            self.assertEqual(verdict["result"], "unknown")
            self.assertIsNone(verdict["url"])
            self.assertIsNone(build.upstream_state(verdict))

    def test_pillow_cibw_matrix_and_pinned_requirements(self):
        """Pillow pins cibuildwheel==4.4.0 and selects cp315: evidence points at the matrix.build line."""
        files, repo = real("python-pillow__Pillow")
        out = build.classify(files, repo, ["3.15"])
        self.assertEqual(out["3.15"]["result"], "built")
        self.assertEqual(out["3.15"]["builder"], "cibuildwheel")
        self.assertEqual(build.upstream_state(out["3.15"]), "merged-unreleased")
        line = int(out["3.15"]["url"].split("#L")[1])
        self.assertIn("cp315", files[".github/workflows/wheels.yml"].splitlines()[line - 1])

    def test_sources_record_the_saved_commits(self):
        self.assertEqual(len(SOURCES), 5)
        for slug, src in SOURCES.items():
            self.assertEqual(len(src["sha"]), 40, slug)
            for path in src["files"]:
                self.assertTrue((FIXTURES / slug / path).is_file(), path)


WF = """\
name: wheels
on: [push]
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v5
      - uses: pypa/cibuildwheel@0123456789abcdef0123456789abcdef01234567 # v{version}
        with:
          only: {only}
"""


class ConservativeEdgeCaseTests(unittest.TestCase):
    def classify_wf(self, version="4.4.0", only="cp315-manylinux_x86_64", files=None, pythons=("3.15",)):
        all_files = {".github/workflows/wheels.yml": WF.format(version=version, only=only)}
        if files:
            all_files.update(files)
        return build.classify(all_files, {"full_name": "owner/repo", "sha": "a" * 40}, pythons)

    def test_old_cibw_pin_without_explicit_selection_is_unknown(self):
        """A cibuildwheel 2.20 pin doesn't know cp315; default behaviour must not become a state."""
        out = self.classify_wf(version="2.20.0", only="")
        self.assertEqual(out["3.15"]["result"], "unknown")
        self.assertIn("too old", out["3.15"]["reason"])
        self.assertIsNone(build.upstream_state(out["3.15"]))

    def test_current_cibw_pin_without_selection_builds_by_default(self):
        out = self.classify_wf(version="4.2.0", only="")
        self.assertEqual(out["3.15"]["result"], "built")
        self.assertEqual(build.upstream_state(out["3.15"]), "merged-unreleased")

    def test_toml_build_and_skip_are_used_with_line_evidence(self):
        text = '[tool.cibuildwheel]\nbuild = ["cp315-*"]\nskip = ["cp315-win_*"]\n'
        out = build.classify({"pyproject.toml": text}, {"full_name": "owner/repo", "sha": "a" * 40}, ["3.15", "3.15t"])
        self.assertEqual(out["3.15"]["result"], "unknown")  # built on some platforms, skipped on Windows
        # `cp315-*` does not match `cp315t-*` (the dash is literal), so free-threaded 3.15 is excluded.
        self.assertEqual(out["3.15t"]["result"], "not-built")
        self.assertIn("pyproject.toml#L2", out["3.15t"]["url"])

        # Selecting it with no readable cibuildwheel version stays unknown rather than becoming a state.
        wider = build.classify(
            {"pyproject.toml": text.replace("cp315-*", "cp315*")}, {"full_name": "owner/repo", "sha": "a" * 40}, ["3.15t"]
        )
        self.assertEqual(wider["3.15t"]["result"], "unknown")
        self.assertIn("pyproject.toml#L2", wider["3.15t"]["url"])

    def test_unreadable_expression_never_becomes_a_state(self):
        out = self.classify_wf(only="${{ inputs.build_id }}")
        self.assertEqual(out["3.15"]["result"], "unknown")
        self.assertIsNone(build.upstream_state(out["3.15"]))

    def test_conflicting_builders_give_unknown(self):
        wf = WF.format(version="4.4.0", only="cp315-manylinux_x86_64")
        maturin = """\
name: maturin
on: [push]
jobs:
  wheels:
    runs-on: ubuntu-latest
    steps:
      - uses: PyO3/maturin-action@v1
        with:
          args: --release --interpreter 3.12 3.13
"""
        out = build.classify(
            {".github/workflows/wheels.yml": wf, ".github/workflows/maturin.yml": maturin},
            {"full_name": "owner/repo", "sha": "a" * 40},
            ["3.15"],
        )
        self.assertEqual(out["3.15"]["result"], "unknown")
        self.assertIsNone(build.upstream_state(out["3.15"]))

    def test_setup_python_matrix_with_custom_build(self):
        wf = """\
name: wheels
on: [push]
jobs:
  build:
    runs-on: ubuntu-latest
    strategy:
      matrix:
        python-version: ["3.13", "3.15"]
    steps:
      - uses: actions/setup-python@v7
        with:
          python-version: ${{ matrix.python-version }}
      - run: python -m build
"""
        out = build.classify({".github/workflows/wheels.yml": wf}, {"full_name": "o/r", "sha": "a" * 40}, ["3.14t", "3.15"])
        self.assertEqual(out["3.15"]["result"], "built")
        self.assertEqual(out["3.14t"]["result"], "not-built")
        self.assertIn("wheels.yml#L", out["3.15"]["url"])

    def test_maturin_find_interpreter_reads_setup_python_matrix(self):
        wf = """\
name: wheels
on: [push]
jobs:
  build:
    runs-on: ubuntu-latest
    strategy:
      matrix:
        python-version: ["3.13", "3.15"]
    steps:
      - uses: actions/setup-python@v7
        with:
          python-version: ${{ matrix.python-version }}
      - uses: PyO3/maturin-action@v1
        with:
          args: --release --find-interpreter
"""
        out = build.classify({".github/workflows/wheels.yml": wf}, {"full_name": "o/r", "sha": "a" * 40}, ["3.15"])
        self.assertEqual(out["3.15"]["result"], "built")
        self.assertEqual(out["3.15"]["builder"], "setup-python")

    def test_invalid_yaml_and_toml_are_ignored_not_crashed(self):
        out = build.classify(
            {".github/workflows/bad.yml": "jobs: [", "pyproject.toml": "not = [toml"},
            {"full_name": "o/r", "sha": "a" * 40},
            ["3.15"],
        )
        self.assertEqual(out["3.15"]["result"], "unknown")


class FetchRepoTests(unittest.TestCase):
    def test_reads_default_branch_files_through_github_api(self):
        responses = {
            (f"{build.API}/repos/owner/repo", "application/json"): (
                200,
                json.dumps({"full_name": "owner/repo", "default_branch": "main"}),
            ),
            (f"{build.API}/repos/owner/repo/commits/main", "application/vnd.github.sha"): (200, "a" * 40),
            (f"{build.API}/repos/owner/repo/contents/.github/workflows?ref={'a' * 40}", "application/json"): (
                200,
                json.dumps([{"type": "file", "path": ".github/workflows/wheels.yml", "size": 100}]),
            ),
            (
                f"{build.API}/repos/owner/repo/contents/.github/workflows/wheels.yml?ref={'a' * 40}",
                "application/vnd.github.raw",
            ): (200, WF.format(version="4.4.0", only="cp315-*")),
            (f"{build.API}/repos/owner/repo/contents/pyproject.toml?ref={'a' * 40}", "application/vnd.github.raw"): (404, ""),
            (f"{build.API}/repos/owner/repo/contents/cibuildwheel.toml?ref={'a' * 40}", "application/vnd.github.raw"): (
                404,
                "",
            ),
        }
        fetcher = mock.Mock()
        fetcher.get.side_effect = lambda url, accept="application/json": responses[(url, accept)]
        bundle = build.fetch_repo("owner/repo", fetcher)
        self.assertIsNone(bundle["error"])
        self.assertEqual(bundle["repo"], {"full_name": "owner/repo", "default_branch": "main", "sha": "a" * 40})
        self.assertEqual(build.classify(bundle["files"], bundle["repo"], ["3.15"])["3.15"]["result"], "built")

    def test_bad_repo_name_and_api_failure(self):
        fetcher = mock.Mock()
        self.assertIn("not an owner/repo", build.fetch_repo("../evil", fetcher)["error"])
        fetcher.get.return_value = (404, "")
        self.assertIn("HTTP 404", build.fetch_repo("owner/missing", fetcher)["error"])
