"use strict";
/* What a notification says. Used by sw.js (a push arrived) and app.js (preview).
   The starred list and the last state are compared on the phone and never sent anywhere. */
var seerAlerts = (() => {
  const STAGE = {1: "สร้างฐาน", 2: "ขาขึ้น", 3: "ชะลอ/ทำยอด", 4: "ขาลง"};
  const num = v => v.toLocaleString("en-US", {minimumFractionDigits: 2, maximumFractionDigits: 2});
  const STATE = "state-v1"; // not "seer-…": sw.js deletes old caches with that prefix
  const at = k => new URL("state/" + k, self.registration ? self.registration.scope : document.baseURI).href;
  const read = async k => { const r = await (await caches.open(STATE)).match(at(k)); return r ? r.json() : null; };
  const write = async (k, v) => (await caches.open(STATE)).put(at(k), new Response(JSON.stringify(v)));

  /* The state to remember from one scan: {at, match, spy, stars: {T: {...}}}.
     `own` = {T: [prices]} levels edited by the owner; they replace the scan's two. */
  function snapshot(scan, spyStage, rows, own = {}) {
    const match = scan.match.map(r => r.ticker), stars = {};
    for (const r of rows) stars[r.ticker] = {stage: r.stage ?? null, close: r.last_close ?? null, support: r.support_price ?? null,
      resistance: r.resistance_price ?? null, own: own[r.ticker] ?? null, match: match.includes(r.ticker)};
    return {at: scan.generated_at, match, spy: spyStage ?? null, stars};
  }

  function starEvents(t, a, b) {
    const out = [];
    if (a.stage && b.stage && a.stage !== b.stage) out.push(`เปลี่ยนเป็น Stage ${b.stage} ${STAGE[b.stage]}`);
    if (a.close && b.close) {
      const move = b.close / a.close;
      // old levels mean nothing after a split
      if (move < .67 || move > 1.5) out.push(`ราคาเปลี่ยนมากผิดปกติ ${num(a.close)} → ${num(b.close)} (อาจแตกหุ้น${b.own?.length ? " ควรตั้งแนวใหม่" : ""})`);
      else if (b.own) {
        const list = l => l.sort((x, y) => x - y).map(num).join(" และ ");
        const lost = b.own.filter(p => p <= a.close && p > b.close), passed = b.own.filter(p => p > a.close && p <= b.close);
        if (lost.length) out.push(`หลุดแนวรับที่คุณตั้ง ${list(lost)}`);
        if (passed.length) out.push(`ผ่านแนวต้านที่คุณตั้ง ${list(passed)}`);
      } else if (a.support && a.close >= a.support && b.close < a.support) out.push(`หลุดแนวรับ ${num(a.support)}`);
      else if (a.resistance && a.close <= a.resistance && b.close > a.resistance) out.push(`ผ่านแนวต้าน ${num(a.resistance)}`);
    }
    if (a.match !== b.match) out.push(b.match ? "เข้าตารางผ่านครบ" : "หลุดจากตารางผ่านครบ");
    return out.length ? `${t}: ${out.join(", ")}` : null;
  }

  /* -> {title, body, page, quiet} */
  function compose(a, b) {
    const lines = [], changed = [];
    if (!a) return {title: "เริ่มติดตามหุ้นแล้ว", body: `ผ่านครบ ${b.match.length} ตัว · ติดดาว ${Object.keys(b.stars).length} ตัว`, page: "#/mine", quiet: true};
    if (a.spy && b.spy && a.spy !== b.spy) lines.push(`ตลาดรวม (SPY) เปลี่ยนเป็น Stage ${b.spy} ${STAGE[b.spy]}`);
    for (const t of Object.keys(b.stars)) {
      const e = a.stars[t] && starEvents(t, a.stars[t], b.stars[t]);
      if (e) { changed.push(t); lines.push(e); }
    }
    const fresh = b.match.filter(t => !a.match.includes(t) && !changed.includes(t));
    if (fresh.length) lines.push(`ผ่านครบใหม่ ${fresh.length} ตัว: ${fresh.slice(0, 5).join(", ")}${fresh.length > 5 ? " …" : ""}`);
    if (!lines.length) return {title: "สแกนรอบใหม่แล้ว", body: "ไม่มีอะไรเปลี่ยนจากรอบก่อน", page: "#/mine", quiet: true};
    return {title: changed.length ? `หุ้นติดดาวเปลี่ยน ${changed.length} ตัว` : "สแกนรอบใหม่แล้ว", body: lines.join("\n"),
      page: changed.length === 1 ? "#/s/" + encodeURIComponent(changed[0]) : changed.length ? "#/mine" : fresh.length ? "#/scan" : "#/market", quiet: false};
  }

  async function current() {
    const get = async name => {
      const r = await fetch(new URL(`data/${name}.json`, self.registration ? self.registration.scope : document.baseURI), {cache: "no-store"});
      if (r.status === 404) return null; // a starred stock outside the scanned pool
      if (!r.ok) throw new Error(`${name}: ${r.status}`);
      return r.json();
    };
    const stars = await read("stars") || [];
    const [scan, spy, ...stocks] = await Promise.all([get("scan"), get("market-SPY"), ...stars.map(t => get("stock/s_" + encodeURIComponent(t)))]);
    return snapshot(scan, spy && spy.stage, stocks.filter(Boolean).map(s => s.row), await read("levels") || {});
  }
  const show = (registration, n) => registration.showNotification(n.title, {body: n.body, tag: "seer-scan", renotify: !n.quiet, silent: n.quiet, lang: "th", data: {page: n.page}});
  return {snapshot, compose, current, read, write, show};
})();
if (typeof module !== "undefined") module.exports = seerAlerts;
