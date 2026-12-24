const CACHE_NAME = "morgens-bot-pwa-v6";
const STATIC_ASSETS = [
  "./manifest.json",
  "./icon-192.png",
  "./icon-512.png"
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(STATIC_ASSETS)).catch(() => {})
  );
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;

  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  // API-Aufrufe und OBS-Overlays niemals cachen
  if (url.pathname.startsWith("/api/") || url.pathname.startsWith("/obs-") || url.pathname.startsWith("/obs/")) return;

  // Statische PWA-Icons / Manifest: Cache-first mit Netzwerk-Fallback & Cache-Backfill
  if (STATIC_ASSETS.some((asset) => url.pathname.endsWith(asset.replace("./", "/")))) {
    event.respondWith(
      caches.match(req).then((cached) => {
        if (cached) return cached;
        return fetch(req).then((resp) => {
          if (resp && resp.ok && resp.type === "basic") {
            const clone = resp.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put(req, clone)).catch(() => {});
          }
          return resp;
        });
      })
    );
    return;
  }

  // Dashboard HTML: Network-first, nur saubere 200-Antworten ohne OAuth-Query cachen
  const isCleanDashboardDoc = (url.pathname === "/" || url.pathname.endsWith("/") || url.pathname.endsWith("/index.html")) && !url.search;
  if (isCleanDashboardDoc) {
    event.respondWith(
      fetch(req)
        .then((resp) => {
          if (resp && resp.ok && resp.type === "basic") {
            const clone = resp.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put(req, clone)).catch(() => {});
          }
          return resp;
        })
        .catch(() =>
          caches.match(req)
            .then((c) => c || caches.match("./"))
            .then((c) => c || new Response("Offline", { status: 503, headers: { "Content-Type": "text/plain; charset=utf-8" } }))
        )
    );
  }
});
