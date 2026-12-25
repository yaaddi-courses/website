"""Check the site before pushing: SEO basics, links, images, structured data, CSP and the sitemap.

Run from the Website folder:   python tools/check_site.py
Exits with 1 when any check fails. Warnings do not fail the run.
"""
import json
import re
import struct
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urldefrag, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_help import CSP, SITE, stale  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
errors, warnings = [], []


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.title = ""
        self._in_title = False
        self.meta, self.links, self.refs, self.h1, self.jsonld = {}, [], [], 0, []
        self.imgs = []
        self.imgs_without_alt = []
        self.short_alts = []
        self.headings = []
        self._ld = False
        self.ids = set()
        self.faq_pairs = []
        self._in_summary = False
        self._in_details_p = False
        self._details_depth = 0
        self._cur_q = ""
        self._cur_a = ""

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if "id" in a:
            self.ids.add(a["id"])
        if tag == "title":
            self._in_title = True
        elif tag == "meta":
            key = a.get("name") or a.get("property") or a.get("http-equiv")
            if key:
                self.meta[key] = a.get("content", "")
        elif tag == "link":
            self.links.append(a)
            if a.get("href"):
                self.refs.append(a["href"])
        elif tag == "a" and a.get("href"):
            self.refs.append(a["href"])
        elif tag in ("img", "script") and a.get("src"):
            self.refs.append(a["src"])
            if tag == "img":
                self.imgs.append(a)
                if "alt" not in a:
                    self.imgs_without_alt.append(a["src"])
                elif a["alt"] and len(a["alt"]) < 25:
                    self.short_alts.append(a["src"])
        elif tag == "details":
            self._details_depth += 1
            self._cur_q = ""
            self._cur_a = ""
        elif tag == "summary" and self._details_depth:
            self._in_summary = True
        elif tag == "p" and self._details_depth:
            self._in_details_p = True
        elif tag == "h1":
            self.h1 += 1
        if tag in ("h1", "h2", "h3", "h4"):
            self.headings.append(int(tag[1]))
        if tag == "script" and a.get("type") == "application/ld+json":
            self._ld = True
            self.jsonld.append("")

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        elif tag == "script":
            self._ld = False
        elif tag == "summary":
            self._in_summary = False
        elif tag == "p":
            self._in_details_p = False
        elif tag == "details" and self._details_depth:
            self._details_depth -= 1
            q = re.sub(r"\s+", " ", self._cur_q).strip()
            a = re.sub(r"\s+", " ", self._cur_a).strip()
            if q or a:
                self.faq_pairs.append((q, a))

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        if self._ld:
            self.jsonld[-1] += data
        if self._in_summary:
            self._cur_q += data
        if self._in_details_p:
            self._cur_a += data


def fail(msg):
    errors.append(msg)


def warn(msg):
    warnings.append(msg)


def image_dims(path):
    """Return (width, height) for a PNG or WebP file, or None if unrecognized."""
    data = path.read_bytes()
    if path.suffix.lower() == ".png" and len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n":
        return struct.unpack(">II", data[16:24])
    if path.suffix.lower() == ".webp" and len(data) >= 30 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        chunk = data[12:16]
        if chunk == b"VP8 ":
            w, h = struct.unpack("<HH", data[26:30])
            return w & 0x3FFF, h & 0x3FFF
        if chunk == b"VP8L":
            bits = struct.unpack("<I", data[21:25])[0]
            return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
        if chunk == b"VP8X":
            w = int.from_bytes(data[24:27], "little") + 1
            h = int.from_bytes(data[27:30], "little") + 1
            return w, h
    return None


def image_issues(path, page):
    """Check every img tag has integer width/height and matching local PNG/WebP aspect ratio."""
    rel = path.relative_to(ROOT).as_posix()
    found = []
    for im in page.imgs:
        src = im.get("src", "")
        w_raw, h_raw = im.get("width", ""), im.get("height", "")
        if not w_raw.isdigit() or not h_raw.isdigit() or int(w_raw) <= 0 or int(h_raw) <= 0:
            found.append(f"{rel}: image {src} is missing valid width/height")
            continue
        if urlparse(src).scheme in ("http", "https", "data"):
            continue
        target = target_for(path, src)
        if not target.exists():
            continue
        actual = image_dims(target)
        if actual:
            aw, ah = actual
            if abs((int(w_raw) / int(h_raw)) - (aw / ah)) > 0.02:
                found.append(f"{rel}: image {src} aspect ratio {w_raw}x{h_raw} mismatches file {aw}x{ah}")
    return found


def description_truncated(desc):
    return desc.endswith("…") or desc.endswith("...")


def faq_mismatches(page):
    """Compare FAQPage JSON-LD Q&As against visible <details> Q&As on the page."""
    ld_faqs = []
    for raw in page.jsonld:
        try:
            data = json.loads(raw)
        except ValueError:
            continue
        nodes = data.get("@graph", [data]) if isinstance(data, dict) else []
        for node in nodes:
            if isinstance(node, dict) and node.get("@type") == "FAQPage":
                for ent in node.get("mainEntity", []):
                    q = re.sub(r"\s+", " ", ent.get("name", "")).strip()
                    a = re.sub(r"\s+", " ", ent.get("acceptedAnswer", {}).get("text", "")).strip()
                    ld_faqs.append((q, a))
    if not ld_faqs:
        return []
    if ld_faqs != page.faq_pairs:
        return [f"FAQPage JSON-LD ({len(ld_faqs)} items) does not match visible <details> FAQ ({len(page.faq_pairs)} items)"]
    return []


def target_for(page_path, ref):
    ref = unquote(urldefrag(ref)[0])
    if ref.startswith("/"):
        candidate = ROOT / ref.lstrip("/")
    else:
        candidate = (page_path.parent / ref).resolve()
    return candidate / "index.html" if candidate.is_dir() else candidate


def broken_refs(path, page, parsed):
    """Internal links, assets and anchors must exist (external and mailto links are skipped)."""
    rel = path.relative_to(ROOT).as_posix()
    found = []
    for ref in page.refs:
        scheme = urlparse(ref).scheme
        if scheme == "http":
            found.append(f"{rel}: insecure link {ref}")
        if scheme in ("http", "https", "mailto", "data") or not ref:
            continue
        base, _, frag = ref.partition("#")
        other = target_for(path, base) if base else path
        if base and not other.exists():
            found.append(f"{rel}: broken link {ref}")
        elif frag and other in parsed and frag not in parsed[other].ids:
            found.append(f"{rel}: link {ref} points to a missing anchor")
    return found


def main():
    for rel in stale():
        fail(f"{rel} is out of date with tools/help_content.py or build_help.py: run python tools/build_help.py")
    pages = sorted(p for p in ROOT.rglob("*.html") if "tools" not in p.parts and ".git" not in p.parts)
    titles, descs, canonicals = {}, {}, {}
    parsed = {}
    for path in pages:
        rel = path.relative_to(ROOT).as_posix()
        page = Page()
        page.feed(path.read_text(encoding="utf-8"))
        parsed[path] = page
        indexable = "noindex" not in page.meta.get("robots", "")
        if page.meta.get("Content-Security-Policy") != CSP:
            fail(f"{rel}: CSP differs from build_help.CSP")
        if page.h1 != 1:
            fail(f"{rel}: expected one h1, found {page.h1}")
        if page.imgs_without_alt:
            fail(f"{rel}: images without alt: {page.imgs_without_alt}")
        errors.extend(image_issues(path, page))
        if page.short_alts:
            warn(f"{rel}: very short alt text (describe the picture) on {page.short_alts}")
        for before, after in zip(page.headings, page.headings[1:]):
            if after > before + 1:
                warn(f"{rel}: heading level jumps from h{before} to h{after}")
                break
        for raw in page.jsonld:
            try:
                json.loads(raw)
            except ValueError as e:
                fail(f"{rel}: invalid JSON-LD ({e})")
        for msg in faq_mismatches(page):
            fail(f"{rel}: {msg}")
        if not indexable:
            continue
        title, desc = page.title.strip(), page.meta.get("description", "")
        if not title:
            fail(f"{rel}: missing title")
        elif len(title) > 60:
            warn(f"{rel}: title is {len(title)} characters (aim for 60 or fewer)")
        if not 50 <= len(desc) <= 165:
            warn(f"{rel}: description is {len(desc)} characters (aim for 50-165)")
        if description_truncated(desc):
            fail(f"{rel}: description appears truncated: {desc!r}")
        if title in titles:
            fail(f"{rel}: duplicate title with {titles[title]}")
        if desc in descs:
            fail(f"{rel}: duplicate description with {descs[desc]}")
        titles[title], descs[desc] = rel, rel
        canon = next((l["href"] for l in page.links if l.get("rel") == "canonical"), None)
        expected = SITE + "/" + ("" if rel == "index.html" else rel.removesuffix("index.html"))
        if canon != expected:
            fail(f"{rel}: canonical {canon!r} should be {expected!r}")
        if page.meta.get("og:url") != canon:
            fail(f"{rel}: og:url {page.meta.get('og:url')!r} should equal canonical {canon!r}")
        canonicals[canon] = rel
        for key in ("og:title", "og:description", "og:url", "og:image", "twitter:card", "twitter:title", "twitter:description", "twitter:image"):
            if key not in page.meta:
                fail(f"{rel}: missing {key}")

    for path, page in parsed.items():
        errors.extend(broken_refs(path, page, parsed))

    # The sitemap must list exactly the indexable pages.
    sitemap = (ROOT / "sitemap.xml").read_text(encoding="utf-8")
    listed = set(re.findall(r"<loc>([^<]+)</loc>", sitemap))
    missing, extra = set(canonicals) - listed, listed - set(canonicals)
    if missing:
        fail(f"sitemap.xml is missing {sorted(missing)}")
    if extra:
        fail(f"sitemap.xml lists unknown pages {sorted(extra)}")

    llms = (ROOT / "llms.txt").read_text(encoding="utf-8")
    for url in canonicals:
        if url not in (SITE + "/", SITE + "/help/") and url not in llms:
            fail(f"llms.txt does not list {url}")

    robots = (ROOT / "robots.txt").read_text(encoding="utf-8")
    if "Sitemap: " + SITE + "/sitemap.xml" not in robots:
        fail("robots.txt does not point to the sitemap")

    ga = re.search(r"var GA_ID = '([^']*)'", (ROOT / "assets" / "analytics.js").read_text(encoding="utf-8"))
    if not ga:
        fail("analytics.js: GA_ID line not found")
    elif ga.group(1) and not re.fullmatch(r"G-[A-Z0-9]{6,}", ga.group(1)):
        fail(f"analytics.js: GA_ID {ga.group(1)!r} is not a GA4 Measurement ID")
    else:
        print("analytics:", "ON " + ga.group(1) if ga.group(1) else "OFF (no Measurement ID set yet)")

    for w in warnings:
        print("warning:", w)
    for e in errors:
        print("ERROR:", e)
    print(f"{len(pages)} pages checked, {len(errors)} errors, {len(warnings)} warnings")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
