# Solana Token Due-Diligence Agent

An AI-agent-style research tool for the **Superteam Earn × CoinGecko
"Long Tail: AI Agents"** hackathon. Paste a Solana token mint (or wallet)
address and get a sourced risk brief in seconds.

**Read-only by design:** no trading, no custody, no private keys, no wallet
connection. It only reads public data.

## What it does

1. **On-chain checks (Solana mainnet RPC, real data)**
   - Verifies the account is an SPL Token / Token-2022 mint
   - Parses the mint account: supply, decimals, **mint authority** and
     **freeze authority** still active?
   - Holder concentration via `getTokenLargestAccounts` (top-1 / top-10 %)
   - Recent activity via `getSignaturesForAddress`
   - Wallet addresses get a holdings summary instead
2. **Market checks (CoinGecko)**
   - Price, market cap, 24h volume, 24h change for the Solana contract
   - Flags tiny market caps, illiquidity, extreme price moves
3. **Agent brief**
   - 0–100 risk score + verdict, itemized risk flags with explanations,
     a plain-language summary, and source links (RPC, Solscan, CoinGecko)

If no CoinGecko API key is configured (or the API is unreachable), the
market section falls back to **clearly labeled sample data** and market
checks are skipped — sample numbers are never presented as real.

## Run it

Requires Python 3.10+. **Zero dependencies** (stdlib only).

```bash
cd solana-token-agent
export COINGECKO_API_KEY=your_demo_key   # optional but recommended
# export SOLANA_RPC_URL=https://your-rpc   # optional, defaults to public mainnet RPC
python3 src/server.py 8000
# open http://127.0.0.1:8000
```

API:

```bash
curl "http://127.0.0.1:8000/api/analyze?address=EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
curl "http://127.0.0.1:8000/api/health"
```

## Tests

```bash
python3 -m unittest discover -s tests -v
```

Covers address validation, SPL mint parsing, and the risk-scoring rules.

## Demo script (3 minutes)

1. Open the UI, click **USDC** — show a lower-risk brief with real supply,
   holder table, and CoinGecko market data.
2. Paste a small-cap token mint with mint/freeze authority still active —
   show the flags and score jump.
3. Paste a wallet address — show the holdings summary path.
4. Point out the sample-data labeling when the API key is absent, and the
   source links for independent verification.

## Structure

```
src/agent.py     core: RPC client, mint parser, CoinGecko client, risk scoring
src/server.py    stdlib HTTP server (JSON API + static UI)
static/index.html  single-page UI
tests/test_risk.py unit tests
```

## Disclaimer

Research aid only, not financial advice. A low score is not a safety
guarantee. Always verify independently before acting.
