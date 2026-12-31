"""Données de marché : univers d'actions, cours (Yahoo via yfinance), indicateurs.

Les prix viennent TOUJOURS d'une source horodatée, jamais de l'IA.
Variable d'environnement TA_MOCK=1 : données synthétiques pour tester sans internet.
"""
import math
import os
import random
import threading
import time
from datetime import datetime

# Grandes capitalisations US liquides, classées par secteur (l'IA ne trade que dans cette liste).
UNIVERSE = {
    "Tech": ["AAPL", "MSFT", "NVDA", "AMD", "INTC", "ORCL", "CSCO", "QCOM", "IBM", "ADBE"],
    "Internet/Média": ["GOOGL", "META", "AMZN", "NFLX", "UBER", "DIS"],
    "Énergie": ["XOM", "CVX", "COP", "SLB", "OXY"],
    "Défense/Aéro": ["LMT", "RTX", "NOC", "GD", "BA"],
    "Finance": ["JPM", "BAC", "GS", "MS", "V", "MA"],
    "Santé": ["JNJ", "PFE", "MRK", "LLY", "UNH", "ABBV"],
    "Conso/Distribution": ["WMT", "COST", "KO", "PEP", "MCD", "NKE", "PG"],
    "Industrie/Transport": ["CAT", "DE", "UPS", "FDX", "GE"],
    "Matériaux/Agri": ["NEM", "FCX", "ADM", "MOS", "NTR"],
    "Auto": ["TSLA", "F", "GM"],
}
SECTOR_OF = {t: s for s, ts in UNIVERSE.items() for t in ts}
CORE = "SPY"  # socle S&P 500 (en réel : un ETF S&P 500 européen, ex. CSPX chez Interactive Brokers)
TICKERS = list(SECTOR_OF)

MOCK = os.environ.get("TA_MOCK") == "1"
_cache = {"daily": {}, "daily_day": None, "fx": (None, 0)}
_lock = threading.Lock()


def _mock_series(ticker, n=260):
    rnd = random.Random(ticker)
    p = rnd.uniform(20, 400)
    out = []
    for _ in range(n):
        o = p
        p = max(1.0, p * (1 + rnd.gauss(0.0004, 0.018)))
        h, l = max(o, p) * (1 + abs(rnd.gauss(0, 0.006))), min(o, p) * (1 - abs(rnd.gauss(0, 0.006)))
        out.append({"open": o, "high": h, "low": l, "close": p, "volume": rnd.randint(2_000_000, 40_000_000)})
    return out


def _download_daily(tickers):
    import yfinance as yf

    data = yf.download(tickers, period="1y", interval="1d", group_by="ticker", auto_adjust=True,
                       progress=False, threads=True)
    out = {}
    for t in tickers:
        try:
            df = data[t].dropna()
            out[t] = [
                {"open": float(r.Open), "high": float(r.High), "low": float(r.Low),
                 "close": float(r.Close), "volume": float(r.Volume)}
                for r in df.itertuples()
            ]
        except Exception:
            continue
    return out


def _stooq_daily(tickers):
    """Source de secours gratuite (Stooq) si Yahoo refuse les serveurs de GitHub."""
    import csv
    import io

    import httpx

    out = {}
    with httpx.Client(timeout=20, headers={"User-Agent": "Mozilla/5.0"}) as c:
        for t in tickers:
            try:
                sym = t.lower().replace(".", "-") + ".us"
                txt = c.get("https://stooq.com/q/d/l/", params={"s": sym, "i": "d"}).text
                rows = list(csv.DictReader(io.StringIO(txt)))[-260:]
                bars = [{"open": float(r["Open"]), "high": float(r["High"]), "low": float(r["Low"]),
                         "close": float(r["Close"]), "volume": float(r.get("Volume") or 0)} for r in rows if r.get("Close")]
                if len(bars) > 60:
                    out[t] = bars
            except Exception:
                continue
    return out


def daily_bars(force=False):
    """Historique journalier (1 an) de tout l'univers, téléchargé une fois par jour et gardé dans un fichier."""
    import json

    from .config import DATA

    today = datetime.now().strftime("%Y-%m-%d")
    f = DATA / "cours_journaliers.json"
    with _lock:
        if not force and _cache["daily_day"] == today and _cache["daily"]:
            return _cache["daily"]
        if not force and f.exists():
            try:
                saved = json.loads(f.read_text())
                if saved.get("jour") == today and saved.get("bars"):
                    _cache["daily"], _cache["daily_day"] = saved["bars"], today
                    return _cache["daily"]
            except Exception:
                pass
        if MOCK:
            bars = {t: _mock_series(t) for t in TICKERS + [CORE]}
        else:
            try:
                bars = _download_daily(TICKERS + [CORE])
            except Exception:
                bars = {}
            missing = [t for t in TICKERS + [CORE] if t not in bars]
            if len(missing) > 10:
                bars.update(_stooq_daily(missing))
        if bars:
            _cache["daily"], _cache["daily_day"] = bars, today
            if not MOCK:
                f.write_text(json.dumps({"jour": today, "bars": bars}))
        elif f.exists():  # tout a échoué : on garde les cours de la veille
            try:
                _cache["daily"] = json.loads(f.read_text()).get("bars", {})
            except Exception:
                pass
        return _cache["daily"]


def _finnhub_quotes(tickers):
    import os

    import httpx

    key = os.environ.get("FINNHUB_KEY", "").strip()
    out = {}
    if not key:
        return out
    with httpx.Client(timeout=10) as c:
        for t in list(tickers)[:55]:  # limite gratuite : 60 appels par minute
            try:
                q = c.get("https://finnhub.io/api/v1/quote", params={"symbol": t, "token": key}).json()
                if q.get("c"):
                    out[t] = float(q["c"])
            except Exception:
                pass
    return out


def last_prices(tickers):
    """Dernier cours pour une liste de tickers : Yahoo, sinon Finnhub, sinon dernière clôture."""
    tickers = list(tickers)
    if not tickers:
        return {}
    if MOCK:
        bars = daily_bars()
        return {t: bars[t][-1]["close"] * (1 + random.gauss(0, 0.004)) for t in tickers if t in bars}
    import yfinance as yf

    out = {}
    try:
        data = yf.download(tickers, period="1d", interval="1m", group_by="ticker",
                           progress=False, threads=True)
        for t in tickers:
            try:
                s = (data[t] if len(tickers) > 1 else data)["Close"].dropna()
                if len(s):
                    out[t] = float(s.iloc[-1])
            except Exception:
                pass
    except Exception:
        pass
    missing = [t for t in tickers if t not in out]
    if missing:
        out.update(_finnhub_quotes(missing))
    bars = _cache["daily"] or daily_bars()
    for t in tickers:  # repli : dernière clôture
        if t not in out and t in bars and bars[t]:
            out[t] = bars[t][-1]["close"]
    return out


def eurusd():
    """Taux EUR/USD (combien de dollars pour 1 euro)."""
    val, ts = _cache["fx"]
    if val and time.time() - ts < 3600:
        return val
    if MOCK:
        val = 1.08
    else:
        try:
            import yfinance as yf

            s = yf.download("EURUSD=X", period="5d", interval="1d", progress=False)["Close"].dropna()
            val = float(s.iloc[-1].item() if hasattr(s.iloc[-1], "item") else s.iloc[-1])
        except Exception:
            val = None
        if not val:
            try:
                import httpx

                val = float(httpx.get("https://api.frankfurter.app/latest", params={"from": "EUR", "to": "USD"},
                                      timeout=10).json()["rates"]["USD"])
            except Exception:
                from . import db
                val = db.kv_get("dernier_eurusd") or 1.10
    try:
        from . import db
        db.kv_set("dernier_eurusd", val)
    except Exception:
        pass
    _cache["fx"] = (val, time.time())
    return val


def market_trend_ok():
    """Filtre de marché : True si le S&P 500 est au-dessus de sa moyenne 200 jours (ou si la donnée manque)."""
    b = daily_bars().get(CORE)
    if not b or len(b) < 200:
        return True
    closes = [x["close"] for x in b]
    return closes[-1] > sum(closes[-200:]) / 200


def atr_of(ticker):
    b = daily_bars().get(ticker)
    return atr(b) if b else None


# ---------- calendrier de la bourse de New York ----------
def _calendar():
    import pandas_market_calendars as mcal
    return mcal.get_calendar("NYSE")


def session_today(now_ny):
    """(ouverture, fermeture) en heure de New York pour aujourd'hui, ou None si férié/week-end.
    Gère les jours fériés et les fermetures anticipées (13 h)."""
    try:
        cal = _calendar()
        d = now_ny.strftime("%Y-%m-%d")
        sch = cal.schedule(start_date=d, end_date=d)
        if sch.empty:
            return None
        o = sch.iloc[0]["market_open"].tz_convert("America/New_York")
        c = sch.iloc[0]["market_close"].tz_convert("America/New_York")
        return o.strftime("%H:%M"), c.strftime("%H:%M")
    except Exception:
        if now_ny.weekday() >= 5:
            return None
        return "09:30", "16:00"


def trading_days_between(start, end):
    """Nombre de séances de bourse entre deux dates (exclut le jour d'achat)."""
    try:
        cal = _calendar()
        sch = cal.schedule(start_date=start.strftime("%Y-%m-%d"), end_date=end.strftime("%Y-%m-%d"))
        return max(0, len(sch) - 1)
    except Exception:
        import numpy as np
        return int(np.busday_count(start.date(), end.date()))


# ---------- indicateurs ----------
def sma(xs, n):
    return sum(xs[-n:]) / n if len(xs) >= n else None


def rsi(closes, n=14):
    if len(closes) <= n:
        return None
    gains = losses = 0.0
    for a, b in zip(closes[-n - 1:-1], closes[-n:]):
        d = b - a
        gains += max(d, 0)
        losses += max(-d, 0)
    if losses == 0:
        return 100.0
    rs = (gains / n) / (losses / n)
    return 100 - 100 / (1 + rs)


def atr(bars, n=14):
    if len(bars) <= n:
        return None
    trs = []
    for prev, b in zip(bars[-n - 1:-1], bars[-n:]):
        trs.append(max(b["high"] - b["low"], abs(b["high"] - prev["close"]), abs(b["low"] - prev["close"])))
    return sum(trs) / n


def snapshot(prices=None):
    """Tableau d'indicateurs pour tout l'univers, donné à l'Analyste IA."""
    bars = daily_bars()
    rows = []
    for t, b in bars.items():
        if len(b) < 60 or t == CORE:
            continue
        closes = [x["close"] for x in b]
        px = (prices or {}).get(t, closes[-1])
        s50, s200 = sma(closes, 50), sma(closes, 200)
        a = atr(b)
        vol20 = sum(x["volume"] for x in b[-20:]) / 20
        rows.append({
            "ticker": t, "secteur": SECTOR_OF.get(t, "?"), "prix": round(px, 2),
            "var_1j_pct": round((px / closes[-2] - 1) * 100, 2),
            "var_20j_pct": round((px / closes[-21] - 1) * 100, 2),
            "var_60j_pct": round((px / closes[-61] - 1) * 100, 2),
            "ecart_plus_haut_20j_pct": round((px / max(x["high"] for x in b[-20:]) - 1) * 100, 2),
            "sma50": round(s50, 2) if s50 else None, "sma200": round(s200, 2) if s200 else None,
            "rsi14": round(rsi(closes + [px]) or 0, 1), "atr14": round(a, 2) if a else None,
            "plus_bas_10j": round(min(x["low"] for x in b[-10:]), 2),
            "plus_haut_20j": round(max(x["high"] for x in b[-20:]), 2),
            "tendance_ok": bool(s50 and s200 and px > s50 > s200),
            "volume_moy_20j_M": round(vol20 / 1e6, 1),
        })
    return rows


def finite(x):
    return x is not None and isinstance(x, (int, float)) and math.isfinite(x)
