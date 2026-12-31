import sys, yfinance as yf, pandas as pd
sys.path.insert(0,'../..')
from app.market import TICKERS
t = TICKERS + ["SPY","EURUSD=X"]
d = yf.download(t, start="2013-01-01", end="2026-12-31", auto_adjust=True, progress=False, group_by="ticker", threads=True)
d.to_pickle("data.pkl")
print(d.shape, d.index[0], d.index[-1])
print([x for x in t if d[x]["Close"].dropna().empty])
