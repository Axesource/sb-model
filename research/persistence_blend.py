"""Ask 1, wallet level: how should the rating weigh its CLV part against its results part to predict a wallet's CLV
over days 61-90 from days 1-60? A regression of next-30-day CLV on the two parts, the best weight by rank
correlation and by the top 100 wallets' CLV (with a bootstrap), and empirical-Bayes shrinkage constants.
It pointed to 90/10; the card-level paired check (research/paired.py) then kept 60/40.

python -m research.persistence_blend -> research/results/persistence_blend.json
"""
import json
from pathlib import Path

import numpy as np
import pandas as pd

from . import wf
from .report1 import END, SPLIT

d = wf.load(); P = wf.prepare(d); src = d['sources']
out = {}
def setup(train_start=None, prm=None):
    prm = prm or dict(wf.DEFAULT)
    tr = P[P.gs < SPLIT]
    if train_start: tr = tr[tr.gs >= train_start]
    sc = wf.score_asof(tr, src, SPLIT, prm, future=P)
    te = P[(P.gs >= SPLIT) & (P.gs < END) & (P.kind_bf == 'ok') & P.lag_clv_bf.notna()]
    g = te.groupby('wallet_id').lag_clv_bf
    fut = pd.DataFrame({'y': g.mean(), 'n_test': g.size()})
    j = sc.join(fut, how='inner')
    j = j[(j.n >= 20) & (j.n_test >= 20) & (j.role != 'excluded')]
    return sc, j
for tag, ts in [('days_1_60', None), ('five_min_data_only_oct14_nov9', int(pd.Timestamp('2026-10-14', tz='UTC').timestamp()))]:
    sc, j = setup(ts)
    # standardized regression of future CLV on the two rating parts (weighted by test bets)
    X = j[['clv_part', 'res_part']].astype(float)
    Xs = (X - X.mean()) / X.std()
    w = j.n_test.values.astype(float)
    A = np.column_stack([np.ones(len(Xs)), Xs.values])
    W = np.diag(w)
    beta = np.linalg.solve(A.T @ (A * w[:, None]), A.T @ (w * j.y.values))
    e = j.y.values - A @ beta
    # robust (HC1) SE
    XtWX_inv = np.linalg.inv(A.T @ (A * w[:, None]))
    meat = (A * (w * e)[:, None]).T @ (A * (w * e)[:, None])
    cov = XtWX_inv @ meat @ XtWX_inv * len(e) / (len(e) - 3)
    se = np.sqrt(np.diag(cov))
    # unstandardized: coefficients per point of each part
    raw_b = beta[1:] / X.std().values
    raw_se = se[1:] / X.std().values
    res = {'wallets': int(len(j)), 'std_coef_clv_part': round(beta[1], 4), 'se_clv': round(se[1], 4),
           'std_coef_res_part': round(beta[2], 4), 'se_res': round(se[2], 4),
           'per_point_clv_part': round(raw_b[0], 4), 'per_point_res_part': round(raw_b[1], 4),
           'implied_clv_weight': round(raw_b[0] / (raw_b[0] + raw_b[1]), 3) if raw_b[0] + raw_b[1] != 0 else None,
           'sd_clv_part': round(X.std().values[0], 3), 'sd_res_part': round(X.std().values[1], 3)}
    # bootstrap the best weight (Spearman and top-100 weighted CLV)
    rng = np.random.default_rng(1)
    ws = np.round(np.arange(0, 1.01, 0.1), 1)
    best_sp, best_top = [], []
    cp, rp, y, nt = j.clv_part.values, j.res_part.values, j.y.values, j.n_test.values
    for b in range(300):
        idx = rng.integers(0, len(j), len(j))
        sps, tops = [], []
        for wt in ws:
            r = wt * cp[idx] + (1 - wt) * rp[idx]
            sps.append(pd.Series(r).rank().corr(pd.Series(y[idx]).rank()))
            top = np.argsort(-r)[:100]
            tops.append(np.average(y[idx][top], weights=nt[idx][top]))
        best_sp.append(ws[int(np.nanargmax(sps))]); best_top.append(ws[int(np.argmax(tops))])
    res['bootstrap_best_w_spearman'] = pd.Series(best_sp).value_counts(normalize=True).sort_index().round(3).to_dict()
    res['bootstrap_best_w_top100'] = pd.Series(best_top).value_counts(normalize=True).sort_index().round(3).to_dict()
    grid = {}
    for wt in ws:
        r = wt * cp + (1 - wt) * rp
        top = np.argsort(-r)[:100]
        grid[str(wt)] = {'spearman': round(pd.Series(r).rank().corr(pd.Series(y).rank()), 4), 'top100_clv': round(float(np.average(y[top], weights=nt[top])), 3)}
    res['grid'] = grid
    # EB shrinkage estimate for CLV (wallets with 20+ train CLV bets)
    mu, k = wf.eb_prior(sc['lag_clv'], sc['n'], sc['sd'])
    res['eb_clv_mean'] = round(mu, 3); res['eb_clv_k'] = round(k, 1)
    S = P[(P.gs < SPLIT) & (P.kind_bf == 'ok') & P.settled]
    if ts: S = S[S.gs >= ts]
    S = S.assign(ps=100 * S.pnl / S.buy_shares)
    gs_ = S.groupby('wallet_id').ps
    mu_r, k_r = wf.eb_prior(gs_.mean(), gs_.size(), gs_.std())
    res['eb_results_mean'] = round(mu_r, 3); res['eb_results_k'] = round(k_r, 1)
    out[tag] = res
    print(tag, json.dumps(res))
json.dump(out, open(Path(__file__).resolve().parent / 'results' / 'persistence_blend.json', 'w'), indent=1)
