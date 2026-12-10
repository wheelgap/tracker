"""python-3.15/badge/OWNER/NAME.svg (#317): a project's Python 3.15 result as a flat shields-style badge."""

import json
import tempfile
import unittest
from pathlib import Path

from scripts import build_project_badges, build_python315_page

TARGETS = ["linux-x86_64", "macos-arm64", "win-amd64"]


def data(projects, python="3.15", not_counted=()):
    return {
        "generated": "2026-12-01",
        "python_released": "2026-10-07",
        "baselines": ["3.13"],
        "python": python,
        "uv": "0.9.0",
        "wheelgap": "0.12.0",
        "glibc": "2.17",
        "macos": "11.0",
        "targets": TARGETS,
        "candidates": 1,
        "candidates_python": 1,
        "candidates_other": 0,
        "projects": projects,
        "not_counted": list(not_counted),
    }


def project(repo, values, name=None):
    """A row from one py315 value per target: true (wheels on 3.15), false (not) or null (not counted)."""
    py = dict(zip(TARGETS, values, strict=True))
    failing = [t for t, ok in py.items() if ok is False]
    p = {
        "repo": repo,
        "sha": "0123456789abcdef0123456789abcdef01234567",
        "stars": 100,
        "name": name or repo.split("/")[1],
        "install": "uv pip install .",
        "py315": py,
        "blockers": [],
    }
    if failing:
        p["blockers"] = [{"package": "demo-pkg", "version": "1.0", "fixed_in": None, "has_sdist": True, "targets": failing}]
    return p


class StateTests(unittest.TestCase):
    def test_installs_when_every_counted_target_has_the_wheels(self):
        self.assertEqual(build_project_badges.state(project("a/b", [True, True, True])), "installs")

    def test_blocked_when_one_target_needs_a_source_build(self):
        self.assertEqual(build_project_badges.state(project("a/b", [True, False, True])), "blocked")
        self.assertEqual(build_project_badges.state(project("a/b", [False, False, False])), "blocked")

    def test_a_target_not_counted_is_ignored_not_a_failure(self):
        # The project only installs from wheels on 3.13 on macOS, so that target says nothing about 3.15.
        self.assertEqual(build_project_badges.state(project("a/b", [True, True, None])), "installs")

    def test_not_counted_when_no_target_was_checked(self):
        # check() refuses a row with nothing counted, so this is a state the badge can say but today's file can't hold.
        self.assertEqual(build_project_badges.state({"py315": dict.fromkeys(TARGETS)}), "not counted")


class SvgTests(unittest.TestCase):
    def test_a_blocked_badge_is_amber_and_says_blocked(self):
        svg = build_project_badges.badge(project("a/b", [True, False, True]), "3.15")
        self.assertIn(build_project_badges.COLOURS["blocked"], svg)
        self.assertIn(">blocked</text>", svg)
        self.assertIn('aria-label="py3.15: blocked"', svg)
        self.assertIn("<title>py3.15: blocked</title>", svg)

    def test_an_installing_badge_is_green(self):
        svg = build_project_badges.badge(project("a/b", [True, True, True]), "3.15")
        self.assertIn(build_project_badges.COLOURS["installs"], svg)
        self.assertIn(">installs</text>", svg)

    def test_the_badge_links_to_the_project_page(self):
        svg = build_project_badges.badge(project("pallets/flask", [True, True, True]), "3.15")
        self.assertIn(f'<a href="{build_python315_page.project_url({"repo": "pallets/flask"})}">', svg)
        self.assertIn("python-3.15/p/pallets/flask/", svg)

    def test_the_label_names_the_python_in_the_file(self):
        self.assertIn(">py3.16</text>", build_project_badges.badge(project("a/b", [True, True, True]), "3.16"))

    def test_the_sections_are_drawn_side_by_side(self):
        svg = build_project_badges.svg("blocked", "#dfb317", "https://example.test/", "py3.15")
        label, message = build_project_badges.width("py3.15"), build_project_badges.width("blocked")
        self.assertIn(f'<rect x="{label}" width="{message}" height="20"', svg)
        self.assertIn(f'width="{label + message}" height="20"', svg)
        self.assertIn("shape-rendering=\"crispEdges\"", svg)  # flat: no gradient, no rounded ends

    def test_a_name_that_needs_escaping_is_escaped(self):
        svg = build_project_badges.svg("a & b", "#4c1", "https://example.test/?a=1&b=2", "py3.15")
        self.assertIn("py3.15: a &amp; b", svg)
        self.assertIn('href="https://example.test/?a=1&amp;b=2"', svg)


class BuildTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def projects(self, **kw):
        path = self.root / "python-3.15-projects.json"
        path.write_text(json.dumps(data(**kw)), encoding="utf-8")
        return path

    def test_one_badge_per_project_inside_the_badge_folder(self):
        site = self.root / "site"
        path = self.projects(
            projects=[
                project("pallets/flask", [True, True, True]),
                project("numpy/numpy", [True, False, False]),
            ]
        )
        self.assertEqual(build_project_badges.build(path, site), 2)
        flask = (site / "python-3.15" / "badge" / "pallets" / "flask.svg").read_text(encoding="utf-8")
        numpy = (site / "python-3.15" / "badge" / "numpy" / "numpy.svg").read_text(encoding="utf-8")
        self.assertIn(">installs</text>", flask)
        self.assertIn(">blocked</text>", numpy)

    def test_a_file_that_fails_the_page_check_writes_nothing(self):
        site = self.root / "site"
        path = self.root / "bad.json"
        row = project("pallets/flask", [True, False, True])
        row["blockers"] = []  # a failing target without the package that stops it: check() refuses the file
        path.write_text(json.dumps(data(projects=[row])), encoding="utf-8")
        with self.assertRaises(SystemExit):
            build_project_badges.build(path, site)
        self.assertFalse((site / "python-3.15" / "badge").exists())


if __name__ == "__main__":
    unittest.main()
