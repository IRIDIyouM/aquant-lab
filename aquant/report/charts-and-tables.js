"use strict";
const r = JSON.parse(document.getElementById("result").textContent);
const el = (id) => document.getElementById(id);
const pct = (x) => (x == null ? "—" : (x * 100).toFixed(2) + "%");
const pp = (x) => (x == null ? "—" : (x * 100).toFixed(2) + " 个百分点");
const fixed = (x) => (x == null ? "—" : x.toFixed(3));
const money = (x) => (100 * x).toFixed(4) + "%";
const names = {
  nav: "均线策略",
  hold: "买入持有",
  index: r.meta.benchmark === "sh000300" ? "沪深 300" : r.meta.benchmark.toUpperCase(),
};
const cell = (tag, text) => {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
};
function table(id, headers, rows) {
  const target = el(id);
  target.replaceChildren();
  const head = target.createTHead().insertRow();
  headers.forEach((v) => head.append(cell("th", v)));
  const body = target.createTBody();
  for (const row of rows) {
    const tr = body.insertRow();
    for (const item of row) {
      const td = tr.insertCell();
      if (item instanceof Node) td.append(item);
      else td.textContent = item;
    }
  }
}
function csv(filename, headers, rows) {
  const escape = (v) => {
    let s = v == null ? "" : String(v);
    if (typeof v === "string" && /^[\s]*[=+@\-]/.test(s)) s = "'" + s;
    return '"' + s.replace(/"/g, '""') + '"';
  };
  const content = [headers, ...rows].map((row) => row.map(escape).join(",")).join("\r\n");
  const url = URL.createObjectURL(new Blob(["\uFEFF" + content], { type: "text/csv;charset=utf-8" }));
  const a = document.createElement("a");
  a.download = filename;
  a.href = url;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
const symbol = r.meta.symbol.toUpperCase();
const label = symbol === "SZ002387" ? "维信诺 · " + symbol : symbol;
el("title").textContent = label + " / 事件与策略研究";
document.title = label + " · A 股研究台";
el("subtitle").textContent =
  r.meta.start +
  " — " +
  r.meta.end +
  "　/　" +
  r.counts.bars +
  " 条个股日线　/　" +
  r.counts.notices +
  " 条公告";
el("bench-key").textContent = names.index;
const m = r.metrics;
for (const [name, value, hint] of [
  ["策略净收益", pct(m.nav.total), "样本外 · 已计交易成本"],
  [
    "相对指数（百分点）",
    ((m.nav.total - m.index.total) * 100).toFixed(2),
    "与 " + names.index + " 同期收益之差",
  ],
  ["最大回撤", pct(m.nav.max_drawdown), "从净值高点到后续低点"],
  ["成交笔数", r.trades.length, "买入与卖出分别计数"],
]) {
  const d = document.createElement("div");
  d.append(cell("span", name), cell("strong", value), cell("small", hint));
  el("kpis").append(d);
}
el("period").textContent =
  r.test.join(" 至 ") +
  "，共 " +
  r.curve.length +
  " 个基准交易日。" +
  (r.refit ? "每 " + r.refit + " 个交易日用此前数据重新选参。" : "测试期间沿用初始参数。");
table(
  "metrics",
  ["组合", "累计收益", "最大回撤", "年化波动", "夏普比率"],
  Object.keys(names).map((k) => [
    names[k],
    pct(m[k].total),
    pct(m[k].max_drawdown),
    pct(m[k].volatility),
    m[k].sharpe == null ? "—" : m[k].sharpe.toFixed(2),
  ]),
);
table(
  "folds",
  ["可见数据截止", "应用区间", "入选均线", ...r.folds[0].scores.map((s) => s.fast + " / " + s.slow)],
  r.folds.map((f) => [
    f.train_end,
    f.start + " 至 " + f.end,
    f.chosen.join(" / "),
    ...f.scores.map((s) => pct(s.total)),
  ]),
);
el("fills-label").textContent = "逐笔成交（" + r.trades.length + "）";
table(
  "trades",
  ["信号收盘日", "成交开盘日", "方向", "开盘价", "模拟成交价", "税费 / 初始资产", "滑点 / 初始资产"],
  r.trades.map((t) => [
    t.signal_day,
    t.day,
    t.side,
    fixed(t.open),
    fixed(t.fill),
    money(t.fee_nav),
    money(t.slippage_nav),
  ]),
);
el("trades-csv").onclick = () =>
  csv(
    "trades.csv",
    ["signal_day", "day", "side", "open", "fill", "fee_nav", "slippage_nav"],
    r.trades.map((t) => [t.signal_day, t.day, t.side, t.open, t.fill, t.fee_nav, t.slippage_nav]),
  );
el("curve-csv").onclick = () =>
  csv(
    "equity.csv",
    ["day", "strategy_nav", "buy_hold_nav", "index_nav", "strategy_drawdown", "held_at_close"],
    r.curve.map((p) => [p.day, p.nav, p.hold, p.index, p.drawdown, p.held]),
  );
const chart = el("plot"),
  ctx = chart.getContext("2d");
let drawdown = false,
  point = null;
function draw() {
  const w = chart.clientWidth,
    h = chart.clientHeight,
    dpr = devicePixelRatio || 1;
  chart.width = Math.round(w * dpr);
  chart.height = Math.round(h * dpr);
  ctx.scale(dpr, dpr);
  const left = 52,
    right = w - 10,
    top = 15,
    bottom = h - 28,
    n = r.curve.length,
    keys = drawdown ? ["drawdown"] : ["nav", "hold", "index"];
  const vals = r.curve.flatMap((p) => keys.map((k) => p[k]));
  let lo = Math.min(drawdown ? 0 : 1, ...vals),
    hi = Math.max(drawdown ? 0 : 1, ...vals),
    pad = (hi - lo) * 0.06 || 0.01;
  lo -= pad;
  hi += pad;
  const x = (i) => left + (i / (n - 1)) * (right - left),
    y = (v) => top + ((hi - v) / (hi - lo)) * (bottom - top);
  ctx.font = '12px "Inter",Arial,sans-serif';
  ctx.fillStyle = "#49646a";
  ctx.textAlign = "right";
  for (let j = 0; j <= 4; j++) {
    const v = lo + ((hi - lo) * j) / 4;
    ctx.fillText(drawdown ? Math.round(v * 100) + "%" : v.toFixed(2), left - 7, y(v) + 4);
    ctx.strokeStyle = "#dce4dc";
    ctx.beginPath();
    ctx.moveTo(left, y(v));
    ctx.lineTo(right, y(v));
    ctx.stroke();
  }
  const colors = { nav: "#006e65", hold: "#a56018", index: "#395eab", drawdown: "#006e65" };
  for (const k of keys) {
    ctx.beginPath();
    ctx.strokeStyle = colors[k];
    ctx.lineWidth = k === "nav" || drawdown ? 2.6 : 1.7;
    r.curve.forEach((p, i) => {
      if (i) ctx.lineTo(x(i), y(p[k]));
      else ctx.moveTo(x(i), y(p[k]));
    });
    ctx.stroke();
  }
  ctx.fillStyle = "#49646a";
  [0, Math.floor(n / 2), n - 1].forEach((i, j) => {
    ctx.textAlign = ["left", "center", "right"][j];
    ctx.fillText(r.curve[i].day, x(i), h - 5);
  });
  if (point != null) {
    ctx.strokeStyle = "#768983";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(x(point), top);
    ctx.lineTo(x(point), bottom);
    ctx.stroke();
    for (const k of keys) {
      ctx.beginPath();
      ctx.fillStyle = colors[k];
      ctx.arc(x(point), y(r.curve[point][k]), 3, 0, Math.PI * 2);
      ctx.fill();
    }
  }
  const p = r.curve[point ?? n - 1];
  el("readout").textContent =
    p.day +
    "　" +
    (drawdown
      ? "策略回撤 " + pct(p.drawdown)
      : keys.map((k) => names[k] + " " + fixed(p[k])).join("　"));
}
chart.onpointermove = (e) => {
  point = Math.min(
    r.curve.length - 1,
    Math.max(
      0,
      Math.round(
        ((e.clientX - chart.getBoundingClientRect().left - 52) / (chart.clientWidth - 62)) *
          (r.curve.length - 1),
      ),
    ),
  );
  draw();
};
chart.onpointerleave = () => {
  point = null;
  draw();
};
chart.onkeydown = (e) => {
  if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
    e.preventDefault();
    point = Math.min(
      r.curve.length - 1,
      Math.max(0, (point ?? r.curve.length - 1) + (e.key === "ArrowLeft" ? -1 : 1)),
    );
    draw();
  }
};
function view(isDD) {
  drawdown = isDD;
  el("legend").classList.toggle("hidden", isDD);
  el("dd-view").setAttribute("aria-pressed", String(isDD));
  el("nav-view").setAttribute("aria-pressed", String(!isDD));
  chart.setAttribute("aria-label", isDD ? "策略回撤走势" : "三组样本外净值走势");
  draw();
}
el("nav-view").onclick = () => view(false);
el("dd-view").onclick = () => view(true);
window.addEventListener("resize", draw);
draw();
const groups = r.events.groups;
for (const name of Object.keys(groups)) {
  const option = cell("option", name);
  option.value = name;
  el("category").append(option);
}
const records = r.events.records.slice().reverse();
const size = 12;
let page = 0,
  filtered = [];
function showEvents(reset) {
  if (reset) page = 0;
  const cat = el("category").value,
    q = el("query").value.trim().toLocaleLowerCase(),
    h = el("horizon").value;
  const testOnly = el("scope").value === "test",
    stats = testOnly ? r.events.out_of_sample : r.events;
  filtered = records.filter(
    (e) =>
      (!testOnly || (e.entry && e.entry >= r.test[0])) &&
      (!cat || e.category === cat) &&
      (!q || e.title.toLocaleLowerCase().includes(q)),
  );
  const aggRows = [
    ["全部可用交易日起算", stats.baseline[h]],
    ["全部公告起算日", stats.overall[h]],
  ];
  if (cat) aggRows.push([cat, stats.groups[cat][h]]);
  table(
    "agg",
    [testOnly ? "样本外统计" : "全区间统计", "有效起始日", "平均超额收益", "跑赢指数比例"],
    aggRows.map(([tag, s]) => [tag, s.n, pp(s.mean), pct(s.positive)]),
  );
  const ranked = Object.entries(stats.groups).sort(
    (a, b) => b[1][h].n - a[1][h].n || a[0].localeCompare(b[0], "zh"),
  );
  table(
    "categories",
    ["源分类", "有效起始日", "平均超额收益", "跑赢指数比例"],
    ranked
      .filter(([, g]) => g[h].n)
      .map(([name, g]) => {
        const button = cell("button", name);
        button.onclick = () => {
          el("category").value = name;
          el("query").value = "";
          showEvents(true);
          el("category").focus();
        };
        const s = g[h];
        return [button, s.n, pp(s.mean), pct(s.positive)];
      }),
  );
  table(
    "event-table",
    ["公告日期", "源分类", "公告原文", "起始日", h + " 日超额"],
    filtered.slice(page * size, (page + 1) * size).map((e) => {
      const a = cell("a", e.title);
      a.href =
        "https://data.eastmoney.com/notices/detail/" + r.meta.symbol.slice(2) + "/" + e.id + ".html";
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      return [e.day, e.category, a, e.entry ?? "—", pp(e.excess[h])];
    }),
  );
  const pages = Math.ceil(filtered.length / size);
  el("count").textContent = filtered.length + " 条 · " + (pages ? page + 1 : 0) + " / " + pages + " 页";
  el("prev").disabled = page === 0;
  el("next").disabled = page + 1 >= pages;
}
el("prev").onclick = () => {
  page--;
  showEvents(false);
};
el("next").onclick = () => {
  page++;
  showEvents(false);
};
el("query").oninput = () => showEvents(true);
el("category").onchange = () => showEvents(true);
el("horizon").onchange = () => showEvents(true);
el("scope").onchange = () => showEvents(true);
el("events-csv").onclick = () =>
  csv(
    "events.csv",
    ["notice_day", "id", "category", "title", "entry", "excess_1d", "excess_5d", "excess_20d"],
    filtered.map((e) => [
      e.day,
      e.id,
      e.category,
      e.title,
      e.entry,
      e.excess["1"],
      e.excess["5"],
      e.excess["20"],
    ]),
  );
showEvents(true);
const c = r.costs;
const facts = [
  ["数据来源", r.meta.stock_prices + "、" + r.meta.market_prices + "，公告标题和源分类来自东方财富。"],
  [
    "样本范围",
    r.meta.start +
      " 至 " +
      r.meta.end +
      "。以 " +
      names.index +
      " 的 " +
      r.counts.sessions +
      " 个日线日期为日历，其中 " +
      r.counts.missing +
      " 天标的缺行情或零成交量，策略以最近交易收盘价估值。",
  ],
  [
    "交易假设",
    "仅持股或持现金，收盘计算均线，下个可交易日开盘调整。佣金 " +
      c.commission_bps +
      " bp / 边，卖侧税费 " +
      c.sell_tax_bps +
      " bp，滑点 " +
      c.slippage_bps +
      " bp / 边。允许分数份额，期末按市值计价。",
  ],
  [
    "可交易性",
    "前复权价格用于研究，可随数据商修订。成交模型简化了整手、最低佣金、涨跌停和盘口流动性。指数为同期价格指数收益。",
  ],
  [
    "评价口径",
    "样本外从净值 1 开始。持股对照按相同成本在首个可交易日买入。指数从测试首日开盘归一化。夏普按日收益、零无风险利率与 252 日年化计算。",
  ],
  [
    "选参起点",
    "各折训练均从 " + r.train[0] + " 开始，首折截止于 " + r.train[1] + "。滚动重新选参时延续已有仓位。",
  ],
  [
    "公告解读",
    "以披露日期次一交易日为起点。样本外视图按观察起始日划分。超额为两段区间收益之差，单位为百分点。对照组包含所选区间所有可用起始日。窗口可能重叠，结果仅作描述。标题搜索仅筛选明细和导出。",
  ],
  ["采集时间", r.meta.fetched_utc + "（UTC）"],
  ["快照 SHA-256", r.snapshot_sha256],
];
for (const [k, v] of facts) el("facts").append(cell("dt", k), cell("dd", v));
