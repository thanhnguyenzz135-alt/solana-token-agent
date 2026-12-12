"""Solana Token Due-Diligence Agent core.

Read-only research tool. No trading, no custody, no private keys.
Data sources:
  - Solana mainnet JSON-RPC (public endpoint by default)
  - CoinGecko API (Analyst/pro key via COINGECKO_PRO_API_KEY, or demo key via
    COINGECKO_API_KEY; without a key or on API failure the market section
    falls back to clearly-labeled sample data)
"""
from __future__ import annotations

import base64
import http.client
import json
import os
import struct
import urllib.error
import urllib.request

SOLANA_RPC_URL = os.environ.get("SOLANA_RPC_URL", "https://api.mainnet-beta.solana.com")
COINGECKO_API_KEY = os.environ.get("COINGECKO_API_KEY", "")
COINGECKO_PRO_API_KEY = os.environ.get("COINGECKO_PRO_API_KEY", "")
# Analyst/pro keys use the pro host + x-cg-pro-api-key header; demo keys use
# the public host + x-cg-demo-api-key. Mixing them up silently fails.
if COINGECKO_PRO_API_KEY:
    COINGECKO_BASE = "https://pro-api.coingecko.com/api/v3"
    COINGECKO_HEADERS = {"x-cg-pro-api-key": COINGECKO_PRO_API_KEY}
elif COINGECKO_API_KEY:
    COINGECKO_BASE = "https://api.coingecko.com/api/v3"
    COINGECKO_HEADERS = {"x-cg-demo-api-key": COINGECKO_API_KEY}
else:
    COINGECKO_BASE = "https://api.coingecko.com/api/v3"
    COINGECKO_HEADERS = {}

TOKEN_PROGRAM = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN_2022_PROGRAM = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"

_B58_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def is_valid_solana_address(addr: str) -> bool:
    """A Solana address is base58 decoding to exactly 32 bytes."""
    if not addr or not (32 <= len(addr) <= 44):
        return False
    n = 0
    for ch in addr:
        idx = _B58_ALPHABET.find(ch)
        if idx < 0:
            return False
        n = n * 58 + idx
    # leading '1's are leading zero bytes
    leading_zeros = len(addr) - len(addr.lstrip("1"))
    byte_len = (n.bit_length() + 7) // 8 if n else 0
    return leading_zeros + byte_len == 32


def _http_json(url: str, payload: dict | None = None, headers: dict | None = None,
               timeout: int = 15) -> dict:
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, headers={
        "Content-Type": "application/json",
        "User-Agent": "solana-token-agent/1.0",
        **(headers or {}),
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


_RPC_FALLBACKS = ["https://solana-rpc.publicnode.com"]


def rpc(method: str, params: list) -> object:
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    endpoints = [SOLANA_RPC_URL] + [u for u in _RPC_FALLBACKS if u != SOLANA_RPC_URL]
    last_err: Exception | None = None
    for url in endpoints:
        for _attempt in range(2):
            try:
                out = _http_json(url, payload=body)
                if "error" in out:
                    raise RuntimeError(f"RPC {method} error: {out['error']}")
                return out.get("result")
            except (urllib.error.URLError, ConnectionError, TimeoutError,
                    http.client.HTTPException) as e:
                last_err = e
    raise RuntimeError(f"All RPC endpoints failed for {method}: {last_err}")


def parse_mint_account(data_b64: str) -> dict:
    """Parse an SPL mint account (82-byte base layout, also Token-2022 base).

    Layout: mintAuthority COption<Pubkey> (4+32), supply u64, decimals u8,
    isInitialized bool, freezeAuthority COption<Pubkey> (4+32).
    """
    raw = base64.b64decode(data_b64)
    if len(raw) < 82:
        raise ValueError(f"mint account too short: {len(raw)} bytes")
    mint_auth_tag = struct.unpack_from("<I", raw, 0)[0]
    supply = struct.unpack_from("<Q", raw, 36)[0]
    decimals = raw[44]
    is_initialized = raw[45] != 0
    freeze_auth_tag = struct.unpack_from("<I", raw, 46)[0]
    return {
        "mint_authority_present": mint_auth_tag == 1,
        "supply_raw": supply,
        "decimals": decimals,
        "is_initialized": is_initialized,
        "freeze_authority_present": freeze_auth_tag == 1,
    }


def fetch_onchain_token(mint: str) -> dict:
    """Real Solana mainnet reads for a token mint."""
    info = rpc("getAccountInfo", [mint, {"encoding": "base64"}])
    if not info or not info.get("value"):
        raise ValueError("Account not found on Solana mainnet")
    value = info["value"]
    owner = value.get("owner")
    result: dict = {
        "mint": mint,
        "owner_program": owner,
        "is_token_mint": owner in (TOKEN_PROGRAM, TOKEN_2022_PROGRAM),
        "lamports": value.get("lamports"),
        "executable": value.get("executable"),
    }
    if result["is_token_mint"]:
        data_b64 = value["data"][0]
        result.update(parse_mint_account(data_b64))
        supply = rpc("getTokenSupply", [mint])
        if supply and supply.get("value"):
            result["supply_ui"] = supply["value"].get("uiAmount")
            result["decimals"] = supply["value"].get("decimals", result.get("decimals"))
        try:
            largest = rpc("getTokenLargestAccounts", [mint])
        except RuntimeError:
            largest = None  # some public RPCs restrict this method; degrade
        holders = []
        if largest and largest.get("value"):
            total = result.get("supply_ui") or 0
            for h in largest["value"]:
                ui = h.get("uiAmount") or 0
                holders.append({
                    "address": h.get("address"),
                    "ui_amount": ui,
                    "pct_of_supply": round(100.0 * ui / total, 4) if total else None,
                })
        result["largest_holders"] = holders
    try:
        sigs = rpc("getSignaturesForAddress", [mint, {"limit": 20}]) or []
    except RuntimeError:
        sigs = []
    result["recent_signatures"] = len(sigs)
    result["latest_signature"] = sigs[0]["signature"] if sigs else None
    result["latest_block_time"] = sigs[0].get("blockTime") if sigs else None
    result["source"] = SOLANA_RPC_URL
    return result


def fetch_onchain_wallet(address: str) -> dict:
    bal = rpc("getBalance", [address])
    lamports = bal.get("value") if isinstance(bal, dict) else None
    token_accounts = rpc("getTokenAccountsByOwner",
                         [address, {"programId": TOKEN_PROGRAM},
                          {"encoding": "jsonParsed"}]) or {}
    accounts = token_accounts.get("value", []) if isinstance(token_accounts, dict) else []
    holdings = []
    for acc in accounts[:50]:
        try:
            parsed = acc["account"]["data"]["parsed"]["info"]
            ui = parsed["tokenAmount"]["uiAmount"]
            if ui:
                holdings.append({"mint": parsed["mint"], "ui_amount": ui})
        except (KeyError, TypeError):
            continue
    sigs = rpc("getSignaturesForAddress", [address, {"limit": 20}]) or []
    return {
        "address": address,
        "sol_balance": (lamports / 1e9) if lamports is not None else None,
        "token_holdings": sorted(holdings, key=lambda h: -h["ui_amount"]),
        "recent_signatures": len(sigs),
        "latest_signature": sigs[0]["signature"] if sigs else None,
        "source": SOLANA_RPC_URL,
    }


SAMPLE_MARKET = {
    "sample_data": True,
    "note": "SAMPLE DATA — CoinGecko key missing or API unavailable. "
            "These numbers are illustrative only, not real market data.",
    "name": "Sample Token", "symbol": "SAMPLE",
    "price_usd": 0.00123, "market_cap_usd": 1_230_000,
    "volume_24h_usd": 45_000, "price_change_24h_pct": -12.4,
    "liquidity_note": "unknown (sample)",
}


def fetch_market(mint: str) -> dict:
    """CoinGecko market data for a Solana contract address."""
    url = f"{COINGECKO_BASE}/coins/solana/contract/{mint}"
    headers = dict(COINGECKO_HEADERS)
    try:
        data = _http_json(url, headers=headers)
    except (urllib.error.URLError, ValueError, TimeoutError,
            http.client.HTTPException) as e:
        fallback = dict(SAMPLE_MARKET)
        fallback["error"] = f"CoinGecko lookup failed: {e}"
        return fallback
    md = data.get("market_data", {}) or {}
    def usd(key):
        v = md.get(key) or {}
        return v.get("usd") if isinstance(v, dict) else None
    return {
        "sample_data": False,
        "name": data.get("name"), "symbol": (data.get("symbol") or "").upper(),
        "price_usd": usd("current_price"),
        "market_cap_usd": usd("market_cap"),
        "volume_24h_usd": usd("total_volume"),
        "price_change_24h_pct": md.get("price_change_percentage_24h"),
        "coingecko_id": data.get("id"),
        "source_url": f"https://www.coingecko.com/en/coins/{data.get('id')}",
    }


# ---------------------------------------------------------------- risk logic

def score_token(onchain: dict, market: dict) -> dict:
    """Pure risk-scoring logic (unit-tested). Score 0-100, higher = riskier."""
    flags: list[dict] = []
    score = 0

    def flag(level: str, points: int, title: str, detail: str):
        nonlocal score
        score += points
        flags.append({"level": level, "points": points,
                      "title": title, "detail": detail})

    if not onchain.get("is_token_mint"):
        flag("critical", 40, "Not an SPL token mint",
             f"Account owner is {onchain.get('owner_program')}, not the SPL "
             "Token / Token-2022 program. This may be a wallet or other account.")
    if onchain.get("mint_authority_present"):
        flag("high", 20, "Mint authority still active",
             "The issuer can mint unlimited new supply, diluting holders.")
    if onchain.get("freeze_authority_present"):
        flag("high", 15, "Freeze authority still active",
             "The issuer can freeze token accounts, potentially blocking sales.")
    if onchain.get("is_token_mint") and not onchain.get("is_initialized", True):
        flag("critical", 25, "Mint not initialized", "Mint account is not initialized.")

    holders = onchain.get("largest_holders") or []
    pcts = [h["pct_of_supply"] for h in holders if h.get("pct_of_supply") is not None]
    if pcts:
        top1 = max(pcts)
        top10 = sum(sorted(pcts, reverse=True)[:10])
        if top1 >= 50:
            flag("critical", 25, "Single holder controls ≥50% of supply",
                 f"Largest account holds {top1:.1f}% of supply.")
        elif top1 >= 20:
            flag("high", 15, "High holder concentration",
                 f"Largest account holds {top1:.1f}% of supply.")
        elif top1 >= 10:
            flag("medium", 8, "Moderate holder concentration",
                 f"Largest account holds {top1:.1f}% of supply.")
        if top10 >= 80:
            flag("high", 10, "Top 10 accounts hold ≥80%",
                 f"Top 10 token accounts hold {top10:.1f}% of supply "
                 "(note: some may be DEX pool / program accounts).")
    elif onchain.get("is_token_mint"):
        flag("medium", 8, "Holder data unavailable",
             "Could not determine holder concentration from RPC.")

    if onchain.get("recent_signatures", 0) == 0:
        flag("medium", 8, "No recent on-chain activity",
             "No recent signatures found for this mint account.")

    if market.get("sample_data"):
        flag("info", 0, "Market data is sample data",
             "CoinGecko data unavailable; market-based checks were skipped. "
             "Do not rely on the sample numbers.")
    else:
        mcap = market.get("market_cap_usd")
        vol = market.get("volume_24h_usd")
        chg = market.get("price_change_24h_pct")
        if mcap is not None and mcap < 100_000:
            flag("high", 15, "Very small market cap",
                 f"Market cap ${mcap:,.0f} — extremely illiquid / easily moved.")
        elif mcap is not None and mcap < 1_000_000:
            flag("medium", 8, "Small market cap", f"Market cap ${mcap:,.0f}.")
        if mcap and vol is not None and vol / mcap < 0.01:
            flag("medium", 8, "Low trading activity",
                 f"24h volume is {100*vol/mcap:.2f}% of market cap.")
        if chg is not None and abs(chg) >= 50:
            flag("high", 12, "Extreme 24h price move",
                 f"Price moved {chg:.1f}% in 24h.")
        elif chg is not None and abs(chg) >= 25:
            flag("medium", 6, "Large 24h price move",
                 f"Price moved {chg:.1f}% in 24h.")

    score = min(score, 100)
    if score >= 60:
        verdict = "HIGH RISK"
    elif score >= 35:
        verdict = "ELEVATED RISK"
    elif score >= 15:
        verdict = "MODERATE RISK"
    else:
        verdict = "LOWER RISK (not a safety guarantee)"
    return {"risk_score": score, "verdict": verdict, "flags": flags}


def build_brief(address: str) -> dict:
    """Full agent brief for a mint or wallet address."""
    if not is_valid_solana_address(address):
        raise ValueError("Not a valid Solana address (base58, 32 bytes)")
    onchain = fetch_onchain_token(address)
    if onchain["is_token_mint"]:
        market = fetch_market(address)
        scoring = score_token(onchain, market)
        kind = "token"
    else:
        market = {"sample_data": True,
                  "note": "Wallet/other account — no token market data."}
        scoring = {"risk_score": None, "verdict": "WALLET / NON-TOKEN ACCOUNT",
                   "flags": [{"level": "info", "points": 0,
                              "title": "Not a token mint",
                              "detail": "Showing wallet summary instead."}]}
        onchain = {**onchain, **fetch_onchain_wallet(address)}
        kind = "wallet"
    summary = _summarize(kind, address, onchain, market, scoring)
    return {
        "address": address, "kind": kind,
        "onchain": onchain, "market": market,
        "risk": scoring, "agent_summary": summary,
        "sources": [
            {"label": "Solana RPC", "url": SOLANA_RPC_URL},
            {"label": "Solscan", "url": f"https://solscan.io/account/{address}"},
            {"label": "CoinGecko",
             "url": market.get("source_url", "https://www.coingecko.com")},
        ],
        "disclaimer": "Read-only research aid, not financial advice. "
                      "No trading, no custody. Verify independently.",
    }


def _summarize(kind, address, onchain, market, scoring) -> str:
    if kind == "wallet":
        return (f"{address} is not an SPL token mint. Wallet holds "
                f"{onchain.get('sol_balance')} SOL and "
                f"{len(onchain.get('token_holdings', []))} non-zero token "
                f"positions, with {onchain.get('recent_signatures')} recent "
                "signatures. Paste a token mint address for a full risk brief.")
    name = market.get("name") or "Unknown token"
    parts = [f"{name} ({market.get('symbol') or '?'}) — verdict: "
             f"{scoring['verdict']} (risk score {scoring['risk_score']}/100)."]
    if market.get("sample_data"):
        parts.append("Market data shown is SAMPLE data because CoinGecko "
                     "was unavailable; on-chain checks are real.")
    else:
        parts.append(f"Price ${market.get('price_usd')}, market cap "
                     f"${(market.get('market_cap_usd') or 0):,.0f}, 24h "
                     f"change {market.get('price_change_24h_pct')}%.")
    parts.append(
        f"Supply {onchain.get('supply_ui')} (decimals "
        f"{onchain.get('decimals')}); mint authority "
        f"{'ACTIVE' if onchain.get('mint_authority_present') else 'revoked'}; "
        f"freeze authority "
        f"{'ACTIVE' if onchain.get('freeze_authority_present') else 'revoked'}.")
    top = [f["title"] for f in scoring["flags"] if f["level"] in ("critical", "high")]
    parts.append("Key concerns: " + ("; ".join(top) if top else "none flagged."))
    return " ".join(parts)
