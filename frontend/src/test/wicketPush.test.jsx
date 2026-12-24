import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AuthProvider } from '../context/AuthContext';
import { RouterProvider } from '../context/RouterContext';
import { WicketAlertsButton } from '../components/notifications/WicketAlertsButton';
import { sampleFanUser, seedAuthSession } from './fixtures';

const FAKE_VAPID_PUBLIC =
  'BEl62iUYgUivxIkv69yViEuiBIa-Ib9-SkvMeAtA3LFgDzkrxZJjSgSnfckjBJuBkr3qBUYIHBQFLXYp5Nksh8U';

function mockJsonResponse(body, status = 200) {
  return Promise.resolve({
    ok: status >= 200 && status < 300,
    status,
    headers: new Headers({ 'content-type': 'application/json' }),
    json: () => Promise.resolve(body),
  });
}

function wrap(ui) {
  return render(
    <AuthProvider>
      <RouterProvider>{ui}</RouterProvider>
    </AuthProvider>
  );
}

function installPushGlobals({ permission = 'default', existingSub = null } = {}) {
  const unsubscribe = vi.fn().mockResolvedValue(true);
  const subObject = existingSub || {
    endpoint: 'https://push.example.test/sub/123456',
    toJSON: () => ({
      endpoint: 'https://push.example.test/sub/123456',
      keys: {
        p256dh: 'BP_fake_p256dh_key_value_1234567890abcdef',
        auth: 'fake_auth_secret_123',
      },
    }),
    unsubscribe,
  };

  const subscribe = vi.fn().mockResolvedValue(subObject);
  const getSubscription = vi.fn().mockResolvedValue(existingSub);
  const registration = {
    pushManager: { getSubscription, subscribe },
  };
  const register = vi.fn().mockResolvedValue(registration);
  const getRegistration = vi.fn().mockResolvedValue(existingSub ? registration : null);
  const requestPermission = vi.fn().mockResolvedValue('granted');

  Object.defineProperty(window, 'PushManager', {
    configurable: true,
    value: function PushManager() {},
  });
  Object.defineProperty(window, 'Notification', {
    configurable: true,
    value: { permission, requestPermission },
  });
  Object.defineProperty(navigator, 'serviceWorker', {
    configurable: true,
    value: { register, getRegistration },
  });

  return { register, getRegistration, subscribe, unsubscribe, requestPermission };
}

afterEach(() => {
  delete window.PushManager;
  delete window.Notification;
  delete navigator.serviceWorker;
  vi.unstubAllGlobals();
});

describe('WicketAlertsButton (B1)', () => {
  it('shows unsupported message when browser lacks Push API', () => {
    seedAuthSession(sampleFanUser);
    wrap(<WicketAlertsButton matchId="demo" />);
    expect(screen.getByRole('note')).toHaveTextContent(/not supported/i);
  });

  it('shows blocked message when notification permission is denied', () => {
    seedAuthSession(sampleFanUser);
    installPushGlobals({ permission: 'denied' });
    vi.stubGlobal('fetch', vi.fn(() => mockJsonResponse({ enabled: true, vapid_public_key: FAKE_VAPID_PUBLIC })));

    wrap(<WicketAlertsButton matchId="demo" />);
    expect(screen.getByRole('note')).toHaveTextContent(/blocked in browser settings/i);
  });

  it('does NOT auto-request permission on load; enables & disables on explicit clicks', async () => {
    seedAuthSession(sampleFanUser);
    const user = userEvent.setup();
    const mocks = installPushGlobals({ permission: 'default', existingSub: null });
    const fetchMock = vi
      .fn()
      .mockImplementationOnce(() => mockJsonResponse({ enabled: true, vapid_public_key: FAKE_VAPID_PUBLIC }))
      .mockImplementationOnce(() =>
        mockJsonResponse({ subscribed: true, id: 's1', endpoint_hash: 'abc', match_id: 'demo' }, 201)
      )
      .mockImplementationOnce(() => mockJsonResponse({ removed: true }, 200));
    vi.stubGlobal('fetch', fetchMock);

    wrap(<WicketAlertsButton matchId="demo" />);
    const enableBtn = await screen.findByRole('button', { name: /enable wicket alerts/i });
    expect(mocks.requestPermission).not.toHaveBeenCalled();

    // Wait for config to finish loading so button is enabled.
    await waitFor(() => expect(enableBtn).not.toBeDisabled());
    await user.click(enableBtn);

    await waitFor(() => {
      expect(mocks.requestPermission).toHaveBeenCalledTimes(1);
      expect(mocks.register).toHaveBeenCalledWith('/sw.js');
      expect(mocks.subscribe).toHaveBeenCalledTimes(1);
    });
    expect(await screen.findByRole('button', { name: /disable wicket alerts/i })).toBeInTheDocument();

    // Now simulate disabling (getRegistration returns the newly active sub).
    mocks.getRegistration.mockResolvedValueOnce({
      pushManager: {
        getSubscription: vi.fn().mockResolvedValue({
          endpoint: 'https://push.example.test/sub/123456',
          unsubscribe: mocks.unsubscribe,
        }),
      },
    });
    await user.click(screen.getByRole('button', { name: /disable wicket alerts/i }));

    await waitFor(() => {
      expect(mocks.unsubscribe).toHaveBeenCalledTimes(1);
      expect(screen.getByRole('button', { name: /enable wicket alerts/i })).toBeInTheDocument();
    });
  });

  it('service worker handles push and safe notificationclick events', async () => {
    const swPath = path.resolve(process.cwd(), 'public/sw.js');
    const code = fs.readFileSync(swPath, 'utf-8');

    const listeners = {};
    const showNotification = vi.fn().mockResolvedValue(undefined);
    const openWindow = vi.fn().mockResolvedValue(undefined);
    const matchAll = vi.fn().mockResolvedValue([]);

    const sandbox = {
      URL,
      self: {
        addEventListener: (name, fn) => {
          listeners[name] = fn;
        },
        registration: { showNotification },
        clients: { matchAll, openWindow },
      },
    };
    vm.runInNewContext(code, sandbox);

    // Push event
    let waitedPush;
    listeners.push({
      data: {
        json: () => ({
          title: 'WICKET! IND',
          body: 'R. Sharma (bowled) — 12/1',
          tag: 'wicket:demo:1:1:5',
          url: '/matches/demo',
          match_id: 'demo',
          seq: 5,
        }),
      },
      waitUntil: (p) => {
        waitedPush = p;
      },
    });
    await waitedPush;
    expect(showNotification).toHaveBeenCalledWith(
      'WICKET! IND',
      expect.objectContaining({
        body: 'R. Sharma (bowled) — 12/1',
        tag: 'wicket:demo:1:1:5',
        data: expect.objectContaining({ url: '/matches/demo', match_id: 'demo', seq: 5 }),
      })
    );

    // Click event with safe relative URL
    const close = vi.fn();
    let waitedClick;
    listeners.notificationclick({
      notification: { close, data: { url: '/matches/demo' } },
      waitUntil: (p) => {
        waitedClick = p;
      },
    });
    await waitedClick;
    expect(close).toHaveBeenCalledTimes(1);
    expect(openWindow).toHaveBeenCalledWith('/matches/demo');

    // Click event rejects external URL (open-redirect protection)
    let waitedBadClick;
    listeners.notificationclick({
      notification: { close: vi.fn(), data: { url: 'https://evil.example/phish' } },
      waitUntil: (p) => {
        waitedBadClick = p;
      },
    });
    await waitedBadClick;
    expect(openWindow).toHaveBeenLastCalledWith('/');
  });
});
