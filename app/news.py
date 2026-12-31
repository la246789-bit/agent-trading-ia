"""Agent Veille : collecte des actualités mondiales et financières (flux RSS gratuits + Finnhub en option)."""
import hashlib
import os
import random
import re
import xml.etree.ElementTree as ET
from datetime import datetime
from email.utils import parsedate_to_datetime

import httpx

from . import db

FEEDS = [
    ("CNBC Top News", "https://www.cnbc.com/id/100003114/device/rss/rss.html"),
    ("CNBC World", "https://www.cnbc.com/id/100727362/device/rss/rss.html"),
    ("MarketWatch", "https://feeds.content.dowjones.io/public/rss/mw_topstories"),
    ("Yahoo Finance", "https://feeds.finance.yahoo.com/rss/2.0/headline?s=%5EGSPC&region=US&lang=en-US"),
    ("CNBC Marchés", "https://www.cnbc.com/id/10000664/device/rss/rss.html"),
    ("Seeking Alpha", "https://seekingalpha.com/market_currents.xml"),
    ("Google News Bourse", "https://news.google.com/rss/search?q=stock+market+OR+wall+street&hl=en-US&gl=US&ceid=US:en"),
    ("Google News Monde", "https://news.google.com/rss/search?q=war+OR+sanctions+OR+oil+OR+central+bank&hl=en-US&gl=US&ceid=US:en"),
    ("BBC World", "https://feeds.bbci.co.uk/news/world/rss.xml"),
    ("Fed", "https://www.federalreserve.gov/feeds/press_all.xml"),
]
UA = {"User-Agent": "Mozilla/5.0 (compatible; agent-trading-ia/1.0)"}
MOCK = os.environ.get("TA_MOCK") == "1"


def _id(title):
    return hashlib.sha1(title.strip().lower().encode()).hexdigest()[:16]


def _parse_rss(source, text):
    items = []
    root = ET.fromstring(text)
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        if not title:
            continue
        link = (it.findtext("link") or "").strip()
        pub = it.findtext("pubDate")
        try:
            ts = parsedate_to_datetime(pub).astimezone().replace(tzinfo=None).isoformat(timespec="seconds")
        except Exception:
            ts = db.now()
        items.append({"id": _id(title), "ts": ts, "source": source, "title": title, "url": link})
    return items[:25]


def _finnhub_company(key, tickers):
    """Actualités propres à chaque action détenue (Finnhub, gratuit)."""
    from datetime import timedelta
    out = []
    today = datetime.now()
    for t in tickers:
        try:
            r = httpx.get("https://finnhub.io/api/v1/company-news", timeout=15, params={
                "symbol": t, "from": (today - timedelta(days=2)).strftime("%Y-%m-%d"),
                "to": today.strftime("%Y-%m-%d"), "token": key})
            for n in r.json()[:8]:
                out.append({"id": _id(n["headline"]), "ts": datetime.fromtimestamp(n["datetime"]).isoformat(timespec="seconds"),
                            "source": f"Finnhub/{t}", "title": n["headline"], "url": n.get("url", "")})
        except Exception:
            continue
    return out


def _finnhub(key):
    r = httpx.get("https://finnhub.io/api/v1/news", params={"category": "general", "token": key}, timeout=15)
    out = []
    for n in r.json()[:30]:
        out.append({"id": _id(n["headline"]), "ts": datetime.fromtimestamp(n["datetime"]).isoformat(timespec="seconds"),
                    "source": "Finnhub/" + n.get("source", ""), "title": n["headline"], "url": n.get("url", "")})
    return out


MOCK_HEADLINES = [
    "Oil jumps 4% as tensions escalate in the Middle East shipping lanes",
    "Fed officials signal patience on rate cuts amid sticky inflation",
    "Nvidia supplier reports record AI chip demand, raises guidance",
    "Drought threatens wheat harvest, fertilizer stocks rally",
    "European defense budgets set to rise after NATO summit",
    "Major bank warns of slowing consumer spending into holidays",
]


def collect(cfg, quiet=False, held=()) -> list:
    """Récupère les titres récents, enregistre les nouveaux, renvoie la liste des nouveaux."""
    items = []
    if MOCK:
        items = [{"id": _id(h + db.now()[:13]), "ts": db.now(), "source": "Simulé", "title": h, "url": ""}
                 for h in random.sample(MOCK_HEADLINES, 3)]
    else:
        with httpx.Client(headers=UA, timeout=12, follow_redirects=True) as c:
            for source, url in FEEDS:
                try:
                    items += _parse_rss(source, c.get(url).text)
                except Exception as e:
                    if not quiet:
                        db.log("Veille", f"Flux indisponible : {source} ({type(e).__name__})", "warn")
        if cfg.get("finnhub_key"):
            try:
                items += _finnhub(cfg["finnhub_key"])
                items += _finnhub_company(cfg["finnhub_key"], held)
            except Exception as e:
                db.log("Veille", f"Finnhub indisponible ({type(e).__name__})", "warn")
    known = {r["id"] for r in db.query("SELECT id FROM news")}  # toute la base : une vieille nouvelle n'est jamais relue
    new = []
    for it in sorted(items, key=lambda x: x["ts"], reverse=True):
        if it["id"] in known:
            continue
        known.add(it["id"])
        db.execute("INSERT OR IGNORE INTO news (id, ts, source, title, url) VALUES (?,?,?,?,?)",
                   (it["id"], it["ts"], it["source"], it["title"], it["url"]))
        new.append(it)
    if new or not quiet:
        db.log("Veille", f"{len(new)} nouveaux titres collectés ({len(items)} lus).")
    return new[:40]


# ---------- Détection des nouvelles importantes (mode réactif) ----------
_KEYWORDS = [
    # géopolitique et catastrophes
    "war", "invasion", "invades", "missile", "airstrike", "air strike", "drone strike", "troops", "ceasefire", "truce",
    "sanction", "embargo", "nuclear", "terror", "coup", "blockade", "famine", "drought", "earthquake", "hurricane",
    "pandemic", "outbreak", "shipping lane", "strait of hormuz", "red sea",
    "guerre", "attaque", "sécheresse", "séisme", "blocus",
    # matières premières et macro
    "opec", "crude", "oil price", "oil jumps", "oil surges", "oil soars", "oil falls", "oil plunges", "pétrole",
    "fed ", "federal reserve", "rate cut", "rate hike", "interest rate", "powell", "inflation", "cpi", "jobs report",
    "payrolls", "unemployment", "recession", "gdp", "tariff", "export ban", "chip ban", "default", "bank run",
    "taux directeur", "droits de douane",
    # mouvements de marché et entreprises
    "bankruptcy", "chapter 11", "faillite", "crash", "plunge", "plummet", "soar", "surge", "tumble", "sell-off", "selloff",
    "earnings", "guidance", "profit warning", "beats estimates", "misses estimates", "downgrade", "upgrade", "recall",
    "merger", "acquisition", "takeover", "buyout", "sec charges", "investigation", "halted",
]
# Mots entiers seulement (« war » ne doit pas se déclencher dans « hardware »).
_KW_RE = re.compile(r"(?<![\w-])(" + "|".join(re.escape(k.strip()) for k in _KEYWORDS) + r")(?:s|es|ed|ing)?(?![\w-])", re.I)
NAMES = {
    "AAPL": "apple", "MSFT": "microsoft", "NVDA": "nvidia", "AMD": "amd", "INTC": "intel", "ORCL": "oracle", "CSCO": "cisco",
    "QCOM": "qualcomm", "IBM": "ibm", "ADBE": "adobe", "GOOGL": "google|alphabet", "META": "meta|facebook", "AMZN": "amazon",
    "NFLX": "netflix", "UBER": "uber", "DIS": "disney", "XOM": "exxon", "CVX": "chevron", "COP": "conocophillips",
    "SLB": "schlumberger|slb", "OXY": "occidental", "LMT": "lockheed", "RTX": "raytheon|rtx", "NOC": "northrop",
    "GD": "general dynamics", "BA": "boeing", "JPM": "jpmorgan|jp morgan", "BAC": "bank of america", "GS": "goldman",
    "MS": "morgan stanley", "V": "visa", "MA": "mastercard", "JNJ": "johnson & johnson|j&j", "PFE": "pfizer", "MRK": "merck",
    "LLY": "eli lilly|lilly", "UNH": "unitedhealth", "ABBV": "abbvie", "WMT": "walmart", "COST": "costco", "KO": "coca-cola",
    "PEP": "pepsi", "MCD": "mcdonald", "NKE": "nike", "PG": "procter", "CAT": "caterpillar", "DE": "john deere|deere",
    "UPS": "ups", "FDX": "fedex", "GE": "general electric|ge aerospace", "NEM": "newmont", "FCX": "freeport",
    "ADM": "archer-daniels|archer daniels", "MOS": "mosaic", "NTR": "nutrien", "TSLA": "tesla", "F": "ford", "GM": "general motors",
}
_NAME_RE = {t: re.compile(r"\b(" + n + r")\b", re.I) for t, n in NAMES.items()}


def important(items, held=(), held_only=False):
    """Renvoie [(titre, raison)] pour les titres qui méritent une analyse immédiate.
    held_only : portefeuille plein, seules les nouvelles sur les actions détenues comptent."""
    out = []
    for it in items:
        title = it["title"]
        kw = _KW_RE.search(title)
        held_hit = next((t for t in held if t in _NAME_RE and _NAME_RE[t].search(title)), None)
        if held_hit:
            out.append((title, f"concerne {held_hit}, que tu détiens"))
        elif kw and not held_only:
            company = next((t for t, r in _NAME_RE.items() if r.search(title)), None)
            out.append((title, f"« {kw.group(0).strip()} »" + (f" · {company}" if company else "")))
    return out


# ---------- Traduction en français (Claude Haiku, une seule fois par titre) ----------
def translate_pending(cfg, limit=60):
    if not cfg.get("traduction_fr") or not cfg.get("anthropic_api_key") or MOCK:
        return 0
    rows = db.query("SELECT id, title FROM news WHERE title_fr IS NULL ORDER BY ts DESC LIMIT ?", (limit,))
    if not rows:
        return 0
    from . import brain
    try:
        fr = brain.translate(cfg, {r["id"]: r["title"] for r in rows})
    except Exception as e:
        db.log("Veille", f"Traduction impossible : {e}", "warn")
        return 0
    for r in rows:
        db.execute("UPDATE news SET title_fr=? WHERE id=?", (fr.get(r["id"]) or r["title"], r["id"]))
    return len(rows)


def fr(news_id, default):
    r = db.query("SELECT title_fr FROM news WHERE id=?", (news_id,))
    return (r[0]["title_fr"] if r and r[0]["title_fr"] else default)
