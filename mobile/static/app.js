"use strict";
const $ = id => document.getElementById(id);
const view = $("view");
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const has = v => v !== null && v !== undefined;
const num = (v, d = 2) => has(v) ? v.toLocaleString("en-US", {minimumFractionDigits: d, maximumFractionDigits: d}) : "ไม่มีข้อมูล";
const signed = (v, d = 1, unit = "%") => has(v) ? `<span class="num ${v > 0 ? "up" : v < 0 ? "down" : ""}">${v > 0 ? "+" : ""}${num(v, d)}${unit}</span>` : "ไม่มีข้อมูล";
const time = iso => iso ? new Date(iso).toLocaleString("th-TH", {day: "numeric", month: "short", hour: "2-digit", minute: "2-digit"}) + " น." : "ไม่ทราบเวลา";
const day = iso => iso ? new Date(iso.slice(0, 10) + "T12:00:00").toLocaleDateString("th-TH", {day: "numeric", month: "short", year: "2-digit"}) : "ไม่มีข้อมูล";

const STAGE = {1: ["สร้างฐาน", "dim"], 2: ["ขาขึ้น", "up"], 3: ["ชะลอ/ทำยอด", "warnc"], 4: ["ขาลง", "down"]};
const DIR = {up: "กำลังขึ้น", down: "กำลังลง", flat: "ทรงตัว"};
const stageBadge = s => STAGE[s] ? `<span class="badge ${STAGE[s][1]}">Stage ${s} ${STAGE[s][0]}</span>` : `<span class="badge dim">Stage: ไม่มีข้อมูล</span>`;
const CHECKS = {
  price_above_150_200: "ราคาเหนือเส้น 30 และ 40 สัปดาห์", sma150_above_sma200: "เส้น 30 เหนือเส้น 40 สัปดาห์",
  sma200_trending_up: "เส้น 40 สัปดาห์เป็นขาขึ้น", sma_stack_50_150_200: "เส้นเรียงตัว 10 > 30 > 40 สัปดาห์",
  price_above_50: "ราคาเหนือเส้น 10 สัปดาห์", above_52wk_low_min_pct: "สูงกว่าจุดต่ำสุด 52 สัปดาห์มากพอ",
  within_52wk_high_max_pct: "ใกล้จุดสูงสุด 52 สัปดาห์", rs_rating_min: "RS Rating ผ่านเกณฑ์",
};
const PATTERN = {cup_with_handle: "Cup with Handle", double_bottom: "Double Bottom", ascending_base: "Ascending Base", flat_base: "Flat Base", high_tight_flag: "High Tight Flag"};

/* ---------- saved on this device only ---------- */
const store = {
  get(k, d) { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch { return d; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* private mode: works until closed */ } },
};
let stars = store.get("stars", []);
const starBtn = t => `<button class="star" data-star="${esc(t)}" aria-pressed="${stars.includes(t)}" aria-label="ติดดาว ${esc(t)}">${stars.includes(t) ? "★" : "☆"}</button>`;

/* Support/resistance levels edited by the owner, per ticker: a plain list of prices that replaces the scan's levels.
   At or under the latest price = support, above it = resistance, so a level that is crossed changes sides by itself.
   Filters never use them. */
let myLevels = store.get("myLevels", {});
const own = t => Object.hasOwn(myLevels, t) ? myLevels[t] : null;
function sides(list, close) {
  const all = list.map((price, i) => ({price, i, distance_pct: has(close) ? (price / close - 1) * 100 : null, own: true})).filter(l => l.price > 0);
  return {support: all.filter(l => !has(close) || l.price <= close).sort((a, b) => b.price - a.price),
    resistance: all.filter(l => has(close) && l.price > close).sort((a, b) => a.price - b.price)};
}
const ownSides = (t, close) => sides(own(t), close);

/* ---------- loading ---------- */
let turn = 0; // a newer screen cancels the older one's polling
let timer;
// Set in the static site's index.html (python -m mobile.export): every answer is a ready-made file
const FILES = document.documentElement.hasAttribute("data-static");
const fileFor = path => "data/" + path.replace("market?index=", "market-").replace("stock/", "stock/s_") + ".json";
async function api(path, opt) {
  if (FILES) {
    const r = await fetch(fileFor(path), {cache: "no-cache"});
    return r.status === 404 ? {state: "error", error: "not_in_files"} : r.json();
  }
  const r = await fetch("api/" + path, opt);
  return r.json();
}
function waiting(text) { view.innerHTML = `<div class="center" role="status"><div class="spin"></div>${text}</div>`; }
function failed(text) {
  view.innerHTML = `<div class="center" role="alert"><p>${esc(text)}</p><button class="btn" data-act="retry">ลองใหม่</button></div>`;
}
/* Polls until ready. Old data stays on screen while the server updates it. */
async function load(path, text, draw) {
  const me = turn;
  clearTimeout(timer);
  let d;
  try { d = await api(path); } catch {
    if (me === turn) failed(FILES ? "โหลดข้อมูลไม่ได้ — เช็กอินเทอร์เน็ตแล้วลองใหม่" : "ติดต่อเซิร์ฟเวอร์ไม่ได้ — เช็กว่าเปิดโปรแกรมบนคอมและต่อสาย USB อยู่");
    return;
  }
  if (me !== turn) return;
  if (d.state === "loading") waiting(text);
  else if (d.state === "error") {
    failed({not_in_files: "หุ้นตัวนี้ไม่อยู่ในชุดที่สแกน (S&P 500, NASDAQ 100 และรายชื่อของคุณ)", no_price: "ไม่พบข้อมูลราคาของหุ้นตัวนี้ — ตรวจชื่อย่ออีกครั้ง", bad_ticker: "ชื่อย่อหุ้นไม่ถูกต้อง",
      source_down: "แหล่งราคา (Yahoo) ไม่ตอบตอนนี้ ลองใหม่ในอีกสักครู่"}[d.error] || "โหลดข้อมูลไม่สำเร็จ: " + (d.error || "ไม่ทราบสาเหตุ"));
    return;
  } else { draw(d); if (FILES) view.insertAdjacentHTML("afterbegin", runNote(d.generated_at)); }
  if (d.state !== "ready") timer = setTimeout(() => me === turn && load(path, text, draw), 4000);
}

/* A weekend plus a holiday is the longest normal gap between two scans */
const OLD_DAYS = 4;
function runNote(iso) {
  const days = Math.floor((Date.now() - new Date(iso)) / 864e5);
  return days > OLD_DAYS ? `<div class="note" role="status">⚠ ข้อมูลเก่า ${days} วัน (รอบ ${time(iso)}) การสแกนอัตโนมัติอาจมีปัญหา</div>` : `<p class="dim">ข้อมูลรอบ ${time(iso)}</p>`;
}

/* ---------- shared pieces ---------- */
function metaNotes(m, state) {
  rsiCfg = m.rsi || rsiCfg;
  let h = "";
  if (state === "updating") h += `<div class="note" role="status">กำลังอัปเดตข้อมูล… ที่เห็นคือชุดก่อนหน้า</div>`;
  if (m.degraded === "prices") h += `<div class="note">ราคาขาด ${m.missing.length} จาก ${m.total} ตัว ผลสแกนยังไม่ครบ</div>`;
  if (m.benchmark === "missing") h += `<div class="note">ไม่มีราคา ${esc(m.benchmark_ticker)} จึงคำนวณ Mansfield RS ไม่ได้ — รายการว่างไม่ได้แปลว่าไม่มีหุ้นผ่าน</div>`;
  if (m.benchmark === "stale") h += `<div class="note">ราคา ${esc(m.benchmark_ticker)} เก่ากว่าราคาหุ้น ค่า Mansfield RS อาจคลาดเคลื่อน</div>`;
  if (m.refresh && m.refresh.status !== "updated") h += `<div class="note">อัปเดตราคาล่าสุด${m.refresh.status === "failed" ? "ไม่สำเร็จ" : "ได้บางส่วน"} (${m.refresh.failed} จาก ${m.refresh.total} ตัวใช้ราคาเดิม)</div>`;
  return h;
}
const priceTime = m => FILES ? "" : `<p class="dim">ราคาโหลดเมื่อ ${time(m.prices_from)}${m.prices_to && time(m.prices_to) !== time(m.prices_from) ? " ถึง " + time(m.prices_to) : ""}</p>`;
function level(r, k, label) {
  const p = r[k + "_price"];
  if (!r.levels_evaluated) return `${label} ไม่มีข้อมูล`;
  return has(p) ? `${label} <b class="num">${num(p)}</b> (${signed(r[k + "_pct"])})` : `${label} ไม่พบ`;
}
function levelText(r) {
  if (!own(r.ticker)) return `${level(r, "support", "รับ")} · ${level(r, "resistance", "ต้าน")}`;
  const s = ownSides(r.ticker, r.last_close), one = (l, label) => l ? `${label} <b class="num">${num(l.price)}</b> (${signed(l.distance_pct)})` : `${label} –`;
  return `${one(s.support[0], "รับ")} · ${one(s.resistance[0], "ต้าน")} <span class="warnc">ตั้งเอง</span>`;
}
function card(r, extra = "") {
  const tags = [stageBadge(r.stage)];
  if (r.breakout) tags.push(`<span class="badge up">เบรกเอาต์</span>`);
  if (r.vdu_passed) tags.push(`<span class="badge">VDU วอลุ่มแห้ง</span>`);
  if (r.patterns && r.patterns !== "-") tags.push(`<span class="badge dim">${esc(r.patterns)}</span>`);
  return `<div class="card"><div class="line"><a class="grow" href="#/s/${encodeURIComponent(r.ticker)}">
    <div class="line"><span class="sym">${esc(r.ticker)}</span><span class="grow dim">${esc(r.sector === "Unclassified" ? "" : r.sector)}</span><b class="num">${num(r.last_close)}</b></div>
    <div class="dim">RS <b class="num">${num(r.rs_rating, 0)}</b> · Minervini <b class="num">${has(r.match_pct) ? num(r.match_pct, 0) + "%" : "ไม่มีข้อมูล"}</b> · Mansfield ${signed(r.mansfield_rs, 1, "")}</div>
    <div class="dim">RSI วัน ${rsiNum(r.rsi_day)} · สัปดาห์ ${rsiNum(r.rsi_week)}</div>
    <div class="dim">${levelText(r)}</div>${extra}
    <div class="tags">${tags.join("")}</div></a>${starBtn(r.ticker)}</div></div>`;
}
const chips = (key, items, on) => `<div class="chips">${items.map(([v, t]) => `<button data-chip="${key}" data-v="${v}" aria-pressed="${v === on}">${t}</button>`).join("")}</div>`;

/* RSI: colored outside the high/low lines, never a filter */
let rsiCfg = {period: 14, high: 70, low: 30};
const rsiNum = v => has(v) ? `<b class="num ${v >= rsiCfg.high ? "warnc" : v <= rsiCfg.low ? "down" : ""}">${num(v, 0)}</b>` : "ไม่มีข้อมูล";
const rsiWord = v => !has(v) ? "" : v >= rsiCfg.high ? "ซื้อมาก" : v <= rsiCfg.low ? "ขายมาก" : "ปกติ";

/* ---------- weekly candle chart ---------- */
const RANGES = {week: [[26, "6 เดือน"], [52, "1 ปี"], [104, "2 ปี"]], day: [[63, "3 เดือน"], [126, "6 เดือน"], [252, "1 ปี"]]};
let views = {}, mode = store.get("mode", "week"), range = {week: 52, day: 126, ...store.get("range", {})};
const viewKey = () => views[mode] ? mode : "week"; // the market page has no daily chart
const visibleBars = () => views[viewKey()].bars.slice(-range[viewKey()]);
let stockPage = null; // {ticker, close} of the open stock page
let scale = null; // the drawn chart's price range, to turn a dragged line back into a price
const shownLevels = () => editing ? sides(editing.map(priceOf), stockPage.close) : stockPage && own(stockPage.ticker) ? ownSides(stockPage.ticker, stockPage.close) : views[viewKey()].levels;
const levelLines = lv => lv ? [...lv.resistance.map((l, i) => ({...l, label: "ต้าน " + (i + 1), color: "#F08D8D"})), ...lv.support.map((l, i) => ({...l, label: "รับ " + (i + 1), color: "#7FD6A0"}))] : [];
function chart() {
  const b = visibleBars(), W = 700, H = 540, R = 66, PH = editing ? 530 : 320, // while editing the prices get the whole height: finer dragging
     VY = 340, VH = 70;
  if (b.length < 2) return `<p class="dim">ข้อมูลไม่พอวาดกราฟ</p>`;
  const v = views[viewKey()], lines = levelLines(shownLevels());
  const vals = b.flatMap(x => [x[2], x[3], x[6]]).filter(has);
  let lo = Math.min(...vals), hi = Math.max(...vals);
  // a level far outside the visible prices would flatten the candles
  const span = hi - lo || 1, shown = lines.filter(l => l.price > lo - span * .3 && l.price < hi + span * .3);
  lo = Math.min(lo, ...shown.map(l => l.price)); hi = Math.max(hi, ...shown.map(l => l.price));
  const pad = (hi - lo) * (editing ? .15 : .05) || 1; lo -= pad; hi += pad; // room to drag into
  scale = {lo, hi, top: 8, height: PH - 8, H};
  const y = p => 8 + (hi - p) / (hi - lo) * (PH - 8), step = (W - R) / b.length, x = i => (i + .5) * step;
  const vmax = Math.max(...b.map(x => x[5] || 0)) || 1, w = Math.max(1.5, step * .62);
  let s = "";
  for (let i = 0; i < 4; i++) { const p = lo + (hi - lo) * (i + .5) / 4; s += `<path d="M0 ${y(p)}H${W - R}" stroke="#3b3760"/><text x="${W - R + 6}" y="${y(p) + 6}" fill="#b9b1c6" font-size="17">${num(p, p < 1000 ? 1 : 0)}</text>`; }
  b.forEach((c, i) => {
    if (!has(c[1]) || !has(c[4])) return;
    const col = c[4] >= c[1] ? "#7FD6A0" : "#F08D8D", t = y(Math.max(c[1], c[4])), h = Math.max(1, Math.abs(y(c[1]) - y(c[4]))), vh = (c[5] || 0) / vmax * VH;
    s += `<path d="M${x(i)} ${y(c[2])}V${y(c[3])}" stroke="${col}"/><rect x="${x(i) - w / 2}" y="${t}" width="${w}" height="${h}" fill="${col}"/>${editing ? "" : `<rect x="${x(i) - w / 2}" y="${VY + VH - vh}" width="${w}" height="${vh}" fill="${col}" opacity=".45"/>`}`;
  });
  const ma = b.map((c, i) => has(c[6]) ? `${x(i)},${y(c[6])}` : null).filter(Boolean);
  s += `<polyline points="${ma.join(" ")}" fill="none" stroke="#F2A36B" stroke-width="3"/>`;
  let lastGrip = -99, grip = 0;
  let lastText = -99; // labels that would overlap are left out; the list below has them all
  shown.sort((a, b) => y(a.price) - y(b.price)).forEach(l => {
    if (editing) {
      grip = y(l.price) - lastGrip < 36 ? grip + 1 : 0; // grips of close levels stand side by side
      lastGrip = y(l.price);
      const gx = W - R - 18 - grip * 40;
      s += `<g class="grab" data-i="${l.i}" data-y="${y(l.price)}"><path d="M0 ${y(l.price)}H${W - R}" stroke="${l.color}" stroke-width="3.5"/><circle cx="${gx}" cy="${y(l.price)}" r="17" fill="${l.color}"/><text x="${gx}" y="${y(l.price) + 8}" text-anchor="middle" font-size="24" font-weight="700" fill="#1B1931">↕</text><text class="tag" x="6" y="${y(l.price) - 6}" fill="${l.color}" font-size="19" font-weight="700" stroke="#1B1931" stroke-width="5" paint-order="stroke"${y(l.price) - lastText < 21 ? ` opacity="0"` : ""}>${l.label} · ${num(l.price)}</text></g>`;
      if (y(l.price) - lastText >= 21) lastText = y(l.price);
      return;
    }
    s += `<path d="M0 ${y(l.price)}H${W - R}" stroke="${l.color}" stroke-width="${l.main ? 3 : 1.8}" stroke-dasharray="9 6"/>`;
    if (y(l.price) - lastText < 21) return;
    lastText = y(l.price);
    s += `<text x="6" y="${y(l.price) - 6}" fill="${l.color}" font-size="19" font-weight="700" stroke="#1B1931" stroke-width="5" paint-order="stroke">${l.label} · ${num(l.price)}</text>`;
  });
  const ry = r => 440 + (100 - r) * .95, rsi = b.map((c, i) => has(c[7]) ? `${x(i)},${ry(c[7])}` : null).filter(Boolean);
  if (!editing) for (const r of [rsiCfg.high, rsiCfg.low]) s += `<path d="M0 ${ry(r)}H${W - R}" stroke="#6b648c" stroke-dasharray="5 5"/><text x="${W - R + 6}" y="${ry(r) + 6}" fill="#b9b1c6" font-size="17">${r}</text>`;
  if (!editing) s += `<polyline points="${rsi.join(" ")}" fill="none" stroke="#B9A5F5" stroke-width="2.5"/><text x="6" y="436" fill="#B9A5F5" font-size="19" font-weight="700">RSI ${rsiCfg.period}${has(b.at(-1)[7]) ? " · " + num(b.at(-1)[7], 0) : " · ไม่มีข้อมูล"}</text>`;
  const hidden = lines.filter(l => !shown.includes(l));
  return `<svg class="chart${editing ? " editing" : ""}" viewBox="0 0 ${W} ${H}" role="img" aria-label="กราฟแท่งเทียน${mode2(viewKey())}">${s}<path id="cross" stroke="#F7F1EC" stroke-dasharray="4 4"/></svg>
    <p id="readout" class="dim num" aria-live="off">${editing ? "จับเส้นแล้วลากขึ้นลงได้ เลื่อนหน้าจอให้แตะนอกกราฟ · " : ""}แตะกราฟเพื่อดูราคาแต่ละ${viewKey() === "day" ? "วัน" : "สัปดาห์"}</p>
    <p class="dim">เส้นส้ม = เส้นเฉลี่ย ${viewKey() === "day" ? v.average_days + " วัน (SMA)" : "30 สัปดาห์ (WMA30)"}${hidden.length ? " · อยู่นอกกราฟ: " + hidden.map(l => `${l.label} ${num(l.price)}`).join(", ") : ""}</p>`;
}
const mode2 = k => k === "day" ? "รายวัน" : "รายสัปดาห์";
function levelList(lv) {
  if (lv === undefined) return "";
  if (editing) return levelForm();
  const edit = stockPage ? `<div class="tags"><button class="btn" data-act="lv-edit">✎ แก้ไขแนว</button>${own(stockPage.ticker) ? `<button class="btn" data-act="lv-reset">ใช้ค่าระบบ</button>` : ""}</div>` : "";
  if (!lv) return `<h2>แนวรับ–แนวต้าน</h2><p class="dim">ข้อมูลไม่พอ</p>${edit}`;
  const lines = levelLines(lv), res = lines.filter(l => l.label.startsWith("ต้าน")).reverse(), sup = lines.filter(l => l.label.startsWith("รับ"));
  const row = (l, cls) => `<div class="kv"><span><b class="${cls}">${l.label}</b>${l.main ? ` <span class="badge dim">ใช้ในตารางสแกน</span>` : ""}${l.own ? "" : `<br><span class="dim">กลับตัว ${l.turns} ครั้ง · ล่าสุด ${day(l.last_date)}</span>`}</span><span><b class="num">${num(l.price)}</b><br>${signed(l.distance_pct)}</span></div>`;
  const edited = stockPage && own(stockPage.ticker);
  return `<h2>แนวรับ–แนวต้าน ${edited ? `<span class="badge warnc">ตั้งเอง</span>` : mode2(viewKey())}</h2>${edit}<div class="card" style="margin-top:10px">${res.map(l => row(l, "down")).join("") || `<div class="kv dim"><span>ไม่พบแนวต้านเหนือราคานี้</span></div>`}
    <div class="kv now"><span>ราคาล่าสุด</span><b class="num">${num(visibleBars().at(-1)?.[4])}</b></div>
    ${sup.map(l => row(l, "up")).join("") || `<div class="kv dim"><span>ไม่พบแนวรับใต้ราคานี้</span></div>`}</div>
    <p class="dim">${edited ? "ใช้กับกราฟทั้งวันและสัปดาห์ การ์ด และแจ้งเตือนของหุ้นติดดาว เก็บในเครื่องนี้เท่านั้น ไม่มีผลต่อการคัดหุ้น" : "แนวมาจากจุดที่ราคาเคยกลับตัวใกล้กัน เป็นข้อมูลย้อนหลัง ไม่ได้บอกว่าครั้งหน้าจะรับหรือต้านอยู่"}</p>`;
}
/* Editing: `editing` holds the typed texts, one per level */
let editing = null;
const typed = () => [...document.querySelectorAll("#levelForm input")].map(i => i.value);
const kindOf = t => { const p = priceOf(t), c = stockPage.close; return !p || !has(c) ? `<span class="dim">ใหม่</span>` : p > c ? `<b class="down">ต้าน</b>` : `<b class="up">รับ</b>`; };
function redrawChart() { // leaves the form alone: replacing it would swallow the tap that caused this
  editing = typed();
  $("chartArea").innerHTML = chart();
  document.querySelectorAll("#levelForm .lvrow > span").forEach((s, i) => s.innerHTML = kindOf(editing[i]));
}
const redraw = () => { $("chartBox").outerHTML = chartBox(); };
function levelForm(problem = "") {
  const close = stockPage.close;
  return `<h2>แก้ไขแนวรับ–แนวต้าน</h2><form id="levelForm" class="card"><p class="dim" style="margin-top:0">ราคาล่าสุด <b class="num">${num(close)}</b> · สูงกว่านี้เป็นแนวต้าน ต่ำกว่านี้เป็นแนวรับ</p>
    ${editing.map((t, i) => `<div class="lvrow"><span>${kindOf(t)}</span><input type="text" inputmode="decimal" autocomplete="off" maxlength="12" value="${esc(t)}" placeholder="ราคา" aria-label="ราคาแนวที่ ${i + 1}"><button type="button" class="btn" data-act="lv-del" data-i="${i}" aria-label="ลบแนวที่ ${i + 1}">ลบ</button></div>`).join("") || `<p class="dim">ไม่มีแนว</p>`}
    ${problem ? `<div class="note" role="alert">${esc(problem)}</div>` : ""}
    <div class="tags"><button type="button" class="btn" data-act="lv-add">+ เพิ่มแนว</button><button class="btn">บันทึก</button><button type="button" class="btn" data-act="lv-cancel">ยกเลิก</button></div></form>`;
}
function priceOf(text) {
  const t = text.replace(/,/g, "").trim();
  return /^\d+(\.\d+)?$/.test(t) ? Math.round(+t * 100) / 100 : 0;
}
const MAX_LEVELS = 12;
function levelAction(act, i) {
  const t = stockPage.ticker;
  if (act === "lv-edit") {
    const lv = shownLevels() || {support: [], resistance: []};
    editing = [...lv.resistance, ...lv.support].map(l => l.price).sort((a, b) => b - a).map(p => p.toFixed(2));
  } else if (act === "lv-reset") { delete myLevels[t]; keepLevels(); }
  else if (act === "lv-cancel") editing = null;
  else if (act === "lv-del") editing = typed().filter((_, k) => k !== i);
  else if (act === "lv-add") editing = [...typed(), ""];
  redraw();
  if (act === "lv-edit") document.querySelector("svg.chart")?.scrollIntoView({block: "start"});
  if (act === "lv-add") [...document.querySelectorAll("#levelForm input")].at(-1).focus();
}
function keepLevels() { store.set("myLevels", myLevels); saveWatch(); }
function saveLevels() {
  editing = typed();
  const texts = editing.filter(t => t.trim()), prices = texts.map(priceOf), close = stockPage.close;
  const bad = texts.find((t, k) => !prices[k]), far = has(close) && texts.find((t, k) => prices[k] > close * 5 || prices[k] < close / 5);
  const problem = bad ? `"${bad}" ไม่ใช่ราคาที่ใช้ได้` : far ? `"${far}" ห่างจากราคาล่าสุดเกิน 5 เท่า ตรวจตัวเลขอีกครั้ง` : texts.length > MAX_LEVELS ? `ตั้งได้ไม่เกิน ${MAX_LEVELS} แนว` : "";
  if (problem) { redraw(); const f = $("levelForm"); f.previousElementSibling.remove(); f.outerHTML = levelForm(problem); return; }
  myLevels[stockPage.ticker] = [...new Set(prices)].sort((a, b) => b - a);
  editing = null;
  keepLevels();
  redraw();
}
/* 1 Jan 2027: for a few hours only one support could be set. It takes the place of the scan's supports. */
async function upgradeMySupport() {
  const old = store.get("mySupport", {});
  for (const t of Object.keys(old)) {
    try {
      const d = await api("stock/" + encodeURIComponent(t));
      if (d.state !== "ready") continue;
      if (!own(t)) myLevels[t] = [...(d.views.week.levels?.resistance || []).map(l => Math.round(l.price * 100) / 100), old[t]];
    } catch { continue; } // next start
    delete old[t];
    keepLevels();
    store.set("mySupport", old);
  }
}
/* Dragging a level: only while editing, so that scrolling the page never moves one */
let drag = null;
const svgY = (svg, e) => { const b = svg.getBoundingClientRect(); return (e.clientY - b.top) / b.height * scale.H; };
view.addEventListener("change", e => { if (e.target.closest("#levelForm")) redrawChart(); });
view.addEventListener("pointerdown", e => {
  const svg = e.target.closest?.("svg.editing");
  if (!svg || drag || e.button) return;
  const y = svgY(svg, e), reach = 24 / svg.getBoundingClientRect().height * scale.H; // a fingertip
  const held = e.target.closest("circle, text")?.closest(".grab");
  const near = held ? {g: held, off: held.dataset.y - y} : [...svg.querySelectorAll(".grab")].map(g => ({g, off: +g.dataset.y - y})).sort((a, b) => Math.abs(a.off) - Math.abs(b.off))[0];
  if (!near || Math.abs(near.off) > reach) return;
  document.activeElement?.blur(); // closes the keyboard; a typed price is kept
  const g = svg.isConnected ? near.g : null;
  if (!g) return;
  drag = {svg, g, off: near.off, i: +g.dataset.i, id: e.pointerId, moved: false};
  svg.setPointerCapture(e.pointerId);
  g.parentNode.append(g); // on top of the others
});
view.addEventListener("pointermove", e => {
  if (!drag || e.pointerId !== drag.id) return;
  const y = Math.max(scale.top, Math.min(scale.top + scale.height, svgY(drag.svg, e) + drag.off));
  if (!drag.moved && Math.abs(y - drag.g.dataset.y) < 4) return; // a tap is not a move
  drag.moved = true;
  const price = Math.max(.01, scale.hi - (y - scale.top) / scale.height * (scale.hi - scale.lo)).toFixed(2), up = +price > stockPage.close, color = up ? "#F08D8D" : "#7FD6A0";
  drag.g.setAttribute("transform", `translate(0 ${y - drag.g.dataset.y})`);
  drag.g.querySelector("path").setAttribute("stroke", color);
  drag.g.querySelector("circle").setAttribute("fill", color);
  const tag = drag.g.querySelector(".tag");
  tag.textContent = `${up ? "ต้าน" : "รับ"} · ${num(+price)}`; tag.setAttribute("fill", color); tag.setAttribute("opacity", 1);
  const input = document.querySelectorAll("#levelForm input")[drag.i];
  input.value = price;
  input.parentNode.firstElementChild.innerHTML = kindOf(price);
});
view.addEventListener("pointerup", e => { if (drag?.id === e.pointerId) { const moved = drag.moved; drag = null; if (moved) redrawChart(); } });
view.addEventListener("pointercancel", e => { // the system took the touch: back to where the line was
  if (drag?.id !== e.pointerId) return;
  document.querySelectorAll("#levelForm input")[drag.i].value = editing[drag.i];
  drag = null;
  redrawChart();
});
const chartBox = () => `<div id="chartBox">${views.day ? chips("mode", [["week", "รายสัปดาห์"], ["day", "รายวัน"]], viewKey()) : ""}${chips("range", RANGES[viewKey()].map(([v, t]) => [String(v), t]), String(range[viewKey()]))}<div id="chartArea">${chart()}</div>${levelList(shownLevels())}</div>`;
view.addEventListener("pointerdown", readout);
view.addEventListener("pointermove", readout);
function readout(e) {
  const svg = e.target.closest?.("svg.chart");
  if (!svg || drag) return;
  const b = visibleBars(), box = svg.getBoundingClientRect(), step = 634 / b.length;
  const i = Math.max(0, Math.min(b.length - 1, Math.floor((e.clientX - box.left) / box.width * 700 / step))), c = b[i];
  $("cross").setAttribute("d", `M${(i + .5) * step} 0V535`);
  $("readout").textContent = `${viewKey() === "day" ? "วันที่" : "สัปดาห์สิ้นสุด"} ${day(c[0])} · เปิด ${num(c[1])} สูง ${num(c[2])} ต่ำ ${num(c[3])} ปิด ${num(c[4])} · RSI ${has(c[7]) ? num(c[7], 0) : "ไม่มีข้อมูล"}`;
}

/* ---------- screens ---------- */
let scanTab = store.get("scanTab", "match"), sector = "", index = "SPY";
const SCAN_TEXT = {
  match: "ผ่านทั้งสองชุด: Stage 2 + Mansfield และ Minervini",
  stage2: "ขาขึ้น (Stage 2) และ Mansfield RS เป็นบวกหรือกำลังขึ้น",
  minervini: "",
  stage4: "ขาลง: ใต้เส้น WMA30 ที่กำลังลง และ RS Rating ต่ำ — ใช้ศึกษาฝั่ง short",
  stage3: "ใต้เส้น WMA30 ที่เริ่มแบน — เฝ้าดูก่อนเข้าขาลง",
};
function drawScan(d) {
  const isShort = scanTab === "stage4" || scanTab === "stage3";
  let rows = isShort ? d[scanTab].rows : d[scanTab];
  const found = scanTab === "minervini" ? d.minervini_count : rows.length;
  let h = chips("scan", [["match", "🎯 ผ่านครบ"], ["stage2", "ขาขึ้น"], ["minervini", "Minervini"], ["stage4", "ขาลง"], ["stage3", "เฝ้ายอด"]], scanTab) + metaNotes(d.meta, d.state);
  const text = scanTab === "minervini" ? `RS Rating มากกว่า ${d.meta.rs_min} เรียงตาม % ที่ผ่านเกณฑ์ Minervini` : SCAN_TEXT[scanTab];
  h += `<div class="line"><div class="grow"><b>พบ ${found} ตัว</b> <span class="dim">จาก ${d.meta.total}</span><div class="dim">${text}</div></div>${isShort || FILES ? "" : `<button class="btn" data-act="refresh" ${d.state === "updating" ? "disabled" : ""}>อัปเดต</button>`}</div>${priceTime(d.meta)}`;
  if (scanTab === "minervini" && d.fallback) h += `<div class="note">ไม่มีหุ้นผ่านเกณฑ์นี้ รายการด้านล่างคือรายชื่อสำรองที่ผ่อนเกณฑ์แล้ว ไม่ใช่หุ้นที่ผ่าน</div>`;
  if (scanTab === "match" && !d.sector_list_ok) h += `<div class="note">โหลดรายชื่อกลุ่มหุ้นไม่ได้ หลายตัวจึงไม่มีกลุ่ม</div>`;
  if (isShort) {
    if (d.failed) h += `<div class="note">โหลดข้อมูล short ไม่ได้ ${d.failed} จาก ${d.needed} ตัว จึงถูกตัดออก — รายการนี้อาจไม่ครบ</div>`;
    const left = [d[scanTab].too_high && `short ratio สูงเกินเกณฑ์ ${d[scanTab].too_high} ตัว`, d[scanTab].no_data.length && `ไม่มีข้อมูล short ${d[scanTab].no_data.length} ตัว`].filter(Boolean);
    if (left.length) h += `<p class="dim">ตัดออก: ${left.join(" · ")}</p>`;
  }
  const names = [...new Set(rows.map(r => r.sector))].sort();
  if (!names.includes(sector)) sector = "";
  if (names.length > 1) h += chips("sector", [["", "ทุกกลุ่ม"], ...names.map(n => [esc(n), `${esc(n === "Unclassified" ? "ไม่ระบุกลุ่ม" : n)} ${rows.filter(r => r.sector === n).length}`])], esc(sector));
  if (sector) rows = rows.filter(r => r.sector === sector);
  const blind = d.meta.benchmark === "missing" && scanTab !== "minervini";
  h += rows.map(r => card(r, isShort ? `<div class="dim">Short ratio <b class="num">${num(r.short_ratio, 1)}</b> วัน (ข้อมูล ${day(r.short_date)})${r.short_suspect ? ` <span class="warnc">⚠ ค่าต่ำผิดปกติ ควรตรวจซ้ำ</span>` : ""} · งบถัดไป ${r.next_earnings ? day(r.next_earnings) : "ไม่ระบุ"}</div>` : "")).join("")
    || `<p class="center">${blind ? "ยังประเมินไม่ได้ เพราะไม่มีข้อมูลดัชนีอ้างอิง" : "ตอนนี้ไม่มีหุ้นผ่านเกณฑ์นี้"}</p>`;
  view.innerHTML = h;
}
const SCAN_WAIT = "กำลังสแกนหุ้นราว 500 ตัว<br><span class='dim'>ครั้งแรกของวันอาจใช้เวลาหลายนาที เปิดหน้าอื่นรอได้</span>";

function drawStock(d) {
  const r = d.row;
  $("title").textContent = r.ticker;
  views = d.views;
  editing = null;
  stockPage = {ticker: r.ticker, close: r.last_close};
  const pass = (k, t) => `<span class="badge ${d.passes[k] === null ? "dim" : d.passes[k] ? "up" : "down"}">${d.passes[k] === null ? "–" : d.passes[k] ? "✓" : "✗"} ${t}</span>`;
  const kv = (a, b) => `<div class="kv"><span>${a}</span><span class="num">${b}</span></div>`;
  const yes = v => v === true ? `<span class="up">✓ ใช่</span>` : v === false ? `<span class="down">✗ ไม่ใช่</span>` : "ไม่มีข้อมูล";
  const v = d.vcp || {}, vdu = d.entry?.volume_dry_up || {}, c = d.canslim || {};
  const checks = Object.entries(d.checks || {}), ok = checks.filter(x => x[1] === true).length;
  view.innerHTML = metaNotes(d.meta, d.state) + `
    <div class="line"><div class="grow"><div class="dim">${[d.name, r.sector !== "Unclassified" && r.sector].filter(Boolean).map(esc).join(" · ")}</div><div class="big num">$${num(r.last_close)}</div></div>${starBtn(r.ticker)}</div>
    <div class="tags">${stageBadge(r.stage)}${pass("match", "ผ่านครบ")}${pass("stage2", "ขาขึ้น")}${pass("minervini", "Minervini")}</div>
    ${r.liquidity_passed === false ? `<div class="note" style="margin-top:10px">สภาพคล่องต่ำกว่าเกณฑ์ จึงไม่ติดตารางสแกน</div>` : ""}
    <h2>กราฟราคา</h2>${chartBox()}
    <h2>RSI (${rsiCfg.period})</h2><div class="card">${kv("รายวัน", `${rsiNum(r.rsi_day)} ${rsiWord(r.rsi_day)}`)}${kv("รายสัปดาห์", `${rsiNum(r.rsi_week)} ${rsiWord(r.rsi_week)}`)}</div>
    <p class="dim">เกิน ${rsiCfg.high} = ซื้อมาก, ต่ำกว่า ${rsiCfg.low} = ขายมาก หุ้นขาขึ้นแรงอยู่เหนือ ${rsiCfg.high} ได้นาน จึงไม่ใช่สัญญาณขายในตัวเอง และไม่ได้ใช้คัดหุ้น</p>
    <h2>จุดเข้า</h2><div class="card">
      ${kv("ราคา Pivot", num(d.pivot.pivot_price))}${kv("เบรกเอาต์แล้ว", yes(d.pivot.breakout))}
      ${kv("วอลุ่มแห้ง (VDU)", `${has(vdu.ratio_pct) ? num(vdu.ratio_pct, 0) + "% ของค่าเฉลี่ย" : "ไม่มีข้อมูล"} ${vdu.is_vdu ? `<span class="up">✓</span>` : ""}`)}
      ${kv("คลื่น VCP", esc(v.contraction_count_label || "ไม่มีข้อมูล"))}${kv("VCP บีบแคบลงเรื่อย ๆ", yes(v.progressive_tightening))}
      ${kv("รูปแบบราคา", d.patterns.map(p => PATTERN[p] || esc(p)).join(", ") || "ไม่พบ")}</div>
    ${d.week_open ? `<p class="dim">สัปดาห์นี้ยังไม่ปิด วอลุ่มและการเบรกเอาต์อาจเปลี่ยนได้</p>` : ""}
    <h2>ความแข็งแรงเทียบตลาด</h2><div class="card">
      ${kv("RS Rating", num(r.rs_rating, 0))}${kv("Mansfield RS", `${signed(r.mansfield_rs, 1, "")} ${DIR[r.mansfield_direction] || ""}`)}
      ${kv("ห่างจาก WMA30", signed(r.vs_wma30_pct))}${kv("ทิศทาง WMA30", DIR[r.wma30_slope] || "ไม่มีข้อมูล")}</div>
    <h2>เกณฑ์ Minervini — ผ่าน ${ok} จาก ${checks.length}</h2><div class="card">${checks.map(([k, x]) => kv(CHECKS[k] || esc(k), x === true ? `<span class="up">✓</span>` : x === false ? `<span class="down">✗</span>` : "–")).join("")}</div>
    <h2>CANSLIM</h2><div class="card">
      ${kv("C กำไรไตรมาสล่าสุดโต", signed(c.C_current_qtr_earnings_growth_pct))}${kv("A กำไรรายปีโต", signed(c.A_annual_earnings_growth_pct))}
      ${kv("N ใกล้จุดสูงสุดใหม่", yes(c.N_near_new_highs))}${kv("S วอลุ่มสนับสนุน", yes(c.S_volume_confirms))}
      ${kv("L เป็นผู้นำ", yes(c.L_relative_strength_leader))}${kv("I สถาบันถือ", has(c.I_institutional_pct) ? num(c.I_institutional_pct, 1) + "%" : "ไม่มีข้อมูล")}
      ${kv("M ตลาดเป็นขาขึ้น", yes(c.M_market_in_uptrend))}</div>
    ${d.fundamentals ? "" : `<p class="dim">ข้อมูลงบ (C, A, I) มีเฉพาะหุ้นที่ติดตาราง "ผ่านครบ" หรือ "Minervini"</p>`}
    ${priceTime(d.meta)}<p class="dim">ใช้คัดกรองและศึกษา ไม่ใช่คำแนะนำซื้อขาย</p>`;
}

const QUAD = {Leading: ["นำตลาด", "up"], Improving: ["เริ่มฟื้น", "warnc"], Weakening: ["เริ่มอ่อน", "warnc"], Lagging: ["ตามหลัง", "down"]};
const FLOW = {Inflow: ["เงินไหลเข้า", "up"], Outflow: ["เงินไหลออก", "down"]};
function drawSectors(d) {
  const order = ["Leading", "Improving", "Weakening", "Lagging"];
  const group = (q, rows) => rows.length ? `<h2>${q ? QUAD[q][0] : "จัดตำแหน่งไม่ได้"} (${rows.length})</h2>` + rows.map(r => `<div class="card">
    <div class="line"><span class="grow"><b>${esc(r.sector)}</b> <span class="dim">${esc(r.etf)}</span></span>${FLOW[r.flow] ? `<span class="badge ${FLOW[r.flow][1]}">${FLOW[r.flow][0]}</span>` : ""}</div>
    <div class="dim">เทียบ ${esc(d.benchmark)}: วันนี้ ${signed(r.day_vs_bench)} · 1 ด. ${signed(r.performance?.["1M"])} · 3 ด. ${signed(r.performance?.["3M"])}</div>
    <div class="tags">${stageBadge(r.stage)}<span class="badge dim">Mansfield ${has(r.mansfield) ? num(r.mansfield, 1) : "ไม่มีข้อมูล"}</span></div></div>`).join("") : "";
  const by = q => d.rows.filter(r => (r.quadrant || null) === q).sort((a, b) => (b.mansfield ?? -99) - (a.mansfield ?? -99));
  view.innerHTML = (d.state === "updating" ? `<div class="note" role="status">กำลังอัปเดตข้อมูล…</div>` : "")
    + (d.benchmark_ok ? "" : `<div class="note">ไม่มีราคา ${esc(d.benchmark)} จึงเทียบความแข็งแรงไม่ได้</div>`)
    + (d.rows.some(r => r.benchmark_lags) ? `<div class="note">ราคา ${esc(d.benchmark)} เก่ากว่าบางกลุ่ม ค่าเทียบอาจช้ากว่าหนึ่งวันขึ้นไป</div>` : "")
    + `<p class="dim">ดูว่าเงินหมุนไปกลุ่มไหน จาก ETF ของแต่ละกลุ่มเทียบ ${esc(d.benchmark)} รายสัปดาห์</p>` + [...order, null].map(q => group(q, by(q))).join("");
}

function drawMarket(d) {
  const t = d.trend, b = d.breadth, h = d.health;
  views = {week: {bars: d.bars}};
  stockPage = editing = null;
  const box = (a, big, small) => `<div class="card"><div class="dim">${a}</div><div class="big">${big}</div><div class="dim">${small}</div></div>`;
  view.innerHTML = chips("index", [["SPY", "S&amp;P 500"], ["QQQ", "NASDAQ 100"], ["IWM", "หุ้นเล็ก"], ["DIA", "Dow Jones"]], index)
    + (d.state === "updating" ? `<div class="note" role="status">กำลังอัปเดตข้อมูล…</div>` : "")
    + `<div class="line"><span class="sym grow">${esc(d.ticker)} <span class="num">${t ? num(t.price) : ""}</span></span>${stageBadge(d.stage)}</div>${chartBox()}
    <div class="grid">
      ${box("ห่างจาก WMA30", t ? signed(t.distance_pct) : "ไม่มีข้อมูล", t ? `เส้น${DIR[t.slope]} ${t.slope_weeks} สัปดาห์` : "")}
      ${box("เกณฑ์ Minervini", h.error ? "ไม่มีข้อมูล" : num(h.match_pct, 0) + "%", h.error ? "" : h.match_pct >= 70 ? "ขาขึ้นยืนยันแล้ว" : "ยังไม่ยืนยันขาขึ้น")}
      ${box("เส้น A/D", b && has(b.ad_rising_10w) ? (b.ad_rising_10w ? `<span class="up">ขึ้น</span>` : `<span class="down">ลง</span>`) : "ไม่มีข้อมูล", "เทียบ 10 สัปดาห์ก่อน")}
      ${box("Momentum Index", b ? signed(b.mi_now, 1, "") : "ไม่มีข้อมูล", b ? `อยู่ฝั่งนี้${b.mi_since_capped ? "อย่างน้อย" : ""} ${b.mi_weeks_on_side} สัปดาห์` : "")}
    </div>
    ${d.divergence === "negative" ? `<div class="note" style="margin-top:10px">ดัชนีใกล้จุดสูงสุด แต่หุ้นส่วนใหญ่ไม่ขึ้นตาม — สัญญาณเตือน</div>` : d.divergence === "positive" ? `<div class="note" style="margin-top:10px">ดัชนีใกล้จุดต่ำสุด แต่หุ้นส่วนใหญ่เริ่มทรงตัว</div>` : ""}
    <p class="dim">ความกว้างตลาดคิดจากหุ้น S&amp;P 500 จำนวน ${d.breadth_n} ตัว${b ? " ถึงวันที่ " + day(b.last_date) : ""}${d.breadth_fresh ? "" : " (ใช้ข้อมูลเก่า เพราะโหลดใหม่ไม่ได้)"}</p>`;
}

/* Notifications: switched on per phone. PUSH_KEY is the public half of the key made by mobile/push.mjs */
const PUSH_KEY = "BKmxnl9CupcLXCl0acfidWHgCfVtH1rBOCZbgx653n-5QESt6CR5_DIfplrFuoj7jQ3cFHfXa8d_1TFBHmeWxn4";
const keyBytes = k => Uint8Array.from(atob(k.replace(/-/g, "+").replace(/_/g, "/")), c => c.charCodeAt(0));
const saveWatch = () => Promise.all([seerAlerts.write("stars", stars), seerAlerts.write("levels", myLevels)]).catch(() => {});
async function alertBox(problem = "") {
  const box = $("alerts");
  if (!box) return;
  const done = h => { if ($("alerts") === box) box.innerHTML = `<div class="card"><b>🔔 แจ้งเตือน</b>${h}${problem ? `<div class="note" role="alert" style="margin-top:10px">${esc(problem)}</div>` : ""}</div>`; };
  if (!("PushManager" in window && "Notification" in window && "serviceWorker" in navigator)) return done(`<p class="dim">เบราว์เซอร์นี้ส่งแจ้งเตือนไม่ได้ ให้เปิดด้วย Chrome บน Android</p>`);
  if (Notification.permission === "denied") return done(`<p class="dim">แจ้งเตือนของเว็บนี้ถูกปิดไว้ เปิดได้ที่ Chrome > ตั้งค่า > การตั้งค่าเว็บไซต์ > การแจ้งเตือน</p>`);
  const reg = await navigator.serviceWorker.getRegistration(), sub = reg && await reg.pushManager.getSubscription();
  if (!sub) return done(`<p class="dim">เตือนหลังสแกนเสร็จทุกเช้าวันอังคารถึงเสาร์ เมื่อหุ้นติดดาวเปลี่ยน Stage หลุดแนวรับ ผ่านแนวต้าน หรือมีหุ้นใหม่ผ่านครบ</p><button class="btn" data-act="push-on">เปิดแจ้งเตือน</button>`);
  const got = await seerAlerts.read("received");
  done(`<p class="dim">${got ? `เปิดอยู่ · ได้รับล่าสุด ${time(got)}` : "เปิดในเครื่องนี้แล้ว แต่ยังไม่เคยได้รับ ต้องนำรหัสของเครื่องไปใส่ใน GitHub ก่อน (ทำครั้งเดียว)"}</p>
    <div class="tags"><button class="btn" data-act="push-copy">คัดลอกรหัสเครื่องนี้</button><button class="btn" data-act="push-try">ดูตัวอย่าง</button><button class="btn" data-act="push-off">ปิด</button></div><p class="dim">รหัสนี้ใช้ส่งแจ้งเตือนมาที่เครื่องนี้ อย่าโพสต์ในที่สาธารณะ</p>`);
}
async function pushAction(act) {
  const reg = await navigator.serviceWorker.ready;
  if (act === "push-on") {
    if (await Notification.requestPermission() !== "granted") return "ยังไม่ได้รับอนุญาตให้แจ้งเตือน";
    await saveWatch();
    await seerAlerts.write("snapshot", await seerAlerts.current()); // compare from today on
    await reg.pushManager.subscribe({userVisibleOnly: true, applicationServerKey: keyBytes(PUSH_KEY)});
  } else if (act === "push-off") await (await reg.pushManager.getSubscription())?.unsubscribe();
  else if (act === "push-copy") {
    await navigator.clipboard.writeText(JSON.stringify(await reg.pushManager.getSubscription()));
    return "คัดลอกแล้ว";
  } else await seerAlerts.show(reg, {title: "ตัวอย่าง: หุ้นติดดาวเปลี่ยน 1 ตัว", body: "ABC: หลุดแนวรับ 100.00\nผ่านครบใหม่ 2 ตัว: DEF, GHI", page: "#/mine", quiet: false});
  return "";
}

function drawMine(d) {
  drawStars(d);
  if (FILES && PUSH_KEY) { view.insertAdjacentHTML("beforeend", `<div id="alerts"></div>`); alertBox(); }
}
function drawStars(d) {
  if (!stars.length) { view.innerHTML = `<div class="center"><p>ยังไม่มีหุ้นที่ติดดาว</p><p class="dim">กด ☆ ที่หุ้นตัวไหนก็ได้ รายการจะเก็บในเครื่องนี้เท่านั้น</p><a class="btn" style="display:inline-block;line-height:42px" href="#/scan">ไปหน้าสแกน</a></div>`; return; }
  const known = new Map([...d.minervini, ...d.stage2, ...d.match].map(r => [r.ticker, r]));
  const match = new Set(d.match.map(r => r.ticker));
  view.innerHTML = metaNotes(d.meta, d.state) + priceTime(d.meta) + stars.map(t => known.has(t)
    ? card(known.get(t), match.has(t) ? `<div class="up">✓ ผ่านครบทั้งสองเกณฑ์</div>` : "")
    : `<div class="card line"><a class="grow" href="#/s/${encodeURIComponent(t)}"><span class="sym">${esc(t)}</span><div class="dim">ไม่ติดตารางขาขึ้นตอนนี้ — แตะเพื่อดูรายละเอียด${own(t) ? ` · <span class="warnc">ตั้งแนวเอง ${own(t).length} เส้น</span>` : ""}</div></a>${starBtn(t)}</div>`).join("");
}

function drawSearch() {
  view.innerHTML = `<form id="find" role="search"><input type="search" id="q" maxlength="10" autocomplete="off" autocapitalize="characters" enterkeyhint="search" placeholder="เช่น NVDA" aria-label="ชื่อย่อหุ้นสหรัฐ"><p class="dim">พิมพ์ชื่อย่อหุ้นสหรัฐ แล้วกดค้นหา</p><button class="btn">ค้นหา</button></form>`;
  $("q").focus();
}

/* ---------- navigation ---------- */
function route() {
  turn++; clearTimeout(timer);
  const [, page = "market", arg] = location.hash.split("/");
  const titles = {market: "ภาพตลาด", scan: "สแกนหุ้น", sectors: "กลุ่มหุ้น", mine: "ของฉัน", search: "ค้นหาหุ้น"};
  $("title").textContent = titles[page] || "หุ้น";
  document.querySelectorAll("nav a").forEach(a => a.hash === "#/" + page ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current"));
  scrollTo(0, 0);
  if (page === "search") return drawSearch();
  waiting("กำลังโหลด…");
  if (page === "s" && arg) {
    let t = arg; try { t = decodeURIComponent(arg); } catch { /* the server rejects it */ }
    $("title").textContent = t;
    return load("stock/" + encodeURIComponent(t.toUpperCase()), SCAN_WAIT, drawStock);
  }
  if (page === "scan") return load(scanTab === "stage4" || scanTab === "stage3" ? "short" : "scan", SCAN_WAIT, drawScan);
  if (page === "sectors") return load("sectors", "กำลังคำนวณ 11 กลุ่มหุ้น<br><span class='dim'>ครั้งแรกราว 1 นาที</span>", drawSectors);
  if (page === "mine") return load("scan", SCAN_WAIT, drawMine);
  return load("market?index=" + index, "กำลังอ่านภาพตลาด<br><span class='dim'>ครั้งแรกราว 1 นาที</span>", drawMarket);
}
$("searchBtn").onclick = () => location.hash = "#/search";
view.addEventListener("submit", e => { e.preventDefault(); if (e.target.id === "levelForm") return saveLevels(); const q = $("q").value.trim().toUpperCase(); if (q) location.hash = "#/s/" + encodeURIComponent(q); });
view.addEventListener("click", async e => {
  const b = e.target.closest("button");
  if (!b) return;
  if (b.dataset.star) {
    const t = b.dataset.star, on = !stars.includes(t);
    stars = on ? [...stars, t] : stars.filter(x => x !== t);
    store.set("stars", stars);
    saveWatch();
    b.textContent = on ? "★" : "☆"; b.setAttribute("aria-pressed", on);
  } else if (b.dataset.chip) {
    const v = b.dataset.v;
    if (b.dataset.chip === "range" || b.dataset.chip === "mode") {
      if (b.dataset.chip === "mode") { mode = v; store.set("mode", v); } else { range[viewKey()] = +v; store.set("range", range); }
      if (editing) editing = typed();
      redraw();
      return;
    }
    if (b.dataset.chip === "scan") { scanTab = v; sector = ""; store.set("scanTab", v); }
    if (b.dataset.chip === "sector") sector = v;
    if (b.dataset.chip === "index") index = v;
    route();
  } else if (b.dataset.act?.startsWith("lv-")) levelAction(b.dataset.act, +b.dataset.i);
  else if (b.dataset.act?.startsWith("push-")) {
    b.disabled = true;
    if (b.dataset.act === "push-on") b.textContent = "กำลังเปิด… อาจนานถึง 1 นาที";
    let text;
    try { text = await pushAction(b.dataset.act); } catch (err) { text = "ทำไม่สำเร็จ: " + err.message; }
    alertBox(text);
  } else if (b.dataset.act === "retry") route();
  else if (b.dataset.act === "refresh") {
    b.disabled = true;
    try { await api("refresh", {method: "POST", headers: {"X-App": "mobile"}}); } catch { /* route() reports it */ }
    route();
  }
});
addEventListener("hashchange", route);
if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch(() => {});
if ("serviceWorker" in navigator) navigator.serviceWorker.addEventListener("message", e => {
  if (!e.data?.page) return;
  if (location.hash === e.data.page) route(); else location.hash = e.data.page;
});
saveWatch(); // stars from before notifications existed
upgradeMySupport();
route();
