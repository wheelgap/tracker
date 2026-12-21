"""Answer a "Check my project" issue (tracker#370): run wheelgap on what it gives and write the reply.

    python3 scripts/check_request.py gate EVENT.json GATE.json         # with the read-only token
    python3 scripts/check_request.py check EVENT.json GATE.json OUT.json  # with no token at all
    python3 scripts/check_request.py reply OUT.json                    # with issues: write

    python3 scripts/check_request.py recheck-list LIST.json            # weekly, with the read-only token
    python3 scripts/check_request.py recheck-run LIST.json OUT.json    # weekly, with no token
    python3 scripts/check_request.py recheck-post OUT.json             # weekly, with issues: write

Standard library only. The issue comes from anyone, so everything in it is untrusted data:

- `gate` (the only step with a token, read-only) works out whether the person is internal (owner, member,
  collaborator, or the author of a merged pull request in a wheelgap organization repository) and whether they
  already had a request answered in the last 24 hours. For an edit, it also gets the bot's last answer. It reads
  nothing from the issue's text.
- `check` parses the form, checks each field against a strict pattern, and runs wheelgap on one of a public
  GitHub repository (`gh:OWNER/NAME[@REF]`, which reads only its dependency files through GitHub's API), pasted
  requirements (only `name[extras] specifier ; marker` lines, rebuilt from those alone) or a pasted install log
  (`--from-log`). Nothing from the project is installed or run, wheelgap never runs as a shell command line (its
  arguments are a list), and the step has no token for anything to read. It writes OUT.json: the comment and labels.
- `reply` reads OUT.json and posts it, or updates the bot's answer, on the event's issue only.

One answered request per person a day: an answer posted on any of their requests in the last 24 hours counts,
whether that issue was opened or reopened. An edit doesn't count the same request's earlier answer against it.
Errors don't count against the per-person limit. Internal requests are exempt from that limit.
On any one request, at most three edits can start wheelgap in a rolling 24 hours.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

REPO = "wheelgap/tracker"
LABEL = "check-request"
INTERNAL = "internal"
MARKER = "<!-- wheelgap-check-request v1 -->"
# The second line of a reply: what kind it is. Only an answer counts toward the day's limit.
ANSWERED, FAILED, LIMITED = "<!-- answered -->", "<!-- error -->", "<!-- limit -->"
REPLIES = tuple(MARKER + "\n" + kind for kind in (ANSWERED, FAILED, LIMITED))
MAX_EDITS = 3
EDIT_NOTICE = ("\n\nThis request has used its three edit checks in 24 hours. The result above is unchanged. "
               "Edit it again tomorrow to check the new inputs.")
UPDATE = "<!-- update -->"  # the weekly re-check's short "what changed" comment
STATE_RE = re.compile(r"^<!-- state:([A-Za-z0-9+/=]{1,30000}) -->$", re.MULTILINE)
MAX_STATE = 20_000  # characters of the state line; an answer with more gaps than fit isn't re-checked
# Requests re-checked in one weekly run, least recently tried first. gh: requests read GitHub's API without a token
# (60 calls an hour per runner address), so a run stays small.
MAX_RECHECKS = 12
RECHECK_DEADLINE = 60 * 60  # seconds: no new wheelgap run starts after this, so the job ends and posts in time
BOT = "github-actions[bot]"
# The wheelgap the board runs: main at a commit, since gh: and slow-install --from-log came after 0.19.0. Bump it
# to a release (`wheelgap==X`) once one has both.
WHEELGAP_COMMIT = "5db5a30ca92ef72a90fbef58d427e63a3d10914b"
WHEELGAP_FROM = f"git+https://github.com/wheelgap/wheelgap@{WHEELGAP_COMMIT}"
# What a reader can paste to run the same check themselves.
RUN_YOURSELF = "uvx --from git+https://github.com/wheelgap/wheelgap wheelgap"
ACTION_REF = "wheelgap/wheelgap@v0.19.0"
DEFAULT_PYTHON = "3.15"
MAX_PYTHONS = 3
DEFAULT_TARGETS = ("linux-x86_64", "linux-aarch64", "musl-x86_64", "win-amd64")
MAX_TARGETS = 8
MAX_PASTE = 60_000  # characters; an issue body holds 65,536
MAX_BODY = 50_000  # wheelgap's answer in a comment; the rest stays well under GitHub's 65,536
TIMEOUT = 300  # seconds for one wheelgap run

# The form's field labels, as .github/ISSUE_TEMPLATE/check-my-project.yml has them.
FIELDS = {
    "GitHub repository": "repo",
    "Or paste requirements": "requirements",
    "Or paste an install log": "log",
    "Python": "python",
    "Platforms": "targets",
    "What are you blocked on?": "blocked",
}
NO_RESPONSE = "_No response_"

REPO_RE = re.compile(r"([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/([A-Za-z0-9_.-]{1,100})(?:@([A-Za-z0-9_./-]{1,100}))?")
GITHUB_URL_RE = re.compile(
    r"https?://github\.com/([A-Za-z0-9-]{1,39})/([A-Za-z0-9_.-]{1,100}?)(?:\.git)?(?:/tree/([A-Za-z0-9_./-]{1,100}))?/?"
)
PYTHON_RE = re.compile(r"3\.\d{1,2}t?")
TARGET_RE = re.compile(r"[a-z0-9_]+(?:[-/][a-z0-9_]+){0,3}")
MENTION_RE = re.compile(r"@(?=[A-Za-z0-9])")
# owner/repo#123, which would put a "mentioned this" line on another project's issue.
XREF_RE = re.compile(r"([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)#(?=\d)")
# A link to a GitHub issue or pull request (wheelgap's --fix names the upstream issue asking for a wheel), bare or as
# a Markdown link: posted as it is, it puts a "mentioned this" line on that issue every time.
ISSUE_URL = r"https?://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/(?:issues|pull|discussions)/\d+[A-Za-z0-9#/_.=-]*"
ISSUE_LINK_RE = re.compile(rf"\[[^\]\n]{{0,300}}\]\(({ISSUE_URL})\)|({ISSUE_URL})")
ZWSP = chr(0x200B)
# One requirement line the board reads: a name, optional extras, an optional version specifier, an optional marker.
# Anything else (options such as -r or --index-url, URLs, paths) is refused, and the file wheelgap reads is rebuilt
# from the accepted lines alone.
REQUIREMENT_RE = re.compile(
    r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,200}[A-Za-z0-9])?"
    r"(?:\[[A-Za-z0-9._, -]{0,200}\])?"
    r"(?:\s*(?:===|==|!=|~=|<=|>=|<|>)\s*[A-Za-z0-9.*+!_-]{1,100}"
    r"(?:\s*,\s*(?:===|==|!=|~=|<=|>=|<|>)\s*[A-Za-z0-9.*+!_-]{1,100}){0,10})?"
    r"(?:\s*;\s*[A-Za-z0-9_.'\" <>=!~(),-]{1,300})?"
)
# pip-compile's hash options, which are fine: taken out before the check.
HASH_RE = re.compile(r"\s*--hash[= ]sha(?:256|384|512):[0-9a-f]+")
# Characters that str.splitlines() (and so wheelgap) treats as line breaks, or that hide what a line says.
HIDDEN_RE = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u2028\u2029\ufeff]")


class RequestError(Exception):
    """Something in the form that can't be checked; the message goes in the reply as it is."""


def parse_form(body: str) -> dict[str, str]:
    """The form's fields from an issue body GitHub rendered from the form: `### Label`, a blank line, the value.

    A heading counts only outside a fenced block, so a pasted log can't add a field. Empty fields
    (`_No response_`) are left out, and a textarea rendered as a code block loses its fence."""
    fields: dict[str, list[str]] = {}
    current: str | None = None
    fence: str | None = None
    for line in (body or "").replace("\r\n", "\n").split("\n"):
        stripped = line.strip()
        if fence is None and line.startswith("### ") and line[4:].strip() in FIELDS:
            current = FIELDS[line[4:].strip()]
            fields[current] = []
            continue
        if stripped.startswith("```") or stripped.startswith("~~~"):
            mark = stripped[:3]
            if fence is None:
                fence = mark
            elif mark == fence and stripped.strip("`~") == "":
                fence = None
        if current is not None:
            fields[current].append(line)
    out = {}
    for key, lines in fields.items():
        text = "\n".join(lines).strip("\n")
        text = _unfence(text).strip()
        if text and text != NO_RESPONSE:
            out[key] = text
    return out


def _unfence(text: str) -> str:
    lines = text.split("\n")
    if len(lines) >= 2 and lines[0].strip().startswith("```") and lines[-1].strip() == "```":
        return "\n".join(lines[1:-1])
    return text


def parse_repo(text: str) -> str:
    """`OWNER/NAME` or `OWNER/NAME@REF` (or a github.com URL to one) as wheelgap's `gh:` input."""
    text = text.strip().strip("`").strip()
    m = GITHUB_URL_RE.fullmatch(text)
    if m:
        owner, name, ref = m.groups()
    else:
        m = REPO_RE.fullmatch(text.removeprefix("gh:"))
        if not m:
            raise RequestError(
                "The repository should be `OWNER/NAME`, `OWNER/NAME@REF` or a github.com link to one."
            )
        owner, name, ref = m.groups()
    if name in (".", "..") or (ref and (".." in ref.split("/") or ref.startswith("-"))):
        raise RequestError("The repository should be `OWNER/NAME`, `OWNER/NAME@REF` or a github.com link to one.")
    return f"{owner}/{name}" + (f"@{ref}" if ref else "")


def parse_python(text: str | None) -> str:
    """One version, or a comma-separated list of up to MAX_PYTHONS, as the comma-joined string `-p` takes."""
    versions = [v.strip().strip("`") for v in (text or DEFAULT_PYTHON).split(",")]
    versions = list(dict.fromkeys(versions))
    if len(versions) > MAX_PYTHONS or not all(PYTHON_RE.fullmatch(v) for v in versions):
        raise RequestError(
            f"Python should be a version like `3.15` or `3.14t`, or a comma-separated list of up to "
            f"{MAX_PYTHONS} of them, like `3.14, 3.15`."
        )
    return ",".join(versions)


def parse_targets(text: str | None) -> list[str]:
    if not text:
        return list(DEFAULT_TARGETS)
    names = [t for t in re.split(r"[\s,]+", text.strip().strip("`")) if t]
    if not names:
        return list(DEFAULT_TARGETS)
    if len(names) > MAX_TARGETS:
        raise RequestError(f"Give at most {MAX_TARGETS} platforms.")
    for name in names:
        if not TARGET_RE.fullmatch(name):
            raise RequestError(
                "Platforms should be names like `linux-x86_64, win-amd64` (`wheelgap --list-targets` lists them)."
            )
    return list(dict.fromkeys(names))


def check_requirements(text: str) -> str:
    """The pasted requirements, rebuilt from their requirement lines alone. RequestError for anything else."""
    if len(text) > MAX_PASTE:
        raise RequestError(f"The pasted requirements are longer than {MAX_PASTE:,} characters.")
    if HIDDEN_RE.search(text):
        raise RequestError("The pasted requirements have control characters in them. Paste plain `name==version` "
                           "lines.")
    kept = []
    for raw in text.split("\n"):
        line = HASH_RE.sub("", raw.split("#", 1)[0]).strip().rstrip("\\").strip()
        if not line or line in ("-e .", "-e ./", "."):  # the project itself, as `uv export` lists it
            continue
        if not REQUIREMENT_RE.fullmatch(line):
            raise RequestError(
                "The board reads only requirement lines like `name==version` (extras, version ranges, markers and "
                "pip-compile's hashes are fine). Options such as `-r` or `--index-url`, URLs and paths aren't read: "
                "give the repository instead."
            )
        kept.append(line)
    if not kept:
        raise RequestError("The pasted requirements have no requirement lines.")
    return "\n".join(kept) + "\n"


def plan(fields: dict[str, str]) -> dict:
    """What to run: {"kind": "repo"|"requirements"|"log", "value", "python", "targets"}. RequestError if unusable."""
    given = [k for k in ("repo", "requirements", "log") if fields.get(k)]
    if not given:
        raise RequestError("Give a GitHub repository, or paste requirements or an install log.")
    if len(given) > 1:
        raise RequestError("Give just one of: a repository, pasted requirements, or an install log.")
    kind = given[0]
    value = fields[kind]
    if kind == "repo":
        value = parse_repo(value)
    elif kind == "requirements":
        value = check_requirements(value)
    elif len(value) > MAX_PASTE:
        raise RequestError(f"The pasted log is longer than {MAX_PASTE:,} characters. Paste the part from the install.")
    return {"kind": kind, "value": value, "python": parse_python(fields.get("python")),
            "targets": parse_targets(fields.get("targets"))}


def wheelgap_args(p: dict, path: Path | None) -> list[str]:
    """wheelgap's arguments (after the program) for a plan; `path` is where a pasted file was written."""
    common = ["-p", p["python"], "-t", ",".join(p["targets"]), "--markdown", "--fix"]
    if p["kind"] == "repo":
        return ["gh:" + p["value"], *common]
    if p["kind"] == "requirements":
        return [str(path), *common]
    return ["--from-log", str(path), *common]


def run_wheelgap(p: dict, wheelgap: list[str]) -> tuple[int, str, str]:
    """Run wheelgap for a plan; (exit code, stdout, stderr). wheelgap is the command, e.g. ["uvx", "--from", ...]."""
    with tempfile.TemporaryDirectory() as tmp:
        path = None
        if p["kind"] in ("requirements", "log"):
            path = Path(tmp) / ("requirements.txt" if p["kind"] == "requirements" else "install.log")
            path.write_text(p["value"], encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG", "UV_CACHE_DIR", "TMPDIR")}
        if "GH_TOKEN" in os.environ or "GITHUB_TOKEN" in os.environ:
            raise SystemExit("check must run without a token")
        env["NO_COLOR"] = "1"
        try:
            r = subprocess.run(
                [*wheelgap, *wheelgap_args(p, path)], capture_output=True, text=True, timeout=TIMEOUT, env=env,
                cwd=tmp, check=False,
            )
        except subprocess.TimeoutExpired:
            return 124, "", f"wheelgap: error: the check took longer than {TIMEOUT // 60} minutes"
        out = r.stdout.replace(tmp + os.sep, "")
        err = r.stderr.replace(tmp + os.sep, "")
        return r.returncode, out, err


def quiet_mentions(text: str) -> str:
    """No @mention pings anyone: a zero-width space after each @ that starts a name, outside code (where GitHub
    doesn't link mentions, and a command must still copy as it is)."""
    out = []
    fence = None
    for line in text.split("\n"):
        stripped = line.strip()
        if fence is None and stripped.startswith(("```", "~~~")):
            fence = stripped[:4] if stripped.startswith("````") else stripped[:3]
            out.append(line)
            continue
        if fence is not None:
            if stripped == fence:
                fence = None
            out.append(line)
            continue
        pieces = line.split("`")
        out.append("`".join(_quiet(x) if i % 2 == 0 else x for i, x in enumerate(pieces)))
    return "\n".join(out)


def _quiet(text: str) -> str:
    """Outside code: issue links into code spans (no "mentioned this" upstream), then mentions and owner/repo#N."""
    parts = ISSUE_LINK_RE.split(text)
    out = []
    # split() gives: text, link-url-or-None, bare-url-or-None, text, ...
    for i in range(0, len(parts), 3):
        piece = parts[i]
        out.append(XREF_RE.sub(lambda m: m.group(1) + "#" + ZWSP, MENTION_RE.sub("@" + ZWSP, piece)))
        if i + 1 < len(parts):
            out.append("`" + (parts[i + 1] or parts[i + 2]) + "`")
    return "".join(out)


def _cut(body: str, limit: int) -> str:
    """At most `limit` characters of Markdown, cut at a line, with any code block or <details> it leaves open
    closed, so the rest of the comment still renders."""
    if len(body) <= limit:
        return body
    body = body[:limit].rsplit("\n", 1)[0]
    if sum(1 for line in body.split("\n") if re.fullmatch(r"\s*```[A-Za-z0-9_-]*\s*", line)) % 2:
        body += "\n```"
    body += "\n</details>" * max(0, body.count("<details") - body.count("</details>"))
    return body + "\n\n(cut short: the full answer is too long for a comment)"


def _code(text: str) -> str:
    fence = "````" if "```" in text else "```"
    return f"{fence}text\n{text}\n{fence}"


def wheelgap_notes(err: str) -> str:
    """wheelgap's notes and warnings from stderr as a Markdown list (which commit it read, packages that publish no
    wheel at all, ...), at most 20 and 4,000 characters."""
    items = []
    for line in err.split("\n"):
        for prefix in ("wheelgap: note: ", "wheelgap: warning: "):
            # A note that suggests a flag or another wheelgap command is advice the reader can't pass to the board.
            if line.startswith(prefix) and " --" not in line and "`wheelgap " not in line:
                items.append("- " + line[len(prefix):].strip()[:600])
    text = "\n".join(items[:20])
    return text[:4000]


def describe(p: dict) -> str:
    what = {"repo": f"`{p['value']}`", "requirements": "the pasted requirements", "log": "the pasted install log"}
    return f"{what[p['kind']]} on Python {p['python'].replace(',', ', ')} for {', '.join(p['targets'])}"


def checked_source(markdown: str) -> str | None:
    """The file wheelgap checked, from its --markdown header line (`wheelgap X · \\`uv.lock\\` · N packages`)."""
    m = re.search(r"^wheelgap \S+ · `([^`\n]{1,200})` ·", markdown, re.MULTILINE)
    return m.group(1) if m else None


def run_yourself(p: dict) -> str:
    targets = ",".join(p["targets"])
    if p["kind"] == "repo":
        return f"{RUN_YOURSELF} gh:{p['value']} -p {p['python']} -t {targets} --fix"
    if p["kind"] == "requirements":
        return f"{RUN_YOURSELF} requirements.txt -p {p['python']} -t {targets} --fix"
    return f"pip install -r requirements.txt 2>&1 | {RUN_YOURSELF} --from-log - -p {p['python']} -t {targets} --fix"


def action_snippet(p: dict, source: str | None) -> str | None:
    """A CI step that fails when a dependency would build from source, for a repository's checked file."""
    if p["kind"] != "repo" or not source or (source.endswith((".lock", "pylock.toml")) and source != "uv.lock"):
        return None
    return (
        "```yaml\n"
        f"- uses: {ACTION_REF}\n"
        "  with:\n"
        f"    args: {source} -p {p['python']} -t {','.join(p['targets'])}\n"
        "```"
    )


def table_gaps(markdown: str, unknown: set | None = None, sizes: list | None = None) -> dict[str, dict]:
    """The gaps in wheelgap's --markdown table: {name: {"version", "targets": [targets with no wheel]}}. Cells
    wheelgap couldn't look up (`? unknown`) aren't gaps; pass a set as `unknown` to get them as (name, target), and
    a list as `sizes` to get each row's cell count appended."""
    lines = markdown.split("\n")
    gaps: dict[str, dict] = {}
    for i, line in enumerate(lines):
        if line.startswith("| package | version | ") and line.endswith(" |"):
            targets = [_unescape(t) for t in line[len("| package | version | "):-2].split(" | ")]
            break
    else:
        return gaps
    for line in lines[i + 2:]:
        if not line.startswith("| "):
            break
        cells = line[2:-2].split(" | ") if line.endswith(" |") else []
        if len(cells) != 2 + len(targets):
            continue
        name = _unescape(re.sub(r"^\[(.*)\]\([^)]*\)$", r"\1", cells[0]).split(" (via ", 1)[0]).strip()[:200]
        if not name:
            continue
        if sizes is not None:
            sizes.append(len(targets))
        if unknown is not None:
            unknown.update((name, t) for t, cell in zip(targets, cells[2:]) if "unknown" in cell)
        missing = [t for t, cell in zip(targets, cells[2:]) if "source" in cell or "missing" in cell]
        if missing:
            # A lockfile can list one package more than once (torch, torch+cpu, torch+cu128): one entry for them.
            version = _unescape(cells[1])[:100]
            g = gaps.setdefault(name, {"version": version, "targets": []})
            if version not in g["version"].split(", "):
                g["version"] = (g["version"] + ", " + version)[:300]
            g["targets"] = [t for t in targets if t in g["targets"] or t in missing]
    return gaps


def _unescape(text: str) -> str:
    """Undo wheelgap's Markdown escapes; a backtick becomes a quote, so a name can't break a code span."""
    return re.sub(r"\\(.)", r"\1", text).replace("`", "'")


def checked_count(markdown: str) -> int | None:
    """How many packages the answer checked, from its header line: wheelgap X · `uv.lock` · 95 packages."""
    m = re.search(r"^wheelgap \S+ · .* · (\d+) packages? ·", markdown, re.MULTILINE)
    return int(m.group(1)) if m else None


def make_state(request: str, checked: str, gaps: dict) -> dict:
    """Compact: the targets once, and each package's gap targets by index (versions aren't needed to compare)."""
    targets = list(dict.fromkeys(t for g in gaps.values() for t in g.get("targets", [])))
    return {"body": body_hash(request), "checked": checked, "t": targets,
            "g": {n: [targets.index(t) for t in g.get("targets", [])] for n, g in gaps.items()}}


def state_gaps(state: dict) -> dict[str, dict]:
    targets = state.get("t") or []
    out = {}
    for name, idx in (state.get("g") or {}).items():
        if isinstance(idx, list):
            out[str(name)] = {"version": "", "targets": [targets[i] for i in idx
                                                         if isinstance(i, int) and 0 <= i < len(targets)]}
    return out


def body_hash(body: str) -> str:
    """Only the fields wheelgap reads. Changing the description of the problem doesn't change the check."""
    fields = parse_form(body)
    fields.pop("blocked", None)
    return hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()


def _old_body_hash(body: str) -> str:
    """Answers posted before the board handled edits hashed the entire issue body."""
    return hashlib.sha256((body or "").replace("\r\n", "\n").strip().encode()).hexdigest()


def _matches(state: dict, body: str) -> bool:
    return state.get("body") == body_hash(body) or state.get("body") == _old_body_hash(body)


def encode_state(state: dict) -> str:
    """The state as an HTML comment, base64 so nothing in a package name can end the comment early."""
    data = base64.b64encode(json.dumps(state, sort_keys=True, separators=(",", ":")).encode()).decode()
    return f"<!-- state:{data} -->"


def _answer_state(comment: str) -> dict | None:
    m = STATE_RE.search((comment or "").replace("\r\n", "\n"))
    if not m:
        return None
    try:
        state = json.loads(base64.b64decode(m.group(1), validate=True))
    except (ValueError, TypeError):
        return None
    return state if isinstance(state, dict) else None


def decode_state(comment: str) -> dict | None:
    """Only answers whose gaps fit in the comment can join the weekly queue."""
    state = _answer_state(comment)
    if state and isinstance(state.get("g"), dict) and isinstance(state.get("t"), list):
        return state
    return None


def change_note(old: dict, new: dict, since: str) -> str | None:
    """A short comment on what changed between two checks' gaps, or None when nothing did."""
    def pairs(gaps: dict) -> set[tuple[str, str]]:
        return {(n, t) for n, g in gaps.items() if isinstance(g, dict) for t in g.get("targets", [])}
    before, after = pairs(old), pairs(new)
    if before == after:
        return None
    order = {t: i for i, t in enumerate(dict.fromkeys(
        t for gaps in (new, old) for g in gaps.values() if isinstance(g, dict) for t in g.get("targets", [])))}
    lines = []
    closed = sorted(before - after, key=lambda nt: (nt[0], order.get(nt[1], 0)))
    opened = sorted(after - before, key=lambda nt: (nt[0], order.get(nt[1], 0)))
    for name in sorted({n for n, _ in closed}):
        where = ", ".join(t for n, t in closed if n == name)
        version = (new.get(name) or old.get(name) or {}).get("version", "")
        if name in new:
            lines.append(f"- `{name}` {version} now has a wheel for {where}")
        else:
            lines.append(f"- `{name}`: no gap now on {where}")
    for name in sorted({n for n, _ in opened}):
        where = ", ".join(t for n, t in opened if n == name)
        lines.append(f"- `{name}` {new[name].get('version', '')} has no wheel for {where}")
    left = len({n for n, _ in after})
    head = f"Since the check on {since}:"
    tail = ("No gaps left." if not after
            else f"{left} package{'s' if left != 1 else ''} with gaps now (the answer above is updated).")
    return quiet_mentions("\n\n".join([MARKER + "\n" + UPDATE, head, "\n".join(lines[:40]), tail]))


FOOTER = (
    "<sub>wheelgap read only dependency files and pasted text: nothing from the project was installed or run. "
    "It's an unofficial tool, not part of pip, uv or PyPI. If something here looks wrong, reply on this issue.</sub>"
)


def reply_for_result(p: dict, code: int, out: str, err: str, request: str | None = None,
                     today: str | None = None, gaps: dict | None = None, edited: str | None = None,
                     edits: list[str] | None = None) -> str:
    """An answer stores the input hash and, after a request edit, the time it was answered for the daily limit.
    If the gaps fit, it also stores them and promises weekly re-checks."""
    if code in (0, 1) and out.strip():
        today = today or dt.date.today().isoformat()
        head = MARKER + "\n" + ANSWERED
        state_line = ""
        recheck = False
        if request is not None:
            state = make_state(request, today, table_gaps(out) if gaps is None else gaps)
            if edited:
                state["edited"] = edited
            if edits:
                state["edits"] = edits
            state_line = encode_state(state)
            recheck = len(state_line) <= MAX_STATE
            if not recheck:
                # Keep the input hash and the limit's clock even when the gaps won't fit.
                state_line = encode_state({k: v for k, v in state.items() if k not in ("g", "t")})
        parts = [head + ("\n" + state_line if state_line else "")]
        body = _cut(quiet_mentions(out.strip()), MAX_BODY - len(state_line))  # quieted first: it adds characters
        parts.append(f"On {today} I checked {describe(p)}.")
        parts.append(body)
        notes = wheelgap_notes(err)
        if notes:
            parts.append("<details><summary>wheelgap's notes</summary>\n\n" + notes + "\n\n</details>")
        snippet = action_snippet(p, checked_source(out)) if code == 1 else None
        if snippet:
            parts.append("To catch the next one before it reaches an install, this CI step fails when a dependency "
                         "would build from source:\n\n" + snippet)
        parts.append(f"To run the same check yourself:\n\n```\n{run_yourself(p)}\n```")
        if recheck:
            parts.append("I re-check open requests every Monday: this answer is kept up to date, and I comment here "
                         "when a gap closes or a new one opens. Editing the request's inputs runs the check again "
                         "and updates this answer up to three times in 24 hours. Close the issue to stop.")
    else:
        parts = [MARKER + "\n" + FAILED]
        lines = [line for line in err.strip().split("\n") if line.startswith("wheelgap: error")] or \
            err.strip().split("\n")[-5:]
        message = "\n".join(lines)[-3000:] or f"wheelgap stopped with exit code {code} and no message."
        parts.append(f"I couldn't check {describe(p)}. wheelgap said:")
        parts.append(_code(message))
        if p["kind"] == "log":
            parts.append("It reads the install's own lines: pip's or uv's output from the `pip install` or "
                         "`uv sync` step, including where it built packages and the line saying it finished. A log "
                         "longer than an issue allows can be cut down to that step.")
        parts.append("Edit the request to correct its inputs. A request that ends in an error doesn't count toward "
                     "the per-person limit. This run still counts toward the three edit checks if you edited the request. "
                     "If it looks like a wheelgap bug, reply here.")
    parts.append(FOOTER)
    return quiet_mentions("\n\n".join(parts))


def reply_for_error(message: str) -> str:
    return quiet_mentions("\n\n".join([MARKER + "\n" + FAILED, f"I couldn't run this check: {message}",
                                       "Edit the request to fix that and it runs again.", FOOTER]))


def reply_for_limit(edit: bool = False) -> str:
    retry = "Edit it again tomorrow." if edit else "Close and reopen this issue tomorrow and it runs then."
    return "\n\n".join([
        MARKER + "\n" + LIMITED,
        "There's a limit of one answered check request per person a day, and one of yours was answered in the last "
        "24 hours. " + retry,
        FOOTER,
    ])


# GitHub API, with the job's token. Only read calls in `check`.


def _api(path: str, token: str, method: str = "GET", data: dict | None = None) -> dict:
    req = urllib.request.Request(
        "https://api.github.com/" + path,
        method=method,
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                 "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "wheelgap-tracker-check-request"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def _iso(t: dt.datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def answered_since(login: str, since: dt.datetime, token: str, exclude: int | None = None) -> int:
    """How many of this person's requests the board answered after `since`. Lists their issues (not search, whose
    index lags) and counts the bot's answers on each, so a reopened issue's earlier answer counts too."""
    q = urllib.parse.urlencode({"creator": login, "labels": LABEL, "state": "all", "since": _iso(since),
                                "per_page": 100})
    count = 0
    for issue in _api(f"repos/{REPO}/issues?{q}", token):
        if int(issue["number"]) == exclude:
            continue
        cq = urllib.parse.urlencode({"since": _iso(since), "per_page": 100})
        for c in _api(f"repos/{REPO}/issues/{int(issue['number'])}/comments?{cq}", token):
            body = c.get("body") or ""
            # A later error must neither erase nor extend the last successful answer's clock.
            if ((c.get("user") or {}).get("login") == BOT and body.startswith(REPLIES)
                    and _last_success(c) >= _iso(since)):
                count += 1
    return count


def _last_success(comment: dict) -> str:
    body = comment.get("body") or ""
    created = comment.get("created_at") if body.startswith(MARKER + "\n" + ANSWERED) else ""
    return max(created or "", (_answer_state(body) or {}).get("edited") or "")


# The wheelgap organization's repositories, for "has a merged pull request".
ORG_REPOS = ("wheelgap/wheelgap", "wheelgap/tracker", "wheelgap/wheels")


def is_internal(login: str, association: str, token: str) -> bool:
    """An owner, member or collaborator, or the author of a merged pull request in the organization. The pull
    requests are listed per repository: the job's token sees neither a private org membership (so the association
    can say NONE for a member) nor, through search, pull requests outside this repository."""
    if association in ("OWNER", "MEMBER", "COLLABORATOR"):
        return True
    q = urllib.parse.urlencode({"creator": login, "state": "closed", "per_page": 100})
    for repo in ORG_REPOS:
        try:  # one repo failing (a timeout, a 5xx) doesn't skip the others
            items = _api(f"repos/{repo}/issues?{q}", token)
        except (OSError, ValueError) as e:
            print(f"check_request: gate: {repo}: {e}", file=sys.stderr)
            continue
        if any((item.get("pull_request") or {}).get("merged_at") for item in items):
            return True
    return False


def _bot_answer(number: int, token: str) -> dict | None:
    """The last editable bot reply, including errors and limits but never weekly notes."""
    answer = None
    for page in range(1, 4):
        batch = _api(f"repos/{REPO}/issues/{number}/comments?per_page=100&page={page}", token)
        for c in batch:
            if ((c.get("user") or {}).get("login") == BOT
                    and (c.get("body") or "").startswith(REPLIES)):
                answer = c
        if len(batch) < 100:
            break
    return answer


def gate(event_path: str, gate_path: str, now: dt.datetime | None = None) -> int:
    """Write the day's limit and, for edits, the answer to update. Don't risk a second answer if lookup fails."""
    event = json.loads(Path(event_path).read_text(encoding="utf-8"))
    issue = event["issue"]
    edit = int(issue["number"]) if event.get("action") == "edited" else None
    login = issue["user"]["login"]
    token = os.environ["GH_TOKEN"]
    now = now or dt.datetime.now(dt.timezone.utc)
    internal = limited = False
    try:
        internal = is_internal(login, issue.get("author_association", ""), token)
    except (OSError, ValueError, KeyError) as e:  # urllib's errors are OSErrors
        print(f"check_request: gate: internal: {e}", file=sys.stderr)
    if not internal:
        try:
            limited = answered_since(login, now - dt.timedelta(hours=24), token, exclude=edit) > 0
        except (OSError, ValueError, KeyError) as e:
            print(f"check_request: gate: limit: {e}", file=sys.stderr)
    print(f"check_request: gate: {login} ({issue.get('author_association')}): internal={internal} limited={limited}",
          file=sys.stderr)
    result = {"internal": internal, "limited": limited}
    if edit is not None:
        try:
            answer = _bot_answer(edit, token)
        except (OSError, ValueError, KeyError):
            print(f"check_request: gate: #{edit}: reply lookup failed, edit not checked. Retry the job.",
                  file=sys.stderr)
            raise
        result["now"] = _iso(now)
        if answer:
            result["answer"] = {"id": answer["id"], "body": answer["body"], "edited": _last_success(answer)}
            since = _iso(now - dt.timedelta(hours=24))
            state = _answer_state(answer["body"]) or {}
            result["edits"] = [t for t in state.get("edits", []) if t > since][-MAX_EDITS:]
    Path(gate_path).write_text(json.dumps(result), encoding="utf-8")
    return 0


def _comment(event: dict, g: dict, wheelgap: list[str] | None) -> str | None:
    body = event["issue"].get("body") or ""
    edit = event.get("action") == "edited"
    edits = list(g.get("edits", []))
    if edit:
        old = g.get("answer", {}).get("body", "")
        state = _answer_state(old)
        previous = event.get("changes", {}).get("body", {}).get("from")
        if state and _matches(state, body):
            return None
        if previous is not None and body_hash(previous) == body_hash(body):
            # A free-text edit on a pre-edit answer: migrate only its hash so Monday still finds it.
            if state and state.get("body") == _old_body_hash(previous):
                state["body"] = body_hash(body)
                return STATE_RE.sub(lambda m: encode_state(state), old.replace("\r\n", "\n"), count=1)
            # A previous edit can still be pending. If there's a saved hash, trust it over the event's diff.
            if not state or not state.get("body"):
                return None
        if len(edits) >= MAX_EDITS:
            return None if old.endswith(EDIT_NOTICE) else old + EDIT_NOTICE
    if g.get("limited") is True:
        comment = reply_for_limit(edit)
    else:
        try:
            p = plan(parse_form(body))
        except RequestError as e:
            comment = reply_for_error(str(e))
        else:
            if edit:
                edits.append(g["now"])
            code, out, err = run_wheelgap(p, wheelgap or ["uvx", "--quiet", "--from", WHEELGAP_FROM, "wheelgap"])
            comment = reply_for_result(p, code, out, err, request=body, edited=g.get("now"), edits=edits)
    if edit and not comment.startswith(MARKER + "\n" + ANSWERED):
        # Keep both clocks when replacing a successful answer with an error or limit.
        clocks = {"edited": g.get("answer", {}).get("edited", ""), "edits": edits}
        comment = comment.replace("\n\n", "\n" + encode_state(clocks) + "\n\n", 1)
    return comment


def check(event_path: str, gate_path: str, out_path: str, wheelgap: list[str] | None = None) -> int:
    event = json.loads(Path(event_path).read_text(encoding="utf-8"))
    g = json.loads(Path(gate_path).read_text(encoding="utf-8")) if gate_path else {}
    labels = [INTERNAL] if g.get("internal") is True else []
    comment = _comment(event, g, wheelgap)
    data = {"issue": event["issue"]["number"], "comment": comment, "labels": labels}
    if g.get("answer") and comment:
        data["comment_id"] = g["answer"]["id"]
        data["input_hash"] = body_hash(event["issue"].get("body") or "")
    Path(out_path).write_text(json.dumps(data), encoding="utf-8")
    return 0


def _open_answer(number: int, comment_id: int, token: str, comment: str, *, input_hash: str | None = None) -> str | None:
    """Before a PATCH, verify the bot's answer and don't overwrite a more recent edit with a stale result."""
    old = _api(f"repos/{REPO}/issues/comments/{comment_id}", token)
    issue = _api(f"repos/{REPO}/issues/{number}", token)
    old_body = (old.get("body") or "").replace("\r\n", "\n")
    state = _answer_state(comment)
    expected = (state or {}).get("body") if not comment.endswith(EDIT_NOTICE) else None
    live_hash = body_hash(issue.get("body") or "")
    if ((old.get("user") or {}).get("login") != BOT
            or not old_body.startswith(REPLIES if input_hash else MARKER + "\n" + ANSWERED)
            or not str(old.get("issue_url", "")).endswith(f"/repos/{REPO}/issues/{number}")
            or issue.get("state") != "open"
            or LABEL not in [label.get("name") for label in issue.get("labels", [])]
            or (expected and expected != live_hash)
            or (input_hash and input_hash != live_hash)
            or (comment.endswith(EDIT_NOTICE) and comment != old_body + EDIT_NOTICE)):
        print(f"check_request: #{number}: not an open request's current answer", file=sys.stderr)
        return None
    return old_body


def reply(out_path: str) -> int:
    data = json.loads(Path(out_path).read_text(encoding="utf-8"))
    number = int(data["issue"])
    if number != int(os.environ["ISSUE_NUMBER"]):
        raise SystemExit("refusing a reply for another issue")
    if data["comment"] is None:
        return 0
    comment = str(data["comment"])
    if not comment.startswith(MARKER):
        raise SystemExit("refusing a comment without the board's marker")
    token = os.environ["GH_TOKEN"]
    if len(comment) > 65_000:
        raise SystemExit("refusing a comment longer than GitHub allows")
    if "comment_id" in data:
        comment_id = int(data["comment_id"])
        if not comment.startswith(REPLIES) or not _open_answer(
                number, comment_id, token, comment, input_hash=data.get("input_hash")):
            return 0
        _api(f"repos/{REPO}/issues/comments/{comment_id}", token, "PATCH", {"body": comment})
    else:
        _api(f"repos/{REPO}/issues/{number}/comments", token, "POST", {"body": comment})
    labels = [label for label in data.get("labels", []) if label == INTERNAL]
    if labels:
        _api(f"repos/{REPO}/issues/{number}/labels", token, "POST", {"labels": labels})
    return 0


# The weekly re-check, in three steps like the first answer: `recheck-list` (read-only token) finds the open
# requests and their answers; `recheck-run` (no token) runs wheelgap again; `recheck-post` (issues: write) edits each
# answer and comments on what changed, after checking the answer is the bot's, on that open request.


def recheck_list(out_path: str) -> int:
    """Open requests whose answers match their inputs, least recently checked first, at most MAX_RECHECKS."""
    token = os.environ["GH_TOKEN"]
    items = []
    for page in range(1, 4):
        q = urllib.parse.urlencode({"labels": LABEL, "state": "open", "per_page": 100, "page": page})
        issues = _api(f"repos/{REPO}/issues?{q}", token)
        for issue in issues:
            if issue.get("pull_request"):
                continue
            answer = _bot_answer(int(issue["number"]), token)
            state = decode_state(answer["body"]) if answer else None
            body = issue.get("body") or ""
            if not state or not _matches(state, body):
                continue
            items.append({"issue": int(issue["number"]), "comment_id": int(answer["id"]),
                          "body": body, "state": state})
        if len(issues) < 100:
            break
    # Least recently tried first: a request whose re-check keeps failing goes to the back, not the front.
    items.sort(key=lambda i: max(str(i["state"].get("checked", "")), str(i["state"].get("tried", ""))))
    Path(out_path).write_text(json.dumps(items[:MAX_RECHECKS]), encoding="utf-8")
    print(f"check_request: recheck-list: {len(items)} to re-check, {min(len(items), MAX_RECHECKS)} this run",
          file=sys.stderr)
    return 0


def recheck_run(list_path: str, out_path: str, wheelgap: list[str] | None = None, today: str | None = None,
                deadline: float = RECHECK_DEADLINE) -> int:
    """For each listed request: wheelgap again; the updated answer, and a note when the gaps changed. A run that
    fails (exit 2, a timeout, GitHub refusing, no packages checked) leaves the answer as it is and records the
    try, so it goes to the back of next week's queue. Results are written as they come, and no run starts after
    `deadline` seconds."""
    import time
    start = time.monotonic()
    today = today or dt.date.today().isoformat()
    results: list[dict] = []
    for item in json.loads(Path(list_path).read_text(encoding="utf-8")):
        if time.monotonic() - start > deadline:
            break
        tried = {"issue": item["issue"], "comment_id": item["comment_id"], "tried": today}
        try:
            p = plan(parse_form(item["body"]))
        except RequestError:
            results.append(tried)
            continue
        code, out, err = run_wheelgap(p, wheelgap or ["uvx", "--quiet", "--from", WHEELGAP_FROM, "wheelgap"])
        old = state_gaps(item["state"])
        unknown: set = set()
        sizes: list = []
        new = table_gaps(out, unknown, sizes) if code in (0, 1) else {}
        # A failed try leaves the answer as it was: wheelgap failed, checked nothing, couldn't look up a package that
        # had a gap last time (so it can't say whether that gap closed), or couldn't look up most of the table (PyPI
        # having a bad day: the answer would be a week of "unknown").
        lost = any((name, t) in unknown for name, g in old.items() for t in g["targets"])
        if (code not in (0, 1) or not out.strip() or not checked_count(out) or lost
                or 2 * len(unknown) > sum(sizes)):
            print(f"check_request: recheck-run: #{item['issue']}: exit {code}, {len(unknown)} unknown, lost={lost}",
                  file=sys.stderr)
            results.append(tried)
        else:
            comment = reply_for_result(p, code, out, err, request=item["body"], today=today, gaps=new,
                                       edited=item["state"].get("edited"), edits=item["state"].get("edits"))
            note = change_note(old, new, str(item["state"].get("checked", "")))
            results.append({"issue": item["issue"], "comment_id": item["comment_id"], "comment": comment,
                            "note": note})
        Path(out_path).write_text(json.dumps(results), encoding="utf-8")
    Path(out_path).write_text(json.dumps(results), encoding="utf-8")
    return 0


def recheck_post(out_path: str) -> int:
    token = os.environ["GH_TOKEN"]
    for r in json.loads(Path(out_path).read_text(encoding="utf-8")):
        number, comment_id = int(r["issue"]), int(r["comment_id"])
        tried = r.get("tried")
        comment = quiet_mentions(str(r.get("comment") or ""))
        note = quiet_mentions(str(r["note"])) if r.get("note") else None
        if tried is None and (not comment.startswith(MARKER + "\n" + ANSWERED) or len(comment) > 65_000):
            print(f"check_request: recheck-post: #{number}: refusing the answer", file=sys.stderr)
            continue
        if tried is not None and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(tried)):
            continue
        if note is not None and (not note.startswith(MARKER + "\n" + UPDATE) or len(note) > 65_000):
            print(f"check_request: recheck-post: #{number}: refusing the note", file=sys.stderr)
            continue
        try:
            old_body = _open_answer(number, comment_id, token, comment)
            if old_body is None:
                continue
            if tried is not None:
                # Only the state changes: the try's date, so the request goes to the back of the queue.
                state = decode_state(old_body)
                if state is None:
                    continue
                state["tried"] = str(tried)
                comment = STATE_RE.sub(lambda m: encode_state(state), old_body, count=1)
            _api(f"repos/{REPO}/issues/comments/{comment_id}", token, "PATCH", {"body": comment})
            if note:
                _api(f"repos/{REPO}/issues/{number}/comments", token, "POST", {"body": note})
        except (OSError, ValueError) as e:
            print(f"check_request: recheck-post: #{number}: {e}", file=sys.stderr)
    return 0


def main(argv: list[str]) -> int:
    if len(argv) == 3 and argv[0] == "gate":
        return gate(argv[1], argv[2])
    if len(argv) == 4 and argv[0] == "check":
        return check(argv[1], argv[2], argv[3])
    if len(argv) == 2 and argv[0] == "reply":
        return reply(argv[1])
    if len(argv) == 2 and argv[0] == "recheck-list":
        return recheck_list(argv[1])
    if len(argv) == 3 and argv[0] == "recheck-run":
        return recheck_run(argv[1], argv[2])
    if len(argv) == 2 and argv[0] == "recheck-post":
        return recheck_post(argv[1])
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
