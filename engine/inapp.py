"""Keep the Android app on the desk (owner, Dec 2026).

The app (com.hbt.fxstrength) shows dashboard.html in a WebView loaded with
loadDataWithBaseURL("https://fonts.googleapis.com/", ...) and sets no WebViewClient, so
ANY tap on a link to another page is handed to the phone's browser. Same-page "#..." links
are fine. This module's JS, built into the dashboard (template.py {{INAPP}}), runs only in
the app (location.hostname is the fonts host there) and:

  * Economic calendar   -> opens in a full-screen layer inside the app (an iframe whose
                           srcdoc is the calendar page: the copy embedded at site assembly,
                           else fetched live from the site; links inside it stay inert)
  * open-interest.html  -> switches to the Open interest tab
  * links marked data-out (CME file downloads, the owner's GoatCounter login) -> still go
                           out: a download or a sign-in has to happen in the browser
  * any other outside link (e.g. Myfxbook's own pages) -> not opened; a short note says so

In a normal browser (github.io) nothing changes. Add ?app=1 to the URL to try the app
behaviour in a browser.

    python inapp.py embed _site/dashboard.html engine/economic-calendar.html
"""
import json
import sys
from pathlib import Path

SITE = "https://haroontahir73.github.io/fxstrength-app/"
SRC_ID = "ecal-src"

# The guard injected into the calendar frame: its links (e.g. Forex Factory) do nothing.
_FRAME_GUARD = ("<base target=\"_self\"><script>document.addEventListener('click',function(e){"
                "var a=e.target.closest&&e.target.closest('a[href]');"
                "if(a&&a.getAttribute('href').charAt(0)!=='#'){e.preventDefault();}},true);"
                "<\\/script>")

HTML = r"""
<div id="ecal-ov" hidden>
  <div class="ecal-bar"><button type="button" id="ecal-close">&larr; Back to the desk</button>
    <span>Economic calendar</span></div>
  <iframe id="ecal-if" title="Economic calendar"></iframe>
</div>
<div id="inapp-note" role="status" hidden></div>
<style>
#ecal-ov{position:fixed;inset:0;z-index:2147483000;background:var(--bg,#0f1116);display:flex;flex-direction:column}
#ecal-ov[hidden]{display:none}
#ecal-ov .ecal-bar{display:flex;align-items:center;gap:12px;padding:8px 10px;border-bottom:1px solid var(--line,#2a2f3a);font:600 14px/1.2 system-ui,sans-serif;color:var(--ink,#e8e8ea)}
#ecal-ov .ecal-bar button{font:600 14px system-ui,sans-serif;color:#fff;background:var(--accent,#5457d6);border:0;border-radius:8px;padding:9px 12px}
#ecal-if{flex:1;width:100%;border:0;background:#fff}
#inapp-note{position:fixed;left:50%;bottom:22px;transform:translateX(-50%);z-index:2147483001;max-width:88vw;padding:10px 14px;border-radius:10px;background:rgba(20,22,30,.94);color:#fff;font:13.5px/1.4 system-ui,sans-serif;box-shadow:0 4px 18px rgba(0,0,0,.35);text-align:center}
</style>
<script>
(function () {
  var APP = location.hostname === 'fonts.googleapis.com' || /[?&]app=1(&|$)/.test(location.search);
  if (!APP) return;
  var SITE = '__SITE__', GUARD = '__GUARD__';
  var ov = document.getElementById('ecal-ov'), ifr = document.getElementById('ecal-if');
  var note = document.getElementById('inapp-note'), noteT;
  function say(msg) {
    note.textContent = msg; note.hidden = false;
    clearTimeout(noteT); noteT = setTimeout(function () { note.hidden = true; }, 3200);
  }
  function calendarHtml(done) {
    var el = document.getElementById('__SRC_ID__');
    if (el) { try { return done(JSON.parse(el.textContent)); } catch (e) {} }
    fetch(SITE + 'economic-calendar.html', {cache: 'no-store'})
      .then(function (r) { if (!r.ok) throw 0; return r.text(); })
      .then(done, function () { done(null); });
  }
  function openCalendar() {
    ov.hidden = false;
    document.documentElement.style.overflow = 'hidden';
    try { history.pushState({ecal: 1}, ''); } catch (e) {}
    calendarHtml(function (h) {
      ifr.srcdoc = h ? (/<head[^>]*>/i.test(h) ? h.replace(/<head([^>]*)>/i, '<head$1>' + GUARD) : GUARD + h)
        : '<p style="font:15px system-ui,sans-serif;padding:20px">The calendar could not be loaded. ' +
          'Check the connection and try again.</p>';
    });
  }
  function closeCalendar(fromBack) {
    if (ov.hidden) return;
    ov.hidden = true;
    document.documentElement.style.overflow = '';
    if (!fromBack) { try { history.back(); } catch (e) {} }
  }
  document.getElementById('ecal-close').addEventListener('click', function () { closeCalendar(false); });
  window.addEventListener('popstate', function () { closeCalendar(true); });   // phone Back button
  function openOiTab() {
    var t = document.getElementById('tab-oi');
    if (!t) return false;
    t.checked = true;
    var n = document.querySelector('nav.tabs');
    (n || t).scrollIntoView({block: 'start'});
    return true;
  }
  document.addEventListener('click', function (e) {
    var a = e.target.closest && e.target.closest('a[href]');
    if (!a) return;
    var h = a.getAttribute('href') || '';
    if (h.charAt(0) === '#' || /^javascript:/i.test(h)) return;
    if (a.hasAttribute('data-out') || a.closest('[data-out]')) return;   // downloads, sign-in
    if (/economic-calendar\.html/i.test(h)) { e.preventDefault(); openCalendar(); return; }
    if (/open-interest\.html/i.test(h) && openOiTab()) { e.preventDefault(); return; }
    e.preventDefault();
    var host = '';
    try { host = new URL(h, SITE).hostname.replace(/^www\./, ''); } catch (x) {}
    say((host ? host + ' is' : 'That is') + ' an outside website, so it was not opened \u2014 you stay in the app.');
  }, true);
})();
</script>
"""


def block():
    """The in-app markup + script for template.py's {{INAPP}} slot."""
    return (HTML.replace("__SITE__", SITE).replace("__GUARD__", _FRAME_GUARD.replace("'", "\\'"))
            .replace("__SRC_ID__", SRC_ID))


def embed(dashboard, calendar):
    """Append the calendar page to the assembled dashboard as inert JSON, so the app can
    open it offline. Safe to run twice (replaces an earlier copy)."""
    d, c = Path(dashboard), Path(calendar)
    if not d.exists() or not c.exists():
        print(f"  in-app calendar: skipped ({'no ' + c.name if not c.exists() else 'no ' + d.name})")
        return False
    page = d.read_text(encoding="utf-8")
    start = page.find(f'<script type="application/json" id="{SRC_ID}">')
    if start != -1:
        end = page.find("</script>", start)
        page = page[:start] + page[end + len("</script>"):]
    data = json.dumps(c.read_text(encoding="utf-8")).replace("</", "<\\/")
    page += f'\n<script type="application/json" id="{SRC_ID}">{data}</script>\n'
    d.write_text(page, encoding="utf-8")
    print(f"  in-app calendar: embedded {c.name} ({len(data) // 1024} KB) in {d.name}")
    return True


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "embed":
        embed(sys.argv[2], sys.argv[3])
    else:
        print(__doc__)
        sys.exit(2)
