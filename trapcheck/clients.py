"""Data clients: CoinGecko onchain (GeckoTerminal) + Solana JSON-RPC.

Keyless by default via GeckoTerminal's public API (CoinGecko's onchain
data product). If COINGECKO_API_KEY is set, the same onchain endpoints
are called through the CoinGecko API instead:
  COINGECKO_PLAN=demo -> https://api.coingecko.com/api/v3/onchain  (x-cg-demo-api-key)
  COINGECKO_PLAN=pro  -> https://pro-api.coingecko.com/api/v3/onchain (x-cg-pro-api-key)
Stdlib only. Transport is injectable for tests.
"""
import json
import os
import urllib.parse
import urllib.request

GT_BASE = "https://api.geckoterminal.com/api/v2"
CG_DEMO_BASE = "https://api.coingecko.com/api/v3/onchain"
CG_PRO_BASE = "https://pro-api.coingecko.com/api/v3/onchain"
DEFAULT_RPC = "https://api.mainnet-beta.solana.com"


def _http_json(url, headers=None, payload=None, timeout=20, retries=3):
    """GET/POST JSON with backoff on 429/5xx/transient disconnects
    (public Solana RPC rate-limits getTokenLargestAccounts hard)."""
    import time
    import urllib.error
    data = json.dumps(payload).encode() if payload is not None else None
    last = None
    for attempt in range(retries):
        req = urllib.request.Request(url, data=data, headers={
            "Accept": "application/json",
            "User-Agent": "trapcheck-agent/1.0",
            **({"Content-Type": "application/json"} if data else {}),
            **(headers or {}),
        })
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            last = exc
            if exc.code not in (429, 500, 502, 503, 504) or attempt == retries - 1:
                raise
        except (urllib.error.URLError, ConnectionError, TimeoutError) as exc:
            last = exc
            if attempt == retries - 1:
                raise
        time.sleep(2 * (attempt + 1))
    raise last


class CoinGeckoOnchain:
    """CoinGecko onchain pool data for Solana (keyless GeckoTerminal default)."""

    def __init__(self, api_key=None, plan=None, transport=None):
        self.api_key = api_key if api_key is not None else os.environ.get("COINGECKO_API_KEY", "")
        self.plan = (plan or os.environ.get("COINGECKO_PLAN", "demo")).lower()
        self.transport = transport or _http_json
        if self.api_key:
            self.base = CG_PRO_BASE if self.plan == "pro" else CG_DEMO_BASE
            self.headers = {f"x-cg-{'pro' if self.plan == 'pro' else 'demo'}-api-key": self.api_key}
            self.mode = f"coingecko-api-{self.plan}"
        else:
            self.base = GT_BASE
            self.headers = {}
            self.mode = "geckoterminal-public-keyless"

    def _get(self, path):
        return self.transport(self.base + path, headers=self.headers)

    def token_pools(self, mint, page=1):
        q = urllib.parse.quote(mint, safe="")
        return self._get(f"/networks/solana/tokens/{q}/pools?page={page}")

    def search_pools(self, query):
        q = urllib.parse.quote(query, safe="")
        return self._get(f"/search/pools?query={q}&network=solana")

    def trending_pools(self, page=1):
        return self._get(f"/networks/solana/trending_pools?page={page}")


class SolanaRPC:
    def __init__(self, url=None, transport=None):
        self.url = url or os.environ.get("SOLANA_RPC_URL", DEFAULT_RPC)
        self.transport = transport or _http_json
        self._id = 0

    def call(self, method, params):
        self._id += 1
        out = self.transport(self.url, payload={
            "jsonrpc": "2.0", "id": self._id, "method": method, "params": params})
        if isinstance(out, dict) and out.get("error"):
            raise RuntimeError(f"RPC {method} error: {out['error']}")
        return out.get("result") if isinstance(out, dict) else None

    def mint_info(self, mint):
        """Parsed mint account: authorities, decimals, supply. None if absent."""
        res = self.call("getAccountInfo", [mint, {"encoding": "jsonParsed"}])
        value = (res or {}).get("value")
        if not value:
            return None
        parsed = (value.get("data") or {}).get("parsed") or {}
        if parsed.get("type") != "mint":
            return {"not_a_mint": True, "owner": value.get("owner")}
        info = parsed.get("info") or {}
        return {
            "mint_authority": info.get("mintAuthority"),
            "freeze_authority": info.get("freezeAuthority"),
            "decimals": info.get("decimals"),
            "supply_raw": info.get("supply"),
            "is_initialized": info.get("isInitialized"),
            "owner_program": value.get("owner"),
        }

    def largest_accounts(self, mint):
        res = self.call("getTokenLargestAccounts", [mint])
        return (res or {}).get("value") or []


def _f(v):
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def parse_pool(raw, mint):
    """Normalize one GeckoTerminal/CoinGecko-onchain pool object for `mint`."""
    a = raw.get("attributes") or {}
    rel = raw.get("relationships") or {}
    def rel_mint(key):
        rid = ((rel.get(key) or {}).get("data") or {}).get("id") or ""
        return rid.split("_", 1)[1] if "_" in rid else rid
    base_mint, quote_mint = rel_mint("base_token"), rel_mint("quote_token")
    is_base = base_mint == mint
    price = _f(a.get("token_price_usd"))
    if price is None:
        price = _f(a.get("base_token_price_usd") if is_base else a.get("quote_token_price_usd"))
    vol = a.get("volume_usd") or {}
    tx = (a.get("transactions") or {}).get("h24") or {}
    pc = a.get("price_change_percentage") or {}
    return {
        "address": a.get("address"),
        "name": a.get("name"),
        "dex": ((rel.get("dex") or {}).get("data") or {}).get("id"),
        "base_mint": base_mint, "quote_mint": quote_mint, "token_is_base": is_base,
        "price_usd": price,
        "reserve_usd": _f(a.get("reserve_in_usd")),
        "volume_h24_usd": _f(vol.get("h24")),
        "volume_h1_usd": _f(vol.get("h1")),
        "fdv_usd": _f(a.get("fdv_usd")) if is_base else None,
        "market_cap_usd": _f(a.get("market_cap_usd")) if is_base else None,
        "pool_created_at": a.get("pool_created_at"),
        "price_change_h24_pct": _f(pc.get("h24")),
        "price_change_h1_pct": _f(pc.get("h1")),
        "buys_h24": tx.get("buys"), "sells_h24": tx.get("sells"),
        "buyers_h24": tx.get("buyers"), "sellers_h24": tx.get("sellers"),
    }


def parse_search_candidates(raw):
    """Ticker-search candidates: exact left-hand symbol matches first."""
    out = []
    for item in (raw or {}).get("data") or []:
        a = item.get("attributes") or {}
        rel = item.get("relationships") or {}
        rid = ((rel.get("base_token") or {}).get("data") or {}).get("id") or ""
        mint = rid.split("_", 1)[1] if "_" in rid else ""
        name = a.get("name") or ""
        symbol = name.split("/")[0].strip() if "/" in name else name.strip()
        out.append({"symbol": symbol, "mint": mint, "pool": a.get("address"),
                    "pool_name": name, "reserve_usd": _f(a.get("reserve_in_usd"))})
    return out
