const CACHE_NAME = "morgens-bot-pwa-v19";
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

  // Statische PWA-Icons / Manifest: Network-first mit Cache-Fallback & Backfill
  if (STATIC_ASSETS.some((asset) => url.pathname.endsWith(asset.replace("./", "/")))) {
    event.respondWith(
      fetch(req)
        .then((resp) => {
          if (resp && resp.ok && resp.type === "basic") {
            const clone = resp.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put(req, clone)).catch(() => {});
          }
          return resp;
        })
        .catch(() => caches.match(req))
    );
    return;
  }

  // Dashboard HTML: Network-first, auch für PWA-Shortcuts (?source=pwa / ?tab=...) – OAuth-Callbacks nicht cachen
  const hasOAuthParam = /[?&](?:code|access_token|error)=/i.test(url.search);
  const isCleanDashboardDoc = req.mode === "navigate" && (url.pathname === "/" || url.pathname.endsWith("/") || url.pathname.endsWith("/index.html")) && !hasOAuthParam;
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
