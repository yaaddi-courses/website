"""Tests for the website review tools.

Run from the Website folder:   python -m unittest discover -s tools -p "test_*.py"
"""
import json
import shutil
import subprocess  # nosec B404  # test harness runs node
import sys
import tempfile
import unittest
from email.message import Message
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_links_live as links  # noqa: E402
import check_site as site  # noqa: E402
import help_content  # noqa: E402
import scan_claims as claims  # noqa: E402


class LinkTests(unittest.TestCase):
    def test_trailing_slash_and_www_are_not_a_move(self):
        self.assertEqual(links.classify("https://example.com/a", "https://www.example.com/a/", 200), "ok")

    def test_different_path_is_a_move(self):
        self.assertEqual(links.classify("https://example.com/a", "https://example.com/login", 200), "moved")

    def test_different_host_is_a_move(self):
        self.assertEqual(links.classify("http://a.com/x", "https://b.com/x", 200), "moved")

    def test_error_status_is_broken(self):
        self.assertEqual(links.classify("https://example.com/a", "https://example.com/a", 404), "broken")
        self.assertEqual(links.classify("https://example.com/a", "https://example.com/a", 0), "broken")

    def test_bot_blocking_is_unverified_not_broken(self):
        self.assertEqual(links.classify("https://linkedin.com/in/x", "https://linkedin.com/in/x", 999), "unverified")

    def test_title_extraction(self):
        self.assertEqual(links.title_of(b"<html><title> Hello \n World </title>"), "Hello World")

    def test_icon_only_link_uses_aria_label(self):
        parser = links.Links()
        parser.feed('<a href="https://apps.apple.com/app/id6839473485" aria-label="Download Yaaddi on the App Store"><img src="a.png" alt=""></a>')
        self.assertEqual(parser.found, [("https://apps.apple.com/app/id6839473485", "Download Yaaddi on the App Store")])


class ClaimTests(unittest.TestCase):
    def kinds(self, markup):
        return {k for ks, _ in claims.scan_text(markup) for k in ks}

    def test_flags_absolutes_and_numbers(self):
        got = self.kinds("<p>Yaaddi always works and has twenty question types.</p>")
        self.assertIn("absolute", got)
        self.assertIn("number", got)

    def test_ignores_scripts_and_styles(self):
        self.assertEqual(self.kinds("<script>var always = 1;</script><style>.best{}</style>"), set())

    def test_plain_sentence_is_not_flagged(self):
        self.assertEqual(self.kinds("<p>Open the Settings tab and tap Appearance.</p>"), set())


class RedirectTests(unittest.TestCase):
    def test_lowercase_location_header_is_followed(self):
        headers = Message()
        headers["location"] = "https://example.com/login"
        moved = HTTPError("https://example.com/a", 302, "Found", headers, None)
        gone = HTTPError("https://example.com/login", 404, "Not Found", Message(), None)
        with mock.patch.object(links.OPENER, "open", side_effect=[moved, gone]):
            got = links.follow("https://example.com/a")
        self.assertEqual((got["final"], got["status"]), ("https://example.com/login", 404))


class AnchorTests(unittest.TestCase):
    def test_missing_same_page_anchor_is_reported(self):
        page = site.Page()
        page.feed('<main id="main"><a href="#main">ok</a><a href="#nowhere">bad</a></main>')
        path = site.ROOT / "index.html"
        self.assertEqual(site.broken_refs(path, page, {path: page}),
                         ["index.html: link #nowhere points to a missing anchor"])

    def test_missing_img_dimensions_and_truncated_description_are_reported(self):
        page = site.Page()
        page.feed('<img src="assets/img/logo-96.webp" alt="Yaaddi logo">')
        self.assertTrue(site.image_issues(site.ROOT / "index.html", page))
        self.assertTrue(site.description_truncated("Too long description…"))
        self.assertTrue(site.description_truncated("Too long description..."))
        self.assertFalse(site.description_truncated("Complete sentence."))


# A tiny fake browser: enough of the DOM for assets/analytics.js.
BROWSER = r'''
const fs = require('fs');
const opts = JSON.parse(process.argv[3]);
const store = opts.stored ? {'yaaddi-analytics-consent': opts.stored} : {};
let focused = null;
function node(tag) {
  const n = {tag, children: [], handlers: {}, hidden: true, parentNode: null,
    setAttribute() {}, focus() { focused = n.textContent || n.tag; },
    appendChild(c) { c.parentNode = n; n.children.push(c); return c; },
    removeChild(c) { n.children = n.children.filter(x => x !== c); },
    addEventListener(e, f) { n.handlers[e] = f; }};
  return n;
}
const head = node('head'), body = node('body'), settings = node('button'), status = node('strong');
const docListeners = {};
const doc = {readyState: 'complete', head, body, cookie: '', currentScript: null,
  createElement: node, createTextNode: node, addEventListener: (e, f) => { docListeners[e] = f; },
  querySelectorAll: q => q === '[data-consent-settings]' ? [settings] : (q === '[data-consent-status]' ? [status] : [])};
global.document = doc;
const storage = opts.throwStorage
  ? {getItem() { throw new Error('blocked'); }, setItem() { throw new Error('blocked'); }}
  : {getItem: k => store[k] || null, setItem: (k, v) => { store[k] = v; }};
global.window = {localStorage: storage};
global.location = {hostname: 'yaaddi.com'};
Object.defineProperty(global, 'navigator', {value: {globalPrivacyControl: !!opts.gpc}});
(0, eval)(fs.readFileSync(process.argv[2], 'utf8'));
const button = label => body.children[0].children[1].children.find(b => b.textContent === label);
const out = {loaded: head.children.length, settingsShown: !settings.hidden, status: status.textContent};
if (opts.acceptThenClickTextNode) {
  button('Accept').handlers.click();
  out.statusAfterAccept = status.textContent;
  const link = {getAttribute: k => k === 'href' ? 'https://apps.apple.com/app/id6839473485' : 'hero'};
  const textNode = {nodeType: 3, parentElement: {nodeType: 1, closest: () => link}};
  docListeners.click({target: textNode});
  out.events = window.dataLayer.map(a => Array.from(a)).filter(a => a[0] === 'event');
}
if (opts.reopen) {
  settings.handlers.click({preventDefault() {}});
  out.focused = focused;
  button('Decline').handlers.click();
  const off = () => Object.keys(window).filter(k => k.startsWith('ga-disable-')).map(k => window[k]);
  out.afterDecline = off();
  settings.handlers.click({preventDefault() {}});
  button('Accept').handlers.click();
  out.afterAccept = off();
}
process.stdout.write(JSON.stringify(out));
'''


@unittest.skipUnless(shutil.which("node"), "needs node")
class AnalyticsTests(unittest.TestCase):
    def run_script(self, **opts):
        with tempfile.TemporaryDirectory() as tmp:
            harness = Path(tmp) / "browser.js"
            harness.write_text(BROWSER, encoding="utf-8")
            script = site.ROOT / "assets" / "analytics.js"
            run = subprocess.run(["node", str(harness), str(script), json.dumps(opts)],  # nosec B603 B607  # test harness, fixed arguments
                                 capture_output=True, text=True, check=True)
        return json.loads(run.stdout)

    def test_stored_accept_loads_analytics(self):
        self.assertEqual(self.run_script(stored="granted")["loaded"], 1)

    def test_privacy_signal_beats_a_stored_accept(self):
        got = self.run_script(stored="granted", gpc=True)
        self.assertEqual((got["loaded"], got["settingsShown"]), (0, False))

    def test_withdrawing_disables_and_reopened_banner_takes_focus(self):
        got = self.run_script(stored="granted", reopen=True)
        self.assertEqual(got["focused"], "Decline")
        self.assertEqual((got["afterDecline"], got["afterAccept"]), ([True], [False]))

    def test_private_mode_accept_and_text_node_click_tracking(self):
        got = self.run_script(throwStorage=True, acceptThenClickTextNode=True)
        self.assertEqual(got["statusAfterAccept"], "accepted")
        self.assertEqual(got["events"], [["event", "app_store_click", {"link_location": "hero"}]])


@unittest.skipUnless(shutil.which("node"), "needs node")
class SmartLinkTests(unittest.TestCase):
    """yaaddi.com/get/ sends each phone to its own store and leaves everyone else on the page."""

    def test_redirects_by_device(self):
        play = "https://play.google.com/store/apps/details?id=com.yaaddi.app"
        apple = "https://apps.apple.com/app/id6839473485"
        cases = [
            ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)", 5, apple),
            ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)", 5, apple),  # iPadOS
            ("Mozilla/5.0 (Linux; Android 15; Pixel 9)", 5, play),
            ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)", 0, None),
            ("Mozilla/5.0 (Windows NT 10.0; Win64; x64)", 0, None),
        ]
        harness = (
            "const [ua, touch] = JSON.parse(process.argv[2]); let to = null;"
            "const location = { replace: (u) => { to = u; } };"
            "new Function('navigator', 'location', require('fs').readFileSync(process.argv[1], 'utf8'))"
            "({ userAgent: ua, maxTouchPoints: touch }, location); console.log(JSON.stringify(to));"
        )
        script = str(site.ROOT / "assets" / "get.js")
        for ua, touch, expected in cases:
            run = subprocess.run(["node", "-e", harness, script, json.dumps([ua, touch])],  # nosec B603 B607  # test harness, fixed arguments
                                 capture_output=True, text=True, check=True)
            self.assertEqual(json.loads(run.stdout), expected, ua)


class HelpTextTests(unittest.TestCase):
    def test_empty_library_button_matches_the_app(self):
        locale = site.ROOT.parent / "app" / "src" / "i18n" / "locales" / "en" / "learnMap.json"
        if not locale.exists():
            self.skipTest("app sources not next to the site")
        label = json.loads(locale.read_text(encoding="utf-8"))["browseCourseLibrary"]
        article = help_content.BY_SLUG["install-a-course"]
        self.assertIn(f"<strong>{label}</strong>", article["steps"][0][0])


if __name__ == "__main__":
    unittest.main()
