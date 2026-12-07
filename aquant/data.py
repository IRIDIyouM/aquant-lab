"""Validated, portable market snapshots. All dates use the Shanghai market calendar."""
import hashlib
import json
import math
import os
import re
import tempfile
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from time import sleep

PRICE_URL = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
NOTICE_URL = "https://np-anotice-stock.eastmoney.com/api/security/ann"


def iso_day(value):
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("日期应为 YYYY-MM-DD")
    return value


def code(value):
    value = value.lower()
    if not re.fullmatch(r"(sh|sz)[0-9]{6}", value):
        raise ValueError("证券代码应包含交易所，例如 sz002387、sh000300")
    return value


@dataclass(frozen=True)
class Bar:
    day: str
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass(frozen=True)
class Notice:
    id: str
    day: str
    category: str
    title: str


def bars(rows):
    result = {}
    for row in rows:
        day = iso_day(row["day"])
        bar = Bar(day, *(float(row[key]) for key in ("open", "high", "low", "close", "volume")))
        numbers = (bar.open, bar.high, bar.low, bar.close, bar.volume)
        if not all(map(math.isfinite, numbers)) or bar.volume < 0 or not (
            0 < bar.low <= min(bar.open, bar.close) <= max(bar.open, bar.close) <= bar.high
        ):
            raise ValueError("无效的 OHLCV 数据 " + day)
        if day in result:
            raise ValueError("重复行情日期 " + day)
        result[day] = bar
    if not result:
        raise ValueError("没有行情，请检查证券代码和日期")
    return dict(sorted(result.items()))


@dataclass
class Snapshot:
    meta: dict
    stock: dict
    market: dict
    notices: list


def decode(payload):
    if payload["schema"] != 1:
        raise ValueError("无法识别的快照格式")
    meta = payload["meta"]
    start, end = iso_day(meta["start"]), iso_day(meta["end"])
    if code(meta["symbol"]) == code(meta["benchmark"]) or start > end:
        raise ValueError("请检查标的、基准及日期范围")
    stock, market = bars(payload["stock"]), bars(payload["market"])
    if stock.keys() - market.keys():
        raise ValueError("基准日历缺少标的交易日")
    if min(market) < start or max(market) > end:
        raise ValueError("行情超出快照区间")
    if not any(bar.volume > 0 for bar in stock.values()):
        raise ValueError("标的没有可用成交量")
    ids, notices = set(), []
    for row in payload["notices"]:
        notice = Notice(**row)
        if not (start <= iso_day(notice.day) <= end and re.fullmatch(r"AN[0-9]+", notice.id)
                and notice.title.strip() and notice.category.strip()):
            raise ValueError("公告无效或超出快照区间")
        if notice.id in ids:
            raise ValueError("重复公告 " + notice.id)
        ids.add(notice.id)
        notices.append(notice)
    return Snapshot(meta, stock, market, sorted(notices, key=lambda n: (n.day, n.id)))


def read_snapshot(path):
    data = Path(path).read_bytes()
    return decode(json.loads(data)), hashlib.sha256(data).hexdigest()


def write_atomic(path, content):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(content.encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            temp.unlink()
            raise
    try:
        os.replace(temp, path)
    finally:
        if temp.exists():
            temp.unlink()


def request_json(url, params):
    req = Request(url + "?" + urlencode(params, safe=","),
                  headers={"User-Agent": "AQuant-Research/1.0", "Accept": "application/json"})
    for attempt in range(3):
        try:
            with urlopen(req, timeout=18) as response:
                return json.load(response)
        except HTTPError as exc:
            if exc.code not in (429, 500, 502, 503, 504) or attempt == 2:
                raise
        except (URLError, TimeoutError, ConnectionError):
            if attempt == 2:
                raise
        sleep(2 ** attempt)


def fetch_bars(symbol, start, end, index=False):
    rows = []
    for year in range(int(start[:4]), int(end[:4]) + 1):
        left, right = max(start, "%04d-01-01" % year), min(end, "%04d-12-31" % year)
        data = request_json(PRICE_URL, {"param": ",".join((symbol, "day", left, right, "640", "qfq"))})
        raw = data.get("data")
        entry = raw.get(symbol, {}) if isinstance(raw, dict) else {}
        field = "day" if index else "qfqday"
        if data.get("code") != 0 or not isinstance(entry.get(field), list):
            raise ValueError("%s %s 缺少 %s 行情，请检查证券类型、日期或数据源" % (symbol, year, field))
        for day, opening, closing, high, low, volume, *_ in entry[field]:
            if left <= day <= right:
                rows.append(asdict(Bar(day, float(opening), float(high), float(low),
                                       float(closing), float(volume))))
    return rows


def fetch_notices(symbol, start, end):
    found = {}
    expected = None
    page = 1
    while True:
        result = request_json(NOTICE_URL, {
            "stock_list": symbol[2:], "begin_time": start, "end_time": end,
            "page_size": 100, "page_index": page, "sr": -1, "ann_type": "A",
        })
        if result.get("success") != 1 or not isinstance(result.get("data"), dict):
            raise ValueError("公告接口未返回有效结果，请稍后重试")
        data = result["data"]
        total = int(data["total_hits"])
        if expected is None:
            expected = total
        if expected != total or int(data["page_index"]) != page:
            raise ValueError("抓取期间公告分页发生变化，请重试")
        for item in data["list"]:
            if symbol[2:] not in {c["stock_code"] for c in item["codes"]}:
                raise ValueError("公告返回了其他证券")
            columns = item["columns"] or [{}]
            notice = Notice(item["art_code"], item["notice_date"][:10],
                            columns[0].get("column_name") or "未分类", item["title"])
            found[notice.id] = asdict(notice)
        if len(found) == expected:
            return sorted(found.values(), key=lambda n: (n["day"], n["id"]))
        if page * int(data["page_size"]) >= expected or not data["list"]:
            raise ValueError("公告分页不完整，请重新抓取")
        page += 1


def fetch_snapshot(symbol, benchmark, start, end):
    symbol, benchmark = code(symbol), code(benchmark)
    if iso_day(start) > iso_day(end) or symbol == benchmark:
        raise ValueError("请检查日期、股票和基准代码")
    payload = {
        "schema": 1,
        "meta": {"symbol": symbol, "benchmark": benchmark, "start": start, "end": end,
                 "fetched_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                 "price_source": PRICE_URL, "notice_source": NOTICE_URL,
                 "stock_prices": "腾讯前复权日线", "market_prices": "腾讯指数日线"},
        "stock": fetch_bars(symbol, start, end),
        "market": fetch_bars(benchmark, start, end, index=True),
        "notices": fetch_notices(symbol, start, end),
    }
    decode(payload)
    return payload
