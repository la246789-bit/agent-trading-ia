exec(open("bt.py").read().split("configs = {")[0])
s = C["SPY"]/fx; 
for y in range(2014,2027):
    x = s[str(y)]; print(y, round((x.iloc[-1]/x.iloc[0]-1)*100,1), "DD", round(((1-x/x.cummax()).max())*100,1))
configs = {
 "B. actuelle + filtre marché": dict(rule="base", regime=True),
 "B2. B, 5 positions": dict(rule="base", regime=True, n=5, max_buys=5),
 "B3. B, stop 4ATR": dict(rule="base", regime=True, stop_atr=4),
 "B4. B, durée 40j": dict(rule="base", regime=True, hold=40),
 "J. 50% S&P500 + 50% B": dict(rule="base", regime=True, core=0.5),
 "K. 70% S&P500 + 30% B (1 pos)": dict(rule="base", regime=True, core=0.7, n=1),
}
for name, kw in configs.items():
    a = run("2014-01-01","2022-12-31", **kw); b = run("2023-01-01","2026-12-30", **kw)
    print(f"{name:32s} | 14-22: {a['cagr']:>5}% DD {a['mdd']}% | 23-26: {b['cagr']:>5}% (SPY {b['spy']}) DD {b['mdd']}% | {b['trades_per_month']} ord/mois frais {b['costs_per_year']}€/an", flush=True)
