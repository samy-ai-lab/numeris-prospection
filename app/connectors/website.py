"""Lecture locale du site web d'une entreprise (pages publiques uniquement).

- respecte le fichier robots.txt du site (réglable dans Connexions) ;
- lit l'accueil puis quelques pages utiles (contact, équipe, mentions légales) ;
- attend un court instant entre deux pages pour ne pas surcharger le site.
"""
from __future__ import annotations

import re
import time
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

from . import config
from .http import USER_AGENT, client

IT_STAFF_WORDS = [
    "service informatique", "dsi", "responsable informatique", "administrateur système",
    "administrateur systeme", "technicien informatique", "infogérance", "infogerance",
    "notre prestataire informatique", "support informatique", "helpdesk",
]
TECH_WORDS = ["microsoft 365", "office 365", "google workspace", "wordpress", "wix", "sharepoint", "teams"]
EXTRA_PAGES = ["contact", "mentions-legales", "mentions", "equipe", "team", "a-propos", "qui-sommes-nous", "cabinet", "agence"]
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
PHONE_RE = re.compile(r"(?:\+33\s?|0)[1-9](?:[\s.-]?\d{2}){4}")
GENERIC_BOXES = ("contact", "info", "infos", "accueil", "bonjour", "hello", "secretariat", "cabinet", "agence")
_robots: dict[str, RobotFileParser | None] = {}


class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self.links: list[str] = []
        self.title = ""
        self._skip = 0
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript", "svg"):
            self._skip += 1
        if tag == "title":
            self._in_title = True
        if tag == "a":
            href = dict(attrs).get("href")
            if href:
                self.links.append(href)

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "svg") and self._skip:
            self._skip -= 1
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data.strip()
        elif not self._skip and data.strip():
            self.parts.append(data.strip())


def allowed(url: str) -> bool:
    """Vrai si robots.txt autorise la lecture (ou s'il n'existe pas)."""
    if not config.flag("WEBSITE_RESPECT_ROBOTS", True):
        return True
    host = urlparse(url)
    key = f"{host.scheme}://{host.netloc}"
    if key not in _robots:
        rp = None
        try:
            resp = client().get(key + "/robots.txt", timeout=8)
            if resp.status_code == 200 and "text" in resp.headers.get("content-type", "text"):
                rp = RobotFileParser()
                rp.parse(resp.text.splitlines())
        except Exception:
            rp = None
        _robots[key] = rp
    rp = _robots[key]
    return True if rp is None else rp.can_fetch(USER_AGENT, url)


def _get(url: str) -> tuple[str, list[str], str]:
    resp = client().get(url)
    if resp.status_code >= 400 or "html" not in resp.headers.get("content-type", "html"):
        return "", [], ""
    p = _Text()
    p.feed(resp.text)
    return " ".join(p.parts), p.links, p.title


def guess_url(website: str | None) -> str | None:
    if not website:
        return None
    website = website.strip()
    return website if website.startswith("http") else f"https://{website}"


def analyze(website: str, max_chars: int = 6000, pause: float | None = None) -> dict:
    url = guess_url(website)
    if not allowed(url):
        return {"website": url, "robots_blocked": True, "pages_read": 0}
    max_pages = int(config.get("WEBSITE_MAX_PAGES", "4") or 4)
    pause = float(config.get("WEBSITE_PAUSE", "1") or 1) if pause is None else pause
    text, links, title = _get(url)
    host = urlparse(url).netloc
    seen = {url}
    for href in links:
        if len(seen) >= max_pages:
            break
        full = urljoin(url, href).split("#")[0]
        if urlparse(full).netloc == host and any(k in full.lower() for k in EXTRA_PAGES) and full not in seen:
            seen.add(full)
            if not allowed(full):
                continue
            time.sleep(pause)
            more, _, _ = _get(full)
            text += " " + more
    low = text.lower()
    emails = sorted({e for e in EMAIL_RE.findall(text) if not e.lower().endswith((".png", ".jpg", ".webp", ".svg"))})
    generic = [e for e in emails if e.split("@")[0].lower() in GENERIC_BOXES]
    return {
        "website": url,
        "website_title": title[:120] or None,
        "website_https": url.startswith("https://"),
        "website_text": text[: int(max_chars)],
        "it_staff_words": [w for w in IT_STAFF_WORDS if w in low],
        "has_it_staff": any(w in low for w in IT_STAFF_WORDS),
        "tech_words": [w for w in TECH_WORDS if w in low],
        "generic_email": generic[0] if generic else None,
        "phone": (PHONE_RE.findall(text) or [None])[0],
        "pages_read": len(seen),
    }


# ------------------------------------------------------------------ trouver le site d'une entreprise
STOP_WORDS = {"sas", "sarl", "sa", "eurl", "sasu", "sci", "selarl", "selas", "scp", "snc", "et", "de", "du", "des",
              "la", "le", "les", "l", "d", "en", "societe", "groupe", "france", "paris", "cabinet", "agence", "associes"}


def _words(name: str) -> list[str]:
    import unicodedata
    s = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().lower()
    return [w for w in re.sub(r"[^a-z0-9]+", " ", s).split() if w not in STOP_WORDS and len(w) > 1]


def candidates(name: str) -> list[str]:
    w = _words(name)[:3]
    if not w:
        return []
    joined, dashed = "".join(w), "-".join(w)
    out = []
    for base in dict.fromkeys([joined, dashed, w[0] if len(w[0]) >= 5 else None]):
        if base:
            out += [f"https://www.{base}.fr", f"https://www.{base}.com"]
    return out[:6]


def find_site(name: str, siren: str | None = None) -> str | None:
    """Devine le site d'une entreprise à partir de son nom, puis vérifie qu'il lui appartient
    (SIREN présent sur le site, ou nom présent dans le titre de la page)."""
    words = _words(name)
    for url in candidates(name):
        try:
            if not allowed(url):
                continue
            text, links, title = _get(url)
        except Exception:
            continue
        if not text:
            continue
        low = (title + " " + text[:4000]).lower()
        if siren and siren in re.sub(r"\s", "", text):
            return url
        hits = sum(1 for w in words[:3] if len(w) >= 3 and w in low)
        if hits >= min(2, len([w for w in words[:3] if len(w) >= 3])) and hits > 0 and any(w in title.lower() for w in words[:3]):
            return url
    return None
