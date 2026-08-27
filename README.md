# Panther AI

An AI-assisted MT5 trading companion: a Python engine that reads charts using
Smart Money Concepts + candlestick + support/resistance + Fair Value Gap
analysis, a risk manager enforcing everything we agreed on (correlation caps,
drawdown breakers, news windows, weekend gap protection), and a PWA front end
that installs like a native app on **Android, iOS, and desktop** and talks to
your engine over the network.

## Read this first: what's verified vs. what needs your setup

Everything in `engine/analysis/`, `engine/risk_manager.py`, `engine/journal.py`,
and `engine/executor.py` has been **run and tested** against synthetic data
and a mock broker client - not just written, actually executed and checked.
The PWA (`pwa/`) has been tested end-to-end against a mock server, including
clicking through every screen and action.

What **can't** be tested without your own environment, and needs your
verification before you trust it with real money:
- `engine/mt5_client.py` - the `MetaTrader5` Python package only runs on
  Windows (or Linux/Mac via Wine) since it talks to a locally-running MT5
  terminal. There was no Windows machine or MT5 terminal available while
  building this.
- `engine/news_monitor.py`'s live Finnhub fetch - needs your own free API key.
- The full FastAPI backend (`backend/`) - `fastapi`/`uvicorn`/`pywebpush`
  aren't installed in the environment this was built in (no internet access
  to install them), so this was written carefully and syntax-checked, but
  not executed as a real running server. Test it yourself with the steps
  below before relying on it.

**Run this on a demo account first, for at least a couple of weeks, before
even considering live money.** You already said you're starting on demo -
stick with that until you've watched a full range of market conditions.

## Architecture

```
MT5 terminal  <-->  engine/          (analysis, risk, execution)
                       |
                     backend/         (FastAPI: REST API + serves the PWA)
                       |
                     pwa/             (installs on Android/iOS/desktop)
```

One process (`uvicorn backend.main:app`) runs the trading engine in a
background thread AND serves the app - so there's exactly one thing to run
on your VPS.

## Setup

1. **Install Python 3.11+ and the dependencies:**
   ```
   pip install -r requirements.txt
   ```
   On Linux, `MetaTrader5` will fail to install/import - that's expected
   unless you're running under Wine. See the note in `engine/mt5_client.py`.

2. **Configure your environment:**
   ```
   cp .env.example .env
   ```
   Fill in your MT5 login/password/server, and check your broker's exact
   symbol names (MT5 Market Watch -> right-click -> Show All) against
   `engine/config.py`'s `SYMBOL_SUFFIX`/`SYMBOL_PREFIX`. Symbol naming
   varies a lot by broker (e.g. `XAUUSDm` vs `XAUUSD`) - get this wrong and
   the engine simply won't find your symbols.

3. **Get a free Finnhub API key** (https://finnhub.io/register) for news
   monitoring, and a Google/whoever free tier isn't needed - Finnhub's free
   tier covers the economic calendar. Add it to `.env`.

4. **Generate Web Push (VAPID) keys** so notifications work:
   ```
   pip install py-vapid
   vapid --gen
   ```
   This creates `private_key.pem` / `public_key.pem`. Add the keys to `.env`
   (see `backend/notifications.py` docstring for the exact extraction
   commands).

5. **Run it:**
   ```
   uvicorn backend.main:app --host 0.0.0.0 --port 8000
   ```

6. **Install the app** on your phone/PC - see below.

## Installing on Android / iOS / PC

This is a PWA (Progressive Web App), so there's no app store - you install
it straight from the browser, and it works the same on all three platforms
from this one codebase:

**Android (Chrome):** open `http://<your-server>:8000`, tap the three-dot
menu -> "Install app" (or accept the automatic install prompt). Push
notifications work fully.

**iOS (Safari - must be Safari, not Chrome):** open the same URL, tap Share
-> "Add to Home Screen". Push notifications work on iOS 16.4+.

**Desktop (Chrome/Edge):** open the URL, click the install icon in the
address bar, or just use it as a regular browser tab.

**Important:** push notifications and "Add to Home Screen" both require
HTTPS in real-world use (localhost is exempt, for testing). Put a reverse
proxy like Caddy (does automatic HTTPS via Let's Encrypt with almost no
config) or nginx+certbot in front of uvicorn for your real deployment.

## What's implemented

- **Analysis** (`engine/analysis/`): swing structure, BOS/CHoCH, order
  blocks, premium/discount zones, liquidity grabs (stop hunts), candlestick
  patterns, support/resistance clustering, Fair Value Gaps, and a confluence
  engine that combines all of it into a single confidence score (0-100%,
  only setups >=70% are surfaced, matching what you asked for).
- **Risk management** (`engine/risk_manager.py`): position sizing that
  scales with confidence, the currency-correlation cap (max 3 concurrent
  trades sharing a currency, so you can't accidentally stack the same bet
  six ways), daily/weekly drawdown circuit breakers, the news buffer window,
  weekend gap guard, and the volatility-aware auto-execute timer.
- **Instruments**: every pair/metal/index/crypto we discussed, including
  gold/silver crosses (XAU/EUR, XAU/JPY, XAU/GBP), EUR/JPY, GBP/JPY, with
  Boom/Crash excluded from the index list.
- **Lot sizing**: 0.02 up to 100 (MT5-scale), directly typeable in the app,
  not just +/- clicks.
- **Journal** (`engine/journal.py`): every trade logged to SQLite, with a
  "don't repeat a losing setup on the same symbol" guard the engine checks
  before opening anything new.
- **Close All Trades**: available from the dashboard, with a real
  server-side confirmation step (not just a UI trick - the API itself
  requires a second call with `confirm: true`).
- **Jarvis-toned notifications and copy** throughout.

## What you'll likely want to add next

- A real backtesting harness against historical data before trusting this
  live - nothing here has been validated against real market history yet,
  only synthetic data and logic checks.
- Tests against your actual broker's symbol specs (tick value, point size,
  margin requirements) - `risk_manager.position_size()` depends on accurate
  `trade_tick_value`/`point` from MT5, which vary by symbol.
- A proper daily/weekly P&L tracker feeding `EngineState.daily_pnl_pct` -
  right now it's a placeholder at 0.0; wire it to your account's actual
  starting-of-day/week balance.
- HTTPS + a real deployment (Caddy/nginx) in front of uvicorn.
