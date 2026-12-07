"""Frozen daily data for the four-ETF teaching experiment."""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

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


def load_panel(path):
    raw = Path(path).read_bytes()
    payload = json.loads(raw)
    dates, panel = panel_from(payload)
    meta = {k: payload[k] for k in ("source", "adjustment", "fetched_utc", "start", "end")}
    meta["sha256"] = hashlib.sha256(raw).hexdigest()
    meta["missing"] = {s: [d for d, b in zip(dates, series) if b is None] for s, series in panel.items()}
    return dates, panel, meta
