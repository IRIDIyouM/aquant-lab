"""Month-end ETF momentum experiment with a self-financing cash account."""
from bisect import bisect_left
from datetime import datetime
from itertools import permutations
from math import isfinite
from random import Random
from statistics import mean

from .research import metrics

MODELS = {"passive": "期初等权持有", "equal": "每月等权", "rank": "仅动量排名", "trend": "排名＋趋势过滤"}


def closing_marks(panel):
    marks = {}
    for symbol, series in panel.items():
        last = None
        values = []
        for bar in series:
            if bar is not None:
                last = bar.close
            values.append(last)
        marks[symbol] = values
    return marks


def score_month(marks, end, windows, picks):
    if end < max(windows):
        raise ValueError("评估前的预热历史不足，请将起始月后移或缩短观察窗口")
    scores = {s: {"returns": [], "ranks": []} for s in marks}
    for horizon in windows:
        moves = {}
        for s, series in marks.items():
            if series[end - horizon] is None or series[end] is None:
                raise ValueError(s + " 在信号窗口起点或终点没有历史估值")
            # Normalized and quoted prices should tie at the same precision.
            moves[s] = round(series[end] / series[end - horizon] - 1, 12)
        for s, value in moves.items():
            better = sum(other > value for other in moves.values())
            tied = sum(other == value for other in moves.values())
            scores[s]["returns"].append(value)
            scores[s]["ranks"].append(1 + better + (tied - 1) / 2)
    for row in scores.values():
        row["rank"] = mean(row["ranks"])
        row["votes"] = sum(value > 0 for value in row["returns"])
    leaders = sorted(scores, key=lambda s: (scores[s]["rank"], s))[:picks]
    ranking = {s: (1 / picks if s in leaders else 0) for s in marks}
    trend = {s: (w if scores[s]["votes"] > len(windows) / 2 else 0) for s, w in ranking.items()}
    return scores, ranking, trend


class Account:
    def __init__(self, symbols):
        self.units = dict.fromkeys(symbols, 0.0)
        self.cash = 1.0

    def nav(self, prices):
        return self.cash + sum(self.units[s] * prices[s] for s in self.units if self.units[s])

    def rebalance(self, prices, weights, rate):
        # Solve post-fee equity + fee on actual traded notional = pre-trade equity.
        holdings = {s: units * prices[s] for s, units in self.units.items()}
        before = self.cash + sum(holdings.values())

        def notional(equity):
            return sum(abs(equity * w - holdings[s]) for s, w in weights.items())

        if notional(before) <= before * 1e-14:
            return 0.0, 0.0
        lo, hi = 0.0, before
        for _ in range(50):
            mid = (lo + hi) / 2
            if mid + rate * notional(mid) > before:
                hi = mid
            else:
                lo = mid
        after = (lo + hi) / 2
        gross = notional(after)
        self.units = {s: after * w / prices[s] for s, w in weights.items()}
        self.cash = after * max(0.0, 1 - sum(weights.values()))
        return gross / before, gross * rate


def paired_interval(months, seed=2025, draws=2000):
    """Stationary bootstrap of paired monthly strategy-minus-equal returns."""
    diffs = [m["returns"]["trend"] - m["returns"]["equal"] for m in months]
    n = len(diffs)
    if n < 12:
        return None
    rng, averages = Random(seed), []
    for _ in range(draws):
        idx = rng.randrange(n)
        total = 0.0
        for _ in range(n):
            total += diffs[idx]
            idx = rng.randrange(n) if rng.random() < 1 / 3 else (idx + 1) % n
        averages.append(total / n)
    averages.sort()
    return {"mean": mean(diffs), "low": averages[int(.025 * draws)],
            "high": averages[int(.975 * draws) - 1], "months": n,
            "draws": draws, "mean_block_months": 3, "seed": seed}


def check_month(value):
    if datetime.strptime(value, "%Y-%m").strftime("%Y-%m") != value:
        raise ValueError("月份应为 YYYY-MM")
    return value


def permutation_check(days, panel, marks, months, actual, holdout, rate):
    """Reassign ETF names consistently over the whole path. Preserve planned cash and timing."""
    symbols = tuple(panel)
    index = {day: i for i, day in enumerate(days)}
    holdout_i = bisect_left(days, holdout)
    cutoff = holdout_i - 1
    events = {m["fill"]: m["weights"] for m in months if m["fill"]}
    checkpoints = sorted({index[d] for d in events} | {cutoff, len(days) - 1})
    values = []
    for perm in permutations(symbols):
        book = Account(symbols)
        base = 1.0
        for i in checkpoints:
            if days[i] in events:
                opens = {s: panel[s][i].open for s in symbols}
                original = events[days[i]]
                book.rebalance(opens, {dst: original[src] for src, dst in zip(symbols, perm)}, rate)
            if i == cutoff:
                base = book.nav({s: marks[s][i] for s in symbols})
        values.append(book.nav({s: marks[s][-1] for s in symbols}) / base - 1)
    values.sort()
    return {"count": len(values), "actual": actual, "higher": sum(x > actual + 1e-10 for x in values),
            "equal": sum(abs(x - actual) <= 1e-10 for x in values), "returns": values}


def evaluate(days, panel, start="2020-01", holdout="2024-01", windows=(21, 63, 126), picks=2, cost_bps=5):
    start, holdout = check_month(start), check_month(holdout)
    if not days or not days[0][:7] <= start < holdout <= days[-1][:7]:
        raise ValueError("起始月、留出月须在快照内，且起始月早于留出月")
    if not windows or min(windows) < 1 or len(set(windows)) != len(windows) or not 1 <= picks <= len(panel):
        raise ValueError("窗口必须为不同的正整数，持有数量应在 1 与标的数之间")
    if not isfinite(cost_bps) or not 0 <= cost_bps < 10000:
        raise ValueError("单边综合成本必须在 [0, 10000) bp 内")
    first = bisect_left(days, start)
    marks = closing_marks(panel)
    equal = dict.fromkeys(panel, 1 / len(panel))
    books = {name: Account(panel) for name in MODELS}
    nav = dict.fromkeys(books, 1.0)
    curve, months = [], []
    pending = None
    for i in range(first, len(days)):
        day = days[i]
        if i == first or days[i - 1][:7] != day[:7]:
            scores, ranking, trend = score_month(marks, i - 1, windows, picks)
            pending = {"equal": equal, "rank": ranking, "trend": trend}
            if not any(books["passive"].units.values()):
                pending["passive"] = equal
            base = nav.copy()
            monthly = {"month": day[:7], "signal": days[i - 1], "fill": None,
                       "scores": scores, "weights": trend, "cash": max(0.0, 1 - sum(trend.values())),
                       "turnover": dict.fromkeys(books, 0), "fees": dict.fromkeys(books, 0)}
            months.append(monthly)
        if pending and all(series[i] is not None for series in panel.values()):
            opens = {s: series[i].open for s, series in panel.items()}
            for name, weights in pending.items():
                turnover, fee = books[name].rebalance(opens, weights, cost_bps / 10000)
                monthly["turnover"][name], monthly["fees"][name] = turnover, fee
            monthly["fill"] = day
            pending = None
        prices = {s: series[i] for s, series in marks.items()}
        nav = {name: book.nav(prices) for name, book in books.items()}
        curve.append({"day": day, **nav})
        if i == len(days) - 1 or days[i + 1][:7] != day[:7]:
            monthly["returns"] = {name: nav[name] / base[name] - 1 for name in books}
    split = bisect_left([p["day"] for p in curve], holdout)
    if not 0 < split < len(curve):
        raise ValueError("留出月前后均需有评估数据")
    summaries = {}
    for phase, left, right in (("observation", 0, split), ("holdout", split, len(curve))):
        summaries[phase] = {}
        for name in books:
            initial = curve[left - 1][name] if left else 1.0
            summaries[phase][name] = metrics([r[name] / initial for r in curve[left:right]])
    return {"start": start, "holdout": holdout, "windows": list(windows), "picks": picks,
            "cost_bps": cost_bps, "curve": curve, "months": months, "metrics": summaries,
            "interval": paired_interval([m for m in months if m["month"] >= holdout]),
            "permutations": permutation_check(days, panel, marks, months, summaries["holdout"]["trend"]["total"],
                                              holdout, cost_bps / 10000)}
