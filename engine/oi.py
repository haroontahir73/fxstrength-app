"""Daily futures Open Interest — the bias layer, on its own page.

WHAT OI IS AND WHY IT MATTERS
-----------------------------
Open Interest is the number of futures contracts still open. A new buyer matched with a
new seller ADDS one; two existing holders closing REMOVES one. So OI measures whether
money is entering the market or leaving it.

Price alone cannot tell you that. A rally always means buyers were aggressive - but only
OI says whether those were NEW longs being opened (real demand) or old shorts buying
back to get out (a short-covering bounce with nobody new behind it). Same for a selloff.

Combining the day's price change with the day's OI change gives four states:

    price UP   + OI UP    NEW MONEY LONG      real demand      -> look for longs
    price UP   + OI DOWN  SHORT COVERING      fake demand      -> do not chase
    price DOWN + OI UP    NEW MONEY SHORT     real supply      -> look for shorts
    price DOWN + OI DOWN  LONG LIQUIDATION    fake selloff     -> do not chase

Two extra reads from the same series:
  * a BREAKOUT with OI rising is a real breakout (no retest needed);
  * after a long run, a spike day where OI FALLS is money leaving - the exit signal.

SOURCE AND SCHEDULE
-------------------
CME publishes PRELIMINARY volume/OI for the previous trade date overnight - but not on a
clock you can rely on, and the PC may be off when it lands. So there is no fixed window
and no giving up: from about 05:00 UTC this checks roughly ONCE AN HOUR until the
preliminary numbers for that trade date are in hand, then stops asking for that day.
Attempts are recorded in oi_state.json so a 5-minute watcher loop cannot turn into a
flood - see CME_PRODUCT_ID for why pace matters here.

PRELIMINARY ONLY. CME later reissues each day as a settled/final figure. Once a trade
date is stored it is FROZEN (`FREEZE_STORED_DAYS`): a later pull carrying finals writes
nothing over it. The bias was taken on the preliminary read, so that is what the history
keeps - back-data never quietly changes underneath a decision already made on it.

Sources are tried in order and the page names the one that worked:
  1. CME's own endpoint (what the user's Excel workbook calls) - note this only works
     from a real browser session, so in practice it arrives via `--merge` (see below)
  2. a local copy of that workbook (Open Interest.xlsm) when running on the user's PC

    python oi.py                      # check if due, then render
    python oi.py --force              # check right now regardless
    python oi.py --merge <pull.json>  # merge a browser pull (see CME_PRODUCT_ID below)
    python oi.py --seed <workbook>    # import history from the Excel workbook
    python oi.py --render-only        # rebuild the page from stored history
"""
import json, os, re, sys, time, zipfile, urllib.request, urllib.error
import datetime as dt
import xml.etree.ElementTree as ET
from pathlib import Path

from bulletin_oi import BASIS as BULLETIN_OPT_BASIS
from voi_totals_oi import BASIS as VOI_OPT_BASIS

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:                                             # noqa: BLE001
    pass

HERE = Path(__file__).parent
DATA = HERE / "data"
HIST_FILE = DATA / "oi_history.json"
STATE_FILE = DATA / "oi_state.json"
PAGE = HERE / "open-interest.html"           # daily CME is now the main OI page

# LINKS MUST BE ABSOLUTE. dashboard.html is a fragment with no <base>, and the Android app
# hands links to the browser without a document URL to resolve against - a relative
# "./open-interest.html" resolved against the Google Fonts stylesheet host and 404'd on
# fonts.googleapis.com. Full URLs work from the app, the browser and Pages alike.
SITE = os.environ.get("FXS_SITE", "https://haroontahir73.github.io/fxstrength-app")
PAGE_URL = f"{SITE}/open-interest.html"
DASH_URL = f"{SITE}/dashboard.html"

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
      "Referer": "https://www.cmegroup.com/tools-information/quikstrike/volume-open-interest.html"}

CME_EXPORT = ("https://www.cmegroup.com/CmeWS/exp/voiProductsViewExport.ctl"
              "?media=xls&tradeDate={date}&assetClassId={ac}&reportType=P&excluded=CEE,CEU,KCB")
ASSET_CLASS = {3: "FX", 8: "Metals", 5: "Energy"}

# The clean JSON behind the same numbers - one call returns ~34 days of daily OI + volume:
#   https://www.cmegroup.com/CmeWS/mvc/Volume/LastTotals/{PRODUCT_ID}?days=30&isProtected
# Verified against the user's Excel workbook: identical values on every overlapping date.
#
# IT ONLY WORKS FROM A REAL BROWSER SESSION. Plain urllib/curl gets HTTP 403 ("This IP
# address is blocked due to suspected web scraping") no matter what UA or cookies you send
# - CME blocks on the request signature, not the IP, which is why the Excel workbook could
# always fetch it and this script cannot. Drive it through the browser tooling instead, and
# SLOWLY: ~150 requests fired in parallel got the session blocked for several minutes, while
# 10 requests at 2.5-3s apart run clean. Ten a day is all this needs.
#
# Pull with (in a browser on cmegroup.com), then feed the result to `oi.py --merge <file>`:
#   for (const [name,id] of Object.entries(CME_PRODUCT_ID)) { ...fetch..., sleep 2500 }
CME_PRODUCT_ID = {"Gold": 437, "Silver": 458, "Oil": 425, "EUR": 58, "GBP": 42,
                  "JPY": 69, "AUD": 37, "NZD": 78, "CAD": 48, "CHF": 86}
CME_LAST_TOTALS = ("https://www.cmegroup.com/CmeWS/mvc/Volume/LastTotals/{pid}"
                   "?days={days}&isProtected")

# instrument -> (CME product-name match, price symbol for the direction read)
INSTRUMENTS = {
    "Gold":   ("gold",              "GC=F"),
    "Silver": ("silver",            "SI=F"),
    "Oil":    ("crude oil",         "CL=F"),
    "EUR":    ("euro fx",           "6E=F"),
    "GBP":    ("british pound",     "6B=F"),
    "JPY":    ("japanese yen",      "6J=F"),
    "AUD":    ("australian dollar", "6A=F"),
    "NZD":    ("new zealand dollar", "6N=F"),
    "CAD":    ("canadian dollar",   "6C=F"),
    "CHF":    ("swiss franc",       "6S=F"),
}
ORDER = ["Gold", "Silver", "Oil", "EUR", "GBP", "JPY", "AUD", "NZD", "CAD", "CHF"]
# CME product code beside each instrument. The options block always lists these ten.
OPT_MARKETS = (
    ("Gold", "GC"), ("Silver", "SI"), ("Oil", "CL"),
    ("EUR", "6E"), ("GBP", "6B"), ("JPY", "6J"),
    ("AUD", "6A"), ("NZD", "6N"), ("CAD", "6C"), ("CHF", "6S"),
)

# RETRY POLICY
# Not fixed windows. CME publishes the preliminary report when it publishes - and the PC
# may be off when it does - so the rule is simply: keep trying, about once an hour, until
# the preliminary numbers for the target trade date are in hand. No giving up at the New
# York open, no giving up overnight. Once the day is captured, stop asking entirely.
RETRY_GAP_MIN = 60        # ~hourly. Human pace; see CME_PRODUCT_ID on why that matters.
FIRST_TRY_UTC = (5, 0)    # from ~05:00 UTC, i.e. before London. Just where the day starts.

# BACK OFF WHEN WE ARE BEING REFUSED, rather than knocking every hour regardless.
# From a runner (plain urllib, no browser) CME answers 403 every single time, so an hourly
# retry there is ~45 pointless blocked requests a day against a host that already rate-
# limits us. After this many consecutive refusals, drop to one polite attempt every few
# hours; a single success resets it.
BLOCKED_STREAK_BEFORE_BACKOFF = 3
BACKOFF_GAP_MIN = 6 * 60

# HARD CAP: at most one CME request per calendar day. The source is aggressive about
# rate-limiting; hammering it every hour just gets the IP blocked for days.
MAX_CME_ATTEMPTS_PER_DAY = 1

# PRELIMINARY ONLY - never revise.
# CME reissues each trade date later as a final/settled figure. The desk wants the
# preliminary read (that is what is available in time to set the day's bias) and wants it
# FROZEN: once a day is stored it is never rewritten, so a later pull carrying finals
# cannot quietly restate history under a decision that was already made on it.
FREEZE_STORED_DAYS = True


# ---------------------------------------------------------------- small helpers
def _load(p, default):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:                                         # noqa: BLE001
        return default


def _save(p, obj):
    try:
        Path(p).parent.mkdir(exist_ok=True)
        Path(p).write_text(json.dumps(obj, indent=1), encoding="utf-8")
    except Exception as e:                                    # noqa: BLE001
        print(f"  could not write {p}: {type(e).__name__}")


def _get(url, timeout=30):
    req = urllib.request.Request(url, headers=UA)
    return urllib.request.urlopen(req, timeout=timeout).read()


def prev_business_day(d):
    d -= dt.timedelta(days=1)
    while d.weekday() >= 5:
        d -= dt.timedelta(days=1)
    return d


def trade_days_behind(last, today=None):
    """How many TRADE DATES behind the newest report that can exist - not calendar days.

    There is no Saturday or Sunday trade date, and Monday's own figures do not publish
    until Tuesday. So on a Sunday and on a Monday the newest report that can possibly
    exist is still Friday's. Counting calendar days called that '2 days old' and '3 days
    old' and stamped the page STALE every single weekend, when nothing was wrong at all.
    0 = as current as it gets. 1 = the next report is due but has not landed yet.
    """
    if not last:
        return None
    if isinstance(last, str):
        try:
            last = dt.date.fromisoformat(last)
        except ValueError:
            return None
    today = today or dt.datetime.now(dt.timezone.utc).date()
    expected = prev_business_day(today)
    if last >= expected:
        return 0
    n, d = 0, expected
    while d > last and n < 40:
        n += 1
        d = prev_business_day(d)
    return n


def should_try(state, tkey, now=None):
    """(try?, why). Hourly retries until the preliminary report for `tkey` is captured -
    stretched to `BACKOFF_GAP_MIN` while the source is actively refusing us."""
    now = now or dt.datetime.now(dt.timezone.utc)
    if (now.hour, now.minute) < FIRST_TRY_UTC and not state.get("attempts", {}).get(tkey):
        return False, "before the first attempt of the day"
    blocked = state.get("blocked_streak", 0)
    gap = BACKOFF_GAP_MIN if blocked >= BLOCKED_STREAK_BEFORE_BACKOFF else RETRY_GAP_MIN
    last = state.get("last_attempt_for", {}).get(tkey)
    if last:
        try:
            mins = (now - dt.datetime.fromisoformat(last)).total_seconds() / 60
        except Exception:                                     # noqa: BLE001
            mins = gap
        if mins < gap:
            why = f"tried {mins:.0f} min ago, waiting {gap - mins:.0f} more"
            if gap == BACKOFF_GAP_MIN:
                why += f" (backed off - refused {blocked}x in a row)"
            return False, why
    return True, "due"


def _option_field(key):
    return key in ("oi_opt", "chg_opt", "volume_opt") or str(key).startswith("oi_opt")


def _stored_option_locked(cur, key):
    """Keep a stored options reading when a later futures sync or CME pull arrives.

    A FINAL bulletin stays even when futures freeze is off. A named basis — the monthly
    VOI series, or the bulletin's monthly-plus-weekly series — is not CME's optionOi
    total, so those fields are not overwritten and a blank change is not filled in.
    A futures-only day has no basis yet, and a new options field can still be added.
    """
    if not isinstance(cur, dict) or not _option_field(key):
        return False
    if cur.get("oi_opt_status") == "FINAL":
        return True
    return bool(cur.get("oi_opt_basis"))


def merge_days(hist, day_map, freeze=FREEZE_STORED_DAYS):
    """Write {day: {inst: {field: val}}} into hist, FIELD BY FIELD. With `freeze`, a field
    already stored is left exactly as it was - preliminary stays preliminary, finals never
    overwrite - but a NEW field (e.g. options OI backfilled after futures) can still be added
    to a day whose futures fields are already frozen. Final bulletin options, and any options
    reading that already names its basis, stay either way."""
    written = skipped = 0
    for day, vals in day_map.items():
        for inst, rec in vals.items():
            if not isinstance(rec, dict):
                continue
            cur = hist.setdefault(day, {}).setdefault(inst, {})
            for k, v in rec.items():
                if v is None or _stored_option_locked(cur, k):
                    skipped += 1
                    continue
                if freeze and cur.get(k) is not None:
                    skipped += 1
                    continue
                cur[k] = v
                written += 1
    return written, skipped


def overlay_futures(hist, incoming):
    """Workbook rows update futures oi/chg/volume only. They do not delete options."""
    for day, vals in incoming.items():
        bucket = hist.setdefault(day, {})
        for inst, rec in (vals or {}).items():
            if not isinstance(rec, dict):
                continue
            cur = bucket.setdefault(inst, {})
            for k in ("oi", "chg", "volume"):
                if rec.get(k) is not None:
                    cur[k] = rec[k]
    return hist


def merge_local_history(published, local):
    """Fold a PC copy of the archive into the published one without dropping options.

    sync_cloud.py carries this file up from the machine that captures futures. That
    copy does not contain options written on the repo (VOI Totals, the bulletin).
    Replacing the published file with it deleted the 6 Nov and 9 Nov preliminary
    readings. Published days and published options fields stay. Futures values in
    the local copy still win, including a day the published file does not have yet.
    A stored options basis, or a FINAL reading, is not overwritten by a different
    options payload. Neither argument is modified.
    """
    hist = json.loads(json.dumps(published if isinstance(published, dict) else {}))
    if not isinstance(local, dict):
        return hist
    for day, vals in local.items():
        if not isinstance(vals, dict):
            continue
        bucket = hist.setdefault(day, {})
        if not isinstance(bucket, dict):
            bucket = {}
            hist[day] = bucket
        for inst, rec in vals.items():
            if not isinstance(rec, dict):
                continue
            cur = bucket.get(inst)
            if not isinstance(cur, dict):
                cur = {}
                bucket[inst] = cur
            for k, v in rec.items():
                if _stored_option_locked(cur, k):
                    continue
                # A blank local field must not erase a number already stored.
                if v is None and cur.get(k) is not None:
                    continue
                cur[k] = v
    return hist


def restore_omitted_options(previous, current):
    """Copy option fields that `current` dropped. Nothing `current` still stores changes.

    A futures sync that replaces oi_history.json omits options it does not know
    about. This fills those keys from `previous` and leaves every futures value,
    and every option value still present, exactly as `current` has them. A day
    `current` no longer has is not put back (the archive also trims old days on
    purpose). Neither argument is modified.
    """
    hist = json.loads(json.dumps(current if isinstance(current, dict) else {}))
    if not isinstance(previous, dict):
        return hist
    for day, vals in previous.items():
        bucket = hist.get(day)
        if not isinstance(bucket, dict) or not isinstance(vals, dict):
            continue
        for inst, rec in vals.items():
            cur = bucket.get(inst)
            if not isinstance(cur, dict) or not isinstance(rec, dict):
                continue
            for k, v in rec.items():
                if _option_field(k) and k not in cur:
                    cur[k] = v
    return hist


# ---------------------------------------------------------------- source 1: CME
def _parse_cme_xls(raw):
    """The 'xls' export is really an HTML table. Returns [(product, volume, oi, chg)]."""
    txt = raw.decode("utf-8", "replace")
    if "<" not in txt:
        return []
    rows = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", txt, re.S | re.I):
        cells = [re.sub(r"<[^>]+>", "", c).replace("&nbsp;", " ").strip()
                 for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.S | re.I)]
        if len(cells) >= 8 and cells[0]:
            rows.append(cells)
    return rows


def _num(s):
    try:
        return int(float(str(s).replace(",", "").replace("(", "-").replace(")", "")))
    except Exception:                                         # noqa: BLE001
        return None


_LAST_REASON = ""


def fetch_cme(trade_date):
    """{instrument: {oi, chg, volume}} for one trade date, or {} if unavailable."""
    global _LAST_REASON
    out, ds = {}, trade_date.strftime("%Y%m%d")
    for ac in (3, 8, 5):
        try:
            raw = _get(CME_EXPORT.format(date=ds, ac=ac))
        except urllib.error.HTTPError as e:
            body = ""
            try:
                body = e.read()[:200].decode("utf-8", "replace")
            except Exception:                                 # noqa: BLE001
                pass
            _LAST_REASON = (f"CME HTTP {e.code}" +
                            (" - IP blocked as a scraper" if "blocked" in body.lower() else ""))
            print(f"  CME {ASSET_CLASS.get(ac, ac)}: HTTP {e.code} {body[:80]}")
            continue
        except Exception as e:                                # noqa: BLE001
            _LAST_REASON = f"CME {type(e).__name__}"
            print(f"  CME {ASSET_CLASS.get(ac, ac)}: {type(e).__name__}")
            continue
        _fold_rows(out, _parse_cme_xls(raw))
    return out


def fetch_cme_options():
    """Fetch options OI from the LastTotals JSON API for all instruments.
    Returns {day: {inst: {oi_opt, chg_opt, volume_opt}}} for up to 30 days.
    This endpoint serves a real browser-like UA from residential IPs (the Pi)
    but is blocked from datacenter IPs (GitHub Actions)."""
    day_map = {}
    for inst, pid in CME_PRODUCT_ID.items():
        url = CME_LAST_TOTALS.format(pid=pid, days=30)
        try:
            raw = _get(url, timeout=20)
            data = json.loads(raw)
        except urllib.error.HTTPError as e:
            print(f"  options {inst}: HTTP {e.code} (skipping)")
            return {}                           # stop on first refusal, don't hammer
        except Exception as e:                  # noqa: BLE001
            print(f"  options {inst}: {type(e).__name__} (skipping)")
            return {}
        vd = data.get("vdate") or []
        for v in vd:
            opt_oi_str = v.get("optionOi") or ""
            if not opt_oi_str or opt_oi_str == "-":
                continue
            day_str = v.get("formattedDate", "")
            if len(day_str) != 8:
                continue
            day = f"{day_str[:4]}-{day_str[4:6]}-{day_str[6:]}"
            rec = day_map.setdefault(day, {}).setdefault(inst, {})
            rec["oi_opt"] = _num(opt_oi_str)
            rec["chg_opt"] = _num(v.get("optionOiChange") or v.get("optionChange"))
            rec["volume_opt"] = _num(v.get("optionVolume"))
        time.sleep(2.5)                         # human pace
    print(f"  options: got {len(day_map)} days across {len(CME_PRODUCT_ID)} instruments")
    return day_map


def _fold_rows(out, rows):
    """Classify export rows into {inst: {oi,chg,volume, oi_opt,chg_opt,volume_opt}} by the
    Type column. Pure (no network) so it is unit-testable against a fixture export.
    layout: Name | Type | Globex | OpenOutcry | ClearPort | Volume | OI | Change"""
    for cells in rows:
        name = cells[0].lower()
        typ = (cells[1] if len(cells) > 1 else "").lower()       # Futures / Options
        for inst, (match, _) in INSTRUMENTS.items():
            if match not in name:
                continue
            vol, oi, chg = _num(cells[5]), _num(cells[6]), _num(cells[7])
            if not oi:
                continue
            rec = out.setdefault(inst, {})
            if "opt" in typ:                                     # raw options OI (kept separate
                rec.setdefault("oi_opt", oi)                     # from CFTC delta-adjusted FE OI)
                rec.setdefault("chg_opt", chg)
                rec.setdefault("volume_opt", vol)
            else:                                                # futures (default)
                rec.setdefault("oi", oi)
                rec.setdefault("chg", chg)
                rec.setdefault("volume", vol)
    return out


# ---------------------------------------------------------------- source 2: the workbook
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def _sheet_map(z):
    wb = ET.fromstring(z.read("xl/workbook.xml"))
    rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
    rmap = {r.get("Id"): r.get("Target") for r in rels}
    rid_attr = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
    out = {}
    for s in wb.iter(f"{NS}sheet"):
        t = rmap.get(s.get(rid_attr), "")
        out[s.get("name")] = ("xl/" + t.lstrip("/")) if not t.startswith("/") else t.lstrip("/")
    return out


def _cell_rc(ref):
    m = re.match(r"([A-Z]+)(\d+)", ref or "")
    if not m:
        return None, None
    n = 0
    for ch in m.group(1):
        n = n * 26 + (ord(ch) - 64)
    return int(m.group(2)) - 1, n - 1


def read_workbook(path):
    """Import every instrument sheet. Layout: Date | Volume | OI | Change, newest first.
    Returns {'YYYY-MM-DD': {inst: {oi, chg, volume}}}."""
    z = zipfile.ZipFile(path)
    sheets = _sheet_map(z)
    epoch = dt.date(1899, 12, 30)
    hist = {}
    for inst in INSTRUMENTS:
        target = sheets.get(inst)
        if not target:
            continue
        try:
            root = ET.fromstring(z.read(target))
        except KeyError:
            continue
        grid = {}
        for c in root.iter(f"{NS}c"):
            r, col = _cell_rc(c.get("r"))
            if r is None or col > 4:
                continue
            v = c.find(f"{NS}v")
            if v is not None and v.text:
                grid[(r, col)] = v.text
        r = 1
        while (r, 0) in grid:
            try:
                serial = int(float(grid[(r, 0)]))
                # guard: a stray number in the date column becomes 1900-01-xx and would
                # sit in the history forever as a bogus "oldest" day
                if serial < 36526:                            # before 2000-01-01
                    r += 1
                    continue
                day = (epoch + dt.timedelta(days=serial)).isoformat()
                oi = _num(grid.get((r, 2)))
                if oi:
                    hist.setdefault(day, {})[inst] = {
                        "oi": oi, "chg": _num(grid.get((r, 3))),
                        "volume": _num(grid.get((r, 1)))}
            except Exception:                                 # noqa: BLE001
                pass
            r += 1
    return hist


# ---------------------------------------------------------------- price direction
def price_moves(days_back=70):
    """{instrument: [(date, close)]} from Yahoo - the price half of the OI read.

    The window has to be generous: when the OI source has been down for a while the
    newest OI day can be weeks back, and a short price window would leave nothing to
    pair it with (the read would silently go blank rather than say "stale")."""
    out = {}
    for inst, (_, sym) in INSTRUMENTS.items():
        try:
            u = (f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}"
                 f"?range=6mo&interval=1d")
            d = json.loads(_get(u, timeout=15))
            r = d["chart"]["result"][0]
            ts = r["timestamp"]
            cl = r["indicators"]["quote"][0]["close"]
            ser = [(dt.datetime.fromtimestamp(t, dt.timezone.utc).date().isoformat(), c)
                   for t, c in zip(ts, cl) if c is not None]
            out[inst] = ser[-days_back:]
        except Exception:                                     # noqa: BLE001
            continue
    return out


# ---------------------------------------------------------------- the read
STATES = {
    ("up", "up"):     ("NEW MONEY LONG", "pos",
                       "Price rose and new contracts opened - real buying, not a bounce. "
                       "Bias: look for longs only."),
    ("up", "down"):   ("SHORT COVERING", "warn",
                       "Price rose but contracts CLOSED - old shorts buying back, no new "
                       "buyers behind it. Do not chase this rally."),
    ("down", "up"):   ("NEW MONEY SHORT", "neg",
                       "Price fell and new contracts opened - real selling. "
                       "Bias: look for shorts only."),
    ("down", "down"): ("LONG LIQUIDATION", "warn",
                       "Price fell but contracts CLOSED - holders getting out rather than "
                       "new sellers arriving. A weak selloff; do not chase it down."),
}


TABLE_DAYS = 7           # last 7 days


def day_rows(hist, prices, inst, n=TABLE_DAYS):
    """The last `n` trading days for one instrument, newest first.

    Rule #1 is about the SEQUENCE, not a single print: days that keep closing up with OI
    rising are the ones you hold and add into; a shrinking OI increase after a long run is
    profit-taking starting; OI falling on a spike day is the exit. One row cannot show any
    of that, so the page always carries a fortnight."""
    px = {d: c for d, c in (prices.get(inst) or [])}
    pdates = [d for d, _ in (prices.get(inst) or [])]
    rows = []
    for day in sorted(hist, reverse=True):
        d = hist[day].get(inst)
        if not d or d.get("chg") is None:
            continue
        chg_px = None
        if day in px:
            i = pdates.index(day)
            if i > 0:
                prev = px[pdates[i - 1]]
                chg_px = (px[day] - prev) / prev * 100
        state = cls = None
        if chg_px:
            state, cls, _ = STATES[("up" if chg_px > 0 else "down",
                                    "up" if d["chg"] > 0 else "down")]
        rows.append({"date": day, "oi": d["oi"], "chg": d["chg"],
                     "px_chg_pct": round(chg_px, 2) if chg_px is not None else None,
                     "state": state, "cls": cls})
        if len(rows) >= n:
            break
    return rows


def analyse(hist, prices):
    """Per instrument: the latest day that has BOTH an OI change and a price change."""
    days = sorted(hist)
    out = {}
    for inst in ORDER:
        rec = None
        for day in reversed(days):
            d = hist[day].get(inst)
            if not d or d.get("chg") is None:
                continue
            ser = prices.get(inst) or []
            px = {x[0]: x[1] for x in ser}
            if day not in px:
                continue
            i = [x[0] for x in ser].index(day)
            if i == 0:
                continue
            chg_px = px[day] - ser[i - 1][1]
            if chg_px == 0:
                continue
            key = ("up" if chg_px > 0 else "down", "up" if d["chg"] > 0 else "down")
            label, cls, note = STATES[key]
            # 20-day average |change| gives "is this a big OI day or a nothing day"
            recent = [abs(hist[x][inst]["chg"]) for x in days[-25:]
                      if hist[x].get(inst, {}).get("chg") is not None]
            avg = sum(recent) / len(recent) if recent else 0
            rec = {"date": day, "oi": d["oi"], "chg": d["chg"],
                   "oi_pct": round(d["chg"] / max(d["oi"] - d["chg"], 1) * 100, 2),
                   "px": round(px[day], 4), "px_chg_pct": round(chg_px / ser[i - 1][1] * 100, 2),
                   "state": label, "cls": cls, "note": note,
                   "size": ("big" if avg and abs(d["chg"]) > 1.8 * avg else
                            "small" if avg and abs(d["chg"]) < 0.4 * avg else "normal"),
                   "avg_chg": round(avg)}
            break
        out[inst] = rec
    return out


# ---------------------------------------------------------------- USD (derived)
# The Dollar Index future (DX) trades on ICE, whose daily OI sits behind a reCAPTCHA'd
# click-through that forbids redistribution - so USD cannot be read directly (owner asked,
# 23 Dec 2026). Every CME currency future IS a currency against the dollar, so the dollar's
# read is the mirror image of theirs: euro falling with OI rising (new euro shorts) is new
# money into the dollar. Weighted by the Dollar Index basket; the five CME currencies cover
# ~96% of it (SEK, 4.2%, has no CME future here).
USD_WEIGHTS = {"EUR": 57.6, "JPY": 13.6, "GBP": 11.9, "CAD": 9.1, "CHF": 3.6}
USD_MIN_COVER = 70.0     # need at least this much of the basket on a day, or no read


def _usd_from(parts):
    """parts: [(ccy, weight, currency px %, currency OI chg)] for ONE day -> USD read or None."""
    parts = [p for p in parts if p[2]]          # a zero/None price move has no direction
    cover = sum(p[1] for p in parts)
    if cover < USD_MIN_COVER:
        return None
    usd_px = sum(-w * px for _, w, px, _ in parts) / cover          # dollar = mirror image
    dir_w = sum(w * (1 if px < 0 else -1) for _, w, px, _ in parts)  # +w where USD rose
    if dir_w == 0:
        return None
    new_w = sum(w for _, w, _, chg in parts if chg > 0)              # OI rising = new money
    key = ("up" if dir_w > 0 else "down", "up" if new_w * 2 >= cover else "down")
    label, cls, note = STATES[key]
    return {"usd_px_pct": round(usd_px, 3),
            "agree": round(abs(dir_w) / cover * 100),     # % of basket agreeing on direction
            "new_share": round(new_w / cover * 100),      # % of basket where OI rose
            "cover": round(cover, 1), "state": label, "cls": cls, "note": note,
            "parts": [{"ccy": c, "w": w, "px": round(px, 2), "chg": chg,
                       "usd": "up" if px < 0 else "down"} for c, w, px, chg in parts]}


def usd_rows(hist, prices, n=TABLE_DAYS):
    """Derived USD read per trading day, newest first (same days as the currency tables)."""
    by_day = {}
    for ccy, w in USD_WEIGHTS.items():
        for r in day_rows(hist, prices, ccy, n + 10):
            if r["px_chg_pct"] is not None:
                by_day.setdefault(r["date"], []).append((ccy, w, r["px_chg_pct"], r["chg"]))
    out = []
    for day in sorted(by_day, reverse=True):
        rd = _usd_from(by_day[day])
        if rd:
            rd["date"] = day
            out.append(rd)
        if len(out) >= n:
            break
    return out


def usd_section(hist, prices):
    """The USD row + its last-7-days table, for the OI page."""
    rows = usd_rows(hist, prices)
    if not rows:
        return ""
    r0 = rows[0]
    strength = ("strong" if r0["agree"] >= 80 else "mixed" if r0["agree"] < 50 else "moderate")
    body = []
    for r in rows:
        mix = " &middot; ".join(
            f"{p['ccy']} {'&uarr;' if p['usd'] == 'up' else '&darr;'}"
            f"{'+' if p['chg'] > 0 else '&minus;'}OI" for p in r["parts"])
        body.append(
            f"<tr><td class='oi-day'>{_fs(_daylabel(r['date']), _daylabel(r['date'])[:6])}</td>"
            f"<td class='{'up' if r['usd_px_pct'] > 0 else 'dn'}'>{r['usd_px_pct']:+.2f}%</td>"
            f"<td>{r['agree']}%</td><td>{r['new_share']}%</td>"
            f"<td class='st'><span class='oi-tag {r['cls']}'>"
            f"{SHORT_STATE.get(r['state'], r['state'])}</span></td></tr>"
            f"<tr><td></td><td colspan='4' style='font-size:10.5px;color:var(--mut,#8a8a94)'>"
            f"{mix}</td></tr>")
    return (
        '<div class="oi-hist"><h2>USD &mdash; derived from the CME currency futures</h2>'
        '<p class="oi-sub">The Dollar Index future trades on ICE, whose daily open interest '
        'is not freely available, so USD is read as the <b>mirror image</b> of the five CME '
        'currency futures, weighted like the Dollar Index (EUR 58%, JPY 14%, GBP 12%, CAD 9%, '
        'CHF 4%). Euro falling with its OI rising = new euro shorts = new money <b>into</b> the '
        'dollar. <b>Agree</b> = share of the basket where the dollar moved the same way; '
        '<b>New money</b> = share where open interest rose. Under each day: which way the '
        'dollar went against each currency (&uarr;/&darr;) and whether that future\'s OI rose '
        'or fell. A proxy, not DX itself &mdash; check it against the CFTC weekly report.</p>'
        f'<div class="oi-row"><div class="oi-nm">USD<span>{r0["date"]}</span></div>'
        f'<div class="oi-num" style="color:{"#3fbe83" if r0["usd_px_pct"] > 0 else "#ec6a5e"}">'
        f'{r0["usd_px_pct"]:+.2f}%</div>'
        f'<div class="oi-num">{r0["agree"]}%<br><span style="font-size:10.5px;'
        f'color:var(--mut,#8a8a94)">agree &middot; {strength}</span></div>'
        f'<div><span class="oi-tag {r0["cls"]}">{r0["state"]}</span>'
        f'<div class="oi-note" style="margin-top:5px">{_esc(r0["note"])}</div></div></div>'
        "<table class='oi-tw'><thead><tr><th>Date</th><th>USD</th><th>Agree</th>"
        "<th>New money</th><th>Read</th></tr></thead>"
        f"<tbody>{''.join(body)}</tbody></table></div>")


def pctile(hist, inst, field, weeks=52):
    """Percentile rank (0-100) of the latest value of `field` over ~`weeks` of trading days."""
    vals = [hist[d][inst][field] for d in sorted(hist)
            if hist[d].get(inst, {}).get(field) is not None]
    vals = vals[-(weeks * 5):]
    if len(vals) < 10:
        return None
    cur = vals[-1]
    return round(sum(1 for v in vals if v <= cur) / len(vals) * 100)




# ---------------------------------------------------------------- fetch orchestration
def update(force=False):
    """Try the source, honouring the retry windows. Returns (hist, state)."""
    now = dt.datetime.now(dt.timezone.utc)
    hist = _load(HIST_FILE, {})
    state = _load(STATE_FILE, {})
    target = prev_business_day(now.date())
    tkey = target.isoformat()

    # already have the preliminary read for this trade date - stop asking
    if hist.get(tkey) and not force:
        print(f"  {tkey} already captured - nothing to do")
        return hist, state

    # Hard cap: at most MAX_CME_ATTEMPTS_PER_DAY requests to CME per calendar day,
    # regardless of trade date. This prevents IP blocking.
    if not force:
        today_str = now.date().isoformat()
        all_attempts = state.get("attempts", {})
        today_count = sum(
            1 for _tkey, times in all_attempts.items()
            for t in times
            if t[:10] == today_str
        )
        if today_count >= MAX_CME_ATTEMPTS_PER_DAY:
            print(f"  already contacted CME {today_count} time(s) today - "
                  f"capped at {MAX_CME_ATTEMPTS_PER_DAY}/day")
            return hist, state

    ok, why = should_try(state, tkey, now)
    if not ok and not force:
        print(f"  holding off on {tkey}: {why}")
        return hist, state

    n_try = len(state.get("attempts", {}).get(tkey, [])) + 1
    print(f"  attempt #{n_try} for {tkey}")
    got = fetch_cme(target)
    src = "cme"
    if not got:
        wb = os.environ.get("OI_WORKBOOK") or str(Path.home() / "Desktop" / "Open Interest.xlsm")
        if Path(wb).exists():
            try:
                imported = read_workbook(wb)
                w, s = merge_days(hist, imported)
                got = imported.get(tkey, {})
                src = "workbook"
                print(f"  CME unavailable - workbook gave {w} new cells ({s} already held)")
            except Exception as e:                            # noqa: BLE001
                print(f"  workbook read failed: {type(e).__name__}: {e}")

    # OPTIONS OI: fetch from the LastTotals JSON API (works from residential IPs like
    # the Pi, blocked from datacenter IPs). merge_days is field-level so options fields
    # backfill into days whose futures are already frozen.
    try:
        opt_days = fetch_cme_options()
        if opt_days:
            ow, os_ = merge_days(hist, opt_days)
            print(f"  options OI: {ow} new cells written, {os_} already held")
    except Exception as e:                                    # noqa: BLE001
        print(f"  options OI fetch failed: {type(e).__name__}: {e}")

    state.setdefault("attempts", {}).setdefault(tkey, []).append(now.isoformat())
    state.setdefault("last_attempt_for", {})[tkey] = now.isoformat()
    state["last_attempt"] = now.isoformat()
    state["last_reason"] = _LAST_REASON or ("ok" if got else "not published yet")
    # Track refusals separately from "published nothing yet" - only the former should
    # make us back off. A success, from any source, clears it.
    if got:
        state["blocked_streak"] = 0
    elif "403" in (_LAST_REASON or "") or "blocked" in (_LAST_REASON or "").lower():
        state["blocked_streak"] = state.get("blocked_streak", 0) + 1
    if got:
        w, s = merge_days(hist, {tkey: got})
        state["last_good"] = now.isoformat()
        state["last_good_date"] = tkey
        state["source"] = src
        print(f"  got {len(got)} instruments for {tkey} from {src} "
              f"({w} written, {s} already held)")
    else:
        print(f"  {tkey} not published yet (attempt #{n_try}) - "
              f"retrying in ~{RETRY_GAP_MIN} min, and again until it lands")
    # keep a year
    for d in sorted(hist)[:-260]:
        hist.pop(d, None)
    state["attempts"] = {k: v for k, v in state["attempts"].items()
                         if k >= (now.date() - dt.timedelta(days=10)).isoformat()}
    _save(HIST_FILE, hist)
    _save(STATE_FILE, state)
    return hist, state


# ---------------------------------------------------------------- page
def _esc(s):
    return ("" if s is None else str(s)).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


CSS = """<style>
.oi-wrap{font-family:"IBM Plex Sans",system-ui,sans-serif;max-width:900px;margin:0 auto}
.oi-wrap h2{font-size:19px;margin:26px 0 6px}
.oi-sub{color:var(--mut,#8a8a94);font-size:13px;line-height:1.55;margin:0 0 14px;max-width:66ch}
.oi-row{display:grid;grid-template-columns:96px 74px 96px 1fr;gap:14px;align-items:center;
  padding:11px 0;border-bottom:1px solid var(--line,#2a2a31)}
.oi-row:last-child{border-bottom:0}
.oi-nm{font-family:"IBM Plex Mono",monospace;font-weight:600;font-size:14px}
.oi-nm span{display:block;font-family:inherit;font-weight:400;font-size:11px;color:var(--mut,#8a8a94)}
.oi-num{font-family:"IBM Plex Mono",monospace;font-size:13px;text-align:right}
.oi-tag{font-family:"IBM Plex Mono",monospace;font-size:10.5px;padding:3px 8px;border-radius:999px;
  white-space:nowrap;display:inline-block}
.oi-tag.pos{color:#3fbe83;background:rgba(63,190,131,.13)}
.oi-tag.neg{color:#ec6a5e;background:rgba(236,106,94,.13)}
.oi-tag.warn{color:#e0a63a;background:rgba(224,166,58,.13)}
.oi-tag.mut{color:var(--mut,#8a8a94);background:var(--surface2,#22222a)}
.oi-note{font-size:12.5px;color:var(--ink2,#c9c9d2);line-height:1.5}
.oi-key{margin:16px 0;border-collapse:collapse;font-size:12.5px;width:100%}
.oi-key td{padding:7px 10px;border-bottom:1px solid var(--line,#2a2a31);vertical-align:top}
.oi-key td:first-child{font-family:"IBM Plex Mono",monospace;white-space:nowrap;color:var(--mut,#8a8a94)}
.oi-stale{padding:9px 12px;border-radius:7px;font-size:12.5px;margin:10px 0}
.oi-stale.ok{background:rgba(63,190,131,.10);color:#3fbe83}
.oi-stale.old{background:rgba(224,166,58,.12);color:#e0a63a}
.oi-type-badge{font-family:"IBM Plex Mono",monospace;font-size:11px;padding:3px 10px;
  border-radius:999px;margin-left:10px;vertical-align:middle;font-weight:600;letter-spacing:.04em}
.oi-type-badge.fut{color:#5b9cf5;background:rgba(91,156,245,.13)}
.oi-type-badge.opt{color:#c78af0;background:rgba(199,138,240,.13)}
.oi-hist{margin:26px 0 0}
.oi-hist h3{font-size:15px;margin:22px 0 2px;font-family:"IBM Plex Mono",monospace}
.oi-hist h3 small{font-family:"IBM Plex Sans",sans-serif;font-weight:400;font-size:11.5px;
  color:var(--mut,#8a8a94);margin-left:8px}
.oi-opt{margin:22px 0 8px}
.oi-opt h2{font-size:19px;margin:0 0 6px}
.oi-opt .mut{color:var(--mut,#8a8a94);font-size:11px;margin-left:4px}
.oi-opt-scroll{overflow-x:auto;max-width:100%}
.oi-tw{width:100%;border-collapse:collapse;font-size:12.5px;
  font-family:"IBM Plex Mono",monospace;margin-top:6px}
.oi-tw th{text-align:right;font-weight:600;font-size:10.5px;letter-spacing:.06em;
  color:var(--mut,#8a8a94);padding:5px 8px;border-bottom:1px solid var(--line,#2a2a31)}
.oi-tw th:first-child,.oi-tw td:first-child{text-align:left}
.oi-tw th:last-child,.oi-tw td:last-child{text-align:left}
.oi-tw td{text-align:right;padding:5px 8px;border-bottom:1px solid rgba(255,255,255,.045)}
.oi-tw tr:last-child td{border-bottom:0}
.oi-tw .up{color:#3fbe83} .oi-tw .dn{color:#ec6a5e} .oi-tw .na{color:var(--mut,#8a8a94)}
.oi-tw .st{font-size:10.5px;white-space:nowrap}
.oi-tw .oi-day{white-space:nowrap}
/* phone: compact, every column visible, no sideways scroll */
.oi-tw .s{display:none}
@media(max-width:560px){
  .oi-tw{font-size:11px;table-layout:auto}
  .oi-tw th{font-size:9px;letter-spacing:0;padding:4px 3px;text-transform:none}
  .oi-tw td{padding:3px 3px}
  .oi-tw .f{display:none} .oi-tw .s{display:inline}
  .oi-tw .st,.oi-tw .oi-tag{font-size:9px}
  .oi-tag{padding:1px 5px}
  .oi-hist h3{font-size:13px;margin:14px 0 0}
  .oi-hist h3 small{display:block;margin:1px 0 0;font-size:10.5px}
  .oi-row{grid-template-columns:62px 58px 1fr;gap:6px 8px;padding:8px 0}
  .oi-row>:nth-child(4){grid-column:1/-1}
  .oi-nm{font-size:13px} .oi-num{font-size:12px}
  .oi-tag{white-space:normal} .oi-note{font-size:11.5px}
  .oi-wrap h2{font-size:16px;margin:18px 0 4px} .oi-sub{font-size:12px}
}
</style>"""


SHORT_STATE = {"NEW MONEY LONG": "new longs", "SHORT COVERING": "short cover",
               "NEW MONEY SHORT": "new shorts", "LONG LIQUIDATION": "long liq"}


def _k(n):
    """881,290 -> 881k ; 1,832,500 -> 1.83m - short form for the phone layout."""
    a = abs(n)
    if a >= 1_000_000:
        return f"{n/1_000_000:.2f}m"
    if a >= 10_000:
        return f"{n/1_000:.0f}k"
    if a >= 1_000:
        return f"{n/1_000:.1f}k"
    return f"{n}"


def _fs(full, short):
    """Full text on desktop, short on a phone."""
    return f"<span class='f'>{full}</span><span class='s'>{short}</span>"


def _daylabel(iso):
    """"Fri 04 Sep" - the weekday is what the user actually reads; a bare 09-04 is easy to
    misread, and ambiguous between day-first and month-first conventions."""
    try:
        d = dt.date.fromisoformat(iso)
        return f"{d.strftime('%a')} {d.strftime('%d %b')}"
    except Exception:                                          # noqa: BLE001
        return iso[5:]


def _day_has_futures(hist, day):
    bucket = hist.get(day) if isinstance(hist, dict) else None
    if not isinstance(bucket, dict):
        return False
    for inst in ORDER:
        rec = bucket.get(inst)
        if isinstance(rec, dict) and rec.get("oi") is not None and rec.get("chg") is not None:
            return True
    return False


def latest_futures_day(hist):
    """Newest trade date that actually has a futures open-interest change."""
    if not isinstance(hist, dict):
        return None
    for day in sorted(hist, reverse=True):
        if _day_has_futures(hist, day):
            return day
    return None


def futures_asof(hist, state):
    """Trade date for the futures banner. An options-only day does not become it."""
    state = state or {}
    for key in ("last_good_date", "newest"):
        day = state.get(key)
        if _day_has_futures(hist, day):
            return day
    return latest_futures_day(hist)


def _latest_options(hist, inst):
    if not isinstance(hist, dict):
        return None, None
    for day in sorted(hist, reverse=True):
        bucket = hist.get(day)
        if not isinstance(bucket, dict):
            continue
        rec = bucket.get(inst)
        if isinstance(rec, dict) and rec.get("oi_opt") is not None:
            return day, rec
    return None, None


def _as_int(n):
    if isinstance(n, bool) or not isinstance(n, int):
        return None
    return n


def _opt_num_cell(n):
    """A contract count. Missing is a dash. A stored zero stays zero."""
    n = _as_int(n)
    if n is None:
        return "<td class='na'>&mdash;</td>"
    return f"<td class='vol'>{_fs(format(n, ','), _k(n))}</td>"


def _opt_chg_cell(n):
    """Day-over-day change. Missing is a dash, never a made-up zero."""
    n = _as_int(n)
    if n is None:
        return "<td class='na'>&mdash;</td>"
    cls = "up" if n > 0 else "dn" if n < 0 else ""
    sign = "+" if n > 0 else ""
    return f"<td class='{cls}'>{_fs(format(n, '+,'), sign + _k(n))}</td>"


def _opt_status_cell(status):
    if status == "PRELIMINARY":
        return f"<td class='st'>{_fs('PRELIMINARY', 'PRELIM')}</td>"
    if status == "FINAL":
        return f"<td class='st'>{_fs('FINAL', 'FINAL')}</td>"
    return "<td class='na'>&mdash;</td>"


def _opt_date_cell(day):
    if not day:
        return "<td class='na'>&mdash;</td>"
    try:
        d = dt.date.fromisoformat(day)
    except ValueError:
        return f"<td>{_esc(day)}</td>"
    return (f"<td class='oi-day' title='{day}'>"
            f"{_fs(d.strftime('%a %d %b %Y'), d.strftime('%d %b'))}</td>")


def _snapshot_intro(bases, any_opt):
    known = {b for b in bases if b}
    head = ("<b>Options OI</b> is outstanding option contracts, "
            "raw contract counts (calls + puts)")
    if not any_opt or (known and known <= {VOI_OPT_BASIS}):
        series = (", monthly standard options only. "
                  "Weeklies, micros, minis and crosses are not included. ")
    elif any_opt and not known:
        series = ". Micros, minis and average-price options are not in that count. "
    elif known <= {BULLETIN_OPT_BASIS}:
        series = (". The count includes the monthly series and the weekly series. "
                  "Micros, minis and average-price options are not included. ")
    else:
        series = (". Each row keeps the basis it was stored on, and those bases "
                  "are not mixed into one change. ")
    tail = ("It is not a futures-equivalent or delta-adjusted figure. "
            "A dash means that figure is not stored. It is not zero. "
            "The first day of a series has no change.")
    return f'<p class="oi-sub">{head}{series}{tail}</p>'


def _history_opt_note(bases):
    known = {b for b in bases if b}
    if known and known <= {VOI_OPT_BASIS}:
        which = "monthly standard options only"
    elif not known or known <= {BULLETIN_OPT_BASIS}:
        which = "its monthly series and its weekly series"
    else:
        which = "the basis stored on that day"
    return ('<p class="oi-sub"><b>Options OI</b> is outstanding option contracts, calls plus '
            f'puts, on the standard full-size future ({which}). '
            'Micros, minis and average-price options are not in that count. It is not a '
            'futures-equivalent or delta-adjusted figure. A blank options change means there is '
            'no earlier options observation on the same basis. Futures OI in the same row stays '
            'the stored preliminary figure when the final bulletin later revises it.</p>')


def options_snapshot(hist):
    """Latest raw options reading for every standard market. Always rendered.

    Total, calls, puts and the change when a prior day of the same series exists.
    The trade date and PRELIMINARY/FINAL label come from that reading. A missing
    figure is a dash. Futures rows are left to the tables above and below.
    """
    hist = hist if isinstance(hist, dict) else {}
    rows = []
    bases = []
    any_opt = False
    for inst, code in OPT_MARKETS:
        day, rec = _latest_options(hist, inst)
        rec = rec or {}
        held = rec.get("oi_opt") is not None
        if held:
            any_opt = True
            bases.append(rec.get("oi_opt_basis"))
        rows.append(
            "<tr>"
            f"<td>{_esc(inst)} <span class='mut'>{code}</span></td>"
            f"{_opt_date_cell(day if held else None)}"
            f"{_opt_status_cell(rec.get('oi_opt_status') if held else None)}"
            f"{_opt_num_cell(rec.get('oi_opt') if held else None)}"
            f"{_opt_num_cell(rec.get('oi_opt_calls') if held else None)}"
            f"{_opt_num_cell(rec.get('oi_opt_puts') if held else None)}"
            f"{_opt_chg_cell(rec.get('chg_opt') if held else None)}"
            "</tr>")
    return (
        '<div class="oi-opt">'
        '<h2>Standard options open interest</h2>'
        + _snapshot_intro(bases, any_opt) +
        '<div class="oi-opt-scroll"><table class="oi-tw"><thead><tr>'
        f"<th>{_fs('Market', 'Mkt')}</th>"
        f"<th>{_fs('Trade date', 'Date')}</th>"
        f"<th>{_fs('Status', 'St')}</th>"
        f"<th class='vol'>{_fs('Options OI', 'Opt')}</th>"
        f"<th class='vol'>{_fs('Calls', 'Calls')}</th>"
        f"<th class='vol'>{_fs('Puts', 'Puts')}</th>"
        f"<th>{_fs('Change', 'Δ')}</th>"
        "</tr></thead><tbody>"
        + "".join(rows) +
        "</tbody></table></div></div>")


def _options_strip_line(hist):
    """One line for the dashboard card. The full breakdown is on the OI tab and page."""
    days = []
    statuses = set()
    monthly = True
    for inst, _code in OPT_MARKETS:
        day, rec = _latest_options(hist, inst)
        if day is None:
            continue
        days.append(day)
        statuses.add(rec.get("oi_opt_status"))
        if rec.get("oi_opt_basis") != VOI_OPT_BASIS:
            monthly = False
    label = ("raw contract counts (calls + puts), monthly standard options only"
             if monthly else "raw contract counts (calls + puts)")
    if not days:
        return (f'<div style="margin-top:7px"><b>Options</b> {label}'
                ' &middot; no reading stored yet</div>')
    day = max(days)
    try:
        shown = dt.date.fromisoformat(day).strftime("%d %b %Y")
    except ValueError:
        shown = day
    if statuses == {"PRELIMINARY"}:
        st = " PRELIMINARY"
    elif statuses == {"FINAL"}:
        st = " FINAL"
    else:
        st = ""
    return (f'<div style="margin-top:7px"><b>Options</b> {label}'
            f' &middot; {shown}{st}</div>')


LONG_DAYS = 50           # the per-market history a positioning card opens (owner, Dec 2026)


def slug(inst):
    """Anchor id fragment for one instrument: 'Gold' -> 'gold'."""
    return "".join(ch for ch in inst.lower() if ch.isalnum())


def history_long(hist, prices, n=LONG_DAYS):
    """One hidden block per instrument with its last `n` trading days, shown only when a
    positioning card links to it (#oih-<slug>, CSS :target). Same columns as the 7-day
    tables. Placed right under the card grid, so a tap lands just below the cards."""
    out = []
    for inst in ORDER:
        rows = day_rows(hist, prices, inst, n=n)
        if not rows:
            continue
        net = sum(r["chg"] for r in rows)
        up = sum(1 for r in rows if r["chg"] > 0)
        body, has_opt, _ = _hist_body(hist, rows, inst, month_on_phone=True)
        opt_hdr = (f"<th>{_fs('Opt ΔOI', 'ΔOpt')}</th>"
                   f"<th class='vol'>{_fs('Options OI', 'Opt OI')}</th>") if has_opt else ""
        out.append(
            f'<div class="oih50" id="oih-{slug(inst)}">'
            f'<h3>{inst} &mdash; last {len(rows)} trading days<small>net {net:+,} contracts '
            f'&middot; {up} of {len(rows)} days up</small></h3>'
            "<table class='oi-tw'><thead><tr><th>Date</th><th>Price</th>"
            f"<th>{_fs('Fut ΔOI', 'ΔFut')}</th><th class='vol'>{_fs('Futures OI', 'Fut OI')}</th>"
            f"{opt_hdr}<th>Read</th></tr></thead><tbody>{''.join(body)}</tbody></table>"
            '<p class="oih50-close"><a href="#oir-top">&uarr; Back to the cards</a></p></div>')
    if not out:
        return ""
    return ('<style>.oih50{display:none;scroll-margin-top:8px;margin:4px 0 18px}'
            '.oih50:target{display:block}.oih50 h3 small{display:block;font-weight:400;'
            'opacity:.7;font-size:12px;margin-top:2px}.oih50-close{margin:8px 0 0}'
            '.oih50-close a{color:var(--accent,#5457d6)}</style>' + "".join(out))


def _hist_body(hist, rows, inst, month_on_phone=False):
    """Table rows for history_tables / history_long. -> (rows_html, has_opt, bases).
    month_on_phone: the phone date reads "11 Dec" not "Fri 11" (50 rows span ~10 weeks)."""
    has_opt = any(hist.get(r["date"], {}).get(inst, {}).get("oi_opt") is not None for r in rows)
    bases, body = [], []
    for r in rows:
        d = hist.get(r["date"], {}).get(inst, {})
        pc = ("<td class='na'>&mdash;</td>" if r["px_chg_pct"] is None else
              f"<td class='{'up' if r['px_chg_pct'] > 0 else 'dn'}'>{r['px_chg_pct']:+.2f}%</td>")
        st = (f"<td class='st na'>&mdash;</td>" if not r["state"] else
              f"<td class='st'><span class='oi-tag {r['cls']}'>"
              f"{SHORT_STATE.get(r['state'], r['state'])}</span></td>")
        lab = _daylabel(r["date"])
        opt_cells = ""
        if has_opt:
            oi_opt = d.get("oi_opt")
            if oi_opt is not None:
                bases.append(d.get("oi_opt_basis"))
            if oi_opt is None:
                opt_cells = "<td class='na'>&mdash;</td><td class='na'>&mdash;</td>"
            else:
                opt_cells = f"{_opt_chg_cell(d.get('chg_opt'))}{_opt_num_cell(oi_opt)}"
        body.append(
            f"<tr><td class='oi-day'>{_fs(lab, lab[4:] if month_on_phone else lab[:6])}</td>{pc}"
            f"<td class='{'up' if r['chg'] > 0 else 'dn'}'>{_fs(format(r['chg'], '+,'), ('+' if r['chg'] > 0 else '') + _k(r['chg']))}</td>"
            f"<td class='vol'>{_fs(format(r['oi'], ','), _k(r['oi']))}</td>"
            f"{opt_cells}{st}</tr>")
    return body, has_opt, bases


def history_tables(hist, prices):
    """Combined daily rows per instrument — futures and options OI side by side."""
    blocks = []
    any_opt = False
    shown_bases = []
    for inst in ORDER:
        rows = day_rows(hist, prices, inst)
        if not rows:
            continue
        net = sum(r["chg"] for r in rows)
        up = sum(1 for r in rows if r["chg"] > 0)
        body, has_opt, bases = _hist_body(hist, rows, inst)
        any_opt = any_opt or has_opt
        shown_bases.extend(bases)
        opt_hdr = (f"<th>{_fs('Opt ΔOI', 'ΔOpt')}</th>"
                   f"<th class='vol'>{_fs('Options OI', 'Opt OI')}</th>") if has_opt else ""
        blocks.append(
            f"<h3>{inst}<small>{len(rows)} days &middot; net "
            f"{net:+,} contracts &middot; {up} of {len(rows)} days up</small></h3>"
            "<table class='oi-tw'><thead><tr><th>Date</th><th>Price</th>"
            f"<th>{_fs('Fut ΔOI', 'ΔFut')}</th><th class='vol'>{_fs('Futures OI', 'Fut OI')}</th>"
            f"{opt_hdr}<th>Read</th></tr></thead>"
            f"<tbody>{''.join(body)}</tbody></table>")
    if not blocks:
        return ""
    opt_note = _history_opt_note(shown_bases) if any_opt else ""
    return ('<div class="oi-hist"><h2>Daily open interest &mdash; last 7 days, day by day</h2>'
            '<p class="oi-sub">Rule&nbsp;#1 is about the <b>run</b>, not one print. Days that '
            'keep closing up with open interest rising are the ones to hold and add into. '
            'A shrinking OI increase after a long run is profit-taking starting. OI falling '
            'on a spike day is the exit.</p>' + "".join(blocks) + opt_note + '</div>')


def options_tables(hist, n=TABLE_DAYS):
    """Kept so older callers still resolve. The snapshot is rendered on its own, above the daily tables."""
    return ""


def render(hist, state, reads, prices=None):
    now = dt.datetime.now(dt.timezone.utc)
    last = futures_asof(hist, state)
    if last is None:
        last = state.get("last_good_date") or state.get("newest") or (sorted(hist)[-1] if hist else None)
    behind = trade_days_behind(last, now.date())
    weekend = now.weekday() >= 5
    if behind is None:
        banner = ('<div class="oi-stale old">No open-interest data yet &mdash; '
                  'checking about once an hour until CME publishes.</div>')
    elif behind == 0:
        extra = (' There is no Saturday or Sunday trade date, so this stands until the '
                 'next session settles.' if weekend else '')
        banner = (f'<div class="oi-stale ok">Current &mdash; preliminary open interest for '
                  f'trade date {last}. This is the newest report that exists.{extra}</div>')
    elif behind == 1:
        banner = (f'<div class="oi-stale ok">Latest is trade date {last}. The next report is '
                  f'due &mdash; CME publishes overnight, and it is collected as soon as it '
                  f'lands.</div>')
    else:
        why = state.get("last_reason")
        why = f' Last check: {_esc(why)}.' if why else ""
        banner = (f'<div class="oi-stale old">Latest is trade date {last} &mdash; '
                  f'{behind} trading days behind.{why} Treat the reads below as stale.</div>')

    rows = []
    for inst in ORDER:
        r = reads.get(inst)
        if not r:
            rows.append(f'<div class="oi-row"><div class="oi-nm">{inst}</div>'
                        f'<div class="oi-num">&mdash;</div><div></div>'
                        f'<div class="oi-note oi-tag mut">no matching price/OI day</div></div>')
            continue
        size = ("" if r["size"] == "normal" else
                f' <span class="oi-tag mut">{"big move" if r["size"] == "big" else "quiet"}</span>')
        rows.append(
            f'<div class="oi-row">'
            f'<div class="oi-nm">{inst}<span>{r["date"]}</span></div>'
            f'<div class="oi-num" style="color:{"#3fbe83" if r["px_chg_pct"] > 0 else "#ec6a5e"}">'
            f'{r["px_chg_pct"]:+.2f}%</div>'
            f'<div class="oi-num" style="color:{"#3fbe83" if r["chg"] > 0 else "#ec6a5e"}">'
            f'{r["chg"]:+,}<br><span style="font-size:10.5px;color:var(--mut,#8a8a94)">'
            f'{r["oi"]:,} open</span></div>'
            f'<div><span class="oi-tag {r["cls"]}">{r["state"]}</span>{size}'
            f'<div class="oi-note" style="margin-top:5px">{_esc(r["note"])}</div></div>'
            f'</div>')

    return (CSS + '<section class="oi-wrap">'
            '<h2>Open Interest &mdash; the daily bias layer</h2>'
            '<p class="oi-sub">Open interest is how many futures contracts are still open. '
            'It goes UP when new money opens a position and DOWN when someone closes one. '
            'Price on its own cannot tell you which is happening &mdash; pair the day\'s price '
            'move with the day\'s OI move and you can see whether a rally is real buying or '
            'just shorts getting out.</p>'
            + banner +
            '<table class="oi-key">'
            '<tr><td>price UP &middot; OI UP</td><td><b>New money long.</b> Real demand &mdash; '
            'buyers are opening fresh positions. Look for longs.</td></tr>'
            '<tr><td>price UP &middot; OI DOWN</td><td><b>Short covering.</b> The move is old '
            'shorts closing, not new buying. Do not chase.</td></tr>'
            '<tr><td>price DOWN &middot; OI UP</td><td><b>New money short.</b> Real selling. '
            'Look for shorts.</td></tr>'
            '<tr><td>price DOWN &middot; OI DOWN</td><td><b>Long liquidation.</b> Holders '
            'getting out rather than new sellers arriving. A weak selloff.</td></tr>'
            '<tr><td>breakout + OI UP</td><td>A real breakout &mdash; no retest needed.</td></tr>'
            '<tr><td>spike day + OI DOWN</td><td>Money leaving on the spike. The classic '
            'exit signal after a long run.</td></tr>'
            '</table>'
            f'<div class="oi-rows">{"".join(rows)}</div>'
            + usd_section(hist, prices or {})
            + options_snapshot(hist)
            + history_tables(hist, prices or {})
            + options_tables(hist) +
            f'<p class="oi-sub" style="margin-top:16px">Price change is the futures close vs the '
            f'previous close. OI is CME preliminary open interest for that trade date, published '
            f'overnight &mdash; so the reading is about <b>yesterday\'s</b> session and sets '
            f'<b>today\'s</b> bias. Checked before London, again mid-London, again at the New York '
            f'open, then the next day. Page built {now.strftime("%d %b %H:%M UTC")}.</p>'
            '</section>')


def write_page(block):
    PAGE.write_text('<!doctype html><meta charset="utf-8">'
                    '<meta name="viewport" content="width=device-width,initial-scale=1">'
                    '<title>Open Interest</title>'
                    '<link rel="preconnect" href="https://fonts.googleapis.com">'
                    '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?'
                    'family=IBM+Plex+Mono:wght@400;600&family=IBM+Plex+Sans:wght@400;600;700'
                    '&display=swap">'
                    '<body style="margin:0;padding:18px 16px 40px;background:#14141a;'
                    'color:#ecedf2;font-family:\'IBM Plex Sans\',system-ui,sans-serif">'
                    f'<p style="max-width:900px;margin:0 auto 4px"><a href="{DASH_URL}" '
                    'style="color:#8b8df0;font-size:13px;text-decoration:none">&larr; back to the '
                    'desk</a></p>' + block + "</body>", encoding="utf-8")
    print(f"  wrote {PAGE.name}")


# ---------------------------------------------------------------- dashboard strip
MARK_A, MARK_B = "<!--OI_STRIP_START-->", "<!--OI_STRIP_END-->"


def strip_block(state, reads, hist=None):
    """A one-line summary + link, injected into dashboard.html so the OI page is findable."""
    longs = [i for i, r in reads.items() if r and r["state"] == "NEW MONEY LONG"]
    shorts = [i for i, r in reads.items() if r and r["state"] == "NEW MONEY SHORT"]
    fake = [i for i, r in reads.items()
            if r and r["state"] in ("SHORT COVERING", "LONG LIQUIDATION")]
    if hist is None:
        last = state.get("last_good_date") or state.get("newest") or "n/a"
        opt_line = ""
    else:
        last = (futures_asof(hist, state) or state.get("last_good_date")
                or state.get("newest") or "n/a")
        opt_line = _options_strip_line(hist)
    # trade days, not calendar days - see trade_days_behind(). Otherwise every Sunday and
    # Monday this card claimed the data was days old when it was the newest that exists.
    behind = trade_days_behind(last)
    age = ("" if behind is None else
           " &middot; current" if behind == 0 else
           " &middot; next report due" if behind == 1 else
           f' &middot; <b>{behind} trading days behind</b>')
    def _lst(x):
        return ", ".join(x) if x else "none"
    # A big tappable card in the page header: template.py holds an empty marker pair under
    # the Economic calendar link, above the tabs. Without that slot it falls to the foot of
    # the page, where the user could not find it on the phone.
    # In the desk (and its Android app) the card opens the Open interest TAB in place: the
    # app hands any other page to the phone's browser (owner, Dec 2026). Only where there is
    # no such tab does the link fall through to the standalone page.
    return (
        f'<a href="{PAGE_URL}" onclick="{_TAB_JS}" style="display:block;text-decoration:none;'
        'color:inherit;margin:4px 0;padding:13px 15px;border-radius:10px;'
        'background:rgba(59,91,219,.10);border:1px solid rgba(120,140,255,.35);'
        'font:14px/1.55 -apple-system,BlinkMacSystemFont,\'Segoe UI\',Roboto,sans-serif">'
        '<div style="display:flex;align-items:center;justify-content:space-between;gap:10px">'
        '<b style="font-size:14.5px">DAILY OPEN INTEREST (CME) &middot; futures + options</b>'
        '<span style="color:#8b8df0;font-weight:700;white-space:nowrap">Open &rarr;</span></div>'
        f'<div style="font-size:12px;opacity:.6;margin-top:2px">trade date {last}{age} '
        '&middot; last 2 weeks, day by day</div>'
        f'<div style="margin-top:7px"><span style="color:#3fbe83">New longs:</span> '
        f'{_lst(longs)}<br><span style="color:#ec6a5e">New shorts:</span> {_lst(shorts)}'
        f'<br><span style="color:#e0a63a">No new money (do not chase):</span> {_lst(fake)}'
        f'</div>{opt_line}</a>')


_TAB_JS = ("var t=document.getElementById('tab-oi');if(!t)return true;t.checked=true;"
           "var n=document.querySelector('nav.tabs');(n||t).scrollIntoView({block:'start'});"
           "return false")


def inject_strip(html_path, block):
    p = Path(html_path)
    if not p.exists():
        return False
    html = p.read_text(encoding="utf-8")
    wrapped = MARK_A + block + MARK_B
    if MARK_A in html and MARK_B in html:
        html = re.sub(re.escape(MARK_A) + ".*?" + re.escape(MARK_B),
                      lambda _: wrapped, html, flags=re.S)
    else:
        # THE VERY TOP, above the MACRO / MICRO block. Open interest is its own page, so
        # this is navigation - and it has to be on the first screen. It sat lower down and
        # the user genuinely could not find the page on his phone; below one screenful on
        # a 375px display may as well not exist.
        anchor = "<!--COMMODITY_NEWS_START-->"
        if anchor in html:
            i = html.index(anchor)
            html = html[:i] + wrapped + html[i:]
            p.write_text(html, encoding="utf-8")
            print(f"  injected the OI card at the top of {p.name}")
            return True
        m = re.search(r'<section>\s*<h2>\s*What moved each score', html, flags=re.I)
        if not m:
            m = re.search(r'<section>\s*<h2>\s*Pair ranking', html, flags=re.I)
        if m:
            html = html[:m.start()] + wrapped + html[m.start():]
        elif "</body>" in html:
            html = html.replace("</body>", wrapped + "\n</body>")
        else:
            html += wrapped
    p.write_text(html, encoding="utf-8")
    print(f"  injected the OI strip into {p.name}")
    return True


def _pull_into(day_map, inst, rows, suf):
    """Fill day_map[day][inst] with oi/chg/volume (suf="") or oi_opt/... (suf="_opt").
    `chg` is derived from consecutive days so a gap can never produce a wrong day-change."""
    prev = None
    for ds, oi, vol in sorted(rows, key=lambda r: r[0]):
        day = f"{ds[:4]}-{ds[4:6]}-{ds[6:]}"
        rec = day_map.setdefault(day, {}).setdefault(inst, {})
        rec[f"oi{suf}"] = oi
        rec[f"chg{suf}"] = (oi - prev) if prev is not None else None
        rec[f"volume{suf}"] = vol
        prev = oi


def merge_pull(path):
    """Merge a browser pull into oi_history.json. Per instrument, accepts EITHER a futures
    list [[YYYYMMDD, oi, volume], ...] (back-compat) OR a dict {"fut": [...], "opt": [...]}
    carrying raw options OI alongside futures (kept distinct from CFTC delta-adjusted FE OI)."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    hist = _load(HIST_FILE, {})
    day_map = {}
    for inst, rows in raw.items():
        if isinstance(rows, dict):
            _pull_into(day_map, inst, rows.get("fut") or [], "")
            _pull_into(day_map, inst, rows.get("opt") or [], "_opt")
        elif isinstance(rows, list):
            _pull_into(day_map, inst, rows, "")
        else:
            print(f"  skip {inst}: {rows}")
            continue
    # A 30-day pull mostly repeats days we already hold, and by then CME has replaced the
    # preliminary figures with finals. Freeze wins: only genuinely new days are written.
    n, held = merge_days(hist, day_map)
    print(f"  {n} new cells written, {held} already held (preliminary kept, finals ignored)")
    _save(HIST_FILE, hist)
    state = _load(STATE_FILE, {})
    state["last_good"] = dt.datetime.now(dt.timezone.utc).isoformat()
    state["last_good_date"] = sorted(hist)[-1]
    state["source"] = "cme (browser pull)"
    state["last_reason"] = "ok"
    _save(STATE_FILE, state)
    print(f"  merged {n} cells; history {len(hist)} days, newest {sorted(hist)[-1]}")
    return hist, state


def main():
    args = sys.argv[1:]
    if "--merge" in args:
        hist, state = merge_pull(args[args.index("--merge") + 1])
    elif "--seed" in args:
        wb = args[args.index("--seed") + 1]
        hist = _load(HIST_FILE, {})
        overlay_futures(hist, read_workbook(wb))
        _save(HIST_FILE, hist)
        print(f"  seeded {len(hist)} days from {Path(wb).name}")
        state = _load(STATE_FILE, {})
    elif "--render-only" in args:
        hist, state = _load(HIST_FILE, {}), _load(STATE_FILE, {})
    else:
        hist, state = update(force="--force" in args)

    # the newest day actually in the history, whatever route it arrived by - the banner
    # and the strip both key off this so a seeded-only history still dates itself
    if hist:
        # Futures freshness stays on a day that has futures. An options-only date
        # must not make the banner claim the futures book has moved.
        state["newest"] = latest_futures_day(hist) or sorted(hist)[-1]
        _save(STATE_FILE, state)

    prices = price_moves()
    reads = analyse(hist, prices)
    for inst in ORDER:
        r = reads.get(inst)
        if r:
            print(f"  {inst:7} {r['date']}  px {r['px_chg_pct']:+6.2f}%  "
                  f"OI {r['chg']:+8,}  {r['state']}")
    for u in usd_rows(hist, prices, 1):
        print(f"  {'USD*':7} {u['date']}  px {u['usd_px_pct']:+6.2f}%  "
              f"agree {u['agree']}%  new {u['new_share']}%  {u['state']}  (derived)")
        reads["USD"] = {"state": u["state"]}      # strip lists only; render draws its own row
    write_page(render(hist, state, {k: v for k, v in reads.items() if k != "USD"}, prices))
    target = next((a for a in args if a.endswith(".html")), "dashboard.html")
    inject_strip(target, strip_block(state, reads, hist))


if __name__ == "__main__":
    main()
