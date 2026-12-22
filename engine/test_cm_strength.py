"""CM Strength meter (cm_strength.py) - offline, stdlib only, never touches engine/data.

    python test_cm_strength.py

Covers: the indicator's buckets at every boundary, the quote-side flip, the 7-pair average
against a literal transcription of CM_Strength.mq4's currency_strength(), the 17:00 New York
day start across US daylight saving, the 30-minute arrow, Yahoo parsing, the stale / closed /
unavailable states, the panel, and that the CSM tab is wired to this module.
"""
import datetime as dt
import json
import random
import sys
import tempfile
import urllib.request
from pathlib import Path

import cm_strength as cm

UTC = dt.timezone.utc
FAILS = []
COUNT = 0


def check(group, name, ok):
    global COUNT
    COUNT += 1
    if not ok:
        FAILS.append(f"{group}: {name}")
        print(f"  FAIL  {group}: {name}")


def T(s):
    return dt.datetime.fromisoformat(s).replace(tzinfo=UTC)


# Nothing here may reach the network.
def _blocked(*a, **k):
    raise AssertionError("test tried to reach the network")


urllib.request.urlopen = _blocked


# ── MT4, transcribed literally ───────────────────────────────────────────
def mt4_currency_strength(pair, readings):
    """CM_Strength.mq4 currency_strength(), line for line, over {sym: (bid, high, low)}."""
    strength = 0.0
    cnt1 = 0
    for sym in cm.PAIRS:
        if sym not in readings:
            continue
        fact = 0
        bid, hi, lo = readings[sym]
        if pair == sym[0:3] or pair == sym[3:6]:
            rng = hi - lo
            if rng != 0.0:
                ratio = 100.0 * ((bid - lo) / rng)
                if ratio > 3.0: fact = 1
                if ratio > 10.0: fact = 2
                if ratio > 25.0: fact = 3
                if ratio > 40.0: fact = 4
                if ratio > 50.0: fact = 5
                if ratio > 60.0: fact = 6
                if ratio > 75.0: fact = 7
                if ratio > 90.0: fact = 8
                if ratio > 97.0: fact = 9
                cnt1 += 1
                if pair == sym[3:6]:
                    fact = 9 - fact
                strength += fact
    if cnt1 != 0:
        strength /= cnt1
    return strength


def test_buckets():
    g = "buckets"
    cases = [(-5, 0), (0, 0), (3.0, 0), (3.0001, 1), (10, 1), (10.01, 2), (25, 2), (25.5, 3),
             (40, 3), (40.1, 4), (50, 4), (50.1, 5), (60, 5), (60.1, 6), (75, 6), (75.1, 7),
             (90, 7), (90.1, 8), (97, 8), (97.1, 9), (100, 9), (120, 9)]
    for ratio, want in cases:
        check(g, f"ratio {ratio} -> {want}", cm.bucket(ratio) == want)


def test_hand_example():
    g = "hand example"
    r = {
        "EURUSD": {"price": 1.5, "prev": None, "high": 2.0, "low": 1.0, "at": "x"},       # 50%: not >50 -> 4
        "USDJPY": {"price": 154.9, "prev": None, "high": 155.0, "low": 150.0, "at": "x"},  # 98% -> 9
        "EURJPY": {"price": 170.0, "prev": None, "high": 170.0, "low": 170.0, "at": "x"},  # no range: skipped
    }
    s = cm.strengths(r)
    check(g, "EUR = 4 (base side of a 50% read)", s["EUR"]["strength"] == 4)
    check(g, "USD = (5 + 9) / 2 = 7 (9-4 as quote, 9 as base)", s["USD"]["strength"] == 7)
    check(g, "JPY = 0 (quote side of a 98% read)", s["JPY"]["strength"] == 0)
    check(g, "zero-range pair is not counted", s["EUR"]["pairs"] == 1 and s["JPY"]["pairs"] == 1)
    check(g, "a currency with no pairs has no score", s["GBP"]["strength"] is None)


def test_matches_mt4():
    g = "matches MT4"
    rnd = random.Random(7)
    worst = 0.0
    for trial in range(300):
        raw, readings = {}, {}
        for p in cm.PAIRS:
            if rnd.random() < 0.05:
                continue                                  # a pair that did not price
            lo = rnd.uniform(0.5, 200)
            hi = lo if rnd.random() < 0.03 else lo * (1 + rnd.uniform(0.0005, 0.02))
            bid = rnd.uniform(lo, hi) if rnd.random() < 0.8 else rnd.choice([lo, hi])
            raw[p] = (bid, hi, lo)
            readings[p] = {"price": bid, "prev": None, "high": hi, "low": lo, "at": "x"}
        ours = cm.strengths(readings)
        for c in cm.CURR:
            want = mt4_currency_strength(c, raw)
            got = ours[c]["strength"] or 0.0
            worst = max(worst, abs(round(want, 3) - got))
    check(g, f"300 random boards, every currency within rounding (worst {worst:.4f})",
          worst < 1e-9)
    full = {p: {"price": 2.0, "prev": None, "high": 2.0, "low": 1.0, "at": "x"} for p in cm.PAIRS}
    s = cm.strengths(full)
    check(g, "every pair at its high: each currency averages its 7 pairs", all(
        s[c]["pairs"] == 7 for c in cm.CURR))
    check(g, "EUR (base in all 7) = 9, JPY (quote in all 7) = 0",
          s["EUR"]["strength"] == 9 and s["JPY"]["strength"] == 0)


def test_day_start():
    g = "day start"
    check(g, "Mon 05:45 UTC in December -> Sun 22:00 UTC (17:00 EST)",
          cm.day_start(T("2026-12-07T05:45:00")) == T("2026-12-06T22:00:00"))
    check(g, "22:30 UTC in December -> 22:00 UTC same day",
          cm.day_start(T("2026-12-07T22:30:00")) == T("2026-12-07T22:00:00"))
    check(g, "exactly 22:00 UTC in December is the new day",
          cm.day_start(T("2026-12-07T22:00:00")) == T("2026-12-07T22:00:00"))
    check(g, "July: 17:00 EDT = 21:00 UTC",
          cm.day_start(T("2026-07-15T21:30:00")) == T("2026-07-15T21:00:00"))
    check(g, "July 20:59 UTC still belongs to the previous day",
          cm.day_start(T("2026-07-15T20:59:00")) == T("2026-07-14T21:00:00"))
    # US clocks go back on Sun 1 Nov 2026: the day that starts Sun 17:00 EST = 22:00 UTC.
    check(g, "across the November clock change",
          cm.day_start(T("2026-11-02T03:00:00")) == T("2026-11-01T22:00:00"))
    check(g, "Friday close reading belongs to the day that began Thursday 17:00 New York",
          cm.day_start(T("2026-12-04T21:55:00")) == T("2026-12-03T22:00:00"))


def _bars(start, closes, step=5):
    t = T(start)
    out = []
    for i, c in enumerate(closes):
        out.append((t + dt.timedelta(minutes=step * i), c + 0.001, c - 0.001, c))
    return out


def test_pair_reading():
    g = "pair reading"
    # 21:00 .. 22:55 UTC in December: the day rolls at 22:00, so the first 12 bars are
    # the previous day. Previous day has an extreme (5.0) that must not leak into today.
    closes = [1.0] * 6 + [5.0] + [1.0] * 5 + [1.10, 1.12, 1.15, 1.13, 1.20, 1.18, 1.25, 1.22,
                                             1.30, 1.28, 1.26, 1.27]
    r = cm.pair_reading(_bars("2026-12-07T21:00:00", closes))
    check(g, "price is the latest close", r["price"] == 1.27)
    check(g, "high is today's only (not the 5.0 before the roll)", abs(r["high"] - 1.301) < 1e-9)
    check(g, "low is today's only", abs(r["low"] - 1.099) < 1e-9)
    # latest bar opens 22:55; 30 min earlier = 22:25 -> the bar opening 22:25 (close 1.18)
    check(g, "prev = close of the bar holding the moment 30 min earlier", r["prev"] == 1.18)
    check(g, "at = latest bar time", r["at"] == T("2026-12-07T22:55:00").isoformat())
    early = cm.pair_reading(_bars("2026-12-07T21:20:00", [1.0] * 8 + [1.1, 1.2]))
    check(g, "first minutes of a day: prev may come from the previous day (as MT4)",
          early["prev"] == 1.0 and abs(early["high"] - 1.201) < 1e-9)
    bad = [(T("2026-12-07T22:00:00"), 1.2, 1.1, 1.25)]
    r2 = cm.pair_reading(bad)
    check(g, "a close outside its own bar's high/low is kept inside the range",
          r2["high"] == 1.25 and r2["low"] == 1.1)
    check(g, "no bars -> None", cm.pair_reading([]) is None)
    check(g, "None values are dropped", cm.pair_reading([(T("2026-12-07T22:00:00"), None, 1, 1)])
          is None)


def test_parse_chart():
    g = "parse Yahoo"
    t0 = int(T("2026-12-07T22:00:00").timestamp())
    payload = {"chart": {"result": [{"timestamp": [t0, t0 + 300, t0 + 600],
                                     "indicators": {"quote": [{"high": [1.2, None, 1.3],
                                                               "low": [1.1, 1.0, 1.15],
                                                               "close": [1.15, 1.05, 1.2]}]}}],
                         "error": None}}
    bars = cm.parse_chart(payload)
    check(g, "a bar with a missing field is dropped", len(bars) == 2)
    check(g, "times are UTC", bars[0][0] == T("2026-12-07T22:00:00"))
    for name, p in (("error block", {"chart": {"error": {"code": "Not Found"}}}),
                    ("no result", {"chart": {"result": []}}),
                    ("no bars", {"chart": {"result": [{"timestamp": [],
                                                       "indicators": {"quote": [{}]}}]}})):
        try:
            cm.parse_chart(p)
            check(g, f"{name} raises", False)
        except RuntimeError:
            check(g, f"{name} raises", True)


def _board(top="GBP", bottom="JPY", prev_shift=0.0):
    """Readings for all 28 pairs: `top` at its high everywhere, `bottom` at its low, the
    rest mid-range. prev_shift moves the 30-minute-earlier price."""
    out = {}
    for p in cm.PAIRS:
        base, quote = p[:3], p[3:]
        ratio = 0.55
        if top in (base, quote):
            ratio = 1.0 if base == top else 0.0
        elif bottom in (base, quote):
            ratio = 0.0 if base == bottom else 1.0
        out[p] = {"price": 1.0 + ratio, "prev": 1.0 + max(0.0, min(1.0, ratio + prev_shift)),
                  "high": 2.0, "low": 1.0, "at": "2026-12-07T05:40:00+00:00"}
    return out


def test_load_and_fallback():
    g = "load / fallback"
    now = T("2026-12-07T05:45:00")
    with tempfile.TemporaryDirectory() as d:
        cache = Path(d) / "cm.json"
        snap = cm.load(now=now, fetch=lambda: (_board(), {}), cache=cache)
        check(g, "a full board is current, not stale", not snap.get("stale") and
              snap["pairs_ok"] == 28)
        check(g, "and is saved", cache.exists() and
              json.loads(cache.read_text())["pairs_ok"] == 28)
        check(g, "GBP strongest, JPY weakest", cm.ranked(snap["currencies"])[0][0] == "GBP"
              and cm.ranked(snap["currencies"])[-1][0] == "JPY")
        check(g, "day start recorded", snap["day_start"] == T("2026-12-06T22:00:00").isoformat())

        few = {k: v for i, (k, v) in enumerate(_board("USD").items()) if i < 5}
        later = now + dt.timedelta(hours=2)
        s2 = cm.load(now=later, fetch=lambda: (few, {"X": "boom"}), cache=cache)
        check(g, "5/28 pairs -> last good reading, marked stale", s2.get("stale") is True)
        check(g, "the stale reading is the cached one (GBP top), not the partial one",
              cm.ranked(s2["currencies"])[0][0] == "GBP")
        check(g, "its age is stated", abs(s2["stale_age_h"] - 2.0) < 1e-6)
        check(g, "a failed refresh does not overwrite the cache",
              json.loads(cache.read_text())["fetched_at"] == now.isoformat())

        def boom():
            raise OSError("network down")
        s3 = cm.load(now=later, fetch=boom, cache=cache)
        check(g, "fetch raising -> stale fallback too", s3.get("stale") is True)

        s4 = cm.load(now=now + dt.timedelta(hours=25), fetch=boom, cache=cache)
        check(g, "past 24 h the cached reading is withdrawn", s4.get("unavailable") is True
              and "24 h" in s4["reason"])
    with tempfile.TemporaryDirectory() as d:
        s5 = cm.load(now=now, fetch=lambda: ({}, {}), cache=Path(d) / "none.json")
        check(g, "no data and no cache -> unavailable, not zeros", s5.get("unavailable") is True)


def test_arrows_and_render():
    g = "render"
    now = T("2026-12-07T05:45:00")
    with tempfile.TemporaryDirectory() as d:
        cache = Path(d) / "cm.json"
        up = cm.load(now=now, fetch=lambda: (_board(prev_shift=-0.3), {}), cache=cache)
        gbp = up["currencies"]["GBP"]
        check(g, "GBP was lower 30 min ago -> arrow up", cm.direction(gbp) == 1)
        jpy = up["currencies"]["JPY"]
        check(g, "JPY was higher 30 min ago -> arrow down", cm.direction(jpy) == -1)
        flat = cm.load(now=now, fetch=lambda: (_board(), {}), cache=cache)
        check(g, "unchanged -> no arrow", cm.direction(flat["currencies"]["GBP"]) == 0)
        check(g, "no earlier price -> no arrow",
              cm.direction({"strength": 5.0, "prev": None}) == 0)

        html = cm.render(up, now=now, live_url="")
        check(g, "titled as the CSM tab", "Currency Strength Meter" in html)
        check(g, "names the method", "CM Strength" in html)
        check(g, "ranked strongest first", html.index(">GBP<") < html.index(">JPY<"))
        check(g, "8 rows", html.count('<td class="csm-ccy">') == 8)
        check(g, "states the price time", "Prices to Mon 07 Dec 05:40 UTC" in html)
        check(g, "states pairs used", "28/28 pairs" in html)
        check(g, "has an up arrow", "&#9650;" in html and "&#9660;" in html)
        check(g, "no livecharts wording", "livecharts" not in html.lower())
        check(g, "fresh reading has no warning", "Market closed" not in html
              and "Live prices failed" not in html)

        sat = cm.render(up, now=T("2026-12-05T12:00:00") + dt.timedelta(days=2), live_url="")
        check(g, "prices >90 min old -> says market closed / quiet", "Market closed" in sat)

        stale = dict(up, stale=True, stale_reason="only 3 of 28 pairs priced this refresh",
                     stale_age_h=1.5)
        sh = cm.render(stale, now=now, live_url="")
        check(g, "stale reading is labelled with reason and age",
              "Live prices failed" in sh and "1.5 h old" in sh and "only 3 of 28" in sh)

        un = cm.render({"unavailable": True, "reason": "only 0 of 28 pairs <b>"}, now=now,
                       live_url="")
        check(g, "unavailable shows the reason, escaped, and no table",
              "Not available" in un and "<b>" not in un and "csm-table" not in un)
        part = dict(up, missing=["NZDCAD", "NZDCHF"], pairs_ok=26)
        check(g, "missing pairs are named", "Missing: NZDCAD, NZDCHF" in cm.render(part, now=now, live_url=""))

    for score, label in ((1.9, "Weak"), (2.0, "Soft"), (3.0, "Soft"), (3.1, "Neutral"),
                         (5.0, "Neutral"), (5.1, "Mild"), (6.1, "Firm"), (7.0, "Firm"),
                         (7.1, "Strong")):
        check(g, f"colour band {score} -> {label} (MT4 color_for_profit)",
              cm.band(score)[1] == label)


def test_live_layer():
    g = "live MT4 layer"
    now = T("2026-12-07T05:45:00")
    with tempfile.TemporaryDirectory() as d:
        snap = cm.load(now=now, fetch=lambda: (_board(), {}), cache=Path(d) / "cm.json")
    off = cm.render(snap, now=now, live_url="")
    check(g, "no live URL -> Yahoo table only, no script", "<script" not in off
          and "cms-live" not in off and off.count('<td class="csm-ccy">') == 8)
    url = "https://fxstrength-live-default-rtdb.europe-west1.firebasedatabase.app"
    on = cm.render(snap, now=now, live_url=url)
    check(g, "live URL -> live table, status line and script", all(
        x in on for x in ('id="cms-live" hidden', 'id="cms-status"', "<script", "EventSource")))
    check(g, "Yahoo table is kept underneath as the fallback",
          'id="cms-yahoo"' in on and on.split('id="cms-yahoo"')[1].split("<script")[0]
          .count('<td class="csm-ccy">') == 8)
    check(g, "reads <url>/csm/live.json", f'"{url}"' in on and "/csm/live.json" in on)
    check(g, "offline wording is there for the page to use", "MT4 offline" in on
          and "MT4 not connected" in on)
    check(g, "stale window is 3 min", cm.LIVE_STALE_S == 180 and "STALE=180000" in on)
    yms = int(dt.datetime.fromisoformat(snap["as_of"]).timestamp() * 1000)
    check(g, "page carries the Yahoo price time for the newer-wins rule", f"YAHOO={yms};" in on)
    check(g, "newer-wins rule is in the page", "last.ts>YAHOO" in on)
    check(g, "old firebaseio.com URLs accepted", cm.valid_live_url("https://my-db.firebaseio.com"))
    for bad in ("http://my-db.firebaseio.com", "https://evil.example.com",
                "https://x.firebaseio.com/\"</script>", "javascript:alert(1)",
                "https://x.firebaseio.com.evil.com"):
        check(g, f"rejected: {bad[:40]}", not cm.valid_live_url(bad)
              and "<script" not in cm.render(snap, now=now, live_url=bad))
    check(g, "the desk's live URL is a valid Firebase URL", cm.valid_live_url(cm.LIVE_URL))
    check(g, "default render includes the live layer", "EventSource" in cm.render(snap, now=now))
    un = cm.render({"unavailable": True, "reason": "x"}, now=now, live_url=url)
    check(g, "Yahoo unavailable still leaves the live layer working",
          "Not available" in un and "EventSource" in un)
    check(g, "no Yahoo table -> Yahoo time 0, so MT4's last values always win", "YAHOO=0;" in un)


def test_wiring():
    g = "wiring"
    src = Path("build_dashboard.py").read_text(encoding="utf-8")
    check(g, "CSM tab renders cm_strength", '"{{CSM_PANEL}}": (_safe_panel(_cms.panel' in src)
    check(g, "the livecharts meter is no longer rendered", "_csm.csm_panel" not in src)
    check(g, "csm.py is kept as the backup", Path("csm.py").exists())
    wf = Path("../.github/workflows/refresh.yml").read_text(encoding="utf-8")
    check(g, "refresh still runs the backup without injecting it",
          "run: python csm.py\n" in wf and "python csm.py dashboard.html" not in wf)
    check(g, "28 pairs, 8 currencies, 7 pairs each",
          len(cm.PAIRS) == 28 and all(sum(c in (p[:3], p[3:]) for p in cm.PAIRS) == 7
                                      for c in cm.CURR))


if __name__ == "__main__":
    for fn in (test_buckets, test_hand_example, test_matches_mt4, test_day_start,
               test_pair_reading, test_parse_chart, test_load_and_fallback,
               test_arrows_and_render, test_live_layer, test_wiring):
        fn()
    print(f"CM Strength suite: {COUNT - len(FAILS)}/{COUNT} checks passed")
    sys.exit(1 if FAILS else 0)
