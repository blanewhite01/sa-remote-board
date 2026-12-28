import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pipeline import eligibility, hours, llm, pay, run  # noqa: E402


class EligibilityTests(unittest.TestCase):
    def label(self, title, text, loc=""):
        return eligibility.classify(title, text, loc).label

    def test_us_only_excluded(self):
        self.assertEqual(self.label("VA", "This is a US only role.", ""), "Excluded")
        self.assertEqual(self.label("VA", "Must be authorized to work in the United States.", ""), "Excluded")
        self.assertEqual(self.label("VA", "Great job", "USA Only"), "Excluded")

    def test_latam_location_excluded(self):
        self.assertEqual(self.label("SDR", "Outbound sales", "LATAM"), "Excluded")

    def test_worldwide_open(self):
        self.assertEqual(self.label("Writer", "Open to candidates worldwide.", ""), "Open")
        self.assertEqual(self.label("Writer", "Blog posts", "Worldwide"), "Open")
        self.assertEqual(self.label("Agent", "We hire in South Africa.", ""), "Open")

    def test_contractor_only_is_likely(self):
        self.assertEqual(self.label("Dev", "We pay each contractor by invoice.", ""), "Likely")

    def test_no_signal_unclear(self):
        self.assertEqual(self.label("Writer", "Write articles.", ""), "Unclear")

    def test_hard_exclusion_beats_open_signal(self):
        self.assertEqual(self.label("Dev", "Worldwide team, but US citizens only for this role.", ""), "Excluded")
        self.assertEqual(self.label("Engineer (TS/SCI)", "Must be a U.S. Citizen.", "Anywhere in the World"), "Excluded")

    def test_soft_conflict_unclear(self):
        self.assertEqual(self.label("AE", "Benefits for eligible US-based employees.", "Anywhere in the World"), "Unclear")

    def test_pronoun_us_not_flagged(self):
        self.assertNotEqual(self.label("Writer", "Join us only if you love writing.", ""), "Excluded")

    def test_evidence_is_quoted(self):
        v = eligibility.classify("Writer", "Open to candidates worldwide.", "")
        self.assertIn("worldwide", v.evidence.lower())

    def test_scam_flags(self):
        self.assertTrue(eligibility.scam_flags("Clerk", "You must pay a registration fee."))
        self.assertFalse(eligibility.scam_flags("Clerk", "Process invoices."))


class RegressionFromLiveRun(unittest.TestCase):
    """Cases taken from the first live run, where the rules were too generous."""

    def label(self, title, text, loc=""):
        return eligibility.classify(title, text, loc).label

    def test_region_in_title_conflicts_with_open_location(self):
        self.assertEqual(self.label("Lifecycle CRM Lead EU", "Join our team.", "Anywhere in the World"), "Unclear")
        self.assertEqual(self.label("Support Rep (US-REMOTE)", "Help customers.", "Anywhere in the World"), "Excluded")
        self.assertEqual(self.label("Assistant Manager - Western Europe", "Grow accounts.", "Anywhere in the World"), "Unclear")

    def test_restrictive_location_beats_boilerplate(self):
        text = "We serve customers worldwide and allow work from anywhere for up to 8 weeks."
        self.assertEqual(self.label("Program Manager", text, "US Only"), "Excluded")
        self.assertEqual(self.label("Program Manager", text, "Canada Only"), "Excluded")

    def test_worldwide_boilerplate_is_not_open(self):
        self.assertEqual(self.label("Trainer", "We help customers worldwide grow.", ""), "Unclear")

    def test_african_country_names_do_not_match_africa(self):
        self.assertEqual(eligibility.classify_location("Central African Republic, Chad"), "excluded")
        self.assertEqual(eligibility.classify_location("Kenya, South Africa, Nigeria"), "open")

    def test_deel_is_a_weak_open_signal(self):
        self.assertEqual(self.label("Editor", "Engaged as an international contractor through Deel.", ""), "Likely")

    def test_trading_coaching_schemes_flagged(self):
        self.assertTrue(eligibility.scam_flags("Forex Trader", "Firm Capital + 1:1 Coaching, profit sharing"))
        self.assertTrue(eligibility.scam_flags("CSR", "Work from home CSR needed urgently"))


class PayPhraseTests(unittest.TestCase):
    def test_title_range_with_k(self):
        p = pay.parse_pay_phrase("AI Drama Creative Strategist - $3K-$10K/mo Base + % of Ad Spend")
        self.assertEqual((p["low"], p["high"], p["period"]), (3000, 10000, "month"))

    def test_address_numbers_ignored(self):
        self.assertIsNone(pay.parse_pay_phrase("Headquarters: 1111B S Governors Ave, #80212 Dover, DE 19904, United States"))

    def test_up_to_hourly(self):
        p = pay.parse_pay_phrase("Biophysics Researcher | Up to $110/hr")
        self.assertEqual((p["high"], p["period"]), (110, "hour"))

    def test_k_on_last_number_only(self):
        p = pay.parse_salary_text("$80-110k")
        self.assertEqual((p["low"], p["high"], p["period"]), (80000, 110000, "year"))

    def test_implausible_pay_dropped(self):
        self.assertIsNone(pay.enrich({"low": 0.3, "high": 0.31, "period": "hour", "currency": "USD"}, 18, 30))
        self.assertIsNone(pay.enrich({"low": 80, "high": 110, "period": "year", "currency": "USD"}, 18, 30))


class ZarPayTests(unittest.TestCase):
    def test_zar_pay_nets_without_fx(self):
        e = pay.enrich({"low": 40000, "high": 40000, "period": "month", "currency": "ZAR"}, 18, 30)
        self.assertEqual(e["net_zar_low"], round(pay.net_from_zar(40000)))
        self.assertEqual(e["usd_month_low"], round(40000 / 18))

    def test_zar_detected(self):
        self.assertEqual(pay.parse_salary_text("R35,000 per month")["currency"], "ZAR")

    def test_wide_band_collapses_to_low(self):
        e = pay.enrich({"low": 52000, "high": 353000, "period": "year", "currency": "USD"}, 18, 30)
        self.assertEqual(e["high"], 52000)


class LlmParseTests(unittest.TestCase):
    prior = eligibility.Verdict("Unclear")

    def test_valid_reply(self):
        text = "We welcome applicants from any country."
        v = llm.parse_reply('{"label":"Open","evidence":"applicants from any country"}', text, self.prior)
        self.assertEqual((v.label, v.method), ("Open", "llm"))

    def test_fabricated_quote_downgraded(self):
        v = llm.parse_reply('{"label":"Open","evidence":"Africa is welcome"}', "Nothing here", self.prior)
        self.assertEqual(v.label, "Likely")
        self.assertEqual(v.evidence, "")

    def test_bad_json_keeps_prior(self):
        self.assertIs(llm.parse_reply("no json", "text", self.prior), self.prior)

    def test_unknown_label_keeps_prior(self):
        self.assertIs(llm.parse_reply('{"label":"Maybe"}', "text", self.prior), self.prior)


class PayTests(unittest.TestCase):
    def test_sars_tax_matches_hand_calculation(self):
        self.assertAlmostEqual(pay.sars_tax(432_000), 79_192, delta=1)
        self.assertEqual(pay.sars_tax(90_000), 0)

    def test_net_monthly(self):
        self.assertAlmostEqual(pay.net_monthly_zar(2000, 18), 29_401, delta=2)

    def test_parse_hourly_range(self):
        p = pay.parse_salary_text("$25-35/hour")
        self.assertEqual((p["low"], p["high"], p["period"], p["currency"]), (25, 35, "hour", "USD"))

    def test_parse_k_year(self):
        p = pay.parse_salary_text("$80k - $100k")
        self.assertEqual((p["low"], p["high"], p["period"]), (80000, 100000, "year"))

    def test_parse_month(self):
        p = pay.parse_salary_text("$1,200 - $1,600 per month")
        self.assertEqual((p["low"], p["high"], p["period"]), (1200, 1600, "month"))

    def test_euro_not_converted(self):
        e = pay.enrich(pay.parse_salary_text("EUR 2,000 per month"), 18, 30)
        self.assertEqual(e["currency"], "EUR")
        self.assertIsNone(e["net_zar_low"])

    def test_no_pay(self):
        self.assertIsNone(pay.parse_salary_text("Competitive salary"))
        self.assertIsNone(pay.parse_salary_text(""))

    def test_hourly_to_monthly(self):
        e = pay.enrich({"low": 20, "high": 20, "period": "hour", "currency": "USD"}, 18, 30)
        self.assertEqual(e["usd_month_low"], 2600)


class HoursTests(unittest.TestCase):
    winter = date(2026, 1, 15)  # US standard time, so New York is UTC-5

    def test_est_range_to_sast(self):
        h = hours.detect("Hours: 9am-5pm EST", self.winter)
        self.assertEqual((h["mode"], h["sast"], h["late"]), ("fixed", "16:00-00:00", True))

    def test_bare_range(self):
        h = hours.detect("Core hours 9-5 PT", self.winter)
        self.assertEqual(h["sast"], "19:00-03:00")

    def test_cet_range(self):
        h = hours.detect("Core hours 10am-6pm CET", self.winter)
        self.assertEqual(h["sast"], "11:00-19:00")
        self.assertFalse(h["late"])

    def test_overlap_and_flexible(self):
        self.assertEqual(hours.detect("4 hours of overlap with the team", self.winter)["mode"], "overlap")
        self.assertEqual(hours.detect("Fully asynchronous", self.winter)["mode"], "flexible")

    def test_unspecified(self):
        self.assertEqual(hours.detect("Great role", self.winter)["mode"], "unspecified")


class EndToEndTests(unittest.TestCase):
    def test_offline_run(self):
        fixture = ROOT / "tests" / "fixtures" / "sample_listings.json"
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "jobs.json"
            code = run.main(["--offline", str(fixture), "--out", str(out), "--no-llm"])
            self.assertEqual(code, 0)
            data = json.loads(out.read_text(encoding="utf-8"))
        self.assertTrue(data["meta"]["sample"])
        labels = {j["id"]: j["eligibility"]["label"] for j in data["jobs"]}
        self.assertNotIn("sample:4", labels)  # US only
        self.assertNotIn("sample:5", labels)  # US-based only
        self.assertNotIn("sample:8", labels)  # LATAM
        self.assertEqual(labels["sample:1"], "Open")
        self.assertEqual(labels["sample:2"], "Open")
        self.assertEqual(labels["sample:3"], "Likely")
        self.assertEqual(labels["sample:6"], "Unclear")
        self.assertTrue(next(j for j in data["jobs"] if j["id"] == "sample:9")["flags"])
        job1 = next(j for j in data["jobs"] if j["id"] == "sample:1")
        self.assertEqual(job1["pay"]["usd_month_low"], 3250)
        self.assertEqual(job1["category"], "AI training")
        self.assertEqual(data["meta"]["counts"]["Excluded"], 3)

    def test_missing_offline_file(self):
        self.assertEqual(run.main(["--offline", "/nonexistent.json", "--out", "/tmp/x.json"]), 2)

    def test_dedupe(self):
        a = {"title": "Dev", "company": "X", "url": "https://a"}
        b = {"title": "dev", "company": "x", "url": "https://b"}
        self.assertEqual(len(run.dedupe([a, b])), 1)


if __name__ == "__main__":
    unittest.main()
