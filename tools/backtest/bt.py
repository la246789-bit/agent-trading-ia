import sys, numpy as np, pandas as pd
sys.path.insert(0,'../..')
from app.market import TICKERS
d = pd.read_pickle("data.pkl")
C = pd.DataFrame({t: d[t]["Close"] for t in TICKERS+["SPY"]}).ffill()
H = pd.DataFrame({t: d[t]["High"] for t in TICKERS}).ffill()
L = pd.DataFrame({t: d[t]["Low"] for t in TICKERS}).ffill()
fx = d["EURUSD=X"]["Close"].reindex(C.index).ffill().bfill()
C = C[C.index.dayofweek<5]; H=H.reindex(C.index); L=L.reindex(C.index); fx=fx.reindex(C.index)
prev = C[TICKERS].shift()
tr = pd.concat([H-L, (H-prev).abs(), (L-prev).abs()]).groupby(level=0).max()
ATR = tr.rolling(14).mean()
SMA50 = C.rolling(50).mean(); SMA200 = C.rolling(200).mean()
HI20 = H.rolling(20).max()
R60 = C/C.shift(60)-1
MOM = C.shift(21)/C.shift(252)-1   # 12-1 mois
MOM6 = C.shift(21)/C.shift(126)-1
spy_ok = C["SPY"] > SMA200["SPY"]
FEE, TOB, SLIP = 0.35, 0.0035, 0.0005

def run(start, end, n=3, rule="base", stop_atr=6, hold=60, regime=False, rebalance=None, buffer=None, core=0.0, max_buys=3):
    dates = C.loc[start:end].index
    cash = 200.0*(1-core); core_units = None
    pos = {}  # t -> (qty, entry_px, stop, day_idx)
    eq = []; trades = 0; costs = 0.0
    for i, dt in enumerate(dates):
        f = fx[dt]
        if core and core_units is None:
            core_units = 200*core*f/(C.at[dt,"SPY"]*(1+SLIP)) ; costs += FEE+200*core*TOB; core_val0=0
        # exits
        def sell(t, px, why):
            nonlocal cash, trades, costs
            q = pos[t][0]; v = q*px*(1-SLIP)/f
            c = FEE + v*TOB; cash += v - c; costs += c; trades += 1; del pos[t]
        for t in list(pos):
            q, e, st, di = pos[t]
            lo = L.at[dt, t]; px = C.at[dt, t]
            if lo <= st: sell(t, min(st, C.at[dt,t]) if C.at[dt,t] < st else st, "stop")
            elif hold and i - di >= hold: sell(t, px, "time")
        is_reb = rebalance is None or (i % rebalance == 0)
        ok = (not regime) or spy_ok[dt]
        if regime and not spy_ok[dt] and pos and rebalance:
            for t in list(pos): sell(t, C.at[dt,t], "regime")
        if rule == "base":
            cand = [t for t in TICKERS if C.at[dt,t] > SMA50.at[dt,t] and C.at[dt,t] >= 0.98*HI20.at[dt,t] and not np.isnan(R60.at[dt,t])]
            cand.sort(key=lambda t: -R60.at[dt,t])
        else:
            m = (MOM if rule=="mom12" else MOM6).loc[dt, TICKERS].dropna()
            m = m[(C.loc[dt,TICKERS] > SMA50.loc[dt,TICKERS])[m.index]] if rule.endswith("f") or True else m
            cand = list(m.sort_values(ascending=False).index)
        if rebalance and is_reb:
            keep = set(cand[:(buffer or n)])
            for t in list(pos):
                if t not in keep: sell(t, C.at[dt,t], "reb")
        if ok and (is_reb or rebalance is None):
            equity = cash + sum(q*C.at[dt,t]/f for t,(q,_,_,_) in pos.items())
            buys = 0
            for t in cand:
                if len(pos) >= n or buys >= max_buys: break
                if t in pos: continue
                v = min(equity/n, cash - FEE) / (1+TOB+SLIP)
                if v < 20: break
                px = C.at[dt,t]*(1+SLIP); q = v*f/px
                c = FEE + v*TOB; cash -= v + c; costs += c; trades += 1; buys += 1
                pos[t] = (q, px, px - stop_atr*ATR.at[dt,t] if stop_atr else 0, i)
        val = cash + sum(q*C.at[dt,t]/f for t,(q,_,_,_) in pos.items())
        if core: val += core_units*C.at[dt,"SPY"]/f
        eq.append(val)
    eq = pd.Series(eq, index=dates)
    yrs = len(eq)/252
    cagr = (eq.iloc[-1]/200)**(1/yrs)-1
    mdd = (1-eq/eq.cummax()).max()
    spy = C.loc[dates,"SPY"]/fx[dates]; spy_c = (spy.iloc[-1]/spy.iloc[0])**(1/yrs)-1
    return dict(cagr=round(cagr*100,1), mdd=round(mdd*100,1), spy=round(spy_c*100,1), trades_per_month=round(trades/(yrs*12),1), costs_per_year=round(costs/yrs,1), final=round(eq.iloc[-1],1))

configs = {
 "A. actuelle (cassure 20j, stop 6ATR, 60j)": dict(rule="base"),
 "B. actuelle + filtre marché SPY>200j": dict(rule="base", regime=True),
 "C. momentum 12-1 top3, revue mensuelle": dict(rule="mom12", stop_atr=0, hold=0, rebalance=21),
 "D. C + filtre marché": dict(rule="mom12", stop_atr=0, hold=0, rebalance=21, regime=True),
 "E. C + marge (vend si sort du top 8)": dict(rule="mom12", stop_atr=0, hold=0, rebalance=21, buffer=8),
 "F. E + filtre marché": dict(rule="mom12", stop_atr=0, hold=0, rebalance=21, buffer=8, regime=True),
 "G. E + stop 6ATR": dict(rule="mom12", stop_atr=6, hold=0, rebalance=21, buffer=8),
 "H. momentum 6-1 top3 marge 8": dict(rule="mom6", stop_atr=0, hold=0, rebalance=21, buffer=8),
 "I. 50% S&P500 + 50% E": dict(rule="mom12", stop_atr=0, hold=0, rebalance=21, buffer=8, core=0.5),
}
import sys
for name, kw in configs.items():
    a = run("2014-01-01","2022-12-31", **kw); b = run("2023-01-01","2026-12-30", **kw)
    print(f"{name:45s} | 2014-22: {a['cagr']:>5}%/an (SPY {a['spy']}) DD {a['mdd']}% | 2023-26: {b['cagr']:>5}%/an (SPY {b['spy']}) DD {b['mdd']}% | {b['trades_per_month']} ordres/mois, frais {b['costs_per_year']} €/an", flush=True)
