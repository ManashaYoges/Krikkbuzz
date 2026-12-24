import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AuthProvider } from '../context/AuthContext';
import { RouterProvider } from '../context/RouterContext';
import { InstallAppButton } from '../components/pwa/InstallAppButton';
import { OfflineStatusBanner } from '../components/pwa/OfflineStatusBanner';
import { ConnectionStatusBadge } from '../components/layout/ConnectionBanner';
import { LiveMatchPage } from '../pages/LiveMatchPage';
import { registerServiceWorker } from '../utils/pwa';
import {
  clearOfflineScorecardCache,
  loadScorecardSnapshot,
  saveScorecardSnapshot,
} from '../utils/offlineScorecard';
import { sampleMatch } from './fixtures';

function createMockCaches() {
  const stores = new Map();
  const getOrCreate = (name) => {
    if (!stores.has(name)) {
      stores.set(name, new Map());
    }
    return stores.get(name);
  };
  const keyFor = (req) => (typeof req === 'string' ? req : req.url);

  const api = {
    open: vi.fn(async (name) => {
      const store = getOrCreate(name);
      return {
        addAll: vi.fn(async (urls) => {
          for (const u of urls) {
            store.set(u, { url: u, status: 200 });
          }
        }),
        put: vi.fn(async (req, resp) => {
          store.set(keyFor(req), resp);
        }),
        match: vi.fn(async (req) => store.get(keyFor(req))),
      };
    }),
    keys: vi.fn(async () => Array.from(stores.keys())),
    delete: vi.fn(async (name) => stores.delete(name)),
    _stores: stores,
  };
  return api;
}

function loadServiceWorker({ fetchImpl } = {}) {
  const swPath = path.resolve(process.cwd(), 'public/sw.js');
  const code = fs.readFileSync(swPath, 'utf-8');
  const listeners = {};
  const caches = createMockCaches();
  const showNotification = vi.fn().mockResolvedValue(undefined);
  const openWindow = vi.fn().mockResolvedValue(undefined);
  const matchAll = vi.fn().mockResolvedValue([]);
  const skipWaiting = vi.fn().mockResolvedValue(undefined);
  const claim = vi.fn().mockResolvedValue(undefined);
  const fetchFn = fetchImpl || vi.fn();

  class FakeResponse {
    constructor(body, init = {}) {
      this._body = body;
      this.status = init.status ?? 200;
      this.ok = this.status >= 200 && this.status < 300;
      this.type = 'basic';
      this.headers = new Headers(init.headers || {});
    }
    clone() {
      return new FakeResponse(this._body, { status: this.status, headers: this.headers });
    }
    async json() {
      return JSON.parse(this._body);
    }
    async text() {
      return String(this._body);
    }
  }

  const sandbox = {
    URL,
    Headers,
    Response: FakeResponse,
    self: {
      location: { origin: 'https://krikbuzz.example' },
      caches,
      fetch: fetchFn,
      skipWaiting,
      clients: { matchAll, openWindow, claim },
      registration: { showNotification },
      addEventListener: (name, fn) => {
        listeners[name] = fn;
      },
    },
  };
  vm.runInNewContext(code, sandbox);

  return { listeners, caches, fetchFn, showNotification, openWindow, skipWaiting, claim, FakeResponse };
}

afterEach(() => {
  clearOfflineScorecardCache();
  delete navigator.serviceWorker;
  vi.unstubAllGlobals();
});

describe('B2 — Web App Manifest & Icons', () => {
  it('has a valid manifest and existing PNG icons of required sizes', () => {
    const manifestPath = path.resolve(process.cwd(), 'public/manifest.webmanifest');
    const manifest = JSON.parse(fs.readFileSync(manifestPath, 'utf-8'));

    expect(manifest.name).toBe('Krikbuzz Live');
    expect(manifest.short_name).toBe('Krikbuzz');
    expect(manifest.display).toBe('standalone');
    expect(manifest.start_url).toBe('/');
    expect(manifest.theme_color).toMatch(/^#[0-9a-f]{6}$/i);
    expect(manifest.background_color).toMatch(/^#[0-9a-f]{6}$/i);

    const sizes = manifest.icons.map((i) => i.sizes);
    expect(sizes).toContain('192x192');
    expect(sizes).toContain('512x512');

    const pngMagic = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
    for (const icon of manifest.icons) {
      const iconPath = path.resolve(process.cwd(), 'public', icon.src.replace(/^\//, ''));
      expect(fs.existsSync(iconPath)).toBe(true);
      const header = fs.readFileSync(iconPath).subarray(0, 8);
      expect(header.equals(pngMagic)).toBe(true);
    }
  });
});

describe('B2 — Unified Service Worker (Offline Cache + Security + B1 Push)', () => {
  it('registers /sw.js cleanly when supported and no-ops when unsupported', async () => {
    expect(await registerServiceWorker()).toBeNull();

    const register = vi.fn().mockResolvedValue({ scope: '/' });
    Object.defineProperty(navigator, 'serviceWorker', {
      configurable: true,
      value: { register },
    });
    const reg = await registerServiceWorker();
    expect(register).toHaveBeenCalledWith('/sw.js', { scope: '/' });
    expect(reg.scope).toBe('/');
  });

  it('precaches static app shell on install and cleans obsolete caches on activate', async () => {
    const sw = loadServiceWorker();
    // Seed obsolete cache before activate.
    await sw.caches.open('krikbuzz-static-v0');
    await sw.caches.open('legacy-old-cache');

    let waitInstall;
    sw.listeners.install({ waitUntil: (p) => { waitInstall = p; } });
    await waitInstall;
    expect(sw.caches._stores.has('krikbuzz-static-v1')).toBe(true);
    expect(sw.caches._stores.get('krikbuzz-static-v1').has('/manifest.webmanifest')).toBe(true);

    let waitActivate;
    sw.listeners.activate({ waitUntil: (p) => { waitActivate = p; } });
    await waitActivate;
    expect(sw.caches._stores.has('krikbuzz-static-v0')).toBe(false);
    expect(sw.caches._stores.has('legacy-old-cache')).toBe(false);
    expect(sw.caches._stores.has('krikbuzz-static-v1')).toBe(true);
    expect(sw.claim).toHaveBeenCalledTimes(1);
  });

  it('caches approved public scorecard GETs and serves cached copy offline', async () => {
    const sw = loadServiceWorker();
    const scorecardReq = {
      method: 'GET',
      url: 'https://krikbuzz.example/api/matches',
      headers: new Headers(),
      mode: 'cors',
    };

    // Online fetch -> cached in krikbuzz-scorecard-v1.
    sw.fetchFn.mockResolvedValueOnce(
      new sw.FakeResponse(JSON.stringify({ matches: [sampleMatch] }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    );
    let respPromise;
    sw.listeners.fetch({ request: scorecardReq, respondWith: (p) => { respPromise = p; } });
    const onlineResp = await respPromise;
    expect(onlineResp.status).toBe(200);
    expect(sw.caches._stores.get('krikbuzz-scorecard-v1').has(scorecardReq.url)).toBe(true);

    // Offline fetch -> returns cached scorecard.
    sw.fetchFn.mockRejectedValueOnce(new Error('Network offline'));
    let offlinePromise;
    sw.listeners.fetch({ request: scorecardReq, respondWith: (p) => { offlinePromise = p; } });
    const offlineResp = await offlinePromise;
    expect(offlineResp.status).toBe(200);
    const data = await offlineResp.json();
    expect(data.matches[0].id).toBe('demo');
  });

  it('does NOT cache POST requests, authenticated requests, private APIs, or no-store responses', async () => {
    const sw = loadServiceWorker();
    const nonIntercepted = [
      { method: 'POST', url: 'https://krikbuzz.example/api/matches/demo/simulate', headers: new Headers() },
      { method: 'POST', url: 'https://krikbuzz.example/api/auth/login', headers: new Headers() },
      { method: 'GET', url: 'https://krikbuzz.example/api/push/subscriptions', headers: new Headers() },
      { method: 'GET', url: 'https://krikbuzz.example/api/matches/demo/chat', headers: new Headers() },
      { method: 'GET', url: 'https://krikbuzz.example/api/matches/demo/predictions', headers: new Headers() },
      {
        method: 'GET',
        url: 'https://krikbuzz.example/api/matches',
        headers: new Headers({ Authorization: 'Bearer secret.jwt.token' }),
      },
      {
        method: 'GET',
        url: 'https://krikbuzz.example/api/matches?access_token=secret',
        headers: new Headers(),
      },
    ];

    for (const req of nonIntercepted) {
      const respondWith = vi.fn();
      sw.listeners.fetch({ request: req, respondWith });
      expect(respondWith).not.toHaveBeenCalled();
    }

    // Public path with Cache-Control: no-store must NOT be stored.
    const noStoreReq = {
      method: 'GET',
      url: 'https://krikbuzz.example/api/matches/demo',
      headers: new Headers(),
      mode: 'cors',
    };
    sw.fetchFn.mockResolvedValueOnce(
      new sw.FakeResponse('{}', { status: 200, headers: { 'Cache-Control': 'no-store' } })
    );
    let p;
    sw.listeners.fetch({ request: noStoreReq, respondWith: (pr) => { p = pr; } });
    await p;
    const scCache = sw.caches._stores.get('krikbuzz-scorecard-v1');
    expect(scCache?.has(noStoreReq.url)).toBe(false);
  });

  it('preserves B1 push notification and notificationclick handlers', async () => {
    const sw = loadServiceWorker();
    let p1;
    sw.listeners.push({
      data: {
        json: () => ({
          title: 'WICKET! IND',
          body: 'R. Sharma (bowled) — 12/1',
          tag: 'wicket:demo:1:1:5',
          url: '/matches/demo',
        }),
      },
      waitUntil: (p) => { p1 = p; },
    });
    await p1;
    expect(sw.showNotification).toHaveBeenCalledWith(
      'WICKET! IND',
      expect.objectContaining({ tag: 'wicket:demo:1:1:5' })
    );

    let p2;
    sw.listeners.notificationclick({
      notification: { close: vi.fn(), data: { url: '/matches/demo' } },
      waitUntil: (p) => { p2 = p; },
    });
    await p2;
    expect(sw.openWindow).toHaveBeenCalledWith('/matches/demo');
  });
});

describe('B2 — Offline Scorecard Cache, Stale Indicators & Install Prompt', () => {
  it('saveScorecardSnapshot allowlists ONLY public fields (strips tokens/secrets)', () => {
    saveScorecardSnapshot({
      ...sampleMatch,
      access_token: 'secret-jwt',
      chat_messages: ['private'],
      user_predictions: ['secret'],
    });
    const loaded = loadScorecardSnapshot('demo');
    expect(loaded).not.toBeNull();
    expect(loaded.match.id).toBe('demo');
    expect(loaded.match.access_token).toBeUndefined();
    expect(loaded.match.chat_messages).toBeUndefined();
    expect(loaded.match.user_predictions).toBeUndefined();
    expect(loaded.cachedAt).toBeTruthy();
  });

  it('renders offline cached scorecard with stale warning (never labeled Live)', async () => {
    saveScorecardSnapshot(sampleMatch);
    vi.stubGlobal('fetch', vi.fn(() => Promise.reject(new Error('Network offline'))));

    render(
      <AuthProvider>
        <RouterProvider>
          <LiveMatchPage matchId="demo" />
        </RouterProvider>
      </AuthProvider>
    );

    expect(await screen.findByText(/showing cached scorecard/i)).toBeInTheDocument();
    expect(screen.getByText(/not live data/i)).toBeInTheDocument();
    expect(screen.getByText(/offline \(cached\)/i)).toBeInTheDocument();
    expect(screen.getByText('22/1')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /retry/i })).toBeInTheDocument();
  });

  it('renders OfflineStatusBanner and offline_cached badge clearly', () => {
    render(
      <>
        <ConnectionStatusBadge status="offline_cached" />
        <OfflineStatusBanner
          isOnline={false}
          isCached
          cachedAt="2026-12-24T10:00:00Z"
          onRetry={vi.fn()}
        />
      </>
    );
    expect(screen.getByText('Offline (Cached)')).toBeInTheDocument();
    expect(screen.getByText(/you are offline/i)).toBeInTheDocument();
  });

  it('handles beforeinstallprompt and appinstalled in InstallAppButton', async () => {
    const user = userEvent.setup();
    render(<InstallAppButton />);
    expect(screen.queryByRole('button', { name: /install app/i })).not.toBeInTheDocument();

    const promptMock = vi.fn().mockResolvedValue(undefined);
    const evt = new Event('beforeinstallprompt');
    evt.preventDefault = vi.fn();
    evt.prompt = promptMock;
    evt.userChoice = Promise.resolve({ outcome: 'accepted' });

    act(() => {
      window.dispatchEvent(evt);
    });

    const btn = await screen.findByRole('button', { name: /install app/i });
    expect(evt.preventDefault).toHaveBeenCalledTimes(1);

    await user.click(btn);
    await waitFor(() => expect(promptMock).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: /install app/i })).not.toBeInTheDocument()
    );
  });
});
