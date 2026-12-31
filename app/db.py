"""Stockage SQLite : trades, ordres, décisions, actualités, courbe de capital, journal des agents."""
import json
import os
import sqlite3
import threading
from datetime import datetime

from .config import DATA

DB_FILE = DATA / "trading.db"
_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS positions (
  ticker TEXT PRIMARY KEY, qty REAL, entry_usd REAL, entry_eur REAL, stop_usd REAL, target_usd REAL,
  opened_at TEXT, thesis TEXT, horizon_days INTEGER, risk_eur REAL, fees_eur REAL
);
CREATE TABLE IF NOT EXISTS trades (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ticker TEXT, qty REAL, entry_usd REAL, exit_usd REAL,
  opened_at TEXT, closed_at TEXT, pnl_eur REAL, r_multiple REAL, fees_eur REAL, tob_eur REAL,
  reason_exit TEXT, thesis TEXT
);
CREATE TABLE IF NOT EXISTS orders (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, ticker TEXT, side TEXT, qty REAL, price_usd REAL,
  value_eur REAL, fees_eur REAL, tob_eur REAL, mode TEXT, status TEXT, note TEXT
);
CREATE TABLE IF NOT EXISTS equity (ts TEXT, equity_eur REAL, cash_eur REAL);
CREATE TABLE IF NOT EXISTS news (
  id TEXT PRIMARY KEY, ts TEXT, source TEXT, title TEXT, url TEXT, impact TEXT, tickers TEXT, direction TEXT, comment TEXT,
  title_fr TEXT
);
CREATE TABLE IF NOT EXISTS decisions (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, payload TEXT);
CREATE TABLE IF NOT EXISTS log (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, agent TEXT, level TEXT, msg TEXT);
CREATE TABLE IF NOT EXISTS api_usage (day TEXT PRIMARY KEY, cost_usd REAL, calls INTEGER);
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
"""


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def conn():
    c = sqlite3.connect(DB_FILE, check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c


_conn = conn()
with _lock:
    _conn.executescript(SCHEMA)
    try:
        _conn.execute("ALTER TABLE news ADD COLUMN title_fr TEXT")
    except sqlite3.OperationalError:
        pass
    _conn.commit()


def prune():
    """Garde la base petite (elle est sauvegardée dans GitHub à chaque passage)."""
    execute("DELETE FROM news WHERE ts < date('now','-30 day') AND impact IS NULL")
    execute("DELETE FROM news WHERE ts < date('now','-90 day')")
    execute("DELETE FROM log WHERE ts < date('now','-30 day')")
    execute("DELETE FROM decisions WHERE ts < date('now','-90 day')")
    with _lock:
        _conn.execute("VACUUM")


def execute(sql, params=()):
    with _lock:
        cur = _conn.execute(sql, params)
        _conn.commit()
        return cur.lastrowid


def query(sql, params=()):
    with _lock:
        return [dict(r) for r in _conn.execute(sql, params).fetchall()]


def log(agent: str, msg: str, level: str = "info"):
    execute("INSERT INTO log (ts, agent, level, msg) VALUES (?,?,?,?)", (now(), agent, level, msg))
    if not os.environ.get("TA_QUIET"):  # dépôt public : rien du portefeuille dans les journaux de GitHub
        print(f"[{now()}] [{agent}] {msg}", flush=True)


def kv_get(k, default=None):
    r = query("SELECT v FROM kv WHERE k=?", (k,))
    return json.loads(r[0]["v"]) if r else default


def kv_set(k, v):
    execute("INSERT OR REPLACE INTO kv (k, v) VALUES (?,?)", (k, json.dumps(v)))


def add_api_cost(cost: float):
    day = datetime.now().strftime("%Y-%m-%d")
    execute(
        "INSERT INTO api_usage (day, cost_usd, calls) VALUES (?,?,1) "
        "ON CONFLICT(day) DO UPDATE SET cost_usd=cost_usd+excluded.cost_usd, calls=calls+1",
        (day, cost),
    )


def api_cost_today() -> float:
    day = datetime.now().strftime("%Y-%m-%d")
    r = query("SELECT cost_usd FROM api_usage WHERE day=?", (day,))
    return r[0]["cost_usd"] if r else 0.0
