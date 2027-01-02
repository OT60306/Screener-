// Network first; the last copy is used only without a connection. Live answers
// (/api/) are never kept. The static site's data/ files are: every screen shows
// the date of the scan they came from.
importScripts("static/alerts.js");
const CACHE = "seer-shell-v3";
const SHELL = ["./", "static/app.js", "static/alerts.js", "static/style.css", "static/icon.svg", "static/manifest.webmanifest"];
self.addEventListener("install", e => e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting())));
self.addEventListener("activate", e => e.waitUntil(caches.keys()
  .then(keys => Promise.all(keys.filter(k => k.startsWith("seer-") && k !== CACHE).map(k => caches.delete(k))))
  .then(() => self.clients.claim())));
self.addEventListener("fetch", e => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin || url.pathname.includes("/api/")) return;
  e.respondWith(fetch(e.request).then(r => {
    if (r.ok) { const copy = r.clone(); caches.open(CACHE).then(c => c.put(e.request, copy)); }
    return r;
  }).catch(() => caches.match(e.request)));
});

// A push is only a signal (it is empty): this phone reads the new scan and compares it with the last one it saw.
self.addEventListener("push", e => e.waitUntil((async () => {
  let n = {title: "สแกนรอบใหม่เสร็จแล้ว", body: "แตะเพื่อดูผล", page: "#/scan", quiet: false};
  try {
    const now = await seerAlerts.current();
    n = seerAlerts.compose(await seerAlerts.read("snapshot"), now);
    await seerAlerts.write("snapshot", now);
  } catch { /* offline again: say only that there is a new scan, and compare next time */ }
  await seerAlerts.write("received", new Date().toISOString()).catch(() => {});
  await seerAlerts.show(self.registration, n);
})()));
self.addEventListener("notificationclick", e => {
  e.notification.close();
  e.waitUntil((async () => {
    const page = e.notification.data?.page || "#/scan";
    const [open] = await self.clients.matchAll({type: "window", includeUncontrolled: true});
    if (!open) return self.clients.openWindow(self.registration.scope + page);
    open.postMessage({page}); // the open app goes there and loads the new data
    return open.focus();
  })());
});
