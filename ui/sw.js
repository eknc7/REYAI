const CACHE_NAME = "reyai-desktop-v20";
const STATIC_ASSETS = [
  "./",
  "./index.html",
  "./styles.css",
  "./app.js",
  "./markdown_dom.js",
  "./manifest.webmanifest",
  "./design_system/tokens.css",
  "./design_system/components.css",
  "./design_system/icons.js",
  "./assets/brand/favicon.svg",
  "./assets/brand/app_icon_obsidian_mor.svg"
];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE_NAME).then((cache) => cache.addAll(STATIC_ASSETS)));
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    )
  );
  self.clients.claim();
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (url.origin !== self.location.origin) {
    event.respondWith(new Response("Forbidden", { status: 403, statusText: "Cross-Origin Blocked" }));
    return;
  }
  // Never intercept /api/ or mutating requests in the Service Worker so SSE streams
  // and 120s GPU model-loading calls are never terminated by SW idle timeouts.
  if (url.pathname.startsWith("/api/") || event.request.method !== "GET") {
    return;
  }
  event.respondWith(
    fetch(event.request)
      .then((resp) => {
        const clone = resp.clone();
        caches.open(CACHE_NAME).then((cache) => cache.put(event.request, clone)).catch(() => {});
        return resp;
      })
      .catch(() => caches.match(event.request))
  );
});
