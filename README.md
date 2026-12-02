# TFSA Portfolio Tracker

A local dashboard for a Wealthsimple TFSA. It imports Wealthsimple CSV exports, keeps every transaction in a local SQLite file, calculates adjusted cost base (ACB) in CAD with the 1.5% FX fee on USD trades included, tracks your contribution room under CRA rules, and values the account with live Yahoo Finance prices.

**Python · pandas · Streamlit · SQLite · yfinance · Plotly**

![Overview](docs/overview.png)

## Features

| | |
|---|---|
| **CSV import** | Auto-detects the Wealthsimple monthly statement CSV, the newer Wealthsimple activity export (with an account picker, so RRSP and other accounts in the same file can be left out), and a generic template for anything else. You get a preview before anything is written, and rows the parser can't use are listed with the reason. |
| **Deduplication** | Each row is fingerprinted with SHA-256 over its normalized date, type, symbol, quantity, amount, currency, account and description. Re-importing the same export or an overlapping one only adds rows that are new. Two identical rows in the same file (for example two identical fractional buys) are both kept, using an occurrence counter. |
| **ACB in CAD** | Average-cost method: buys add the CAD actually paid, sells remove ACB in proportion to the shares sold, and splits change the share count but not the ACB. The ACB of USD holdings includes the FX conversion cost, and the 1.5% fee is also shown on its own: `gross × f/(1+f)` on buys and `gross × f/(1−f)` on sells. |
| **Contribution room** | Follows CRA rules: room starts in the year you turn 18, new room is added each Jan 1, unused room carries forward, and withdrawals are added back the *following* year. Over-contributions are taxed at 1% per month on the highest excess in that month. A withdrawal that only removes an excess is not added back. Direct TFSA-to-TFSA transfers don't use room. You can optionally anchor the calculation to the figure CRA My Account shows. |
| **Live valuation** | Pulls quotes and USD/CAD (`CAD=X`) from yfinance. Wealthsimple symbols are mapped to Yahoo tickers automatically (`.TO`, `.NE`, `.V`, `.CN`), and the currency is inferred from the FX rate or from the ratio of cash paid to price × quantity. You can override any mapping. If you're offline, the app falls back to the last cached price and labels it as cached. |
| **Performance** | Account value vs. net contributions over time, money-weighted return (XIRR), a waterfall of where the return came from (unrealized, realized, dividends, interest, US withholding tax), allocation, and the value of USD holdings after the 1.5% fee to sell them. |
| **Idea log** | Investment theses with entry, target and stop-loss prices, a conviction rating and a status. Each idea shows the live distance to target and stop, the reward-to-risk ratio, and flags when the target or stop is hit. |

<p float="left">
  <img src="docs/holdings.png" width="49%" />
  <img src="docs/room.png" width="49%" />
</p>

![Idea log](docs/ideas.png)

## Quick start

Requires Python 3.11 or later.

```bash
git clone https://github.com/<you>/tfsa-portfolio-tracker.git
cd tfsa-portfolio-tracker
python -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
streamlit run app.py
```

The app opens at http://localhost:8501. Click **Load sample data** to explore with a made-up portfolio, or go to **Transactions → Import CSV**.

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

## Project layout

```
app.py                 Streamlit entry point and navigation
tfsa/
  constants.py         CRA limits, transaction types
  db.py                SQLite schema, hash dedup, settings, ticker map, price cache
  importer.py          Wealthsimple / generic CSV parsing
  portfolio.py         ACB engine, valuation, history, XIRR
  room.py              CRA contribution-room engine
  market.py            yfinance quotes, FX, ticker resolution
views/                 One file per page
tests/                 pytest suite (ACB, FX fee, splits, dedup, room rules, penalties, parsers)
sample_data/           Synthetic CSVs in all three formats
```

Run the tests with:

```bash
pip install -r requirements-dev.txt
pytest -q
```

## Privacy

Everything stays on your computer. Transactions are stored in `data/tfsa.db`, which is git-ignored. Set `TFSA_DB_PATH` to keep the database somewhere else. The only network calls are to Yahoo Finance for prices.

## Caveats

* Wealthsimple has changed its export formats over time. If a file isn't recognized, the error message lists the columns that were found. Convert the file to the generic template, or open an issue with an anonymized header row.
* Room is only as accurate as the history you import. If you have older or outside TFSAs, use the CRA anchor.
* Stock splits aren't always in the exports. Add them as a `SPLIT` transaction.
* This is a personal tracking tool, not tax or financial advice.

## License

MIT
