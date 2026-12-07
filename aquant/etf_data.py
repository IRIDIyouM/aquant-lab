"""Frozen daily data for the four-ETF teaching experiment."""
import hashlib
import json
from datetime import datetime, timezone
from math import isfinite
from pathlib import Path
from typing import NamedTuple

from .data import PRICE_URL, bars, fetch_bars, iso_day, write_atomic

FUNDS = {"sh510050": "上证50ETF", "sh510300": "沪深300ETF",
         "sh510500": "中证500ETF", "sz159915": "创业板ETF"}


def panel_from(payload):
    if payload["schema"] != "aquant-etf-1" or set(payload["funds"]) != set(FUNDS):
        raise ValueError("需要含四只指定宽基 ETF 的 aquant-etf-1 快照")
    start, end = iso_day(payload["start"]), iso_day(payload["end"])
    dates = [iso_day(d) for d in payload["sessions"]]
    if not dates or dates != sorted(set(dates)) or dates[0] < start or dates[-1] > end:
        raise ValueError("基准交易日历无效")
    panel = {}
    for symbol in FUNDS:
        fund = bars(payload["funds"][symbol])
        if fund.keys() - set(dates):
            raise ValueError(symbol + " 有报价落在基准日历以外")
        if not any(b.volume > 0 for b in fund.values()):
            raise ValueError(symbol + " 缺少可交易行情")
        panel[symbol] = [fund[d] if d in fund and fund[d].volume > 0 else None for d in dates]
    return dates, panel


def fetch_panel(start, end, out):
    if iso_day(start) >= iso_day(end):
        raise ValueError("结束日期须晚于开始日期")
    index = bars(fetch_bars("sh000300", start, end, index=True))
    payload = {"schema": "aquant-etf-1", "start": start, "end": end,
               "source": PRICE_URL, "adjustment": "腾讯前复权",
               "fetched_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "sessions": list(index),
               "funds": {s: fetch_bars(s, start, end) for s in FUNDS}}
    panel_from(payload)
    write_atomic(out, json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    return len(index)


class RelativeQuote(NamedTuple):
    open: float
    close: float


def return_panel(payload):
    symbols = payload["symbols"]
    if len(symbols) != len(FUNDS) or set(symbols) != set(FUNDS):
        raise ValueError("收益率快照 ETF 清单无效")
    days, panel = [], {s: [] for s in symbols}
    marks = dict.fromkeys(symbols, 1.0)
    for day, *pairs in payload["rows"]:
        days.append(iso_day(day))
        if len(pairs) != len(symbols):
            raise ValueError("收益率列数不符 " + day)
        for s, pair in zip(symbols, pairs):
            quote = None
            if pair is not None:
                gap, intraday = pair
                if not all(isfinite(r) and r > -1 for r in pair):
                    raise ValueError("无效收益率 " + day)
                opening = marks[s] * (1 + gap)
                marks[s] = opening * (1 + intraday)
                quote = RelativeQuote(opening, marks[s])
            panel[s].append(quote)
    if not days or days != sorted(set(days)) or days[0] < iso_day(payload["start"]) or days[-1] > iso_day(payload["end"]):
        raise ValueError("收益率日期超出快照范围或日历无效")
    return days, panel


def export_returns(source, dest):
    days, panel, meta = load_panel(source)
    last = {}
    rows = []
    for i, day in enumerate(days):
        row = [day]
        for s in FUNDS:
            quote = panel[s][i]
            if quote is None:
                row.append(None)
            else:
                row.append([quote.open / last.get(s, quote.open) - 1, quote.close / quote.open - 1])
                last[s] = quote.close
        rows.append(row)
    payload = {k: meta[k] for k in ("start", "end", "source", "adjustment", "fetched_utc")}
    payload.update(schema="aquant-etf-returns-1", source_sha256=meta["sha256"], symbols=list(FUNDS), rows=rows)
    write_atomic(dest, json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False))


def load_panel(path):
    raw = Path(path).read_bytes()
    payload = json.loads(raw)
    derived = payload["schema"] == "aquant-etf-returns-1"
    dates, panel = return_panel(payload) if derived else panel_from(payload)
    meta = {k: payload[k] for k in ("source", "adjustment", "fetched_utc", "start", "end")}
    meta["sha256"] = hashlib.sha256(raw).hexdigest()
    meta["source_sha256"] = payload["source_sha256"] if derived else meta["sha256"]
    meta["missing"] = {s: [d for d, b in zip(dates, series) if b is None] for s, series in panel.items()}
    return dates, panel, meta
