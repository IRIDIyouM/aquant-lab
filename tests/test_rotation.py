import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date, timedelta
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from aquant.data import Bar
from aquant.__main__ import main
from aquant.etf_data import FUNDS, panel_from
from aquant.rotation import Account, evaluate, paired_interval, score_month


def fixture():
    days = [(date(2023, 12, 1) + timedelta(days=i)).isoformat() for i in range(160)]
    panel = {}
    for j, s in enumerate(FUNDS):
        panel[s] = []
        for i, d in enumerate(days):
            opening = 100 + (j+1)*i/10
            closing = opening * (1 + .001 * (j - 1))
            panel[s].append(Bar(d, opening, max(opening, closing), min(opening, closing), closing, 100))
    return days, panel


def run(days, panel):
    return evaluate(days, panel, "2024-01", "2024-03", (2, 5, 10), 2, 5)


class RotationTests(unittest.TestCase):
    def test_packaged_experiment_runs_without_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            html, out = Path(tmp) / "report.html", Path(tmp) / "result.json"
            with patch("aquant.data.urlopen", side_effect=AssertionError("offline")), redirect_stdout(StringIO()):
                main(["etf", "--out", str(html), "--json", str(out)])
            result = json.loads(out.read_bytes())
            self.assertEqual(len(result["months"]), 72)
            self.assertEqual(result["permutations"]["count"], 24)
            self.assertAlmostEqual(result["metrics"]["holdout"]["trend"]["total"], .02545117, places=6)
            self.assertNotIn("__DATA__", html.read_text(encoding="utf-8"))

    def test_rebalance_pays_for_trades_and_conserves_cash(self):
        account = Account(["a", "b"])
        prices = {"a": 8, "b": 20}
        _, buy_fee = account.rebalance(prices, {"a": .5, "b": 0}, .01)
        self.assertAlmostEqual(account.nav(prices) + buy_fee, 1)
        self.assertAlmostEqual(buy_fee, .01 * account.units["a"] * 8)
        self.assertAlmostEqual(account.cash, .5 * account.nav(prices))
        before = account.nav(prices)
        _, sell_fee = account.rebalance(prices, {"a": 0, "b": 0}, .01)
        self.assertAlmostEqual(account.cash + sell_fee, before)
        self.assertEqual(account.rebalance(prices, {"a": 0, "b": 0}, .01), (0, 0))

    def test_rank_ties_and_no_vote_leaves_cash(self):
        marks = {"a": [1,2,3,4], "b": [4,3,2,1], "c": [4,3,2,1]}
        scores, ranked, trend = score_month(marks, 3, [1,2,3], 2)
        self.assertEqual(scores["b"]["rank"], 2.5)
        self.assertEqual(ranked, {"a": .5, "b": .5, "c": 0})
        self.assertEqual(trend, {"a": .5, "b": 0, "c": 0})

    def test_missing_open_defers_execution_and_future_prices_do_not_set_signals(self):
        days, panel = fixture()
        idx = days.index("2024-03-01")
        original = run(days, panel)
        panel[next(iter(panel))][idx] = None
        changed = run(days, panel)
        m = changed["months"][2]
        self.assertEqual(m["signal"], "2024-02-29")
        self.assertEqual(m["fill"], "2024-03-02")
        self.assertEqual(original["months"][2]["weights"], m["weights"])
        self.assertEqual(original["months"][:2], changed["months"][:2])
        for s in panel:
            bar = panel[s][idx+4]
            panel[s][idx+4] = Bar(bar.day, 50, 50, 50, 50, 1)
        later = run(days, panel)
        self.assertEqual(changed["months"][2]["scores"], later["months"][2]["scores"])
        self.assertEqual(changed["curve"][:35], later["curve"][:35])

    def test_identity_permutation_and_holdout_are_marked_from_previous_close(self):
        days, panel = fixture()
        report = run(days, panel)
        curve = report["curve"]
        base = next(p for p in curve if p["day"] == "2024-02-29")
        actual = curve[-1]["trend"]/base["trend"]-1
        p = report["permutations"]
        self.assertEqual(p["count"], 24)
        self.assertAlmostEqual(p["actual"], actual)
        self.assertLess(min(abs(v-actual) for v in p["returns"]), 1e-12)
        self.assertIsNone(report["interval"])

    def test_bootstrap_uses_paired_months_and_fixed_seed(self):
        months = [{"returns":{"trend": i/10 + .01, "equal": i/10}} for i in range(15)]
        interval = paired_interval(months)
        self.assertEqual(interval, paired_interval(months))
        self.assertAlmostEqual(interval["low"], .01)
        self.assertAlmostEqual(interval["high"], .01)

    def test_missing_session_is_explicit_and_extra_date_rejected(self):
        days, panel = fixture()
        payload = {"schema":"aquant-etf-1", "start":days[0], "end":days[-1], "sessions":days,
                   "funds":{s:[b.__dict__ for b in series] for s,series in panel.items()}}
        symbol = next(iter(panel))
        del payload["funds"][symbol][1]
        self.assertIsNone(panel_from(payload)[1][symbol][1])
        payload["sessions"] = days[:-1]
        with self.assertRaisesRegex(ValueError, "日历以外"):
            panel_from(payload)
