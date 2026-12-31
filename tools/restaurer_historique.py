"""Recrée l'état du portefeuille fictif tel qu'il était sur le PC le 16/12/2026 (à quelques centimes près).

Source : les chiffres relevés sur le PC et notés dans la conversation avec Claude
(prix d'achat, stops, dates, résultats). Les quantités sont recalculées à partir de ces chiffres.
À lancer une seule fois, sur une base vide : python tools/restaurer_historique.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import db  # noqa: E402

if db.query("SELECT ticker FROM positions") or db.query("SELECT id FROM orders"):
    sys.exit("La base contient déjà des données : restauration annulée.")

FX_1DEC, FX_10DEC, FX_16DEC = 1.0883, 1.0892, 1.0760  # euro/dollar de clôture ces jours-là (Yahoo Finance)
SIZE_EUR = 66.2  # 200 € répartis en 3 parts égales, frais déduits
FEES, TOB = 0.35, 0.0035

def buy(t, px, fx, ts, value, stop, thesis):
    qty = round(value * fx / px, 4)
    v = qty * px / fx
    db.execute("INSERT INTO orders (ts, ticker, side, qty, price_usd, value_eur, fees_eur, tob_eur, mode, status, note) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
               (ts, t, "BUY", qty, px, round(v, 2), FEES, round(v * TOB, 2), "simulation", "exécuté", thesis))
    db.execute("INSERT INTO positions (ticker, qty, entry_usd, entry_eur, stop_usd, target_usd, opened_at, thesis, horizon_days, risk_eur, fees_eur) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
               (t, qty, px, px / fx, stop, round(px * 1.3, 2), ts, thesis, 60, round(v * 0.15, 2), round(FEES + v * TOB, 2)))
    return qty, v

note = "Position reprise de l'ancien PC (thèse d'origine non récupérée)."
buy("DIS", 131.05, FX_1DEC, "2026-12-01T15:45:00", SIZE_EUR, 110.82, note)
buy("PG", 171.66, FX_1DEC, "2026-12-01T15:45:00", SIZE_EUR, 154.95, note)
qu, vu = buy("UPS", 115.58, FX_1DEC, "2026-12-01T15:45:00", SIZE_EUR, 100.77, note)
# 10/12 15h31 : vente d'UPS par l'IA, achat de LMT à la place
sell_v = qu * 111.10 / FX_10DEC
db.execute("INSERT INTO orders (ts, ticker, side, qty, price_usd, value_eur, fees_eur, tob_eur, mode, status, note) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
           ("2026-12-10T15:31:00", "UPS", "SELL", qu, 111.10, round(sell_v, 2), FEES, round(sell_v * TOB, 2), "simulation", "exécuté",
            "Vendue par l'IA : tendance jugée cassée (plus bas de 10 jours)"))
db.execute("INSERT INTO trades (ticker, qty, entry_usd, exit_usd, opened_at, closed_at, pnl_eur, r_multiple, fees_eur, tob_eur, reason_exit, thesis) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
           ("UPS", qu, 115.58, 111.10, "2026-12-01T15:45:00", "2026-12-10T15:31:00", -3.50, -0.35, 0.70, round(sell_v * TOB, 2),
            "Vendue par l'IA : tendance jugée cassée", note))
buy("LMT", 619.24, FX_10DEC, "2026-12-10T15:31:00", 0.093 * 619.24 / FX_10DEC, 539.43, note)
db.execute("DELETE FROM positions WHERE ticker='UPS'")
# Liquidités : calées pour que la valeur totale du 16/12 soit bien 190,19 €
pos = {"DIS": 125.37, "PG": 171.64, "LMT": 577.25}
held = sum(r["qty"] * pos[r["ticker"]] / FX_16DEC for r in db.query("SELECT * FROM positions"))
cash = round(max(0.0, 190.19 - held), 2)
db.kv_set("sim_cash_eur", cash)
for ts, v in [("2026-12-01T22:00:00", 198.39), ("2026-12-08T22:00:00", 200.74), ("2026-12-16T22:00:00", 190.19)]:
    db.execute("INSERT INTO equity (ts, equity_eur, cash_eur) VALUES (?,?,?)", (ts, v, cash))
db.execute("INSERT INTO api_usage (day, cost_usd, calls) VALUES (?,?,?)", ("2026-12-16", 25.5, 0))
db.kv_set("spy_depart_date", "2026-12-01")
db.kv_set("carnet", [
    "2026-12-31 : Simulation déplacée du PC vers GitHub. Historique du 1er au 16/12 restauré, période du 17 au 30/12 perdue (PC éteint).",
    "2026-12-31 : Nouvelle stratégie validée par Nathan : la moitié du capital sur le S&P 500 (socle), l'autre moitié tradée par l'IA, sans achat quand le S&P 500 est sous sa moyenne 200 jours.",
    "2026-12-16 : Leçon : la vente d'UPS puis l'achat de LMT a coûté ~1,7 € de frais et LMT a baissé ensuite. Ne vendre que sur une vraie mauvaise nouvelle.",
])
db.log("Moteur", f"Historique du PC restauré : DIS, PG, LMT en portefeuille, UPS vendue le 10/12, liquidités {cash} €.")
print("Restauration terminée. Liquidités :", cash)
