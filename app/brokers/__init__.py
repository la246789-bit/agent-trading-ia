"""Agent Exécution : un adaptateur par courtier, même interface pour tous.

buy()/sell() renvoient (prix_moyen_execute, quantite_executee). Une quantité 0 = rien d'exécuté.
"""
import math
import time

from .. import db


class Broker:
    name = "base"
    fractional = True
    native_stops = False  # True si le stop est posé chez le courtier

    def __init__(self, cfg):
        self.cfg = cfg

    def connect(self): ...
    def disconnect(self): ...

    def ensure_connected(self):
        """Reconnecte si la connexion a été perdue (ex. redémarrage quotidien d'IB Gateway)."""

    def idle(self, seconds):
        time.sleep(seconds)

    def cash_eur(self, fx) -> float: ...

    def equity_eur(self, fx):
        """Valeur totale du compte vue par le courtier, ou None pour la calculer localement."""
        return None

    def position_qty(self, ticker):
        """Quantité réellement détenue chez le courtier, ou None si inconnue (simulation)."""
        return None

    def last_exit_price(self, ticker):
        """Prix de la dernière vente exécutée chez le courtier (stop natif), ou None."""
        return None

    def buy(self, ticker, qty, price_usd, stop_usd, target_usd): ...
    def sell(self, ticker, qty, price_usd): ...
    def open_tickers(self) -> set: ...

    def round_qty(self, qty):
        return math.floor(qty * 10000) / 10000 if self.fractional else math.floor(qty)

    def costs_eur(self, value_eur):
        fees = float(self.cfg["frais_par_ordre_eur"])
        tob = value_eur * float(self.cfg["tob_pct"]) / 100
        return fees, tob


def make(cfg) -> Broker:
    mode = cfg["mode"]
    if mode == "ibkr":
        from .ibkr import IBKRBroker
        return IBKRBroker(cfg)
    if mode == "alpaca":
        from .alpaca import AlpacaBroker
        return AlpacaBroker(cfg)
    from .sim import SimBroker
    return SimBroker(cfg)


def record_order(ticker, side, qty, price_usd, value_eur, fees, tob, mode, status="exécuté", note=""):
    db.execute(
        "INSERT INTO orders (ts, ticker, side, qty, price_usd, value_eur, fees_eur, tob_eur, mode, status, note) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (db.now(), ticker, side, qty, price_usd, value_eur, fees, tob, mode, status, note),
    )
