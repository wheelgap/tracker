"""Package pages answer "does X have Python 3.15 wheels?" in their title, description and og:title, and the top
500 by downloads get their own share card (issue #331). The titles live in scripts/build_pages.py, not
scripts/build_lookup.py as the issue names it: build_lookup.py only writes the per-package JSON files."""

import contextlib
import io
import json
import re
import tempfile
import unittest
from pathlib import Path

from scripts import build_pages, share_cards

ROOT = Path(__file__).resolve().parent.parent
PLATFORMS = [
    "linux-x86_64", "linux-aarch64", "musl-x86_64", "musl-aarch64", "macos-arm64", "macos-x86_64",
    "win-amd64", "win-arm64", "pyodide",
]
DATA = [ROOT / "data" / name for name in (
    "upstream-fixes.json", "upstream-fixes-freethreaded.json", "builds.json", "upstream-proofs.json", "timeline.json",
)]  # fmt: skip


def targets(pythons=("3.14", "3.15")):
    return [
        {"label": f"{py} {pl}", "python": py, "platform": pl} for py in pythons for pl in PLATFORMS
    ]


def package(rank, name, missing_315=(), error=None, version="2.3.1"):
    """A package with a wheel everywhere on 3.15 except missing_315 (platform keys)."""
    results = []
    for target in targets():
        if target["python"] == "3.15" and target["platform"] in missing_315:
            results.append("source")
        else:
            results.append("wheel")
    return {
        "rank": rank, "name": name, "version": version, "downloads": 1000 - rank, "pure": False, "error": error,
        "results": results,
    }


def scan(packages, generated="2026-12-07T13:39:32+00:00"):
    return {
        "schema": 1, "generated": generated, "wheelgap": "0.19.0", "targets": targets(),
        "summary": {}, "packages": packages,
    }


def columns(data):
    return build_pages.native_columns(data, "3.15")


class TitleTests(unittest.TestCase):
    def test_full_coverage(self):
        self.assertEqual(
            build_pages.answer_title(package(1, "numpy"), columns(scan([])), "3.15"),
            "Does numpy have Python 3.15 wheels? Yes, on all 8 platforms",
        )

    def test_partial_coverage_names_what_is_missing(self):
        data = scan([])
        self.assertEqual(
            build_pages.answer_title(package(1, "numpy", {"win-arm64", "musl-aarch64"}), columns(data), "3.15"),
            "Does numpy have Python 3.15 wheels? On 6 of 8: not Alpine ARM64 and Windows ARM64",
        )

    def test_no_coverage(self):
        data = scan([])
        title = build_pages.answer_title(package(1, "numpy", set(PLATFORMS[:8])), columns(data), "3.15")
        self.assertEqual(title, "Does numpy have Python 3.15 wheels? No, on none of the 8 platforms")

    def test_a_lookup_error_has_no_answer(self):
        data = scan([])
        self.assertEqual(
            build_pages.answer_title(package(1, "numpy", error="not found"), columns(data), "3.15"),
            "Does numpy have Python 3.15 wheels? Unknown: the latest scan couldn't look this package up on PyPI",
        )

    def test_pyodide_does_not_count(self):
        # No wheel on Pyodide, wheels on all eight native platforms: still "all 8".
        pkg = package(1, "numpy")
        index = next(i for i, t in enumerate(targets()) if t["label"] == "3.15 pyodide")
        pkg["results"][index] = "missing"
        self.assertEqual(
            build_pages.answer_title(pkg, columns(scan([])), "3.15"),
            "Does numpy have Python 3.15 wheels? Yes, on all 8 platforms",
        )

    def test_the_title_matches_the_badge(self):
        # The same numbers the badge shows: a bundled result on a native platform counts as a wheel.
        data = scan([])
        pkg = package(1, "numpy", {"win-arm64"})
        index = next(i for i, t in enumerate(targets()) if t["label"] == "3.15 win-arm64")
        pkg["results"][index] = "bundled"
        self.assertEqual(
            build_pages.answer_title(pkg, columns(data), "3.15"),
            "Does numpy have Python 3.15 wheels? Yes, on all 8 platforms",
        )


class CardTests(unittest.TestCase):
    def test_full_coverage_card(self):
        data = scan([])
        card = build_pages.package_card(package(18, "numpy"), data, "3.15")
        self.assertEqual(card["page"], "p/numpy")
        self.assertEqual(card["eyebrow"], "Python 3.15")
        self.assertEqual(card["headline"], "numpy has Python 3.15 wheels on all 8 platforms")
        self.assertEqual(card["lines"], ["numpy 2.3.1 · #18 by downloads"])
        self.assertEqual(card["colour"], "linux_aarch64")
        self.assertEqual(card["image"], "https://wheelgap.github.io/tracker/p/numpy/og.png")

    def test_partial_coverage_card_names_what_is_missing(self):
        data = scan([])
        card = build_pages.package_card(package(1, "cryptography", {"macos-x86_64"}), data, "3.15")
        self.assertEqual(card["headline"], "cryptography has Python 3.15 wheels on 7 of 8")
        self.assertEqual(card["lines"], ["Not yet on macOS Intel"])
        self.assertEqual(card["colour"], "freethreaded")

    def test_no_coverage_card(self):
        card = build_pages.package_card(package(1, "numpy", set(PLATFORMS[:8])), scan([]), "3.15")
        self.assertEqual(card["headline"], "numpy has no Python 3.15 wheels yet")
        self.assertEqual(card["lines"], ["None of the 8 platforms has one"])
        self.assertEqual(card["colour"], "freethreaded")

    def test_no_card_for_a_lookup_error(self):
        self.assertIsNone(build_pages.package_card(package(1, "numpy", error="not found"), scan([]), "3.15"))


class PageTests(unittest.TestCase):
    def build(self, pkg, card=None):
        return build_pages.page(pkg, scan([pkg]), "3.15", card=card)

    def meta(self, page, prefix, key):
        match = re.search(rf'<meta {prefix}="{key}" content="([^"]*)">', page)
        assert match, key
        return match.group(1)

    def test_error_page_title_keeps_the_error_first_then_the_answer(self):
        pkg = package(1, "numpy", {"win-arm64"})
        page = self.build(pkg)
        # The install error people paste into a search box stays first in <title> and the heading.
        self.assertIn("<title>Failed building wheel for numpy? Python 3.15 wheels on 7 of 8 platforms</title>", page)
        self.assertIn("<h1>Failed building wheel for numpy?</h1>", page)
        self.assertEqual(
            self.meta(page, "property", "og:title"),
            "Does numpy have Python 3.15 wheels? On 7 of 8: not Windows ARM64",
        )
        description = self.meta(page, "name", "description")
        self.assertLessEqual(len(description), build_pages.DESCRIPTION_LIMIT)

    def test_page_without_an_error_leads_with_the_answer(self):
        page = self.build(package(1, "numpy"))
        title = "Does numpy have Python 3.15 wheels? Yes, on all 8 platforms"
        self.assertIn(f"<title>{title}</title>", page)
        self.assertEqual(self.meta(page, "property", "og:title"), title)
        description = self.meta(page, "name", "description")
        self.assertTrue(description.startswith("Python 3.15 wheels on all 8 platforms. "))
        self.assertLessEqual(len(description), build_pages.DESCRIPTION_LIMIT)

    def test_page_with_its_own_card_names_it(self):
        pkg = package(1, "numpy")
        card = build_pages.package_card(pkg, scan([pkg]), "3.15")
        page = self.build(pkg, card=card)
        self.assertEqual(self.meta(page, "property", "og:image"), "https://wheelgap.github.io/tracker/p/numpy/og.png")
        self.assertIn("numpy has Python 3.15 wheels on all 8 platforms", self.meta(page, "property", "og:image:alt"))

    def test_page_without_a_card_uses_the_site_image(self):
        page = self.build(package(1, "numpy"))
        self.assertEqual(self.meta(page, "property", "og:image"), "https://wheelgap.github.io/tracker/og.png")

    def test_build_names_the_card_only_when_it_is_installed(self):
        data = scan([package(1, "numpy"), package(2, "scipy")])
        with tempfile.TemporaryDirectory() as temp:
            site = Path(temp) / "_site"
            (site / "p" / "numpy").mkdir(parents=True)
            (site / "p" / "numpy" / "og.png").write_bytes(b"not a real png, only its presence matters here")
            coverage = Path(temp) / "coverage.json"
            coverage.write_text(json.dumps(data), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                build_pages.build(coverage, site)
            numpy = (site / "p" / "numpy" / "index.html").read_text(encoding="utf-8")
            scipy = (site / "p" / "scipy" / "index.html").read_text(encoding="utf-8")
            self.assertIn('og:image" content="https://wheelgap.github.io/tracker/p/numpy/og.png"', numpy)
            self.assertIn('og:image" content="https://wheelgap.github.io/tracker/og.png"', scipy)


class ShareCardsTests(unittest.TestCase):
    def test_only_the_top_500_get_a_card(self):
        packages = [package(i, f"pkg-{i:03d}") for i in range(1, 502)]
        packages.append(package(600, "pkg-err", error="not found"))
        with tempfile.TemporaryDirectory() as temp:
            coverage = Path(temp) / "coverage.json"
            coverage.write_text(json.dumps(scan(packages)), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                found = share_cards.cards(*DATA, None, coverage)
        pages = sorted(k for k in found if k.startswith("p/"))
        self.assertEqual(len(pages), 500)
        self.assertEqual(pages[0], "p/pkg-001")
        self.assertEqual(pages[-1], "p/pkg-500")
        self.assertNotIn("p/pkg-501", found)
        self.assertNotIn("p/pkg-err", found)  # a lookup error gets no card
        self.assertEqual(found["p/pkg-001"]["headline"], "pkg-001 has Python 3.15 wheels on all 8 platforms")

    def test_no_package_cards_without_coverage(self):
        with contextlib.redirect_stdout(io.StringIO()):
            found = share_cards.cards(*DATA)
        self.assertFalse([k for k in found if k.startswith("p/")])

    def test_an_unreadable_coverage_file_warns_instead_of_failing(self):
        with tempfile.TemporaryDirectory() as temp:
            missing = Path(temp) / "nope.json"
            with contextlib.redirect_stdout(io.StringIO()) as out:
                found = share_cards.cards(*DATA, None, missing)
        self.assertIn("no package cards", out.getvalue())
        self.assertFalse([k for k in found if k.startswith("p/")])


if __name__ == "__main__":
    unittest.main()
