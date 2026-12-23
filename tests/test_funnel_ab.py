"""Run with: python3 -m pytest -q   (or python3 -m unittest discover tests)"""
import json
import math
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import funnel_ab as fa  # noqa: E402
import make_data  # noqa: E402

PLAN = {"name": "t", "baseline": 0.2, "mde": 0.04, "alpha": 0.05, "power": 0.8,
        "split_b": 0.5, "planned_end": 14}


class StatsMatchKnownValues(unittest.TestCase):
    """Reference values from standard normal tables and worked textbook examples."""

    def test_erfc_matches_the_standard_library(self):
        for x in [-3, -1.5, -0.2, 0, 0.3, 1, 2.2, 4, 6]:
            self.assertAlmostEqual(fa.erfc(x), math.erfc(x), delta=2e-7 * max(1, math.erfc(x)))

    def test_normal_cdf(self):
        self.assertAlmostEqual(fa.norm_cdf(1.96), 0.9750021, places=6)
        self.assertAlmostEqual(fa.norm_cdf(0), 0.5, places=7)
        self.assertAlmostEqual(fa.norm_cdf(-1.645), 0.0499849, places=6)

    def test_normal_quantiles(self):
        self.assertAlmostEqual(fa.norm_ppf(0.975), 1.959964, places=6)
        self.assertAlmostEqual(fa.norm_ppf(0.8), 0.841621, places=6)
        self.assertAlmostEqual(fa.norm_ppf(0.001), -3.090232, places=6)
        self.assertAlmostEqual(fa.norm_ppf(0.999), 3.090232, places=6)

    def test_sample_size_matches_the_formula_worked_by_hand(self):
        # (1.959964 + 0.841621)^2 * (0.10*0.90 + 0.125*0.875) / 0.025^2 = 2503.8, round up
        self.assertEqual(fa.sample_size(0.10, 0.025), 2504)
        self.assertEqual(fa.sample_size(0.20, 0.04), 1680)

    def test_power_at_planned_size_is_the_planned_power(self):
        n = fa.sample_size(0.2, 0.04)
        self.assertAlmostEqual(fa.power_at(n, 0.2, 0.04), 0.8, places=2)
        self.assertLess(fa.power_at(n // 4, 0.2, 0.04), 0.3)

    def test_two_proportion_z_test(self):
        # 200/1000 vs 250/1000: pooled p 0.225, z 2.677, two-sided p 0.0074
        r = fa.two_proportion_test(1000, 200, 1000, 250)
        self.assertAlmostEqual(r["z"], 2.6774, places=3)
        self.assertAlmostEqual(r["p_value"], 0.00742, places=4)
        self.assertAlmostEqual(r["ci_low"], 0.0136, places=3)
        self.assertAlmostEqual(r["ci_high"], 0.0864, places=3)
        self.assertAlmostEqual(r["relative_lift"], 0.25)

    def test_sample_ratio_mismatch(self):
        # 1150 vs 950 against 50/50: chi-square 19.05, p 1.3e-5
        r = fa.srm_test(1150, 950)
        self.assertAlmostEqual(r["chi2"], 19.0476, places=3)
        self.assertAlmostEqual(r["p_value"], 1.27e-5, delta=0.02e-5)
        self.assertGreater(fa.srm_test(1010, 990)["p_value"], 0.5)


class ReadoutRules(unittest.TestCase):
    def arms(self, n_a, x_a, n_b, x_b, last=14):
        return {"n_a": n_a, "x_a": x_a, "n_b": n_b, "x_b": x_b, "last_assigned": last}

    def test_clear_win_at_full_size_ships(self):
        self.assertEqual(fa.readout(self.arms(1800, 360, 1800, 450), PLAN)["verdict"], "SHIP")

    def test_clear_loss_keeps_control(self):
        self.assertEqual(fa.readout(self.arms(1800, 450, 1800, 360), PLAN)["verdict"], "KEEP A")

    def test_flat_result_at_full_size_has_no_winner(self):
        self.assertEqual(fa.readout(self.arms(1800, 360, 1800, 365), PLAN)["verdict"], "NO WINNER")

    def test_big_lift_on_too_few_users_is_unsure(self):
        r = fa.readout(self.arms(300, 60, 300, 90), PLAN)
        self.assertLess(r["p_value"], 0.05)  # it looks like a win...
        self.assertEqual(r["verdict"], "UNSURE")  # ...but the test was too small to trust

    def test_early_stop_is_blocked_even_when_significant(self):
        r = fa.readout(self.arms(600, 120, 600, 170, last=5), PLAN)
        self.assertLess(r["p_value"], 0.01)
        self.assertEqual(r["verdict"], "BLOCK")
        self.assertIn("Stopped on day 5", r["why"])

    def test_split_mismatch_beats_everything_else(self):
        r = fa.readout(self.arms(2000, 400, 1600, 400), PLAN)
        self.assertEqual(r["verdict"], "BLOCK")
        self.assertIn("Sample ratio mismatch", r["why"])

    def test_peeking_inflates_false_wins_and_every_early_stop_is_blocked(self):
        sim = fa.peeking_sim(runs=300, seed=3)
        self.assertGreater(sim["peeking_false_wins"], 2.5 * sim["full_plan_false_wins"])
        self.assertEqual(sim["early_stops_blocked"], sim["early_stops"])


class SampleDatabase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.n_users, cls.n_events = make_data.build(cls.tmp / "app.db")
        cls.db = fa.connect(cls.tmp / "app.db")

    @classmethod
    def tearDownClass(cls):
        cls.db.close()
        shutil.rmtree(cls.tmp)

    def test_data_is_the_promised_size(self):
        self.assertTrue(5500 < self.n_users < 6500)
        self.assertTrue(18000 < self.n_events < 23000)

    def test_funnel_steps_only_shrink(self):
        for row in fa.query(self.db, "02_funnel_by_week.sql"):
            self.assertTrue(row["signups"] >= row["activated"] >= row["trial"] >= row["paid"])

    def test_segment_and_week_funnels_add_up_to_the_same_total(self):
        weeks = fa.query(self.db, "02_funnel_by_week.sql")
        segments = fa.query(self.db, "03_funnel_by_segment.sql")
        self.assertEqual(len(weeks), 12)
        self.assertEqual(sum(r["signups"] for r in weeks), sum(r["signups"] for r in segments), self.n_users)

    def test_each_sample_test_gets_its_expected_verdict(self):
        verdicts = {r["experiment"]: r["verdict"] for r in fa.all_readouts(self.db)}
        self.assertEqual(verdicts, {"pricing_page_v2": "SHIP", "onboarding_checklist": "NO WINNER",
                                    "trial_length_21d": "BLOCK", "signup_copy_b": "BLOCK",
                                    "welcome_email_nudge": "UNSURE"})

    def test_published_results_file_matches_a_fresh_run(self):
        saved = json.loads((ROOT / "examples/results.json").read_text())
        self.assertEqual(saved["readouts"], json.loads(json.dumps(fa.all_readouts(self.db))))


@unittest.skipUnless(shutil.which("node"), "Node isn't installed")
class BrowserVersion(unittest.TestCase):
    def test_javascript_readout_gives_the_same_answers(self):
        script = ("const {readout}=require('./readout.js'),r=require('./examples/results.json');"
                  "console.log(JSON.stringify(r.plans.map(p=>readout(r.arms[p.name],p,r.srm_alpha))))")
        out = subprocess.run(["node", "-e", script], cwd=ROOT, capture_output=True, text=True, check=True)
        saved = json.loads((ROOT / "examples/results.json").read_text())
        for js, py in zip(json.loads(out.stdout), saved["readouts"]):
            with self.subTest(py["experiment"]):
                self.assertEqual(js["verdict"], py["verdict"])
                self.assertEqual(js["why"], py["why"])
                for key in ("need_per_arm", "have_per_arm", "power", "diff", "ci_low", "ci_high", "p_value"):
                    self.assertAlmostEqual(js[key], py[key], places=6)

    def test_javascript_stats_match_python(self):
        script = ("const s=require('./readout.js');console.log(JSON.stringify([s.normPpf(0.975),s.normCdf(1.3),"
                  "s.sampleSize(0.1,0.025),s.twoProportionTest(1000,200,1000,250).p_value,s.srmTest(1150,950).p_value]))")
        out = json.loads(subprocess.run(["node", "-e", script], cwd=ROOT, capture_output=True, text=True, check=True).stdout)
        py = [fa.norm_ppf(0.975), fa.norm_cdf(1.3), fa.sample_size(0.1, 0.025),
              fa.two_proportion_test(1000, 200, 1000, 250)["p_value"], fa.srm_test(1150, 950)["p_value"]]
        for a, b in zip(out, py):
            self.assertAlmostEqual(a, b, places=12)


class CommandLine(unittest.TestCase):
    def test_unknown_command_prints_help(self):
        done = subprocess.run([sys.executable, "funnel_ab.py", "nope"], cwd=ROOT, capture_output=True, text=True)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("readout", done.stderr)


if __name__ == "__main__":
    unittest.main()
