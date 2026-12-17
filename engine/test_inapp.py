"""In-app links (Android WebView): offline checks. python test_inapp.py"""
import json, re, sys, tempfile
from pathlib import Path
import inapp, template

N, FAILS = [0], []


def check(name, cond):
    N[0] += 1
    print(("ok    " if cond else "FAIL  ") + name)
    if not cond:
        FAILS.append(name)


b = inapp.block()
check("block has no unfilled markers", "__SITE__" not in b and "__GUARD__" not in b and "{{" not in b)
check("active only in the app (fonts host) or with ?app=1",
      "location.hostname === 'fonts.googleapis.com'" in b and "app=1" in b and "if (!APP) return;" in b)
check("calendar opens in a layer, Back closes it", "openCalendar()" in b and "popstate" in b)
check("open-interest.html -> Open interest tab", "open-interest\\.html" in b and "tab-oi" in b)
check("data-out links still go out", "data-out" in b)
check("template has the slot", "{{INAPP}}" in template.TEMPLATE)
check("CME file buttons marked data-out", "data-out" in Path("cme_file_links.html").read_text())
check("owner login marked data-out", "data-out" in Path("visitor_counter.html").read_text())
with tempfile.TemporaryDirectory() as d:
    dash, cal = Path(d) / "dashboard.html", Path(d) / "economic-calendar.html"
    dash.write_text("<html><body>desk</body></html>")
    src = "<html><head><title>x</title></head><body><script>var a='</script>';</script></body></html>"
    cal.write_text(src)
    inapp.embed(dash, cal)
    inapp.embed(dash, cal)                         # twice: one copy only
    page = dash.read_text()
    check("embedded once", page.count(f'id="{inapp.SRC_ID}"') == 1)
    m = re.search(rf'<script type="application/json" id="{inapp.SRC_ID}">(.*?)</script>', page, re.S)
    check("embedded copy cannot close its script early, and round-trips",
          m is not None and json.loads(m.group(1)) == src)
    check("missing calendar is skipped", inapp.embed(dash, Path(d) / "none.html") is False)
print(f"\nIn-app links suite: {N[0] - len(FAILS)}/{N[0]} checks passed")
sys.exit(1 if FAILS else 0)
