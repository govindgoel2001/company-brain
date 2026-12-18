'use strict';
// Versioned app-shell cache only. Never caches /api/*, never intercepts non-GET requests.
const VERSION = 'vesper-shell-v4';
const SHELL = [
  '/', '/index.html', '/style.css', '/app.js', '/desk.css', '/desk.js', '/manifest.webmanifest',
  '/icon.svg', '/icon-192.png', '/icon-512.png', '/art.webp', '/fresco.webp',
];

self.addEventListener('install', event => {
  event.waitUntil(
    caches.open(VERSION)
      .then(cache => cache.addAll(SHELL.map(u => new Request(u, { cache: 'reload' }))))
      .then(() => self.skipWaiting()),
  );
});

self.addEventListener('activate', event => {
  event.waitUntil(
    caches.keys()
      .then(keys => Promise.all(keys.filter(k => k.startsWith('vesper-') && k !== VERSION).map(k => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener('fetch', event => {
  const req = event.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin || url.pathname.startsWith('/api/') || url.pathname.startsWith('/team')) return;

  if (req.mode === 'navigate') {
    // Network first so the shell stays current; offline falls back to the cached shell.
    event.respondWith(fetch(req).catch(() => caches.match('/index.html', { cacheName: VERSION })));
    return;
  }
  if (SHELL.includes(url.pathname)) {
    event.respondWith(fetch(req).catch(() => caches.match(url.pathname, { cacheName: VERSION })));
  }
  // Anything else: default browser handling, nothing cached.
});
