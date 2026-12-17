"""COT report cadence - shared by every module that reads COT history.

From the report dated Monday 14 Dec 2026 the CFTC publishes twice a week: Monday positions
on Wednesday and Wednesday positions on Friday, 15:30 US Eastern (press release 9336-26).
Before that it was Tuesday positions on Friday.

The desk shows EVERY report as it comes (owner, Dec 2026): tables get a row per report and
"change" means since the previous report. Statistics whose meaning is a span of time
(1y / 3y / 5y percentiles, 52-week extremes, the 50-week divergence window, 52-week options
stats) are taken over ONE report per week - the newest in each Mon-Sun week, so the current
report is always included - which keeps them comparable with the years of weekly history
and with the backtests that calibrated them.

Stdlib only; safe to import from anywhere (config.py included).
"""
import datetime as dt

SEMIWEEKLY_FROM = dt.date(2026, 12, 14)     # first twice-weekly report (Monday positions)


def _d(x):
    return x if isinstance(x, dt.date) else dt.date.fromisoformat(str(x)[:10])


def weekly_mask(dates):
    """For dates sorted oldest first: True where that report is the newest of its Mon-Sun
    week. The last report is always kept."""
    ds = [_d(x) for x in dates]
    wk = [d.isocalendar()[:2] for d in ds]
    return [i == len(ds) - 1 or wk[i] != wk[i + 1] for i in range(len(ds))]


def weekly(dates):
    """The dates kept by weekly_mask, same type and order as given."""
    return [x for x, keep in zip(dates, weekly_mask(dates)) if keep]


def weekly_pairs(values, dates):
    """(values, dates) filtered together to one report per week."""
    m = weekly_mask(dates)
    return ([v for v, k in zip(values, m) if k], [d for d, k in zip(dates, m) if k])


def since(date, weeks):
    """ISO date `weeks` weeks before `date` (time-based windows over every report)."""
    return (_d(date) - dt.timedelta(weeks=weeks)).isoformat()


def rank_window(dates, idx, weeks):
    """Indices of the reports a percentile at dates[idx] is ranked against: one per week
    (newest of each week, dates[idx] itself always kept), the last `weeks` of them. With
    weekly history this is exactly the last `weeks` reports, as before Dec 2026."""
    pre = list(range(idx + 1))
    keep = [i for i, k in zip(pre, weekly_mask(dates[:idx + 1])) if k]
    return keep[-weeks:]


def in_last_weeks(date, newest, weeks):
    """True if `date` falls in the `weeks` Mon-Sun weeks ending with `newest`'s week."""
    n = _d(newest)
    first = n - dt.timedelta(days=n.weekday()) - dt.timedelta(weeks=weeks - 1)
    return _d(date) >= first
