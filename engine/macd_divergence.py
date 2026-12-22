"""MACD Divergence Board - price against MACD(12,26) pivots, shown under the CSM meter.

    python macd_divergence.py      # fetch and print the board (debugging)

Not to be confused with divergence.py, which compares COT with retail positioning.
Display only: it feeds no score and no alert.

THE METHOD - the FX5 MACD divergence rule, as on chart.panicops.com's Divergence Board
    MACD = EMA12(close) - EMA26(close), each EMA seeded with the first close.
A MACD trough at bar i is compared with the last strong trough at least LOOKBACK bars back:
    Bull: price low is HIGHER but MACD is LOWER      Bear: price high is LOWER but MACD HIGHER
This is the "reverse" (hidden, trend-continuation) divergence, the only kind that board
shows. The rule here reproduced all 56 of its signals on four of its own charts (EURUSD H1,
GBPNZD M15, AUDCAD H4, EURGBP D1; 21 Dec 2026) with none missing and none extra; one of
those charts is kept as the test fixture.

A pivot needs the NEXT bar to close before it is confirmed. Only closed bars are used, so a
printed signal does not vanish. Age 0 = confirmed by the bar that has just closed.

PRICES are Yahoo Finance bars, not a broker's, so signals can differ from an MT4 chart.
15-minute bars make M15/M30 and 1-hour bars make H1/H4/D1, with the day starting 17:00 New
York. Gold, silver and WTI use the front futures. There is no M5: the page is rebuilt every
half hour or so, by which time an M5 signal is old.

FAILURES: fewer than MIN_SYMBOLS symbols -> the last good board marked stale; past
MAX_STALE_H it is withdrawn.
"""
from __future__ import annotations

import datetime as dt
import json
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from html import escape as esc
from pathlib import Path

import cm_strength as cm

UTC = dt.timezone.utc
CACHE = Path(__file__).parent / "data" / "macd_divergence.json"
SYMBOLS = {**{p: f"{p}=X" for p in cm.PAIRS},
           "XAUUSD": "GC=F", "XAGUSD": "SI=F", "WTI": "CL=F"}
TFS = {"M15": 15, "M30": 30, "H1": 60, "H4": 240, "D1": 1440}      # minutes
SOURCES = (("15m", "1mo", ("M15", "M30")), ("60m", "6mo", ("H1", "H4", "D1")))
LOOKBACK = 5
WINDOWS = (0, 5, 10, 20)      # "bars ago" choices; the last is also the oldest kept
DEFAULT_WINDOW = 5
MIN_BARS = 60                 # fewer closed bars than this: MACD has not settled
MIN_SYMBOLS = 20
MAX_STALE_H = 24
CHART = "{host}/v8/finance/chart/{sym}?range={rng}&interval={iv}"


# ── The rule ─────────────────────────────────────────────────────────────

def macd(closes):
    if not closes:
        return []
    fast = slow = closes[0]
    out = [0.0]
    for c in closes[1:]:
        fast = c * 2 / 13 + fast * (1 - 2 / 13)
        slow = c * 2 / 27 + slow * (1 - 2 / 27)
        out.append(fast - slow)
    return out


def _strong_trough(m, start):
    """Latest index <= start that is a trough against two bars on each side."""
    for j in range(start, 1, -1):
        if m[j] <= m[j - 1] and m[j] < m[j - 2] and m[j] < m[j + 1] and m[j] < m[j + 2]:
            return j
    return None


def signals(bars):
    """bars [(t, high, low, close)] oldest first, all closed -> [(dir, earlier, pivot)] by
    pivot; dir +1 bull / -1 bear. Bears are the same rule on the mirrored series."""
    m0 = macd([b[3] for b in bars])
    out = []
    for d, col in ((1, 2), (-1, 1)):
        m = [d * x for x in m0]
        p = [d * b[col] for b in bars]
        for i in range(3, len(bars) - 1):
            if not (m[i] <= m[i - 1] and m[i] < m[i - 2] and m[i] < m[i + 1]):
                continue
            j = _strong_trough(m, i - LOOKBACK)
            if j is not None and m[i] < m[j] and p[i] > p[j]:
                out.append((d, j, i))
    return sorted(out, key=lambda s: s[2])


def latest(bars):
    """{"dir", "age"} of the newest signal inside the widest window, else None."""
    sig = signals(bars) if len(bars) >= MIN_BARS else []
    if not sig:
        return None
    d, _, i = sig[-1]
    age = len(bars) - 1 - (i + 1)          # bar i+1 is the one that confirmed it
    return {"dir": d, "age": age} if age <= WINDOWS[-1] else None


# ── Bars ─────────────────────────────────────────────────────────────────

def _weekend(day):
    """A 17:00 New York day starting Friday or Saturday: the market is shut, and Yahoo's few
    stray prints there would otherwise become fake bars."""
    return day.astimezone(cm.NY).weekday() in (4, 5)


def closed_bars(bars, minutes, now):
    """Group into `minutes` bars counted from 17:00 New York; drop weekend prints and the bar
    still forming."""
    step = dt.timedelta(minutes=minutes)
    groups = {}
    for t, h, l, c in bars:
        day = cm.day_start(t)
        if _weekend(day):
            continue
        k = day + ((t - day) // step) * step
        g = groups.get(k)
        groups[k] = (max(g[0], h), min(g[1], l), c) if g else (h, l, c)
    return [(k, *groups[k]) for k in sorted(groups) if k + step <= now]


def _get(sym, rng, iv):
    err = None
    for host in cm.HOSTS:
        try:
            req = urllib.request.Request(CHART.format(host=host, sym=sym, rng=rng, iv=iv),
                                         headers=cm.UA)
            with urllib.request.urlopen(req, timeout=20) as r:
                return cm.parse_chart(json.loads(r.read().decode("utf-8", "replace")))
        except Exception as e:                      # noqa: BLE001 - try the next host
            err = e
    raise err


def fetch_all(now):
    """-> ({symbol: {tf: cell or None}}, {symbol: error}, newest closed M15 bar end)."""
    def one(name):
        try:
            cells, end = {}, None
            for iv, rng, tfs in SOURCES:
                raw = _get(SYMBOLS[name], rng, iv)
                for tf in tfs:
                    bars = closed_bars(raw, TFS[tf], now)
                    cells[tf] = latest(bars)
                    if tf == "M15" and bars:
                        end = bars[-1][0] + dt.timedelta(minutes=15)
            return name, cells, end, None
        except Exception as e:                      # noqa: BLE001
            return name, None, None, f"{type(e).__name__}: {e}"[:160]

    rows, errors, ends = {}, {}, []
    with ThreadPoolExecutor(max_workers=6) as ex:
        for name, cells, end, err in ex.map(one, SYMBOLS):
            if err:
                errors[name] = err
            else:
                rows[name] = cells
                ends += [end] if end else []
    return rows, errors, max(ends, default=None)


def load(now=None, fetch=fetch_all, cache=None):
    now = now or dt.datetime.now(UTC)
    cache = cache or CACHE
    try:
        rows, errors, as_of = fetch(now)
    except Exception as e:                          # noqa: BLE001
        rows, errors, as_of = {}, {"*": f"{type(e).__name__}: {e}"}, None
    if len(rows) >= MIN_SYMBOLS and as_of:
        snap = {"fetched_at": now.isoformat(), "as_of": as_of.isoformat(),
                "missing": sorted(errors), "rows": rows}
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(snap, indent=1), encoding="utf-8")
        except OSError as e:
            print(f"  MACD divergence: could not save cache ({e})")
        return snap
    why = f"only {len(rows)} of {len(SYMBOLS)} markets priced this refresh"
    try:
        old = json.loads(cache.read_text(encoding="utf-8"))
        age_h = (now - dt.datetime.fromisoformat(old["fetched_at"])).total_seconds() / 3600
        if age_h <= MAX_STALE_H:
            return {**old, "stale": f"{why}. Showing the last good board, {age_h:.1f} h old"}
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return {"unavailable": why}


# ── Render ───────────────────────────────────────────────────────────────

# Always listed, first, even with no signal in the window: a hidden row reads as "not covered".
PINNED = {"XAUUSD": "Gold", "XAGUSD": "Silver", "WTI": "Oil"}

_STYLE = ("<style>.mdv [hidden]{display:none!important}"
          ".mdv table{min-width:0;max-width:640px}.mdv th,.mdv td{padding:9px 6px}"
          ".mdv td{white-space:nowrap;font-size:12.5px}.mdv-bull{color:var(--pos)}"
          ".mdv-bear{color:var(--neg)}.mdv-new{font-weight:700}"
          ".mdv select{font:inherit;color:inherit;background:var(--surface);"
          "border:1px solid var(--line);border-radius:6px;padding:5px 8px}</style>")
# ES5: this also runs in the Android app's WebView.
_JS = ("<script>(function(){var s=document.getElementById('mdv-win'),"
       "b=document.getElementById('mdv-body'),n=document.getElementById('mdv-none');"
       "if(!s||!b||!n)return;function go(){var w=+s.value,any=false,r=b.rows,i,j;"
       "for(i=0;i<r.length;i++){var on=false,c=r[i].querySelectorAll('[data-age]');"
       "for(j=0;j<c.length;j++){var ok=+c[j].getAttribute('data-age')<=w;c[j].hidden=!ok;"
       "var d=c[j].parentNode.querySelector('.mdv-dash');if(d)d.hidden=ok;"
       "if(ok)on=true;}r[i].hidden=!on&&!r[i].hasAttribute('data-pin');if(on)any=true;}n.hidden=any;}"
       "s.onchange=go;go();})();</script>")


def _cell(c, pinned=False):
    dash = '<span class="mut mdv-dash"{}>&ndash;</span>' if pinned else ""
    if not c:
        return f"<td>{dash.format('')}</td>"
    name, cls = ("Bull", "mdv-bull") if c["dir"] > 0 else ("Bear", "mdv-bear")
    hide = " hidden" if c["age"] > DEFAULT_WINDOW else ""
    dash = dash.format("" if hide else " hidden")
    if c["age"] == 0:
        return f'<td><span class="{cls} mdv-new" data-age="0">{name}</span>{dash}</td>'
    return (f'<td><span class="{cls}" data-age="{c["age"]}"{hide}>{name} '
            f'<span class="mut">{c["age"]}</span></span>{dash}</td>')


def render(snap, now=None):
    now = now or dt.datetime.now(UTC)
    head = ('<section class="mdv"><h2>MACD Divergence Board</h2><p class="sub">Price against '
            'MACD (12, 26). <b class="mdv-bull">Bull</b>: price made a higher low while MACD made a '
            'lower low. <b class="mdv-bear">Bear</b>: price made a lower high while MACD made a higher '
            'high. Both point to the trend carrying on. Not part of the strength score.</p>')
    if snap.get("unavailable"):
        return head + f'<p class="sub">Not available: {esc(snap["unavailable"])}.</p></section>'
    warn = ""
    as_of = dt.datetime.fromisoformat(snap["as_of"])
    if snap.get("stale"):
        warn = esc(snap["stale"]) + "."
    elif (now - as_of).total_seconds() / 60 > cm.CLOSED_AFTER_MIN:
        warn = "Market closed or quiet: these are the last signals, not live ones."
    if warn:
        warn = f'<p class="sub" style="color:var(--warn)">{warn}</p>'
    notes = f'Bars closed to {cm._hm(snap["as_of"])} &middot; Yahoo prices'
    if snap.get("missing"):
        notes += " &middot; Missing: " + esc(", ".join(snap["missing"]))
    opts = "".join(f'<option value="{w}"{" selected" if w == DEFAULT_WINDOW else ""}>'
                   + ("Just closed" if w == 0 else f"Last {w} bars") + "</option>"
                   for w in WINDOWS)
    rows, any_shown = [], False
    for name in list(PINNED) + [s for s in SYMBOLS if s not in PINNED]:
        cells, pin = snap["rows"].get(name) or {}, name in PINNED and name in snap["rows"]
        ages = [c["age"] for c in cells.values() if c]
        if not ages and not pin:
            continue
        shown = bool(ages) and min(ages) <= DEFAULT_WINDOW
        any_shown = any_shown or shown
        attr = " data-pin" if pin else "" if shown else " hidden"
        rows.append(f'<tr{attr}><td class="pr">{esc(PINNED.get(name, name))}</td>'
                    + "".join(_cell(cells.get(tf), pin) for tf in TFS) + "</tr>")
    return (_STYLE + head + warn + f'<p class="sub">{notes}</p>'
            f'<p class="sub"><label>Show <select id="mdv-win">{opts}</select></label></p>'
            '<div class="tw"><table><thead><tr><th>Pair</th>'
            + "".join(f"<th>{tf}</th>" for tf in TFS)
            + f'</tr></thead><tbody id="mdv-body">{"".join(rows)}</tbody></table></div>'
            f'<p class="sub" id="mdv-none"{" hidden" if any_shown else ""}>No divergence in '
            'this window.</p><p class="sub">The small number is how many bars ago it was '
            'confirmed. Bold means the bar that just closed. Gold, silver and oil are always '
            'listed; a dash means no signal in this window.</p>' + _JS + '</section>')


def panel():
    """Shown under the strength meter on the CSM tab (called by build_dashboard)."""
    snap = load()
    n = sum(1 for r in snap.get("rows", {}).values() for c in r.values() if c)
    print("  MACD divergence: " + (f"unavailable ({snap['unavailable']})"
          if snap.get("unavailable") else f"{len(snap['rows'])}/{len(SYMBOLS)} markets, "
          f"{n} signals, bars to {snap['as_of']}{' (STALE)' if snap.get('stale') else ''}"))
    return render(snap)


if __name__ == "__main__":
    s = load()
    if s.get("unavailable"):
        sys.exit("  MACD divergence unavailable: " + s["unavailable"])
    print("  bars to", s["as_of"], " missing:", s["missing"] or "none")
    for sym, row in s["rows"].items():
        hits = [f"{tf} {'Bull' if c['dir'] > 0 else 'Bear'} {c['age']}"
                for tf, c in row.items() if c]
        if hits:
            print(f"  {sym:7s} " + "   ".join(hits))
