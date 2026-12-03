# TFSA Portfolio Tracker

A local, privacy-first analytics dashboard for a Wealthsimple TFSA. It imports Wealthsimple CSV exports into a local SQLite file, calculates adjusted cost base (ACB) in CAD with the 1.5% FX fee on USD trades included, tracks contribution room under CRA rules, and goes beyond bookkeeping with risk analytics, benchmark comparison, income analysis and a Monte Carlo planner.

**Python · pandas · NumPy · Streamlit · SQLite · yfinance · Plotly · pytest**

**Highlights**

* **Answers "would an index fund have done better?"** by replaying every deposit into XEQT, VFV or VCN and comparing time-weighted returns, drawdowns and beta.
* **Canadian-specific correctness:** average-cost ACB in CAD, the 1.5% FX fee, CRA room rules including the 1% monthly over-contribution tax, and the US withholding tax that applies even inside a TFSA.
* **Engineered like a product:** a pure-function analytics core, 36 unit tests, hash-based import deduplication, an on-disk market-data cache, and a [demo mode](#try-it-without-your-own-data) that needs no personal data.

![Overview](docs/overview.png)

## Features

| | |
|---|---|
| **CSV import** | Auto-detects the Wealthsimple monthly statement CSV, the newer Wealthsimple activity export (with an account picker, so RRSP and other accounts in the same file can be left out), and a generic template for anything else. You get a preview before anything is written, and rows the parser can't use are listed with the reason. |
| **Deduplication** | Each row is fingerprinted with SHA-256 over its normalized date, type, symbol, quantity, amount, currency, account and description. Re-importing the same export or an overlapping one only adds rows that are new. Two identical rows in the same file (for example two identical fractional buys) are both kept, using an occurrence counter. |
| **ACB in CAD** | Average-cost method: buys add the CAD actually paid, sells remove ACB in proportion to the shares sold, and splits change the share count but not the ACB. The ACB of USD holdings includes the FX conversion cost, and the 1.5% fee is also shown on its own: `gross × f/(1+f)` on buys and `gross × f/(1−f)` on sells. |
| **Contribution room** | Follows CRA rules: room starts in the year you turn 18, new room is added each Jan 1, unused room carries forward, and withdrawals are added back the *following* year. Over-contributions are taxed at 1% per month on the highest excess in that month. A withdrawal that only removes an excess is not added back. Direct TFSA-to-TFSA transfers don't use room. You can optionally anchor the calculation to the figure CRA My Account shows. |
| **Live valuation** | Pulls quotes and USD/CAD (`CAD=X`) from yfinance. Wealthsimple symbols are mapped to Yahoo tickers automatically (`.TO`, `.NE`, `.V`, `.CN`), and the currency is inferred from the FX rate or from the ratio of cash paid to price × quantity. You can override any mapping. If you're offline, the app falls back to the last cached price and labels it as cached. |
| **Overview** | Headline figures, a generated three-line read-out (performance, drivers, concentration), account value vs. contributions, money-weighted return (XIRR), a return-attribution table (unrealized, realized, dividends, interest, US withholding tax) and a positions table. Holdings adds the cost basis, breakeven price and the FX fee it would cost to sell USD names. |
| **Risk & benchmarking** | Time-weighted return (deposit timing stripped out), plus a replay of every deposit into XEQT, VFV or VCN to answer "would an index fund have done better?". Annualised volatility, maximum drawdown, beta and correlation versus the benchmark, a monthly-returns calendar and a holdings correlation matrix. |
| **Income** | Dividends and interest by month and by holding, net of US withholding tax: trailing-12-month income, run-rate, yield on cost and yield on value. |
| **Planner** | A Monte Carlo projection (3,000 paths) with adjustable return, volatility and goal that respects TFSA room refilling each January, plus a rebalancing calculator with a buy-only mode that needs no selling. |
| **Idea log** | Investment theses with entry, target and stop-loss prices, a conviction rating and a status. Each idea shows the live distance to target and stop, the reward-to-risk ratio, and flags when the target or stop is hit. |

## Screenshots

All screenshots use the bundled sample portfolio (demo mode), not real data.

**Performance & risk:** time-weighted return, same-deposit benchmark replay, drawdown, monthly returns, correlations.

![Performance and risk](docs/performance.png)

<p float="left">
  <img src="docs/planner.png" width="49%" />
  <img src="docs/income.png" width="49%" />
</p>
<p align="center"><sub>Planner (Monte Carlo projection and rebalancing) · Income</sub></p>

<p float="left">
  <img src="docs/holdings.png" width="49%" />
  <img src="docs/room.png" width="49%" />
</p>
<p align="center"><sub>Holdings · Contribution room</sub></p>

![Idea log](docs/ideas.png)

## Quick start

Requires Python 3.11 or later.

```bash
git clone https://github.com/andrshol777/tfsa-portfolio-tracker.git
cd tfsa-portfolio-tracker
python -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
streamlit run app.py
```

The app opens at http://localhost:8501. Click **Load sample data** to explore with a made-up portfolio, or go to **Transactions → Import CSV**.

### Try it without your own data

Demo mode runs against a separate, auto-seeded `data/demo.db` (a sample portfolio plus a few idea-log entries) and never touches your real database:

```bash
TFSA_DEMO=1 streamlit run app.py            # macOS / Linux
$env:TFSA_DEMO = "1"; streamlit run app.py  # Windows PowerShell
```

### Getting your data out of Wealthsimple

* **Monthly statements:** Wealthsimple app or web → *Documents* → choose the TFSA → monthly statement → *Download CSV*. Import as many months as you want, in any order. Overlaps are deduplicated.
* **Activity export:** Wealthsimple web → *Activity* → *Export* (where available). If the file includes several accounts, choose the TFSA in the importer.

Then:

1. Open **Contribution room** and set your birth year. If you've ever had a TFSA anywhere else, also turn on **Anchor to CRA My Account** and enter the "contribution room on January 1" from CRA.
2. Check **Transactions → All transactions** for anything imported as `OTHER`, and change its type (for example to `DEPOSIT`).
3. If a ticker was matched wrongly, fix it under **Settings → Ticker mapping**.

### Generic CSV template

For other brokers or manual records. See [`sample_data/generic_template.csv`](sample_data/generic_template.csv).

```
date,type,symbol,quantity,price,currency,settle_currency,amount,commission,fx_rate,description
```

* `type`: one of `BUY SELL DEPOSIT WITHDRAWAL TRANSFER_IN TRANSFER_OUT DIVIDEND INTEREST TAX FEE FX_CONVERSION SPLIT OTHER`
* `currency`: the trading currency of the security. `settle_currency`: the currency the cash moved in.
* `amount`: the cash you actually paid or received. Its sign is set by `type`. For trades you can leave it blank and give `price`, plus `fx_rate` if the trade crossed currencies.
* `SPLIT`: put the ratio in `quantity` (`4` for a 4-for-1 split).

## How the numbers are calculated

**ACB.** The CAD cash that left the account on a buy is the cost. For a USD stock bought from a CAD balance, Wealthsimple's quoted FX rate already includes the 1.5% fee, so the fee is part of the ACB. When there is no cash amount, the app uses `qty × price × rate`, where the rate is the historical USD/CAD rate × 1.015 on buys and × 0.985 on sells. For a trade settled in a USD balance, the cost is converted at the USD/CAD rate on the trade date.

**Room.** For each year from the year you became eligible (or from your CRA anchor):

```
Room on Jan 1  = unused room + annual limit + last year's withdrawals (minus specified distributions)
Contribution   → uses room; anything above available room is an "excess"
Withdrawal     → first reduces any excess; the remainder is added back next Jan 1
Excess penalty = Σ months 1% × highest excess in that month
```

The annual limits for 2009–2026 are built in. When CRA announces the 2027 limit, set it in Settings.

**Return.** `Total return = value − (deposits − withdrawals ± transfers)`. The annualized figure is a money-weighted XIRR over your actual deposit and withdrawal dates. Because gains in a TFSA are tax-free, realized and unrealized gains here measure performance and are not tax figures. US dividends still have 15% withheld, because the US doesn't recognize the TFSA.

**Time-weighted return (TWR).** A day's return is `(value − flow) / previous value − 1`, with deposits and withdrawals treated as arriving at the close; the daily returns are chained into an index. TWR measures the investments rather than your timing, so it can differ a lot from the money-weighted XIRR above (small early balances count as much as large later ones).

**Benchmark replay.** Each deposit or withdrawal is converted into units of the chosen ETF at that day's close, and the units are marked to market. The gap between this curve and your account is the dollar cost (or gain) of your stock picks versus simply buying the index.

**Risk statistics.** Annualised volatility is `σ(daily returns) × √252`; max drawdown is the worst peak-to-trough fall of the TWR index; beta is `cov(account, benchmark) / var(benchmark)` on daily returns. With under a year of history these are indicative only, and the UI says so.

**Planner.** Monthly log-returns are drawn from a normal distribution with drift `(μ − σ²/2)/12` and volatility `σ/√12` (3,000 paths, seeded for reproducibility). Planned contributions are capped by TFSA room, which refills each January. The rebalancer's buy-only mode spends new cash on the most underweight holdings first, so nothing is sold.

**Market data.** Quotes younger than five minutes are served from SQLite; price history is cached per ticker on disk and only the last ten days are refreshed after an hour. Wealthsimple's activity export reports `unit_price` already converted to CAD, so a US stock looks like a CAD trade. Ticker resolution therefore compares each candidate listing's quote with what you actually paid per share, which tells a US share from its Canadian CDR (for example `AMZN` at about $260 USD versus `AMZN.TO` at about $30 CAD).

## Project layout

```
app.py                 Streamlit entry point and navigation
tfsa/
  constants.py         CRA limits, transaction types
  db.py                SQLite schema, hash dedup, settings, ticker map, price cache
  importer.py          Wealthsimple / generic CSV parsing
  portfolio.py         ACB engine, valuation, history, XIRR
  analytics.py         TWR, benchmark replay, risk stats, income, Monte Carlo, rebalancing (pure functions)
  room.py              CRA contribution-room engine
  market.py            yfinance quotes, FX, ticker resolution, on-disk price cache
views/                 One file per page (overview, performance, holdings, income, planner, ...)
tests/                 pytest suite (ACB, FX fee, splits, dedup, room rules, parsers, analytics, caching)
sample_data/           Synthetic CSVs in all three formats
docs/                  Screenshots (generated from demo mode)
```

Run the tests with:

```bash
pip install -r requirements-dev.txt
pytest -q
```

## Privacy

Everything stays on your computer. Transactions are stored in `data/tfsa.db`, which is git-ignored along with the demo database, database backups and the price-history cache. Set `TFSA_DB_PATH` to keep the database somewhere else. The only network calls are to Yahoo Finance for prices.

## Caveats

* Wealthsimple has changed its export formats over time. If a file isn't recognized, the error message lists the columns that were found. Convert the file to the generic template, or open an issue with an anonymized header row.
* Room is only as accurate as the history you import. If you have older or outside TFSAs, use the CRA anchor.
* Stock splits aren't always in the exports. Add them as a `SPLIT` transaction.
* This is a personal tracking tool, not tax or financial advice.

## License

MIT
