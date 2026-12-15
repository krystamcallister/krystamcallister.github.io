#!/usr/bin/env python3
"""Build the /blog pages of krystamcallister.github.io from the HeyCatch API.

Runs on GitHub Actions every few minutes (.github/workflows/blog.yml) and rewrites:
  blog/index.html, blog/<slug>/index.html, the Blog link in every page's nav, and the
  blog part of sitemap.xml. Standard library only. Network or API errors never fail the run:
  401/403 render the empty state, anything else leaves the current pages untouched.
"""
import html, json, os, re, shutil, sys, time, urllib.error, urllib.parse, urllib.request
from html.parser import HTMLParser

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE = "https://krystamcallister.github.io"
API = os.environ.get("HEYCATCH_API_BASE", "https://api.heycatch.ai/v1").rstrip("/")
KEY = os.environ.get("HEYCATCH_API_KEY", "")
MARK = "heycatch-blog"          # meta generator marker on every page this script writes
PER_PAGE = 20                   # articles per /blog?page=N page
RTL = {"ar", "he", "fa", "ur", "yi", "ps", "sd", "ug", "dv"}


class Unauthorized(Exception):
    pass


class Unavailable(Exception):
    pass


def api_get(path, params):
    q = dict(params, key=KEY)
    url = f"{API}{path}?{urllib.parse.urlencode(q)}"
    for attempt in (1, 2):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"Accept": "application/json"}), timeout=30) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise Unauthorized(str(e.code))
            if e.code == 404:
                return None
            if e.code == 429 and attempt == 1:
                try:
                    wait = min(int(e.headers.get("Retry-After", "5")), 60)
                except ValueError:
                    wait = 5
                time.sleep(wait)
                continue
            raise Unavailable(f"HTTP {e.code}")
        except (urllib.error.URLError, TimeoutError, ValueError) as e:
            raise Unavailable(str(e))
    raise Unavailable("retry failed")


def fetch_all():
    arts, offset, total = [], 0, None
    while True:
        data = api_get("/articles", {"limit": 50, "offset": offset})
        if not isinstance(data, dict):
            break
        batch = data.get("articles") or []
        total = int(data.get("total") or 0)
        arts.extend(batch)
        offset += 50
        if not batch or offset >= total:
            break
    return arts, (total if total is not None else len(arts))


# ---------- sanitizer (allowlist, like DOMPurify) ----------
ALLOWED = {"p", "br", "hr", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "strong", "b", "em", "i", "u", "s",
           "blockquote", "code", "pre", "a", "table", "thead", "tbody", "tfoot", "tr", "th", "td", "caption",
           "dl", "dt", "dd", "sup", "sub", "small", "mark", "abbr", "span", "div", "section", "details", "summary",
           "figure", "figcaption", "del", "ins", "kbd", "q", "cite", "time"}
VOID = {"br", "hr"}
DROP_CONTENT = {"script", "style", "iframe", "object", "embed", "noscript", "template", "svg", "math",
                "form", "input", "button", "select", "textarea", "img", "video", "audio", "picture", "source",
                "link", "meta", "head", "title"}
ATTRS = {"a": {"href", "title"}, "abbr": {"title"}, "th": {"colspan", "rowspan", "scope"},
         "td": {"colspan", "rowspan"}, "time": {"datetime"}, "ol": {"start"}, "details": {"open"}}
ID_TAGS = {"h2", "h3", "h4", "h5", "h6"}


def safe_url(u):
    u = (u or "").strip()
    low = re.sub(r"[\s\x00-\x1f]", "", u).lower()
    if low.startswith(("http://", "https://", "mailto:", "#", "/")) or not re.match(r"^[a-z][a-z0-9+.-]*:", low):
        return u
    return None


class Sanitizer(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.drop, self.open = [], 0, []

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in DROP_CONTENT:
            if tag not in VOID and tag not in ("img", "input", "source", "link", "meta", "embed"):
                self.drop += 1
            return
        if self.drop or tag not in ALLOWED:
            return
        keep = []
        for k, v in attrs:
            k = k.lower()
            if v is None:
                v = ""
            if k == "id" and tag in ID_TAGS and re.match(r"^[A-Za-z0-9_\-:.]{1,100}$", v):
                keep.append((k, v))
            elif k in ATTRS.get(tag, ()):
                if k == "href":
                    v = safe_url(v)
                    if v is None:
                        continue
                keep.append((k, v))
        if tag == "a" and any(k == "href" and v.startswith(("http://", "https://")) and SITE not in v for k, v in keep):
            keep.append(("rel", "noopener nofollow"))
        a = "".join(f' {k}="{html.escape(v, quote=True)}"' for k, v in keep)
        self.out.append(f"<{tag}{a}>")
        if tag not in VOID:
            self.open.append(tag)

    def handle_startendtag(self, tag, attrs):
        tag = tag.lower()
        if tag in VOID and not self.drop:
            self.out.append(f"<{tag}>")
        elif tag in ALLOWED and tag not in VOID:
            self.handle_starttag(tag, attrs)
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in DROP_CONTENT:
            if tag not in VOID and self.drop:
                self.drop -= 1
            return
        if self.drop or tag not in ALLOWED or tag in VOID or tag not in self.open:
            return
        while self.open:
            t = self.open.pop()
            self.out.append(f"</{t}>")
            if t == tag:
                break

    def handle_data(self, data):
        if not self.drop:
            self.out.append(html.escape(data, quote=False))

    def result(self):
        self.close()
        while self.open:
            self.out.append(f"</{self.open.pop()}>")
        return "".join(self.out)


def sanitize(src):
    s = Sanitizer()
    s.feed(src or "")
    return s.result()


# ---------- table of contents ----------
H2_RE = re.compile(r'<h2 id="([^"]+)">(.*?)</h2>', re.S)


def strip_tags(s):
    return html.unescape(re.sub(r"<[^>]+>", "", s)).strip()


def is_faq(text):
    return bool(re.search(r"\b(faq|frequently asked|questions)\b", text, re.I))


def is_takeaways(text):
    return bool(re.search(r"key takeaways?", text, re.I))


def add_toc(body):
    items = [(i, strip_tags(t)) for i, t in H2_RE.findall(body)]
    items = [(i, t) for i, t in items if t and not is_faq(t) and not is_takeaways(t)]
    if len(items) < 2:
        return body
    toc = ('<nav class="toc" aria-label="In this article"><strong>In this article</strong><ol>'
           + "".join(f'<li><a href="#{html.escape(i, quote=True)}">{html.escape(t)}</a></li>' for i, t in items)
           + "</ol></nav>")
    # place right after the Key takeaways list, if there is one
    m = re.search(r"<h[2-4][^>]*>[^<]*(?:<[^>]+>[^<]*)*?key takeaways?.*?</h[2-4]>", body, re.I | re.S)
    if m:
        lst = re.search(r"</(ul|ol)>", body[m.end():])
        if lst:
            at = m.end() + lst.end()
            return body[:at] + toc + body[at:]
    first = re.search(r"<h2[ >]", body)
    at = first.start() if first else 0
    return body[:at] + toc + body[at:]


# ---------- page shell (same look as the rest of the site) ----------
FONTS = ('<link rel="preconnect" href="https://fonts.googleapis.com">\n'
         '<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>\n'
         '<link href="https://fonts.googleapis.com/css2?family=Kaushan+Script&family=Rye&family=Nunito:wght@600;800;900&display=swap" rel="stylesheet">\n'
         '<link rel="stylesheet" href="/css/site.css">')


def nav(blog_on=True):
    hid = "" if blog_on else " hidden"
    return ('<nav class="topnav" aria-label="Main"><a href="/#games">Games</a><a href="/about/">About</a>'
            f'<a href="/blog/" data-blog-link aria-current="page"{hid}>Blog</a><a href="/faq/">FAQ</a><a href="/press/">Press</a></nav>')


def shell(title, desc, canonical, body, head_extra="", og_type="website", blog_on=True):
    e = lambda s: html.escape(s or "", quote=True)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="generator" content="{MARK}">
<title>{e(title)}</title>
<meta name="description" content="{e(desc)}">
<link rel="canonical" href="{e(canonical)}">
<meta property="og:type" content="{og_type}">
<meta property="og:url" content="{e(canonical)}">
<meta property="og:title" content="{e(title)}">
<meta property="og:description" content="{e(desc)}">
<meta property="og:image" content="{SITE}/img/banner.jpg">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:site" content="@krystamgames">
{FONTS}
{head_extra}</head>
<body>
<div class="brandbar"><a href="/" aria-label="Krysta McAllister Games home"><span class="name">Krysta McAllister</span><span class="ribbon">GAMES</span></a>
  <div class="stars">&#10022; &#9829; &#10022;</div></div>
{nav(blog_on)}
{body}
<footer><a class="home" href="/">&#9829; See all my games</a></footer>
</body>
</html>
"""


def nice_date(iso):
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", iso or "")
    if not m:
        return ""
    months = "January February March April May June July August September October November December".split()
    y, mo, d = m.groups()
    return f"{months[int(mo) - 1]} {int(d)}, {y}"


def meta_line(a):
    date = a.get("published_at") or a.get("published") or ""
    bits = []
    if nice_date(date):
        bits.append(f'<time datetime="{html.escape(date[:10])}">{nice_date(date)}</time>')
    rt = a.get("read_time")
    if rt:
        rt = str(rt)
        bits.append(html.escape(rt if re.search(r"[a-z]", rt, re.I) else f"{rt} min read"))
    return " &middot; ".join(bits)


def index_page(arts, empty_reason=""):
    if arts:
        rows = "\n".join(
            f'  <article class="card item post" data-n="{n}"><div><h2 class="post-title"><a href="/blog/{urllib.parse.quote(a["slug"])}/">'
            f'{apply_fixes(a["slug"], html.escape(a.get("title") or a["slug"]))}</a></h2><p class="dateline">{meta_line(a)}</p></div></article>'
            for n, a in enumerate(arts))
        pages = (len(arts) + PER_PAGE - 1) // PER_PAGE
        pager = ""
        if pages > 1:
            pager = f"""  <nav class="pager" aria-label="Blog pages" data-pages="{pages}">""" + "".join(
                f'<a href="/blog/?page={p}">{p}</a>' for p in range(1, pages + 1)) + "</nav>\n"
            pager += f"""  <script>
  (function(){{var per={PER_PAGE},p=parseInt(new URLSearchParams(location.search).get('page')||'1',10)||1;
  var posts=document.querySelectorAll('.post');var max=Math.ceil(posts.length/per);if(p<1||p>max)p=1;
  posts.forEach(function(el){{var n=+el.dataset.n;el.hidden=!(n>=(p-1)*per&&n<p*per);}});
  document.querySelectorAll('.pager a').forEach(function(a,i){{if(i+1===p)a.setAttribute('aria-current','page');}});}})();
  </script>\n"""
        listing = rows + "\n" + pager
    else:
        listing = '  <div class="card text"><p>No posts yet. New stories from the studio are on the way, so check back soon!</p></div>\n'
    body = f"""<main class="wrap list blog">
  <h1 class="pagehead">From the studio</h1>
  <p>Notes about cozy games, how I make them, and what's coming next.</p>
{listing}</main>"""
    return shell("Blog: notes from Krysta McAllister Games",
                 "Notes from Krysta McAllister Games about cozy puzzle games, how each one gets made, and what new games and holiday events are coming next.",
                 f"{SITE}/blog/", body, blog_on=bool(arts))


FIXES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "blog_fixes.json")


def apply_fixes(slug, text):
    """Krysta's corrections to a HeyCatch article (tools/blog_fixes.json: slug -> [[old, new], ...]).
    Applied to the page text on every rebuild so they survive. A fix whose old text is gone is skipped."""
    try:
        allfix = json.load(open(FIXES_FILE, encoding="utf-8"))
        pairs = allfix.get(slug, []) + allfix.get("*", [])   # "*" = corrections for every post
    except (OSError, ValueError):
        return text
    for old, new in pairs:
        text = text.replace(old, new)
    return text


def post_page(a):
    slug = a["slug"]
    canonical = f"{SITE}/blog/{urllib.parse.quote(slug)}/"
    content = add_toc(sanitize(a.get("content_html") or ""))
    lang = (a.get("language") or "en").split("-")[0].lower()
    attrs = ""
    if lang and lang != "en":
        attrs += f' lang="{html.escape(a.get("language"), quote=True)}"'
    if lang in RTL:
        attrs += ' dir="rtl"'
    head = ""
    ld = a.get("jsonLd")
    if isinstance(ld, dict) and ld:
        head = '<script type="application/ld+json">' + json.dumps(ld, ensure_ascii=False).replace("<", "\\u003c") + "</script>\n"
    body = f"""<main class="wrap">
  <article class="card press blogpost"{attrs}>
    <h1>{html.escape(a.get("title") or slug)}</h1>
    <p class="dateline">{meta_line(a)}</p>
    <div class="post-body">
{content}
    </div>
    <aside class="card honest-note">
      <h2>About our games, honestly</h2>
      <p>Krysta McAllister's games are free to play and are paid for by ads and optional in-app purchases. Most ads are short videos you choose to watch for a reward, with an occasional ad between levels. Every game offers a one-time Remove Ads purchase that turns off the ads between levels for good. You never have to pay to keep playing.</p>
    </aside>
  </article>
  <p class="back"><a href="/blog/">&larr; All posts</a></p>
</main>"""
    t0 = a.get("title") or slug
    full = f"{t0} - Krysta McAllister Games" if len(t0) + 26 <= 60 else t0
    return apply_fixes(slug, shell(full, a.get("meta_description") or "",
                 canonical, body, head_extra=head, og_type="article"))


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    old = open(path, encoding="utf-8").read() if os.path.exists(path) else None
    if old != text:
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)


def toggle_nav(on):
    """Show or hide the Blog link (data-blog-link) in every hand-written page."""
    for dirpath, _, files in os.walk(ROOT):
        if "/.git" in dirpath or "/tools" in dirpath:
            continue
        for fn in files:
            if not fn.endswith(".html"):
                continue
            p = os.path.join(dirpath, fn)
            s = open(p, encoding="utf-8").read()
            if "data-blog-link" not in s:
                continue
            n = re.sub(r"(<a [^>]*data-blog-link[^>]*?)( hidden)?>",
                       lambda m: m.group(1) + ("" if on else " hidden") + ">", s)
            write(p, n)


def update_sitemap(arts):
    p = os.path.join(ROOT, "sitemap.xml")
    s = open(p, encoding="utf-8").read()
    s = re.sub(r"\s*<!-- blog:start -->.*?<!-- blog:end -->", "", s, flags=re.S)
    lines = []
    if arts:
        newest = max((a.get("updated") or a.get("updated_at") or a.get("published_at") or "")[:10] for a in arts)
        lines.append(f"  <url><loc>{SITE}/blog/</loc>" + (f"<lastmod>{newest}</lastmod>" if newest else "") + "<priority>0.7</priority></url>")
        for a in arts:
            lm = (a.get("updated") or a.get("updated_at") or a.get("published_at") or "")[:10]
            lines.append(f"  <url><loc>{SITE}/blog/{html.escape(urllib.parse.quote(a['slug']))}/</loc>"
                         + (f"<lastmod>{lm}</lastmod>" if lm else "") + "<priority>0.6</priority></url>")
    block = "\n  <!-- blog:start -->\n" + "\n".join(lines) + ("\n" if lines else "") + "  <!-- blog:end -->\n"
    s = s.replace("</urlset>", block.lstrip("\n") + "</urlset>") if "</urlset>" in s else s
    s = re.sub(r"\n{3,}", "\n\n", s)
    write(p, s)


def remove_stale(keep):
    bdir = os.path.join(ROOT, "blog")
    if not os.path.isdir(bdir):
        return
    for name in os.listdir(bdir):
        d = os.path.join(bdir, name)
        f = os.path.join(d, "index.html")
        if os.path.isdir(d) and name not in keep and os.path.exists(f) and MARK in open(f, encoding="utf-8").read():
            shutil.rmtree(d)


def main(articles_json=None):
    if articles_json:                       # local testing: python3 blog_build.py sample.json
        data = json.load(open(articles_json, encoding="utf-8"))
        full = data["articles"]
    else:
        if not KEY:
            print("HEYCATCH_API_KEY missing: copy the prompt again from HeyCatch > Settings > Integrations > AI builder.")
            return 0
        try:
            listed, total = fetch_all()
            full = []
            for a in listed:
                one = api_get(f"/articles/{urllib.parse.quote(str(a.get('slug') or a.get('id')), safe='')}", {})
                if isinstance(one, dict):
                    one = one.get("article", one)
                    if one.get("slug"):
                        full.append(one)
        except Unauthorized as e:
            print(f"HeyCatch key refused ({e}): showing the empty blog.")
            full = []
        except Unavailable as e:
            print(f"HeyCatch not reachable ({e}): leaving the blog pages as they are.")
            return 0
    full = [a for a in full if a.get("slug") and a.get("published", True) is not False]
    full.sort(key=lambda a: a.get("published_at") or "", reverse=True)
    write(os.path.join(ROOT, "blog", "index.html"), index_page(full))
    for a in full:
        write(os.path.join(ROOT, "blog", urllib.parse.quote(a["slug"], safe=""), "index.html"), post_page(a))
    remove_stale({urllib.parse.quote(a["slug"], safe="") for a in full})
    toggle_nav(bool(full))
    update_sitemap(full)
    print(f"Blog built: {len(full)} article(s).")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else None))
