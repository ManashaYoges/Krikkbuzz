/* Krikbuzz Live service worker for wicket Web Push notifications (B1). */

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
