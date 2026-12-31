"""Chef d'orchestre des agents, version cloud (GitHub Actions).

À chaque passage pendant la séance de Wall Street :
- Agent Risque : cours, stops, durée de détention, limites de perte, courbe de capital ;
- toutes les 20 min (60 min portefeuille plein) : Veille puis Analyste (Claude) puis Risque puis Exécution ;
- entre deux : Veille réactive, qui déclenche une analyse si une nouvelle importante tombe ;
- après la clôture : Agent Rapporteur (compte rendu quotidien).
"""
import json
import time
import traceback
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import brain, config, db, market, news
from .brokers import make, record_order

AGENTS = ["Veille", "Analyste", "Risque", "Exécution", "Rapporteur"]
LOCAL_TZ = ZoneInfo("Europe/Brussels")


class Engine:
    """Version « cloud » : chaque passage (toutes les ~20 min, lancé par GitHub) fait une seule ronde, puis s'arrête.
    Tout l'état (dernière analyse, titres en attente...) est gardé dans la base, pas en mémoire."""

    def __init__(self):
        self.cfg = config.load()
        self.broker = make(self.cfg)
        self.broker.connect()
        self.halted_reason = db.kv_get("halted_reason")
        self.last_pf = None
        self.last_refusal = None
        self.events = []  # ce qui mérite une notification sur le téléphone

    def _agent(self, name, etat, action=""):
        st = db.kv_get("agents", {})
        st[name] = {"etat": etat, "derniere_action": action or st.get(name, {}).get("derniere_action", ""), "ts": db.now()}
        db.kv_set("agents", st)

    def notify(self, title, msg, prio=3):
        self.events.append((title, msg, prio))

    @property
    def last_cycle(self):
        return float(db.kv_get("last_cycle_ts") or 0)

    def resume_after_halt(self):
        self.halted_reason = None
        db.kv_set("halted_reason", None)
        db.kv_set("peak_reset_at", db.now())

    # ---------- horaires (calendrier officiel NYSE : fériés et fermetures anticipées) ----------
    def in_session(self, at=None):
        at = at or datetime.now(LOCAL_TZ)
        ny = at.astimezone(ZoneInfo("America/New_York"))
        hours = market.session_today(ny)
        if not hours:
            return None
        hm = ny.strftime("%H:%M")
        if hours[0] <= hm < hours[1]:
            end = ny.replace(hour=int(hours[1][:2]), minute=int(hours[1][3:5])).astimezone(LOCAL_TZ)
            return {"nom": "Wall Street", "fin_locale": end.strftime("%H:%M"), "fin_ny": hours[1]}
        return None

    def traded_today(self, at=None):
        at = at or datetime.now(LOCAL_TZ)
        ny = at.astimezone(ZoneInfo("America/New_York"))
        hours = market.session_today(ny)
        return bool(hours and ny.strftime("%H:%M") >= hours[1])

    # ---------- une ronde ----------
    def run_once(self, action="auto"):
        """action : auto | cycle (analyse forcée) | rapport | tout_vendre | reprendre"""
        sess = self.in_session()
        if action == "reprendre":
            self.resume_after_halt()
            db.log("Moteur", "Arrêt de sécurité levé à ta demande.")
        if action == "tout_vendre":
            self.flatten("Vente totale demandée")
            self.monitor()
            return
        if action == "rapport":
            self.monitor()
            self.report()
            return
        if sess:
            self.monitor()
            if self.cfg["mode"] == "simulation":
                self.top_up_core(market.last_prices([market.CORE]))
            full = len(db.query("SELECT ticker FROM positions WHERE ticker != ?", (market.CORE,))) >= int(config.sim_value(self.cfg, "positions_max"))
            interval = float(self.cfg["intervalle_plein_minutes"] if full else self.cfg["intervalle_minutes"]) * 60
            # marge de 3 min : le réveil de GitHub n'est jamais pile à l'heure
            if action == "cycle" or time.time() - self.last_cycle >= interval - 180:
                self.cycle()
            elif self.cfg.get("mode_reactif"):
                self.watch(full)
        elif action == "cycle":
            self.cycle(execute=False)
        today = datetime.now().strftime("%Y-%m-%d")
        if not sess and self.traded_today() and db.kv_get("report_done") != today:
            self.monitor()
            self.report()
            db.kv_set("report_done", today)
        news.translate_pending(self.cfg)

    # ---------- état du compte ----------
    def portfolio(self, prices=None):
        fx = market.eurusd()
        pos = db.query("SELECT * FROM positions")
        prices = prices or market.last_prices([p["ticker"] for p in pos])
        cash = self.broker.cash_eur(fx)
        out, total = [], cash
        for p in pos:
            px = prices.get(p["ticker"], p["entry_usd"])
            val = p["qty"] * px / fx
            total += val
            pnl = val - p["qty"] * p["entry_eur"]
            out.append({**p, "prix_usd": round(px, 2), "valeur_eur": round(val, 2), "pnl_eur": round(pnl, 2),
                        "pnl_pct": round((px / p["entry_usd"] - 1) * 100, 2)})
        broker_eq = self.broker.equity_eur(fx)  # valeur officielle du courtier quand elle existe
        equity = broker_eq if broker_eq else total
        self.last_pf = {"cash_eur": round(cash, 2), "equity_eur": round(equity, 2), "positions": out, "eurusd": fx, "ts": db.now()}
        return self.last_pf

    def day_start_equity(self, equity):
        key = "equity_start_" + datetime.now().strftime("%Y-%m-%d")
        v = db.kv_get(key)
        if v is None:
            db.kv_set(key, equity)
            v = equity
        return v

    # ---------- Agent Risque ----------
    def monitor(self):
        self._agent("Risque", "surveille", "Contrôle des stops et des limites")
        pos = db.query("SELECT * FROM positions")
        prices = market.last_prices([p["ticker"] for p in pos])
        # Positions fermées chez le courtier (stop natif touché chez IBKR, par ex.)
        if self.broker.native_stops and pos:
            held = self.broker.open_tickers()
            for p in pos:
                if p["ticker"] not in held:
                    exit_px = self.broker.last_exit_price(p["ticker"]) or prices.get(p["ticker"], p["stop_usd"])
                    self._close_record(p, exit_px, p["qty"], "Stop exécuté chez le courtier")
        for p in db.query("SELECT * FROM positions WHERE ticker != ?", (market.CORE,)):
            px = prices.get(p["ticker"])
            if not px:
                continue
            opened = datetime.fromisoformat(p["opened_at"])
            sim = self.cfg["mode"] == "simulation"
            max_days = int(self.cfg["sim_duree_max_jours_bourse"]) if sim else None
            if not self.broker.native_stops and px <= p["stop_usd"]:
                self.close_ticker(p["ticker"], px, "Stop touché")
            elif (not sim or self.cfg["sim_sortie_objectif"]) and px >= p["target_usd"]:
                self.close_ticker(p["ticker"], px, "Objectif atteint")
            elif sim and market.trading_days_between(opened, datetime.now()) >= max_days:
                self.close_ticker(p["ticker"], px, f"Durée de détention atteinte ({max_days} séances)")
            elif not sim and datetime.now() - opened > timedelta(days=int(p["horizon_days"] or 20) * 1.5):
                self.close_ticker(p["ticker"], px, "Durée maximale dépassée")
        st = self.portfolio(prices)
        db.execute("INSERT INTO equity (ts, equity_eur, cash_eur) VALUES (?,?,?)", (db.now(), st["equity_eur"], st["cash_eur"]))
        # Limites globales
        start = self.day_start_equity(st["equity_eur"])
        since = db.kv_get("peak_reset_at") or "0000"
        hist = [r["equity_eur"] for r in db.query("SELECT equity_eur FROM equity WHERE ts >= ?", (since,))]
        peak = max(hist + ([float(self.cfg["capital_initial_eur"])] if since == "0000" else []))
        dd = (1 - st["equity_eur"] / peak) * 100 if peak else 0
        day = (1 - st["equity_eur"] / start) * 100 if start else 0
        if dd >= float(self.cfg["drawdown_max_pct"]) and not self.halted_reason:
            self.halt(f"Perte de {dd:.1f} % depuis le plus haut (limite {self.cfg['drawdown_max_pct']} %)", flatten=True)
        elif day >= float(self.cfg["perte_max_jour_pct"]):
            if db.kv_get("blocked_day") != datetime.now().strftime("%Y-%m-%d"):
                db.log("Risque", f"Perte du jour de {day:.1f} % : achats bloqués jusqu'à demain.", "warn")
            db.kv_set("blocked_day", datetime.now().strftime("%Y-%m-%d"))
        self._agent("Risque", "en veille", f"Capital {st['equity_eur']:.2f} €, recul depuis le plus haut {dd:.1f} %")
        return st

    # ---------- Socle S&P 500 (stratégie améliorée) ----------
    def core_shortfall(self, st):
        pct = float(self.cfg.get("sim_part_sp500_pct", 0)) / 100 if self.cfg["mode"] == "simulation" else 0
        if pct <= 0:
            return 0.0
        cur = sum(p["valeur_eur"] for p in st["positions"] if p["ticker"] == market.CORE)
        return max(0.0, st["equity_eur"] * pct - cur)

    def top_up_core(self, prices):
        """Remet le socle S&P 500 à sa part cible avec les liquidités disponibles (achat seulement, pas de vente)."""
        st = self.portfolio(prices)
        need = self.core_shortfall(st)
        fees = float(self.cfg["frais_par_ordre_eur"])
        tob, slip = float(self.cfg["tob_pct"]) / 100, float(self.cfg["glissement_pct"]) / 100
        value = min(need, (st["cash_eur"] - fees) / (1 + tob + slip))
        if value < 20 or self.halted_reason:
            return
        px = prices.get(market.CORE) or market.last_prices([market.CORE]).get(market.CORE)
        if not px:
            return
        fx = st["eurusd"]
        qty = self.broker.round_qty(value * fx / px)
        fill, filled = self.broker.buy(market.CORE, qty, px, 0, 0)
        v = filled * fill / fx
        f, t = self.broker.costs_eur(v)
        self.broker.adjust_cash(-(v + f + t))
        record_order(market.CORE, "BUY", filled, fill, v, f, t, self.broker.name, note="Socle S&P 500")
        old = db.query("SELECT * FROM positions WHERE ticker=?", (market.CORE,))
        if old:
            o = old[0]
            q = o["qty"] + filled
            db.execute("UPDATE positions SET qty=?, entry_usd=?, entry_eur=?, fees_eur=? WHERE ticker=?",
                       (q, (o["qty"] * o["entry_usd"] + filled * fill) / q, (o["qty"] * o["entry_eur"] + filled * fill / fx) / q,
                        (o["fees_eur"] or 0) + f + t, market.CORE))
        else:
            db.execute("INSERT INTO positions (ticker, qty, entry_usd, entry_eur, stop_usd, target_usd, opened_at, thesis, horizon_days, risk_eur, fees_eur) "
                       "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                       (market.CORE, filled, fill, fill / fx, 0, 0, db.now(), "Socle S&P 500 gardé sur la durée (stratégie testée sur 10 ans)", 0, 0, round(f + t, 2)))
        db.log("Exécution", f"Socle S&P 500 : achat de {v:.2f} € de SPY à {fill:.2f} $.")
        self.notify(f"Socle S&P 500 : +{v:.2f} €", "Part du capital placée sur l'ensemble du marché américain.", 3)

    def halt(self, reason, flatten=False):
        self.halted_reason = reason
        db.kv_set("halted_reason", reason)
        db.log("Risque", f"ARRÊT DE SÉCURITÉ : {reason}", "error")
        if flatten:
            self.flatten(reason)

    def flatten(self, reason):
        pos = db.query("SELECT * FROM positions")
        prices = market.last_prices([p["ticker"] for p in pos])
        for p in pos:
            self.close_ticker(p["ticker"], prices.get(p["ticker"], p["entry_usd"]), reason)

    # ---------- Exécution ----------
    def close_ticker(self, ticker, px, reason):
        """Vend une position en relisant toujours son état réel (évite les doubles ventes)."""
        rows = db.query("SELECT * FROM positions WHERE ticker=?", (ticker,))
        if not rows:
            return
        p = rows[0]
        self._agent("Exécution", "exécute", f"Vente {ticker} : {reason}")
        try:
            fill, filled = self.broker.sell(ticker, p["qty"], px)
        except Exception as e:
            db.log("Exécution", f"Vente {ticker} échouée : {e}", "error")
            return
        if not filled:
            if self.broker.position_qty(ticker) == 0:  # déjà vendue chez le courtier (stop)
                self._close_record(p, self.broker.last_exit_price(ticker) or px, p["qty"], "Stop exécuté chez le courtier")
            else:
                db.log("Exécution", f"Vente {ticker} non exécutée, nouvel essai au prochain contrôle.", "warn")
            return
        if filled < p["qty"]:
            db.execute("UPDATE positions SET qty=? WHERE ticker=?", (p["qty"] - filled, ticker))
            db.log("Exécution", f"Vente partielle de {ticker} : {filled}/{p['qty']}.", "warn")
        self._close_record(p, fill, filled, reason, remove=filled >= p["qty"])
        self._agent("Exécution", "en veille")

    def _close_record(self, p, fill, qty, reason, remove=True):
        fx = market.eurusd()
        value = qty * fill / fx
        fees, tob = self.broker.costs_eur(value)
        if self.broker.name == "simulation":
            self.broker.adjust_cash(value - fees - tob)
        record_order(p["ticker"], "SELL", qty, fill, value, fees, tob, self.broker.name, note=reason)
        share = qty / p["qty"] if p["qty"] else 1
        pnl = value - fees - tob - qty * p["entry_eur"] - (p["fees_eur"] or 0) * share
        r = pnl / (p["risk_eur"] * share) if p["risk_eur"] else 0
        db.execute("INSERT INTO trades (ticker, qty, entry_usd, exit_usd, opened_at, closed_at, pnl_eur, r_multiple, fees_eur, tob_eur, reason_exit, thesis) "
                   "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                   (p["ticker"], qty, p["entry_usd"], fill, p["opened_at"], db.now(), round(pnl, 2), round(r, 2),
                    round((p["fees_eur"] or 0) * share + fees, 2), round(tob, 2), reason, p["thesis"]))
        if remove:
            db.execute("DELETE FROM positions WHERE ticker=?", (p["ticker"],))
        losses = db.kv_get("pertes_consecutives", 0)
        db.kv_set("pertes_consecutives", losses + 1 if pnl < 0 else 0)
        db.log("Exécution", f"Position {p['ticker']} fermée ({reason}) : {pnl:+.2f} € ({r:+.2f} R).")
        self.notify(f"Vente {p['ticker']} : {pnl:+.2f} €", reason[:180], 4)

    def size(self, px, stop, equity, cash, fx):
        """Taille telle que perte au stop + frais aller-retour + TOB <= risque autorisé."""
        cfg = self.cfg
        if cfg["mode"] == "simulation":
            # Stratégie testée : parts égales (capital / nombre de positions), sans dépasser les liquidités.
            fees = float(cfg["frais_par_ordre_eur"])
            tob, slip = float(cfg["tob_pct"]) / 100, float(cfg["glissement_pct"]) / 100
            pct = float(cfg.get("sim_part_sp500_pct", 0)) / 100
            target = equity * (1 - pct) / int(cfg["sim_positions_max"])
            reserve = self.core_shortfall(self.last_pf) if self.last_pf else 0
            value = min(target, (cash - reserve - fees) / (1 + tob + slip))
            return max(self.broker.round_qty(value * fx / px), 0)
        risk_eur = equity * float(cfg["risque_par_trade_pct"]) / 100
        fees = float(cfg["frais_par_ordre_eur"])
        tob, slip = float(cfg["tob_pct"]) / 100, float(cfg["glissement_pct"]) / 100
        per_share = (px - stop) / fx + 2 * tob * px / fx + 2 * slip * px / fx
        budget = risk_eur - 2 * fees
        qty = self.broker.round_qty(budget / per_share) if (per_share > 0 and budget > 0) else 0
        max_val = min(equity * float(cfg["taille_max_position_pct"]) / 100,
                      (cash - fees) / (1 + tob + slip))
        if qty * px / fx > max_val:
            qty = self.broker.round_qty(max_val * fx / px)
        return max(qty, 0)

    def open(self, d, px, st):
        """Agent Risque (dimensionnement + contrôles) puis Exécution d'un achat."""
        cfg, fx, t = self.cfg, st["eurusd"], d["ticker"]
        stop, target = float(d["stop_price"]), float(d["target_price"])
        sim = cfg["mode"] == "simulation"
        if sim:  # stop large calculé par le code (6 ATR), pas par l'IA
            a = market.atr_of(t)
            if a:
                stop = round(px - float(cfg["sim_stop_atr"]) * a, 2)
            if target <= px:
                target = round(px * 1.2, 2)
        if not (0 < stop < px):
            self.last_refusal = f"stop invalide ({stop} pour un cours de {px:.2f})"
            db.log("Risque", f"Achat {t} refusé : {self.last_refusal}.", "warn")
            return False
        qty = self.size(px, stop, st["equity_eur"], st["cash_eur"], fx)
        value = qty * px / fx
        fees, tob = self.broker.costs_eur(value)
        gain_net = qty * (target - px) / fx - 2 * fees - 2 * tob
        loss_net = qty * (px - stop) / fx + 2 * fees + 2 * tob
        reasons = []
        min_size = float(config.sim_value(cfg, "taille_min_position_eur"))
        if value < min_size:
            reasons.append(f"position trop petite ({value:.0f} € < {min_size:.0f} €)"
                           + (" ; avec des actions entières, le prix de l'action est trop élevé" if not self.broker.fractional else ""))
        elif (not sim or cfg["sim_rr_controle"]) and gain_net / loss_net < float(cfg["rr_minimum"]):
            reasons.append(f"rendement/risque net de frais {gain_net / loss_net:.2f} < {cfg['rr_minimum']}")
        if reasons:
            self.last_refusal = ", ".join(reasons)
            db.log("Risque", f"Achat {t} refusé : {self.last_refusal}.", "warn")
            return False
        self._agent("Exécution", "exécute", f"Achat {qty} {t}")
        try:
            fill, filled = self.broker.buy(t, qty, px, stop, target)
        except Exception as e:
            self.last_refusal = f"échec de l'ordre ({e})"
            db.log("Exécution", f"Achat {t} échoué : {e}", "error")
            return False
        if not filled:
            self.last_refusal = "ordre non exécuté (annulé)"
            db.log("Exécution", f"Achat {t} non exécuté (annulé).", "warn")
            return False
        value = filled * fill / fx
        fees, tob = self.broker.costs_eur(value)
        if self.broker.name == "simulation":
            self.broker.adjust_cash(-(value + fees + tob))
        record_order(t, "BUY", filled, fill, value, fees, tob, self.broker.name, note=d["these"][:200])
        risk = filled * (fill - stop) / fx + 2 * fees + 2 * tob
        db.execute("INSERT INTO positions (ticker, qty, entry_usd, entry_eur, stop_usd, target_usd, opened_at, thesis, horizon_days, risk_eur, fees_eur) "
                   "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                   (t, filled, fill, fill / fx, stop, target, db.now(), d["these"], d["horizon_jours"],
                    round(risk, 2), round(fees + tob, 2)))
        db.log("Exécution", f"Achat {filled} {t} à {fill:.2f} $ (stop {stop:.2f}, objectif {target:.2f}) : {d['these']}")
        self.notify(f"Achat {t} : {value:.2f} €", d["these"][:180], 4)
        self._agent("Exécution", "en veille")
        return True

    # ---------- Veille réactive ----------
    def watch(self, full=False):
        """Lecture rapide des actualités entre deux analyses ; déclenche une analyse si une nouvelle importante tombe.
        Portefeuille plein : seules les nouvelles sur les actions détenues comptent, et 4 analyses par jour au plus."""
        cfg = self.cfg
        self._agent("Veille", "lit l'actualité", "Veille rapide des flux")
        held = [p["ticker"] for p in db.query("SELECT ticker FROM positions WHERE ticker != ?", (market.CORE,))]
        new = news.collect(cfg, quiet=True, held=held)
        pending = db.kv_get("pending_headlines", [])
        db.kv_set("pending_headlines", (new + pending)[:60])
        if not new:
            self._agent("Veille", "en veille", "Rien de nouveau")
            return
        hits = news.important(new, held, held_only=full)
        if not hits:
            self._agent("Veille", "en veille", f"{len(new)} titres, rien d'important")
            return
        today = datetime.now().strftime("%Y-%m-%d")
        n_today = int(db.kv_get("reactif_" + today) or 0)
        quota = int(cfg["analyses_reactives_max_jour_plein"] if full else cfg["analyses_reactives_max_jour"])
        title, why = hits[0]
        if n_today >= quota:
            self._agent("Veille", "en veille", "Nouvelle importante, mais quota d'analyses réactives atteint")
            db.log("Veille", f"Nouvelle importante ({why}) : « {title} ». Quota du jour atteint, elle sera vue à la prochaine analyse.", "warn")
            return
        if time.time() - self.last_cycle < float(cfg.get("pause_reactif_minutes", 3)) * 60:
            return
        db.kv_set("reactif_" + today, n_today + 1)
        db.log("Veille", f"⚡ Nouvelle importante ({why}) : « {title} »" + (f" (+{len(hits) - 1} autres)" if len(hits) > 1 else "") + " → analyse immédiate.")
        self.cycle(reactive=True)

    # ---------- cycle IA ----------
    def cycle(self, execute=True, reactive=False):
        db.kv_set("last_cycle_ts", time.time())
        cfg = self.cfg
        self._agent("Veille", "lit l'actualité", "Collecte des flux")
        held_now = [p["ticker"] for p in db.query("SELECT ticker FROM positions")]
        headlines = [] if reactive else news.collect(cfg, quiet=reactive, held=held_now)
        seen = {h["id"] for h in headlines}
        headlines = (headlines + [h for h in db.kv_get("pending_headlines", []) if h["id"] not in seen])[:40]
        db.kv_set("pending_headlines", [])
        self._agent("Veille", "en veille", f"{len(headlines)} nouveaux titres")
        prices = market.last_prices(market.TICKERS)
        snap = market.snapshot(prices)
        self.last_snapshot = {"ts": db.now(), "rows": snap}
        st = self.portfolio(prices)
        if execute:
            self.top_up_core(prices)
            st = self.portfolio(prices)
        today = datetime.now().strftime("%Y-%m-%d")
        trades_today = len(db.query("SELECT id FROM orders WHERE side='BUY' AND ticker != ? AND ts LIKE ?", (market.CORE, today + "%",)))
        market_ok = market.market_trend_ok() or not (cfg["mode"] == "simulation" and cfg.get("sim_filtre_marche"))
        blocked = db.kv_get("blocked_day") == today
        context = {
            "mode": cfg["mode"], "capital_eur": st["equity_eur"], "liquidites_eur": st["cash_eur"],
            "achats_possibles_aujourdhui": max(0, int(config.sim_value(cfg, "trades_max_par_jour")) - trades_today),
            "positions_max": config.sim_value(cfg, "positions_max"), "eurusd": round(st["eurusd"], 4),
            "achats_bloques": bool(blocked or self.halted_reason),
            "bourse_ouverte": execute,
            "filtre_marche": "S&P 500 au-dessus de sa moyenne 200 jours : achats autorisés" if market_ok
            else "S&P 500 SOUS sa moyenne 200 jours : aucun nouvel achat, ne propose que des SELL justifiés",
        }
        if not headlines and execute and not st["positions"] and time.time() - (db.kv_get("last_analysis_ts") or 0) < 3600:
            db.log("Analyste", "Aucune nouvelle actualité : pas d'analyse ce cycle (économie d'API).")
            return
        self._agent("Analyste", "réfléchit", f"Analyse de {len(headlines)} titres et {len(snap)} actions")
        try:
            positions = [{k: p[k] for k in ("ticker", "qty", "entry_usd", "prix_usd", "stop_usd", "target_usd", "thesis", "opened_at")}
                         for p in st["positions"] if p["ticker"] != market.CORE]
            res = brain.analyse(cfg, headlines, snap, positions, context, db.kv_get("carnet", [])[-30:])
        except brain.BudgetExceeded as e:
            self._agent("Analyste", "en pause", str(e))
            db.log("Analyste", str(e), "warn")
            return
        except Exception as e:
            self._agent("Analyste", "erreur", str(e)[:120])
            db.log("Analyste", f"Erreur Claude : {e}", "error")
            return
        db.kv_set("last_analysis_ts", time.time())
        dec_id = db.execute("INSERT INTO decisions (ts, payload) VALUES (?,?)", (db.now(), json.dumps(res, ensure_ascii=False)))
        if reactive:
            res["_reactif"] = True
        notes = db.kv_get("carnet", [])
        notes += [f"{db.now()[:16]} : {n}" for n in res.get("notes_a_retenir", [])[:3]]
        db.kv_set("carnet", notes[-60:])
        for a in res.get("actualites", []):
            db.execute("UPDATE news SET impact=?, direction=?, tickers=?, comment=? WHERE id=?",
                       (a["impact"], a["direction"], ",".join(a["tickers"]), a["commentaire"], a["id"]))
        self._agent("Analyste", "en veille", res.get("resume", "")[:160])
        db.log("Analyste", f"[{res.get('regime_marche', '')}] {res.get('resume', '')} (coût {res.get('_cout_usd')} $)")
        if not execute:
            db.log("Risque", "Bourse fermée : décisions enregistrées, aucun ordre passé.")
            for d in res.get("decisions", []):
                d["verdict"] = "en attente : bourse fermée"
            self._save_verdicts(dec_id, res)
            return
        # Exécution des décisions, sous contrôle de l'Agent Risque
        # Règles assouplies seulement en simulation ; en réel, les règles d'origine s'appliquent toujours.
        sim = cfg["mode"] == "simulation"
        min_conv = int(cfg.get("sim_conviction_minimum", cfg["conviction_minimum"]) if sim else cfg["conviction_minimum"])
        trend_filter = bool(cfg.get("sim_filtre_tendance", cfg["filtre_tendance"]) if sim else cfg["filtre_tendance"])
        done = set()
        for d in sorted(res.get("decisions", []), key=lambda x: -x["conviction"]):
            t = d["ticker"].upper()
            d["ticker"] = t
            if t in done:
                d["verdict"] = "ignoré : déjà traité dans ce cycle"
                continue  # une seule décision par action et par cycle
            held = {p["ticker"] for p in db.query("SELECT ticker FROM positions WHERE ticker != ?", (market.CORE,))}
            if d["action"] == "SELL":
                recent_ids = {h["id"] for h in headlines} | {r["id"] for r in db.query(
                    "SELECT id FROM news WHERE ts >= datetime('now','-3 day')")}
                if t in held and sim and cfg["sim_vente_ia_seulement_sur_actu"] and (d.get("actualite_id") or "") not in recent_ids:
                    d["verdict"] = "refusé : vente sans mauvaise nouvelle précise (le stop large et la durée gèrent le reste)"
                    db.log("Risque", f"Vente {t} refusée : pas de mauvaise nouvelle précise citée.", "warn")
                    continue
                if t in held:
                    done.add(t)
                    self.close_ticker(t, prices.get(t, 0) or db.query("SELECT entry_usd FROM positions WHERE ticker=?", (t,))[0]["entry_usd"],
                                      "Thèse invalidée par l'actualité : " + d["these"][:120])
                    d["verdict"] = "ok : vendu"
                else:
                    d["verdict"] = "ignoré : pas en portefeuille"
                continue
            row = next((r for r in snap if r["ticker"] == t), None)
            why = None
            if row is None:
                why = "hors univers"
            elif t in held:
                why = "déjà en portefeuille"
            elif d["conviction"] < min_conv:
                why = f"conviction {d['conviction']} < {min_conv}"
            elif self.halted_reason:
                why = "arrêt de sécurité actif"
            elif blocked:
                why = "perte max du jour atteinte"
            elif not market_ok:
                why = "filtre de marché : le S&P 500 est sous sa moyenne 200 jours"
            elif len(held) >= int(config.sim_value(cfg, "positions_max")):
                why = "nombre max de positions atteint"
            elif context["achats_possibles_aujourdhui"] <= 0:
                why = "nombre max d'achats du jour atteint"
            elif db.query("SELECT id FROM orders WHERE side='SELL' AND ticker=? AND ts LIKE ?", (t, today + "%")):
                why = "vendu aujourd'hui : pas de rachat le même jour"
            elif trend_filter and not row["tendance_ok"]:
                why = "filtre de tendance (prix > SMA50 > SMA200) non respecté"
            if why:
                d["verdict"] = "refusé : " + why
                db.log("Risque", f"Achat {t} refusé : {why}.", "warn")
                continue
            done.add(t)
            st = self.portfolio(prices)
            self.last_refusal = None
            if self.open(d, prices.get(t, row["prix"]), st):
                context["achats_possibles_aujourdhui"] -= 1
                d["verdict"] = "ok : acheté"
            else:
                d["verdict"] = "refusé : " + (self.last_refusal or "contrôle du risque")
        self._save_verdicts(dec_id, res)
        self.monitor()

    def _save_verdicts(self, dec_id, res):
        """Enregistre, sur la décision, ce que l'agent Risque a fait de chaque idée (affiché dans l'interface)."""
        try:
            db.execute("UPDATE decisions SET payload=? WHERE id=?", (json.dumps(res, ensure_ascii=False), dec_id))
        except Exception as e:
            db.log("Moteur", f"Verdicts non enregistrés : {e}", "warn")

    # ---------- Rapporteur ----------
    def report(self):
        day = datetime.now().strftime("%Y-%m-%d")
        self._agent("Rapporteur", "écrit", "Compte rendu du jour")
        st = self.portfolio()
        data = {
            "date": day, "mode": self.cfg["mode"], "capital_initial_eur": self.cfg["capital_initial_eur"],
            "etat": {k: st[k] for k in ("cash_eur", "equity_eur")}, "positions": st["positions"],
            "capital_debut_journee": db.kv_get("equity_start_" + day),
            "ordres_du_jour": db.query("SELECT * FROM orders WHERE ts LIKE ?", (day + "%",)),
            "trades_clotures_du_jour": db.query("SELECT * FROM trades WHERE closed_at LIKE ?", (day + "%",)),
            "decisions_du_jour": [json.loads(r["payload"]) for r in db.query("SELECT payload FROM decisions WHERE ts LIKE ?", (day + "%",))][-12:],
            "actualites_fortes": db.query("SELECT ts, source, title, impact, direction, tickers, comment FROM news WHERE ts LIKE ? AND impact IN ('fort','moyen') ORDER BY ts DESC LIMIT 25", (day + "%",)),
            "carnet": db.kv_get("carnet", [])[-15:],
            "stats_globales": stats(),
            "alertes": [r["msg"] for r in db.query("SELECT msg FROM log WHERE level IN ('error','warn') AND ts LIKE ? ORDER BY id DESC LIMIT 15", (day + "%",))],
            "cout_api_jour_usd": round(db.api_cost_today(), 3),
        }
        try:
            text = brain.daily_report(self.cfg, data)
        except Exception as e:
            text = f"# Compte rendu du {day}\n\n(Rédaction par l'IA impossible : {e})\n\n```json\n{json.dumps(data, ensure_ascii=False, indent=1, default=str)[:6000]}\n```"
        (config.REPORTS / f"{day}.md").write_text(text, encoding="utf-8")
        db.log("Rapporteur", f"Compte rendu du {day} enregistré.")
        start = float(self.cfg["capital_initial_eur"])
        self.notify(f"Rapport du {day} : {st['equity_eur']:.2f} €",
                    f"{(st['equity_eur'] / start - 1) * 100:+.1f} % depuis le départ. Le rapport complet est sur ton tableau de bord.", 3)
        self._agent("Rapporteur", "en veille", f"Rapport du {day}")


def stats():
    tr = db.query("SELECT * FROM trades ORDER BY closed_at")
    n = len(tr)
    wins = [t for t in tr if t["pnl_eur"] > 0]
    losses = [t for t in tr if t["pnl_eur"] <= 0]
    gp, gl = sum(t["pnl_eur"] for t in wins), -sum(t["pnl_eur"] for t in losses)
    eq = [r["equity_eur"] for r in db.query("SELECT equity_eur FROM equity ORDER BY ts")]
    peak, mdd = 0, 0
    for v in eq:
        peak = max(peak, v)
        mdd = max(mdd, (1 - v / peak) * 100 if peak else 0)
    tob_by_month = db.query("SELECT substr(ts,1,7) AS mois, ROUND(SUM(tob_eur),2) AS tob_eur, COUNT(*) AS ordres FROM orders "
                            "WHERE mode='ibkr' OR mode='alpaca' GROUP BY mois ORDER BY mois DESC")
    return {
        "trades": n, "taux_reussite_pct": round(len(wins) / n * 100, 1) if n else None,
        "gain_moyen_eur": round(gp / len(wins), 2) if wins else None,
        "perte_moyenne_eur": round(-gl / len(losses), 2) if losses else None,
        "profit_factor": round(gp / gl, 2) if gl else None,
        "esperance_R": round(sum(t["r_multiple"] for t in tr) / n, 2) if n else None,
        "pnl_total_eur": round(sum(t["pnl_eur"] for t in tr), 2),
        "frais_total_eur": round(sum((t["fees_eur"] or 0) + (t["tob_eur"] or 0) for t in tr), 2),
        "drawdown_max_pct": round(mdd, 2),
        "tob_a_declarer": tob_by_month,
        "cout_api_total_usd": round(sum(r["cost_usd"] for r in db.query("SELECT cost_usd FROM api_usage")), 2),
    }


