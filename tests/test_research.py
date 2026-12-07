import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import asdict
from datetime import date, timedelta
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from aquant.data import Bar, Notice, Snapshot, bars, decode, fetch_notices, read_snapshot
from aquant.__main__ import main
from aquant.portfolio import compare
from aquant.research import Costs, analyze, event_study, metrics, simulate, targets


def make_bar(day, opening, close, volume=100):
    return Bar(day, opening, max(opening, close), min(opening, close), close, volume)

def setUpModule():
    global EXAMPLE
    temp = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(temp.cleanup)
    EXAMPLE = Path(temp.name) / "fixture.json"
    rows = []
    for i in range(500):
        day = date(2024, 1, 1) + timedelta(days=i)
        if day.weekday() < 5:
            rows.append(asdict(make_bar(day.isoformat(), 12, 10 + i % 7)))
    metadata = {"symbol": "sz002387", "benchmark": "sh000300", "start": rows[0]["day"], "end": rows[-1]["day"]}
    notice = Notice("AN1", rows[3]["day"], "报告", "用于单元测试的公告")
    EXAMPLE.write_text(json.dumps({"schema": 1, "meta": metadata, "stock": rows, "market": rows,
                                   "notices": [asdict(notice)]}), encoding="utf-8")
    example = patch("aquant.__main__.EXAMPLE", EXAMPLE)
    example.start()
    unittest.addModuleCleanup(example.stop)


class BacktestTests(unittest.TestCase):
    def test_signal_uses_previous_traded_close_and_gap_price(self):
        values = [(10, 10), (10, 12), (17, 5), (4, 4)]
        stock = {str(i): make_bar(str(i), o, c) for i, (o, c) in enumerate(values)}
        signals = targets(stock, 1, 2)
        nav, orders = simulate(list(stock), stock, signals, Costs(0, 0, 0))
        self.assertEqual([(t["day"], t["signal_day"], t["fill"]) for t in orders],
                         [("2", "1", 17), ("3", "2", 4)])
        self.assertAlmostEqual(nav[-1]["nav"], 4 / 17)

    def test_costs_mark_to_market_and_suspensions(self):
        stock = {"1": make_bar("1", 100, 110), "3": make_bar("3", 50, 50, 0),
                 "4": make_bar("4", 100, 100)}
        nav, orders = simulate(["1", "2", "3", "4"], stock, {"1": (True, "0"), "4": (False, "1")},
                               Costs(10, 20, 30))
        units = 1 / (100 * 1.003 * 1.001)
        for row in nav[:3]:
            self.assertAlmostEqual(row["nav"], units * 110)
        self.assertEqual([t["day"] for t in orders], ["1", "4"])
        self.assertAlmostEqual(nav[-1]["nav"], units * 100 * .997 * .997)
        self.assertAlmostEqual(orders[1]["fee_nav"], units * 99.7 * .003)

    def test_drawdown_includes_initial_capital_and_flat_sharpe(self):
        self.assertAlmostEqual(metrics([.8, .9])["max_drawdown"], -.2)
        self.assertIsNone(metrics([1, 1])["sharpe"])

    def test_walk_forward_has_no_future_dependency_and_continues_positions(self):
        seq = [(date(2025, 1, 1) + timedelta(days=i)).isoformat() for i in range(32)]
        stock = {d: make_bar(d, 10+i, 10+i) for i, d in enumerate(seq)}
        idx = {d: make_bar(d, 100, 100) for d in seq}
        snap = Snapshot({}, stock, idx, [])
        def run():
            return analyze(snap, "hash", seq[12], [(1, 2), (2, 4)], Costs(), 4)
        first = run()
        self.assertEqual(len(first["folds"]), 5)
        self.assertEqual(len(first["trades"]), 1)
        self.assertTrue(all(f["train_end"] < f["start"] for f in first["folds"]))
        for i, d in enumerate(seq[20:]):
            stock[d] = make_bar(d, 2+i, 1+i)
        changed = run()
        self.assertEqual(first["folds"][:3], changed["folds"][:3])
        self.assertEqual(first["curve"][:8], changed["curve"][:8])
        self.assertNotEqual(first["curve"][-1], changed["curve"][-1])

    def test_events_skip_same_day_and_count_one_session_per_category(self):
        days = ["2025-01-03", "2025-01-06", "2025-01-07", "2025-01-08", "2025-01-09", "2025-01-10"]
        stock = {d: make_bar(d, 10, 12) for d in days}
        market = {d: make_bar(d, 20, 21) for d in days}
        notices = [Notice("AN1", days[0], "报告", "一"), Notice("AN2", "2025-01-04", "报告", "二"),
                   Notice("AN3", days[-1], "其他", "三")]
        s = Snapshot({}, stock, market, notices)
        result = event_study(s, days, days[2])
        self.assertEqual([e["entry"] for e in result["records"]], [days[1], days[1], None])
        self.assertEqual(result["groups"]["报告"]["5"]["n"], 1)
        self.assertAlmostEqual(result["overall"]["5"]["mean"], .15)
        self.assertIsNone(result["overall"]["20"]["mean"])
        self.assertEqual(result["baseline"]["5"]["n"], 2)
        self.assertEqual(result["out_of_sample"]["overall"]["5"]["n"], 0)
        self.assertEqual(result["out_of_sample"]["baseline"]["1"]["n"], 4)
        del stock[days[-1]]
        self.assertEqual(event_study(s, days)["overall"]["5"]["n"], 0)

    def test_invalid_windows_costs_and_date_ranges(self):
        with self.assertRaises(ValueError):
            targets({}, 5, 2)
        with self.assertRaises(ValueError):
            Costs(float("nan"))
        with self.assertRaises(ValueError):
            Costs(6000, 5000)
        s, digest = read_snapshot(EXAMPLE)
        with self.assertRaises(ValueError):
            analyze(s, digest, "2024-01-02")


class PortfolioTests(unittest.TestCase):
    def report_for(self, symbol, values):
        return {"meta": {"symbol": symbol, "benchmark": "sh000300"}, "trades": [], "snapshot_sha256": "",
                "metrics": {"nav": metrics(values)}, "curve": [
                    {"day": str(i), "nav": v, "hold": 1, "index": 1} for i, v in enumerate(values)]}

    def test_drawdown_from_combined_equity(self):
        left = self.report_for("sz000001", [1.5, 1, 1.1])
        right = self.report_for("sz002387", [.5, 1, .9])
        rows, curve = compare([left, right])
        self.assertEqual([p["nav"] for p in curve], [1, 1, 1])
        self.assertEqual(rows[-1][1]["nav"]["max_drawdown"], 0)

    def test_reject_duplicate_symbols_and_misaligned_calendars(self):
        left = self.report_for("sz000001", [1, 1])
        right = self.report_for("sz002387", [1, 1])
        with self.assertRaisesRegex(ValueError, "重复"):
            compare([left, left])
        right["curve"][0]["day"] = "other"
        with self.assertRaisesRegex(ValueError, "对齐"):
            compare([left, right])


class SnapshotTests(unittest.TestCase):
    def test_bad_and_duplicate_prices(self):
        row = asdict(make_bar("2025-01-03", 10, 10))
        for bad in [dict(row, high=2), dict(row, volume=-1), dict(row, low=float("nan"))]:
            with self.assertRaises(ValueError):
                bars([bad])
        with self.assertRaises(ValueError):
            bars([row, row])

    def test_benchmark_calendar_has_to_cover_stock(self):
        payload = json.loads(EXAMPLE.read_bytes())
        payload["market"] = payload["market"][1:]
        with self.assertRaisesRegex(ValueError, "基准日历"):
            decode(payload)

    def test_incomplete_notice_pages_raise(self):
        item = {"art_code": "AN1", "codes": [{"stock_code": "002387"}], "columns": [],
                "title": "公告", "notice_date": "2025-01-03"}
        pages = [{"success": 1, "data": {"list": [item], "page_index": i, "page_size": 1,
                                         "total_hits": 2}} for i in (1, 2)]
        with patch("aquant.data.request_json", side_effect=pages), self.assertRaisesRegex(ValueError, "不完整"):
            fetch_notices("sz002387", "2025-01-01", "2025-01-31")

    def test_demo_and_json_agree_without_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            html = Path(tmp) / "report.html"
            result = Path(tmp) / "result.json"
            with patch("aquant.data.urlopen", side_effect=AssertionError("offline demo")), redirect_stdout(StringIO()):
                main(["demo", "--out", str(html), "--json", str(result)])
            report = json.loads(result.read_bytes())
            block = html.read_text(encoding="utf-8").split('type="application/json">')[1].split("</script>")[0]
            self.assertEqual(json.loads(block), report)
            self.assertEqual(report["snapshot_sha256"], read_snapshot(EXAMPLE)[1])
            self.assertAlmostEqual(report["metrics"]["nav"]["total"], report["curve"][-1]["nav"] - 1)

    def test_title_stays_inside_report_data_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            snapshot, html = Path(tmp) / "input.json", Path(tmp) / "report.html"
            payload = json.loads(EXAMPLE.read_bytes())
            title = "公告 </script><p>重新解析</p>"
            payload["notices"][0]["title"] = title
            snapshot.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            with redirect_stdout(StringIO()):
                main(["report", "--data", str(snapshot), "--out", str(html)])
            output = html.read_text(encoding="utf-8")
            self.assertNotIn(title, output)
            block = output.split('type="application/json">')[1].split("</script>")[0]
            self.assertEqual(json.loads(block)["events"]["records"][0]["title"], title)

    def test_failed_fetch_preserves_existing_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "data.json"
            path.write_bytes(b"previous")
            with patch("aquant.__main__.fetch_snapshot", side_effect=ValueError("bad page")), redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                main(["fetch", "--symbol", "sz002387", "--start", "2025-01-01", "--end", "2025-12-31", "--out", str(path)])
            self.assertEqual(path.read_bytes(), b"previous")


if __name__ == "__main__":
    unittest.main()
