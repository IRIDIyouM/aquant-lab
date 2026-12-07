"""Command line entry points for snapshot acquisition and offline research."""
import argparse
import json
import sys
from pathlib import Path

from .data import fetch_snapshot, read_snapshot, write_atomic
from .portfolio import compare, comparison_csv, csv_text
from .research import Costs, DEFAULT_WINDOWS, analyze
from .etf_data import FUNDS, export_returns, fetch_panel, load_panel
from .rotation import MODELS, evaluate

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "examples" / "visionox-2024-2025.json"
ETF_EXAMPLE = ROOT / "examples" / "etf-returns.json"


def etf_report(args):
    path = args.data or ETF_EXAMPLE
    distinct_paths(path, args.out, args.json)
    days, panel, meta = load_panel(path)
    result = evaluate(days, panel, args.start_month, args.holdout_month, args.windows,
                      args.picks, args.cost_bps)
    result.update(meta=meta, models=MODELS, funds=FUNDS)
    assets = Path(__file__).with_name("report")
    template = (assets / "etf.html").read_text(encoding="utf-8")
    template = template.replace("/*STYLE*/", (assets / "style.css").read_text(encoding="utf-8"))
    template = template.replace("/*SCRIPT*/", (assets / "etf.js").read_text(encoding="utf-8"))
    encoded = json.dumps(result, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    write_atomic(args.out, template.replace("__DATA__", encoded.replace("<", "\\u003c")))
    if args.json:
        write_atomic(args.json, encoded)
    res = result["metrics"]["holdout"]
    print("留出期从 %s 开始，策略累计 %.2f%%，每月等权 %.2f%%  %s" %
          (args.holdout_month, 100 * res["trend"]["total"], 100 * res["equal"]["total"], args.out.resolve()))


def window_pair(text):
    try:
        fast, slow = map(int, text.split(":"))
        if 0 < fast < slow:
            return fast, slow
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("请用 快线:慢线，如 5:20，快线须小于慢线")


def distinct_paths(*names):
    paths = [p.resolve() for p in names if p is not None]
    if len(set(paths)) != len(paths):
        raise ValueError("输入与输出文件各自需要不同的路径")


def run_snapshot(path, args):
    snapshot, digest = read_snapshot(path)
    return analyze(snapshot, digest, args.test_start, args.windows,
                   Costs(args.commission, args.sell_tax, args.slippage), args.refit)


def portfolio_report(args):
    distinct_paths(*args.data, args.out, args.curve_out)
    reports = [run_snapshot(path, args) for path in args.data]
    rows, curve = compare(reports)
    write_atomic(args.out, comparison_csv(reports, rows))
    if args.curve_out:
        write_atomic(args.curve_out, csv_text(["day", "strategy_nav", "hold_nav", "index_nav"],
                     ([p["day"], p["nav"], p["hold"], p["index"]] for p in curve)))
    stats = rows[-1][1]["nav"]
    print("等初始资金组合  收益 %.2f%%，最大回撤 %.2f%%  %s" %
          (100 * stats["total"], 100 * stats["max_drawdown"], args.out.resolve()))


def report(args):
    distinct_paths(args.data, args.out, args.json)
    if args.action == "demo" and not args.data.exists():
        print("首次运行，正在下载维信诺与沪深 300 的历史快照。")
        sample = fetch_snapshot("sz002387", "sh000300", "2024-01-01", "2025-12-31")
        write_atomic(args.data, json.dumps(sample, ensure_ascii=False))
    result = run_snapshot(args.data, args)
    encoded = json.dumps(result, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    # Escape '<' before embedding untrusted announcement titles in a script data block.
    assets = Path(__file__).with_name("report")
    template = (assets / "template.html").read_text(encoding="utf-8")
    template = template.replace("/*__AQUANT_CSS__*/", (assets / "style.css").read_text(encoding="utf-8"))
    template = template.replace("/*__AQUANT_JS__*/", (assets / "charts-and-tables.js").read_text(encoding="utf-8"))
    write_atomic(args.out, template.replace("__AQUANT_RESULT__", encoded.replace("<", "\\u003c")))
    if args.json:
        write_atomic(args.json, encoded)
    print("HTML  " + str(args.out.resolve()))
    m = result["metrics"]
    print("样本外 %s 至 %s，策略 %.2f%%，持股 %.2f%%，指数 %.2f%%，成交 %d 笔" % (
        *result["test"], m["nav"]["total"] * 100, m["hold"]["total"] * 100,
        m["index"]["total"] * 100, len(result["trades"])))


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m aquant", description="A 股行情、公告事件与滚动样本外研究")
    sub = parser.add_subparsers(dest="action", required=True)
    etf = sub.add_parser("etf", help="运行四只 A 股宽基 ETF 的月度轮动入门实验")
    etf.add_argument("--data", type=Path, help="使用已有 ETF 快照，缺省使用内置区间")
    etf.add_argument("--out", type=Path, default=Path("runs/etf.html"))
    etf.add_argument("--json", type=Path, help="另存完整实验结果")
    etf.add_argument("--start-month", default="2020-01")
    etf.add_argument("--holdout-month", default="2024-01")
    etf.add_argument("--windows", nargs="+", type=int, default=[21, 63, 126])
    etf.add_argument("--picks", type=int, default=2)
    etf.add_argument("--cost-bps", type=float, default=5, help="每笔单边综合成本，单位 bp")
    download = sub.add_parser("etf-fetch", help="按日期抓取 ETF 面板，校验后写入快照")
    download.add_argument("--start", required=True)
    download.add_argument("--end", required=True)
    download.add_argument("--out", required=True, type=Path)
    download.add_argument("--returns-out", type=Path, help="另存隔夜与日内收益率面板，可离线回放")
    fetch = sub.add_parser("fetch", help="下载股票、指数及公告，校验以后写入快照")
    fetch.add_argument("--symbol", required=True, help="股票，例如 sz002387")
    fetch.add_argument("--benchmark", default="sh000300", help="指数，默认沪深 300")
    fetch.add_argument("--start", required=True)
    fetch.add_argument("--end", required=True)
    fetch.add_argument("--out", type=Path, required=True)
    for name, description in (("demo", "用内置维信诺快照离线复现"), ("report", "分析指定快照"),
                              ("compare", "同区间比较多只股票并计算等初始资金组合")):
        cmd = sub.add_parser(name, help=description)
        if name == "compare":
            cmd.add_argument("--data", required=True, nargs="+", type=Path)
            cmd.add_argument("--curve-out", type=Path, help="另存组合每日净值 CSV")
            cmd.add_argument("--out", type=Path, default=Path("runs/compare.csv"))
        elif name == "report":
            cmd.add_argument("--data", required=True, type=Path)
        else:
            cmd.set_defaults(data=EXAMPLE)
        if name != "compare":
            cmd.add_argument("--out", type=Path, default=Path("runs") / (name + ".html"))
            cmd.add_argument("--json", type=Path, help="另存机器可读的完整研究结果")
        cmd.add_argument("--test-start", required=name == "compare", default="2025-01-01" if name == "demo" else None,
                         help="样本外起始日；report 缺省取交易日序列后 1/3")
        cmd.add_argument("--windows", type=window_pair, nargs="+", default=DEFAULT_WINDOWS,
                         help="候选快慢均线，默认 5:20 10:40 20:60")
        cmd.add_argument("--refit", type=int, default=63, help="每隔多少个交易日重新选参，0 表示锁定初始参数")
        cmd.add_argument("--commission", type=float, default=3.0, help="单边佣金，单位 bp")
        cmd.add_argument("--sell-tax", type=float, default=5.0, help="卖侧税费假设，单位 bp")
        cmd.add_argument("--slippage", type=float, default=5.0, help="单边滑点假设，单位 bp")
    args = parser.parse_args(argv)
    try:
        if args.action == "etf":
            etf_report(args)
        elif args.action == "etf-fetch":
            distinct_paths(args.out, args.returns_out)
            count = fetch_panel(args.start, args.end, args.out)
            if args.returns_out:
                export_returns(args.out, args.returns_out)
            print("已保存 %d 个基准交易日  %s" % (count, args.out.resolve()))
        elif args.action == "fetch":
            payload = fetch_snapshot(args.symbol, args.benchmark, args.start, args.end)
            write_atomic(args.out, json.dumps(payload, ensure_ascii=False))
            print("已保存 %d 条日线、%d 个基准交易日、%d 条公告  %s" % (
                len(payload["stock"]), len(payload["market"]), len(payload["notices"]), args.out.resolve()))
        elif args.action == "compare":
            portfolio_report(args)
        else:
            report(args)
    except (ValueError, KeyError, OSError, TypeError, IndexError) as exc:
        parser.exit(1, "研究任务失败 — %s\n" % exc)


if __name__ == "__main__":
    main()
