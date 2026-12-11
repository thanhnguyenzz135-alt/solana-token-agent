import base64
import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import agent  # noqa: E402


def make_mint(mint_auth=True, freeze_auth=False, supply=1_000_000, decimals=6):
    raw = bytearray(82)
    struct.pack_into("<I", raw, 0, 1 if mint_auth else 0)
    struct.pack_into("<Q", raw, 36, supply)
    raw[44] = decimals
    raw[45] = 1
    struct.pack_into("<I", raw, 46, 1 if freeze_auth else 0)
    return base64.b64encode(bytes(raw)).decode()


class TestAddress(unittest.TestCase):
    def test_valid(self):
        self.assertTrue(agent.is_valid_solana_address(
            "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"))  # USDC mint
        self.assertTrue(agent.is_valid_solana_address(
            "11111111111111111111111111111111"))  # system program

    def test_invalid(self):
        for bad in ["", "hello", "0OIl" * 10, "EPjFWdd5", "a" * 60]:
            self.assertFalse(agent.is_valid_solana_address(bad), bad)


class TestMintParsing(unittest.TestCase):
    def test_authorities(self):
        m = agent.parse_mint_account(make_mint(True, True, 5_000, 9))
        self.assertTrue(m["mint_authority_present"])
        self.assertTrue(m["freeze_authority_present"])
        self.assertEqual(m["supply_raw"], 5_000)
        self.assertEqual(m["decimals"], 9)
        self.assertTrue(m["is_initialized"])

    def test_revoked(self):
        m = agent.parse_mint_account(make_mint(False, False))
        self.assertFalse(m["mint_authority_present"])
        self.assertFalse(m["freeze_authority_present"])


def base_onchain(**kw):
    d = {"is_token_mint": True, "is_initialized": True,
         "mint_authority_present": False, "freeze_authority_present": False,
         "largest_holders": [{"address": "a", "pct_of_supply": 5.0}],
         "recent_signatures": 10}
    d.update(kw)
    return d


GOOD_MARKET = {"sample_data": False, "market_cap_usd": 50_000_000,
               "volume_24h_usd": 5_000_000, "price_change_24h_pct": 2.0}


class TestScoring(unittest.TestCase):
    def test_clean_token_low_risk(self):
        r = agent.score_token(base_onchain(), GOOD_MARKET)
        self.assertEqual(r["risk_score"], 0)
        self.assertIn("LOWER", r["verdict"])

    def test_authorities_flagged(self):
        r = agent.score_token(base_onchain(mint_authority_present=True,
                                           freeze_authority_present=True),
                              GOOD_MARKET)
        self.assertEqual(r["risk_score"], 35)
        titles = [f["title"] for f in r["flags"]]
        self.assertTrue(any("Mint authority" in t for t in titles))
        self.assertTrue(any("Freeze authority" in t for t in titles))

    def test_whale_concentration(self):
        holders = [{"address": "w", "pct_of_supply": 60.0}] + \
                  [{"address": str(i), "pct_of_supply": 3.0} for i in range(9)]
        r = agent.score_token(base_onchain(largest_holders=holders), GOOD_MARKET)
        self.assertGreaterEqual(r["risk_score"], 35)  # 25 whale + 10 top10
        self.assertIn(r["verdict"], ("ELEVATED RISK", "HIGH RISK"))

    def test_sample_market_skips_market_checks(self):
        r = agent.score_token(base_onchain(), dict(agent.SAMPLE_MARKET))
        self.assertEqual(r["risk_score"], 0)
        self.assertTrue(any(f["level"] == "info" for f in r["flags"]))

    def test_tiny_mcap_and_crash(self):
        market = {"sample_data": False, "market_cap_usd": 50_000,
                  "volume_24h_usd": 100, "price_change_24h_pct": -70.0}
        r = agent.score_token(base_onchain(), market)
        self.assertEqual(r["risk_score"], 15 + 8 + 12)

    def test_score_capped_at_100(self):
        holders = [{"address": "w", "pct_of_supply": 95.0}]
        r = agent.score_token(
            base_onchain(mint_authority_present=True, freeze_authority_present=True,
                         is_initialized=False, largest_holders=holders,
                         recent_signatures=0),
            {"sample_data": False, "market_cap_usd": 1_000,
             "volume_24h_usd": 1, "price_change_24h_pct": 90.0})
        self.assertLessEqual(r["risk_score"], 100)
        self.assertEqual(r["verdict"], "HIGH RISK")

    def test_non_mint_flagged(self):
        r = agent.score_token(base_onchain(is_token_mint=False,
                                           owner_program="11111111111111111111111111111111"),
                              GOOD_MARKET)
        self.assertGreaterEqual(r["risk_score"], 40)


if __name__ == "__main__":
    unittest.main()
