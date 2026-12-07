"use strict";
const byId = (id) => document.getElementById(id);
const result = JSON.parse(byId("data").textContent);
const names = Object.keys(result.models);
const colors = {passive:"#77848a",equal:"#a56018",rank:"#395eab",trend:"#006e65"};
const percent = (v) => (v * 100).toFixed(2) + "%";
const points = (v) => (v * 100).toFixed(2) + " 个百分点";
const short = (v) => v == null ? "—" : v.toFixed(2);

function table(id, columns, rows) {
  const t = byId(id);
  t.replaceChildren();
  const head = t.createTHead().insertRow();
  columns.forEach((name) => {
    const th = document.createElement("th");
    th.textContent = name;
    head.append(th);
  });
  const body = t.createTBody();
  for (const values of rows) {
    const row = body.insertRow();
    for (const value of values) row.insertCell().textContent = value;
  }
}

function drawChart(rows, base) {
  const canvas = byId("chart"), ctx = canvas.getContext("2d");
  const w = canvas.clientWidth, h = canvas.clientHeight, scale = window.devicePixelRatio || 1;
  canvas.width = Math.round(w * scale);
  canvas.height = Math.round(h * scale);
  ctx.scale(scale, scale);
  const left = 44, right = w - 12, top = 10, bottom = h - 26;
  const x = i => left + (right - left) * i / rows.length;
  const values = names.map(name => [1, ...rows.map(row => row[name] / base[name])]);
  const min = Math.min(...values.map(v => Math.min(...v))) - 0.02;
  const max = Math.max(...values.map(v => Math.max(...v))) + 0.02;
  const y = n => top + (bottom - top) * (max - n) / (max - min);
  ctx.font = "12px sans-serif";
  ctx.fillStyle = "#49646a";
  ctx.textAlign = "right";
  for (let i = 0; i < 5; ++i) {
    const tick = min + (max - min) * i / 4;
    ctx.fillText(tick.toFixed(2), left - 6, y(tick) + 4);
    ctx.strokeStyle = "#d7dfd9";
    ctx.beginPath(); ctx.moveTo(left, y(tick)); ctx.lineTo(right, y(tick)); ctx.stroke();
  }
  values.forEach((series, k) => {
    ctx.strokeStyle = colors[names[k]];
    ctx.lineWidth = names[k] === "trend" ? 2.6 : 1.6;
    ctx.beginPath();
    series.forEach((v, i) => i ? ctx.lineTo(x(i), y(v)) : ctx.moveTo(x(i), y(v)));
    ctx.stroke();
  });
  ctx.textAlign = "left"; ctx.fillText(rows[0].day, left, h - 4);
  ctx.textAlign = "right"; ctx.fillText(rows[rows.length - 1].day, right, h - 4);
}

const split = result.curve.findIndex(p => p.day.slice(0,7) >= result.holdout);
function showPhase() {
  const phase = byId("phase").value, test = phase === "holdout";
  const rows = test ? result.curve.slice(split) : result.curve.slice(0, split);
  const base = test ? result.curve[split - 1] : Object.fromEntries(names.map(n => [n, 1]));
  byId("range").textContent = rows[0].day + " 至 " + rows[rows.length - 1].day +
    "，共 " + rows.length + " 个交易日。图中各组在所选区间起点归一为 1。";
  const metrics = result.metrics[phase];
  table("stats", ["规则", "累计净收益", "最大回撤", "年化波动", "夏普比率"],
    names.map(n => [result.models[n], percent(metrics[n].total), percent(metrics[n].max_drawdown),
      percent(metrics[n].volatility), short(metrics[n].sharpe)]));
  drawChart(rows, base);
}

function showMonth() {
  const m = result.months[Number(byId("month").value)];
  byId("rule").textContent = "信号截止 " + m.signal + " 收盘。按各个窗口的涨幅分别排名，再取平均名次。名次越小越靠前。";
  const ordered = Object.entries(m.scores).sort((a,b) => a[1].rank - b[1].rank || a[0].localeCompare(b[0]));
  table("scores", ["ETF", ...result.windows.map(w => w + " 日涨幅"), "平均名次", "正收益票数", "目标仓位"],
    ordered.map(([s, v]) => [result.funds[s], ...v.returns.map(percent), short(v.rank),
      v.votes + " / " + result.windows.length, percent(m.weights[s])]));
  byId("position").textContent = "目标现金 " + percent(m.cash) + "　·　" +
    (m.fill ? "调仓估算使用 " + m.fill + " 开盘价" : "当月没有共同可交易的开盘日");
  byId("outcome").textContent = "该月策略净收益 " + percent(m.returns.trend) + "，每月等权 " +
    percent(m.returns.equal) + "，相差 " + points(m.returns.trend - m.returns.equal) + "。";
  byId("outcome").hidden = true;
  byId("reveal").textContent = "揭晓当月表现";
  byId("reveal").setAttribute("aria-expanded", "false");
}
byId("reveal").onclick = () => {
  const text = byId("outcome");
  text.hidden = !text.hidden;
  byId("reveal").textContent = text.hidden ? "揭晓当月表现" : "收起当月表现";
  byId("reveal").setAttribute("aria-expanded", String(!text.hidden));
};

byId("intro").textContent = Object.values(result.funds).join("　/　") + "　·　月末信号，次月开盘模拟调仓";
for (const n of names) {
  const label = document.createElement("span"), dot = document.createElement("i");
  dot.className = "swatch"; dot.style.backgroundColor = colors[n];
  label.append(dot, result.models[n]); byId("legend").append(label);
}
result.months.forEach((m,i) => byId("month").add(new Option(m.month, String(i))));
byId("month").value = String(result.months.findIndex(m => m.month >= result.holdout));
const perm = result.permutations;
byId("permutation").textContent = "在留出期的 " + perm.count + " 种名称排列中，有 " + perm.higher +
  " 种跑赢真实映射，" + perm.equal + " 种与实际持平（含实际映射）。";
const ci = result.interval;
byId("uncertainty").textContent = ci ? "留出期共 " + ci.months + " 个月。策略相对每月等权的月均收益差为 " +
  points(ci.mean) + "，95% 重采样区间为 " + points(ci.low) + " 至 " + points(ci.high) + "。" :
  "留出期不足 12 个月，暂不估计月均收益差区间。";
byId("method").textContent = "取平均名次前 " + result.picks + " 只，各占 1/" + result.picks +
  " 份额。只有过半窗口涨幅为正才保留该份额，其余留现金。同分按代码顺序。单边综合成本 " + result.cost_bps +
  " bp，现金收益为零，使用前复权价格和分数份额估值，简化整手、涨跌停及流动性。观察期和留出期延续同一账户。";
const gaps = Object.entries(result.meta.missing).flatMap(([s, days]) => days.map(d => result.funds[s] + " " + d));
byId("data-note").textContent = "行情来自腾讯，采集时间 " + result.meta.fetched_utc +
  "。评估期间缺报价时沿用最近收盘价，月初缺价时延至本月共同有报价的开盘日。快照缺行情 " +
  gaps.length + " 条" + (gaps.length ? "，包括 " + gaps.slice(0,4).join("、") : "") + "。";
byId("digest").textContent = result.meta.sha256;
byId("phase").onchange = showPhase; byId("month").onchange = showMonth;
window.addEventListener("resize", showPhase);
showPhase(); showMonth();
