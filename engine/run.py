"""Pipeline runner.

  python run.py daily      fundamentals + news + rebuild      (COT is weekly, reused)
  python run.py cot        full refresh including COT          (Saturday, after Fri 15:30 ET)
  python run.py news       same as daily; used by the release-triggered run
  python run.py bootstrap  cold start - deep COT backfill then a full cot run
  python run.py next       print the next scheduled release and exit (no fetching)

Every mode ends by rebuilding dashboard.html. Safe to run against an empty data/ - `daily`
falls back to a `cot` fetch when cot.json is missing.
"""
import json, os, sys, datetime as dt
from config import DATA
try:
    from config import INDEX_ORDER
except ImportError:                                   # older config - no index track
    INDEX_ORDER = []

import fetch_cot, fetch_calendar, fetch_oi, fetch_rates, rate_expectations, speakers, fundamentals, score, build_dashboard
import fetch_prices, fetch_fx_prices, commodities, fedwatch
import fetch_index_prices, fetch_dxy_price, yields, seasonality, sentiment, indices, matrix, ticker, dxy, fred
import myfxbook
import cot_table

STATE = DATA / "state.json"


def _state():
    return json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}


def bootstrap():
    """Bring an empty data/ up to a full dashboard: 10 years of COT history from CFTC,
    then a normal `cot` run for everything else."""
    print("Bootstrap: deep COT history from CFTC")
    try:
        fetch_cot.backfill_cftc(10)
    except Exception as e:
        print(f"  backfill_cftc failed ({type(e).__name__}: {e}) - continuing; "
              f"the extreme read will warm up over subsequent weekly runs")
    run("cot")


def _heal_cot_history():
    """One-shot top-up when the COT history predates a schema change - the crypto contracts
    (config.COT_EXTRA) and the spreading column, both added 2026-09-06, and the Swiss franc
    plus the non-reportable (retail) column, added 2026-09-08 for the Sentiment tab.
    The cloud restores cot_history.json from an actions/cache that can be older than the
    code, so without this the COT tab would miss BTC/ETH and Spread, and the Sentiment tab
    would have no percentile to measure against, until the next weekly `cot` run. Cheap
    check; the backfill only runs while the history is genuinely short, then this no-ops on
    every future run."""
    try:
        from config import COT_EXTRA_ORDER
    except ImportError:
        return
    hp = DATA / "cot_history.json"
    if not hp.exists():
        return
    try:
        hist = json.loads(hp.read_text(encoding="utf-8"))
    except Exception:
        return
    weeks = sorted(hist)
    if not weeks:
        return
    recent = weeks[-8:]
    crypto_ok = (not COT_EXTRA_ORDER) or all(
        all(s in hist.get(w, {}) for s in COT_EXTRA_ORDER) for w in recent)
    spread_ok = "spread" in ((hist.get(weeks[-1], {}).get("EUR") or {}).get("leveraged") or {})
    # The sentiment percentile wants 3 years of non-reportable history, so check a week well
    # back, not just the newest - a fresh weekly fetch would satisfy a last-week-only test
    # while leaving the percentile with a handful of observations.
    deep = weeks[max(0, len(weeks) - 130)]
    retail_ok = bool((hist.get(deep, {}).get("EUR") or {}).get("nonrept"))
    chf_ok = all("CHF" in hist.get(w, {}) for w in recent)
    if crypto_ok and spread_ok and retail_ok and chf_ok:
        return
    print(f"  COT history predates crypto/spread/retail/CHF (crypto={crypto_ok} "
          f"spread={spread_ok} retail={retail_ok} chf={chf_ok}) - backfilling 3y from CFTC")
    try:
        fetch_cot.backfill_cftc(3)
    except Exception as e:
        print(f"  heal backfill failed ({type(e).__name__}: {e}) - will retry next run")


def run(mode):
    now = dt.datetime.now(dt.timezone.utc)
    print(f"[{now:%Y-%m-%d %H:%M UTC}] mode={mode}")

    if mode == "bootstrap":
        return bootstrap()

    if mode == "next":
        cal = json.loads((DATA / "calendar.json").read_text(encoding="utf-8"))
        print(f"  next release      {cal.get('next_release')}")
        print(f"  next high-impact  {cal.get('next_high_impact')}")
        return

    cotf = DATA / "cot.json"
    cot = None
    if cotf.exists() and mode != "cot":
        cot = json.loads(cotf.read_text(encoding="utf-8"))
        # A cached cot.json can predate a schema change, exactly like cot_history.json can.
        # _heal_cot_history() repairs the HISTORY but not this file, and the tabs that read
        # the current week straight out of it then go quiet with no error: the first cloud
        # deploy of the Sentiment tab shipped empty for precisely this reason, because the
        # restored cot.json had no `nonrept` column and every instrument scored None.
        # Re-fetch whenever the cached file is missing something the current code needs.
        missing = []
        if not (cot.get("currencies", {}).get("EUR") or {}).get("nonrept"):
            missing.append("nonrept (Sentiment tab)")
        if "CHF" not in (cot.get("currencies") or {}):
            missing.append("CHF")
        if INDEX_ORDER and not (cot.get("indices") or {}):
            missing.append("indices (Indices tab)")
        if missing:
            print(f"COT: cached cot.json predates {', '.join(missing)} - refetching")
            cot = None
        # The CFTC reports twice a week from Dec 2026 (Wednesday and Friday, 15:30 US
        # Eastern - cot_table.release_at), and a holiday can push a release later. Once the
        # report after the cached one is due, ask CFTC (one tiny query) whether it is out and
        # refetch only then - so every report lands on the next refresh, not the next Saturday.
        if cot is not None:
            try:
                rd = (cot.get("currencies", {}).get("EUR") or {}).get("report_date")
                due = (cot_table.release_at(cot_table.next_report_date(
                    dt.date.fromisoformat(rd))) if rd else None)
                if due and now >= due:
                    latest = fetch_cot.latest_socrata_date()
                    if latest and latest > rd:
                        print(f"COT: cached report {rd} but CFTC has {latest} - refetching")
                        cot = None
            except Exception as e:
                print(f"COT: freshness check skipped ({type(e).__name__}: {e})")
    if cot is None:
        if mode == "cot":
            print("COT:")
        elif not cotf.exists():
            print("COT: cot.json missing - fetching")
        cot = fetch_cot.main()
    else:
        print(f"COT: reusing report {cot['currencies'].get('EUR', {}).get('report_date')}")
    _heal_cot_history()

    print("Calendar:")
    cal = fetch_calendar.main()

    # Policy rates move rarely and cost six paged calls, so they are not fetched every run:
    # daily, the same run a decision lands on the calendar (a Fed move must not wait days),
    # and every 2 h while the last fetch had to carry a rate from the cache.
    rfile = DATA / "rates.json"
    stale, why = True, "no cache"
    if rfile.exists():
        rates = json.loads(rfile.read_text(encoding="utf-8"))
        fetched = dt.datetime.fromisoformat(rates["fetched_at"])
        age_h = (now - fetched).total_seconds() / 3600
        new = fetch_rates.decisions_since(cal, fetched)
        reasons = [r for r, hit in (
            ("daily refresh", age_h >= 24), ("cot mode", mode == "cot"),
            (f"new decision: {', '.join(new)}", bool(new)),
            ("last fetch carried rates", bool(rates.get("degraded")) and age_h >= 2)) if hit]
        stale, why = bool(reasons), "; ".join(reasons)
    if stale:
        print(f"Policy rates: ({why})")
        rates = fetch_rates.main()
        print("  " + "  ".join(f"{c} {d['rate']}" for c, d in rates["currencies"].items()
                               if d.get("rate") is not None))
    else:
        print(f"Policy rates: cached (USD {rates['usd_rate']}%)")

    print("Commentary:")
    spk = speakers.build(cal)
    c = spk["counts"]
    print(f"  {c['total']} events ({spk['ff_status']}) - {c['scored']} scored, "
          f"{c['pending']} awaiting tone, {c['upcoming']} upcoming")

    print("Rate expectations:")
    exp = rate_expectations.main()
    have = [c for c, d in exp["currencies"].items() if "score" in d]
    print(f"  {exp['status']}; probabilities for {', '.join(have) or 'none'}")

    # Fed Watch - market-implied FOMC odds, recomputed from fed funds futures every run.
    # An add-on: a failure here must never stop the board from rebuilding, and the panel
    # degrades to the last good fedwatch.json on its own.
    print("Fed Watch:")
    try:
        fw = fedwatch.build()
        for m in fw["meetings"][:3]:
            d = f"  ({m['hike_delta']:+.0f})" if m.get("hike_delta") is not None else ""
            print(f"  {m['label']}  hike {m['hike']:.0f}%  hold {m['hold']:.0f}%{d}")
    except Exception as e:                                     # noqa: BLE001
        print(f"  fedwatch failed ({type(e).__name__}: {e}) - panel left as-is")

    print("Checklist:")
    fun = fundamentals.build(cal, rates, spk, exp)
    print("  " + "  ".join(f"{c} {fun['currencies'][c]['avg_1_5']:.2f}" for c in fun["currencies"]))

    print("Open interest:")
    fetch_oi.build(cot)

    # The commodity track is an add-on; a failure here must not stop the FX pipeline from
    # rebuilding and publishing. build_dashboard degrades to the last commodities.json (or
    # hides the section) on its own.
    print("Prices (for the directional / retracement read):")
    try:
        fetch_fx_prices.main()
    except Exception as e:
        print(f"  fetch_fx_prices failed ({type(e).__name__}: {e}) - keeping cached")
    try:
        fetch_prices.main()
    except Exception as e:
        print(f"  fetch_prices failed ({type(e).__name__}: {e}) - keeping cached")
    try:
        fetch_index_prices.main()
    except Exception as e:
        print(f"  fetch_index_prices failed ({type(e).__name__}: {e}) - keeping cached")
    try:
        fetch_dxy_price.main()
    except Exception as e:
        print(f"  fetch_dxy_price failed ({type(e).__name__}: {e}) - keeping cached")

    # Every block below is an ADD-ON TAB. Each one is wrapped on its own so that a single bad
    # feed costs its own tab and nothing else - the strength board must always rebuild. Each
    # panel degrades to its last good JSON, or hides itself, without help from here.
    # The market strip is pure context - nothing scores off it and no module reads its
    # file - so it is the one block that may fail without consequence.
    print("Market strip:")
    try:
        tk = ticker.build()
        print("  " + "  ".join(f"{q['label']} {q['last']:,.{q['dp']}f}"
                               for q in tk["quotes"][:5]))
    except Exception as e:                                       # noqa: BLE001
        print(f"  ticker failed ({type(e).__name__}: {e}) - strip left as-is")

    print("Yields:")
    try:
        yv = yields.build()
        print("  " + "  ".join(f"{c} {yv['currencies'][c]['y2']:.2f}/{yv['currencies'][c]['y10']:.2f}"
                               for c in yv["ranked"][:4]
                               if yv["currencies"][c]["y2"] is not None))
    except Exception as e:                                       # noqa: BLE001
        print(f"  yields failed ({type(e).__name__}: {e}) - tab left as-is")

    # Optional: needs a free FRED API key (env FRED_API_KEY, or data/fred_key.txt locally).
    # Without one it writes a "no key" file and the panel hides itself. Reads yields.json for
    # the market-vs-ex-post real-yield comparison, so it goes after yields.
    print("FRED (US breakevens):")
    try:
        fr = fred.build()
        if fr.get("status") == "ok":
            be = (fr["series"].get("T10YIE") or {}).get("last")
            fwd = (fr["series"].get("T5YIFR") or {}).get("last")
            print(f"  10y breakeven {be}%  5y5y forward {fwd}%"
                  + (f"  real-yield gap {fr['real_gap']:+.2f}pp" if fr.get("real_gap") is not None else ""))
    except Exception as e:                                       # noqa: BLE001
        print(f"  fred failed ({type(e).__name__}: {e}) - panel left as-is")

    # Seasonality is 15 years of history for 34 instruments; it self-caches for a week and
    # only actually refetches on a `cot` run, so the daily pass costs one file read.
    print("Seasonality:")
    try:
        seasonality.build(force=(mode == "cot"))
    except Exception as e:                                       # noqa: BLE001
        print(f"  seasonality failed ({type(e).__name__}: {e}) - tab left as-is")

    print("Retail sentiment:")
    try:
        sv = sentiment.build()
        crowded = sv.get("crowded") or []
        print(f"  {len(sv['instruments'])} instruments"
              + (f"; crowded: {', '.join(crowded)}" if crowded else "; none crowded"))
    except Exception as e:                                       # noqa: BLE001
        print(f"  sentiment failed ({type(e).__name__}: {e}) - tab left as-is")

    # The classic Non-Commercial vs Commercial tables + per-contract 50-week reports on the
    # COT tab (CFTC Legacy, futures only). Display only - nothing scores off it. build()
    # decides for itself whether a fetch is due (release schedule, retries, backfill), so it
    # is NOT forced on `cot` runs - those fire every 15 minutes all Saturday. It IS forced
    # when the Raspberry Pi triggered this run because it saw a new CFTC report
    # (refresh.yml input cot_legacy_fetch -> COT_LEGACY_FETCH=1).
    print("COT report tables (CFTC Legacy):")
    try:
        cot_table.build(force=os.environ.get("COT_LEGACY_FETCH") == "1")
    except Exception as e:                                       # noqa: BLE001
        print(f"  cot_table failed ({type(e).__name__}: {e}) - tables left as-is")

    # Myfxbook Community Outlook - retail positioning, display only (Retail tab + a card in
    # each 50-week report). build() fetches only when due (>= 25 min since the last attempt,
    # 60 attempts / 24 h of the free API's 100) and keeps the last good snapshot on failure.
    # Credentials come from the environment and never leave myfxbook.fetch().
    print("Myfxbook retail sentiment:")
    try:
        myfxbook.build()
    except Exception as e:                                       # noqa: BLE001
        print(f"  myfxbook failed ({type(e).__name__}) - section left as-is")
    # Durable copy of the history: a PRIVATE repo, every 6 h (myfxbook.archive). The cache
    # is only the working set. Never fails the run.
    try:
        myfxbook.archive()
    except Exception as e:                                       # noqa: BLE001
        print(f"  myfxbook archive failed ({type(e).__name__}) - history kept in the cache")

    print("Scores:")
    s = score.build()
    for c in s["ranked"]:
        r = s["currencies"][c]
        print(f"  {c} {r['score']:+6.1f}  {r['rating']}")

    print("Commodities:")
    cm = None
    try:
        cm = commodities.build()
        for sym in cm["ranked"]:
            d = cm["commodities"][sym]
            print(f"  {sym} {d['score']:+6.1f}  {d['rating']}")
    except Exception as e:
        print(f"  commodities.build failed ({type(e).__name__}: {e}) - section left as-is")

    print("Indices:")
    try:
        iv = indices.build()
        for sym in iv["ranked"]:
            d = iv["indices"][sym]
            print(f"  {sym} {d['score']:+6.1f}  {d['rating']}")
    except Exception as e:                                       # noqa: BLE001
        print(f"  indices.build failed ({type(e).__name__}: {e}) - tab left as-is")

    # The matrix reads the files every other module just wrote, so it goes last.
    # Reads scores.json for the basket leg, so it has to run after score.build().
    print("Dollar index:")
    try:
        dx = dxy.build()
        print(f"  DXY {dx['last']:.2f}  {dx['score']:+.1f}  {dx['rating']}")
    except Exception as e:                                       # noqa: BLE001
        print(f"  dxy.build failed ({type(e).__name__}: {e}) - row left as-is")

    print("Signal matrix:")
    try:
        mx = matrix.build()
        con = mx["consensus"]
        print(f"  {con['bull']} bull / {con['bear']} bear / {con['neutral']} neutral of "
              f"{con['of']}; spread {mx['spread']} ({mx['strongest']} over {mx['weakest']})")
    except Exception as e:                                       # noqa: BLE001
        print(f"  matrix.build failed ({type(e).__name__}: {e}) - tab left as-is")

    build_dashboard.build()

    prev = _state()
    STATE.write_text(json.dumps({
        "last_run": now.isoformat(), "last_mode": mode,
        "last_cot_report": cot["currencies"].get("EUR", {}).get("report_date"),
        "next_release": cal.get("next_release"),
        "next_high_impact": cal.get("next_high_impact"),
        "released_count": len(cal.get("released", [])),
        "prev_released_count": prev.get("released_count"),
        "ranked": s["ranked"],
        "scores": {c: s["currencies"][c]["score"] for c in s["ranked"]},
        "prev_scores": prev.get("scores"),
        "commodity_scores": ({sym: cm["commodities"][sym]["score"] for sym in cm["ranked"]}
                             if cm else prev.get("commodity_scores")),
        "prev_commodity_scores": prev.get("commodity_scores"),
    }, indent=2))

    if prev.get("scores"):
        moves = [(c, s["currencies"][c]["score"] - prev["scores"].get(c, 0)) for c in s["ranked"]]
        moves = [m for m in moves if abs(m[1]) >= 3]
        if moves:
            print("  moved since last run: " + ", ".join(f"{c} {d:+.1f}" for c, d in moves))
    if cm and prev.get("commodity_scores"):
        cmoves = [(sym, cm["commodities"][sym]["score"] - prev["commodity_scores"].get(sym, 0))
                  for sym in cm["ranked"]]
        cmoves = [m for m in cmoves if abs(m[1]) >= 3]
        if cmoves:
            print("  commodities moved: " + ", ".join(f"{sym} {d:+.1f}" for sym, d in cmoves))
    return s


if __name__ == "__main__":
    run(sys.argv[1] if len(sys.argv) > 1 else "daily")
