"""Simulation : prix réels, argent fictif, frais + TOB + glissement appliqués comme en vrai."""
from .. import db
from . import Broker


class SimBroker(Broker):
    name = "simulation"

    def connect(self):
        if db.kv_get("sim_cash_eur") is None:
            db.kv_set("sim_cash_eur", float(self.cfg["capital_initial_eur"]))

    def cash_eur(self, fx):
        return float(db.kv_get("sim_cash_eur", self.cfg["capital_initial_eur"]))

    def _slip(self, price, side):
        s = float(self.cfg["glissement_pct"]) / 100
        return price * (1 + s) if side == "BUY" else price * (1 - s)

    def buy(self, ticker, qty, price_usd, stop_usd, target_usd):
        return self._slip(price_usd, "BUY"), qty

    def sell(self, ticker, qty, price_usd):
        return self._slip(price_usd, "SELL"), qty

    def adjust_cash(self, delta_eur):
        db.kv_set("sim_cash_eur", self.cash_eur(None) + delta_eur)

    def open_tickers(self):
        return {r["ticker"] for r in db.query("SELECT ticker FROM positions")}
