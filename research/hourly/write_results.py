"""The tables of RESULTS.md and of the report, from what r2.py, r3.py and r4.py left. usage: write_results.py <out.md>"""
import json, sys

import pandas as pd

o = json.load(open("base.json"))
tune, test = pd.read_pickle("tune.pkl"), pd.read_pickle("test.pkl")
out = []
P = out.append
NAMES = {
    "bets50": "50 bets needed in the sport and bet type (now 20)", "bets100": "100 bets needed there",
    "prior100": "Shrink CLV with 100 prior bets (now 50)", "prior200": "Shrink CLV with 200 prior bets",
    "copyz1": "Copyable CLV 1 standard error above zero (now 1.96)", "copyz2.5": "Copyable CLV 2.5 standard errors above zero",
    "copyz3": "Copyable CLV 3 standard errors above zero", "tailz2.5": "Tail test at 2.5 standard errors (now 1.96)",
    "tailz3": "Tail test at 3 standard errors", "both2.5": "Both sides in at most 2.5% of markets (now 5%)",
    "sells5": "Early selling at most 5% (now 10%)", "sells20": "Early selling at most 20%", "day10": "At most 10 bets a day (now 20)",
    "day50": "At most 50 bets a day", "off:copyable": "No copyable CLV test", "off:busy": "No busy-wallet test",
    "off:both_often": "Both sides limit back to 10%", "off:outvoted": "No more-for-than-against test",
    "off:strict": "All four strict tests off", "off:size": "No usual-size test", "size2x": "Twice the usual size", "net2": "Two more tails for than against",
    "hrs>2": "At least 2 hours before the start", "hrs>6": "At least 6 hours before", "hrs>12": "At least 12 hours before",
    "hrs<6": "At most 6 hours before", "hrs<12": "At most 12 hours before", "no spreads": "No spreads", "no totals": "No totals",
    "moneyline": "Moneylines only", "no soccer": "No soccer", "esports": "Esports only",
    "cut cells": "Leave out sports and bet types that lost CLV", "px20-80": "Prices from 20c to 80c", "px<70": "Prices of 70c or less",
    "favs": "Favourites only", "dogs": "Underdogs only", "edge1": "Edge of 1% or more (now 0)", "edge2": "Edge of 2% or more",
    "edge3": "Edge of 3% or more", "edge5": "Edge of 5% or more", "edge<10": "Edge of 10% or less",
    "drop0": "No price drop allowed (now 5%)", "drop1": "Price drop of 1% at most", "drop3": "Price drop of 3% at most",
    "drop10": "Price drop of 10% at most", "only fallen": "Only when the price has fallen", "spread2": "Spread of 2c or less",
    "fresh1h": "A quote under an hour old", "mom>=0": "Price not falling over the last hour", "imb>0": "More buying than selling",
    "fair lagged": "Fair price from CLV after 10 minutes", "fair half mid": "Fair price halfway to the midpoint",
    "conf50": "Confidence of 50 or more", "conf55": "Confidence of 55 or more", "conf60": "Confidence of 60 or more",
    "flat100": "Flat $100 stakes", "kelly1/8": "An eighth of Kelly (now a quarter)", "kelly1/2": "Half Kelly", "min$25": "$25 minimum stake (now $50)",
    "cap300": "$300 a game (now $500)", "cap1000": "$1,000 a game", "bid-1c": "Buy 1c lower", "bid-2c": "Buy 2c lower",
    "bid+1c": "Buy 1c higher", "cancel3h": "Cancel after 3 hours", "cancel6h": "Cancel after 6 hours",
    "expire30m": "Cancel 30 minutes before the start", "expire60m": "Cancel 60 minutes before the start",
    "bettor3/day": "3 bets a day behind one bettor", "to noon": "Scans to noon only", "from noon": "Scans from noon only", "to 5pm": "No scans after 5 PM",
}
CHECKS = {
    "record": "Under 20 bets in the sport and bet type", "clv": "No CLV there", "both_sides": "Both sides in over 10% of markets",
    "sells": "Sells early too often", "both_here": "Holds both sides of this game", "size": "Under the bettor's usual size",
    "edge": "No edge left at the price", "price": "Price fell over 5%", "minimum": "Stake under $50", "copyable": "Strict: copyable CLV not clear of luck",
    "busy": "Strict: over 20 bets a day", "both_often": "Strict: both sides in over 5% of markets", "outvoted": "Strict: as many tails against as for",
}


ORDER = {"confb": ["<55", "55-64", "65-74", "75+"],
         "hrsb": ["<30m", "30-60m", "1-2h", "2-4h", "4-8h", "8-16h", "16h+"],
         "pxb": ["<35c", "35-50", "50-65", "65+"]}


def usd(v):
    return f"{'-' if v < 0 else '+'}${abs(v):,.0f}"


def pc(v, e=None, d=1):
    return "" if v is None or v != v else f"{v:+.{d}f}%" + (f" ±{e:.{d}f}" if e is not None and e == e else "")


def table(head, rows):
    P("| " + " | ".join(head) + " |")
    P("| " + " | ".join(["---"] * len(head)) + " |")
    out.extend("| " + " | ".join(r) + " |" for r in rows)
    P("")


FULL = ["", "Bets", "Filled", "W-L", "Profit", "ROI", "CLV", "Largest drawdown", "CLV, harsh count"]


def full(name, r):
    a, h = r["touch"], r["thru"]
    return [name, f"{a['bets']:,.0f}", f"{a['filled']:,.0f} ({a['fill']:.0f}%)", f"{a['W']:.0f}-{a['L']:.0f}", usd(a["pnl"]), pc(a["roi"], a["roi95"]),
            pc(a["clv"], a["clv95"], 2), usd(a["dd"]), pc(h["clv"], h["clv95"], 2)]


P("## The record\n")
table(FULL, [full(n, o[k]) for n, k in (
    ("Live rules, 90 days", "hourly|tracked|strict|90 days"), ("First 60 days", "hourly|tracked|strict|first 60"),
    ("Last 30 days", "hourly|tracked|strict|last 30"), ("Without the strict rule, 90 days", "hourly|tracked|base|90 days"),
    ("Old 13 scans, 90 days", "old13|tracked|strict|90 days"), ("Old 13 scans, last 30", "old13|tracked|strict|last 30"),
    ("On the hour, 8 AM to 9 PM, 90 days", "onhour|tracked|strict|90 days"),
    ("Every wallet on Polymarket, 90 days", "hourly|all|strict|90 days"), ("Every wallet, last 30", "hourly|all|strict|last 30"))])
for key, title in (("hour", "Scan"), ("sport", "Sport"), ("type", "Bet type"), ("confb", "Confidence"), ("edgeb", "Edge at the bet"),
                   ("hrsb", "Time before the start"), ("pxb", "Price"), ("wallet", "Wallet")):
    r = o["cuts"][key]
    if key == "hour":
        r = sorted(r, key=lambda z: float(z["k"]))
        lab = lambda k: f"{(int(float(k)) - 1) % 12 + 1}:50 {'AM' if float(k) < 12 else 'PM'}"
    else:
        lab = str
    if key in ORDER:
        r = sorted(r, key=lambda z: ORDER[key].index(z["k"]))
    shown = r[:20] if key == "wallet" else r
    P(f"## {title}" + (f" (the 20 with the most filled bets, of {len(r)})" if len(shown) < len(r) else "") + "\n")
    table([title, "Bets", "Filled", "W-L", "Profit", "ROI", "CLV", "CLV, harsh count"],
          [[lab(z["k"]), f"{z['bets']:.0f}", f"{z['filled']:.0f}", f"{z['W']:.0f}-{z['L']:.0f}", usd(z["pnl"]), pc(z["roi"], z["roi95"]),
            pc(z["clv"], z["clv95"], 2), pc(z["thru"], None, 2)] for z in shown])
P("## Bets that lost the most\n")
table(["Game", "Pick", "Price", "Stake lost", "CLV"],
      [[w["ev"], w["outcome"], f"{100 * w['bid']:.0f}c", f"${w['stake']:.0f}", pc(w["clv"])] for w in o["worst"]])
P("## Sides the rules blocked\n")
P("Each at a flat $100, had it been bought; the check named is the last one its best bettor failed.\n")
table(["Rule", "Would have filled", "W-L", "ROI", "CLV", "CLV, harsh count"],
      [[CHECKS[b["k"]], f"{b['filled']:,.0f}", f"{b['W']:,.0f}-{b['L']:,.0f}", pc(b["flat"], b["flat95"]), pc(b["clv"], b["clv95"], 2), pc(b["thru"], None, 2)]
       for b in o["blocked"]])
P("## Every change tried on the first 60 days\n")
P("Gains are against the live rules on the same days. A change went to the test when CLV and ROI were both higher, with 100 or\n"
  "more filled bets and no lower CLV on the harsh count.\n")
L = o["hourly|tracked|strict|first 60"]["touch"]
table(["Change", "Filled", "CLV", "CLV gain", "ROI", "Profit", "To the test"],
      [["Live rules", f"{L['filled']:.0f}", pc(L["clv"], None, 2), "", pc(L["roi"]), usd(L["pnl"]), ""]]
      + [[NAMES[r["name"]], f"{r.filled:.0f}", pc(r.clv, None, 2), f"{r.dclv:+.2f} ±{r.e95:.2f}", pc(r.roi), usd(r.pnl), "yes" if r.go else "no"]
         for _, r in tune.iterrows()])
P("## The test on the last 30 days\n")
table(["Change", "Filled", "CLV", "CLV gain", "ROI", "ROI gain", "CLV gain, every wallet", "Kept"],
      [[NAMES.get(r["name"], {"live": "Live rules"}.get(r["name"], r["name"].capitalize())), f"{r['test t n']:.0f}", pc(r["test t clv"], None, 2),
        "" if r["name"] == "live" else f"{r['test t d']:+.2f} ±{r['test t e']:.2f}", pc(r["test t roi"]), "" if r["name"] == "live" else f"{r['test t droi']:+.1f}",
        "" if r["name"] == "live" else f"{r['test a d']:+.2f}", "" if r["name"] == "live" else ("yes" if r["keep"] else "no")] for _, r in test.iterrows()])
open(sys.argv[1], "w").write("\n".join(out))
