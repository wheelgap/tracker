"""Per-project SVG badges for the Python 3.15 page: python-3.15/badge/OWNER/NAME.svg (#317).

    python3 scripts/build_project_badges.py data/python-3.15-projects.json _site

One flat shields-style badge per project, so a README can show whether the project installs from wheels on 3.15 without
a request to shields.io: the same three states the page's rows have. Green "installs" (wheels on 3.15 on every platform
the project was checked on), amber "blocked" (at least one of them needs a source build or fails), grey "not counted"
(wheels-only installs weren't checked on any platform, so there is no result to show). The label names the Python the
file is about, as build_badges.py's labels do, so a badge says what it counts when the file moves to 3.16.

Each SVG links to the project's page (python-3.15/p/OWNER/NAME/), the row it comes from: as an <a> in the file itself,
which a browser follows when the SVG is opened directly, and as the link a README wraps around the image, which is the
form that works in an <img>. Static files written at publish time, like the badges build_badges.py writes, not committed.

The file is read through build_python315_page, so these are the badges of the same file the page is built from and its
check() is what stands between a repo name and the disk: it guarantees each repo is OWNER/NAME (never "." or "..", so a
badge is only ever written inside python-3.15/badge/) and that no project is listed twice. A file that fails it stops
with an error, so the publish step can warn and leave the badges out.
"""

from __future__ import annotations

import sys
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

if __package__:  # imported as scripts.build_project_badges (the tests)
    from . import build_python315_page as page
else:  # run as python3 scripts/build_project_badges.py
    import build_python315_page as page

HEIGHT = 20
# shields.io's flat style: Verdana 11 at y=14, 5px of padding either side of a section's text, a #555 label and white
# text on the colour. The widths are an estimate (CHAR a character), not the font's real advance widths.
FONT_SIZE = 11
CHAR = 6.5
PADDING = 10
LABEL_COLOUR = "#555"
COLOURS = {"installs": "#4c1", "blocked": "#dfb317", "not counted": "#9f9f9f"}
FONT = "Verdana,Geneva,DejaVu Sans,sans-serif"


def state(p: dict) -> str:
    """The project's row in one word, from its py315 (a true, false or null per target, at least one of them counted):
    "blocked" if any platform fails, else "installs" if any platform was checked, else "not counted"."""
    values = list(p["py315"].values())
    if False in values:
        return "blocked"
    return "installs" if True in values else "not counted"


def width(text: str) -> int:
    """The width of a badge section in px: CHAR a character, plus the padding either side."""
    return round(len(text) * CHAR) + PADDING


def svg(message: str, colour: str, link: str, label: str) -> str:
    """A flat badge: the label on #555, the message on colour, both in white, the whole badge a link to `link`, with
    its text repeated in <title> and aria-label for the tools that read a badge as an image."""
    label_width, message_width = width(label), width(message)
    total = label_width + message_width
    text = f"{label}: {message}"
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{total}" height="{HEIGHT}" role="img"'
        f" aria-label={quoteattr(text)}>\n"
        f"  <title>{escape(text)}</title>\n"
        f"  <a href={quoteattr(link)}>\n"
        '    <g shape-rendering="crispEdges">\n'
        f'      <rect width="{total}" height="{HEIGHT}" fill="{LABEL_COLOUR}"/>\n'
        f'      <rect x="{label_width}" width="{message_width}" height="{HEIGHT}" fill="{colour}"/>\n'
        "    </g>\n"
        f'    <g fill="#fff" text-anchor="middle" font-family="{FONT}" font-size="{FONT_SIZE}">\n'
        f'      <text x="{label_width / 2:g}" y="14">{escape(label)}</text>\n'
        f'      <text x="{label_width + message_width / 2:g}" y="14">{escape(message)}</text>\n'
        "    </g>\n"
        "  </a>\n"
        "</svg>\n"
    )


def badge(p: dict, python: str) -> str:
    """The project's badge: its state, on its colour, linking to its page."""
    word = state(p)
    return svg(word, COLOURS[word], page.project_url(p), f"py{python}")


def build(projects_path: Path, site: Path) -> int:
    """Write <site>/python-3.15/badge/OWNER/NAME.svg for every project in the file; returns how many it wrote."""
    data = page.load(projects_path)
    out = site / "python-3.15" / "badge"
    for p in data["projects"]:
        path = out / f"{p['repo']}.svg"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(badge(p, data["python"]), encoding="utf-8")
    return len(data["projects"])


if __name__ == "__main__":
    projects, site = (Path(p) for p in sys.argv[1:3])
    print(f"badges: {build(projects, site)} project badges in {site}")
