"""Données de la page web (tableau de bord), chiffrées avec le mot de passe de Nathan.

Chiffrement : PBKDF2-SHA256 (250 000 tours) + AES-256-GCM. La page les déchiffre dans le navigateur.
Sans le mot de passe, le fichier publié n'est qu'une suite d'octets illisibles.
"""
import base64
import json
import os
from datetime import datetime

from . import config, db, market
from .engine import stats

ITER = 250_000


def collect(engine):
    cfg = engine.cfg
    st = engine.last_pf or engine.portfolio()
    start = float(cfg["capital_initial_eur"])
    sess = engine.in_session()
    positions = []
    for p in st["positions"]:
        core = p["ticker"] == market.CORE
        left = None
        if not core:
            left = int(cfg["sim_duree_max_jours_bourse"]) - market.trading_days_between(datetime.fromisoformat(p["opened_at"]), datetime.now())
        positions.append({"ticker": p["ticker"], "socle": core, "qty": p["qty"], "achat": p["entry_usd"], "cours": p["prix_usd"],
                          "valeur": p["valeur_eur"], "pnl": p["pnl_eur"], "pnl_pct": p["pnl_pct"], "stop": p["stop_usd"],
                          "ouverte": p["opened_at"], "seances_restantes": left, "these": p["thesis"],
                          "secteur": market.SECTOR_OF.get(p["ticker"], "S&P 500" if core else "?")})
    decisions = []
    for r in db.query("SELECT ts, payload FROM decisions ORDER BY id DESC LIMIT 12"):
        d = json.loads(r["payload"])
        decisions.append({"ts": r["ts"], "regime": d.get("regime_marche", ""), "resume": d.get("resume", ""),
                          "reactif": bool(d.get("_reactif")), "cout": d.get("_cout_usd"),
                          "decisions": [{k: x.get(k) for k in ("action", "ticker", "conviction", "these", "verdict")} for x in d.get("decisions", [])]})
    news = db.query("SELECT ts, source, title, title_fr, url, impact, direction, tickers, comment FROM news ORDER BY ts DESC LIMIT 60")
    reports = []
    for f in sorted(config.REPORTS.glob("*.md"), reverse=True)[:10]:
        reports.append({"jour": f.stem, "texte": f.read_text(encoding="utf-8")})
    spy = db.kv_get("spy_courbe", [])
    return {
        "maj": db.now(), "seance": sess, "filtre_marche_ok": market.market_trend_ok(),
        "arret": db.kv_get("halted_reason"),
        "compte": {"valeur": st["equity_eur"], "liquidites": st["cash_eur"], "depart": start, "eurusd": st["eurusd"],
                   "sp500_pct": spy[-1][1] if spy else None,
                   "cout_ia_jour": round(db.api_cost_today(), 3), "budget_ia_jour": cfg["budget_api_jour_usd"]},
        "courbe": [[r["ts"], r["equity_eur"]] for r in db.query("SELECT ts, equity_eur FROM equity ORDER BY ts")][-1500:],
        "courbe_sp500": spy[-1500:],
        "positions": positions,
        "agents": db.kv_get("agents", {}),
        "analyses": decisions,
        "ordres": db.query("SELECT ts, ticker, side, qty, price_usd, value_eur, fees_eur, tob_eur, note FROM orders ORDER BY id DESC LIMIT 40"),
        "trades": db.query("SELECT ticker, opened_at, closed_at, pnl_eur, entry_usd, exit_usd, reason_exit FROM trades ORDER BY closed_at DESC LIMIT 40"),
        "actualites": news,
        "rapports": reports,
        "journal": db.query("SELECT ts, agent, level, msg FROM log ORDER BY id DESC LIMIT 80"),
        "carnet": db.kv_get("carnet", [])[-20:],
        "stats": stats(),
        "reglages": {k: cfg[k] for k in ("modele", "effort", "budget_api_jour_usd", "intervalle_minutes", "intervalle_plein_minutes",
                                         "sim_positions_max", "sim_part_sp500_pct", "sim_filtre_marche", "sim_stop_atr",
                                         "sim_duree_max_jours_bourse", "sim_conviction_minimum", "frais_par_ordre_eur", "tob_pct",
                                         "analyses_reactives_max_jour", "capital_initial_eur")},
    }


def encrypt(obj, password):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

    salt, iv = os.urandom(16), os.urandom(12)
    key = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=ITER).derive(password.encode("utf-8"))
    ct = AESGCM(key).encrypt(iv, json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8"), None)
    b = lambda x: base64.b64encode(x).decode()
    return {"v": 1, "iter": ITER, "salt": b(salt), "iv": b(iv), "data": b(ct)}


def write(engine, out_dir):
    pw = os.environ.get("PAGE_PASSWORD", "").strip()
    if not pw:
        return False
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "donnees.json").write_text(json.dumps(encrypt(collect(engine), pw)), encoding="utf-8")
    return True
