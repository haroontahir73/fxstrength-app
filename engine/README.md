# Currency Strength Desk

A daily bias score for USD, EUR, GBP, JPY, AUD, NZD and CAD, blended from four inputs
and rendered to `dashboard.html`. Rebuilds itself when new data lands.

A separate **commodity track** (gold, silver, WTI crude) rides alongside it — see
[Commodities](#commodities) below. It is deliberately not part of the currency board.

Published dashboard: https://claude.ai/code/artifact/9b99f02c-bc66-4b61-b746-4b54fd211fa3
(that link is a snapshot — the always-current copy is the local `dashboard.html`)

## Running it

```
python run.py bootstrap   # cold start: 10y COT history from CFTC, then a full cot run
python run.py daily       # checklist + news + prices + rebuild (reuses the weekly COT)
python run.py cot         # full refresh including COT (currencies + commodities) + rates
python run.py next        # print the next scheduled release, fetch nothing
python auto.py            # rebuild ONLY if something changed - what the local scheduler calls
python commodities.py     # rebuild just the gold/silver/WTI track from cached data
python validate.py        # check score vs realised price, per currency and per pair
python backtest.py 520    # forward-return backtest of the COT leg over the deep history
python backtest_blend.py 14  # forward-return backtest of the whole blend (calendar-limited)
```

Nothing to install: stdlib only, Python 3.14. Runs against an empty `data/` — `bootstrap`
(or the first `daily`) populates it; COT comes from CFTC's public API so it works from CI.

## How the score is built

Each input is scored −100..+100 on its own, then weighted (`config.py: WEIGHTS`):

| Input | Weight | Source | Cadence |
|---|---|---|---|
| Checklist | 0.25 | 31 indicators, 1–5 each | as data releases |
| Rate odds | 0.10 | market-implied hike/hold/cut for the next meeting | as pricing moves |
| COT | 0.15 | CFTC leveraged-fund net position + weekly flow | weekly |
| Open interest | 0.10 | OI level and change vs positioning direction | weekly |
| News | 0.40 | actual vs forecast, time-decayed | continuous |

After the weighted blend, a **COT-extreme contrarian pull** (`cot_reversal_adjust`) can shove
the score ±8–13 toward a reversal when the speculative net is at a multi-year extreme, back on
a level it has reversed from before, or already unwinding — see [COT extreme / positioning
turn](#cot-extreme--positioning-turn). It is not a weighted leg; it is applied after the blend
and shown as its own breakdown row.

**Rate odds was promoted out of the checklist** on 2026-08-27. As 2 boxes out of 28 it was
worth 2.5% of the score, which is a structural mis-weighting: market-implied policy odds are
the most direct statement available about a currency's future carry, and rate differentials
are the most established driver in FX. Sized at 0.10 — modest, because **this one is not
backtested**. `data/expectations_history.json` now records a snapshot per run so it becomes
measurable in a few weeks; revisit the weight then. The two indicators stay visible in the
checklist but are excluded from its average so they are not counted twice.

### What is actually evidenced

`backtest_blend.py` reconstructs the whole signal as it stood at each past COT release and
measures it on **forward** returns. Over 14 weeks:

| Component | Mean forward rho | Positive weeks | t |
|---|---|---|---|
| **Blended** | **+0.179** | 8/14 | +1.64 |
| News only | +0.194 | 11/14 | +2.04 |
| Checklist only (auto half) | +0.048 | 7/14 | +0.58 |
| COT only | +0.020 | 7/14 | +0.23 |

The checklist originally scored `3 + 2*surprise` — actual versus forecast, which is *exactly*
what the news leg measures, only without time decay. It was a stale duplicate, and it
backtested at **−0.117**: redundant and actively harmful.

It now scores **levels instead of surprises** — percent-unit series ranked cross-sectionally
against the other currencies, everything else on its own direction of travel, and no forecast
used anywhere. That made it independent by construction, moved it from −0.117 to +0.048, and
more than doubled the blend from +0.077 to **+0.179**.

14 observations, so t is still short of 2. Re-run both backtests before moving weights again.

### Directional vs retracement read

Every score is a **medium-term bias**. Beside it the board shows how that bias sits against
the **last 5 trading days** of price (`config.py: directional_read`, fed by `fetch_fx_prices.py`
for currencies and the commodity trend leg for metals/oil):

| Read | Meaning |
|---|---|
| **on trend** / *directional* | price is confirming the bias — trend running |
| **poss. retracement** | price has moved ≥ the threshold *against* the bias — a pullback within the trend, i.e. a continuation watch (buy-the-dip / sell-the-rally), **not** a reversal call |
| *holding* | a directional bias but price roughly flat this week |
| *(nothing)* | score inside the neutral band — no directional edge |

Thresholds (`READ_THRESHOLDS`): FX needs |score| ≥ 5 and a ±0.35% counter-move; commodities
|score| ≥ 18 and ±1.5%. The commodity `pullback` flag is now just `read.state == "retracement"`.

Each directional name also gets a **retracement dip / rally zone** (`config.py:
retracement_zone`) — the 38.2–61.8% Fibonacci band of the *current* leg, plus the 20-period
mean and how much has retraced so far. The leg is found dynamically: the swing low in the
window (48 trading days for FX, 75 for commodities) and the highest point since it, for a
bullish bias; mirrored for bearish. The swing points carry dates so every zone is auditable
("3986 (16 Jul) → 4641 (24 Aug) leg"). Commodities show real price levels; currencies show
the band as % of the currency's strength (there is no single pair). States:

- `no pullback yet` — retraced < 8%, leg still extending. The card leads with the 20-day mean
  as first support and shows the fib band as a *deeper* reference, not a close entry.
- `approaching` — a real pullback under way but not yet at the band.
- `in zone` — price is inside the 38.2–61.8% band now.
- `overshot` — past 61.8%; the leg may be failing.

Needs a leg of at least 1.2% (FX) / 4% (commodity); returns nothing when the recent structure
disagrees with the bias (e.g. a bearish score while price is still trending up). Fed by the
strength-index `series` + `series_dates` in `prices_fx.json` and the commodity close history.

**Verified 2026-08-30** by independent re-derivation: fib levels, retraced %, band % and the
20-period mean all match; the swing highs are the true recent peaks; no bad ticks in the
gold/silver series. Note the commodity feed (Yahoo continuous futures) shows large 6-month
moves in this scenario — the zone measures the current recovery leg, which is what the score
is on, but the leg dates on the card show the wider picture.

Scores are **centred on zero**. FX strength is relative by construction — if every currency
scores positive the board is incoherent. Before centring (and before USD was reconciled with
the basket) the seven scores summed to **+34.3**, holding USD, AUD, GBP and EUR all bullish
at once.

The four weighted contributions sum to the headline score. The dashboard shows both the
raw and weighted numbers per currency, so any score can be traced back to its inputs.

**COT** blends positioning level (net as a share of open interest) with weekly flow, 60/40,
using the **Leveraged Funds** category — see below. A net position above 35% of OI is flagged
`crowded` — the squeeze risk your weekly playbook already warns about.

### COT extreme / positioning turn

Separately from `crowded` (an *absolute* %-of-OI threshold), the board flags **relative**
positioning extremes against the speculative net's own history (`config.py: cot_extreme`, fed
by `cot_history*.json` — **10 years** of weekly data, straight from CFTC):

| Flag | Meaning |
|---|---|
| **COT extreme** | speculative net at (within 6% of range of) its **1-year** *high* while genuinely net long, or its 1-year *low* while net short — positioning stretched, the point a trend change tends to start. The note also shows the 3-year and 10-year percentile so you can tell a genuine multi-year extreme from a merely-elevated one. |
| **COT level** | net back on a value it has **reversed from before** — the horizontal support/resistance of positioning (`config.py: _cot_levels`). A pivot counts only if it sat in the top/bottom quarter of the 10-year range *and* was followed within ~3 months by a reversal of ≥ 30% of that range; pivots within 10% of range are one level; a level needs ≥ 2 touches to show and its strength is the touch count. Fires when the net is within 10%-of-range of such a level *and moving into it*, even if that is not a fresh 1-year extreme. |
| **COT turning** | a **26-week** extreme was hit in the last ~6 weeks and the net has since unwound ≥ 15% of that window's range — longs leaving / shorts covering, which is *when* the trend change usually happens |

Sign-aware: "least short in the window" is **not** a stretched long. It is a contrarian read
— when everyone is already positioned one way, there is no one left to push the trend further.

**Why levels, and does it work?** A walk-forward test over 10 years × 6 currencies (clusters
built only from history before each week): a net sitting on a **≥ 3-touch** level that was
**not** also a 1-year extreme led the reversal by **+1.3% over the next 8 weeks, 68%
directional** (n = 80). 2-touch levels showed almost nothing — so the pull scales with touch
count. Like the rest of COT it is a slow, multi-week read, not a one-week timing call.

**The flag pulls the score toward the reversal** (`config.py: cot_reversal_adjust`,
`COT_REVERSAL_PULL`). It is not one of the weighted legs — it is an additive shove applied
to the blended score *after* the blend, before FX centring:

| State | Pull |
|---|---|
| **COT extreme** / **COT level** (stretched, or on a proven level, not yet turning) | `0.30 × \|score\| + 3.0` (FX) / `+ 8.0` (commodity) |
| **COT turning** (extreme already unwinding — reversal in motion, higher conviction) | `0.50 × \|score\| + 5.0` (FX) / `+ 14.0` (commodity) |

A **COT level** hit additionally scales the pull by touch count: `× 0.6` at 2 touches,
`× 1.0` at ~3, up to `× 1.6` at 4+ — putting the weight where the backtest found the edge.

Direction is set by **which side is crowded**, not by the score's own sign: crowded longs
(`stretched long` / `long unwinding` / `at long ceiling`) pull the score **down**, crowded
shorts (`stretched short` / `short covering` / `at short floor`) pull it **up**. Sized to
move a mid-strength name by ~8–13 points — visible against the rest of the board without
overriding the checklist and news. It shows as its own **COT extreme** row in the "what moved
each score" breakdown, and the card's Positioning note states the points applied and lists
the proven levels.

**History.** `cot_history.json` (Leveraged Funds, TFF report — plus Asset Manager and Dealer)
and `cot_history_commodity.json` (Managed Money, disaggregated — plus Producer and Swap) hold
**~523 weekly reports back to 2016-08** (10 years). `fetch_cot.py backfill_cftc 10` pulls the
lot in one query per contract from CFTC's public Socrata feed (`publicreporting.cftc.gov`,
data to 2006) — pass `3` / `5` / `7` / `10` for the depth you want. Net values match
tradingster exactly. Every weekly `fetch_cot.py` run appends the new report; the older
`backfill N` (weeks, via tradingster page-scraping) is a fallback.

The COT-leg backtest over the deep history (`backtest.py 520`, ~513 weeks, 1-week-forward
rank correlation): **leveraged mean ρ −0.015 (t −0.77), asset_manager −0.031 (t −1.54)** —
neither carries forward information at the 1-week horizon, which is exactly why COT is
weighted 0.15 and used for these context flags rather than as a directional call.

### Which COT category (this one matters)

The first build used **Asset Manager** and the board came out inverted: EUR scored strongest,
AUD weakest, while AUD was in fact the best-performing currency on the board. Measured against
realised price (rank correlation of COT score vs currency move, 2026-08-24):

| Horizon | Asset Manager | Leveraged Funds |
|---|---|---|
| 1 week | −0.09 | +0.49 |
| 2 weeks | **−0.60** | **+0.94** |
| ~5 weeks | +0.26 | +0.14 |

Asset Managers are real-money hedgers — they hold foreign assets and short the currency future
against them, so they sit structurally short currencies that are rallying. For EUR, GBP and AUD
the two categories were on *opposite sides* of the market. Leveraged Funds is the speculative,
directional money — the FX analogue of Managed Money in the commodity report — and that is what
a momentum-style positioning score needs.

Set by `COT_CATEGORY` in `config.py`.

**But do not overclaim this.** Those numbers compare today's score against price that had
*already happened* — backward-looking, and on 6 observations. A proper lagged backtest
(`backtest.py`, 14 weekly reports, entered at the Friday release, measured on FORWARD returns)
is far more sober:

| Hold | Asset Manager | Leveraged |
|---|---|---|
| 5 days | −0.003 | **+0.107** |
| 10 days | −0.184 | −0.118 |
| 28 days | −0.271 | −0.261 |

Leveraged beats asset_manager at every horizon, so the category switch stands. But **neither
predicts next-week returns**, and both turn contrarian as the horizon extends — crowded
positioning precedes reversal. That is why COT's weight was cut from 0.30 to 0.15: it earns
its place as context and as the `crowded` squeeze flag, not as a directional call.

### USD is a special case

USD's own contract is the ICE dollar index — only ~48k open interest against 805k for EUR —
while every other contract is *already* a position on that currency versus the dollar. Scoring
USD from the thin contract alone was the main source of incoherence. USD's COT is now 75% the
inverse of the open-interest-weighted basket and 25% its own contract.

**Open interest** is direction-less on its own, so it is read against positioning: rising OI
with rising net longs is new money buying; rising OI with falling net longs is new money
selling; falling OI is liquidation and gets half weight.

**News** scores each release as `(actual − forecast) / scale`, clipped to ±1, sign-flipped for
indicators where higher is worse (unemployment, claims, deficits), weighted by impact tier,
then decayed with a 36-hour half-life and squashed with `tanh` so one busy morning cannot
dominate.

## CSM tab: CM Strength meter

The CSM tab runs the method of the MT4 "CM Strength" indicator (`cm_strength.py`): for each
of the 28 major pairs, where price sits in today's high-low range (day starts 17:00 New York),
bucketed 0-9; the base currency takes the bucket, the quote currency 9 minus it; a currency's
strength is the average of its 7 pairs. Arrows compare with 30 minutes earlier. Prices are
Yahoo 5-minute bars, recomputed on every refresh, so the page states the price time. It is
display only and feeds no score. The old livecharts.co.uk meter (`csm.py`) is kept as a
backup: refresh.yml still refreshes its cache, but it is not rendered.

**Live from MT4.** With `cm_strength.LIVE_URL` set to a Firebase Realtime Database URL, the
tab streams `csm/live.json`, written every few seconds by the "CM Strength Live" EA in MT4
(the indicator's own scores on the broker's prices). The EA sends at least every 60 s, so
after `LIVE_STALE_S` (3 min) of silence the status turns amber ("MT4 offline since …") and
the tab shows whichever is newer: MT4's last values or the Yahoo table's prices. It goes
live again by itself when MT4 sends. The page only reads; the
database secret lives in the EA's inputs on the PC.

### MACD Divergence Board

Under the meter, `macd_divergence.py` marks MACD (12, 26) divergences on M15 to D1 for the 28
pairs, gold, silver and WTI. It uses the rule of chart.panicops.com's board (hidden, i.e.
trend-continuation, divergence only) on Yahoo prices. Only closed bars count, so a printed
signal does not vanish. Display only: it feeds no score or alert. It is unrelated to
`divergence.py`, which compares COT with retail positioning.

## The 31-indicator checklist

Seven categories. Started 7×4=28; on 2026-08-30 three FX-relevant drivers that were reaching
the score only through the news leg (if at all) were added: **consumer confidence** (auto)
and **retail sales YoY** (auto) to Economic Growth, and **fiscal balance** to Geopolitics &
Risk. Fiscal balance is **manual**, not auto — the monthly budget prints are seasonal and
unit-inconsistent across countries ($bn / C$ / % of GDP) and a near-zero previous value pins
the direction score, the same reasons Debt level is manual. Each category stays equally
weighted (1/7), so adding indicators changes a category's internal average, not its share of
the score. Two sources fill it:

- **auto** — any indicator with a released datapoint behind it. Mapped from calendar
  surprises as `3 + 2 × surprise`, so an in-line print sits at neutral 3. Policy rate and
  rate differential come from actual central-bank decisions via `fetch_rates.py`.
- **manual** — judgment calls with no single release behind them: expected rate change,
  real yield, inflation vs target, CB stance, next-meeting expectation, QE status, FX
  intervention risk, political stability, risk premium, safe-haven status, debt level,
  fiscal balance.

Anything unset is **held at neutral 3 and reported as unset** rather than counted as a real
reading — the dashboard shows a `% measured` figure per currency so you can see how much of
the score is actually evidenced. Current coverage runs 36–57%.

To set a manual score, edit `data/fundamentals_manual.json`:

```json
{ "JPY": { "FX intervention risk": 2, "CB stance": 4 } }
```

Values are 1–5. They override the auto value for that indicator and survive rebuilds.

## When a feed fails

Every input can fail, and the rule throughout is the same: **never present remembered or
degraded data as if it were current, and never throw away good data to represent a
failure.** `python freshness.py` prints where every input stands; the dashboard shows the
same thing next to the build time, and `test_reliability.py` holds a failing case for
each row below.

| Failure | What happens |
|---|---|
| Calendar fetch fails | The cached events are **re-scored against the current clock**, not reused as they stand. The news leg is 40% of the blend and time-decayed, so handing back a stored score re-asserts evidence that has since decayed. Past 4 half-lives (`CACHE_MAX_AGE_H`) the leg is withdrawn to 0 instead of carried. |
| Policy-rate fetch fails | The **last confirmed rate is kept**, marked `stale` with a day count, and `diff_vs_usd` recomputed against whatever USD rate is in force. A rate is a fact with a date on it, not a decaying reading — writing `None` over it dropped both interest-rate indicators to unset and moved the board. Past `CARRY_MAX_DAYS` (120) it is withdrawn rather than carried. |
| A COT contract is missing | USD falls back to the **basket alone** (the other seven contracts are already positions on the dollar) instead of raising `KeyError` and taking the whole board down for the sake of the minority 25% leg. A currency missing from a cached checklist or OI file costs that leg, not the build. |
| A phone alert fails to send | It goes on a **durable retry queue** (`alert_queue.py`, `data/alert_queue.json`) and is resent at the start of a later pass, with widening backoff. Both watchers previously marked a story seen before trying to deliver it and saved that state either way, so a failed alert was never retried. An alert older than `MAX_AGE_H` (6h) is dropped rather than delivered late, and the drop stays on record for the health report. |

Freshness budgets live in `freshness.py: INPUTS`. A budget is "how old can this be before
it is suspect", not a cadence — COT is weekly by nature, so its budget is in days.

### What the build timestamp does not tell you

`built_at` is when the HTML was written. It is stamped fresh every run whatever the run
managed to fetch, so a page assembled from a cached calendar and carried-over rates used
to look identical to a healthy one. `scores.json` now carries an `inputs` row per input
with its real as-of time, and the page names anything past its budget.

## How the watcher publishes its feed

The news-watch loop alerts the phone, then publishes the in-app feed (and the dedup state
riding with it) to `main` so the dashboard can show it. That publish is
`publish_state.py`, and it deliberately **never rebases**.

It used to `git commit` on the checked-out SHA and `git pull --rebase`. A scheduled run is
handed the SHA from when it was *created*, which can be an hour before it actually starts
behind the previous 5.5-hour loop. If that loop pushed in the gap, the new run's first
commit conflicted on the data files, the rebase aborted, and **no feed update reached
`main` for the entire run** while the run itself stayed green. That happened on
2026-10-10 (run 38081932047: created 19:59Z, started 21:18Z, previous loop pushed 20:46Z).

`publish_state.py` instead fetches `main`'s current tip, merges each watcher-owned file
field by field, builds a commit **on that tip** with only those files replaced, and
pushes it, starting again from a fresh fetch if `main` moved meanwhile. So:

- **It cannot conflict, and it cannot revert anything else.** `cloud_pulse.json`, the
  manual override files and all code are taken from the tip untouched.
- **The watcher keeps running exactly the commit its tests passed.** HEAD, the index and
  the working tree's code are never touched; only the data files change.
- **Nothing is lost and nothing is sent twice.** The cache can be *older* than `main` (a
  run cancelled by a deploy never saves it but may already have published), so neither
  side simply wins. Feed entries, scores and history are unioned; a story either side
  has seen stays seen; a retry delivered on one side leaves a tombstone so the other
  side's older copy cannot resurrect it; a newer logged override removal beats an older
  override. A `--sync-in` step merges `main` in before the first pass for the same reason.
- **A stuck publish is loud.** Each failure is an Actions warning; three in a row or 30
  minutes failing is an Actions error and a `publish` issue in `selfcheck.py`'s health
  report; and the run ends **red** (`publish_state.py --final`) if the feed never made it,
  instead of green with a frozen feed. Status is in `data/publish_status.json` (cached
  between runs, never committed).

**Only the watcher's own files can be published.** `publish_state.ALLOWED` is a frozen
allowlist of the eight state files. It is checked twice per publish: the merged file names
(also before `--sync-in` writes anything), and the commit actually built, via
`git diff-tree` against the tip. A refusal is recorded and surfaced like any other failure,
and never reaches `main`.

**Merging also updates what the watchers read.** The merged result is written back to the
working tree, so the next pass's dedup (`load_seen`, `theme_claim`) and retries
(`alert_queue`) run from it. The tests prove this through those loaders themselves.

### Known limits

- **A retry can be sent twice after a deploy-cancelled run.** If a queued alert is
  delivered after a run's last publish, and that run is then cancelled (an engine push
  cancels the watcher on purpose), its delivery tombstone exists only in that run's
  unsaved state. The next run can send that alert once more. It needs a deploy inside
  that window, and queued alerts expire after 6 hours.
- **Hand deletions are undone.** The merges are unions, and a union cannot see a deletion.
  An entry removed by hand from one of these files on `main` comes back on the next
  publish if the watcher's copy still has it.

A pass with no new feed entry exits immediately with no network call, so this does not
add commits or traffic. `test_publish_state.py` reproduces the incident against real git
and covers a concurrent push, a failed push, an older cache and duplicate prevention.

## Self-correction, and what constrains it

`selfcheck.py` can downgrade a decode lean that is measurably not working (see the file's
own header for the scoring). Three constraints stop it acting twice on one body of
evidence:

- **A second notch must be earned.** `MIN_NEW_N` (15) newly scored calls since the last
  notch, and `MIN_HOURS_BETWEEN` (24h). The calls behind a verdict are already on file
  when a notch is applied, so without this the next run read the same numbers and cut the
  lean again — two notches, the floor, off one sample, 30 minutes apart.
- **Every change is on the record.** `data/override_history.json` keeps the action, the
  before/after notch and the evidence it acted on. `python selfcheck.py --history` prints
  it. The override file alone says what the state is and nothing about how it got there.
- **It is reversible.** Recovery restores one notch at a time rather than deleting the
  override outright, and `python selfcheck.py --rollback <cat.instrument>` (or `all`)
  undoes a notch by hand. The gap between `RECOVER_EXCESS_PP` (−2pp) and
  `BAD_EXCESS_PP` (−10pp) is deliberate hysteresis, so a lean sitting near the threshold
  cannot flap between downgraded and restored every run.

Still true, and unchanged: it can only ever **weaken** a lean, never flip or strengthen
one. Flipping stays a human decision.

## Tests

```
python test_commodity_decode.py   # the news decoder - 79 checks
python test_reliability.py        # freshness, outages, delivery, corrections - 66 checks
python test_publish_state.py      # feed publishing against real git - 88 checks
python test_cot_table.py          # Legacy COT tables + 50-week reports - 142 checks
python ../pi/test_pi_check.py     # the Raspberry Pi report trigger - 35 checks
python test_cm_strength.py        # the CSM tab (CM Strength meter) - 111 checks
python test_rates.py              # policy rates from the calendar - 35 checks
```

All are stdlib-only and run offline. `test_reliability.py` works against a temporary
data directory, so running it never touches live pipeline state.

### They gate every deploy

`.github/workflows/tests.yml` is a reusable workflow (`workflow_call`) that runs every
suite. Every workflow that executes engine code calls it as a job and depends on it:

| Workflow | Gated job | What it would otherwise do |
|---|---|---|
| `refresh.yml` | `refresh` | publish `dashboard.html` to GitHub Pages |
| `news-watch.yml` | `watch` | classify headlines, buzz the phone, commit the feed |
| `oi-cloud.yml` | `capture` | run `oi.py --merge` and push to `main` |

It has to be `workflow_call` rather than a standalone test workflow. A separate run
proves nothing about a deploy: the two are different events and can sit on different
commits, so the `*/15` schedule would publish code whose tests had never run, or had
failed an hour earlier on a different SHA. Called with `uses:`, it runs **inside the
caller's run at the caller's commit**, and `needs: tests` makes the deploy wait. There is
no path to Pages, to the phone or to a commit that skips it — `workflow_dispatch`
included. A new workflow that runs the engine needs its own `needs: tests`.

Two properties the gate enforces on the tests themselves, so they stay trustworthy:

- **No secrets reach the test job**, and `NTFY_TOPIC` / `TELEGRAM_TOKEN` /
  `TELEGRAM_CHAT_ID` are pinned empty so a repo-level default cannot leak in. A step then
  re-runs every suite with `urlopen` replaced by a spy and fails if any tried to reach
  ntfy or Telegram. Measured: none makes a single outbound request.
- **`engine/data` must be byte-identical** after a run. Those files are committed and
  restored from the Actions cache, so a polluted one outlives the job and reaches the
  dashboard. Gitignored files count too (`git status --ignored`): most generated state, such
  as `cot_legacy.json`, is ignored, and a plain status would not see a test writing it.

### The full build check (`build-check.yml`)

The suites above are offline. A pull request that touches `engine/**` or a workflow also
gets a **full build with real data** before it can be merged: from the committed state only
(no cache restored or saved), `run.py bootstrap` runs every fetch exactly as an empty
production cache would - including the one-time ~4-year CFTC Legacy backfill - then the
pages / flagship / OI render steps as in `refresh.yml`. Read-only token, no secrets,
notifier variables empty, and any attempt to reach ntfy or Telegram is blocked and fails the
job; nothing is deployed, committed or cached. Then:

- `check_build.py dashboard.html --require-history 200` re-derives every COT summary cell,
  every figure of all 16 50-week reports, the Max/Min/13-wk rows, the chart and every Long/
  Short colour and percentile from the stored CFTC rows with its own arithmetic (it does not
  call `cot_table.py`), checks every internal link resolves, and that each market has 200+
  weeks stored (the backfill ran);
- `check_layout.py` opens the page at 1280×900 and 390×844: tables fit or scroll in their
  box with the first column pinned, no page-level sideways scroll, every report opens from
  its link with a drawn chart, header and date column stay pinned, tapping a shaded figure
  shows its percentile, *Show percentiles* reveals every label. It also taps a summary row
  for real (the page must not move; Back must close the report and return to the same
  place), uses each report's back link, opens every card's *50 wk* link (Leveraged Funds /
  Managed Money history) and checks only the open report is laid out. Screenshots are kept.
- `measure_phone.py` (measurement only) loads the live page, this build, and this build with
  closed reports laid out (the old CSS) on an emulated mid-range phone - CPU 4x slower,
  slow 4G - three times each, and prints the medians: size, download, first paint, DOM ready,
  main-thread long tasks, and how fast opening the tab / a report / tapping a figure /
  *Show percentiles* reaches the screen.

Closed 50-week reports are `display:none` until opened (`:target`), so only the open one is
laid out; before that change, laying out all of them was most of the page's phone load time.

The built page, the CFTC store and the screenshots are the run's `build-check` artifact.

For the watcher the gate is a deliberate tradeoff, and it matches that workflow's own
rule that a stale classifier is worse than a gap: if the suites fail, no alerts go out at
all rather than a broken decoder sending calls that point the wrong way. Fix the test
rather than routing around it.

## Refresh

`auto.py` runs every 15 minutes from a Windows scheduled task named **FX Strength Desk**.
It pulls the calendar (cheap), then exits without touching anything else unless:

- an event that had no `actual` last run now has one → `news` rebuild
- more than 20 hours since the last rebuild → `daily` rebuild
- it is the weekend and the COT on file is ≥7 days old → `cot` rebuild

Exit code 10 means "nothing to do". Output appends to `data/refresh.log`.

```
schtasks /query /tn "FX Strength Desk" /fo LIST /v     # inspect
schtasks /run   /tn "FX Strength Desk"                 # run now
schtasks /delete /tn "FX Strength Desk" /f             # remove
```

This costs nothing per run — it is plain Python, not a Claude session.

## Data sources

| What | Where | Notes |
|---|---|---|
| COT positioning, open interest | **CFTC Socrata** `publicreporting.cftc.gov` (primary) / tradingster.com (local fallback) | codes in `config.py`; CFTC is a government API with no datacenter-IP blocking, so it works from CI. `cot.json` records which source was used. |
| Calendar, actuals, forecasts | TradingView economic-calendar API | needs an `Origin` header |
| Policy rates | same API, longer window | paged — see below |
| Fed speaker calendar | federalreserve.gov/json/calendar.json | official JSON, **UTF-8 BOM** — decode `utf-8-sig` |
| BoE speeches | bankofengland.co.uk/rss/speeches | RSS, published items (backward-looking) |
| ECB speeches | ecb.europa.eu/rss/press.html | RSS, speeches mixed with releases |
| Rate probabilities | centralbank.watch | server-rendered; no Fed, no RBNZ |
| FX prices (validation only) | Frankfurter ECB daily reference rates | needs a browser UA or 403 |
| Commodity prices | Yahoo Finance chart API, `GC=F` / `SI=F` / `CL=F` | needs a browser UA; front-month futures |

Two gotchas worth remembering:

- The calendar API **caps a response at 2000 rows and truncates from the start of the
  range**, so a long window silently returns the *oldest* events. `fetch_rates.py` pages it
  in 40-day slices. Do not widen a window without paging.
- The ForexFactory weekly JSON (`nfs.faireconomy.media`) **carries no `actual` field** —
  only title, country, date, impact, forecast, previous. It cannot be used for release
  detection. It also rate-limits (429) under repeated fetches.

## Central-bank commentary

The two economic calendars between them listed **11 commentary events — 1.5% of all events,
9 of them USD, and zero for EUR, GBP, NZD and CAD.** The banks publish their own schedules,
which are far more complete: `speakers_official.py` adds 775 Fed calendar entries (speeches,
testimony, FOMC), ~50 BoE speeches and the ECB press feed. Total commentary went 11 → 834.

`data/ff_archive.json` accumulates the ForexFactory weekly feed, which only ever serves the
current week — without it, past commentary vanished every Monday.

The **pending** list is capped to the 12-day scoring decay window. The bank calendars reach
back years; without the cap the list ran to 814 speeches that could no longer move the score
even if scored.

## Rate expectations (the FedWatch input)

CME FedWatch itself is unreachable — cmegroup.com returns 403 here. rateprobability.com was
checked and **rejected**: it served January 2026 meeting dates and stale policy rates (BoJ
0.75% when the 31 July decision printed 1.00%). centralbank.watch is current and
server-renders its numbers, but covers only the ECB, BoE and RBA.

Gaps go in `data/rate_expectations_manual.json`, filled by the daily research pass with the
source and date recorded. Probabilities drive the *Next meeting expectation* and *Expected
rate change* indicators as `3 + 2 × (P(hike) − P(cut))`.

## Open interest: daily CME OI (oi.py)

The **Open interest** tab and the standalone `open-interest.html` page show daily CME
futures + options open interest, rendered by `oi.py` from `data/oi_history.json`.
Futures still arrive from the PC workbook or a Pi sync. Those cells stay preliminary:
a later final bulletin does not overwrite them.

Options are raw outstanding contracts (calls plus puts on the standard full-size future,
monthly and weekly), not a futures-equivalent figure. They are read from daily-bulletin
files the user already downloaded. Nothing here fetches CME.

```
pdftotext -layout section.pdf section.layout.txt   # poppler; or pass the PDF if pdftotext is on PATH
python bulletin_oi.py report section.layout.txt
python bulletin_oi.py apply --data data section.layout.txt
```

`report` prints the coverage and the futures revision and writes nothing. `apply` fills
`oi_opt` on that trade date only. The first options day has no change. A workbook seed
updates futures and leaves a final options reading in place.

The same PC can import a CME **VOI Totals** workbook instead of the bulletin. These are
the binary .xls files (one per asset class: Energy, Metals, FX) with columns Name, Type,
Globex, Clear Port, Volume, Open Interest, Change. They do not print a trade date or a
preliminary/final status, so both have to be typed. The command reads the files on disk
and does not contact CME. `report` writes nothing.

Daily routine. Upload the three VOI Totals files (Energy, Metals, FX). From `engine/`,
pass the trade date and the status yourself — they are not in the workbook:

```
python voi_totals_oi.py report --date YYYY-MM-DD --status preliminary energy.xls metals.xls fx.xls
python voi_totals_oi.py apply --date YYYY-MM-DD --status preliminary --data data energy.xls metals.xls fx.xls
```

Use `--status final` only for a final session. A preliminary file never replaces a final
options reading. Apply the older date first when loading more than one day, so the later
day has a change; the first day of the series has none. Commit `engine/data/oi_history.json`.
The 15-minute Pages rebuild checks that file out and renders from it. `oi.py --render-only`
does not rewrite it, so the options stay on the Open interest tab and on `open-interest.html`.
`sync_cloud.py` merges the PC's copy into the published archive. A futures-only local file
updates futures and does not delete stored options. If that machine is still running the
old replace, `.github/workflows/keep-oi-options.yml` puts the omitted fields back from
the previous commit. Futures numbers in the new commit stay as they are.

The page shows, for GC, SI, CL, 6E, 6B, 6J, 6A, 6N, 6C and 6S: total, calls, puts, the
change when one exists, the trade date, and PRELIMINARY or FINAL. The label is raw contract
counts (calls + puts), monthly standard options only. A missing figure is a dash. Futures
rows on the same page are left as they were.

Only the standard futures row and the standard options row are kept: GC Gold, SI Silver,
CL WTI (`Crude Oil Futures` / `Crude Oil Option`), and 6E, 6B, 6J, 6A, 6N, 6C, 6S.
Micros, minis, crosses, weeklies, related and financial WTI products, and natural gas
are left out. Natural gas is not JPY (on the bulletin that option's code is 6J). Options
are raw contract counts, calls plus puts. This workbook path uses the monthly FX option
only. `bulletin_oi.py` can add weekly FX options on top of the monthly series, so the
two totals are not the same series: they are stored under different `oi_opt_basis`
values and are not differenced against each other, and one is not written over the other.

A preliminary file does not replace a final options reading. Futures cells are not
written by this command, including when that date has no futures stored yet. The report
prints the file's futures figure beside the stored one and leaves the cell alone. The
first options day has no change.

`fetch_oi.py` (the commodity-score OI leg, `SOURCE="cot_weekly"`, CFTC-based) is a separate
concern and is unchanged.

## Options Futures-Equivalent OI (options_oi.py, PR #12 — data only)

A separate, observational layer: how much delta-adjusted options exposure sits behind each
market, from CFTC data alone. It is **not** exchange option-contract OI, and it is kept out of
the trading signal.

Why not CME: call/put/strike OI lives only in CME's licensed Daily Bulletin, which the terms of
use forbid us to automate, redistribute or display publicly, and whose server blocks scripted
access anyway (see the PR #12 review notes). CFTC public-reporting data is the **preferred
source for this public feature** and avoids the CME redistribution/automation concerns
identified in the audit; it is US-government public data with historical archives. (This is a
sourcing choice to steer clear of those concerns, not a blanket legal opinion on either feed.)

* **The number.** The CFTC publishes every market twice a week from the same positions:
  *Futures-Only* and *Futures-and-Options-Combined* (each trader's options folded into the
  futures contract they are options on, delta-adjusted, in futures-equivalent contracts). So

      options futures-equivalent OI = combined open_interest_all − futures-only open_interest_all

  is a **weekly, delta-adjusted options-exposure** measure, not a count of option contracts, and
  it says nothing about calls, puts, strikes or expiries. The methodology sentence the UI must
  show is fixed in `options_oi_config.METHODOLOGY`.
* **Mapping.** The CFTC codes come from `config.py` (the COT system's verified mapping — one
  mapping, not two). The only addition is COMEX Copper (085692). Seven FX currency contracts use
  the **TFF** report, four commodities use the **Disaggregated** report; futures-only and
  combined are always read from the *same* family. Dataset ids are in `options_oi_config.SOURCES`
  (TFF `gpe5-46if`/`yw9f-hn96`, Disaggregated `72hh-3qpy`/`kh3c-gbw2`).
* **Fail-closed.** A market/date is calculated only when both reports carry the exact same CFTC
  code, report date, family and contract-unit definition. Any mismatch, a missing side, or a
  combined OI below futures-only (impossible legitimately — options only add exposure) is
  excluded with a reason, never shown as a value or a negative.
* **History & metrics.** Both reports run from 2006-06-13, so the series is genuinely
  backfilled (~1061 weekly observations per market), never reconstructed. Per market:
  options share of combined OI, weekly change and % change, 13- and 52-week averages, 52-week
  percentile (inclusive rank), 52-week high/low. Windows shorter than their length report the
  real sample size, never padded.
* **No call/put claims, no direction.** This source cannot give call/put, strike, expiry, max
  pain or gamma, and it cannot say whether an option was bought or sold — so PR #12 adds no
  such field and no signal. The three USD-quoted pairs carry an `inverse` flag (raw OI needs no
  inversion; a *future* signed field would).
* **Possible later extension (not built).** Subtracting a trader category's futures-only
  position from its combined position is mathematically valid and would give a *derived options
  futures-equivalent category position* — deliberately named to keep it distinct from actual
  option contracts / OI, which it is not. It is only noted here; PR #12 builds no such field and
  turns it into no signal.
* **Isolation & reliability.** Reads only `publicreporting.cftc.gov`, with its own requests — no
  CME, no Myfxbook, no credentials, never the Myfxbook budget. The generated
  `engine/data/options_fe_oi.json` (gitignored, public-safe CFTC data) is rebuilt each refresh
  as a `continue-on-error` step, so a CFTC hiccup never touches the COT refresh, Myfxbook, the
  scanner, the backtest or the deploy. Tests: `test_options_oi.py`.

## Files

```
config.py           currencies, commodities, CFTC codes, the 31 indicators, blend weights
fetch_cot.py        COT positioning + open interest (currencies AND commodities) + weekly history
cot_history*.json   32-week speculative-net history -> the COT-extreme / positioning-turn read
fetch_prices.py     commodity daily closes from Yahoo Finance (trend + validation)
fetch_fx_prices.py  recent FX moves vs USD from Frankfurter (the directional / retracement read)
commodities.py      the gold/silver/WTI track - COT + OI + trend + manual overlay
fetch_calendar.py   calendar, actuals, news surprise scoring
fetch_rates.py      policy rates (paged)
fetch_oi.py         open-interest signal, swappable source
speakers_official.py  Fed / BoE / ECB own speaker calendars
rate_expectations.py  market-implied hike/hold/cut probabilities
fundamentals.py     the 31-indicator checklist
score.py            blend, ratings, pair ranking
validate.py         per-currency AND per-pair check against realised FX moves
backtest.py         lagged forward-return backtest of the COT leg (caches COT history)
backtest_blend.py   forward-return backtest of the WHOLE signal, component by component
backtest_cot_levels.py  walk-forward test of the proven-recurring-level read
news_watch.py       breaking-news -> ntfy phone alert (its own 15-min workflow)
alert_queue.py      durable retry queue for alerts the phone did not get
publish_state.py    publishes the watcher's feed + state to main without rebasing
freshness.py        per-input as-of/age/budget -> scores.json + the page
test_reliability.py failing cases for freshness, outages, delivery, corrections
cot_table.py        Legacy COT tables + 50-week reports (CFTC 6dca-aqww)     -> COT tab
yields.py           2y/10y benchmarks, curve, real yield, differentials  -> Yields tab
seasonality.py      15y monthly seasonal bias, drift removed             -> Seasonality tab
sentiment.py        retail crowd from CFTC non-reportable, contrarian    -> Sentiment tab
indices.py          the S&P / Nasdaq / Dow track                         -> Indices tab
fetch_index_prices.py  index daily closes from Yahoo (feeds indices.py)
matrix.py           8 currencies x 18 factors, the agreement grid        -> Matrix tab
build_dashboard.py  renders dashboard.html
template.py         the HTML shell
run.py              pipeline runner
auto.py             change detection - what the scheduler calls
refresh.cmd         scheduled-task wrapper
data/               fetched JSON, manual overrides, state, log
```

## The add-on tabs

Five tabs added 2026-09-08, each with its own module and its own JSON. Every one is wrapped
so that a bad feed costs that tab and nothing else — the strength board must always rebuild.

**Matrix** — the eight currencies against eighteen factors, colour-bucketed to ±2. Modelled
on a commercial terminal's layout, with one deliberate difference. That design scores each
factor as a discrete ±2 and takes the plain **sum**, so all eighteen are weighted equally on a
±36 scale. It reads well and it is worse: it gives seasonality the same vote as CPI, and it
collapses a 0.1% inflation beat and a 1.0% beat into one cell. Here the grid and the buckets
are kept, every cell carries its real continuous value on hover, and the headline stays the
**weighted** score. What the grid adds that the score cannot is *agreement* — a +12 built from
fifteen mildly bullish factors is a different trade from a +12 built from one huge news
surprise against a bearish everything-else. Rows where the factor count and the weighted score
disagree are marked.

**Yields** — 2y and 10y benchmarks, the curve, the ex-post real yield and the differentials.
The front end leads the blend because it prices the policy path rather than term premium. EUR
is the German bund, CHF the Swiss confederation bond. Source is TradingView's scanner symbol
endpoint. FRED is the textbook source for real yields and breakevens. Its CSV graph endpoint
times out from here, but the keyed API host `api.stlouisfed.org` is reachable and only wants a
free API key — worth wiring up when there is one. Until then the real yield is nominal minus
headline CPI.

**Seasonality** — fifteen years of monthly returns per pair, metal and index. The headline
figure is the **excess**: the month's average minus that instrument's *own* average month.
That subtraction is the whole module. On raw numbers the S&P has risen for fifteen years, so
every one of its twelve months looks bullish and the table says nothing. Reliability is a
t-test on the excess at |t| ≥ 1.8 — an earlier cut also demanded a hit rate decisively off
50% and that was wrong, because it deleted the September equity swoon, which is a large
negative mean out of a few severe years with a coin-flip median. Those are flagged
`tail_driven` instead. The tab runs 408 tests, which it says on the page.

**Sentiment** — retail crowd positioning, read backwards. The number is the CFTC's
**non-reportable** column: every account too small to have to file, across the whole regulated
futures market. Better than Myfxbook or DailyFX/IG on every axis except cadence — those
describe one broker's book, this describes the market, but it is Tuesday data published
Friday. Arrives free in the COT pull `fetch_cot.py` already makes. Scored flat through the
middle of the 3-year range and only ramping near the edges, because positioning is contrarian
at extremes and noise in between.

**Indices** — S&P 500, Nasdaq 100, Dow, on the same footing as the commodity track and for
the same reason. Seasonality earns a 0.15 leg here and nowhere else, because equities have the
clearest seasonal pattern on the desk. Real yields are deliberately **not** a leg: the link is
real, but the trend leg already carries most of what a yield shock does to an index, and a
second leg moving with the same shock would let one macro event hit the score twice. The Dow
trades as the *micro* e-mini in the CFTC report (~43k open interest against the S&P's 2m), so
its positioning legs are thin and the row says so.

CHF joined the currency board at the same time, taking it to eight — config, calendar country
map, policy rates and the COT history all had to learn about it.

**COT report tables** (added 2026-10-11, top of the COT tab) — the two classic weekly
summaries, *Major Currency Pairs* and *Major Commodities & Indexes*, plus a 50-week report for
every row. Source for every figure, current and historical: the CFTC **Legacy report, Futures
Only** (Socrata `6dca-aqww`); rows not marked `FutOnly` are rejected. A separate view — the
Leveraged Funds / Managed Money figures and every score are untouched, and Legacy
Non-Commercial is never relabelled as either. `cot_table.py` holds the data and the maths, the
renderer is in `build_dashboard.py`; the module docstring is the full specification.

- **Storage** `data/cot_legacy.json` (gitignored, in the refresh cache): the ORIGINAL futures
  positions per contract and week, validated against CFTC's own identity (non-commercial +
  spreading + commercial + non-reportable = open interest, each side). History accumulates;
  a fetch never drops older weeks (cap 520).
- **Pairs**: CAD, CHF and JPY long and short are swapped in both groups for USDCAD, USDCHF and
  USDJPY — in the tables, every historical week, the comparisons and the shading. USD is the
  ICE US Dollar Index future, not a pair. Each commodity/index is one named contract (code and
  CFTC name on the page); the Dow is the $5 e-mini (`124603`), never also the micro.
- **Labels**: *Total (L+S)* is a group's long + short, not open interest; *Net Difference* is
  Non-Commercial net − Commercial net, not the market's combined net; *% Chng* is N/A when the
  previous difference is zero.
- **50-week reports** live in the existing `cot50-<KEY>` layers, so a market has one layer
  holding both its Legacy report and its LF/MM history; opened from the table row and from the
  card's *50 wk* link. Laid out like the oil sheet: Non-Commercial, Commercial and Net
  Difference tables with Max/Min (over the reports shown) and 13-wk Avg rows, plus a net
  chart. Missing weeks are counted and marked, never filled.
- **Two windows, on purpose**: the *Max / Min* rows cover the 50 reports shown; the *13-wk
  Avg* the latest 13; the **colours** a longer 3-year window — each Long/Short figure's
  percentile among its own last 156 reports up to that week (point in time, mid-rank, longs
  and shorts separately). A figure can be dark without being the 50-week Max.
- **Shading**: strength = (percentile/100)², continuous — longs red, shorts blue. **Age
  fade** multiplies that by 0.75 per week back (100%, 75%, 56%, 42%, 32%, 24% …), never
  below 15%, so an old extreme stays a faint tint while an old low reading looks plain. The
  percentile itself never fades: hover/tap any figure, or *Show percentiles* labels every
  one. Positioning extremes, not signals.
- **Raspberry Pi trigger** (`pi/`, guide in `pi/README.md`): the Pi only watches for a new
  CFTC week and triggers this tested refresh build once (`cot_legacy_fetch=true`), then
  confirms the run succeeded and the page shows the week; GitHub fetches, tests, builds
  and publishes. Without the Pi the schedule below still picks the report up.
- **Updating**: Friday 15:30 US Eastern release (DST by hand); a one-time ~4-year backfill;
  a daily re-check until the next report is due, then every 30 min, every 3 h once a day late;
  a failed fetch keeps the last good data and flags it; first-seen is stamped only when a new
  report date appears. Runs inside the CI-gated refresh build — not the watcher's publisher.
- `test_cot_table.py` reproduces the published 29 Sep 2026 table from CFTC (the table's NZD
  commercial short is a typo: 54,797 vs CFTC's 64,797) and the oil sheet's 13-wk averages.

## Commodities

Gold, silver and WTI crude get their own score, section and validation line. They are **not
on the currency board**: a commodity has no central bank, no policy-rate path and no
macro checklist, and metals/oil are not zero-sum against each other, so the FX machinery
(centring, pair ranking, the 31-indicator checklist, rate-expectation odds) does not apply.

`commodities.py` blends four legs into a −100..+100 bias (`config.py: COMMODITY_WEIGHTS`):

| Leg | Weight | Source |
|---|---|---|
| Trend | 0.35 | Yahoo Finance daily close (GC=F / SI=F / CL=F): last vs the 50-day average (60) + the 20-day change (40). Leads the blend — momentum is the one commodity edge with real empirical support, and it references the same front-month contract the COT is on. |
| COT | 0.25 | CFTC **disaggregated** report, Managed Money net as a share of OI (60) + weekly flow (40) — same tanh math as the FX `leveraged` leg. Cut from an initial 0.40 to near the FX side's 0.15: a large net is *contrarian* at the extremes, so it earns its keep as context and as the `crowded` (net > 35% of OI) and `pullback` flags, not as the directional call. |
| Open interest | 0.15 | COT report OI level and weekly change, read against the Managed Money flow direction |
| Overlay | 0.25 | manual — real yields, the dollar, OPEC+ supply, demand, safe-haven bid. Held at a true 0 and reported as unset until entered in `data/commodities_manual.json`, exactly like the FX checklist. |

**Price-action check.** The score is medium-term. If the last 5 trading days have moved ≥1.5%
*against* the score, the commodity carries a **`pullback`** flag — the bias is fighting fresh
price action. The trend note also prints the 5-day change so the divergence is visible.
(Yahoo revises the front-month settlement after the session, so the trend leg can shift
slightly between runs until it finalises — the scheduled job re-fetches each run.)

Ratings use wider bands than FX (`COMMODITY_RATING_BANDS`) because the scores are **not
centred** — a commodity can sit legitimately long or short with nothing on the other side to
net against, so the FX bands would pin everything at the extremes.

The COT category is **Managed Money**, the commodity-report analogue of Leveraged Funds —
the speculative, directional money, not the producers hedging physical.

**None of this is backtested** the way the FX blend is. `data/commodity_history.json`
snapshots a score per run and `validate.py` now prints commodity score vs realised price;
revisit the weights once there are a few weeks behind it.

To set the overlay, edit `data/commodities_manual.json` (1–5, 5 = bullish):

```json
{ "XAU": { "Real yield direction": 4, "US dollar direction": { "score": 4, "note": "DXY rolling over" } } }
```

## Myfxbook retail sentiment: safeguards and the login reset

The Myfxbook tab (`myfxbook.py`, on only while the repository variable `MYFXBOOK_ENABLED` is
exactly `true`) protects the account and the page by itself:

| Safeguard | What happens | Clears |
|---|---|---|
| Failed fetches | After 3 in a row (Myfxbook down, bad response, invalid session) the next try waits 1 h, then 2 h, 4 h, at most 6 h | The next successful fetch |
| Rejected login | First rejection: no login for 6 h. Second in a row: **logins stop** until reset by hand | A successful login, or the manual reset below |
| Archive failure | The private-archive push waits 6 h after a failed attempt, as after a good one. Unarchived day files stay in the cache and are never pruned before they are archived | The next successful push |
| Old data | A snapshot older than 24 h is not shown: the tab and each card say "unavailable" with the last successful update time, still credited to Myfxbook. The page applies the same cut-off in the browser if it is not rebuilt | The next successful fetch |

The 25-minute gap, the 60-attempts-a-day budget and the 100-position display minimum apply
as before.

**One request budget.** Myfxbook documents the Community Outlook endpoint as 100 requests per
24 hours and does not say the allowance is per runner or IP, so every real request with our
account counts against one budget: production (≤ 60 a day, ≥ 25 min apart) + manual real
verifications (≤ 3 a day) stay under a safety budget of 80. A shared ledger of request
times (no data, no secrets) lives in the private archive repo; production syncs it with
each archive push and counts the manual ones, and a manual check reserves its request
there first (and is refused if the budget is used or the ledger can't be read).

**CI makes no real Myfxbook request.** Pull requests and ordinary build checks run on a
synthetic fixture snapshot with no Myfxbook credentials; any request to myfxbook.com fails
the job. For a real verification (rarely - e.g. once before an important merge), run
*build check* manually (Actions → build check → Run workflow) with **real_myfxbook_test**
ticked.

**Resetting the login lock.** When logins stop, the refresh log prints a line like
`Myfxbook: login LOCKED after 2 rejected logins ... set the repository variable
MYFXBOOK_LOGIN_RESET to 2026-10-14T09:30:00Z`, and the tab shows "latest update failed:
login stopped - credentials rejected twice".

1. Check the account by signing in on myfxbook.com; fix the `MYFXBOOK_EMAIL` /
   `MYFXBOOK_PASSWORD` secrets if they were wrong.
2. Settings > Secrets and variables > Actions > Variables: create or edit
   `MYFXBOOK_LOGIN_RESET` and set it to the exact time from that log line.
3. The next refresh logs `login lock of ... cleared` and tries once. If it is rejected again
   the 6 h wait / lock cycle starts over with a new lock time; the old value cannot unlock it,
   so the variable can be left in place.

## COT × Myfxbook retail divergence (Step 2, display only)

`divergence.py` compares the large speculators (CFTC Legacy **Non-Commercial net**) with
Myfxbook's retail crowd in the same instrument. Every setting — the orientation table for all
16 markets and the thresholds — is in `divergence_config.py`. It is shown as a card in each
market's 50-week report and as a **Positioning divergences** scanner at the top of the COT tab.
It feeds nothing: not the strength score, alerts, trading signals or the Pi. It is off whenever
Myfxbook is off.

* **Orientation, written out by hand.** Normalized net = (NC long − NC short of the future) ×
  (+1 direct / −1 inverted). CAD, CHF and JPY futures are inverted (a long JPY future is short
  USDJPY); everything else is direct; USD = ICE Dollar Index future vs Myfxbook USDX (reviewed,
  direct); ZB has no Myfxbook symbol. Only the reviewed Myfxbook symbol(s) per market are
  accepted; any other symbol → "symbol mapping uncertain".
* **COT percentile** = mid-rank of the latest normalized net among the last 50 weekly reports.
* **V1 rule** (first match): Strong Bullish pct ≥ 85 & retail short ≥ 70%; Strong Bearish
  pct ≤ 15 & retail long ≥ 70%; Bullish pct ≥ 70 & short ≥ 60%; Bearish pct ≤ 30 & long ≥ 60%;
  otherwise no significant divergence.
* **Divergence unavailable** (with the reasons) when Myfxbook is off / has no data for the
  market, the symbol is not the reviewed one, fewer than 100 positions, the retail snapshot is
  more than 3 hours old (re-checked in the browser), retail figures are malformed, or the COT
  data (latest report, 50 weeks, a range, ≤ 21 days old) is missing.
* **Weekly momentum** (supporting evidence only): change in normalized net vs the previous
  report, as % of the 50-week range; under 5% = Flat/neutral, otherwise Strengthening when it
  moves toward the side the percentile leans to, Weakening when back toward the middle.

## Step 3 baseline backtest (divergence_backtest.py)

`divergence_backtest.py` replays the **frozen Step 2 rules** (divergence_config at 79b834a - a fingerprint
check marks any other configuration as "not the baseline") over our own archived Myfxbook
snapshots and measures what the market did next. No optimisation; nothing reconstructed.

* **Inputs.** Myfxbook: production snapshots only (identified from the shared request ledger,
  accumulated in `backtest/provenance.json`); verification fetches (CI / manual) are genuine but
  were never on the dashboard, so they are excluded and counted (exact timestamp match only;
  the registry is append-only, filled by a separate step from the ledger and production state,
  and only read by the replay). COT: the production store; a report is usable only from its
  release on the **official CFTC calendar** (15:30 ET; a documented fallback for years not held)
  or production's recorded first-seen time if later. Prices: Yahoo daily OHLC, one fixed
  instrument per market (`divergence_backtest_config.PRICES`; metals / copper / oil are
  continuous front-month futures and include roll jumps).
* **Measurement (locked convention, also in every results.json).** Entry = open of the first
  daily session dated after the signal's date in the exchange's time zone; h-day exit = close
  of the h-th session counting the entry session as 1 (h = 1, 3, 5, 10); MFE / MAE over exactly
  those sessions from the entry price, signed in the signal's direction. A horizon whose
  sessions are not complete is *pending*; a gap or a null value is *missing* - nothing is
  substituted.
* **Two units.** *State events*: a run of one class per market (Bearish → Strong Bearish starts a
  new one) - for strength-transition analysis. *Directional episodes* (the primary, independent
  sample): a run of one direction per market - Bearish ↔ Strong Bearish stays one episode; it
  ends when the signal disappears or becomes unavailable, flips, or after a gap over 180 min.
* **Accounting** keeps units apart: archive rows; snapshots (production vs excluded before
  expansion); market observations (classified + unavailable by reason).
* **Statistics** at episode (primary), state-event and observation level, for every market, class, horizon and aggregate (group, direction, strength,
  COT and retail bands) with the sample size, a Wilson 95% interval for the win rate and a
  descriptive label: Insufficient (< 10 events), Early evidence (10-29), Developing (30-99),
  Meaningful (≥ 100). These labels are not significance tests.
* **Runs.** `.github/workflows/divergence-backtest.yml` - daily, manual, and on backtest PRs. 0 Myfxbook
  requests (any attempt fails the run); results go only to the private archive repo
  (`backtest/runs/...`), the log shows counts and hashes. Deterministic: the same inputs and
  the same `--generated-at` give a byte-identical `results.json`.

### Historical Performance panel (history_panel.py, presentation only)

The COT tab ends with a **Historical Performance** section (after the scanner, the current
divergence / retail cards and the COT reports; a small link under the scanner jumps to it).
It shows the latest engine run as published - it never recomputes a signal, an episode, a
horizon or a statistic, and there is no JavaScript in it.

* **Source.** At build time `refresh.yml` already has `MYFXBOOK_HISTORY_TOKEN` (only when
  Myfxbook is enabled); the panel lists `backtest/runs/` in the private repo, takes the newest
  `manifest.json` by `generated_at` and its `results.json`. The opener refuses every host but
  `api.github.com`, so the panel cannot reach Myfxbook. The page-ready view is cached in
  `engine/data/backtest_view.json` (gitignored); if the fetch fails the cache is shown with
  a stale chip (> 36 h old, or older than the newest run).
* **Headline from data**, e.g. "Insufficient sample — 5 independent directional episodes, all
  forward horizons currently pending." The unit is the independent directional episode;
  state events and signal observations are shown as diagnostics only.
* **Retail history stays private.** The page-ready view and the page carry only the band the
  episode started in, at the frozen triggers (Retail long / short 60–69% = ordinary, ≥70% =
  strong); the exact archived Myfxbook percentages exist only in the private `results.json`. A
  cached view from an older format is deleted, never shown. The COT percentile (public CFTC data)
  is shown exactly.
* **Pending is never zero.** A horizon with no completed episodes shows "Pending" in every
  column; a win rate is always printed with its n. The sample label sits next to the numbers.
* **Fails visibly.** A result that does not match the engine's schema (missing keys,
  accounting counts that disagree with the lists, unresolved state events) shows "could not be
  read" with the reason - no statistic is shown. No result at all shows "unavailable".
* Tests: `test_history_panel.py` (synthetic results produced by the real engine,
  `history_fixtures.py`); `check_build.py` and `check_layout.py` cover the section on desktop,
  phone browser and the Android wrapper.

## Caveats

Scores are a weighted heuristic, not advice. The pair ranking is a shortlist, not a signal —
location on the chart still decides the trade, per the weekly playbook. Roughly half of each
checklist score is currently unmeasured and held neutral; fill the manual indicators to make
the fundamentals leg mean more.
