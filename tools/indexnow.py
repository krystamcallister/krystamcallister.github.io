#!/usr/bin/env python3
"""Tell search engines (Bing, Yandex, Seznam, Naver... via IndexNow) which pages changed.
python3 tools/indexnow.py [url ...]   (no urls = every URL in sitemap.xml). Never fails the job."""
import json, re, sys, urllib.request
SITE = "https://krystamcallister.github.io"
KEY = "b3a293455e8ac13810218ffc563852b7"
urls = sys.argv[1:] or re.findall(r"<loc>([^<]+)</loc>", open("sitemap.xml", encoding="utf-8").read())
body = json.dumps({"host": "krystamcallister.github.io", "key": KEY, "keyLocation": f"{SITE}/{KEY}.txt",
                   "urlList": urls[:10000]}).encode()
try:
    req = urllib.request.Request("https://api.indexnow.org/indexnow", data=body,
                                 headers={"Content-Type": "application/json; charset=utf-8"})
    with urllib.request.urlopen(req, timeout=30) as r:
        print("IndexNow:", r.status, len(urls), "urls")
except Exception as e:
    print("IndexNow skipped:", e)
