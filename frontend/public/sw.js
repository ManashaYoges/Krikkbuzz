/* Krikbuzz Live unified service worker: B1 wicket push + B2 offline PWA scorecard. */

const CACHE_VERSION = 'v1';
const STATIC_CACHE = `krikbuzz-static-${CACHE_VERSION}`;
const SCORECARD_CACHE = `krikbuzz-scorecard-${CACHE_VERSION}`;
const VALID_CACHES = new Set([STATIC_CACHE, SCORECARD_CACHE]);

const APP_SHELL_ASSETS = [
  '/',
  '/index.html',
  '/manifest.webmanifest',
  '/icons/icon-192.png',
  '/icons/icon-512.png',
];

const STATIC_EXT_RE = /\.(?:js|mjs|css|png|jpg|jpeg|svg|webp|ico|woff2?|webmanifest)$/i;
const PUBLIC_MATCH_DETAIL_RE = /^\/api\/matches\/[^/]+$/;

// ---------------------------------------------------------------------------
// Security helpers
// ---------------------------------------------------------------------------

function resolveSafeMatchUrl(rawUrl) {
  if (typeof rawUrl !== 'string') {
    return '/';
  }
  const trimmed = rawUrl.trim();
  // Only allow same-origin relative paths to prevent open redirects.
  if (trimmed.startsWith('/') && !trimmed.startsWith('//')) {
    return trimmed;
  }
  return '/';
}

function isApprovedPublicScorecardPath(pathname) {
  if (pathname === '/api/matches') {
    return true;
  }
  return PUBLIC_MATCH_DETAIL_RE.test(pathname);
}

function isCacheableResponse(response) {
  if (!response || response.status !== 200) {
    return false;
  }
  const cacheControl = (response.headers?.get?.('Cache-Control') || '').toLowerCase();
  if (cacheControl.includes('no-store') || cacheControl.includes('private')) {
    return false;
  }
  if (response.headers?.get?.('Set-Cookie')) {
    return false;
  }
  return true;
}

function isStaticAssetRequest(request, url) {
  if (url.origin !== self.location.origin) {
    return false;
  }
  if (url.pathname.startsWith('/api/') || url.pathname === '/ws') {
    return false;
  }
  if (url.pathname === '/sw.js') {
    return false;
  }
  return (
    url.pathname.startsWith('/assets/') ||
    url.pathname.startsWith('/icons/') ||
    STATIC_EXT_RE.test(url.pathname)
  );
}

function shouldCacheScorecardRequest(request, url) {
  if (request.method !== 'GET') {
    return false;
  }
  // Never cache authenticated requests or requests bearing tokens.
  if (request.headers?.get?.('Authorization')) {
    return false;
  }
  if (url.searchParams.has('token') || url.searchParams.has('access_token')) {
    return false;
  }
  return isApprovedPublicScorecardPath(url.pathname);
}

async function handleScorecardFetch(request) {
  const cache = await self.caches.open(SCORECARD_CACHE);
  try {
    const networkResponse = await self.fetch(request);
    if (isCacheableResponse(networkResponse)) {
      await cache.put(request, networkResponse.clone());
    }
    return networkResponse;
  } catch {
    const cached = await cache.match(request);
    if (cached) {
      return cached;
    }
    return new Response(
      JSON.stringify({
        detail: 'Offline and no cached scorecard is available.',
        code: 'OFFLINE_NO_CACHE',
      }),
      {
        status: 503,
        headers: { 'Content-Type': 'application/json' },
      }
    );
  }
}

async function handleStaticAssetFetch(request) {
  const cache = await self.caches.open(STATIC_CACHE);
  const cached = await cache.match(request);
  if (cached) {
    return cached;
  }
  const networkResponse = await self.fetch(request);
  if (isCacheableResponse(networkResponse) && networkResponse.type !== 'opaque') {
    await cache.put(request, networkResponse.clone());
  }
  return networkResponse;
}

async function handleNavigationFetch(request) {
  const cache = await self.caches.open(STATIC_CACHE);
  try {
    const networkResponse = await self.fetch(request);
    if (isCacheableResponse(networkResponse)) {
      await cache.put('/index.html', networkResponse.clone());
    }
    return networkResponse;
  } catch {
    const fallback = (await cache.match('/index.html')) || (await cache.match('/'));
    if (fallback) {
      return fallback;
    }
    return new Response('Offline — please reconnect and retry.', {
      status: 503,
      headers: { 'Content-Type': 'text/plain; charset=utf-8' },
    });
  }
}

// ---------------------------------------------------------------------------
// Lifecycle events (B2)
// ---------------------------------------------------------------------------

self.addEventListener('install', (event) => {
  event.waitUntil(
    self.caches
      .open(STATIC_CACHE)
      .then((cache) => cache.addAll(APP_SHELL_ASSETS))
      .then(() => self.skipWaiting())
      .catch(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    self.caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((name) => !VALID_CACHES.has(name))
            .map((obsolete) => self.caches.delete(obsolete))
        )
      )
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const { request } = event;
  // Never intercept or cache non-GET requests (POST, PUT, PATCH, DELETE, etc.).
  if (request.method !== 'GET') {
    return;
  }

  let url;
  try {
    url = new URL(request.url);
  } catch {
    return;
  }

  if (url.protocol !== 'http:' && url.protocol !== 'https:') {
    return;
  }

  if (shouldCacheScorecardRequest(request, url)) {
    event.respondWith(handleScorecardFetch(request));
    return;
  }

  // Never intercept private/unapproved API endpoints or WebSocket upgrades.
  if (url.pathname.startsWith('/api/') || url.pathname === '/ws') {
    return;
  }

  if (request.mode === 'navigate' && url.origin === self.location.origin) {
    event.respondWith(handleNavigationFetch(request));
    return;
  }

  if (isStaticAssetRequest(request, url)) {
    event.respondWith(handleStaticAssetFetch(request));
  }
});

self.addEventListener('message', (event) => {
  const msg = event.data;
  if (!msg || typeof msg !== 'object') {
    return;
  }
  if (msg.type === 'SKIP_WAITING' && self.skipWaiting) {
    self.skipWaiting();
  }
  if (msg.type === 'CLEAR_SCORECARD_CACHE' && self.caches) {
    event.waitUntil(self.caches.delete(SCORECARD_CACHE));
  }
});

// ---------------------------------------------------------------------------
// Web Push events (B1 — preserved verbatim)
// ---------------------------------------------------------------------------

self.addEventListener('push', (event) => {
  let payload = {};
  if (event.data) {
    try {
      payload = event.data.json();
    } catch {
      payload = { body: event.data.text() };
    }
  }

  const title = typeof payload.title === 'string' && payload.title.trim()
    ? payload.title.trim()
    : 'WICKET!';
  const body = typeof payload.body === 'string' && payload.body.trim()
    ? payload.body.trim()
    : 'A wicket just fell in the match.';
  const tag = typeof payload.tag === 'string' && payload.tag.trim()
    ? payload.tag.trim()
    : undefined;
  const url = resolveSafeMatchUrl(payload.url);

  const options = {
    body,
    tag,
    renotify: false,
    data: {
      url,
      match_id: payload.match_id || null,
      seq: payload.seq ?? null,
    },
  };

  event.waitUntil(self.registration.showNotification(title, options));
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const targetUrl = resolveSafeMatchUrl(event.notification?.data?.url);

  event.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((windowClients) => {
      for (const client of windowClients) {
        try {
          const parsed = new URL(client.url);
          if (parsed.pathname === targetUrl && 'focus' in client) {
            return client.focus();
          }
        } catch {
          // Ignore malformed client URLs.
        }
      }
      if (self.clients.openWindow) {
        return self.clients.openWindow(targetUrl);
      }
      return undefined;
    })
  );
});
