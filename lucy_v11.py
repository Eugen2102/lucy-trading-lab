"""V11: independent 15-minute forward paper lab. No broker or credentials."""
import copy
import math
import random
import statistics
from datetime import datetime, timezone

STEP = 900
LOOKBACK = 165
HORIZON = 3
REPLAYS = 10_000
START = 10_000.0
FEE = .004
SLIP = .001
BUY = (1 + FEE) * (1 + SLIP)
SELL = (1 - FEE) * (1 - SLIP)
MAX_TRADE_RISK = .005
MAX_POSITION = .10
MAX_EXPOSURE = .20
MAX_DAY_LOSS = .02
MAX_DAY_ENTRIES = 3
MIN_BLOCKS = 120
MIN_POSITIVE = .55


def valid_bar(row):
    _, o, h, l, c = row
    return all(math.isfinite(x) and x > 0 for x in (o, h, l, c)) and l <= min(o, c) <= max(o, c) <= h


def exit_at(bar, stop, target, age):
    """Conservative candle fill: gap through stop, stop before target if ambiguous."""
    _, o, h, l, c = bar
    if o <= stop:
        return o, "Stop (Eröffnung)"
    if o >= target:
        return target, "Ziel"
    if l <= stop:
        return stop, "Stop"
    if h >= target:
        return target, "Ziel"
    if age >= HORIZON:
        return c, "Zeitlimit"
    return None, None


def net_return(entry, exit_price):
    return exit_price * SELL / (entry * BUY) - 1


def block_outcomes(rows, stop_pct, target_pct):
    """All contiguous completed 3-bar scenarios, re-scaled to their own entry."""
    out = []
    for i in range(len(rows) - HORIZON + 1):
        entry = rows[i][1]
        for age, bar in enumerate(rows[i:i + HORIZON], 1):
            price, reason = exit_at(bar, entry * (1 - stop_pct), entry * (1 + target_pct), age)
            if price is not None:
                out.append((net_return(entry, price), reason))
                break
    return out


def metrics(outcomes):
    n = len(outcomes)
    if not n:
        return None
    returns = sorted(x[0] for x in outcomes)
    return {
        "positive": sum(v > 0 for v in returns) / n,
        "expected": statistics.fmean(returns),
        "p05": returns[int(.05 * (n - 1))],
        "target": sum(reason == "Ziel" for _, reason in outcomes) / n,
        "stop": sum(reason.startswith("Stop") for _, reason in outcomes) / n,
        "timeout": sum(reason == "Zeitlimit" for _, reason in outcomes) / n,
    }


def review(rows, forecast, vol, trend, symbol, boundary, simulate):
    # Current volatility determines a hypothetical plan, applied to all old
    # three-bar scenarios. This is a scenario distribution, not an OOS backtest.
    stop = min(.06, max(.012, 3 * vol))
    target = 1.5 * stop
    blocks = block_outcomes(rows[-LOOKBACK:], stop, target)
    exact = metrics(blocks)
    reason = (
        "Modelltrend nicht positiv" if trend <= 0 else
        "Prognose deckt Modellkosten nicht" if forecast <= 1 - SELL / BUY else
        "Zu wenige historische Blöcke" if len(blocks) < MIN_BLOCKS else
        "Historischer Netto-Erwartungswert nicht positiv" if exact["expected"] <= 0 else
        "Historischer Netto-Gewinnanteil unter 55 %" if exact["positive"] < MIN_POSITIVE else
        "Freigegeben für Risikoprüfung"
    )
    result = dict(coin=symbol, score=forecast, stop=stop, target=target,
                  blocks=len(blocks), historical=exact, allowed=reason.startswith("Freigegeben"),
                  reason=reason)
    if simulate and blocks:
        rng = random.Random(f"lucy-v11:{symbol}:{boundary}")
        result["simulation"] = metrics([rng.choice(blocks) for _ in range(REPLAYS)])
        result["replays"] = REPLAYS
    return result


def plans(ohlc, forecasts, i, boundary, simulate=False):
    ranks = sorted(ohlc, key=lambda k: (-statistics.median(forecasts[k][i][0].values()), k))
    result = []
    for k in ranks[:3]:
        r = forecasts[k][i]
        result.append(review(ohlc[k][max(0, i - LOOKBACK):i], statistics.median(r[0].values()),
                             r[3], r[2], k, boundary, simulate))
    return result


def utc_day(t):
    return datetime.fromtimestamp(t, timezone.utc).date().isoformat()


def fresh(now, boundary):
    return dict(cash=START, positions={}, path=[START], dates=[], peak=START, dd=0.,
                cost=0., orders=0, log=[], launch=now, first=((now + STEP - 1) // STEP) * STEP,
                end=boundary, next=[], day=None, day_start=START, day_entries=0,
                day_blocked=False, decisions=[], market_reviews=[], count=0)


def equity(a, prices):
    return a["cash"] + sum(p["qty"] * prices[k] for k, p in a["positions"].items())


def close(a, k, price, reason, t):
    p = a["positions"].pop(k)
    gross = p["qty"] * price
    received = gross * SELL
    a["cash"] += received
    a["cost"] += gross - received
    a["orders"] += 1
    a["log"].append([t, k, reason, round(received, 4), round(received - p["budget"], 4)])


def step(a, candles, t):
    """Advance exactly one completed bar. Entries use only the preceding plan."""
    opens = {k: b[1] for k, b in candles.items()}
    closes = {k: b[4] for k, b in candles.items()}
    if any(k not in candles for k in a["positions"]):
        raise ValueError("Kurslücke bei offener V11-Position")
    open_equity = equity(a, opens)
    day = utc_day(t)
    if a["day"] != day:
        a.update(day=day, day_start=open_equity, day_entries=0, day_blocked=False)
    if open_equity <= a["day_start"] * (1 - MAX_DAY_LOSS):
        a["day_blocked"] = True
    # Check opening equity before placing new positions; no intrabar hindsight.
    decisions = []
    for r in a["next"]:
        k = r["coin"]
        if not r["allowed"]:
            decisions.append([k, r["reason"]])
            continue
        if k not in candles:
            decisions.append([k, "Keine vollständigen Kurse"])
            continue
        if k in a["positions"]:
            decisions.append([k, "Position bereits offen"])
            continue
        if a["day_blocked"] or a["day_entries"] >= MAX_DAY_ENTRIES:
            decisions.append([k, "Tagesrisikolimit"])
            continue
        if len(a["positions"]) >= 2:
            decisions.append([k, "Maximal zwei Positionen"])
            continue
        value = equity(a, opens)
        exposure = sum(p["qty"] * opens[s] for s, p in a["positions"].items())
        stop_loss = -net_return(1., 1. - r["stop"])
        budget = min(a["cash"], value * MAX_POSITION, max(0., value * MAX_EXPOSURE - exposure),
                     MAX_TRADE_RISK * value / stop_loss)
        if budget < 5:
            decisions.append([k, "Kapital-/Risikogrenze"])
            continue
        p = opens[k]
        qty = budget / (p * BUY)
        a["positions"][k] = dict(qty=qty, entry=p, budget=budget, stop=p * (1 - r["stop"]),
                                  target=p * (1 + r["target"]), age=0)
        a["cash"] -= budget
        a["cost"] += budget - qty * p
        a["orders"] += 1
        a["day_entries"] += 1
        a["log"].append([t, k, "Kauf", round(budget, 4), None])
        decisions.append([k, "Virtuell gekauft"])
    for k, p in list(a["positions"].items()):
        p["age"] += 1
        price, reason = exit_at(candles[k], p["stop"], p["target"], p["age"])
        if price is not None:
            close(a, k, price, reason, t)
    value = equity(a, closes)
    if value <= a["day_start"] * (1 - MAX_DAY_LOSS):
        a["day_blocked"] = True
    a["peak"] = max(a["peak"], value)
    a["dd"] = max(a["dd"], 1 - value / a["peak"])
    a["path"] = (a["path"] + [value])[-501:]
    a["dates"] = (a["dates"] + [t + STEP])[-500:]
    a["log"] = a["log"][-100:]
    a["decisions"] = decisions
    a["count"] += 1


def update(ohlc, forecasts, saved, now, boundary):
    """Reuse the baseline's already-fetched 15m candles. Never reset existing state."""
    if not ohlc:
        raise ValueError("Keine V11-Kurse")
    length = len(next(iter(ohlc.values())))
    start = boundary - length * STEP
    for k, bars in ohlc.items():
        if len(bars) != length or any(row[0] != start + i * STEP or not valid_bar(row)
                                       for i, row in enumerate(bars)):
            raise ValueError("Ungültige V11-Kursreihe: " + k)
    a = copy.deepcopy(saved) if saved else fresh(now, boundary)
    if a["end"] > boundary or (a["end"] - start) % STEP:
        raise ValueError("V11-Depotzeit inkonsistent")
    idx = (a["end"] - start) // STEP
    if idx < LOOKBACK:
        raise ValueError("V11-Archivlücke – Depot pausiert")
    for i in range(idx, length):
        t = start + i * STEP
        if t >= a["first"]:
            step(a, {k: b[i] for k, b in ohlc.items()}, t)
        a["next"] = plans(ohlc, forecasts, i + 1, t + STEP)
    a["end"] = boundary
    a["market_reviews"] = plans(ohlc, forecasts, length, boundary, simulate=True)
    a["next"] = [{k: v for k, v in r.items() if k not in ("simulation", "replays")}
                 for r in a["market_reviews"]]
    return a
