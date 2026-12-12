"""Live checks against public endpoints. Off by default so the suite stays offline and deterministic:

    JOBDATA_LIVE=1 python3 -m unittest tests.test_live -v

They assert shapes and provenance, never particular numbers: official figures get revised.
"""

import os
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from jobdata import plfs, postings  # noqa: E402

LIVE = os.environ.get("JOBDATA_LIVE") == "1"


@unittest.skipUnless(LIVE, "set JOBDATA_LIVE=1 to call the live APIs")
class TestLivePlfs(unittest.TestCase):
    def test_context_for_a_state(self):
        ctx = plfs.Plfs().context(["Karnataka"])
        self.assertEqual(len(ctx["rows"]), 2 * len(plfs.MEASURES))
        for r in ctx["rows"]:
            self.assertRegex(r["year"], r"^PLFS \d{4}$")
            self.assertGreater(r["value"], 0)
            self.assertIn(r["geo"], ("All India", "Karnataka"))

    def test_every_configured_state_exists_in_plfs(self):
        from jobdata import regions
        import json
        p = plfs.Plfs()
        for s in json.loads(regions.DATA.read_text(encoding="utf-8"))["states"]:
            p.state_code(plfs.UR, s)  # raises if PLFS renamed or dropped it


@unittest.skipUnless(LIVE, "set JOBDATA_LIVE=1 to call the live APIs")
class TestLivePostingCheck(unittest.TestCase):
    def test_a_missing_greenhouse_job_is_closed(self):
        self.assertEqual(postings.check_live("greenhouse", "gitlab", "1")["status"], "closed")


if __name__ == "__main__":
    unittest.main()
