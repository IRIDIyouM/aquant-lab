"""Compare independently funded sleeves using the same benchmark and evaluation calendar."""
import csv
import io
from statistics import mean

from .research import metrics


def compare(reports):
    if len(reports) < 2:
        raise ValueError("组合至少需要两只不同股票的快照")
    reference = reports[0]
    calendar = [(p["day"], p["index"]) for p in reference["curve"]]
    symbols = set()
    rows = []
    for report in reports:
        symbol = report["meta"]["symbol"]
        if symbol in symbols:
            raise ValueError("组合包含重复标的 " + symbol)
        symbols.add(symbol)
        if (report["meta"]["benchmark"] != reference["meta"]["benchmark"] or
                [(p["day"], p["index"]) for p in report["curve"]] != calendar):
            raise ValueError("组合需要相同基准及完全对齐的样本外交易日和指数净值，请使用同区间快照")
        rows.append((symbol, report["metrics"], len(report["trades"]), report["snapshot_sha256"]))

    curve = []
    for points in zip(*(s["curve"] for s in reports)):
        curve.append({"day": points[0]["day"], "nav": mean(p["nav"] for p in points),
                      "hold": mean(p["hold"] for p in points), "index": points[0]["index"]})
    combined = {key: metrics([p[key] for p in curve]) for key in ("nav", "hold", "index")}
    rows.append(("等初始资金组合", combined, sum(len(s["trades"]) for s in reports), ""))
    return rows, curve


def csv_text(headers, rows):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(headers)
    writer.writerows(rows)
    return "\ufeff" + stream.getvalue()


def comparison_csv(reports, rows):
    first = reports[0]
    def line(row):
        name, stats, fills, digest = row
        strategy, hold, index = (stats[k] for k in ("nav", "hold", "index"))
        numbers = [strategy["total"], hold["total"], index["total"], strategy["total"] - index["total"],
                   strategy["max_drawdown"], strategy["volatility"]]
        return [name, first["meta"]["benchmark"], *first["test"], *[round(100*x, 5) for x in numbers],
                round(strategy["sharpe"], 5) if strategy["sharpe"] is not None else "", fills,
                first["refit"], first["costs"]["commission_bps"], first["costs"]["sell_tax_bps"],
                first["costs"]["slippage_bps"], " ".join("%d:%d" % (s["fast"], s["slow"]) for s in first["folds"][0]["scores"]), digest]
    return csv_text(["标的", "基准", "评估起始日", "评估末日", "策略收益(%)", "持股收益(%)", "指数收益(%)",
                     "相对指数(百分点)", "策略最大回撤(%)", "策略年化波动(%)", "策略夏普", "成交笔数",
                     "选参间隔(日)", "单边佣金(bp)", "卖侧税费(bp)", "单边滑点(bp)", "候选均线", "快照SHA256"],
                    map(line, rows))
