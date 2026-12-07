"""Single-asset, long/cash daily research. Portfolio values are relative to initial capital."""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import asdict, dataclass
from math import isfinite, sqrt
from statistics import mean, stdev

from .data import iso_day

DEFAULT_WINDOWS = ((5, 20), (10, 40), (20, 60))
HORIZONS = (1, 5, 20)


@dataclass(frozen=True)
class Costs:
    commission_bps: float = 3.0
    sell_tax_bps: float = 5.0
    slippage_bps: float = 5.0

    def __post_init__(self):
        for rate in asdict(self).values():
            if not isfinite(rate) or not 0 <= rate < 10000:
                raise ValueError("成本参数必须为 0 到 10000 之间的有限基点数")
        if self.commission_bps + self.sell_tax_bps >= 10000:
            raise ValueError("卖出总费率必须小于 100%")


def targets(stock, fast, slow):
    if not 0 < fast < slow:
        raise ValueError("均线周期须满足 0 < 快线 < 慢线")
    history = []
    result = {}
    previous_day = None
    for day, bar in stock.items():
        if bar.volume == 0:
            continue
        if len(history) >= slow:
            long = sum(history[-fast:]) / fast > sum(history[-slow:]) / slow
            result[day] = (long, previous_day)
        history.append(bar.close)
        previous_day = day
    return result


def simulate(days, stock, signals, costs):
    """None selects buy-and-hold. A signal belongs to the previous traded close."""
    cash, units, mark = 1.0, 0.0, 0.0
    points, trades = [], []
    fee = costs.commission_bps / 10000
    tax = costs.sell_tax_bps / 10000
    slip = costs.slippage_bps / 10000
    for day in days:
        bar = stock.get(day)
        if bar and bar.volume > 0:
            if signals is None:
                enter, signal_day = True, None
            else:
                enter, signal_day = signals.get(day, (False, None))
            if enter != bool(units):
                price = bar.open * (1 + slip if enter else 1 - slip)
                if enter:
                    units = cash / (price * (1 + fee))
                    size = units
                    charge = size * price * fee
                    cash = 0.0
                else:
                    size = units
                    charge = size * price * (fee + tax)
                    cash = size * price - charge
                    units = 0.0
                trades.append({"day": day, "signal_day": signal_day, "side": "买入" if enter else "卖出",
                               "open": bar.open, "fill": price, "fee_nav": charge,
                               "slippage_nav": size * abs(price - bar.open)})
            mark = bar.close
        points.append({"day": day, "nav": cash + units * mark, "held": bool(units)})
    return points, trades


def metrics(values):
    last, peak, worst = 1.0, 1.0, 0.0
    returns = []
    for nav in values:
        returns.append(nav / last - 1)
        peak = max(peak, nav)
        worst = min(worst, nav / peak - 1)
        last = nav
    sigma = stdev(returns) if len(returns) > 1 else 0
    return {"total": last - 1, "max_drawdown": worst, "volatility": sigma * sqrt(252),
            "sharpe": mean(returns) / sigma * sqrt(252) if sigma > 1e-12 else None}


def event_study(snapshot, days, test_start=None):
    # Each category counts a shared entry session only once, even for a stack of filings.
    by_category = defaultdict(lambda: defaultdict(dict))
    all_sessions = defaultdict(dict)
    baseline = defaultdict(dict)
    for idx, entry in enumerate(days):
        first = snapshot.stock.get(entry)
        if not first or first.volume <= 0:
            continue
        for horizon in HORIZONS:
            end_idx = idx + horizon - 1
            if end_idx < len(days):
                end = days[end_idx]
                last = snapshot.stock.get(end)
                if last and last.volume > 0:
                    baseline[horizon][entry] = (
                        last.close / first.open - snapshot.market[end].close / snapshot.market[entry].open
                    )
    records = []
    for notice in snapshot.notices:
        idx = bisect_right(days, notice.day)
        entry = days[idx] if idx < len(days) else None
        record = {**asdict(notice), "entry": entry, "excess": {}}
        for horizon in HORIZONS:
            value = baseline[horizon].get(entry)
            if value is not None:
                by_category[notice.category][horizon][entry] = value
                all_sessions[horizon][entry] = value
            record["excess"][str(horizon)] = value
        records.append(record)

    def aggregate(groups, since=None):
        out = {}
        for horizon in HORIZONS:
            values = [value for day, value in groups[horizon].items() if since is None or day >= since]
            out[str(horizon)] = {"n": len(values), "mean": mean(values) if values else None,
                                 "positive": sum(v > 0 for v in values) / len(values) if values else None}
        return out

    categories = sorted({n.category for n in snapshot.notices})
    def summary(since):
        return {"overall": aggregate(all_sessions, since), "baseline": aggregate(baseline, since),
                "groups": {name: aggregate(by_category[name], since) for name in categories}}

    return {"records": records, **summary(None), "out_of_sample": summary(test_start)}


def analyze(snapshot, digest, test_start=None, windows=DEFAULT_WINDOWS, costs=None, refit=63):
    costs = costs or Costs()
    if not windows:
        raise ValueError("至少需要一组均线周期")
    if refit < 0:
        raise ValueError("重新选参间隔必须为非负整数")
    days = list(snapshot.market)
    if len(days) < 4:
        raise ValueError("行情长度不足以划分训练期和测试期")
    cutoff = iso_day(test_start) if test_start else days[len(days) * 2 // 3]
    split = bisect_left(days, cutoff)
    candidates = {tuple(w): targets(snapshot.stock, *w) for w in windows}
    if any(not m for m in candidates.values()):
        raise ValueError("标的可交易日不足以预热最长均线")
    begin = bisect_left(days, max(min(m) for m in candidates.values()))
    if split - begin < 2 or len(days) - split < 2:
        raise ValueError("请调整样本外起始日或均线周期，训练和测试分别至少需要两个交易日")
    train, test = days[begin:split], days[split:]
    folds, selected = [], {}
    step = refit or len(test)
    for boundary in range(split, len(days), step):
        history = days[begin:boundary]
        forward = days[boundary:boundary + step]
        scores = []
        for (fast, slow), signals in candidates.items():
            points, fills = simulate(history, snapshot.stock, signals, costs)
            scores.append({"fast": fast, "slow": slow, "total": points[-1]["nav"] - 1, "fills": len(fills)})
        best = max(scores, key=lambda s: s["total"])
        chosen = (best["fast"], best["slow"])
        folds.append({"train_end": history[-1], "start": forward[0], "end": forward[-1],
                      "chosen": chosen, "scores": scores})
        for day in forward:
            if day in candidates[chosen]:
                selected[day] = candidates[chosen][day]
    points, trades = simulate(test, snapshot.stock, selected, costs)
    hold, _ = simulate(test, snapshot.stock, None, costs)
    peak = 1.0
    for row, passive in zip(points, hold):
        day = row["day"]
        row["hold"] = passive["nav"]
        row["index"] = snapshot.market[day].close / snapshot.market[test[0]].open
        peak = max(peak, row["nav"])
        row["drawdown"] = row["nav"] / peak - 1
    comparison = {key: metrics([p[key] for p in points]) for key in ("nav", "hold", "index")}
    return {"meta": snapshot.meta, "snapshot_sha256": digest, "model_version": 1,
            "counts": {"bars": len(snapshot.stock), "sessions": len(days), "notices": len(snapshot.notices),
                       "missing": sum(day not in snapshot.stock or snapshot.stock[day].volume == 0 for day in days)},
            "train": [train[0], train[-1]], "test": [test[0], test[-1]], "cutoff": cutoff,
            "costs": asdict(costs), "refit": refit, "folds": folds, "metrics": comparison,
            "curve": points, "trades": trades, "events": event_study(snapshot, days, test[0])}
