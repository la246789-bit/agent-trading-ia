"""Tableau de bord lisible sur iPad et téléphone : un fichier TABLEAU.md + un graphique SVG, mis à jour à chaque passage."""
import json
from datetime import datetime

from . import config, db, market
from .engine import stats

SPY_KEY = "spy_depart"


def _svg(points, spy_points, start):
    w, h, pad = 720, 260, 34
    if len(points) < 2:
        return f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}"><rect width="100%" height="100%" fill="#0f1720"/><text x="20" y="40" fill="#cbd5e1" font-family="sans-serif">Courbe disponible après quelques passages</text></svg>'
    vals = [v for _, v in points] + [v for _, v in spy_points] + [start]
    lo, hi = min(vals), max(vals)
    if hi - lo < 1:
        hi, lo = hi + 0.5, lo - 0.5
    t0, t1 = points[0][0], points[-1][0]
    span = max((t1 - t0).total_seconds(), 1)

    def xy(t, v):
        return pad + (w - 2 * pad) * (t - t0).total_seconds() / span, h - pad - (h - 2 * pad) * (v - lo) / (hi - lo)

    def path(pts):
        return " ".join(("M" if i == 0 else "L") + f"{x:.1f},{y:.1f}" for i, (x, y) in enumerate(xy(t, v) for t, v in pts))

    yb = xy(t0, start)[1]
    color = "#34d399" if points[-1][1] >= start else "#f87171"
    spy = f'<path d="{path(spy_points)}" fill="none" stroke="#94a3b8" stroke-width="1.5" stroke-dasharray="5 4"/>' if len(spy_points) > 1 else ""
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">
<rect width="100%" height="100%" rx="14" fill="#0f1720"/>
<line x1="{pad}" y1="{yb:.1f}" x2="{w - pad}" y2="{yb:.1f}" stroke="#334155" stroke-dasharray="3 3"/>
<text x="{pad}" y="{yb - 6:.1f}" fill="#64748b" font-size="11" font-family="sans-serif">départ {start:.0f} €</text>
{spy}<path d="{path(points)}" fill="none" stroke="{color}" stroke-width="2.5"/>
<text x="{pad}" y="20" fill="#e2e8f0" font-size="13" font-family="sans-serif">Ton portefeuille (trait plein) · S&amp;P 500 au même départ (pointillés)</text>
<text x="{w - pad}" y="{h - 10}" fill="#64748b" font-size="11" text-anchor="end" font-family="sans-serif">{t1:%d/%m %H:%M}</text>
<text x="{pad}" y="{h - 10}" fill="#64748b" font-size="11" font-family="sans-serif">{t0:%d/%m}</text>
</svg>'''


def _eur(v):
    return f"{v:,.2f} €".replace(",", " ").replace(".", ",")


def build(engine, out_dir):
    cfg = engine.cfg
    st = engine.last_pf or engine.portfolio()
    start = float(cfg["capital_initial_eur"])
    eq = st["equity_eur"]
    # S&P 500 (SPY) converti en euros, sur la même période, pour comparer honnêtement
    spy_ref = db.kv_get(SPY_KEY)
    spy_now = None
    try:
        spy_now = market.last_prices(["SPY"]).get("SPY")
        if spy_now and not spy_ref and db.kv_get("spy_depart_date"):
            # départ réel de la simulation (1er décembre 2026) : cours historique du S&P 500 et de l'euro ce jour-là
            import yfinance as yf
            day = db.kv_get("spy_depart_date")
            px = yf.download("SPY", start=day, period="5d", progress=False, auto_adjust=True)["Close"].dropna()
            f = yf.download("EURUSD=X", start=day, period="5d", progress=False)["Close"].dropna()
            spy_ref = {"px": float(px.iloc[0].item() if hasattr(px.iloc[0], "item") else px.iloc[0]),
                       "fx": float(f.iloc[0].item() if hasattr(f.iloc[0], "item") else f.iloc[0])}
            db.kv_set(SPY_KEY, spy_ref)
        if spy_now and not spy_ref:
            spy_ref = {"px": spy_now, "fx": st["eurusd"]}
            db.kv_set(SPY_KEY, spy_ref)
    except Exception:
        pass
    spy_pct = ((spy_now / st["eurusd"]) / (spy_ref["px"] / spy_ref["fx"]) - 1) * 100 if (spy_now and spy_ref) else None
    if spy_pct is not None:
        db.execute("INSERT INTO kv (k, v) VALUES (?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                   ("spy_courbe", json.dumps((db.kv_get("spy_courbe", []) + [[db.now(), spy_pct]])[-3000:])))
    rows = db.query("SELECT ts, equity_eur FROM equity ORDER BY ts")
    pts = [(datetime.fromisoformat(r["ts"]), r["equity_eur"]) for r in rows]
    if len(pts) > 600:
        step = len(pts) // 600 + 1
        pts = pts[::step] + [pts[-1]]
    spy_pts = [(datetime.fromisoformat(t), start * (1 + p / 100)) for t, p in db.kv_get("spy_courbe", [])]
    if pts:
        spy_pts = [p for p in spy_pts if p[0] >= pts[0][0]]
    (out_dir / "courbe.svg").write_text(_svg(pts, spy_pts, start), encoding="utf-8")

    sess = engine.in_session()
    trend = market.market_trend_ok()
    halted = db.kv_get("halted_reason")
    s = stats()
    L = []
    L.append("# 📈 Agent Trading IA : tableau de bord\n")
    L.append(f"_Mis à jour le {datetime.now():%d/%m/%Y à %H:%M} (heure de Bruxelles) · mode **simulation** (argent fictif, prix réels)_\n")
    state = f"🟢 Bourse ouverte jusqu'à {sess['fin_locale']}" if sess else "🌙 Bourse fermée : les agents reprennent à la prochaine séance"
    if halted:
        state = f"⛔ Arrêt de sécurité : {halted}"
    L.append(f"**{state}**  \nFiltre de marché : {'✅ achats autorisés (S&P 500 au-dessus de sa moyenne 200 jours)' if trend else '⏸️ achats suspendus (S&P 500 sous sa moyenne 200 jours)'}\n")
    L.append("## Mon compte\n")
    L.append("| Valeur totale | Depuis le départ | S&P 500 même période | Liquidités | Coût IA aujourd'hui |")
    L.append("|---|---|---|---|---|")
    spy_txt = f"{spy_pct:+.1f} %" if spy_pct is not None else "–"
    L.append(f"| **{_eur(eq)}** | {eq - start:+.2f} € ({(eq / start - 1) * 100:+.1f} %) | {spy_txt} | {_eur(st['cash_eur'])} | {db.api_cost_today():.2f} $ / {cfg['budget_api_jour_usd']} $ |\n")
    L.append("![Courbe du portefeuille](courbe.svg)\n")
    L.append("## Positions ouvertes\n")
    if st["positions"]:
        L.append("| Action | Achat | Cours | Résultat | Stop | Vente prévue | Pourquoi |")
        L.append("|---|---|---|---|---|---|---|")
        for p in st["positions"]:
            if p["ticker"] == market.CORE:
                L.append(f"| **S&P 500 (socle)** | {p['entry_usd']:.2f} $ | {p['prix_usd']:.2f} $ | {p['pnl_eur']:+.2f} € ({p['pnl_pct']:+.1f} %) | – | gardé | Socle : la moitié du capital suit tout le marché |")
                continue
            opened = datetime.fromisoformat(p["opened_at"])
            left = int(cfg["sim_duree_max_jours_bourse"]) - market.trading_days_between(opened, datetime.now())
            L.append(f"| **[{p['ticker']}](https://www.tradingview.com/chart/?symbol={p['ticker']})** | {p['entry_usd']:.2f} $ | {p['prix_usd']:.2f} $ | {p['pnl_eur']:+.2f} € ({p['pnl_pct']:+.1f} %) "
                     f"| {p['stop_usd']:.2f} $ | dans {max(left, 0)} séances | {(p['thesis'] or '')[:140].replace('|', '/')} |")
    else:
        L.append("_Aucune position : tout est en liquidités._")
    L.append("")
    last = db.query("SELECT ts, payload FROM decisions ORDER BY id DESC LIMIT 1")
    if last:
        d = json.loads(last[0]["payload"])
        L.append(f"## Dernière analyse de l'IA ({last[0]['ts'][8:10]}/{last[0]['ts'][5:7]} {last[0]['ts'][11:16]})\n")
        L.append(f"> {d.get('resume', '')}\n")
        for x in d.get("decisions", [])[:6]:
            L.append(f"- **{x['action']} {x['ticker']}** (conviction {x['conviction']}) : {x.get('verdict', '')}. {x['these'][:160]}")
        L.append("")
    L.append("## Derniers ordres\n")
    orders = db.query("SELECT * FROM orders ORDER BY id DESC LIMIT 8")
    if orders:
        L.append("| Date | Ordre | Action | Montant | Frais + taxe | Raison |")
        L.append("|---|---|---|---|---|---|")
        for o in orders:
            side = "🟢 Achat" if o["side"] == "BUY" else "🔴 Vente"
            L.append(f"| {o['ts'][8:10]}/{o['ts'][5:7]} {o['ts'][11:16]} | {side} | {o['ticker']} | {_eur(o['value_eur'])} "
                     f"| {(o['fees_eur'] or 0) + (o['tob_eur'] or 0):.2f} € | {(o['note'] or '')[:90].replace('|', '/')} |")
    else:
        L.append("_Aucun ordre pour l'instant._")
    L.append("")
    L.append("## Actualités qui comptent (traduites)\n")
    for n in db.query("SELECT * FROM news WHERE impact IN ('fort','moyen') ORDER BY ts DESC LIMIT 8"):
        arrow = {"hausse": "⬆️", "baisse": "⬇️"}.get(n["direction"], "↔️")
        L.append(f"- {arrow} **{(n['title_fr'] or n['title'])}** ({n['ts'][8:10]}/{n['ts'][5:7]}) {('· ' + n['tickers']) if n['tickers'] else ''}  \n  _{(n['comment'] or '')[:200]}_")
    L.append("")
    L.append("## Bilan\n")
    L.append(f"- Trades clôturés : {s['trades']} · réussite : {s['taux_reussite_pct'] if s['taux_reussite_pct'] is not None else '–'} % · résultat : {s['pnl_total_eur']:+.2f} €")
    L.append(f"- Frais et taxes payés : {s['frais_total_eur']:.2f} € · coût total de l'IA : {s['cout_api_total_usd']:.2f} $")
    reports = sorted(config.REPORTS.glob("*.md"), reverse=True)[:5]
    if reports:
        L.append("\n## Comptes rendus quotidiens\n")
        for r in reports:
            L.append(f"- [{r.stem}](rapports/{r.name})")
    L.append("\n---\n_Les agents tournent seuls sur GitHub. Pour lancer une analyse, un rapport ou tout vendre : onglet **Actions** → **Agent trading** → **Run workflow**._")
    (out_dir / "TABLEAU.md").write_text("\n".join(L), encoding="utf-8")
    (out_dir / "README.md").write_text("\n".join(L), encoding="utf-8")
