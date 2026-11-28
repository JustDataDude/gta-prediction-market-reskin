EDGE — LIVE-DATA WINDOWS DASHBOARD

QUICK START
1. Install Python 3.11+ from https://www.python.org/downloads/windows/
2. Extract the ZIP. Double-click START_DASHBOARD.bat.
3. Your browser opens http://127.0.0.1:8765 automatically.
4. Leave the launcher open and Windows awake. Ctrl+C stops the server.

This is a LOCAL app for your desktop, not a hosted website. It listens only
on your own computer. It has no real-money execution or account connection.

DASHBOARD
- Bitcoin price chart and Kalshi 15-minute markets refresh about every 2–5
  seconds, depending on network latency. This is polling, not tick-by-tick.
- Chart samples accumulate while running; the chart resets after a restart.
- Live data availability and the last refresh time are visible at the top.
- Select a round, choose Over/YES or Under/NO, enter a dollar budget and
  maximum price in cents, then Place paper trade.
- Manual trades bypass automatic entry signals. They still respect your
  cash allocation cap (maximum 20%) and one outstanding position at a time.
- The amount field is a maximum spend, not a guaranteed exact fill.
- Start auto paper enables entries with saved rules. It starts paused on
  every app launch. Watch checkboxes exclude individual rounds; newly
  appearing rounds are watched by default.
- Sell paper closes an open simulated position using visible bid depth,
  provided the market is still active. Otherwise wait for settlement.
- Positions, history, P&L, available cash, reserved cost and next budget
  are shown together. Export CSV downloads the full trade log.
- dashboard_settings.json stores rules; paper.sqlite3 stores trades and cash.
- The CLI and dashboard share a process lock. Close one before using the other.
  Use one copy of this folder. Do not run cloned copies against separate wallets.

CURRENT LIMITATIONS
Only BTC 15-minute markets are implemented. Custom trading means selecting a
round, direction, budget and limit; arbitrary other assets/markets are not added.
The UI uses polled asks, while fills fetch the order book again; prices can differ.
The price chart uses a Coinbase spot proxy, not the official settlement index.
Market data may be cached. No source timestamp is available for the spot proxy.
Live execution, authenticated benchmark access and actual fee verification remain
unfinished. No production or demo-exchange orders are submitted by this package.
The 99-cent maximum auto entry price is an editable default, alongside your
80-cent minimum. The dashboard permits editing the cushion, odds, allocation
(up to 20%) and entry window (up to 300 seconds).

VERIFICATION
Eight strategy/accounting tests pass. JavaScript syntax and local HTTP endpoints,
settings validation, CSV export and session-token rejection were checked.
Public feeds were checked from the build environment. Browser appearance and
Windows launcher execution have not been tested on your physical desktop.

BITCOIN 15-MINUTE BOT — WINDOWS PAPER STARTER

This version simulates trades. It cannot place real orders or access your money.
No account, deposit, API key or Python packages are needed for this version.

1. Install Python 3.11 or newer from https://www.python.org/downloads/windows/
2. Extract this entire ZIP into a folder on your desktop.
3. Double-click START_PAPER.bat. Keep Windows awake and connected.
4. Press Ctrl+C to stop. Restarting resumes the same saved paper wallet.

RULES
Starts with $25 of simulated cash. One entry per 15-minute BTC round.
Enter only with 0 < time remaining <= 5 minutes.
Over/YES requires BTC >= target + $100; Under/NO requires BTC <= target - $100.
Buy-side ask must be at least $0.80 and less than $1.
Spend at most 20% of available simulated cash, including estimated fees.
Round contract quantity down to whole contracts and cap at visible top-level depth.
Only one outstanding position at a time; wait for official final settlement.
Reinvest simulated settled proceeds. No deposits or real cash are used.

IMPORTANT LIMITS OF THIS FIRST VERSION
The $100 signal uses Coinbase's public BTC spot quote as a PROXY, not the
CF Benchmarks BRTI used by Kalshi for settlement. This feed does not provide a
source timestamp here, so quote age cannot be guaranteed. HTTP responses may
also be cached. This version is for testing the workflow, not validating an edge.
The executable ask is used as the probability threshold; it may differ from
the percentage displayed in Coinbase. An 80-cent ask is not an independently
estimated 80% chance of winning.

Fills are hypothetical at visible depth. No latency, queue, partial fills or
market impact are modeled. P&L includes a configurable fee ESTIMATE:
ceil-to-cent(0.07 * contracts * price * (1-price)). The actual applicable series
fee schedule must be checked before live use. Paper results are not evidence
of achievable real returns. Settlement follows the exchange result, including
its averaging rules; spot price is never used to decide the winner.

Files: paper.sqlite3 contains cash and trade history; bot.lock prevents duplicate
instances in this folder. Do not run copies in separate folders at once.
Keep paper.sqlite3 to retain history. Deleting it resets to $25 simulated cash.
Unsupported/ambiguous markets, missing targets, network failures and stale
local request sequences are skipped. Market-schema changes may require updates.
Refund/cancellation outcomes require manual review; the bot leaves cash reserved.

WHAT REMAINS BEFORE REAL MONEY
Verify BRTI feed access, target semantics, current fees and exact order API.
Add authenticated execution, bounded limit orders, fill/retry reconciliation,
account balance isolation to the authorized $25, and live settlement handling.
Then test those components in Kalshi's separate demo environment. This package
has no live switch and no credentials file. Do not paste private keys into chat.

CHECKS
Run: py -3 -m unittest -v
Public-data smoke check: py -3 bot.py --once
Trade history: open paper.sqlite3 with a SQLite viewer (optional).

REFERENCES (checked November 19, 2026)
https://docs.kalshi.com/api-reference/market/get-markets
https://docs.kalshi.com/api-reference/market/get-market
https://docs.kalshi.com/getting_started/quick_start_authenticated_requests
https://kalshi.com/fee-schedule
https://help.coinbase.com/en/coinbase/trading-and-funding/prediction-markets/intro
