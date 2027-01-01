/*
 * Service worker SimpanAja.
 * Hanya menyimpan "kulit" aplikasi (daftar SHELL) agar bisa dibuka saat offline.
 * Permintaan lain, termasuk /download dan /health di server API, tidak pernah
 * disentuh maupun disimpan.
 *
 * Naikkan VERSION setiap kali ikon, font, atau manifest berubah.
 */
const VERSION = "v2";
const CACHE = `simpanaja-${VERSION}`;
const SHELL = [
  "./",
  "manifest.json",
  "fonts/plus-jakarta-sans.woff2",
  "icons/icon-192.png",
  "icons/icon-512.png",
  "icons/apple-touch-icon.png",
].map((path) => new URL(path, self.registration.scope).href);
const HOME = SHELL[0];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(CACHE)
      .then((cache) => cache.addAll(SHELL.map((url) => new Request(url, { cache: "reload" }))))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(keys.filter((key) => key.startsWith("simpanaja-") && key !== CACHE).map((key) => caches.delete(key)))
      )
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const { request } = event;
  if (request.method !== "GET") return;

  // Abaikan ?text=... dari menu Bagikan agar tetap dikenali sebagai halaman utama.
  const url = new URL(request.url);
  const address = url.origin + url.pathname;

  if (request.mode === "navigate" && (address === HOME || address === `${HOME}index.html`)) {
    // Halaman: utamakan versi terbaru, pakai simpanan bila offline.
    event.respondWith(
      fetch(request)
        .then((response) => {
          if (response.ok) {
            const copy = response.clone();
            event.waitUntil(caches.open(CACHE).then((cache) => cache.put(HOME, copy)));
          }
          return response;
        })
        .catch(() => caches.match(HOME))
    );
  } else if (SHELL.includes(address)) {
    // Ikon, font, manifest: utamakan simpanan.
    event.respondWith(caches.match(address).then((hit) => hit || fetch(request)));
  }
});
