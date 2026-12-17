"""Verify a BUILT dashboard.html against the CFTC Legacy data it was built from.

    python check_build.py dashboard.html [--data data] [--require-history 200]

Run by the build-check workflow after a full pipeline run from an empty state, so the
first full build of a change happens in CI, not in production. It re-derives every figure
it checks from the raw stored CFTC rows with its own arithmetic - deliberately NOT by
calling cot_table.py's functions - so the page is not grading itself.

Checks, for the COT report tables and all 16 50-week reports:
  * summary tables: every cell of every row (long, short, total, %, net, difference,
    previous difference, change, % change - N/A on a zero denominator), the report date,
    USD/xxx reversal, contract shown, link to a report that exists;
  * every internal #link on the page resolves to an element id;
  * each report: one layer per market, 3 tables of the expected weeks (newest first, full
    dates), every value, Max/Min over the weeks shown and the 13-week average, the chart
    (one point per week per series), legend wording;
  * shading: every Long/Short cell's colour strength = (pct/100)^2 x max(0.15, 0.75^age) from an
    independent point-in-time percentile over 156 reports (52 minimum, mid-rank), and its
    hover/tap text carries the unfaded percentile;
  * history: with --require-history N, every market must have at least N weekly reports
    stored (proves the one-time backfill ran);
  * open interest: the tab is the daily CME section (oi.py), not the weekly CFTC
    futures-equivalent breakdown. Futures columns and each market's futures OI come
    from oi_history.json. Options columns are checked only when that file has oi_opt;
    an omitted options table or a "no data yet" state passes until options data arrives.
Exit status 1 on any failure; prints a summary either way.
"""
import argparse, os, html, json, math, re, sys
import datetime as dt
from pathlib import Path

REVERSED = {"090741", "092741", "097741"}              # CAD, CHF, JPY futures
RANK, MIN_RANK, GAMMA, FADE, FLOOR, SHOW, AVG = 156, 52, 2.0, 0.75, 0.15, 50, 13

FAILS, OKS = [], []


def ok(cond, what, detail=""):
    (OKS if cond else FAILS).append(what)
    if not cond:
        print(f"  FAIL {what}" + (f"\n       {detail}" if detail else ""))
    return cond


def half_up(x):
    return int(math.copysign(math.floor(abs(x) + 0.5), x))


def fmt(n):
    return f"{n:,}"


def cells(row_html):
    """Text of every <td>/<th> in one <tr>, tags stripped, entities decoded."""
    out = []
    for m in re.finditer(r"<t([dh])\b([^>]*)>(.*?)</t\1>", row_html, re.S):
        txt = re.sub(r'<span class="pp">.*?</span>', "", m.group(3), flags=re.S)
        txt = html.unescape(re.sub(r"<[^>]+>", "", txt)).strip()
        out.append((m.group(2), txt))
    return out


def side(v, code):
    ncl, ncs, cl, cs = v[1], v[2], v[4], v[5]
    return (ncs, ncl, cs, cl) if code in REVERSED else (ncl, ncs, cl, cs)


def group(l, s):
    t = l + s
    if not t:
        return [fmt(l), fmt(s), fmt(t), "—", "—", fmt(l - s)]
    return [fmt(l), fmt(s), fmt(t), f"{half_up(l / t * 100)}%", f"{half_up(s / t * 100)}%", fmt(l - s)]


def pctl(window, x):
    return 100.0 * (sum(v < x for v in window) + 0.5 * sum(v == x for v in window)) / len(window)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("page")
    ap.add_argument("--data", default=str(Path(__file__).parent / "data"))
    ap.add_argument("--require-history", type=int, default=0)
    a = ap.parse_args()
    page = Path(a.page).read_text(encoding="utf-8")
    store = json.loads((Path(a.data) / "cot_legacy.json").read_text(encoding="utf-8"))
    sys.path.insert(0, str(Path(__file__).parent))
    from cot_table import ALL_ROWS                      # labels/codes/keys only - no maths
    C = store["contracts"]

    # ---- history depth (the backfill)
    for label, code, *_ in ALL_ROWS:
        n = len((C.get(code) or {}).get("weeks", {}))
        if a.require_history:
            ok(n >= a.require_history, f"history: {label} has {n} weekly reports stored",
               f"need >= {a.require_history}")
    for code, c in C.items():
        bad = [d for d, v in c["weeks"].items()
               if None not in v and (v[1] + v[3] + v[4] + v[6] != v[0] or v[2] + v[3] + v[5] + v[7] != v[0])]
        ok(not bad, f"stored rows of {code} satisfy CFTC's open-interest identity", bad[:3])

    # ---- latest complete week (>= 15 of 16 contracts), independent of the module
    have = {}
    for _, code, *_ in ALL_ROWS:
        for d in (C.get(code) or {}).get("weeks", {}):
            have[d] = have.get(d, 0) + 1
    latest = max(d for d, n in have.items() if n >= len(ALL_ROWS) - 1)
    pretty = lambda d: f"{dt.date.fromisoformat(d):%B} {dt.date.fromisoformat(d).day}, {dt.date.fromisoformat(d).year}"  # noqa: E731
    sec = re.search(r'<section class="crsec" data-cot-report="([0-9-]+)">(.*?)</section>', page, re.S)
    if not ok(sec is not None, "COT report tables section present"):
        return finish()
    S = sec.group(2)
    ok(sec.group(1) == latest, f"page marker data-cot-report={sec.group(1)} is the latest complete week {latest}")
    ok(S.count(pretty(latest)) >= 2, f"summary tables dated {pretty(latest)}")
    ok("Commitment of Traders Report for the Major Currency Pairs" in S
       and "Commitment of Traders Report for the Major Commodities &amp; Indexes" in S, "both table titles")

    # ---- summary rows
    rows = {}
    for m in re.finditer(r'<tr><td class="lbl">(.*?)</tr>', S, re.S):
        tds = cells("<td>" + m.group(1))
        rows[tds[0][1].rstrip("*").strip()] = (m.group(0), tds)
    ok(len(rows) == 16, f"16 summary rows (found {len(rows)})", list(rows))
    for label, code, rev, key, _desc in ALL_ROWS:
        got = rows.get(label)
        if not ok(got is not None, f"summary row {label} present"):
            continue
        raw, tds = got
        ok(f'href="#cot50-{key}"' in raw, f"summary row {label} links to its report")
        ok(f"({code})" in S, f"contract code {code} shown for {label}")
        w = C[code]["weeks"]
        if latest not in w:
            ok("not in this week" in raw, f"{label}: missing week shown as missing")
            continue
        nl, ns, cl, cs = side(w[latest], code)
        older = sorted(d for d in w if d < latest)
        diff = (nl - ns) - (cl - cs)
        exp = group(nl, ns) + group(cl, cs) + [fmt(diff)]
        if older:
            pl_, ps_, pcl, pcs = side(w[older[-1]], code)
            pdiff = (pl_ - ps_) - (pcl - pcs)
            chg = diff - pdiff
            exp += [fmt(pdiff), fmt(chg), "N/A" if pdiff == 0 else f"{half_up(chg / abs(pdiff) * 100)}%"]
        else:
            exp += ["—", "—", "—"]
        got_vals = [t for _, t in tds[1:]]
        ok(got_vals == exp, f"summary {label}: all 16 figures match CFTC", f"page {got_vals}\n       want {exp}")

    # ---- every internal link resolves
    ids = set(re.findall(r'\bid="([^"]+)"', page))
    links = set(re.findall(r'href="#([^"]+)"', page))
    missing = sorted(l for l in links if l not in ids)
    ok(not missing, f"all {len(links)} internal links resolve", missing[:10])

    # ---- reports
    layer_ids = re.findall(r'<div class="cotmodal[^"]*" id="(cot50-[^"]+)"', page)
    ok(len(layer_ids) == len(set(layer_ids)), "no duplicate report layers")
    for label, code, rev, key, _desc in ALL_ROWS:
        m = re.search(rf'<div class="cotmodal[^"]*" id="cot50-{re.escape(key)}">(.*?)(?=<div class="cotmodal|\Z)', page, re.S)
        if not ok(m is not None, f"report layer for {label} (cot50-{key})"):
            continue
        L = m.group(1)
        if not ok("CFTC Legacy report" in L, f"{label}: Legacy report inside its layer"):
            continue
        w = C[code]["weeks"]
        dates = sorted(d for d in w if d <= latest)
        shown = list(reversed(dates[-SHOW:]))
        tables = re.findall(r'<table class="cotrep cr7">(.*?)</table>', L, re.S)
        if not ok(len(tables) == 3, f"{label}: NC, Comm and Net Difference tables ({len(tables)})"):
            continue
        sides = [side(w[d], code) for d in dates]
        idx = {d: i for i, d in enumerate(dates)}
        wk = [dt.date.fromisoformat(d).isocalendar()[:2] for d in dates]

        def rank_idx(i):
            # one report per Mon-Sun week (the newest; report i itself always kept), last RANK
            # weeks - the CFTC reports twice a week from 14 Dec 2026
            keep = [j for j in range(i + 1) if j == i or wk[j] != wk[j + 1]]
            return keep[-RANK:]

        def in_avg(d, newest):
            n = dt.date.fromisoformat(newest)
            first = n - dt.timedelta(days=n.weekday()) - dt.timedelta(weeks=AVG - 1)
            return dt.date.fromisoformat(d) >= first
        for ti, (tname, a_, b_) in enumerate((("Non-Commercial", 0, 1), ("Commercial", 2, 3))):
            T = tables[ti]
            body = re.search(r"<tbody>(.*?)</tbody>", T, re.S).group(1)
            trs = re.findall(r"<tr>(.*?)</tr>", body, re.S)
            ok(len(trs) == len(shown), f"{label} {tname}: {len(shown)} weeks shown ({len(trs)})")
            bad_v, bad_c, bad_t = [], [], []
            for age, (d, tr) in enumerate(zip(shown, trs)):
                tds = cells(tr)
                lng, sht = sides[idx[d]][a_], sides[idx[d]][b_]
                exp = [pretty(d)] + group(lng, sht)
                if [re.sub(r"\s*\+\d+w gap$", "", t) for _, t in tds] != exp:
                    bad_v.append((d, [t for _, t in tds], exp))
                for col, k in ((1, a_), (2, b_)):
                    attrs = tds[col][0]
                    win = [sides[j][k] for j in rank_idx(idx[d])]
                    tip = html.unescape(re.search(r'title="([^"]*)"', attrs).group(1))
                    if len(win) < MIN_RANK or max(win) == min(win):
                        if "not ranked" not in tip:
                            bad_t.append((d, col, tip))
                        if "--a:" in attrs:
                            bad_c.append((d, col, "coloured but not ranked"))
                        continue
                    p = pctl(win, sides[idx[d]][k])
                    want = (p / 100) ** GAMMA * max(FLOOR, FADE ** age)
                    got = re.search(r"--a:([0-9.]+)", attrs)
                    got = float(got.group(1)) if got else 0.0
                    if abs(got - want) > 0.0015 and not (want < 0.005 and got == 0.0):
                        bad_c.append((d, col, round(got, 4), round(want, 4)))
                    n = min(99, max(1, half_up(p)))
                    suf = "th" if 11 <= n % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
                    if f"{n}{suf} percentile of its last {len(win)} reports" not in tip:
                        bad_t.append((d, col, tip))
                    if ("xl" in attrs) != (col == 1) or ("xs" in attrs) != (col == 2):
                        bad_c.append((d, col, "wrong hue"))
            ok(not bad_v, f"{label} {tname}: every weekly figure matches CFTC", bad_v[:2])
            ok(not bad_c, f"{label} {tname}: colour = (pct/100)^2 x max(0.15, 0.75^age) on every Long/Short cell", bad_c[:3])
            ok(not bad_t, f"{label} {tname}: hover/tap text carries the true percentile", bad_t[:2])
            # reference rows
            vals = [group(sides[idx[d]][a_], sides[idx[d]][b_]) for d in shown]
            num = lambda s: int(s.replace(",", ""))                       # noqa: E731
            cols = [[num(v[i]) for v in vals] for i in (0, 1, 2, 5)]
            recent = [v for v, d in zip(vals, shown) if in_avg(d, shown[0])]
            rec = [[num(v[i]) for v in recent] for i in (0, 1, 2, 5)]
            avg = [half_up(sum(c) / len(c)) for c in rec]
            want_rows = {
                "mx": [fmt(max(c)) for c in cols],
                "mn": [fmt(min(c)) for c in cols],
                "av": [fmt(avg[0]), fmt(avg[1]), fmt(avg[2]), f"{half_up(avg[0] / avg[2] * 100)}%",
                       f"{half_up(avg[1] / avg[2] * 100)}%", fmt(avg[3])],
            }
            for cls, want in want_rows.items():
                r = re.search(rf'<tr class="ref {cls}">(.*?)</tr>', T, re.S)
                got = [t for _, t in cells(r.group(1))][1:] if r else []
                got = [g for g in got if g] if cls != "av" else got
                ok(got == want, f"{label} {tname}: {cls} reference row", f"page {got} want {want}")
            ok(f"Max. ({len(shown)} wks)" in T and f"{min(AVG, len(shown))}-wk Avg" in T,
               f"{label} {tname}: reference rows labelled with their periods")
        # chart
        polys = re.findall(r'<polyline class="(ncl|cml)" points="([^"]*)"', L)
        ok(len(polys) == 2 and all(len(p.split()) == len(shown) for _, p in polys),
           f"{label}: chart has both series, one point per week")
        flat = " ".join(L.split())
        ok("<b>Red</b> = unusually high long positioning" in flat and "<b>not</b> buy/sell signals" in flat
           and "The <b>Max / Min</b> rows cover the 50 reports shown" in flat, f"{label}: legend")
    check_myfxbook(page, Path(a.data))
    check_divergence(page, Path(a.data))
    check_history(page, Path(a.data))
    check_oi(page, Path(a.data))
    return finish()


# ---------------------------------------------------------------- Myfxbook retail sentiment
# Re-derived here from data/myfxbook.json with its own arithmetic, not by calling
# myfxbook.py's helpers: imbalance = |L - S| (half-up), the five crowd bands, and that every
# figure on the page is the stored one - nothing zeroed, estimated or borrowed.
MFX_MIN_POSITIONS = 100      # the page's minimum sample (long + short positions)
MFX_BANDS = [(lambda l, s: l >= 70, "Heavy Long"), (lambda l, s: s >= 70, "Heavy Short"),
             (lambda l, s: l >= 60, "Long"), (lambda l, s: s >= 60, "Short"),
             (lambda l, s: True, "Balanced")]


def _pc(v):
    return f"{v:.0f}" if abs(v - round(v)) < 1e-9 else f"{v:.1f}"


def check_myfxbook(page, data_dir):
    m = re.search(r'<div class="panel" id="p-rtl">(.*?)<div class="panel" id="p-oi">', page, re.S)
    if os.environ.get("MYFXBOOK_ENABLED") != "true":
        # the switch is off: the tab says so and NO Myfxbook figure is anywhere on the page,
        # not even from a cached snapshot (MYFXBOOK_ENABLED must be exactly "true")
        ok(m is not None and "switched off" in m.group(1), "Myfxbook switched off: tab says so")
        ok(not re.search(r'class="mfx(row|card|bar|meta)|data-mfx-(key|ts)|Retail crowd:', page),
           "Myfxbook switched off: no reading, card or timestamp anywhere on the page")
        return
    p = data_dir / "myfxbook.json"
    snap = json.loads(p.read_text()) if p.exists() else {}
    m = re.search(r'<div class="panel" id="p-rtl">(.*?)<div class="panel" id="p-oi">', page, re.S)
    ok(m is not None, "Myfxbook retail tab present (after COT)")
    if not m:
        return
    tab = m.group(1)
    ok("Retail sentiment &mdash; Myfxbook" in tab and 'href="https://www.myfxbook.com/community/outlook"' in tab
       and "Retail sentiment data:" in tab, "Myfxbook: section title and source link")
    layers = dict(re.findall(r'<div class="cotmodal[^"]*" id="cot50-([^"]+)">(.*?)(?=<div class="cotmodal|\Z)', page, re.S))
    if not snap.get("fetched_at"):
        ok("not configured yet" in tab or "No Myfxbook data yet" in tab, "Myfxbook: no data yet - page says so",
           snap.get("status"))
        cards = [k for k, L in layers.items() if "Myfxbook retail" in L and "No Myfxbook data yet" in L]
        ok(len(cards) >= 16, f"Myfxbook: every report card says no data yet ({len(cards)})")
        return
    link = 'Retail sentiment data: <a href="https://www.myfxbook.com/community/outlook" target="_blank" rel="noopener">Myfxbook Community Outlook</a>'
    cards = re.findall(r'<div class="mfxcard"[^>]*>.*?</a></p></div>', page, re.S)
    ok(link in tab, "Myfxbook: tab credits Myfxbook Community Outlook with a link")
    ok(len(cards) >= 16 and all(link in c for c in cards),
       f"Myfxbook: every report card credits Myfxbook Community Outlook with a link ({sum(link in c for c in cards)}/{len(cards)})")
    ts = snap["fetched_at"]
    when = dt.datetime.fromisoformat(ts.replace("Z", "+00:00")).strftime("%d %b %Y %H:%M UTC")
    if 'class="mfxempty mfxexpired"' in tab:
        # built more than 24 h after the last successful fetch: nothing from it is shown
        ok(f"Last successful update: {when}." in tab and "unavailable" in tab,
           "Myfxbook: snapshot older than 24 h - tab says unavailable with the last successful update time")
        ok(not re.search(r'class="mfx(row|bar|meta|live)|data-mfx-(key|ts|exp)="|Retail crowd:|LONG \d|Imbalance \d', page),
           "Myfxbook: snapshot older than 24 h - no reading anywhere on the page")
        exp = [c for c in cards if "mfxexpired" in c and f"Last successful update: {when}." in c]
        ok(len(exp) >= 16, f"Myfxbook: every report card says unavailable with the last update time ({len(exp)})")
        return
    ok(f'data-mfx-exp="{ts}" data-mfx-hide="1440"' in tab and f"Last successful update: {when}." in tab,
       "Myfxbook: tab carries the 24 h cut-off (browser hides readings after 24 h, shows the last update time)")
    live = [c for c in cards if "mfxlive" in c]
    ok(live and all(f'data-mfx-exp="{ts}" data-mfx-hide="1440"' in c and f"Last successful update: {when}." in c for c in live),
       f"Myfxbook: every report card with a reading carries the 24 h cut-off ({len(live)})")
    markets = snap.get("markets") or {}
    rows = dict(re.findall(r'<div class="mfxrow[^"]*" data-mfx-key="([^"]+)">(.*?)(?=<div class="mfxrow|</div>\s*<h3|</div>\s*<p class="mfxkey")', tab, re.S))
    ok(len(rows) == 16, f"Myfxbook: 16 markets listed ({len(rows)})")
    ok(f'data-mfx-ts="{ts}"' in tab, "Myfxbook: tab shows the stored timestamp")
    for key, r in rows.items():
        d = markets.get(key)
        L = layers.get(key, "")
        ok("Myfxbook retail" in L, f"Myfxbook: {key} report has the retail card")
        if not d:
            ok("Retail sentiment unavailable" in r, f"Myfxbook: {key} has no data and says so")
            ok("Retail sentiment unavailable" in L, f"Myfxbook: {key} report card says unavailable")
            continue
        n = d["longPositions"] + d["shortPositions"]
        if n < MFX_MIN_POSITIONS:
            want = f"Too few Myfxbook positions (n = {n:,}) &mdash; no reading"
            # no figure in the message: this log is public
            card = re.search(r'<div class="mfxcard"[^>]*>(.*?</a></p>)</div>', L, re.S)
            ok(want in r and card is not None and want in card.group(1),
               f"Myfxbook: {key} below {MFX_MIN_POSITIONS} positions - says so, tab and report")
            ok(card is not None and not re.search(r"LONG \d|SHORT \d|Imbalance \d|Retail crowd|mfxbar", r + card.group(1)),
               f"Myfxbook: {key} below {MFX_MIN_POSITIONS} - no %, bar, imbalance or crowd")
            continue
        lp, sp = d["longPercentage"], d["shortPercentage"]
        imb = int(abs(lp - sp) + 0.5)
        band = next(n for f, n in MFX_BANDS if f(lp, sp))
        ok(f"LONG {_pc(lp)}%" in r and f"SHORT {_pc(sp)}%" in r, f"Myfxbook: {key} long/short % as stored")
        ok(f"Imbalance {imb}<" in r and f"Retail crowd: <b>{band}</b>" in r, f"Myfxbook: {key} imbalance {imb}, crowd {band}")
        name = re.search(r'class="mfxname">([^<]*)<', r)
        same = name and name.group(1).replace("&amp;", "&").upper() == d["symbol"]
        ok(same or f">{d['symbol']}<" in r,
           f"Myfxbook: {key} names the Myfxbook symbol used ({d['symbol']}{', = market label' if same else ''})")
        ok(f"width:{lp:.4g}%" in r and f"width:{sp:.4g}%" in r, f"Myfxbook: {key} bar widths match the %")
        vols = f"L {d['longVolume']:,.2f} &middot; S {d['shortVolume']:,.2f}"
        pos = f"L {d['longPositions']:,} &middot; S {d['shortPositions']:,}"
        ok(vols in r and pos in r, f"Myfxbook: {key} volume and positions as stored")
        ok(f"Long {_pc(lp)}% &middot; Short {_pc(sp)}% &middot; Imbalance {imb}" in L
           and f"Retail crowd: <b>{band}</b>" in L, f"Myfxbook: {key} report card matches")



# ---------------------------------------------------------------- COT x retail divergence (Step 2)
# Re-derived here from the stored CFTC rows and data/myfxbook.json with this file's own
# arithmetic (its own key -> contract table and REVERSED set), then compared with every card
# and the scanner. Only the thresholds are read from divergence_config - the rules under test.
DV_CODE = {"USD": "098662", "AUD": "232741", "CAD": "090741", "CHF": "092741", "EUR": "099741",
           "GBP": "096742", "JPY": "097741", "NZD": "112741", "XAU": "088691", "XAG": "084691",
           "HG": "085692", "WTI": "067651", "ES": "13874A", "NQ": "209742", "YM": "124603", "ZB": "020601"}
DV_SYMBOLS = {"USD": {"USDX"}, "AUD": {"AUDUSD"}, "CAD": {"USDCAD"}, "CHF": {"USDCHF"}, "EUR": {"EURUSD"},
              "GBP": {"GBPUSD"}, "JPY": {"USDJPY"}, "NZD": {"NZDUSD"}, "XAU": {"XAUUSD"}, "XAG": {"XAGUSD"},
              "HG": {"COPPER"}, "WTI": {"XTIUSD", "USOIL"}, "ES": {"US500"}, "NQ": {"NAS100"}, "YM": {"US30"}, "ZB": set()}


def _dv_expected(key, store, snap, now):
    import divergence_config as cfg
    weeks = (store.get("contracts", {}).get(DV_CODE[key]) or {}).get("weeks", {})
    # latest complete report: newest date that (nearly) every contract has
    have = {}
    for c in DV_CODE.values():
        for d in (store.get("contracts", {}).get(c) or {}).get("weeks", {}):
            have[d] = have.get(d, 0) + 1
    latest = next((d for d in sorted(have, reverse=True) if have[d] >= len(DV_CODE) - 1), None)
    m = (snap.get("markets") or {}).get(key)
    ts = snap.get("fetched_at")
    if not DV_SYMBOLS[key] or not ts or not m or m.get("symbol") not in DV_SYMBOLS[key]:
        return "unavailable", None
    t = dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
    if m["longPositions"] + m["shortPositions"] < MFX_MIN_POSITIONS or (now - t).total_seconds() / 60 > cfg.RETAIL_MAX_AGE_MIN + 1:
        return "unavailable", None
    if not latest or latest not in weeks or (now.date() - dt.date.fromisoformat(latest)).days > cfg.COT_MAX_AGE_DAYS:
        return "unavailable", None
    ds = sorted(d for d in weeks if d <= latest)[-cfg.COT_WEEKS:]
    sgn = -1 if DV_CODE[key] in REVERSED else 1
    nets = [sgn * (weeks[d][1] - weeks[d][2]) for d in ds]
    if len(nets) < cfg.COT_WEEKS or max(nets) == min(nets):
        return "unavailable", None
    x = nets[-1]
    pct = 100.0 * (sum(v < x for v in nets) + 0.5 * sum(v == x for v in nets)) / len(nets)
    lp, sp = m["longPercentage"], m["shortPercentage"]
    for k, _, op, val, side, need in cfg.RULES:
        if (pct >= val if op == ">=" else pct <= val) and (sp if side == "short" else lp) >= need:
            return k, pct
    return "none", pct


def check_divergence(page, data_dir):
    cards = dict(re.findall(r'<div class="dvcard[^"]*" data-div-key="([^"]+)" data-div-class="([^"]+)"', page))
    scan = re.search(r'<section class="dvscan".*?</section>', page, re.S)
    if os.environ.get("MYFXBOOK_ENABLED") != "true":
        ok(not cards and scan is None, "Divergence: Myfxbook switched off - no divergence card or scanner")
        return
    p, q = data_dir / "cot_legacy.json", data_dir / "myfxbook.json"
    store = json.loads(p.read_text()) if p.exists() else {}
    snap = json.loads(q.read_text()) if q.exists() else {}
    b = re.search(r"Built (\d\d \w{3} \d{4} \d\d:\d\d) UTC", page)
    now = (dt.datetime.strptime(b.group(1), "%d %b %Y %H:%M").replace(tzinfo=dt.timezone.utc) if b
           else dt.datetime.now(dt.timezone.utc))
    ok(len(cards) == 16, f"Divergence: a card in all 16 reports ({len(cards)})")
    ok(scan is not None and "Positioning divergences" in scan.group(0), "Divergence: scanner on the COT tab")
    want_hits = []
    for key in DV_CODE:
        want, pct = _dv_expected(key, store, snap, now)
        ok(cards.get(key) == want, f"Divergence: {key} = {want} (re-derived)", (cards.get(key), pct))
        card = re.search(rf'<div class="dvcard[^"]*" data-div-key="{key}".*?<p class="dvnote">', page, re.S)
        res = re.search(r'<p class="dvres">(.*?)</p>', card.group(0)).group(1) if card else None
        # missing / thin / stale / uncertain data must read "unavailable", never "no divergence"
        word = {"unavailable": "Divergence unavailable", "none": "No significant divergence"}.get(want)
        if word:
            ok(res == word, f"Divergence: {key} card reads '{word}'", res)
        if want in ("strong_bull", "strong_bear", "bull", "bear"):
            want_hits.append(key)
            layer = re.search(rf'<div class="dvcard[^"]*" data-div-key="{key}".*?<p class="dvnote">', page, re.S)
            n = int(math.floor(pct + 0.5))
            ok(layer is not None and f"<dt>50-week percentile</dt><dd>{n}" in layer.group(0),
               f"Divergence: {key} card shows the {n} percentile")
    # classes only (no figures) - this log is public
    print("  divergence: " + ", ".join(f"{k}={cards.get(k)}" for k in DV_CODE))
    hits = re.findall(r'<a href="#cot50-([^"]+)" class="dvsc">', scan.group(0)) if scan else []
    ok(sorted(hits) == sorted(want_hits), f"Divergence: scanner lists exactly the actionable markets ({', '.join(hits) or 'none'})",
       (hits, want_hits))
    order = [cards[k] in ("strong_bull", "strong_bear") for k in hits]
    ok(order == sorted(order, reverse=True), "Divergence: strong divergences listed above moderate ones")
    ok(not re.search(r"(?i)buy now|sell now|guaranteed|high[- ]probability", scan.group(0) if scan else ""),
       "Divergence: no BUY/SELL wording")



# ---------------------------------------------------------------- Historical Performance (Step 3 UI)
# The section must show exactly the engine's published run (cached as data/backtest_view.json
# by history_panel.load): episodes as the primary n, state events / observations apart, every
# incomplete horizon "Pending" (never 0%), and sit last on the COT tab after the reports.
def check_history(page, data_dir):
    import re as _re
    cot = _re.search(r'<div class="panel" id="p-cot">(.*?)<div class="panel" id="p-rtl">', page, _re.S)
    cot = cot.group(1) if cot else ""
    sec = _re.search(r'<section class="hpsec" id="hist-perf">.*?</section>', page, _re.S)
    if os.environ.get("MYFXBOOK_ENABLED") != "true":
        ok(sec is None and 'class="hpjump"' not in page, "History: Myfxbook switched off - no historical-performance section or link")
        return
    ok(sec is not None, "History: 'Historical Performance' section on the COT tab")
    if not sec:
        return
    h = sec.group(0)
    ok(cot.find('class="dvscan"') < cot.find('class="crsec"') < cot.find('id="hist-perf"') and cot.find('class="dvscan"') >= 0,
       "History: order kept - scanner, COT reports, then historical performance")
    ok('<script' not in h, "History: no script in the section (nothing computed in the browser)")
    p = data_dir / "backtest_view.json"
    view = json.loads(p.read_text()) if p.exists() else None
    if not view or view.get("state") != "ok":
        ok("Historical performance unavailable" in h and "Win rate</th>" not in h,
           "History: no published result here - the section says unavailable and shows no statistic")
        return
    t = html.unescape(_re.sub(r"\s+", " ", _re.sub(r"<[^>]+>", " ", h)))
    n = len(view["episodes"])
    sig = view["accounting"]["signals"]
    ok(f"Independent episodes {n} " in t and n == sig["directional_episodes"], f"History: {n} independent episodes (the engine's count)")
    ok(f"State events {sig['state_events']} " in t and f"Signal observations {sig['observations']} " in t,
       "History: state events and signal observations shown separately")
    allm = view["stats"]["all"]
    done = {k: allm[k]["n_complete"] for k in ("1", "3", "5", "10")} if allm else {}
    if n and not any(done.values()):
        want = f"— {n} independent directional episode{'s' if n != 1 else ''}, all forward horizons currently pending."
        ok(want in t, f"History: headline from the data ({want})", t[:200])
    rows = _re.findall(r'<tr><th scope="row">(\d+ days?)</th>(.*?)</tr>',
                       _re.search(r"independent episodes by horizon</h3>(.*?)</table>", h, _re.S).group(1), _re.S)
    ok([r[0] for r in rows] == ["1 day", "3 days", "5 days", "10 days"], "History: horizon rows 1 / 3 / 5 / 10 days")
    for (lab, cells), k in zip(rows, ("1", "3", "5", "10")):
        if not done.get(k):
            ok(cells.count("Pending") == 6 and not _re.search(r"\b0%|0\.00", cells), f"History: {lab} incomplete -> Pending, not 0%")
        else:
            ok(f"(n={done[k]})" in cells, f"History: {lab} win rate shown with its n ({done[k]})")
    ok(t.count("independent episode") >= 1 and not _re.search(r"\b\d+ (trades|signals)\b", t),
       "History: no count presented as trades or 'signals'")
    # data boundary: exact archived Myfxbook % stay in the private results.json - the page-ready
    # view and the section carry only the band at the frozen 60 / 70 triggers
    leaked = [k for e in view["episodes"] for k in ("long", "short", "positions") if k in e]
    ok(view.get("schema") == 2 and not leaked and all(_re.fullmatch(r"Retail (long|short) (≥70%|60–69%)", e.get("retail_band", ""))
                                                    for e in view["episodes"]),
       "History: page-ready view holds retail bands only (no exact long / short %)", leaked[:3])
    ok(not _re.search(r"\d% long|\d% short", t) and t.count("Retail ") >= n,
       "History: the section shows retail bands, never an exact long / short %")


# Daily CME column headers, as oi.history_tables writes them (span.f is the desktop label).
_OI_FUT_HEADERS = ("Date", "Price", "Fut \u0394OI", "Futures OI", "Read")
_OI_OPT_HEADERS = ("Opt \u0394OI", "Options OI")
# A shown options cell may be blank until that day has oi_opt. These are empty, not values.
_OI_OPT_EMPTY = {
    "", "\u2014", "\u2013", "-", "n/a",
    "no data yet", "not available yet", "no open-interest data yet",
}
_OI_SECTION = "OI: daily CME section present in the OI tab"
_OI_LABEL = "OI: tab labelled daily CME open interest"
_OI_COLUMNS = ("OI: futures columns are shown; options columns match stored oi_opt "
               "(empty or no-data passes)")
_OI_METHOD = "OI: the methodology states CME preliminary open interest for that trade date"
_OI_VALUES = ("OI: each market's futures OI (and options OI when stored) is rendered "
              "from the daily CME archive")


def _load_oi_history(data_dir):
    """(date map, error). error is None when the file is missing or a usable dict.

    Missing is not an error: the tab then has to say daily OI is not available yet.
    A corrupt file is an error, so a broken archive cannot pass on the empty-state wording.
    """
    path = Path(data_dir) / "oi_history.json"
    if not path.exists():
        return None, None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        return None, f"unreadable ({e})"
    if not isinstance(data, dict):
        return None, f"not a date map ({type(data).__name__})"
    return data, None


def _shown_oi_rows(hist, inst, n):
    """The same days oi.day_rows keeps: newest first, skip a day with no futures change."""
    rows = []
    for day in sorted(hist, reverse=True):
        rec = hist.get(day)
        if not isinstance(rec, dict):
            continue
        d = rec.get(inst)
        if not isinstance(d, dict) or d.get("chg") is None:
            continue
        rows.append((day, d))
        if len(rows) >= n:
            break
    return rows


def _oi_market_blocks(tab):
    """{instrument: html from its h3 through its daily table}."""
    return {m.group(1): m.group(0)
            for m in re.finditer(r"<h3>([A-Za-z0-9]+)<small>(.*?)</table>", tab, re.S)}


def _oi_cell_text(inner):
    """Desktop label (span.f) when the cell has one, otherwise the cell's own text."""
    full = re.search(r"<span class=['\"]f['\"]>(.*?)</span>", inner, re.S)
    raw = full.group(1) if full else inner
    text = html.unescape(re.sub(r"<[^>]+>", "", raw)).replace("\xa0", " ").strip()
    return re.sub(r"\s+", " ", text)


def _oi_row_cells(row_html, tag):
    return [_oi_cell_text(inner)
            for inner in re.findall(rf"<{tag}\b[^>]*>(.*?)</{tag}>", row_html, re.S)]


def _oi_table(block):
    """(header cells, body rows) of the daily oi-tw table, or ([], []) when it is absent."""
    m = re.search(r"<table class=['\"]oi-tw['\"]>(.*?)</table>", block, re.S)
    if not m:
        return [], []
    table = m.group(1)
    header = []
    head = re.search(r"<thead>(.*?)</thead>", table, re.S)
    if head:
        row = re.search(r"<tr[^>]*>(.*?)</tr>", head.group(1), re.S)
        if row:
            header = _oi_row_cells(row.group(1), "th")
    body = []
    foot = re.search(r"<tbody>(.*?)</tbody>", table, re.S)
    if foot:
        body = [_oi_row_cells(row.group(1), "td")
                for row in re.finditer(r"<tr[^>]*>(.*?)</tr>", foot.group(1), re.S)]
    return header, body


def _fmt_oi(n):
    """The comma form oi.history_tables writes for an int level (420408 -> '420,408')."""
    if isinstance(n, bool) or not isinstance(n, int):
        return None
    return f"{n:,}"


def _opt_cell_empty(text):
    return text.casefold() in _OI_OPT_EMPTY


def _oi_unavailable(tab):
    return ("Daily OI data not available yet" in tab
            or "No open-interest data yet" in tab)


def check_oi(page, data_dir):
    """The Open interest tab is daily CME OI (futures, plus options when the Pi has pushed them).

    PR #29 replaced the weekly CFTC futures-equivalent section. These checks follow
    oi.render / history_tables: the daily heading and CME preliminary methodology, the
    futures columns, and each market's futures OI taken from oi_history.json. Options
    columns are validated only for markets whose shown days have oi_opt. Until that
    field exists, omitted options columns — or a column that only says 'no data yet' —
    pass.
    """
    m = re.search(r'<div class="panel" id="p-oi">(.*?)(<div class="panel" id="p-|\Z)', page, re.S)
    ok(m is not None, "OI: Open interest tab present (id=p-oi)")
    if not m:
        return
    tab = m.group(1)
    hist, err = _load_oi_history(data_dir)
    if err:
        ok(False, "OI: daily CME archive oi_history.json is readable", err)
        return
    if not hist:
        ok(_oi_unavailable(tab), "OI: no daily CME history -> tab says unavailable")
        return

    import oi as _oi
    shown = {}
    for inst in _oi.ORDER:
        rows = _shown_oi_rows(hist, inst, _oi.TABLE_DAYS)
        if rows:
            shown[inst] = rows
    if not shown:
        ok(False, "OI: oi_history.json has no daily futures rows to render")
        return

    blocks = _oi_market_blocks(tab)
    tables = {inst: _oi_table(blocks[inst]) if inst in blocks else ([], [])
              for inst in shown}

    ok("Daily open interest" in tab and "last 7 days, day by day" in tab and "oi-tw" in tab,
       _OI_SECTION)
    ok("the daily bias layer" in tab and "CFTC weekly" not in tab and "Options FE OI" not in tab,
       _OI_LABEL)

    bad_cols = []
    for inst, rows in shown.items():
        header, body = tables[inst]
        if any(h not in header for h in _OI_FUT_HEADERS):
            bad_cols.append(inst)
            continue
        has_opt = any(d.get("oi_opt") is not None for _, d in rows)
        opt_i = header.index("Options OI") if "Options OI" in header else None
        if not has_opt:
            if opt_i is None and "Opt \u0394OI" not in header:
                continue
            if (opt_i is not None and "Opt \u0394OI" in header and body
                    and all(opt_i < len(cells) and _opt_cell_empty(cells[opt_i]) for cells in body)):
                continue
            bad_cols.append(inst)
            continue
        if any(h not in header for h in _OI_OPT_HEADERS):
            bad_cols.append(inst)
    ok(not bad_cols, _OI_COLUMNS, bad_cols[:4])

    ok("how many futures contracts are still open" in tab
       and "CME preliminary open interest" in tab
       and "for that trade date" in tab,
       _OI_METHOD)

    miss = []
    for inst, rows in shown.items():
        header, body = tables[inst]
        fut_i = header.index("Futures OI") if "Futures OI" in header else None
        opt_i = header.index("Options OI") if "Options OI" in header else None
        has_opt = any(d.get("oi_opt") is not None for _, d in rows)
        if fut_i is None or len(body) != len(rows):
            miss.append(inst)
            continue
        bad = False
        for (_, d), cells in zip(rows, body):
            want = _fmt_oi(d.get("oi"))
            if want is None or fut_i >= len(cells) or cells[fut_i] != want:
                bad = True
                break
            if not has_opt:
                continue
            stored = d.get("oi_opt")
            got = cells[opt_i] if opt_i is not None and opt_i < len(cells) else None
            if stored is None:
                if got is None or not _opt_cell_empty(got):
                    bad = True
                    break
                continue
            if _fmt_oi(stored) is None or got != _fmt_oi(stored):
                bad = True
                break
        if bad or (has_opt and opt_i is None):
            miss.append(inst)
    ok(not miss, _OI_VALUES, miss[:4])


def finish():
    print(f"\ncheck_build: {len(OKS)} passed, {len(FAILS)} failed")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
