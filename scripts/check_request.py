"""Answer a "Check my project" issue (tracker#370): run wheelgap on what it gives and write the reply.

    python3 scripts/check_request.py check EVENT.json OUT.json   # in the read-only job
    python3 scripts/check_request.py reply OUT.json              # in the job that may comment

Standard library only. The issue comes from anyone, so everything in it is untrusted data:

- `check` parses the form, checks each field against a strict pattern, and runs wheelgap on one of a public
  GitHub repository (`gh:OWNER/NAME[@REF]`, which reads only its dependency files through GitHub's API), pasted
  requirements (option lines and file: URLs refused) or a pasted install log (`--from-log`). Nothing from the
  project is installed or run, and wheelgap never runs as a shell command line: its arguments are a list. The job
  has a read-only token, which wheelgap isn't given. It writes OUT.json: the comment and the labels to add.
- `reply` reads OUT.json and posts it, with the job's `issues: write` token. It runs only this file.

Requests are limited to one per person a day (a second one gets a short reply saying when it can run), and
requests from people who have a pull request in the wheelgap organization get the `internal` label, so the count of
outside requests stays honest.
"""

from __future__ import annotations

import datetime as dt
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
# The wheelgap the board runs: main at a commit, since gh: and slow-install --from-log came after 0.19.0. Bump it
# to a release (`wheelgap==X`) once one has both.
WHEELGAP_COMMIT = "5db5a30ca92ef72a90fbef58d427e63a3d10914b"
WHEELGAP_FROM = f"git+https://github.com/wheelgap/wheelgap@{WHEELGAP_COMMIT}"
# What a reader can paste to run the same check themselves.
RUN_YOURSELF = "uvx --from git+https://github.com/wheelgap/wheelgap wheelgap"
ACTION_REF = "wheelgap/wheelgap@v0.19.0"
DEFAULT_PYTHON = "3.15"
DEFAULT_TARGETS = ("linux-x86_64", "linux-aarch64", "musl-x86_64", "win-amd64")
MAX_TARGETS = 8
MAX_PASTE = 60_000  # characters; an issue body holds 65,536
MAX_COMMENT = 60_000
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
ZWSP = chr(0x200B)
# A line of pasted requirements that would make wheelgap read another file or reach another host.
REFUSED_LINE_RE = re.compile(r"^\s*-|file:|://", re.IGNORECASE)
# pip-compile's hash options, which are fine: taken out before the check above.
HASH_RE = re.compile(r"\s*--hash[= ]sha(?:256|384|512):[0-9a-f]+")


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
    text = (text or DEFAULT_PYTHON).strip().strip("`")
    if not PYTHON_RE.fullmatch(text):
        raise RequestError("Python should be a version like `3.15` or `3.14t`.")
    return text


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
    if len(text) > MAX_PASTE:
        raise RequestError(f"The pasted requirements are longer than {MAX_PASTE:,} characters.")
    bad = []
    for line in text.split("\n"):
        line = HASH_RE.sub("", line.split(" #", 1)[0])
        if line.strip() not in ("", "\\") and not line.lstrip().startswith("#") and REFUSED_LINE_RE.search(line):
            bad.append(line)
    if bad:
        raise RequestError(
            "The pasted requirements have option lines or URLs (`-r`, `--index-url`, `pkg @ https://…`), which the "
            "board doesn't read. Paste only `name==version` lines, or give the repository instead."
        )
    return text + "\n"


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
        out.append("`".join(MENTION_RE.sub("@" + ZWSP, x) if i % 2 == 0 else x for i, x in enumerate(pieces)))
    return "\n".join(out)


def _code(text: str) -> str:
    fence = "````" if "```" in text else "```"
    return f"{fence}text\n{text}\n{fence}"


def wheelgap_notes(err: str) -> str:
    """wheelgap's notes and warnings from stderr as a Markdown list (which commit it read, packages that publish no
    wheel at all, ...), at most 20 and 4,000 characters."""
    items = []
    for line in err.split("\n"):
        for prefix in ("wheelgap: note: ", "wheelgap: warning: "):
            if line.startswith(prefix):
                items.append("- " + line[len(prefix):].strip()[:600])
    text = "\n".join(items[:20])
    return text[:4000]


def describe(p: dict) -> str:
    what = {"repo": f"`{p['value']}`", "requirements": "the pasted requirements", "log": "the pasted install log"}
    return f"{what[p['kind']]} on Python {p['python']} for {', '.join(p['targets'])}"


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


FOOTER = (
    "<sub>wheelgap read only dependency files and pasted text: nothing from the project was installed or run. It's an unofficial "
    "tool, not part of pip, uv or PyPI. If something here looks wrong, reply on this issue.</sub>"
)


def reply_for_result(p: dict, code: int, out: str, err: str) -> str:
    """The comment for a finished wheelgap run."""
    parts = [MARKER]
    if code in (0, 1) and out.strip():
        body = out.strip()
        if len(body) > MAX_COMMENT:
            body = body[:MAX_COMMENT].rsplit("\n", 1)[0] + "\n\n(cut short: the full answer is too long for a comment)"
        parts.append(f"I checked {describe(p)}.")
        parts.append(body)
        notes = wheelgap_notes(err)
        if notes:
            parts.append("<details><summary>wheelgap's notes</summary>\n\n" + notes + "\n\n</details>")
        snippet = action_snippet(p, checked_source(out)) if code == 1 else None
        if snippet:
            parts.append("To catch the next one before it reaches an install, this CI step fails when a dependency "
                         "would build from source:\n\n" + snippet)
        parts.append(f"To run the same check yourself:\n\n```\n{run_yourself(p)}\n```")
    else:
        lines = [line for line in err.strip().split("\n") if line.startswith("wheelgap: error")] or \
            err.strip().split("\n")[-5:]
        message = "\n".join(lines)[-3000:] or f"wheelgap stopped with exit code {code} and no message."
        parts.append(f"I couldn't check {describe(p)}. wheelgap said:")
        parts.append(_code(message))
        if p["kind"] == "log":
            parts.append("It reads the install's own lines: pip's or uv's output from the `pip install` or "
                         "`uv sync` step, including where it built packages and the line saying it finished. A log "
                         "longer than an issue allows can be cut down to that step.")
        parts.append("If that's a problem with the request, open a new one with it fixed. If it looks like a wheelgap "
                     "bug, reply here.")
    parts.append(FOOTER)
    return quiet_mentions("\n\n".join(parts))


def reply_for_error(message: str) -> str:
    return quiet_mentions("\n\n".join([MARKER, f"I couldn't run this check: {message}",
                                       "Open a new request with that fixed and it runs again.", FOOTER]))


def reply_for_limit() -> str:
    return "\n\n".join([
        MARKER,
        "There's a limit of one check request per person a day, and you've opened one in the last 24 hours. "
        "Close and reopen this issue tomorrow and it runs then.",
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


def _search_count(query: str, token: str) -> int:
    return int(_api("search/issues?" + urllib.parse.urlencode({"q": query, "per_page": 1}), token)["total_count"])


def over_limit(login: str, number: int, created: dt.datetime, token: str) -> bool:
    """Whether this person opened another check request in the 24 hours before this one."""
    since = (created - dt.timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
    q = f"repo:{REPO} is:issue label:{LABEL} author:{login} created:>={since}"
    found = _api("search/issues?" + urllib.parse.urlencode({"q": q, "per_page": 20}), token)["items"]
    return any(i["number"] != number and i["created_at"] <= created.strftime("%Y-%m-%dT%H:%M:%SZ") for i in found)


def is_internal(login: str, association: str, token: str) -> bool:
    if association in ("OWNER", "MEMBER", "COLLABORATOR"):
        return True
    return _search_count(f"org:wheelgap is:pr author:{login}", token) > 0


def check(event_path: str, out_path: str, wheelgap: list[str] | None = None) -> int:
    event = json.loads(Path(event_path).read_text(encoding="utf-8"))
    issue = event["issue"]
    login = issue["user"]["login"]
    token = os.environ.get("GH_TOKEN", "")
    labels = []
    if token and is_internal(login, issue.get("author_association", ""), token):
        labels.append(INTERNAL)
    created = dt.datetime.now(dt.timezone.utc)
    if event.get("action") == "opened":
        created = dt.datetime.strptime(issue["created_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    if token and INTERNAL not in labels and over_limit(login, issue["number"], created, token):
        comment = reply_for_limit()
    else:
        try:
            p = plan(parse_form(issue.get("body") or ""))
        except RequestError as e:
            comment = reply_for_error(str(e))
        else:
            code, out, err = run_wheelgap(p, wheelgap or ["uvx", "--quiet", "--from", WHEELGAP_FROM, "wheelgap"])
            comment = reply_for_result(p, code, out, err)
    Path(out_path).write_text(json.dumps({"issue": issue["number"], "comment": comment, "labels": labels}),
                              encoding="utf-8")
    return 0


def reply(out_path: str) -> int:
    data = json.loads(Path(out_path).read_text(encoding="utf-8"))
    number = int(data["issue"])
    comment = str(data["comment"])
    if not comment.startswith(MARKER):
        raise SystemExit("refusing a comment without the board's marker")
    token = os.environ["GH_TOKEN"]
    _api(f"repos/{REPO}/issues/{number}/comments", token, "POST", {"body": comment[:65_000]})
    labels = [label for label in data.get("labels", []) if label == INTERNAL]
    if labels:
        _api(f"repos/{REPO}/issues/{number}/labels", token, "POST", {"labels": labels})
    return 0


def main(argv: list[str]) -> int:
    if len(argv) == 3 and argv[0] == "check":
        return check(argv[1], argv[2])
    if len(argv) == 2 and argv[0] == "reply":
        return reply(argv[1])
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
