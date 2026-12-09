"""The top-100 readiness grids (scripts/build_top100.py, issues #341, #350 and #351): the count, the colour rule
(abi3 counts, Pyodide doesn't), the label fitting for long names, the page the publish step writes, and the
free-threaded and Windows on ARM grids drawn from the same scan."""

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

from scripts import build_top100, share_cards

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


def package(rank, name, missing_315=(), pyodide="wheel", other="wheel"):
    """A package with a wheel everywhere on 3.15 except missing_315 (platform keys), and `other` elsewhere."""
    results = []
    for target in targets():
        if target["python"] == "3.15" and target["platform"] in missing_315:
            results.append("source")
        elif target["python"] == "3.15" and target["platform"] == "pyodide":
            results.append(pyodide)
        else:
            results.append(other)
    return {
        "rank": rank, "name": name, "version": "1.0", "downloads": 1000 - rank, "pure": False, "error": None,
        "results": results,
    }


def scan(packages, generated="2026-12-07T13:39:32+00:00"):
    return {
        "schema": 1, "generated": generated, "wheelgap": "0.19.0", "targets": targets(),
        "summary": {}, "packages": packages,
    }


def top100_scan():
    """100 packages by rank: 97 ready, and three each missing one platform (one of them a 25-character name)."""
    packages = [package(i, f"pkg-{i:03d}") for i in range(1, 98)]
    packages.append(package(98, "jsonschema-specifications", missing_315={"macos-x86_64"}))
    packages.append(package(99, "pkg-099", missing_315={"win-arm64"}))
    packages.append(package(100, "pkg-100", missing_315={"win-arm64"}))
    return scan(packages)


class CountTests(unittest.TestCase):
    def test_count_and_headline(self):
        data = top100_scan()
        python, date, found, total = build_top100.entries(data)
        self.assertEqual((python, date, total), ("3.15", "2026-12-07", 8))
        self.assertEqual(len(found), 100)
        self.assertEqual(sum(1 for e in found if e["ready"]), 97)
        self.assertEqual(
            build_top100.headline(python, 97, 100), "97 of the top 100 PyPI packages ship Python 3.15 wheels"
        )
        self.assertEqual([e["name"] for e in found[:3]], ["pkg-001", "pkg-002", "pkg-003"])
        waiting = [e for e in found if not e["ready"]]
        self.assertEqual(
            [(e["name"], e["missing"]) for e in waiting],
            [("jsonschema-specifications", ["macOS Intel"]), ("pkg-099", ["Windows ARM64"]),
             ("pkg-100", ["Windows ARM64"])],
        )

    def test_newer_python_does_not_change_the_315_grid(self):
        # Wheels everywhere on 3.14 and 3.16, but Windows ARM64 is missing on 3.15.
        pkg = package(1, "pkg-001", missing_315={"win-arm64"})
        data = scan([pkg])
        data["targets"].extend(targets(("3.16",)))
        pkg["results"].extend(["wheel"] * len(PLATFORMS))

        made = build_top100.card(data)
        self.assertEqual(made["grid"]["python"], "3.15")
        self.assertEqual(made["headline"], "0 of the top 1 PyPI packages ship Python 3.15 wheels")
        self.assertEqual(made["grid"]["entries"][0]["missing"], ["Windows ARM64"])
        text = build_top100.page(data, made)
        self.assertIn('<title>0 of the top 1 PyPI packages ship Python 3.15 wheels</title>', text)
        self.assertIn('alt="0 of the top 1 PyPI packages ship Python 3.15 wheels"', text)
        self.assertIn("Still waiting for a Python 3.15 wheel", text)
        self.assertNotIn("Python 3.16", text)

    def test_missing_315_does_not_publish_the_page(self):
        pkg = package(1, "pkg-001")
        data = scan([pkg])
        data["targets"] = targets(("3.16",))
        pkg["results"] = ["wheel"] * len(PLATFORMS)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            coverage = root / "coverage.json"
            coverage.write_text(json.dumps(data), encoding="utf-8")
            site = root / "_site"
            with self.assertRaisesRegex(SystemExit, "no targets for Python 3.15"):
                build_top100.build(coverage, site)
            self.assertFalse(site.exists())

    def test_an_abi3_wheel_counts_and_pyodide_does_not(self):
        # The scan records an abi3 or py3 wheel as a plain "wheel": a package with one on every native platform is
        # ready, even with no wheel on Pyodide.
        data = scan([package(1, "pkg-001", pyodide="missing")])
        _, _, found, _ = build_top100.entries(data)
        self.assertEqual(found[0]["ready"], True)
        # A bundled result on a native platform counts too, as the badge's rule says; source or unknown doesn't.
        for result in ("bundled", "source", "unknown"):
            pkg = package(1, "pkg-001")
            index = next(i for i, t in enumerate(targets()) if t["label"] == "3.15 win-arm64")
            pkg["results"][index] = result
            _, _, found, _ = build_top100.entries(scan([pkg]))
            self.assertEqual(found[0]["ready"], result == "bundled", result)


class CardTests(unittest.TestCase):
    def test_card_is_the_grid_page_with_its_own_image(self):
        made = build_top100.card(top100_scan())
        self.assertEqual(made["page"], "python-3.15/top-100")
        self.assertEqual(made["image"], "https://wheelgap.github.io/tracker/python-3.15/top-100.png")
        self.assertEqual(made["headline"], "97 of the top 100 PyPI packages ship Python 3.15 wheels")
        self.assertEqual(len(made["grid"]["entries"]), 100)

    def test_share_cards_draws_the_grid_only_with_coverage(self):
        found = share_cards.cards(*DATA, ROOT / "data" / "python-3.15-projects.json", ROOT / "data" / "coverage.json")
        self.assertIsInstance(found["python-3.15/top-100"], dict)
        # The nightly scan moves the number, so this checks the card against the data, not a fixed count.
        live = build_top100.card(build_top100.load(ROOT / "data" / "coverage.json"))
        self.assertEqual(found["python-3.15/top-100"], live)
        self.assertRegex(live["headline"], r"^\d+ of the top 100 PyPI packages ship Python 3\.\d+ wheels$")
        without = share_cards.cards(*DATA)
        self.assertNotIn("python-3.15/top-100", without)


class PageTests(unittest.TestCase):
    def test_page_lists_the_waiting_packages_and_what_each_is_missing(self):
        data = top100_scan()
        text = build_top100.page(data, build_top100.card(data))
        self.assertIn("<title>97 of the top 100 PyPI packages ship Python 3.15 wheels</title>", text)
        self.assertIn('og:image" content="https://wheelgap.github.io/tracker/python-3.15/top-100.png"', text)
        for name, missing in (("jsonschema-specifications", "macOS Intel"), ("pkg-099", "Windows ARM64")):
            self.assertIn(f'href="https://wheelgap.github.io/tracker/p/{name}/">{name}</a>', text)
            self.assertIn(missing, text)
        self.assertIn("Still waiting", text)
        self.assertIn("Checked 2026-12-07", text)

    def test_page_without_a_drawn_grid_uses_the_site_image(self):
        text = build_top100.page(top100_scan())
        self.assertIn('og:image" content="https://wheelgap.github.io/tracker/og.png"', text)
        self.assertNotIn("top-100.png", text)

    def test_a_failed_lookup_is_unknown_not_missing_everywhere(self):
        packages = [package(i, f"pkg-{i:03d}") for i in range(1, 100)]
        failed = package(100, "pkg-100")
        failed["error"] = "lookup failed"
        failed["results"] = ["unknown"] * len(failed["results"])
        data = scan(packages + [failed])
        _, _, found, _ = build_top100.entries(data)
        self.assertEqual((found[-1]["ready"], found[-1]["unknown"], found[-1]["missing"]), (False, True, []))
        text = build_top100.page(data)
        self.assertIn("99 of the top 100 PyPI packages", text)
        self.assertIn("Couldn&#x27;t be looked up in this scan", text)
        self.assertNotIn("and 5 more", text)  # not "missing" on every platform

    def test_page_says_how_many_are_pure_python(self):
        packages = [package(i, f"pkg-{i:03d}") for i in range(1, 101)]
        for p in packages[:80]:
            p["pure"] = True
        packages[-1]["results"][-2] = "source"  # a compiled one missing 3.15 win-arm64
        text = build_top100.page(scan(packages))
        self.assertIn("80 of the 99 are pure Python", text)
        self.assertIn("Of the 20 with compiled code, 19 ship a Python 3.15 wheel on every platform.", text)

    def test_page_with_nothing_waiting_says_so(self):
        data = scan([package(i, f"pkg-{i:03d}") for i in range(1, 101)])
        self.assertIn("None: all 100 of the top 100 ship", build_top100.page(data))

    def test_optional_links_only_after_the_grid_page_is_published(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            site = root / "_site"
            projects = site / "python-3.15" / "index.html"
            projects.parent.mkdir(parents=True)
            home = site / "index.html"
            home.write_text((ROOT / "site" / "index.html").read_text(encoding="utf-8"), encoding="utf-8")
            projects.write_text("<main><!-- top-100:start --><!-- top-100:end --></main>", encoding="utf-8")
            coverage = root / "coverage.json"
            coverage.write_text("{}", encoding="utf-8")
            with self.assertRaises(SystemExit):
                build_top100.build(coverage, site)
            for page in (home, projects):
                self.assertNotIn("top-100/", page.read_text(encoding="utf-8"))

            coverage.write_text(json.dumps(top100_scan()), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                build_top100.build(coverage, site)
            self.assertIn('href="python-3.15/">Python 3.15 projects</a> · <a href="python-3.15/top-100/">',
                          home.read_text(encoding="utf-8"))
            self.assertIn('href="top-100/"', projects.read_text(encoding="utf-8"))
            self.assertNotIn('src="top-100.png"', projects.read_text(encoding="utf-8"))

            build_top100._link_from_published_pages(site, build_top100.card(top100_scan()))
            text = projects.read_text(encoding="utf-8")
            self.assertIn('<figure class="share-grid"><a href="top-100/">', text)
            self.assertIn('<img src="top-100.png" alt="97 of the top 100 PyPI packages ship Python 3.15 wheels"', text)
            self.assertEqual(1, text.count('href="top-100/"'))

    def test_other_grids_leave_the_python_315_links_alone(self):
        # The publish step builds the free-threaded and Windows on ARM grids too: only the 3.15 one fills the slots.
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            site = root / "_site"
            projects = site / "python-3.15" / "index.html"
            projects.parent.mkdir(parents=True)
            home = site / "index.html"
            home.write_text((ROOT / "site" / "index.html").read_text(encoding="utf-8"), encoding="utf-8")
            projects.write_text("<main><!-- top-100:start --><!-- top-100:end --></main>", encoding="utf-8")
            coverage = root / "coverage.json"
            coverage.write_text(json.dumps(ft_scan()), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                build_top100.build(coverage, site, grid=FREE_THREADED)
            for page in (home, projects):
                self.assertIn("<!-- top-100:start --><!-- top-100:end -->", page.read_text(encoding="utf-8"))

    def test_build_publishes_the_checked_grid_and_the_page(self):
        if FONTS is None:
            self.skipTest(SKIP)
        with tempfile.TemporaryDirectory() as temp:
            drawn, site = Path(temp) / "cards", Path(temp) / "_site"
            coverage = Path(temp) / "coverage.json"
            coverage.write_text(json.dumps(top100_scan()), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                share_cards.write(drawn, build_top100.card(top100_scan()), FONTS)
            with contextlib.redirect_stdout(io.StringIO()):
                written = build_top100.build(coverage, site, drawn)
            self.assertTrue((site / "python-3.15" / "top-100.png").is_file())
            self.assertEqual(share_cards.png_size((site / "python-3.15" / "top-100.png").read_bytes()), (1280, 640))
            text = written.read_text(encoding="utf-8")
            self.assertIn('og:image" content="https://wheelgap.github.io/tracker/python-3.15/top-100.png"', text)
            self.assertIn('<img src="../top-100.png"', text)

    def test_build_without_drawn_cards_still_writes_the_page(self):
        with tempfile.TemporaryDirectory() as temp:
            site = Path(temp) / "_site"
            coverage = Path(temp) / "coverage.json"
            coverage.write_text(json.dumps(top100_scan()), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                written = build_top100.build(coverage, site)
            self.assertTrue(written.is_file())
            self.assertFalse((site / "python-3.15" / "top-100.png").exists())
            self.assertIn('og:image" content="https://wheelgap.github.io/tracker/og.png"',
                          written.read_text(encoding="utf-8"))


def _drawing_setup():
    """(fonts, None) when the drawing tests can run, else (None, why they're skipped): the same gate as
    tests/test_share_cards.py (check.yml runs them with Pillow and the DejaVu fonts)."""
    required = os.environ.get("SHARE_CARDS_FONTS")
    try:
        import PIL  # noqa: F401
    except ImportError:
        if required:
            raise
        return None, "needs Pillow"
    try:
        return share_cards.font_paths(Path(required) if required else share_cards.FONT_DIR), None
    except FileNotFoundError:
        if required:
            raise
        return None, "needs the DejaVu fonts (set SHARE_CARDS_FONTS)"


FONTS, SKIP = _drawing_setup()


@unittest.skipIf(FONTS is None, SKIP or "")
class DrawingTests(unittest.TestCase):
    def test_the_grid_draws_inside_the_card_and_clips_long_names(self):
        made = build_top100.card(top100_scan())
        canvas = share_cards.Canvas(FONTS)
        share_cards._frame(canvas, made)
        share_cards._grid_card(canvas, made)
        drawn, boxes = canvas.drawn, canvas.boxes
        self.assertIn("97 of the top 100 PyPI packages ship Python 3.15 wheels", " ".join(" ".join(drawn).split()))
        self.assertIn("Checked 2026-12-07 · top 100 by downloads", drawn)
        address, labels = boxes[2], boxes[3:]
        width, height = share_cards.WIDTH, share_cards.HEIGHT
        for text, (left, top, right, bottom) in zip(drawn[3:], labels):
            self.assertGreaterEqual(left, share_cards.MARGIN - 4, text)
            self.assertLessEqual(right, width - share_cards.MARGIN + 1, text)  # inside the margins
            self.assertLess(bottom, address[1], text)  # and above the address
        clipped = [text for text in drawn if text.endswith("…")]
        self.assertIn("jsonsche…", clipped)  # the 25-character name is clipped to its column
        image, _ = share_cards.draw(made, FONTS)
        self.assertEqual((image.size, image.mode), ((1280, 640), "RGB"))


FREE_THREADED = build_top100.Grid("platforms/free-threaded/top-100", "3.14t")
FT_PLATFORMS = [p for p in PLATFORMS if p != "pyodide"]  # there's no free-threaded Pyodide


def ft_scan(missing=None, pure=()):
    """A scan of 3.14, 3.14t (no Pyodide) and 3.15, 100 packages with a wheel everywhere but the 3.14t targets in
    missing (name: {platform: result}); the packages named in pure are pure Python."""
    missing = missing or {}
    labels = targets(("3.14",)) + [
        {"label": f"3.14t {pl}", "python": "3.14t", "platform": pl} for pl in FT_PLATFORMS
    ] + targets(("3.15",))
    packages = []
    for rank in range(1, 101):
        name = f"pkg-{rank:03d}"
        gaps = missing.get(name, {})
        results = [gaps.get(t["platform"], "wheel") if t["python"] == "3.14t" else "wheel" for t in labels]
        packages.append({
            "rank": rank, "name": name, "version": "1.0", "downloads": 1000 - rank, "pure": name in pure,
            "error": None, "results": results,
        })  # fmt: skip
    data = scan(packages)
    data["targets"] = labels
    return data


class FreeThreadedTests(unittest.TestCase):
    """The free-threaded grid (#350): the same rule and page, for Python 3.14t, at platforms/free-threaded/top-100."""

    def test_it_is_one_of_the_published_grids(self):
        self.assertEqual(build_top100.GRIDS, (build_top100.DEFAULT, FREE_THREADED, WINDOWS_ARM))
        self.assertEqual(build_top100.DEFAULT, build_top100.Grid("python-3.15/top-100", "3.15"))

    def test_count_is_the_314t_targets_only(self):
        # An abi3 wheel doesn't install on 3.14t, so the scan has no wheel there: here pkg-002 has none on Windows
        # ARM64 and pkg-003 builds from source on every platform; 3.14 and 3.15 have wheels everywhere.
        data = ft_scan({"pkg-002": {"win-arm64": "source"}, "pkg-003": dict.fromkeys(FT_PLATFORMS, "source")})
        python, date, found, total = build_top100.entries(data, FREE_THREADED)
        self.assertEqual((python, date, total), ("3.14t", "2026-12-07", 8))
        self.assertEqual(sum(1 for e in found if e["ready"]), 98)
        self.assertEqual(found[1]["missing"], ["Windows ARM64"])
        self.assertEqual(len(found[2]["missing"]), 8)
        self.assertEqual(sum(1 for e in build_top100.entries(data)[2] if e["ready"]), 100)  # 3.15's grid is untouched
        self.assertEqual(
            build_top100.headline(python, 98, 100), "98 of the top 100 PyPI packages ship free-threaded Python 3.14t wheels"
        )

    def test_no_314t_targets_stops_the_page(self):
        data = scan([package(1, "pkg-001")])
        with self.assertRaisesRegex(SystemExit, "no targets for Python 3.14t"):
            build_top100.entries(data, FREE_THREADED)

    def test_card(self):
        made = build_top100.card(ft_scan({"pkg-100": {"macos-x86_64": "source"}}), FREE_THREADED)
        self.assertEqual(made["page"], "platforms/free-threaded/top-100")
        self.assertEqual(made["image"], "https://wheelgap.github.io/tracker/platforms/free-threaded/top-100.png")
        self.assertEqual(made["address"], "wheelgap.github.io/tracker/platforms/free-threaded/top-100/")
        self.assertEqual(made["headline"], "99 of the top 100 PyPI packages ship free-threaded Python 3.14t wheels")
        self.assertEqual((made["eyebrow"], made["colour"]), ("Free-threaded Python", "freethreaded"))
        self.assertEqual(made["grid"]["python"], "3.14t")

    def test_page(self):
        data = ft_scan({"pkg-100": {"macos-x86_64": "source"}}, pure={f"pkg-{i:03d}" for i in range(1, 81)})
        text = build_top100.page(data, build_top100.card(data, FREE_THREADED), FREE_THREADED)
        self.assertIn("<title>99 of the top 100 PyPI packages ship free-threaded Python 3.14t wheels</title>", text)
        self.assertIn('<link rel="canonical" href="https://wheelgap.github.io/tracker/platforms/free-threaded/top-100/">',
                      text)  # fmt: skip
        self.assertIn('og:image" content="https://wheelgap.github.io/tracker/platforms/free-threaded/top-100.png"', text)
        self.assertIn('<img src="../top-100.png"', text)
        self.assertIn('href="../../../style.css', text)  # three folders down
        self.assertIn('href="../../../favicon.svg"', text)
        # The honesty line: 80 of the 99 ready are pure Python, and 19 of the 20 compiled ones ship a 3.14t wheel.
        self.assertIn("80 of the 99 are pure Python", text)
        self.assertIn("Of the 20 with compiled code, 19 ship a free-threaded Python 3.14t wheel on every platform.",
                      text)  # fmt: skip
        self.assertIn("Still waiting for a free-threaded Python 3.14t wheel", text)
        self.assertIn('href="https://wheelgap.github.io/tracker/p/pkg-100/">pkg-100</a></td><td>macOS Intel', text)
        self.assertIn("orange otherwise. A wheel tagged py3 counts: it installs on every Python. One tagged abi3 doesn't",
                      text)  # fmt: skip
        self.assertNotIn("wheels badge", text)  # the badge is for the newest regular Python
        self.assertIn("its own cp314t wheel", text)
        self.assertNotIn("Pyodide", text)  # there's no free-threaded Pyodide to leave out
        self.assertNotIn("abi3 or py3 counts", text)
        self.assertIn('<a href="https://wheelgap.github.io/tracker/platforms/free-threaded/">Free-threaded Python', text)
        self.assertNotIn("python-3.15/", text)

    def test_build_publishes_it_at_its_own_path(self):
        with tempfile.TemporaryDirectory() as temp:
            site = Path(temp) / "_site"
            coverage = Path(temp) / "coverage.json"
            coverage.write_text(json.dumps(ft_scan()), encoding="utf-8")
            drawn = None
            if FONTS is not None:
                drawn = Path(temp) / "cards"
                with contextlib.redirect_stdout(io.StringIO()):
                    share_cards.write(drawn, build_top100.card(ft_scan(), FREE_THREADED), FONTS)
                    # 3.15's card doesn't stand in for this one
                    share_cards.write(drawn, build_top100.card(ft_scan()), FONTS)
            with contextlib.redirect_stdout(io.StringIO()):
                written = build_top100.build(coverage, site, drawn, FREE_THREADED)
            self.assertEqual(written, site / "platforms" / "free-threaded" / "top-100" / "index.html")
            self.assertFalse((site / "python-3.15").exists())
            self.assertIn("https://wheelgap.github.io/tracker/platforms/free-threaded/top-100/",
                          (site / "sitemap.xml").read_text(encoding="utf-8"))  # fmt: skip
            png = site / "platforms" / "free-threaded" / "top-100.png"
            if FONTS is not None:
                self.assertEqual(share_cards.png_size(png.read_bytes()), (1280, 640))
                self.assertIn('<img src="../top-100.png"', written.read_text(encoding="utf-8"))
            else:
                self.assertFalse(png.exists())

    def test_share_cards_draws_both_grids(self):
        found = share_cards.cards(*DATA, ROOT / "data" / "python-3.15-projects.json", ROOT / "data" / "coverage.json")
        live = build_top100.card(build_top100.load(ROOT / "data" / "coverage.json"), FREE_THREADED)
        self.assertEqual(found["platforms/free-threaded/top-100"], live)
        self.assertRegex(live["headline"], r"^\d+ of the top 100 PyPI packages ship free-threaded Python 3\.14t wheels$")
        self.assertNotIn("platforms/free-threaded/top-100", share_cards.cards(*DATA))


WINDOWS_ARM = build_top100.Grid("platforms/windows-arm/top-100", "3.15", "win-arm64")


def arm_scan(results=None, pure=(), pythons=("3.14", "3.15")):
    """100 packages with a wheel everywhere but on Python 3.15's win-arm64, where results (name: result) says; on the
    other Pythons and platforms, a wheel."""
    results = results or {}
    labels = targets(pythons)
    packages = []
    for rank in range(1, 101):
        name = f"pkg-{rank:03d}"
        row = [
            results.get(name, "wheel") if (t["python"], t["platform"]) == ("3.15", "win-arm64") else "wheel"
            for t in labels
        ]
        packages.append({
            "rank": rank, "name": name, "version": "1.0", "downloads": 1000 - rank, "pure": name in pure,
            "error": None, "results": row,
        })  # fmt: skip
    data = scan(packages)
    data["targets"] = labels
    return data


class WindowsArmTests(unittest.TestCase):
    """The Windows on ARM grid (#351): one platform, win-arm64, for Python 3.15."""

    def test_count_is_win_arm64_on_python_315(self):
        data = arm_scan({"pkg-002": "source", "pkg-003": "missing"})
        # A free-threaded Python newer than it doesn't count.
        data["targets"].append({"label": "3.16t win-arm64", "python": "3.16t", "platform": "win-arm64"})
        for p in data["packages"]:
            p["results"].append("source")
        python, date, found, total = build_top100.entries(data, WINDOWS_ARM)
        self.assertEqual((python, date, total), ("3.15", "2026-12-07", 1))
        self.assertEqual(sum(1 for e in found if e["ready"]), 98)
        self.assertEqual([e["missing"] for e in found[1:3]], [["Windows ARM64"], ["Windows ARM64"]])
        self.assertEqual(sum(1 for e in build_top100.entries(data)[2] if e["ready"]), 98)  # 3.15's own grid agrees
        self.assertEqual(
            build_top100.headline(python, 98, 100, "win-arm64"),
            "98 of the top 100 PyPI packages ship Windows on ARM wheels for Python 3.15",
        )

    def test_a_newer_python_doesnt_move_it(self):
        # Pinned like the 3.15 grid (#353): a 3.16 pre-release in the scan, with no wheels yet, changes nothing.
        data = arm_scan({"pkg-001": "source"}, pythons=("3.14", "3.15", "3.16"))
        index = next(i for i, t in enumerate(data["targets"]) if t["label"] == "3.16 win-arm64")
        for p in data["packages"]:
            p["results"][index] = "source"
        python, _, found, _ = build_top100.entries(data, WINDOWS_ARM)
        self.assertEqual((python, sum(1 for e in found if e["ready"])), ("3.15", 99))
        self.assertEqual(build_top100.card(data, WINDOWS_ARM)["grid"]["python"], "3.15")

    def test_only_win_arm64_decides_a_square(self):
        data = arm_scan()
        index = next(i for i, t in enumerate(data["targets"]) if t["label"] == "3.15 macos-x86_64")
        data["packages"][0]["results"][index] = "source"
        _, _, found, _ = build_top100.entries(data, WINDOWS_ARM)
        self.assertTrue(found[0]["ready"])
        self.assertFalse(build_top100.entries(data)[2][0]["ready"])  # but it does on the every-platform grid

    def test_no_win_arm64_target_stops_the_page(self):
        data = arm_scan()
        keep = [i for i, t in enumerate(data["targets"]) if t["platform"] != "win-arm64"]
        data["targets"] = [data["targets"][i] for i in keep]
        for p in data["packages"]:
            p["results"] = [p["results"][i] for i in keep]
        with self.assertRaisesRegex(SystemExit, "no targets for Python 3.15 on win-arm64"):
            build_top100.entries(data, WINDOWS_ARM)

    def test_card(self):
        made = build_top100.card(arm_scan({"pkg-100": "source"}), WINDOWS_ARM)
        self.assertEqual(made["page"], "platforms/windows-arm/top-100")
        self.assertEqual(made["image"], "https://wheelgap.github.io/tracker/platforms/windows-arm/top-100.png")
        self.assertEqual(made["headline"], "99 of the top 100 PyPI packages ship Windows on ARM wheels for Python 3.15")
        self.assertEqual((made["eyebrow"], made["colour"]), ("Windows on ARM", "win_arm64"))
        self.assertEqual(made["grid"]["python"], "3.15")

    def test_page(self):
        data = arm_scan({"pkg-099": "source", "pkg-100": "missing"}, pure={f"pkg-{i:03d}" for i in range(1, 81)})
        failed = data["packages"][97]
        failed["error"], failed["results"] = "lookup failed", ["unknown"] * len(failed["results"])
        text = build_top100.page(data, build_top100.card(data, WINDOWS_ARM), WINDOWS_ARM)
        title = "97 of the top 100 PyPI packages ship Windows on ARM wheels for Python 3.15"
        self.assertIn(f"<title>{title}</title>", text)
        self.assertIn("A package counts as ready when it ships a wheel that installs on Windows ARM64 with Python 3.15.",
                      text)  # fmt: skip
        self.assertIn('<link rel="canonical" href="https://wheelgap.github.io/tracker/platforms/windows-arm/top-100/">',
                      text)  # fmt: skip
        self.assertIn('href="../../../style.css', text)
        self.assertIn("80 of the 97 are pure Python", text)
        self.assertIn("Of the 19 with compiled code, 17 ship a Windows on ARM wheel for Python 3.15.</p>", text)
        self.assertIn("Still waiting for a Windows on ARM wheel for Python 3.15", text)
        # Each waiting package links its package page, with what the scan found on Windows ARM64.
        self.assertIn('<th scope="col">On Windows ARM64</th>', text)
        self.assertIn('href="https://wheelgap.github.io/tracker/p/pkg-099/">pkg-099</a></td><td>from source</td>', text)
        self.assertIn('href="https://wheelgap.github.io/tracker/p/pkg-100/">pkg-100</a></td><td>can&#x27;t install</td>',
                      text)  # fmt: skip
        self.assertIn("pkg-098</a></td><td>Couldn&#x27;t be looked up in this scan</td>", text)
        self.assertIn("green when it ships a wheel for Windows ARM64 on Python 3.15, orange otherwise.", text)
        self.assertIn("A wheel tagged abi3 or py3 counts", text)
        self.assertNotIn("wheels badge", text)
        self.assertNotIn("Pyodide", text)
        self.assertIn('<a href="https://wheelgap.github.io/tracker/platforms/windows-arm/">Windows on ARM', text)

    def test_page_with_nothing_waiting(self):
        text = build_top100.page(arm_scan(), None, WINDOWS_ARM)
        self.assertIn("None: all 100 of the top 100 ship a Windows on ARM wheel for Python 3.15.</p>", text)

    def test_build_publishes_it_at_its_own_path(self):
        with tempfile.TemporaryDirectory() as temp:
            site = Path(temp) / "_site"
            coverage = Path(temp) / "coverage.json"
            coverage.write_text(json.dumps(arm_scan()), encoding="utf-8")
            drawn = None
            if FONTS is not None:
                drawn = Path(temp) / "cards"
                with contextlib.redirect_stdout(io.StringIO()):
                    share_cards.write(drawn, build_top100.card(arm_scan(), WINDOWS_ARM), FONTS)
            with contextlib.redirect_stdout(io.StringIO()):
                written = build_top100.build(coverage, site, drawn, WINDOWS_ARM)
            self.assertEqual(written, site / "platforms" / "windows-arm" / "top-100" / "index.html")
            png = site / "platforms" / "windows-arm" / "top-100.png"
            if FONTS is not None:
                self.assertEqual(share_cards.png_size(png.read_bytes()), (1280, 640))
            else:
                self.assertFalse(png.exists())

    def test_share_cards_draws_it(self):
        found = share_cards.cards(*DATA, ROOT / "data" / "python-3.15-projects.json", ROOT / "data" / "coverage.json")
        live = build_top100.card(build_top100.load(ROOT / "data" / "coverage.json"), WINDOWS_ARM)
        self.assertEqual(found["platforms/windows-arm/top-100"], live)
        self.assertRegex(live["headline"], r"^\d+ of the top 100 PyPI packages ship Windows on ARM wheels for Python 3\.15$")


class CommandLineTests(unittest.TestCase):
    def test_python_and_page_pick_the_grid(self):
        self.assertEqual(build_top100.parse(["c.json", "_site"]), (["c.json", "_site"], build_top100.DEFAULT))
        self.assertEqual(
            build_top100.parse(["c.json", "_site", "cards", "--python", "3.14t", "--page", "platforms/free-threaded/top-100"]),
            (["c.json", "_site", "cards"], FREE_THREADED),
        )
        self.assertEqual(
            build_top100.parse(["--page", "platforms/free-threaded/top-100", "c.json", "--python", "3.14t", "_site"]),
            (["c.json", "_site"], FREE_THREADED),
        )

    def test_platform_picks_one(self):
        self.assertEqual(
            build_top100.parse(
                ["c.json", "_site", "--python", "3.15", "--platform", "win-arm64", "--page", "platforms/windows-arm/top-100"]
            ),
            (["c.json", "_site"], WINDOWS_ARM),
        )

    def test_bad_arguments_stop(self):
        for argv in (
            ["c.json"],
            ["c.json", "_site", "cards", "extra"],
            ["c.json", "_site", "--python", "3.14t"],  # --page too, or neither
            ["c.json", "_site", "--python", "3.14t", "--page"],
            ["c.json", "_site", "--python", "3.14t", "--page", "../top-100"],
            ["c.json", "_site", "--python", "3.14t", "--page", "/top-100"],
            ["c.json", "_site", "--python", "3.14t", "--page", "platforms//top-100"],
            ["c.json", "_site", "--platform", "win-arm64"],  # without --python and --page
            ["c.json", "_site", "--python", "3.15", "--page", "x/top-100", "--platform", "pyodide"],
            ["c.json", "_site", "--python", "3.15", "--page", "x/top-100", "--platform", "win-arm"],
            ["c.json", "_site", "--python", "3.15", "--page", "x/top-100", "--platform"],
        ):
            with self.assertRaises(SystemExit, msg=argv):
                build_top100.parse(argv)


class WorkflowTests(unittest.TestCase):
    """The grid is drawn in the read-only cards job (Pillow) and published by the publish job's stdlib step, after
    the share cards are installed, so the page names the grid only if it was drawn from this data."""

    def setUp(self):
        self.scan = (ROOT / ".github/workflows/scan.yml").read_text(encoding="utf-8")
        self.check = (ROOT / ".github/workflows/check.yml").read_text(encoding="utf-8")

    def test_publish_builds_the_top100_page_after_installing_the_cards(self):
        publish = self.scan.split("\n  publish:\n")[1]
        step = publish.split("- name: Assemble the site")[1]
        install = step.index("scripts/share_cards.py install")
        top100 = step.index("scripts/build_top100.py data/coverage.json _site")
        self.assertLess(install, top100)
        self.assertNotIn("PILLOW", publish)  # no third-party code where the deploy token is

    def test_publish_builds_each_other_grid_before_the_page_that_links_it(self):
        step = self.scan.split("\n  publish:\n")[1].split("- name: Assemble the site")[1]
        install = step.index("scripts/share_cards.py install")
        linked_from = {
            "platforms/free-threaded/top-100": "scripts/build_free_threaded.py",
            "platforms/windows-arm/top-100": "scripts/build_windows_arm.py",
        }
        for grid in build_top100.GRIDS[1:]:
            platform = f" --platform {grid.platform}" if grid.platform else ""
            command = (
                f'scripts/build_top100.py data/coverage.json _site "$RUNNER_TEMP/cards" --python {grid.python}'
                f"{platform} --page {grid.page}"
            )
            self.assertEqual(step.count(command), 1, command)
            at = step.index(command)
            self.assertLess(install, at)
            self.assertLess(at, step.index(linked_from[grid.page]))  # which links it only if it's built
            line = step[step.rindex("\n", 0, at) : step.index("\n", at)]
            self.assertTrue(line.strip().startswith("if ! python3 "), line)  # a failure warns, never stops the deploy

    def test_check_workflow_draws_the_grid_with_the_same_pillow(self):
        self.assertIn("pytest@8.4.2 tests/test_share_cards.py tests/test_top100.py", self.check)


if __name__ == "__main__":
    unittest.main()
