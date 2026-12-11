import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from agent.analyze import sample_report
from agent.risk import concentration_shares, grade_for, score_token
from agent.solana import is_valid_mint


class TestConcentration(unittest.TestCase):
    def test_shares(self):
        c = concentration_shares([50, 30, 20], 100)
        self.assertAlmostEqual(c["top1"], 0.5)
        self.assertAlmostEqual(c["top5"], 1.0)
        self.assertAlmostEqual(c["top10"], 1.0)

    def test_no_accounts_is_unknown_not_zero(self):
        self.assertEqual(concentration_shares([], 100), {"top1": None, "top5": None, "top10": None})

    def test_zero_supply(self):
        self.assertEqual(concentration_shares([1], 0), {"top1": None, "top5": None, "top10": None})

    def test_unsorted_input(self):
        c = concentration_shares([10, 90], 100)
        self.assertAlmostEqual(c["top1"], 0.9)


class TestScoring(unittest.TestCase):
    def base(self, **kw):
        defaults = dict(
            mint_authority=None, freeze_authority=None,
            concentration={"top1": 0.05, "top5": 0.15, "top10": 0.25},
            liquidity_usd=5_000_000, volume_24h_usd=1_000_000,
            market_cap_usd=100_000_000, fdv_usd=100_000_000,
            price_change_24h_pct=2.0,
        )
        defaults.update(kw)
        return score_token(**defaults)

    def test_clean_token_low(self):
        r = self.base()
        self.assertEqual(r.score, 0)
        self.assertEqual(r.grade, "Low")
        self.assertEqual(r.flags, [])

    def test_active_authorities(self):
        r = self.base(mint_authority="Auth111", freeze_authority="Auth222")
        self.assertEqual(r.score, 45)
        self.assertEqual(r.grade, "High")
        codes = {f.code for f in r.flags}
        self.assertIn("mint_authority_active", codes)
        self.assertIn("freeze_authority_active", codes)

    def test_concentration_and_liquidity(self):
        r = self.base(
            concentration={"top1": 0.6, "top5": 0.85, "top10": 0.9},
            liquidity_usd=5_000,
        )
        self.assertGreaterEqual(r.score, 25 + 15 + 20)
        self.assertIn(r.grade, ("High", "Critical"))

    def test_score_capped_at_100(self):
        r = self.base(
            mint_authority="A", freeze_authority="B",
            concentration={"top1": 0.9, "top5": 0.99, "top10": 1.0},
            liquidity_usd=100, volume_24h_usd=10_000_000,
            market_cap_usd=100_000, fdv_usd=50_000_000,
            price_change_24h_pct=200.0,
        )
        self.assertEqual(r.score, 100)
        self.assertEqual(r.grade, "Critical")

    def test_missing_data_no_false_flags(self):
        r = self.base(liquidity_usd=None, volume_24h_usd=None,
                      market_cap_usd=None, fdv_usd=None, price_change_24h_pct=None,
                      concentration={"top1": None, "top5": None, "top10": None},
                      unverifiable=["x"])
        self.assertEqual(r.score, 0)
        self.assertEqual(r.unverifiable, ["x"])

    def test_grade_boundaries(self):
        self.assertEqual(grade_for(19), "Low")
        self.assertEqual(grade_for(20), "Moderate")
        self.assertEqual(grade_for(45), "High")
        self.assertEqual(grade_for(70), "Critical")


class TestMintValidation(unittest.TestCase):
    def test_valid(self):
        self.assertTrue(is_valid_mint("EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"))

    def test_invalid(self):
        self.assertFalse(is_valid_mint("not a mint!!"))
        self.assertFalse(is_valid_mint(""))
        self.assertFalse(is_valid_mint("0OIl" * 10))  # non-base58 chars


class TestSampleReport(unittest.TestCase):
    def test_sample_is_labelled(self):
        d = sample_report()
        self.assertTrue(d["sample"])
        self.assertIn("SAMPLE", d["market"]["source"])
        self.assertGreater(d["risk"]["score"], 0)


if __name__ == "__main__":
    unittest.main()
