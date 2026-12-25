#!/usr/bin/env python3
"""Posting check: is each saved job still open on the company's own careers board?

A posting on a job site or aggregator can stay up after the role is filled. The company's applicant tracking
system is the record its careers page reads from, so this asks it directly, through the public, keyless job
board APIs of Greenhouse, Lever and Ashby. Any other link (LinkedIn, Naukri, Indeed, Dice, a company site on
another system) is listed as "check by hand": find the same role on the company's careers page before you
apply. The kit never scrapes a job site.

  python3 posting_check.py https://boards.greenhouse.io/acme/jobs/4012345 https://jobs.lever.co/beta/<uuid>
  python3 posting_check.py --file links.txt [--json posting-check.json]

A job is "closed" only when its board answers and no longer lists it. A link whose board can't be found (a
mistyped company name, or a company that moved boards) is "board not found", never "closed". Links on EU-hosted
Greenhouse and Lever boards are "check by hand": the kit checks only the US-hosted APIs.

Exit codes: 0 every checkable link is open, 1 one or more closed or with no board found, 2 bad input,
3 a board couldn't be reached. Links that can't be checked automatically don't change the exit code; the
report lists them.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from jobdata import postings  # noqa: E402
from jobdata.net import FetchError  # noqa: E402

HAND = "Find the same role on the company's own careers page; apply there if it's listed, and skip it if it isn't."
NO_BOARD = ("The board in the link wasn't found: the company name may be mistyped, or the company moved to another "
            "board. This doesn't mean the job is closed. " + HAND)


def check(urls: list[str], get=None) -> list[dict]:
    out = []
    for url in urls:
        if postings.is_eu_board(url):
            out.append({"url": url, "status": "check by hand",
                        "detail": "EU-hosted board: not checked automatically yet. " + HAND})
            continue
        parsed = postings.parse_job_url(url)
        if not parsed:
            out.append({"url": url, "status": "check by hand", "detail": "Not checkable automatically. " + HAND})
            continue
        kind, board, job = parsed
        try:
            r = postings.check_live(kind, board, job, get=get)
            if r["status"] == "board not found":
                r["detail"] = NO_BOARD
            out.append({"url": url, "board": f"{kind}:{board}", **r})
        except FetchError as e:
            out.append({"url": url, "board": f"{kind}:{board}", "status": "unknown", "detail": f"STOPPED: {e}"})
    return out


def report_md(rows: list[dict], checked_at: str) -> str:
    L = ["# Posting check", "", f"Checked {checked_at} against each company's own job board.", "",
         "| Status | Title | Link |", "|---|---|---|"]
    for r in rows:
        L.append(f"| {r['status']} | {r.get('title', '')} | {r['url']} |")
    if any(r["status"] == "board not found" for r in rows):
        L += ["", f"Board not found: {NO_BOARD}"]
    hand = [r for r in rows if r["status"] == "check by hand"]
    if hand:
        L += ["", f"{len(hand)} link(s) can't be checked automatically. {HAND}"]
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("urls", nargs="*")
    ap.add_argument("--file", help="a text file with one job link per line")
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    urls = list(a.urls)
    if a.file:
        try:
            urls += [l.strip() for l in pathlib.Path(a.file).expanduser().read_text().splitlines()
                     if l.strip() and not l.lstrip().startswith("#")]
        except OSError as e:
            print(f"REFUSED: {e}", file=sys.stderr)
            return 2
    if not urls:
        ap.error("give one or more job links, or --file")
    rows = check(urls)
    at = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    if a.json:
        pathlib.Path(a.json).write_text(json.dumps({"checked_at": at, "postings": rows}, indent=2))
    print(report_md(rows, at))
    if any(r["status"] == "unknown" for r in rows):
        return 3
    return 1 if any(r["status"] in ("closed", "board not found") for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
