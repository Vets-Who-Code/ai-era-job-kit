"""Job postings as the employer-side signal.

Two keyless sources:
  * A folder of postings you saved (.txt / .md / .html). This is the course
    default: bring 10+ real postings for the roles you're applying to.
  * Public job boards for companies you name:
        greenhouse:<board>   boards-api.greenhouse.io
        lever:<company>      api.lever.co
        ashby:<org>          api.ashbyhq.com
"""

from __future__ import annotations

import html
import pathlib
import re

from .net import FetchError, fetch_json

_TAG = re.compile(r"<[^>]+>")


def strip_html(s: str) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", html.unescape(s or ""))).split())


_BLOCK = re.compile(r"<\s*(?:/?(?:p|div|h[1-6]|ul|ol|tr|section|table)|br)\b[^>]*>", re.I)
_LI = re.compile(r"<\s*li\b[^>]*>", re.I)


def html_to_text(s: str) -> str:
    """Plain text that keeps headings and list items on their own lines (strip_html flattens them)."""
    s = _LI.sub("\n- ", _BLOCK.sub("\n", s or ""))
    lines = (" ".join(html.unescape(_TAG.sub(" ", l)).split()) for l in s.splitlines())
    return "\n".join(l for l in lines if l and l != "-")


def load_folder(path: str) -> list[dict]:
    p = pathlib.Path(path).expanduser()
    if not p.is_dir():
        raise FileNotFoundError(f"Postings folder not found: {p}")
    out = []
    for f in sorted(p.iterdir()):
        if f.suffix.lower() in (".txt", ".md", ".html", ".htm"):
            text = f.read_text(errors="replace")
            if f.suffix.lower() in (".html", ".htm"):
                text = strip_html(text)
            out.append({"source": f.name, "title": f.stem, "text": text})
    return out


def _matches(title: str, role_filter: str | None) -> bool:
    if not role_filter:
        return True
    words = [w for w in role_filter.lower().split() if len(w) > 2]
    return any(w in title.lower() for w in words)


def from_board(spec: str, role_filter: str | None = None, limit: int = 40) -> list[dict]:
    kind, _, name = spec.partition(":")
    kind, name = kind.strip().lower(), name.strip()
    if not name:
        raise ValueError(f"Board spec needs a name, e.g. greenhouse:acme (got {spec!r})")
    jobs: list[dict] = []
    if kind == "greenhouse":
        data = fetch_json(f"https://boards-api.greenhouse.io/v1/boards/{name}/jobs?content=true")
        for j in data.get("jobs", []):
            if _matches(j.get("title", ""), role_filter):
                jobs.append({"source": spec, "title": j.get("title", ""),
                             "url": j.get("absolute_url", ""), "text": strip_html(j.get("content", ""))})
    elif kind == "lever":
        data = fetch_json(f"https://api.lever.co/v0/postings/{name}?mode=json")
        for j in data if isinstance(data, list) else []:
            if _matches(j.get("text", ""), role_filter):
                body = j.get("descriptionPlain", "") + " " + " ".join(
                    strip_html(x.get("content", "")) for x in j.get("lists", []))
                jobs.append({"source": spec, "title": j.get("text", ""),
                             "url": j.get("hostedUrl", ""), "text": body})
    elif kind == "ashby":
        data = fetch_json(f"https://api.ashbyhq.com/posting-api/job-board/{name}?includeCompensation=true")
        for j in data.get("jobs", []):
            if _matches(j.get("title", ""), role_filter):
                jobs.append({"source": spec, "title": j.get("title", ""), "url": j.get("jobUrl", ""),
                             "text": j.get("descriptionPlain") or strip_html(j.get("descriptionHtml", ""))})
    else:
        raise ValueError(f"Unknown board type {kind!r}; use greenhouse:, lever: or ashby:")
    return jobs[:limit]


def gather(folder: str | None, boards: list[str], role_filter: str | None) -> tuple[list[dict], list[str]]:
    """Return (postings, warnings). Board failures warn; they don't stop the run."""
    postings: list[dict] = []
    warnings: list[str] = []
    if folder:
        postings.extend(load_folder(folder))
    for b in boards:
        try:
            postings.extend(from_board(b, role_filter))
        except (FetchError, ValueError) as e:
            warnings.append(str(e))
    return postings, warnings


# ---------------------------------------------------------------- is this posting still open?
# Job sites keep postings up after the role is filled, and aggregators copy them. The company's own applicant
# tracking system (ATS) is where its careers page reads from, so it is the record of what is open. These three
# boards publish a public, keyless API for exactly that purpose. Any other link is reported as "check by hand":
# the kit does not scrape job sites.
_JOB_URLS = [
    ("greenhouse", re.compile(r"(?:boards|job-boards)\.greenhouse\.io/(?:embed/job_app\?for=)?([\w-]+)/jobs/(\d+)", re.I)),
    ("greenhouse", re.compile(r"(?<!\.eu\.)greenhouse\.io/embed/job_app\?for=([\w-]+)&token=(\d+)", re.I)),
    ("lever", re.compile(r"(?<!\.eu\.)(?<![\w.])jobs\.lever\.co/([\w.-]+)/([0-9a-f-]{36})", re.I)),
    ("ashby", re.compile(r"jobs\.ashbyhq\.com/([\w.%-]+)/([0-9a-f-]{36})", re.I)),
]
# EU-hosted boards are served from separate API hosts that the kit hasn't verified. Asking the US hosts about an
# EU job answers "not found", which would read as closed, so these links are left to check by hand.
_EU_BOARD = re.compile(r"\b(?:boards|job-boards)\.eu\.greenhouse\.io/|\bjobs\.eu\.lever\.co/", re.I)


def is_eu_board(url: str) -> bool:
    return bool(_EU_BOARD.search(url or ""))


def parse_job_url(url: str) -> tuple[str, str, str] | None:
    """(board kind, board name, job id) for a US-hosted Greenhouse, Lever or Ashby job link, else None."""
    if is_eu_board(url):
        return None
    for kind, rx in _JOB_URLS:
        m = rx.search(url or "")
        if m:
            return kind, m.group(1), m.group(2)
    return None


def check_live(kind: str, board: str, job: str, get=None) -> dict:
    """Ask the company's own board whether one job is still listed.

    Returns {"status": "open" | "closed" | "board not found", "title", "updated", "source"}. A job is closed only
    when its board answers and no longer has it. When the job's page is not found (HTTP 404), the board itself is
    asked: if the board isn't found either, the company name in the link is mistyped or the company moved boards,
    and that is "board not found", never "closed". Raises FetchError when a board can't be reached: unknown is
    never reported as open or closed.
    """
    get = get or fetch_json
    gone = lambda url: {"status": "closed", "title": "", "updated": "", "source": url}
    no_board = lambda url: {"status": "board not found", "title": "", "updated": "", "source": url}

    def found(url: str) -> bool:
        """Does this board exist? False on HTTP 404; any other failure propagates as unknown."""
        try:
            get(url)
        except FetchError as e:
            if e.status == 404:
                return False
            raise
        return True

    if kind == "greenhouse":
        url = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job}"
        try:
            d = get(url)
        except FetchError as e:
            if e.status != 404:
                raise
            board_url = f"https://boards-api.greenhouse.io/v1/boards/{board}"
            return gone(url) if found(board_url) else no_board(board_url)
        return {"status": "open", "title": d.get("title", ""), "updated": d.get("updated_at", ""), "source": url}
    if kind == "lever":
        url = f"https://api.lever.co/v0/postings/{board}/{job}?mode=json"
        try:
            d = get(url)
        except FetchError as e:
            if e.status != 404:
                raise
            board_url = f"https://api.lever.co/v0/postings/{board}?mode=json&limit=1"
            return gone(url) if found(board_url) else no_board(board_url)
        return {"status": "open", "title": d.get("text", ""), "updated": "", "source": url}
    if kind == "ashby":
        url = f"https://api.ashbyhq.com/posting-api/job-board/{board}"
        try:
            d = get(url)  # Ashby has no single-job endpoint: the job is open if the board still lists it
        except FetchError as e:
            if e.status == 404:
                return no_board(url)
            raise
        for j in d.get("jobs", []):
            if str(j.get("id", "")).lower() == job.lower():  # IDs are UUIDs: the same in either case
                return {"status": "open", "title": j.get("title", ""), "updated": j.get("publishedAt", ""), "source": url}
        return gone(url)
    raise ValueError(f"Unknown board type {kind!r}; use greenhouse, lever or ashby")
