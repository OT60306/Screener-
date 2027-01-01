// node --test tests/push.test.mjs
import assert from "node:assert/strict";
import {createPublicKey, generateKeyPairSync, verify} from "node:crypto";
import {createServer} from "node:http";
import {createRequire} from "node:module";
import {test} from "node:test";
import {authorization, publicKey, send, subscriptions, waitUntilOnline} from "../mobile/push.mjs";

const {snapshot, compose} = createRequire(import.meta.url)("../mobile/static/alerts.js");
const star = over => ({stage: 2, close: 100, support: 90, resistance: 110, match: true, ...over});
const state = (over = {}, stars = {AAA: star()}) => ({at: "x", match: ["AAA"], spy: 1, stars, ...over});
const body = (a, b) => compose(a, b).body;

test("nothing changed is said quietly", () => {
  const n = compose(state(), state());
  assert.equal(n.quiet, true);
  assert.match(n.body, /ไม่มีอะไรเปลี่ยน/);
});
test("each change of a starred stock", () => {
  assert.match(body(state(), state({}, {AAA: star({close: 89})})), /^AAA: หลุดแนวรับ 90.00$/);
  assert.match(body(state(), state({}, {AAA: star({close: 111})})), /^AAA: ผ่านแนวต้าน 110.00$/);
  assert.match(body(state(), state({}, {AAA: star({stage: 3})})), /^AAA: เปลี่ยนเป็น Stage 3/);
  const left = compose(state(), state({match: []}, {AAA: star({match: false})}));
  assert.match(left.body, /หลุดจากตาราง/);
  assert.equal(left.page, "#/s/AAA");
});
test("a split is not called a broken support", () => {
  const text = body(state(), state({}, {AAA: star({close: 50})}));
  assert.match(text, /แตกหุ้น/);
  assert.doesNotMatch(text, /หลุดแนวรับ/);
});
test("missing readings and a newly starred stock raise nothing", () => {
  assert.equal(compose(state({}, {AAA: star({stage: null, support: null, close: null})}), state()).quiet, true);
  assert.equal(compose(state({}, {}), state()).quiet, true);
});
test("market change and new matches; a starred stock is not listed twice", () => {
  const b = state({spy: 2, match: ["AAA", "BBB", "C", "D", "E", "F", "G"]});
  assert.match(body(state(), b), /SPY.*Stage 2 ขาขึ้น\nผ่านครบใหม่ 6 ตัว: BBB, C, D, E, F …$/);
  assert.equal(body(state({match: []}, {AAA: star({match: false})}), state()), "AAA: เข้าตารางผ่านครบ");
});
test("snapshot keeps what compose needs", () => {
  const s = snapshot({generated_at: "t", match: [{ticker: "AAA"}]}, 2, [{ticker: "AAA", stage: 2, last_close: 5, support_price: 4, resistance_price: null}]);
  assert.deepEqual(s, {at: "t", match: ["AAA"], spy: 2, stars: {AAA: {stage: 2, close: 5, support: 4, resistance: null, own: null, match: true}}});
  assert.deepEqual(snapshot({match: []}, 1, [{ticker: "AAA"}], {AAA: [95]}).stars.AAA.own, [95]);
});
test("the owner's own levels replace the scan's", () => {
  const to = (close, own) => compose(state(), state({}, {AAA: star({close, own})}));
  assert.match(to(94, [120, 95]).body, /^AAA: หลุดแนวรับที่คุณตั้ง 95.00$/);
  assert.match(to(88, [95, 91]).body, /หลุดแนวรับที่คุณตั้ง 91.00 และ 95.00$/);
  assert.match(to(106, [105]).body, /^AAA: ผ่านแนวต้านที่คุณตั้ง 105.00$/);
  assert.equal(to(89, [80]).quiet, true); // under the scan's 90
  assert.equal(to(111, [120]).quiet, true); // over the scan's 110
  assert.equal(to(89, []).quiet, true); // he removed every level
  assert.match(to(50, [95]).body, /ควรตั้งแนวใหม่/);
  assert.equal(compose(state({}, {AAA: star({close: 94})}), state({}, {AAA: star({close: 93, own: [95]})})).quiet, true); // already under
});

const jwk = generateKeyPairSync("ec", {namedCurve: "P-256"}).privateKey.export({format: "jwk"});
test("the signature is valid for the push service", () => {
  const [, head, claims, sig, key] = authorization(jwk, "https://push.example/a/b", "https://site.example", 0).match(/^vapid t=([^.]+)\.([^.]+)\.([^,]+), k=(.+)$/);
  assert.equal(key, publicKey(jwk));
  assert.equal(Buffer.from(key, "base64url").length, 65);
  assert.deepEqual(JSON.parse(Buffer.from(claims, "base64url")), {aud: "https://push.example", exp: 43200, sub: "https://site.example"});
  const {d, ...pub} = jwk;
  assert.ok(verify("sha256", Buffer.from(`${head}.${claims}`), {key: createPublicKey({key: pub, format: "jwk"}), dsaEncoding: "ieee-p1363"}, Buffer.from(sig, "base64url")));
});
test("codes: one per line, errors never repeat the code", () => {
  assert.deepEqual(subscriptions('{"endpoint":"https://a/1"}\r\n\n{"endpoint":"https://b/2"}\n'), ["https://a/1", "https://b/2"]);
  assert.throws(() => subscriptions("secret-thing"), e => !e.message.includes("secret") && /line 1/.test(e.message));
  assert.throws(() => subscriptions('{"endpoint":"http://a/1"}'), /https/);
});
test("sends an empty message, reports an expired phone, waits for the right scan", async () => {
  const seen = [];
  const server = createServer((q, r) => {
    seen.push([q.method, q.url.split("?")[0], q.headers.ttl, q.headers["content-length"]]);
    if (q.url.startsWith("/data")) return r.end(JSON.stringify({generated_at: seen.length < 2 ? "old" : "new"}));
    r.statusCode = q.url === "/gone" ? 410 : 201; r.end();
  }).listen(0, "127.0.0.1");
  await new Promise(r => server.once("listening", r));
  const base = `http://127.0.0.1:${server.address().port}`;
  assert.equal(await waitUntilOnline(base, "new", {tries: 3, pause: 1}), true);
  assert.equal(await waitUntilOnline(base, "other", {tries: 2, pause: 1}), false);
  seen.length = 0;
  const bad = await send(jwk, [`${base}/ok`, `${base}/gone`], "https://site.example");
  assert.deepEqual(seen, [["POST", "/ok", "43200", "0"], ["POST", "/gone", "43200", "0"]]);
  assert.equal(bad.length, 1);
  assert.match(bad[0], /^phone 2: .*expired/);
  server.close();
});
