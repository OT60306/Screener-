/* Tells the subscribed phones that a new scan is online (Web Push, no packages).

     node mobile/push.mjs keygen FILE          new key pair: private key to FILE, public key printed
     node mobile/push.mjs send SITE_URL BUILT  waits until SITE_URL serves the scan BUILT, then sends

   `send` reads two GitHub secrets from the environment: PUSH_PRIVATE_KEY (FILE's
   content) and PUSH_SUBSCRIPTIONS (one code per line, copied from the app).
   The message is empty: the phone works out what changed by itself. Nothing
   secret is ever printed, since the repo's logs are public. */
import {createPrivateKey, generateKeyPairSync, sign} from "node:crypto";
import {writeFileSync} from "node:fs";
import {pathToFileURL} from "node:url";

const b64 = v => Buffer.from(v).toString("base64url");
export const publicKey = jwk => b64(Buffer.concat([Buffer.from([4]), Buffer.from(jwk.x, "base64url"), Buffer.from(jwk.y, "base64url")]));

export function authorization(jwk, endpoint, contact, now = Date.now()) {
  const body = `${b64(JSON.stringify({typ: "JWT", alg: "ES256"}))}.${b64(JSON.stringify({aud: new URL(endpoint).origin, exp: Math.floor(now / 1000) + 12 * 3600, sub: contact}))}`;
  const sig = sign("sha256", Buffer.from(body), {key: createPrivateKey({key: jwk, format: "jwk"}), dsaEncoding: "ieee-p1363"});
  return `vapid t=${body}.${b64(sig)}, k=${publicKey(jwk)}`;
}

export function subscriptions(text) {
  return text.split(/\r?\n/).map(l => l.trim()).filter(Boolean).map((l, i) => {
    let url;
    try { url = new URL(JSON.parse(l).endpoint); } catch { throw new Error(`PUSH_SUBSCRIPTIONS line ${i + 1} is not a code from the app`); }
    if (url.protocol !== "https:") throw new Error(`PUSH_SUBSCRIPTIONS line ${i + 1} is not an https address`);
    return url.href;
  });
}

export async function waitUntilOnline(site, built, {tries = 40, pause = 15000} = {}) {
  for (let i = 0; i < tries; i++) {
    try {
      const r = await fetch(`${site}/data/scan.json?t=${Date.now()}`, {cache: "no-store"});
      if (r.ok && (await r.json()).generated_at === built) return true;
    } catch { /* not reachable yet */ }
    if (i < tries - 1) await new Promise(r => setTimeout(r, pause));
  }
  return false;
}

/* Returns one line per phone that did not accept the message. */
export async function send(jwk, endpoints, contact) {
  const bad = [];
  for (const [i, endpoint] of endpoints.entries()) {
    let why;
    try {
      const r = await fetch(endpoint, {method: "POST", headers: {Authorization: authorization(jwk, endpoint, contact), TTL: "43200", Urgency: "normal", "Content-Length": "0"}});
      why = r.ok ? null : r.status === 404 || r.status === 410 ? "the code has expired: switch notifications on again in the app and replace it" : `refused (${r.status})`;
    } catch { why = "could not be reached"; }
    if (why) bad.push(`phone ${i + 1}: ${why}`);
  }
  return bad;
}

async function main([command, a, b]) {
  if (command === "keygen" && a) {
    const jwk = generateKeyPairSync("ec", {namedCurve: "P-256"}).privateKey.export({format: "jwk"});
    writeFileSync(a, JSON.stringify(jwk), {flag: "wx", mode: 0o600});
    console.log(publicKey(jwk));
  } else if (command === "send" && a && b) {
    const {PUSH_PRIVATE_KEY: key, PUSH_SUBSCRIPTIONS: codes} = process.env;
    if (!key || !codes) return console.log("::notice title=Notifications::not set up, nothing sent");
    let jwk;
    try { jwk = JSON.parse(key); } catch { throw new Error("PUSH_PRIVATE_KEY is not the content of the key file"); }
    const phones = subscriptions(codes);
    if (!await waitUntilOnline(a, b)) throw new Error("the new scan did not come online in time, nothing sent");
    const bad = await send(jwk, phones, a);
    console.log(`::notice title=Notifications::sent to ${phones.length - bad.length} of ${phones.length}`);
    if (bad.length) throw new Error(bad.join("; "));
  } else throw new Error("usage: push.mjs keygen FILE | send SITE_URL BUILT");
}
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main(process.argv.slice(2)).catch(e => { console.log(`::error title=Notifications::${e.message}`); process.exitCode = 1; });
}
