"""Ask 1: the signal check (research/signal.py) on the card at CLV weights 0.6, 0.9 and 1.0, unpaired. The paired
version on the same games is research/paired.py.

python -m research.clv_weight_check -> research/results/clv_weight_check.json
"""
import json
from pathlib import Path

from . import card, signal as sg, wf
from .report1 import summary

d = wf.load(); P = wf.prepare(d); src = d['sources']
prices = wf.Prices(d['mkt_prices'], d['markets'])
keys = ['markets','avg_push_pts','avg_line_move_pts','avg_line_move_se','win_minus_mid_pts','win_minus_mid_se','outcome_beta','outcome_beta_se','roi_all_at_ask_plus_fee','roi_se']
out = {}
for w in (0.6, 0.9, 1.0):
    prm = dict(wf.DEFAULT, clv_weight=w)
    cards, _ = card.walk(P, src, prices, prm, log=None)
    cards = card.settle(cards, d['markets'], prices)
    c = sg.one_side(cards)
    a = sg.analyse(c); b = sg.analyse(c[c['T'] >= sg.SPLIT])
    bets = card.first_bets(cards, lambda x: x['confidence'] >= 50)
    out[w] = {'all': {k: a.get(k) for k in keys}, 'days_61_90': {k: b.get(k) for k in keys}, 'conf50': summary(bets)}
    print(w, json.dumps(out[w]))
json.dump(out, open(Path(__file__).resolve().parent / 'results' / 'clv_weight_check.json', 'w'), indent=1)
