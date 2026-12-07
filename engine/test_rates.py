"""Policy rates (fetch_rates.py) - offline, stdlib only, never touches engine/data.

    python test_rates.py

TradingView renamed the Fed, BoE, BoJ and BoC decisions to plain "Interest Rate" (Dec 2026),
which the old title filter missed, so those four rates were carried from the cache for
weeks. This checks the new filter, that look-alike US series are not taken for the policy
rate, that a full board is confirmed (nothing carried), and the same-day refresh trigger.
"""
import datetime as dt
import json
import sys
import tempfile
import urllib.request
from pathlib import Path

import fetch_rates as fr

FAILS, COUNT = [], 0


def check(group, name, ok, detail=""):
    global COUNT
    COUNT += 1
    if not ok:
        FAILS.append(f"{group}: {name}")
        print(f"  FAIL  {group}: {name}" + (f"  ({detail})" if detail else ""))


def _blocked(*a, **k):
    raise AssertionError("test tried to reach the network")


urllib.request.urlopen = _blocked


def test_titles():
    g = "decision titles"
    for t in ("Interest Rate", "interest rate ", "Fed Interest Rate Decision",
              "BoE Interest Rate Decision", "RBA Interest Rate Decision",
              "RBNZ Interest Rate Decision", "Official Cash Rate", "OCR Decision"):
        check(g, f"is a decision: {t!r}", fr.is_decision(t))
    for t in ("Interest Rate on Reserve Balances", "Interest Rate Projection - Current",
              "Interest Rate Projection - 1st Yr", "MBA 5/1 ARM Contract Rate",
              "Unemployment Rate", "Inflation Rate YoY", "", None):
        check(g, f"not a decision: {t!r}", not fr.is_decision(t))


def _ev(country, title, date, actual, previous):
    return {"country": country, "title": title, "date": f"{date}T18:00:00.000Z",
            "actualRaw": actual, "previousRaw": previous}


ROWS = [
    _ev("US", "Interest Rate", "2026-09-16", 4.0, 3.75),
    _ev("US", "Interest Rate", "2026-10-28", 4.0, 4.0),
    # same day, later in the list, NOT the policy rate - must not overwrite it
    _ev("US", "Interest Rate on Reserve Balances", "2026-10-28", 3.9, 3.9),
    _ev("US", "Interest Rate Projection - Current", "2026-10-29", 4.1, 3.8),
    _ev("GB", "Interest Rate", "2026-11-05", 4.0, 3.75),
    _ev("JP", "Interest Rate", "2026-10-30", 1.25, 1.25),
    _ev("CA", "Interest Rate", "2026-10-28", 2.5, 2.25),
    _ev("EU", "ECB Interest Rate Decision", "2026-10-29", 2.65, 2.65),
    _ev("AU", "RBA Interest Rate Decision", "2026-11-03", 4.85, 4.6),
    _ev("NZ", "RBNZ Interest Rate Decision", "2026-10-28", 2.75, 2.75),
    _ev("CH", "SNB Interest Rate Decision", "2026-09-24", 0.0, 0.0),
    _ev("US", "Unemployment Rate", "2026-12-04", 4.4, 4.3),
]


def test_full_board():
    g = "full board"
    real_data, real_fetch = fr.DATA, fr.fetch
    with tempfile.TemporaryDirectory() as d:
        try:
            fr.DATA = Path(d)
            fr.fetch = lambda *a, **k: list(ROWS)
            out = fr.main()
        finally:
            fr.DATA, fr.fetch = real_data, real_fetch
    cur = out["currencies"]
    want = {"USD": 4.0, "EUR": 2.65, "GBP": 4.0, "JPY": 1.25, "AUD": 4.85, "NZD": 2.75,
            "CAD": 2.5, "CHF": 0.0}
    for c, r in want.items():
        check(g, f"{c} confirmed at {r}", cur[c].get("rate") == r and not cur[c].get("stale"),
              str(cur[c]))
    check(g, "nothing carried, not degraded", not out.get("degraded")
          and not out.get("usd_rate_carried"), str(out.get("degraded_why")))
    check(g, "USD is the policy rate, not reserve balances or a projection",
          out["usd_rate"] == 4.0)
    check(g, "GBP differential vs USD", cur["GBP"]["diff_vs_usd"] == 0.0)
    check(g, "AUD last move +0.25", cur["AUD"]["last_move"] == 0.25)
    check(g, "dated by the decision", cur["GBP"]["as_of"] == "2026-11-05")


def test_decisions_since():
    g = "same-day refresh"
    since = dt.datetime(2026, 12, 8, 12, 0, tzinfo=dt.timezone.utc)
    cal = {"released": [
        {"title": "Interest Rate", "ccy": "USD", "when": "2026-12-09T19:00:00+00:00",
         "actual_raw": 4.25},
        {"title": "Interest Rate", "ccy": "CAD", "when": "2026-12-08T09:00:00+00:00",
         "actual_raw": 2.5},                                     # before `since`
        {"title": "Interest Rate on Reserve Balances", "ccy": "USD",
         "when": "2026-12-09T19:00:00+00:00", "actual_raw": 4.15},
        {"title": "Unemployment Rate", "ccy": "GBP", "when": "2026-12-10T07:00:00+00:00",
         "actual_raw": 4.9},
        {"title": "Interest Rate", "ccy": "JPY", "when": "2026-12-10T03:00:00+00:00",
         "actual_raw": None},                                    # not released yet
    ]}
    check(g, "a Fed decision after the last fetch triggers a refetch",
          fr.decisions_since(cal, since) == ["USD"], str(fr.decisions_since(cal, since)))
    check(g, "nothing new -> no trigger",
          fr.decisions_since(cal, since + dt.timedelta(days=3)) == [])
    check(g, "an empty or missing calendar is safe",
          fr.decisions_since({}, since) == [] and fr.decisions_since(None, since) == [])


def test_run_wiring():
    g = "run.py wiring"
    src = Path("run.py").read_text(encoding="utf-8")
    check(g, "rates refetched when a decision lands", "fetch_rates.decisions_since(cal" in src)
    check(g, "daily rather than every 3 days", "age_h >= 24" in src and "age >= 3" not in src)
    check(g, "a carried fetch is retried", 'rates.get("degraded")' in src)


if __name__ == "__main__":
    for fn in (test_titles, test_full_board, test_decisions_since, test_run_wiring):
        fn()
    print(f"Policy rates suite: {COUNT - len(FAILS)}/{COUNT} checks passed")
    sys.exit(1 if FAILS else 0)
