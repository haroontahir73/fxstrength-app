"""MACD Divergence Board (macd_divergence.py) - offline, stdlib only, never touches engine/data.

    python test_macd_divergence.py
"""
import datetime as dt
import json
import sys
import tempfile
import urllib.request
from pathlib import Path

import macd_divergence as m

UTC = dt.timezone.utc
FAILS, COUNT = [], 0


def check(name, ok):
    global COUNT
    COUNT += 1
    if not ok:
        FAILS.append(name)
        print("  FAIL ", name)


def T(s):
    return dt.datetime.fromisoformat(s).replace(tzinfo=UTC)


def _blocked(*a, **k):
    raise AssertionError("test tried to reach the network")


urllib.request.urlopen = _blocked

# EURGBP D1 as chart.panicops.com served it on 21 Dec 2026, with the signals it gave.
FIX = json.loads(Path("test_macd_divergence_fixture.json").read_text(encoding="utf-8"))
BARS = [(i, *b) for i, b in enumerate(FIX["bars"])]


def test_rule():
    got = m.signals(BARS)
    check("same signals as the reference board", [list(s) for s in got] == FIX["signals"])
    check("fixture has bulls and bears", {s[0] for s in got} == {1, -1})
    flip = [(t, -l, -h, -c) for t, h, l, c in BARS]
    check("mirrored prices give mirrored signals",
          m.signals(flip) == sorted([(-d, j, i) for d, j, i in got], key=lambda s: s[2]))
    d, j, i = got[-1]
    upto = lambda n: m.latest(BARS[:n])                                      # noqa: E731
    check("not shown before the next bar closes", upto(i + 1) is None or upto(i + 1)["age"] > 0)
    check("age 0 on the confirming bar", upto(i + 2) == {"dir": d, "age": 0})
    # No repaint: once confirmed, a signal is there whatever comes after.
    check("signals never vanish", all(
        [s for s in m.signals(BARS[:n])] == [s for s in got if s[2] <= n - 2]
        for n in range(m.MIN_BARS, len(BARS) + 1)))
    check("too few bars -> nothing", m.latest(BARS[:m.MIN_BARS - 1]) is None)
    check("empty -> nothing", m.macd([]) == [] and m.signals([]) == [])


def test_bars():
    # Winter: the day opens 22:00 UTC. Hourly bars -> one H4 bar plus one still forming.
    start = T("2026-12-14T22:00:00")
    raw = [(start + dt.timedelta(hours=h), 10 + h, 5 - h, 7 + h) for h in range(6)]
    out = m.closed_bars(raw, 240, T("2026-12-15T04:00:00"))
    check("H4 groups high/low/close and drops the forming bar", out == [(start, 13, 2, 10)])
    check("bar counts as closed exactly at its end",
          len(m.closed_bars(raw, 240, T("2026-12-15T06:00:00"))) == 2)
    check("summer day opens 21:00 UTC",
          m.closed_bars([(T("2026-07-14T21:00:00"), 2, 1, 1)], 1440, T("2026-07-16T00:00:00"))
          [0][0] == T("2026-07-14T21:00:00"))
    now = T("2026-12-25T00:00:00")
    check("Friday after 17:00 New York is dropped",
          m.closed_bars([(T("2026-12-18T22:00:00"), 2, 1, 1)], 60, now) == [])
    check("Friday before the close is kept",
          len(m.closed_bars([(T("2026-12-18T21:00:00"), 2, 1, 1)], 60, now)) == 1)
    check("Sunday open is kept",
          len(m.closed_bars([(T("2026-12-20T22:00:00"), 2, 1, 1)], 60, now)) == 1)


def _rows(n=len(m.SYMBOLS)):
    empty = dict.fromkeys(m.TFS)
    rows = {s: dict(empty) for s in list(m.SYMBOLS)[:n]}
    rows["AUDCAD"]["M15"] = {"dir": -1, "age": 0}
    rows["AUDCHF"]["H1"] = {"dir": 1, "age": 12}
    return rows


def test_load_and_render():
    now = T("2026-12-21T12:00:00")
    with tempfile.TemporaryDirectory() as d:
        c = Path(d) / "x.json"
        good = m.load(now, lambda t: (_rows(), {"WTI": "x"}, now), c)
        check("fresh board saved", c.exists() and "stale" not in good)
        later = now + dt.timedelta(hours=2)
        bad = lambda t: ({}, {}, None)                                       # noqa: E731
        stale = m.load(later, bad, c)
        check("failure shows the last good board, marked", "2.0 h old" in stale["stale"])
        check("too old is withdrawn", "unavailable" in m.load(now + dt.timedelta(hours=25), bad, c))
    page = m.render(good, now)
    row = lambda s: page.split(f'<td class="pr">{s}</td>')                    # noqa: E731
    check("fresh signal visible", row("AUDCAD")[0].endswith("<tr>")
          and 'data-age="0">Bear' in page)
    check("old signal hidden until the window is widened", row("AUDCHF")[0].endswith("<tr hidden>")
          and 'data-age="12" hidden>Bull' in page)
    check("hidden wins over the desk styles", ".mdv [hidden]{display:none!important}" in page)
    check("no short class names the desk styles could hide", not any(
        f'class="{x}"' in page for x in ("s", "b", "f")))
    check("pairs with nothing are left out", len(row("EURUSD")) == 1)
    check("missing market named", "Missing: WTI" in page)
    gold = page.split('<td class="pr">Gold</td>')
    check("gold always listed, first, without a signal", len(gold) == 2
          and gold[0].endswith("<tbody id=\"mdv-body\"><tr data-pin>")
          and gold[1].split("</tr>")[0].count("mdv-dash") == len(m.TFS))
    aged = _rows()
    aged["XAUUSD"]["H1"] = {"dir": -1, "age": 15}
    g = m.render({**good, "rows": aged}, now).split('<td class="pr">Gold</td>')[1].split("</tr>")[0]
    check("gold's older signal hidden behind a dash", 'data-age="15" hidden' in g
          and "mdv-dash\" hidden" not in g)
    check("unpriced oil is not shown as signal-free", ">Oil</td>" in page or "Missing: WTI" in page)
    check("stale warning on the page", "last good board" in m.render(stale, later))
    check("closed-market warning", "Market closed" in m.render(good, now + dt.timedelta(hours=3)))
    check("unavailable note", "Not available" in m.render({"unavailable": "x<y"})
          and "x&lt;y" in m.render({"unavailable": "x<y"}))


def test_wiring():
    src = Path("build_dashboard.py").read_text(encoding="utf-8")
    check("board sits under the meter on the CSM tab",
          '_safe_panel(_mdv.panel, "MACD Divergence Board")' in src)
    check("31 markets, 5 timeframes", len(m.SYMBOLS) == 31 and len(m.TFS) == 5)
    check("not used by the score", "macd_divergence" not in
          Path("score.py").read_text(encoding="utf-8"))


if __name__ == "__main__":
    for fn in (test_rule, test_bars, test_load_and_render, test_wiring):
        fn()
    print(f"MACD divergence suite: {COUNT - len(FAILS)}/{COUNT} checks passed")
    sys.exit(1 if FAILS else 0)
