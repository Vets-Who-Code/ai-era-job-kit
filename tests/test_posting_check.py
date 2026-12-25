"""Offline tests for posting_check.py: is a saved posting still open on the company's own board?"""

import contextlib
import io
import os
import pathlib
import sys
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from jobdata import postings  # noqa: E402
from jobdata.net import FetchError  # noqa: E402
import posting_check  # noqa: E402


def job_404_board(board_ok=None):
    """A fake board API: every job page is 404; a board listing answers only for the board named board_ok."""
    def get(url):
        if board_ok and url.split("?")[0].rstrip("/").endswith(f"/{board_ok}"):  # the board's own listing
            return {"jobs": []} if "ashbyhq" in url else []
        raise FetchError(f"404 {url}", status=404)
    return get


class TestPostingCheck(unittest.TestCase):
    def test_job_links_are_parsed(self):
        uuid = "0b3b6a3e-1c2d-4e5f-8a9b-0c1d2e3f4a5b"
        self.assertEqual(postings.parse_job_url("https://boards.greenhouse.io/acme/jobs/4012345"), ("greenhouse", "acme", "4012345"))
        self.assertEqual(postings.parse_job_url("https://job-boards.greenhouse.io/acme/jobs/4012345?gh_src=x"), ("greenhouse", "acme", "4012345"))
        self.assertEqual(postings.parse_job_url(f"https://jobs.lever.co/beta/{uuid}/apply"), ("lever", "beta", uuid))
        self.assertEqual(postings.parse_job_url(f"https://jobs.ashbyhq.com/gamma/{uuid}"), ("ashby", "gamma", uuid))
        for other in ("https://www.linkedin.com/jobs/view/123", "https://www.naukri.com/job-listings-x", "https://www.dice.com/job-detail/x"):
            self.assertIsNone(postings.parse_job_url(other))

    def test_open_closed_and_unreachable(self):
        ok = postings.check_live("greenhouse", "acme", "1", get=lambda u: {"title": "Backend Engineer", "updated_at": "2026-12-01"})
        self.assertEqual((ok["status"], ok["title"]), ("open", "Backend Engineer"))
        gone = postings.check_live("lever", "beta", "x", get=job_404_board("beta"))
        self.assertEqual(gone["status"], "closed")
        with self.assertRaises(FetchError):  # can't reach the board: unknown, never "closed"
            postings.check_live("greenhouse", "acme", "1", get=mock.Mock(side_effect=FetchError("timed out")))
        board = {"jobs": [{"id": "a", "title": "Data Engineer"}]}
        self.assertEqual(postings.check_live("ashby", "gamma", "a", get=lambda u: board)["status"], "open")
        self.assertEqual(postings.check_live("ashby", "gamma", "b", get=lambda u: board)["status"], "closed")

    def test_cli_exit_codes_and_hand_checks(self):
        def get(url):
            if url.endswith("/jobs/1"):
                return {"title": "Open role"}
            raise FetchError("gone", status=404)
        with mock.patch.object(postings, "fetch_json", side_effect=get), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(posting_check.main(["https://boards.greenhouse.io/acme/jobs/1",
                                                 "https://www.linkedin.com/jobs/view/9"]), 0)
            self.assertEqual(posting_check.main(["https://boards.greenhouse.io/acme/jobs/2"]), 1)
        self.assertIn("check by hand", out.getvalue())
        with mock.patch.object(postings, "fetch_json", side_effect=FetchError("offline")), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(posting_check.main(["https://boards.greenhouse.io/acme/jobs/1"]), 3)


class TestClosedOrNotFound(unittest.TestCase):
    """A job is "closed" only when its board answers. A board that isn't found is never reported as closed."""

    def test_closed_only_when_the_board_itself_answers(self):
        for kind in ("greenhouse", "lever"):
            r = postings.check_live(kind, "acme", "1", get=job_404_board("acme"))
            self.assertEqual(r["status"], "closed", kind)

    def test_a_board_that_isnt_found_is_not_a_closed_job(self):
        for kind in ("greenhouse", "lever", "ashby"):
            r = postings.check_live(kind, "acmee", "1", get=job_404_board("acme"))  # a typo in the company name
            self.assertEqual(r["status"], "board not found", kind)

    def test_an_unreachable_board_is_unknown_not_closed(self):
        def get(url):
            if "/jobs/" in url:
                raise FetchError("404", status=404)
            raise FetchError("timed out")
        with self.assertRaises(FetchError):
            postings.check_live("greenhouse", "acme", "1", get=get)

    def test_eu_links_are_checked_by_hand_and_never_sent_to_us_hosts(self):
        uuid = "0b3b6a3e-1c2d-4e5f-8a9b-0c1d2e3f4a5b"
        eu = ["https://job-boards.eu.greenhouse.io/acme/jobs/4012345", "https://boards.eu.greenhouse.io/acme/jobs/4012345",
              f"https://jobs.eu.lever.co/beta/{uuid}"]
        for url in eu:
            self.assertIsNone(postings.parse_job_url(url), url)
        rows = posting_check.check(eu, get=mock.Mock(side_effect=AssertionError("EU link sent to a US host")))
        self.assertEqual({r["status"] for r in rows}, {"check by hand"})
        self.assertTrue(all("EU-hosted" in r["detail"] for r in rows))

    def test_ashby_job_ids_compare_without_case(self):
        board = {"jobs": [{"id": "0b3b6a3e-1c2d-4e5f-8a9b-0c1d2e3f4a5b", "title": "Data Engineer"}]}
        r = postings.check_live("ashby", "gamma", "0B3B6A3E-1C2D-4E5F-8A9B-0C1D2E3F4A5B", get=lambda u: board)
        self.assertEqual((r["status"], r["title"]), ("open", "Data Engineer"))

    def test_cli_reports_board_not_found_separately(self):
        with mock.patch.object(postings, "fetch_json", side_effect=job_404_board("acme")), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            code = posting_check.main(["https://boards.greenhouse.io/acmee/jobs/2"])
        self.assertEqual(code, 1)
        self.assertIn("| board not found |", out.getvalue())
        self.assertNotIn("| closed |", out.getvalue())
        self.assertIn("doesn't mean the job is closed", out.getvalue())


@unittest.skipUnless(os.environ.get("JOBDATA_LIVE") == "1", "set JOBDATA_LIVE=1 to call the live boards")
class TestLivePostingCheck(unittest.TestCase):
    def test_a_missing_greenhouse_job_is_closed(self):
        self.assertEqual(postings.check_live("greenhouse", "gitlab", "1")["status"], "closed")

    def test_a_mistyped_board_is_not_found_not_closed(self):
        self.assertEqual(postings.check_live("greenhouse", "gitlab-no-such-board", "1")["status"], "board not found")
        self.assertEqual(postings.check_live("lever", "leverdemo-no-such-board", "x")["status"], "board not found")
        self.assertEqual(postings.check_live("ashby", "ashby-no-such-board", "x")["status"], "board not found")


if __name__ == "__main__":
    unittest.main()
