"""Lecture locale du site web d'une entreprise (pages publiques uniquement).

Extraction simple sans dépendance ; Crawl4AI pourra remplacer fetch_text() plus tard.
"""
from __future__ import annotations

import re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

from .http import client

IT_STAFF_WORDS = [
    "service informatique", "dsi", "responsable informatique", "administrateur système",
    "administrateur systeme", "technicien informatique", "infogérance", "infogerance",
    "notre prestataire informatique", "support informatique", "helpdesk",
]
EXTRA_PAGES = ["contact", "mentions-legales", "equipe", "a-propos", "qui-sommes-nous"]
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
PHONE_RE = re.compile(r"(?:\+33\s?|0)[1-9](?:[\s.-]?\d{2}){4}")


class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self.links: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript", "svg"):
            self._skip += 1
        if tag == "a":
            href = dict(attrs).get("href")
            if href:
                self.links.append(href)

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "svg") and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip and data.strip():
            self.parts.append(data.strip())


def _get(url: str) -> tuple[str, list[str]]:
    resp = client().get(url)
    if resp.status_code >= 400 or "html" not in resp.headers.get("content-type", "html"):
        return "", []
    p = _Text()
    p.feed(resp.text)
    return " ".join(p.parts), p.links


def guess_url(website: str | None) -> str | None:
    if not website:
        return None
    return website if website.startswith("http") else f"https://{website}"


def analyze(website: str, max_chars: int = 6000) -> dict:
    url = guess_url(website)
    text, links = _get(url)
    host = urlparse(url).netloc
    seen = {url}
    for href in links:
        full = urljoin(url, href)
        if urlparse(full).netloc == host and any(k in full.lower() for k in EXTRA_PAGES) and full not in seen and len(seen) < 4:
            seen.add(full)
            more, _ = _get(full)
            text += " " + more
    low = text.lower()
    emails = sorted({e for e in EMAIL_RE.findall(text) if not e.lower().endswith((".png", ".jpg"))})
    generic = [e for e in emails if e.split("@")[0].lower() in ("contact", "info", "accueil", "bonjour", "hello", "secretariat")]
    return {
        "website": url,
        "website_https": url.startswith("https://"),
        "website_text": text[: int(max_chars)],
        "it_staff_words": [w for w in IT_STAFF_WORDS if w in low],
        "has_it_staff": any(w in low for w in IT_STAFF_WORDS),
        "generic_email": generic[0] if generic else None,
        "phone": (PHONE_RE.findall(text) or [None])[0],
        "pages_read": len(seen),
    }
