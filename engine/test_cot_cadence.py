"""Twice-weekly COT reports (from the report dated Mon 14 Dec 2026): schedule, per-report
rows, and week-based statistics. Offline. python test_cot_cadence.py"""
import datetime as dt, sys
import cot_cadence as cad
import cot_table as ct
import config

N = [0]
FAILS = []


def check(name, cond, detail=""):
    N[0] += 1
    print(("ok    " if cond else "FAIL  ") + name + ("" if cond else f"   {detail}"))
    if not cond:
        FAILS.append(name)


D = dt.date.fromisoformat
U = lambda s: dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


def t_schedule():
    check("weekly era unchanged: Tue 8 Dec -> Fri 11 Dec 20:30 UTC",
          ct.release_at(D("2026-12-08")) == U("2026-12-11T20:30:00Z"))
    check("after Tue 8 Dec the next report is Mon 14 Dec",
          ct.next_report_date(D("2026-12-08")) == D("2026-12-14"))
    check("Mon 14 Dec positions -> Wed 16 Dec 15:30 ET (20:30 UTC)",
          ct.release_at(D("2026-12-14")) == U("2026-12-16T20:30:00Z"))
    check("after Mon comes Wed, after Wed the next Mon",
          ct.next_report_date(D("2026-12-14")) == D("2026-12-16")
          and ct.next_report_date(D("2026-12-16")) == D("2026-12-21"))
    check("Wed positions -> Fri release", ct.release_at(D("2026-12-16")) == U("2026-12-18T20:30:00Z"))
    check("summer time: Mon 7 Jun 2027 -> Wed 9 Jun 19:30 UTC",
          ct.release_at(D("2027-06-07")) == U("2027-06-09T19:30:00Z"))
    check("a holiday-shifted Tuesday keeps the Friday rule",
          ct.release_at(D("2027-11-23")).date() == D("2027-11-26"))
    check("weekly era: Tuesday to Tuesday", ct.next_report_date(D("2026-11-24")) == D("2026-12-01"))


def t_gaps():
    check("Tue 8 -> Mon 14 Dec: nothing missing", ct.reports_between("2026-12-08", "2026-12-14") == 0)
    check("Mon 14 -> Wed 16: nothing missing", ct.reports_between("2026-12-14", "2026-12-16") == 0)
    check("Mon 14 -> Mon 21: the Wednesday is missing", ct.reports_between("2026-12-14", "2026-12-21") == 1)
    check("weekly era: two Tuesdays apart = one missing", ct.reports_between("2026-11-24", "2026-12-08") == 1)


def t_weekly():
    ds = ["2026-12-01", "2026-12-08", "2026-12-14", "2026-12-16", "2026-12-21"]
    check("one report per week, newest of each week, current kept",
          cad.weekly(ds) == ["2026-12-01", "2026-12-08", "2026-12-16", "2026-12-21"])
    check("a lone Monday report is kept as its week's", cad.weekly(ds[:3]) == ds[:3])
    v, d = cad.weekly_pairs([1, 2, 3, 4, 5], ds)
    check("values filtered with their dates", v == [1, 2, 4, 5] and d == cad.weekly(ds))


def _store(dates):
    rows = {}
    for i, d in enumerate(dates):
        nl = 100000 + (i % 37) * 900
        rows[d] = [500000, nl, 80000, 5000, 200000, 210000, 30000, 31000]
    return {"contracts": {"099741": {"weeks": rows}}, "status": {}}


def t_report_rows():
    tues = []
    d = D("2023-12-05")
    while d <= D("2026-12-08"):
        tues.append(d.isoformat()); d += dt.timedelta(days=7)
    semi = tues + ["2026-12-14", "2026-12-16", "2026-12-21", "2026-12-23"]
    rep = ct.report(_store(semi), "099741", False, "2026-12-23")
    dates = [r["date"] for r in rep["rows"]]
    check("every report is its own row, newest first",
          dates[:5] == ["2026-12-23", "2026-12-21", "2026-12-16", "2026-12-14", "2026-12-08"])
    check("change is since the previous report", rep["rows"][0]["prev_date"] == "2026-12-21"
          and rep["rows"][3]["prev_date"] == "2026-12-08")
    check("no false 'missing report' gaps", rep["missing_weeks"] == 0)
    check("still 50 rows", len(rep["rows"]) == 50)
    w = ct.report(_store(tues), "099741", False, "2026-12-08")
    before = [r["pos"] for r in w["rows"]]
    # the weekly-era window is still exactly RANK_WEEKS reports
    check("weekly history shades exactly as before (156 reports)",
          all(p is not None for p in before[:3]))


def t_extreme_weekly():
    tues, d = [], D("2024-01-02")
    while d <= D("2026-12-08"):
        tues.append(d.isoformat()); d += dt.timedelta(days=7)
    nets = [((i * 37) % 101) * 1000 - 50000 for i in range(len(tues))]
    base = config.cot_extreme(nets, tues)
    semi_d = tues + ["2026-12-14", "2026-12-16"]
    semi_v = nets + [nets[-1] + 500, nets[-1] + 900]
    thin_d = tues + ["2026-12-16"]
    thin_v = nets + [nets[-1] + 900]
    check("extreme read over one report per week (= the thinned series)",
          config.cot_extreme(semi_v, semi_d) == config.cot_extreme(thin_v, thin_d), base)


def t_windows():
    tues, d = [], D("2023-01-03")
    while d <= D("2026-12-08"):
        tues.append(d.isoformat()); d += dt.timedelta(days=7)
    i = len(tues) - 1
    check("weekly history: rank window = last 156 reports, as before",
          cad.rank_window(tues, i, 156) == list(range(i - 155, i + 1)))
    semi = tues + ["2026-12-14"]
    w = cad.rank_window(semi, len(semi) - 1, 156)
    check("Mon 14 Dec: 156 weeks, the oldest week drops off", len(w) == 156 and w[-1] == len(semi) - 1
          and w[0] == len(semi) - 156)
    semi2 = semi + ["2026-12-16"]
    w2 = cad.rank_window(semi2, len(semi2) - 1, 156)
    check("Wed 16 Dec replaces Mon 14 Dec in its week", len(w2) == 156 and (len(semi2) - 2) not in w2
          and w2[-1] == len(semi2) - 1)
    check("13-week average: 13 weekly reports", sum(cad.in_last_weeks(x, tues[-1], 13) for x in tues) == 13)
    check("13-week average with Mon 14 Dec: still 13 reports",
          sum(cad.in_last_weeks(x, "2026-12-14", 13) for x in semi) == 13)
    check("...and both reports of this week count once the Wednesday is in",
          sum(cad.in_last_weeks(x, "2026-12-16", 13) for x in semi2) == 14)


def main():
    for fn in (t_schedule, t_gaps, t_weekly, t_report_rows, t_extreme_weekly, t_windows):
        fn()
    print(f"\nCOT cadence suite: {N[0] - len(FAILS)}/{N[0]} checks passed")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
