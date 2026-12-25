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
        gone = postings.check_live("lever", "beta", "x", get=mock.Mock(side_effect=FetchError("404", status=404)))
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


@unittest.skipUnless(os.environ.get("JOBDATA_LIVE") == "1", "set JOBDATA_LIVE=1 to call the live boards")
class TestLivePostingCheck(unittest.TestCase):
    def test_a_missing_greenhouse_job_is_closed(self):
        self.assertEqual(postings.check_live("greenhouse", "gitlab", "1")["status"], "closed")


if __name__ == "__main__":
    unittest.main()
