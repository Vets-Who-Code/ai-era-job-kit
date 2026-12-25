"""Offline tests for --market in: the PLFS client, India locations, the resume and posting rules.

PLFS responses in fixtures/plfs/ were recorded from the live MoSPI API (Dec 2026) and trimmed to the fields the
client reads. The synthetic resume and postings are invented. Live checks are in test_live.py, off by default.
"""

import contextlib
import io
import json
import pathlib
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures"
sys.path.insert(0, str(ROOT / "scripts"))

from jobdata import markets, onet, plfs, postings, regions  # noqa: E402
from jobdata.net import FetchError  # noqa: E402
import resume_score as rs  # noqa: E402
import screen_grade as sg  # noqa: E402

RECORDED = json.loads((FIX / "plfs" / "karnataka_2025.json").read_text(encoding="utf-8"))


def recorded_get(url):
    if url not in RECORDED:
        raise FetchError(f"not recorded: {url}", status=500)
    return json.loads(json.dumps(RECORDED[url]))  # a copy, so a test can't change the fixture


def rows_by(ctx, measure, geo):
    return next(r for r in ctx["rows"] if r["measure"] == measure and r["geo"] == geo)


class TestMarkets(unittest.TestCase):
    def test_default_is_us_and_aliases_work(self):
        self.assertEqual(markets.get(None).code, "us")
        self.assertEqual(markets.get("IN").code, "in")
        self.assertEqual(markets.get("india").code, "in")

    def test_unknown_market_names_the_choices(self):
        with self.assertRaises(ValueError) as e:
            markets.get("eu")
        self.assertIn("us (United States, default)", str(e.exception))

    def test_us_outlook_is_the_bls_block_unchanged(self):
        bls = mock.Mock()
        bls.projections.return_value = {"growth_pct_10yr": 15.0, "annual_openings_thousands": 100.0, "source": "s",
                                        "median_wage": 1}
        o = markets.outlook(markets.get("us"), "15-1252.00", bls=bls)
        self.assertEqual(o, {"growth_pct_10yr": 15.0, "annual_openings_thousands": 100.0, "source": "s"})

    def test_india_outlook_resolves_the_place_then_asks_plfs(self):
        fake = mock.Mock()
        fake.context.return_value = {"rows": [], "source": "x"}
        o = markets.outlook(markets.get("in"), "15-1252.00", "Gurgaon", plfs=fake)
        fake.context.assert_called_once_with(["Haryana"])
        self.assertEqual((o["kind"], o["location"]["city"]), ("plfs", "Gurugram"))
        markets.outlook(markets.get("in"), "15-1252.00", None, plfs=fake)  # no location: all-India only
        fake.context.assert_called_with([])


class TestLocationCheck(unittest.TestCase):
    """--location is refused the same way by every script that takes --market."""

    def test_place_resolves_for_india_and_is_refused_for_the_us(self):
        self.assertEqual(markets.place(markets.get("in"), "Bangalore")["states"], ["Karnataka"])
        self.assertIsNone(markets.place(markets.get("us"), None))
        with self.assertRaisesRegex(ValueError, "only used with --market in"):
            markets.place(markets.get("us"), "Bangalore")
        with self.assertRaises(ValueError):
            markets.place(markets.get("in"), "Atlantis")

    def test_market_snapshot_refuses_location_for_the_us_before_any_pull(self):
        import market_snapshot as ms
        no_pull = mock.patch.object(ms.onet_mod, "Onet", side_effect=AssertionError("pulled before checking input"))
        for args in (["--location", "Bangalore"], ["--market", "us", "--location", "Pune"],
                     ["--market", "in", "--location", "Atlantis"], ["--market", "eu"]):
            err = io.StringIO()
            with no_pull, contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as cm:
                ms.main(["--roles", "software developer", *args])
            self.assertEqual(cm.exception.code, 2, args)


class TestRegions(unittest.TestCase):
    def test_aliases_land_on_one_city_and_its_state(self):
        for text, city, state in [("Bangalore", "Bengaluru", "Karnataka"), ("Bengaluru, Karnataka, India", "Bengaluru", "Karnataka"),
                                  ("Gurgaon", "Gurugram", "Haryana"), ("Noida", "Noida", "Uttar Pradesh"),
                                  ("Mysore", "Mysuru", "Karnataka"), ("Cochin", "Kochi", "Kerala"), ("Vizag", "Visakhapatnam", "Andhra Pradesh"),
                                  ("Trivandrum", "Thiruvananthapuram", "Kerala"), ("Hybrid - Pune", "Pune", "Maharashtra"),
                                  ("Secunderabad", "Hyderabad", "Telangana"), ("Baroda", "Vadodara", "Gujarat")]:
            r = regions.resolve(text)
            self.assertEqual((r["city"], r["states"]), (city, [state]), text)

    def test_a_region_spanning_states_selects_each_state(self):
        self.assertEqual(regions.resolve("Delhi NCR")["states"], ["Delhi", "Haryana", "Uttar Pradesh"])
        self.assertEqual(regions.resolve("Gurugram")["region"], "Delhi NCR")
        self.assertEqual(regions.resolve("Tricity")["states"], ["Chandigarh", "Punjab", "Haryana"])

    def test_states_union_territories_and_old_names(self):
        self.assertEqual(regions.resolve("Orissa")["states"], ["Odisha"])
        self.assertEqual(regions.resolve("Jammu and Kashmir")["states"], ["Jammu & Kashmir"])
        self.assertEqual(regions.resolve("Chandigarh")["states"], ["Chandigarh"])

    def test_remote_and_nationwide_mean_all_india(self):
        self.assertEqual(regions.resolve("Remote"), {"input": "Remote", "city": None, "region": None, "states": [], "remote": True})
        self.assertFalse(regions.resolve("Pan India")["remote"])
        self.assertEqual(regions.resolve("Pan India")["states"], [])
        kochi = regions.resolve("Kochi / Remote")
        self.assertEqual((kochi["city"], kochi["remote"]), ("Kochi", True))

    def test_unknown_place_is_refused_not_guessed(self):
        with self.assertRaises(ValueError):
            regions.resolve("Boston, MA")

    def test_same_place(self):
        self.assertTrue(regions.same_place("Bangalore", "Bengaluru, Karnataka, India"))
        self.assertFalse(regions.same_place("Pune", "Mumbai"))
        self.assertFalse(regions.same_place("Austin, TX", "Austin, TX"))  # not India data: the caller's own check decides

    def test_every_city_state_is_a_plfs_state(self):
        data = json.loads(regions.DATA.read_text(encoding="utf-8"))
        live = {plfs.norm(s["description"]) for u, d in RECORDED.items() if "getFilter" in u for s in d["data"]["state"]}
        self.assertEqual([s for s in data["states"] if plfs.norm(s) not in live], [])
        self.assertTrue(all(c["state"] in data["states"] for c in data["cities"]))


class TestPlfs(unittest.TestCase):
    def setUp(self):
        self.p = plfs.Plfs(get=recorded_get)

    def test_context_for_a_state_and_all_india(self):
        ctx = self.p.context("Karnataka")
        self.assertEqual(len(ctx["rows"]), 2 * len(plfs.MEASURES))
        ur = rows_by(ctx, "Unemployment rate, age 15+", "Karnataka")
        self.assertEqual((ur["value"], ur["unit"], ur["year"]), (3.4, "%", "PLFS 2025"))
        earn = rows_by(ctx, "Average monthly earnings, regular wage/salaried", "All India")
        self.assertEqual(earn["unit"], "₹")
        self.assertGreater(earn["value"], 0)

    def test_columns_are_labelled_with_the_state_asked_for(self):
        for change in (lambda row: row.pop("state", None), lambda row: row.update(state="Somewhere else")):
            def get(url, change=change):
                d = recorded_get(url)
                if "getData" in url:  # every row, All India included
                    for row in d.get("data") or []:
                        change(row)
                return d
            with mock.patch.object(plfs, "fetch_json", side_effect=get):
                ctx = plfs.Plfs().context(["Karnataka"])
            self.assertEqual(list(dict.fromkeys(r["geo"] for r in ctx["rows"])), ["All India", "Karnataka"])
            self.assertIn("| Measure | All India | Karnataka | Period |", plfs.report_lines(ctx))

    def test_state_codes_come_from_the_api_by_name(self):
        self.assertEqual(self.p.state_code(plfs.UR, "karnataka"), (13, "Karnataka"))  # PLFS's code, not the Census one (29)
        with self.assertRaises(ValueError):
            self.p.state_code(plfs.UR, "Atlantis")

    def test_latest_calendar_year_beats_agriculture_years(self):
        self.assertEqual(self.p.latest_year(plfs.UR), "PLFS 2025")

    def test_every_row_carries_provenance(self):
        ctx = self.p.context(["Karnataka"])
        for r in ctx["rows"]:
            self.assertTrue(r["url"].startswith(plfs.BASE + "/api/plfs/getData?"))
            self.assertIn("year=PLFS+2025", r["url"])
            self.assertTrue(r["status"] and r["measure"] and r["year"])
        self.assertTrue(ctx["retrieved_at"] and ctx["caveat"] and ctx["source"])
        md = "\n".join(plfs.report_lines(ctx))
        for want in ("PLFS 2025", "Karnataka", "not live vacancies", "not a salary benchmark", "₹"):
            self.assertIn(want, md)

    def test_no_data_found_stops_it_is_not_a_zero(self):
        def empty(url):
            d = recorded_get(url)
            if "getData" in url:
                return {"data": [], "msg": "No Data Found", "statusCode": True}
            return d
        with self.assertRaises(FetchError) as e:
            plfs.Plfs(get=empty).context("Karnataka")
        self.assertIn("0 rows", str(e.exception))

    def test_error_status_and_bad_values_stop(self):
        with self.assertRaises(FetchError):
            plfs.Plfs(get=lambda u: {"statusCode": False, "msg": "Invalid request"}).latest_year(plfs.UR)
        with self.assertRaises(FetchError):
            plfs.Plfs(get=lambda u: {"error": "Please check the input parameters passed"}).latest_year(plfs.UR)

        def bad_value(url):
            d = recorded_get(url)
            if "getData" in url:
                d["data"][0]["value"] = "NA"
            return d
        with self.assertRaises(FetchError):
            plfs.Plfs(get=bad_value).context()

    def test_server_failure_and_timeout_propagate(self):
        for err in (FetchError("HTTP 500", status=500), FetchError("timed out")):
            with self.assertRaises(FetchError):
                plfs.Plfs(get=mock.Mock(side_effect=err)).context()

    def test_missing_calendar_year_stops(self):
        p = plfs.Plfs(get=lambda u: {"statusCode": True, "data": {"year": [{"year": "2023-24"}], "state": []}})
        with self.assertRaises(FetchError):
            p.latest_year(plfs.UR)


INDIA_RESUME = (FIX / "india_resume.txt").read_text()


_O = onet.Onet(version="x")
_O._cache["Technology Skills.txt"] = onet.parse_tsv((FIX / "technology_skills.tsv").read_text())
ONET_ROWS = _O.technology_skills("15-1252.00")


class FakeOnet:
    version = "x"

    def __init__(self, *a, **k):
        pass

    def technology_skills(self, code):
        return ONET_ROWS

    def title(self, code):
        return "Software Developers"

    def search(self, q, limit=1):
        return [{"code": "15-1252.00"}]


class TestIndiaResume(unittest.TestCase):
    def setUp(self):
        self.rows = ONET_ROWS
        self.posts = postings.load_folder(FIX / "postings_in")

    def test_indian_phone_formats_pass_the_parse_gate(self):
        for p in ("+91 98765 43210", "+91-98765-43210", "098765 43210", "+91 9876543210", "98765 43210"):
            self.assertTrue(sg.PHONE.search(p), p)
        for not_phone in ("Jan 2021 - 2023", "10,000 users", "2019-2021"):
            self.assertFalse(sg.PHONE.search(not_phone), not_phone)
        gate = {g["check"]: g["ok"] for g in sg.parse_gate(INDIA_RESUME, sg.sections(INDIA_RESUME))}
        self.assertTrue(gate["Phone"] and gate["Email"])

    def test_personal_details_are_flagged_in_india_mode_only(self):
        r = rs.score(INDIA_RESUME, self.rows, self.posts, market="in")
        flags = {p["flag"] for p in r["personal_details"]}
        self.assertEqual(flags, {"Date of birth or age", "Marital status", "A parent's or spouse's name", "A declaration"})
        self.assertIn("Personal details to take off", rs.report_md(r))
        us = rs.score(INDIA_RESUME, self.rows, self.posts)
        self.assertNotIn("personal_details", us)
        self.assertEqual(us["market"], "us")

    def test_community_lines_are_flagged_only_when_they_give_a_caste_category(self):
        flagged = lambda line: "Gender, religion or caste" in {f["flag"] for f in rs.personal_details(line)}
        for line in ("Community: OBC", "Community - SC/ST", "community: General", "Community: OBC-NCL",
                     "Community: EWS (certificate available)", "Caste: Example", "Religion: Example", "Gender: Male"):
            self.assertTrue(flagged(line), line)
        for line in ("Community: Organised PyCon India meetups in Pune", "Community - Open source maintainer",
                     "Community: General Assembly bootcamp mentor", "Community: SC Johnson volunteer day",
                     "Community work: taught Python to 40 students"):
            self.assertFalse(flagged(line), line)

    def test_personal_details_never_change_the_score(self):
        a = rs.score(INDIA_RESUME, self.rows, self.posts, market="in")
        b = rs.score(INDIA_RESUME, self.rows, self.posts, market="us")
        self.assertEqual((a["score"], a["text_score"]), (b["score"], b["text_score"]))

    def test_india_report_shows_plfs_and_no_bls(self):
        r = rs.score(INDIA_RESUME, self.rows, self.posts, market="in")
        r["outlook"] = {"kind": "plfs", **plfs.Plfs(get=recorded_get).context("Karnataka")}
        md = rs.report_md(r)
        self.assertIn("India labour-market context (live PLFS", md)
        self.assertNotIn("BLS outlook", md)
        self.assertIn("ranked by your saved India postings", md)

    def test_india_report_without_postings_says_the_ranking_is_us_only(self):
        r = rs.score(INDIA_RESUME, self.rows, [], market="in")
        self.assertIn("O*NET's US flags only", rs.report_md(r))

    def test_india_knockouts_are_form_questions_not_qualifications(self):
        q = sg.split_posting("Backend", (FIX / "postings_in" / "northwind_backend.txt").read_text())
        names = {k["knockout"] for k in q["knockouts"]}
        self.assertTrue({"notice period", "current or expected CTC"} <= names)
        self.assertFalse(any("CTC" in b["text"] or "Notice" in b["text"] for b in q["basic"] + q["preferred"]))
        q2 = sg.split_posting("Platform", (FIX / "postings_in" / "contoso_platform.txt").read_text())
        self.assertIn("service agreement or bond", {k["knockout"] for k in q2["knockouts"]})


class TestBondKnockout(unittest.TestCase):
    """The bond knockout runs in every market, so it must not catch a US qualification."""

    @staticmethod
    def split(line):
        q = sg.split_posting("Engineer", "Requirements:\n- 5+ years building backend services in Python\n- " + line + "\n")
        bond = [k for k in q["knockouts"] if k["knockout"] == "service agreement or bond"]
        return [b["text"] for b in q["basic"]], bond

    def test_us_master_service_agreement_stays_a_graded_qualification(self):
        for line in ("Experience owning a master service agreement with a cloud vendor",
                     "Managed a Master Service Agreement for 3 years with AWS",
                     "Drafted service agreements and SLAs with enterprise customers"):
            basic, bond = self.split(line)
            self.assertIn(line, basic, line)
            self.assertEqual(bond, [], line)

    def test_indian_service_bond_is_a_knockout(self):
        for line in ("A service bond applies to all freshers", "Candidates must sign a bond of 2 years",
                     "Employment bond for 18 months"):
            basic, bond = self.split(line)
            self.assertNotIn(line, basic, line)
            self.assertEqual(len(bond), 1, line)

    def test_indian_service_agreement_with_a_term_is_a_knockout(self):
        for line in ("Freshers sign a service agreement of 2 years", "Service Agreement for 6 months applies"):
            basic, bond = self.split(line)
            self.assertNotIn(line, basic, line)
            self.assertEqual(len(bond), 1, line)


class TestResumeScoreCli(unittest.TestCase):
    def run_main(self, args, **patches):
        with tempfile.TemporaryDirectory() as d:  # outside any git repo, as the scripts require
            shutil.copy(FIX / "india_resume.txt", d)
            out = pathlib.Path(d) / "r.json"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()) as err:
                code = rs.main(["--resume", str(pathlib.Path(d) / "india_resume.txt"), "--onet", "15-1252.00",
                                "--json", str(out), *args])
            return code, (json.loads(out.read_text()) if out.exists() else None), buf.getvalue(), err.getvalue()

    def test_bad_market_or_place_is_refused_before_any_pull(self):
        no_pull = mock.patch.object(rs.onet_mod, "Onet", side_effect=AssertionError("pulled before checking input"))
        with no_pull:
            self.assertEqual(self.run_main(["--market", "eu"])[0], 2)
            self.assertEqual(self.run_main(["--market", "in", "--location", "Atlantis"])[0], 2)
            self.assertEqual(self.run_main(["--location", "Pune"])[0], 2)  # --location needs --market in

    def test_india_end_to_end_uses_plfs_and_never_bls(self):
        with mock.patch.object(rs.onet_mod, "Onet", FakeOnet), \
                mock.patch.object(rs.bls_mod.Bls, "projections", side_effect=AssertionError("BLS called in India mode")), \
                mock.patch.object(plfs, "fetch_json", side_effect=recorded_get):
            code, r, out, _ = self.run_main(["--market", "in", "--location", "Bangalore",
                                             "--postings", str(FIX / "postings_in")])
        self.assertEqual(code, 0)
        self.assertEqual((r["market"], r["outlook"]["kind"], r["outlook"]["location"]["states"]), ("in", "plfs", ["Karnataka"]))
        self.assertIn("Karnataka", out)

    def test_plfs_failure_stops_the_run(self):
        with mock.patch.object(rs.onet_mod, "Onet", FakeOnet), \
                mock.patch.object(plfs, "fetch_json", side_effect=FetchError("offline")):
            code, r, _, err = self.run_main(["--market", "in", "--location", "Pune"])
        self.assertEqual((code, r), (3, None))
        self.assertIn("STOPPED", err)

    def test_us_default_still_uses_bls(self):
        proj = {"growth_pct_10yr": 1.0, "annual_openings_thousands": 2.0, "source": "fixture"}
        with mock.patch.object(rs.onet_mod, "Onet", FakeOnet), \
                mock.patch.object(rs.bls_mod.Bls, "projections", return_value=proj), \
                mock.patch.object(plfs, "fetch_json", side_effect=AssertionError("PLFS called in US mode")):
            code, r, out, _ = self.run_main([])
        self.assertEqual((code, r["market"], r["outlook"]), (0, "us", proj))
        self.assertIn("BLS outlook (live)", out)


class TestMarketSnapshot(unittest.TestCase):
    """market_snapshot.py gets its outlook through jobdata/markets.py, like resume_score.py."""

    PROJ = {"growth_pct_10yr": 15.0, "annual_openings_thousands": 129.2, "median_wage": 133080.0, "source": "fixture"}

    def run_snapshot(self, args):
        import market_snapshot as ms
        with tempfile.TemporaryDirectory() as d:
            out = pathlib.Path(d) / "snap"
            buf = io.StringIO()
            with mock.patch.object(ms.onet_mod, "Onet", FakeOnet), contextlib.redirect_stdout(buf), \
                    contextlib.redirect_stderr(io.StringIO()):
                code = ms.main(["--roles", "software developer", "--out", str(out), *args])
            data = json.loads(out.with_suffix(".json").read_text()) if out.with_suffix(".json").exists() else None
        return code, data, buf.getvalue()

    def test_india_snapshot_uses_place_context_and_never_bls(self):
        import market_snapshot as ms
        with mock.patch.object(ms.bls_mod.Bls, "projections", side_effect=AssertionError("BLS called in India mode")), \
                mock.patch.object(plfs, "fetch_json", side_effect=recorded_get), \
                mock.patch.object(markets, "place_context", wraps=markets.place_context) as seam:
            code, _, md = self.run_snapshot(["--market", "in", "--location", "Bangalore"])
        self.assertEqual(code, 0)
        self.assertEqual(seam.call_args.args[1], "Bangalore")
        self.assertIn("Market snapshot, India", md)
        self.assertIn("Karnataka", md)

    def test_us_snapshot_uses_role_outlook_and_never_plfs(self):
        import market_snapshot as ms
        with mock.patch.object(ms.bls_mod.Bls, "projections", return_value=self.PROJ), \
                mock.patch.object(plfs, "fetch_json", side_effect=AssertionError("PLFS called in US mode")), \
                mock.patch.object(markets, "role_outlook", wraps=markets.role_outlook) as seam:
            code, _, md = self.run_snapshot([])
        self.assertEqual(code, 0)
        self.assertEqual(seam.call_args.args[1], "15-1252.00")
        self.assertIn("| Software Developers | 15-1252.00 | 15.0% | 129.2 | $133,080 |", md)

    def test_out_json_has_one_shape_for_every_market(self):
        import market_snapshot as ms
        with mock.patch.object(ms.bls_mod.Bls, "projections", return_value=self.PROJ):
            _, us, _ = self.run_snapshot([])
        with mock.patch.object(plfs, "fetch_json", side_effect=recorded_get):
            _, india, _ = self.run_snapshot(["--market", "in", "--location", "Bangalore"])
        for data in (us, india):
            self.assertEqual(set(data), {"market", "roles", "place_context"})
            self.assertEqual(set(data["roles"][0]), set(us["roles"][0]))
        self.assertEqual((us["market"], us["place_context"]), ("us", None))
        self.assertEqual((india["market"], india["place_context"]["kind"]), ("in", "plfs"))
        self.assertEqual(us["roles"][0]["median_wage"], 133080.0)

    def test_outlook_for_resume_reports_is_unchanged(self):
        bls = mock.Mock(projections=mock.Mock(return_value=self.PROJ))
        self.assertEqual(markets.outlook(markets.get("us"), "15-1252.00", bls=bls),
                         {"growth_pct_10yr": 15.0, "annual_openings_thousands": 129.2, "source": "fixture"})


class TestScoreAllMarket(unittest.TestCase):
    def test_market_and_location_are_saved_and_passed_to_step_1(self):
        import score_all as sa
        seen = []
        with tempfile.TemporaryDirectory() as d:
            shutil.copy(FIX / "india_resume.txt", d)
            with mock.patch.object(sa.resume_score, "main", side_effect=lambda argv: seen.append(argv) or 2), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                sa.main(["--dir", d, "--resume", "india_resume.txt", "--role", "software developer",
                         "--market", "in", "--location", "Pune"])
                sa.main(["--dir", d])  # second run: remembered
            saved = json.loads((pathlib.Path(d) / sa.SAVED).read_text())
        self.assertEqual((saved["market"], saved["location"]), ("in", "Pune"))
        for argv in seen:
            self.assertEqual(argv[argv.index("--market") + 1], "in")
            self.assertEqual(argv[argv.index("--location") + 1], "Pune")

    def runs(self, *argvs):
        """Run score_all once per argv in one folder. Returns (exit codes, step-1 argvs, saved settings)."""
        import score_all as sa
        seen, codes = [], []
        with tempfile.TemporaryDirectory() as d:
            shutil.copy(FIX / "india_resume.txt", d)
            with mock.patch.object(sa.resume_score, "main", side_effect=lambda argv: seen.append(argv) or 2), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                for argv in argvs:
                    codes.append(sa.main(["--dir", d, *argv]))
            path = pathlib.Path(d) / sa.SAVED
            saved = json.loads(path.read_text()) if path.exists() else None
        return codes, seen, saved

    FIRST = ["--resume", "india_resume.txt", "--role", "software developer", "--market", "in", "--location", "Bangalore"]

    def test_switching_back_to_us_drops_the_saved_location(self):
        codes, seen, saved = self.runs(self.FIRST, ["--market", "us"], [])
        self.assertEqual((saved["market"], "location" in saved), ("us", False))
        for argv in seen[1:]:  # the US runs and the remembered run after them
            self.assertEqual(argv[argv.index("--market") + 1], "us")
            self.assertNotIn("--location", argv)

    def test_the_same_market_again_keeps_the_location(self):
        _, seen, saved = self.runs(self.FIRST, ["--market", "india"])
        self.assertEqual((saved["market"], saved["location"]), ("in", "Bangalore"))
        self.assertEqual(seen[1][seen[1].index("--location") + 1], "Bangalore")

    def test_an_unknown_market_is_refused_and_not_saved(self):
        codes, seen, saved = self.runs(self.FIRST, ["--market", "uk"])
        self.assertEqual(codes[1], 2)
        self.assertEqual(len(seen), 1)  # the refused run never reached step 1
        self.assertEqual((saved["market"], saved["location"]), ("in", "Bangalore"))

    def test_an_unknown_market_on_the_first_run_writes_nothing(self):
        codes, seen, saved = self.runs(["--resume", "india_resume.txt", "--role", "software developer", "--market", "xx"])
        self.assertEqual((codes, seen, saved), ([2], [], None))


if __name__ == "__main__":
    unittest.main()
