#!/usr/bin/env python3
"""Site-wide SEO upkeep for krystamcallister.github.io (safe to run again and again).

  python3 tools/seo_pass.py pages     # canonical, OG/Twitter, Organization JSON-LD, meta CSP + referrer,
                                      # <img> width/height, WebP copies + <picture>, image-set() backgrounds
  python3 tools/seo_pass.py sitemap   # page lastmod = the file's last git commit date (honest dates)
"""
import html, json, os, re, subprocess, sys
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE = "https://krystamcallister.github.io"
SKIP_DIRS = {".git", "tools", ".github", "rob/privacy"}   # rob/privacy is the Google sign-in policy page: leave as is
ORG = {
    "@context": "https://schema.org",
    "@type": "Organization",
    "@id": SITE + "/#org",
    "name": "Krysta McAllister Games",
    "url": SITE + "/",
    "logo": SITE + "/img/logo-square.jpg",
    "founder": {"@type": "Person", "name": "Krysta McAllister", "url": SITE + "/about/"},
    "email": "monkey.stapled.to.the.parrot@gmail.com",
    "sameAs": [
        "https://www.youtube.com/@KrystaMcAllisterGames",
        "https://www.instagram.com/krystamcallistergames/",
        "https://www.tiktok.com/@krysta.mcallister",
        "https://www.pinterest.com/krystamcallister/",
        "https://x.com/krystamgames",
        "https://www.reddit.com/user/KrystaMGames/",
        "https://play.google.com/store/apps/developer?id=Krysta+McAllister+Games",
        "https://github.com/krystamcallister",
    ],
}
CSP = ("default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
       "font-src https://fonts.gstatic.com; script-src 'self' 'unsafe-inline' https://cdnjs.cloudflare.com https://esm.sh; "
       "connect-src 'self' https://api.heycatch.ai https://in.heycatch.ai; base-uri 'self'; form-action 'self'; object-src 'none'")
# HeyCatch analytics (https://heycatch.ai/agents.md, no-build install). Version pinned to the npm `latest`
# dist-tag (registry.npmjs.org/@heycatch/sdk/latest); never a prerelease. Key is publishable.
HEYCATCH_VERSION = "0.8.6"
HEYCATCH = ('<script type="module">\n'
            f"import {{ analytics }} from 'https://esm.sh/@heycatch/sdk@{HEYCATCH_VERSION}';\n"
            "analytics.init({\n"
            "  projectKey: 'hck_pk_EhAzAMAYnQWn9miXLooZoYALKPhlRLCh',\n"
            "  requestBatching: false,\n"
            "  install: { framework: 'web', agent: 'claude-code' },\n"
            "});\n"
            "</script>\n")


def pages():
    for dp, dns, fns in os.walk(ROOT):
        rel = os.path.relpath(dp, ROOT)
        dns[:] = [d for d in dns if os.path.join(rel, d).lstrip("./") not in SKIP_DIRS and d not in SKIP_DIRS
                  and not (rel == "." and len(d) == 1)]   # /a ... /z, /0 ... /9 = HeyCatch short links
        for fn in fns:
            if fn.endswith(".html") and fn != "404.html" and not fn.startswith("google"):
                yield os.path.join(dp, fn)


def url_of(path):
    rel = os.path.relpath(path, ROOT).replace(os.sep, "/")
    if rel == "index.html":
        return SITE + "/"
    if rel.endswith("/index.html"):
        return f"{SITE}/{rel[:-10]}"
    return f"{SITE}/{rel}"


def local(path, src):
    if re.match(r"^(https?:|data:|//)", src):
        return None
    p = os.path.normpath(os.path.join(ROOT, src.lstrip("/")) if src.startswith("/") else os.path.join(os.path.dirname(path), src))
    return p if os.path.exists(p) else None


def webp_of(p):
    """Write a WebP twin next to a jpg/png (once) and return its path."""
    w = os.path.splitext(p)[0] + ".webp"
    if not os.path.exists(w) or os.path.getmtime(w) < os.path.getmtime(p):
        im = Image.open(p)
        im = im.convert("RGBA") if im.mode in ("RGBA", "LA", "P") else im.convert("RGB")
        im.save(w, "WEBP", quality=82, method=5)
    return w


def swap_ext(src, new):
    return re.sub(r"\.(jpe?g|png)$", new, src, flags=re.I)


def attr(tag, name):
    m = re.search(rf'\b{name}="([^"]*)"', tag)
    return m.group(1) if m else None


def fix_imgs(path, s):
    def one(m):
        tag = m.group(0)
        src = attr(tag, "src")
        p = local(path, src or "")
        if not p:
            return tag
        if "width=" not in tag:
            w, h = Image.open(p).size
            tag = tag[:-1].rstrip("/").rstrip() + f' width="{w}" height="{h}">'
        if "decoding=" not in tag:
            tag = tag[:-1] + ' decoding="async">'
        return tag
    s = re.sub(r"<img\b[^>]*>", one, s)

    # wrap jpg/png <img> in <picture> with a WebP source (skip ones already wrapped)
    def wrap(m):
        before, tag = m.group(1), m.group(2)
        src = attr(tag, "src")
        p = local(path, src or "")
        if not p or not re.search(r"\.(jpe?g|png)$", p, re.I):
            return m.group(0)
        webp_of(p)
        ss = attr(tag, "srcset")
        if ss:
            parts = []
            for item in ss.split(","):
                u, *d = item.strip().split()
                lp = local(path, u)
                if lp:
                    webp_of(lp)
                parts.append(" ".join([swap_ext(u, ".webp")] + d))
            source = f'<source type="image/webp" srcset="{", ".join(parts)}"' + (f' sizes="{attr(tag, "sizes")}"' if attr(tag, "sizes") else "") + ">"
        else:
            source = f'<source type="image/webp" srcset="{swap_ext(src, ".webp")}">'
        return f"{before}<picture>{source}{tag}</picture>"
    s = re.sub(r"(<source[^>]*>)?(<img\b[^>]*>)", lambda m: m.group(0) if m.group(1) else wrap(re.match(r"()(.*)", m.group(2), re.S)), s)

    # CSS backgrounds: url(x.jpg) -> image-set(webp, jpg)
    def bg(m):
        u = m.group(1)
        p = local(path, u)
        if not p:
            return m.group(0)
        webp_of(p)
        return (f"background-image:url({u});background-image:image-set(url({swap_ext(u, '.webp')}) type('image/webp'), "
                f"url({u}) type('image/{'png' if u.lower().endswith('png') else 'jpeg'}'))")
    s = re.sub(r'background-image:url\(([^)]+\.(?:jpe?g|png))\)(?!;background-image:image-set)', bg, s)
    return s


def head_insert(s, html_bits):
    return s.replace("</head>", html_bits + "</head>", 1)


def fix_head(path, s):
    url = url_of(path)
    t = re.search(r"<title>(.*?)</title>", s, re.S)
    d = re.search(r'<meta name="description" content="([^"]*)"', s)
    title = html.unescape(t.group(1)).strip() if t else "Krysta McAllister Games"
    desc = html.unescape(d.group(1)) if d else ""
    add = ""
    if 'rel="canonical"' not in s:
        add += f'<link rel="canonical" href="{url}">\n'
    if 'http-equiv="Content-Security-Policy"' not in s:
        add += f'<meta http-equiv="Content-Security-Policy" content="{CSP}">\n'
    else:   # keep every page on the current policy
        s = re.sub(r'<meta http-equiv="Content-Security-Policy" content="[^"]*">',
                   f'<meta http-equiv="Content-Security-Policy" content="{CSP}">', s, count=1)
    if "@heycatch/sdk" in s:   # keep the pinned version current
        s = re.sub(r"https://esm\.sh/@heycatch/sdk@[0-9][^'\"]*", f"https://esm.sh/@heycatch/sdk@{HEYCATCH_VERSION}", s)
    else:
        add += HEYCATCH
    if 'name="referrer"' not in s:
        add += '<meta name="referrer" content="strict-origin-when-cross-origin">\n'
    if 'property="og:title"' not in s:
        img = re.search(r'<img class="hero" src="([^"]+)"', s) or re.search(r'<img class="photo" src="([^"]+)"', s)
        ogimg = SITE + "/img/banner.jpg"
        if img and local(path, img.group(1)):
            ogimg = url_of(local(path, img.group(1)))
        e = lambda x: html.escape(x, quote=True)
        add += (f'<meta property="og:type" content="{"article" if "/press/" in url and not url.endswith("/press/") else "website"}">\n'
                f'<meta property="og:url" content="{url}">\n<meta property="og:title" content="{e(title)}">\n'
                f'<meta property="og:description" content="{e(desc)}">\n<meta property="og:image" content="{ogimg}">\n')
    if 'name="twitter:card"' not in s:
        add += '<meta name="twitter:card" content="summary_large_image">\n'
    if 'name="twitter:site"' not in s:
        add += '<meta name="twitter:site" content="@krystamgames">\n'
    if '"@type": "Organization"' not in s and '"@id": "' + SITE + '/#org"' not in s:
        add += '<script type="application/ld+json">' + json.dumps(ORG, ensure_ascii=False).replace("<", "\\u003c") + "</script>\n"
    return head_insert(s, add) if add else s


def fix_url_of_local(p):
    return url_of(p)


def run_pages():
    n = 0
    for p in pages():
        s = open(p, encoding="utf-8").read()
        new = fix_imgs(p, fix_head(p, s))
        if new != s:
            open(p, "w", encoding="utf-8").write(new)
            n += 1
    print(f"pages updated: {n}")


def run_sitemap():
    sm = os.path.join(ROOT, "sitemap.xml")
    s = open(sm, encoding="utf-8").read()

    def lm(m):
        loc = m.group(1)
        rel = loc[len(SITE) + 1:]
        f = os.path.join(ROOT, rel, "index.html") if (rel == "" or rel.endswith("/")) else os.path.join(ROOT, rel)
        if "/blog/" in loc or not os.path.exists(f):
            return m.group(0)
        d = subprocess.run(["git", "log", "-1", "--format=%cs", "--", f], cwd=ROOT, capture_output=True, text=True).stdout.strip()
        if not d:
            return m.group(0)
        body = re.sub(r"<lastmod>[^<]*</lastmod>", f"<lastmod>{d}</lastmod>", m.group(0))
        if "<lastmod>" not in body:
            body = body.replace("</loc>", f"</loc><lastmod>{d}</lastmod>")
        return body
    new = re.sub(r"<url><loc>([^<]+)</loc>.*?</url>", lm, s)
    if new != s:
        open(sm, "w", encoding="utf-8").write(new)
    print("sitemap lastmod from git")


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "pages"
    run_pages() if mode == "pages" else run_sitemap()
