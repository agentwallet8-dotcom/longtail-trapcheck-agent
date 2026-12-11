"""Mocked-network tests (no live calls). Run: python3 -m unittest discover -s tests -v"""
import io
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone

from trapcheck.agent import TrapCheckAgent, is_mint
from trapcheck.clients import CoinGeckoOnchain, SolanaRPC, parse_pool, parse_search_candidates
from trapcheck.mcp_server import MCPServer, TOOLS
from trapcheck.render import render_html, render_text
from trapcheck.scoring import holder_concentration, pool_age_hours, score_token

MINT = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"  # BONK mint (fixture id only)
NOW = datetime(2026, 12, 11, tzinfo=timezone.utc)


def pool_raw(reserve="500000", vol="200000", created="2024-01-01T00:00:00Z",
             pc24="2.5", buys=100, sells=90, fdv="1000000", name="BONK / SOL", base=MINT):
    return {"attributes": {
                "address": "PoolAddr1111111111111111111111111111111111", "name": name,
                "base_token_price_usd": "0.00001", "quote_token_price_usd": "60",
                "reserve_in_usd": reserve, "fdv_usd": fdv, "market_cap_usd": fdv,
                "pool_created_at": created,
                "volume_usd": {"h24": vol, "h1": "1000"},
                "price_change_percentage": {"h24": pc24, "h1": "0.1"},
                "transactions": {"h24": {"buys": buys, "sells": sells, "buyers": 80, "sellers": 70}}},
            "relationships": {
                "base_token": {"data": {"id": f"solana_{base}"}},
                "quote_token": {"data": {"id": "solana_So11111111111111111111111111111111111111112"}},
                "dex": {"data": {"id": "raydium"}}}}


class FakeOnchain:
    mode = "fake"
    def __init__(self, pools=None, search=None):
        self.pools = pools if pools is not None else {"data": [pool_raw()]}
        self.search = search or {"data": [pool_raw()]}
    def token_pools(self, mint, page=1):
        return self.pools
    def search_pools(self, query):
        return self.search


class FakeRPC:
    def __init__(self, info="clean", largest=None):
        self.info = info
        self.largest = largest if largest is not None else [
            {"address": "A" * 32, "amount": "5000000", "decimals": 5},
            {"address": "B" * 32, "amount": "3000000", "decimals": 5}]
    def mint_info(self, mint):
        if self.info == "clean":
            return {"mint_authority": None, "freeze_authority": None, "decimals": 5,
                    "supply_raw": "100000000", "is_initialized": True, "owner_program": "Tokenkeg"}
        if self.info == "live":
            return {"mint_authority": "Auth111", "freeze_authority": "Auth222", "decimals": 6,
                    "supply_raw": "100000000", "is_initialized": True, "owner_program": "Tokenkeg"}
        return self.info
    def largest_accounts(self, mint):
        return self.largest


def make_agent(onchain=None, rpc=None, watchlist=None):
    return TrapCheckAgent(onchain=onchain or FakeOnchain(), rpc=rpc or FakeRPC(),
                          watchlist_path=watchlist or os.path.join(tempfile.mkdtemp(), "wl.json"))


class TestParsing(unittest.TestCase):
    def test_is_mint(self):
        self.assertTrue(is_mint(MINT)); self.assertFalse(is_mint("BONK")); self.assertFalse(is_mint(""))
    def test_parse_pool_base(self):
        p = parse_pool(pool_raw(), MINT)
        self.assertEqual(p["reserve_usd"], 500000); self.assertTrue(p["token_is_base"])
        self.assertEqual(p["price_usd"], 0.00001); self.assertEqual(p["dex"], "raydium")
    def test_parse_pool_quote_side_price(self):
        p = parse_pool(pool_raw(base="OtherMint11111111111111111111111111111111"), MINT)
        self.assertFalse(p["token_is_base"]); self.assertEqual(p["price_usd"], 60)
        self.assertIsNone(p["fdv_usd"])  # FDV belongs to base token only
    def test_parse_search_candidates(self):
        c = parse_search_candidates({"data": [pool_raw()]})
        self.assertEqual(c[0]["symbol"], "BONK"); self.assertEqual(c[0]["mint"], MINT)
    def test_pool_age(self):
        self.assertAlmostEqual(pool_age_hours("2026-12-10T00:00:00Z", now=NOW), 24.0)
        self.assertIsNone(pool_age_hours(None)); self.assertIsNone(pool_age_hours("junk"))
    def test_concentration(self):
        c = holder_concentration([{"address": "A", "amount": "40"}, {"address": "B", "amount": "10"}], "100")
        self.assertEqual(c["top1_pct"], 40.0); self.assertEqual(c["top10_pct"], 50.0)
    def test_concentration_bad_supply(self):
        self.assertIsNone(holder_concentration([{"amount": "1"}], "0"))
        self.assertIsNone(holder_concentration([], "100"))


class TestScoring(unittest.TestCase):
    def clean(self):
        return {"mint_authority": None, "freeze_authority": None}
    def test_clean_token_go(self):
        s, v, f, hard = score_token(self.clean(), [parse_pool(pool_raw(), MINT)], None, now=NOW)
        self.assertEqual(v, "GO"); self.assertGreaterEqual(s, 75); self.assertEqual(hard, [])
    def test_live_authorities_deduct(self):
        info = {"mint_authority": "A", "freeze_authority": "B"}
        s, v, f, _ = score_token(info, [parse_pool(pool_raw(), MINT)], None, now=NOW)
        ids = {x["id"] for x in f}
        self.assertIn("mint_authority_live", ids); self.assertIn("freeze_authority_live", ids)
        self.assertLessEqual(s, 55)
    def test_no_pools_block(self):
        s, v, f, hard = score_token(self.clean(), [], None, now=NOW)
        self.assertEqual(v, "BLOCK"); self.assertTrue(hard)
    def test_missing_mint_block(self):
        s, v, f, hard = score_token(None, [parse_pool(pool_raw(), MINT)], None, now=NOW)
        self.assertEqual(v, "BLOCK")
    def test_dust_reserve_and_newborn(self):
        raw = pool_raw(reserve="200", vol="50", created="2026-12-10T23:30:00Z")
        s, v, f, _ = score_token({"mint_authority": "A", "freeze_authority": "B"},
                                 [parse_pool(raw, MINT)], None, now=NOW)
        self.assertEqual(v, "BLOCK")
        self.assertTrue({"reserve_dust", "pool_newborn", "volume_dead"} <= {x["id"] for x in f})
    def test_concentration_flags(self):
        conc = {"top1_pct": 55.0, "top10_pct": 90.0}
        s, v, f, _ = score_token(self.clean(), [parse_pool(pool_raw(), MINT)], conc, now=NOW)
        self.assertTrue({"top_holder_majority", "top10_concentrated"} <= {x["id"] for x in f})
    def test_churn_and_collapse(self):
        raw = pool_raw(reserve="10000", vol="500000", pc24="-90", buys=10, sells=100)
        s, v, f, _ = score_token(self.clean(), [parse_pool(raw, MINT)], None, now=NOW)
        self.assertTrue({"volume_churn", "price_collapse", "sell_pressure"} <= {x["id"] for x in f})
    def test_every_finding_cites_evidence(self):
        _, _, f, _ = score_token({"mint_authority": "A", "freeze_authority": None},
                                 [parse_pool(pool_raw(reserve="100"), MINT)], None, now=NOW)
        for x in f:
            self.assertTrue(x["evidence"]["source"]); self.assertIn("field", x["evidence"])


class TestAgent(unittest.TestCase):
    def test_check_mint_dossier(self):
        d = make_agent().check(MINT, now=NOW)
        self.assertEqual(d["verdict"], "GO"); self.assertEqual(d["mint"], MINT)
        self.assertEqual([t["tool"] for t in d["trace"]],
                         ["coingecko_onchain:token_pools", "solana_rpc:getAccountInfo",
                          "solana_rpc:getTokenLargestAccounts"])
    def test_check_ticker_resolves(self):
        d = make_agent().check("BONK", now=NOW)
        self.assertEqual(d["mint"], MINT); self.assertEqual(d["resolution"]["exact_symbol_matches"], 1)
    def test_check_unknown_ticker_blocks(self):
        d = make_agent(onchain=FakeOnchain(search={"data": []})).check("NOPE", now=NOW)
        self.assertEqual(d["verdict"], "BLOCK"); self.assertIsNone(d["mint"])
    def test_ticker_impostor_loses_to_broad_market(self):
        # Live-observed trap: fake "Bonk" 1 pool/$1.68M vs real BONK many pools.
        impostor = pool_raw(reserve="1679760", base="BonkUg9t46HnxF4erZzmnB4Ae6oEcDS4V66zqUoUhwWY")
        search = {"data": [impostor, pool_raw(reserve="180000"), pool_raw(reserve="188000"),
                           pool_raw(reserve="56000")]}
        d = make_agent(onchain=FakeOnchain(search=search)).check("BONK", now=NOW)
        self.assertEqual(d["mint"], MINT)
        self.assertTrue(d["resolution"]["impersonation_risk"])
        self.assertEqual(len(d["resolution"]["distinct_mints_for_ticker"]), 2)
    def test_plan_shapes(self):
        a = make_agent()
        self.assertEqual(a.plan(MINT)["input_kind"], "mint")
        self.assertEqual(a.plan("BONK")["input_kind"], "ticker")
    def test_watchlist_roundtrip_and_scan_no_alert(self):
        a = make_agent()
        self.assertTrue(a.watchlist_add(MINT)["added"])
        self.assertEqual(len(a.watchlist_list()), 1)
        scan = a.watchlist_scan()
        self.assertEqual(scan["alert_count"], 0)
        self.assertTrue(a.watchlist_remove(MINT)["removed"])
        self.assertEqual(a.watchlist_list(), [])
    def test_diff_authority_change(self):
        old = {"mint_authority": None, "freeze_authority": None, "verdict": "GO"}
        new = {"mint_authority": "NewAuth", "freeze_authority": None, "verdict": "CAUTION"}
        types = {x["type"] for x in TrapCheckAgent.diff_snapshots(old, new)}
        self.assertEqual(types, {"authority_change", "verdict_change"})
    def test_diff_liquidity_drop_and_volume_spike(self):
        old = {"reserve_usd": 100000, "volume_h24_usd": 1000, "price_usd": 1.0, "verdict": "GO"}
        new = {"reserve_usd": 50000, "volume_h24_usd": 9000, "price_usd": 1.1, "verdict": "GO"}
        types = {x["type"] for x in TrapCheckAgent.diff_snapshots(old, new)}
        self.assertEqual(types, {"liquidity_drop", "volume_spike"})
    def test_diff_quiet(self):
        snap = {"reserve_usd": 100000, "volume_h24_usd": 1000, "price_usd": 1.0, "verdict": "GO",
                "mint_authority": None, "freeze_authority": None}
        self.assertEqual(TrapCheckAgent.diff_snapshots(snap, dict(snap)), [])


class TestClientsAndMCP(unittest.TestCase):
    def test_keyless_mode(self):
        c = CoinGeckoOnchain(api_key="")
        self.assertEqual(c.mode, "geckoterminal-public-keyless"); self.assertEqual(c.headers, {})
    def test_demo_key_mode(self):
        seen = {}
        def transport(url, headers=None, payload=None):
            seen["url"], seen["headers"] = url, headers
            return {"data": []}
        c = CoinGeckoOnchain(api_key="TESTKEY", plan="demo", transport=transport)
        c.token_pools(MINT)
        self.assertIn("api.coingecko.com/api/v3/onchain", seen["url"])
        self.assertEqual(seen["headers"], {"x-cg-demo-api-key": "TESTKEY"})
    def test_rpc_mint_info_parse(self):
        def transport(url, headers=None, payload=None):
            return {"result": {"value": {"owner": "Tokenkeg", "data": {"parsed": {
                "type": "mint", "info": {"mintAuthority": None, "freezeAuthority": "F",
                                         "decimals": 6, "supply": "123", "isInitialized": True}}}}}}
        info = SolanaRPC(transport=transport).mint_info(MINT)
        self.assertIsNone(info["mint_authority"]); self.assertEqual(info["decimals"], 6)
    def test_rpc_error_raises(self):
        rpc = SolanaRPC(transport=lambda url, headers=None, payload=None: {"error": {"code": -1}})
        with self.assertRaises(RuntimeError):
            rpc.mint_info(MINT)
    def test_mcp_initialize_and_tools(self):
        srv = MCPServer(make_agent())
        init = srv.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertEqual(init["result"]["serverInfo"]["name"], "trapcheck-agent")
        tools = srv.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        self.assertEqual({t["name"] for t in tools["result"]["tools"]},
                         {"check_token", "watchlist_add", "watchlist_scan", "watchlist_list"})
    def test_mcp_check_token_call(self):
        srv = MCPServer(make_agent())
        out = srv.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                          "params": {"name": "check_token", "arguments": {"query": MINT}}})
        self.assertFalse(out["result"]["isError"])
        self.assertEqual(out["result"]["structuredContent"]["mint"], MINT)
    def test_mcp_unknown_tool_and_method(self):
        srv = MCPServer(make_agent())
        out = srv.handle({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                          "params": {"name": "nope", "arguments": {}}})
        self.assertTrue(out["result"]["isError"])
        self.assertIn("error", srv.handle({"jsonrpc": "2.0", "id": 5, "method": "bogus"}))
        self.assertIsNone(srv.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))
    def test_mcp_stdio_roundtrip(self):
        srv = MCPServer(make_agent())
        stdin = io.StringIO(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}) + "\n")
        stdout = io.StringIO()
        srv.serve(stdin=stdin, stdout=stdout)
        self.assertEqual(json.loads(stdout.getvalue())["id"], 1)


class TestRender(unittest.TestCase):
    def test_text_and_html(self):
        d = make_agent().check(MINT, now=NOW)
        self.assertIn("VERDICT: GO", render_text(d))
        page = render_html(d)
        self.assertIn("TrapCheck Agent dossier", page); self.assertIn("CoinGecko", page)
    def test_html_escapes(self):
        d = make_agent().check(MINT, now=NOW)
        d["query"] = "<script>alert(1)</script>"
        self.assertNotIn("<script>alert", render_html(d))


if __name__ == "__main__":
    unittest.main()
