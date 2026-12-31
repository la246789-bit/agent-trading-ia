"""Configuration : valeurs par défaut ci-dessous, surchargées par config.json (modifiable depuis GitHub).

Les clés secrètes ne sont JAMAIS dans les fichiers : elles viennent des « secrets » GitHub
(variables d'environnement ANTHROPIC_API_KEY, FINNHUB_KEY, NTFY_TOPIC).
"""
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("TA_DATA", ROOT / "data"))
REPORTS = DATA / "rapports"
DATA.mkdir(parents=True, exist_ok=True)
REPORTS.mkdir(exist_ok=True)
CONFIG_FILE = ROOT / "config.json"

DEFAULTS = {
    "mode": "simulation",  # seul mode possible dans le cloud : argent fictif, prix réels
    "capital_initial_eur": 200.0,
    # Claude
    "modele": "claude-opus-5-5",
    "effort": "medium",
    "modele_traduction": "claude-haiku-5-5",
    "traduction_fr": True,
    "budget_api_jour_usd": 4.0,
    "strategie": "momentum_actualite",
    # Rythme (le cloud se réveille environ toutes les 20 minutes pendant la séance)
    "intervalle_minutes": 20,
    "intervalle_plein_minutes": 60,  # quand toutes les positions sont prises, analyse moins souvent
    "mode_reactif": True,
    "pause_reactif_minutes": 3,
    "analyses_reactives_max_jour": 15,
    "analyses_reactives_max_jour_plein": 4,  # portefeuille plein : seulement pour les actions détenues
    "sessions": [
        {"nom": "Wall Street", "debut": "09:30", "fin": "16:00", "jours": [0, 1, 2, 3, 4], "fuseau": "America/New_York"},
    ],
    # Règles de risque (appliquées par le code, l'IA ne peut pas les contourner)
    "risque_par_trade_pct": 2.0,
    "positions_max": 2,
    "taille_min_position_eur": 80.0,
    "taille_max_position_pct": 60.0,
    "trades_max_par_jour": 2,
    "perte_max_jour_pct": 5.0,
    "drawdown_max_pct": 25.0,
    "rr_minimum": 2.0,
    "conviction_minimum": 65,
    "filtre_tendance": True,
    # Stratégie de simulation (issue du backtest sur 10 ans ; en argent réel, les règles ci-dessus s'appliquent)
    "sim_positions_max": 3,
    "sim_taille_min_position_eur": 20.0,
    "sim_trades_max_par_jour": 3,
    "sim_stop_atr": 6.0,
    "sim_sortie_objectif": False,
    "sim_duree_max_jours_bourse": 60,
    "sim_rr_controle": False,
    "sim_conviction_minimum": 55,
    "sim_filtre_tendance": False,
    "sim_vente_ia_seulement_sur_actu": True,
    # Améliorations issues du backtest du 31/12/2026
    "sim_filtre_marche": True,  # pas de nouvel achat quand le S&P 500 est sous sa moyenne 200 jours
    "sim_part_sp500_pct": 50,  # part du capital gardée sur le S&P 500 (socle), le reste est tradé par l'IA
    # Frais (identiques à Interactive Brokers + taxe belge)
    "frais_par_ordre_eur": 0.35,
    "tob_pct": 0.35,
    "glissement_pct": 0.05,
}

SECRET_ENV = {"anthropic_api_key": "ANTHROPIC_API_KEY", "finnhub_key": "FINNHUB_KEY", "ntfy_topic": "NTFY_TOPIC"}


def load() -> dict:
    cfg = dict(DEFAULTS)
    if CONFIG_FILE.exists():
        try:
            user = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            cfg.update({k: v for k, v in user.items() if k in DEFAULTS})
        except Exception as e:
            print(f"config.json illisible, valeurs par défaut utilisées : {e}")
    for k, env in SECRET_ENV.items():
        cfg[k] = os.environ.get(env, "").strip()
    cfg["mode"] = "simulation"
    return cfg


def sim_value(cfg, key):
    """Valeur d'une règle : version simulation si elle existe et qu'on est en simulation."""
    if cfg["mode"] == "simulation" and ("sim_" + key) in cfg:
        return cfg["sim_" + key]
    return cfg[key]
