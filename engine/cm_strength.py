"""CM Strength meter - the MT4 "CM Strength" indicator (CM_Strength.mq4), run on the desk.

This is what the CSM tab shows. The livecharts.co.uk meter in csm.py is kept as a backup:
refresh.yml still runs it so its cache stays warm, but it is no longer rendered.

    python cm_strength.py      # fetch and print the ranking (debugging)

THE METHOD - the same arithmetic as the MT4 indicator
For each of the 28 major pairs, where the latest price sits in TODAY's high-low range:

    ratio = 100 * (price - low) / (high - low)

bucketed to 0..9 (above 3% -> 1, 10 -> 2, 25 -> 3, 40 -> 4, 50 -> 5, 60 -> 6, 75 -> 7,
90 -> 8, 97 -> 9). The base currency takes that number and the quote currency takes 9 minus
it. A currency's strength is the average over its 7 pairs, so 0 (at the day's low against
everything) to 9 (at the day's high against everything). A pair with no range yet is
skipped, as in MT4. The arrow is the same sum using the price 30 minutes earlier against the
same day range (the indicator's old_currency_strength).

"Today" is the broker day. MT4 servers on GMT+2/+3 roll at 17:00 New York, so that is the
day start here, and it moves with US daylight saving.

WHERE IT DIFFERS FROM MT4
- Prices are Yahoo Finance 5-minute bars ({PAIR}=X), not your broker's ticks, so a score can
  sit one bucket away from the MT4 one near a boundary.
- MT4 recomputes every second. The desk recomputes on each refresh, so the page states the
  time of the prices it used.

FAILURES (the desk rule: never present old data as current, never throw away good data)
- Fewer than MIN_PAIRS pairs fetched: the last good reading (data/cm_strength.json) is
  shown, marked stale with its age. Past MAX_STALE_H it is withdrawn instead.
- Market closed (weekend): the last prices are Friday's; the page says so.
"""
from __future__ import annotations

import datetime as dt
import json
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from html import escape as esc
from pathlib import Path
from zoneinfo import ZoneInfo

DATA = Path(__file__).parent / "data"
CACHE = DATA / "cm_strength.json"

CURR = ("USD", "EUR", "GBP", "JPY", "AUD", "NZD", "CAD", "CHF")
# CM_Strength.mq4 DefaultPairs, same order.
PAIRS = ("AUDCAD", "AUDCHF", "AUDJPY", "AUDNZD", "AUDUSD", "CADCHF", "CADJPY", "CHFJPY",
         "EURAUD", "EURCAD", "EURCHF", "EURGBP", "EURJPY", "EURNZD", "EURUSD", "GBPAUD",
         "GBPCAD", "GBPCHF", "GBPJPY", "GBPNZD", "GBPUSD", "NZDCAD", "NZDCHF", "NZDJPY",
         "NZDUSD", "USDCAD", "USDCHF", "USDJPY")

# The indicator's buckets: ratio above the threshold -> that fact. At or below 3% -> 0.
THRESHOLDS = ((97.0, 9), (90.0, 8), (75.0, 7), (60.0, 6), (50.0, 5),
              (40.0, 4), (25.0, 3), (10.0, 2), (3.0, 1))

NY = ZoneInfo("America/New_York")
ROLL_HOUR = 17            # broker day starts 17:00 New York
PREV_MINUTES = 30         # arrow: compare with the price this long before the latest
MIN_PAIRS = 20            # fewer pairs than this and the reading is not shown as current
MAX_STALE_H = 24          # a cached reading older than this is withdrawn, not shown
CLOSED_AFTER_MIN = 90     # latest price older than this -> say the market is closed/quiet

HOSTS = ("https://query1.finance.yahoo.com", "https://query2.finance.yahoo.com")
CHART = "{host}/v8/finance/chart/{sym}=X?range=5d&interval=5m"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
UTC = dt.timezone.utc


# ── The indicator's arithmetic ───────────────────────────────────────────

def bucket(ratio: float) -> int:
    """Position in the day's range (0-100) -> 0..9, exactly as CM_Strength.mq4."""
    for threshold, fact in THRESHOLDS:
        if ratio > threshold:
            return fact
    return 0


def day_start(t: dt.datetime) -> dt.datetime:
    """The latest 17:00 New York at or before t (UTC in, UTC out)."""
    ny = t.astimezone(NY)
    start = ny.replace(hour=ROLL_HOUR, minute=0, second=0, microsecond=0)
    if ny < start:
        start = (ny - dt.timedelta(days=1)).replace(hour=ROLL_HOUR, minute=0, second=0,
                                                    microsecond=0)
    return start.astimezone(UTC)


def pair_reading(bars: list[tuple]) -> dict | None:
    """bars: [(open_time_utc, high, low, close)] oldest first.

    -> {"price", "prev", "high", "low", "at"} for the broker day of the latest bar, or None.
    "prev" is the close of the bar holding the moment 30 minutes before the latest bar,
    which may sit in the previous day (as in MT4).
    """
    bars = [b for b in bars if None not in b]
    if not bars:
        return None
    last_t = bars[-1][0]
    start = day_start(last_t)
    day = [b for b in bars if b[0] >= start]
    if not day:
        return None
    # A bar's close can sit outside its own high/low on a thin feed; keep it inside.
    high = max(max(h, c) for _, h, _l, c in day)
    low = min(min(l, c) for _, _h, l, c in day)
    cutoff = last_t - dt.timedelta(minutes=PREV_MINUTES)
    earlier = [b for b in bars if b[0] <= cutoff]
    return {"price": day[-1][3], "prev": earlier[-1][3] if earlier else None,
            "high": high, "low": low, "at": last_t.isoformat()}


def strengths(readings: dict[str, dict]) -> dict[str, dict]:
    """{pair: reading} -> {ccy: {"strength", "prev", "pairs"}} on the 0-9 scale."""
    now = {c: [] for c in CURR}
    old = {c: [] for c in CURR}
    for pair, r in readings.items():
        rng = r["high"] - r["low"]
        if rng <= 0:
            continue                      # MT4 skips a pair with no range yet
        base, quote = pair[:3], pair[3:6]
        f = bucket(100.0 * (r["price"] - r["low"]) / rng)
        now[base].append(f)
        now[quote].append(9 - f)
        if r.get("prev") is not None:
            fo = bucket(100.0 * (r["prev"] - r["low"]) / rng)
            old[base].append(fo)
            old[quote].append(9 - fo)
    out = {}
    for c in CURR:
        out[c] = {
            "strength": round(sum(now[c]) / len(now[c]), 3) if now[c] else None,
            "prev": round(sum(old[c]) / len(old[c]), 3) if old[c] else None,
            "pairs": len(now[c]),
        }
    return out


def ranked(currencies: dict[str, dict]) -> list[tuple[str, dict]]:
    """Strongest first; currencies with no reading are left out."""
    rows = [(c, currencies[c]) for c in CURR
            if c in currencies and currencies[c].get("strength") is not None]
    return sorted(rows, key=lambda kv: (-kv[1]["strength"], CURR.index(kv[0])))


def direction(cur: dict) -> int:
    """+1 / -1 / 0 against 30 minutes earlier, as the indicator's arrow."""
    if cur.get("prev") is None or cur.get("strength") is None:
        return 0
    s, p = round(cur["strength"], 6), round(cur["prev"], 6)
    return 1 if s > p else -1 if s < p else 0


# ── Prices ───────────────────────────────────────────────────────────────

def _get(url_tail: str) -> bytes:
    last_err: Exception | None = None
    for host in HOSTS:
        try:
            req = urllib.request.Request(CHART.format(host=host, sym=url_tail), headers=UA)
            return urllib.request.urlopen(req, timeout=30).read()
        except Exception as e:                      # noqa: BLE001 - try the next host
            last_err = e
    raise last_err  # type: ignore[misc]


def parse_chart(payload: dict) -> list[tuple]:
    """Yahoo chart JSON -> [(open_time_utc, high, low, close)] oldest first."""
    chart = payload.get("chart") or {}
    if chart.get("error"):
        raise RuntimeError(f"Yahoo error: {chart['error']}")
    res = (chart.get("result") or [None])[0]
    if not res:
        raise RuntimeError("Yahoo returned no result block")
    q = (res.get("indicators", {}).get("quote") or [{}])[0]
    ts = res.get("timestamp") or []
    bars = [(dt.datetime.fromtimestamp(t, UTC), h, l, c)
            for t, h, l, c in zip(ts, q.get("high") or [], q.get("low") or [],
                                  q.get("close") or [])
            if None not in (h, l, c)]
    if not bars:
        raise RuntimeError("Yahoo returned no usable bars")
    return bars


def fetch_all() -> tuple[dict, dict]:
    """-> ({pair: reading}, {pair: error}). Network: 28 Yahoo chart calls."""
    def one(pair):
        try:
            r = pair_reading(parse_chart(json.loads(_get(pair).decode("utf-8", "replace"))))
            return pair, r, None if r else "no bars in the broker day"
        except Exception as e:                      # noqa: BLE001
            return pair, None, f"{type(e).__name__}: {e}"[:160]

    readings, errors = {}, {}
    with ThreadPoolExecutor(max_workers=6) as ex:
        for pair, r, err in ex.map(one, PAIRS):
            if r:
                readings[pair] = r
            else:
                errors[pair] = err
    return readings, errors


# ── Snapshot, cache, fallback ────────────────────────────────────────────

def snapshot(readings: dict, errors: dict, now: dt.datetime) -> dict:
    latest = max(dt.datetime.fromisoformat(r["at"]) for r in readings.values())
    return {
        "method": "CM Strength (MT4)",
        "fetched_at": now.isoformat(),
        "as_of": latest.isoformat(),
        "day_start": day_start(latest).isoformat(),
        "pairs_ok": len(readings),
        "missing": sorted(errors),
        "currencies": strengths(readings),
        "pairs": readings,
    }


def load(now: dt.datetime | None = None, fetch=fetch_all, cache: Path | None = None) -> dict:
    """Fresh reading if enough pairs answered, else the last good one marked stale, else an
    'unavailable' note. Saves a fresh reading to the cache."""
    now = now or dt.datetime.now(UTC)
    cache = cache or CACHE
    try:
        readings, errors = fetch()
    except Exception as e:                          # noqa: BLE001
        readings, errors = {}, {"*": f"{type(e).__name__}: {e}"}

    if len(readings) >= MIN_PAIRS:
        snap = snapshot(readings, errors, now)
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(snap, indent=1), encoding="utf-8")
        except OSError as e:
            print(f"  CM Strength: could not save cache ({e})")
        return snap

    why = f"only {len(readings)} of {len(PAIRS)} pairs priced this refresh"
    try:
        cached = json.loads(cache.read_text(encoding="utf-8"))
        age_h = (now - dt.datetime.fromisoformat(cached["fetched_at"])).total_seconds() / 3600
    except (OSError, ValueError, KeyError, TypeError):
        cached, age_h = None, None
    if cached and age_h is not None and age_h <= MAX_STALE_H:
        cached["stale"] = True
        cached["stale_reason"] = why
        cached["stale_age_h"] = round(age_h, 2)
        return cached
    return {"unavailable": True, "reason": why if not cached else
            f"{why}, and the last good reading is over {MAX_STALE_H} h old"}


# ── Render ───────────────────────────────────────────────────────────────

# The indicator's colour bands (color_for_profit), in the desk's palette.
def band(score: float) -> tuple[str, str]:
    if score < 2.0:
        return "#dc2626", "Weak"
    if score <= 3.0:
        return "#ea580c", "Soft"
    if score > 7.0:
        return "#16a34a", "Strong"
    if score > 6.0:
        return "#65a30d", "Firm"
    if score > 5.0:
        return "#ca8a04", "Mild"
    return "#8b8d98", "Neutral"


def _hm(iso: str) -> str:
    t = dt.datetime.fromisoformat(iso).astimezone(UTC)
    return t.strftime("%a %d %b %H:%M UTC")


def render(snap: dict, now: dt.datetime | None = None) -> str:
    now = now or dt.datetime.now(UTC)
    head = ('<section class="csm-section">'
            '<h2>Currency Strength Meter</h2>'
            '<p class="sub">CM Strength method (your MT4 indicator): where each currency sits '
            'in today\'s high&ndash;low range across its 7 pairs, 0&ndash;9. The day starts '
            '17:00 New York. Arrows compare with 30 minutes earlier.</p>')
    if snap.get("unavailable"):
        return head + (f'<p class="sub">Not available this refresh: {esc(snap["reason"])}.'
                       '</p></section>')

    notes = [f'Prices to {_hm(snap["as_of"])} &middot; {snap["pairs_ok"]}/{len(PAIRS)} pairs '
             '&middot; Yahoo 5-minute bars']
    if snap.get("missing"):
        notes.append("Missing: " + esc(", ".join(p for p in snap["missing"] if p != "*")))
    warn = ""
    if snap.get("stale"):
        warn = (f'<p class="sub" style="color:var(--warn)">Live prices failed '
                f'({esc(snap["stale_reason"])}). Showing the last good reading, '
                f'{snap["stale_age_h"]:.1f} h old.</p>')
    else:
        idle = (now - dt.datetime.fromisoformat(snap["as_of"])).total_seconds() / 60
        if idle > CLOSED_AFTER_MIN:
            warn = ('<p class="sub" style="color:var(--warn)">Market closed or quiet: these '
                    'are the last prices, not live ones.</p>')

    rows = []
    for i, (ccy, cur) in enumerate(ranked(snap["currencies"]), 1):
        sc = cur["strength"]
        color, label = band(sc)
        d = direction(cur)
        arrow = ('<span style="color:var(--pos)">&#9650;</span>' if d > 0 else
                 '<span style="color:var(--neg)">&#9660;</span>' if d < 0 else
                 '<span class="mut">&ndash;</span>')
        rows.append(
            f'<tr><td class="mut num">{i}.</td>'
            f'<td class="csm-ccy">{esc(ccy)}</td>'
            f'<td class="csm-bar-cell"><div class="csm-bar" '
            f'style="width:{max(sc / 9 * 100, 2):.0f}%;background:{color}"></div></td>'
            f'<td class="csm-score" style="color:{color}">{sc:.1f}</td>'
            f'<td class="num">{arrow}</td>'
            f'<td class="csm-label" style="color:{color}">{label}</td></tr>')

    return (head + warn + f'<p class="sub">{" &middot; ".join(notes)}</p>'
            '<table class="csm-table"><thead><tr><th></th><th>Currency</th><th>Strength</th>'
            '<th>Score</th><th></th><th></th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></section>')


def panel() -> str:
    """The CSM tab (called by build_dashboard)."""
    snap = load()
    if snap.get("unavailable"):
        print(f"  CM Strength: unavailable ({snap['reason']})")
    else:
        top = " > ".join(f"{c} {v['strength']:.1f}" for c, v in ranked(snap["currencies"]))
        print(f"  CM Strength: {snap['pairs_ok']}/{len(PAIRS)} pairs, prices to {snap['as_of']}"
              f"{' (STALE)' if snap.get('stale') else ''}: {top}")
    return render(snap)


if __name__ == "__main__":
    s = load()
    if s.get("unavailable"):
        print("  CM Strength unavailable:", s["reason"])
        sys.exit(0)
    print(f"  CM Strength  prices to {s['as_of']}  ({s['pairs_ok']}/{len(PAIRS)} pairs)"
          + ("  STALE" if s.get("stale") else ""))
    for ccy, cur in ranked(s["currencies"]):
        arrow = {1: "up", -1: "down", 0: "flat"}[direction(cur)]
        print(f"  {ccy:>4s}  {cur['strength']:4.1f}  {arrow}")
