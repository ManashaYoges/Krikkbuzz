import { useEffect, useState } from 'react';
import { Bell, BellOff, AlertCircle } from 'lucide-react';
import {
  getPushConfig,
  registerPushSubscription,
  removePushSubscription,
} from '../../api/endpoints';
import { useAuth } from '../../context/AuthContext';
import { Link } from '../../context/RouterContext';
import {
  getNotificationPermission,
  isPushSupported,
  urlBase64ToUint8Array,
} from '../../utils/pushNotifications';
import { Spinner } from '../layout/Spinner';

export function WicketAlertsButton({ matchId }) {
  const { isAuthenticated } = useAuth();
  const [supported] = useState(() => isPushSupported());
  const [permission, setPermission] = useState(() => getNotificationPermission());
  const [pushConfig, setPushConfig] = useState({ loaded: false, enabled: false, vapidKey: null });
  const [subscribed, setSubscribed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  // Only checks server config & existing registration — NEVER requests permission on load.
  useEffect(() => {
    if (!supported) return;
    const controller = new AbortController();

    async function checkState() {
      try {
        const cfg = await getPushConfig({ signal: controller.signal });
        if (!controller.signal.aborted) {
          setPushConfig({
            loaded: true,
            enabled: Boolean(cfg?.enabled && cfg?.vapid_public_key),
            vapidKey: cfg?.vapid_public_key || null,
          });
        }
      } catch {
        if (!controller.signal.aborted) {
          setPushConfig({ loaded: true, enabled: false, vapidKey: null });
        }
      }

      if (window.Notification?.permission === 'granted') {
        try {
          const existingReg = await navigator.serviceWorker.getRegistration('/sw.js');
          const sub = existingReg ? await existingReg.pushManager.getSubscription() : null;
          if (!controller.signal.aborted) {
            setSubscribed(Boolean(sub));
          }
        } catch {
          // Ignore passive inspection failures.
        }
      }
    }

    checkState();
    return () => controller.abort();
  }, [supported]);

  const handleEnable = async () => {
    if (busy || !supported || !isAuthenticated || !pushConfig.enabled || !pushConfig.vapidKey) return;
    setBusy(true);
    setError(null);

    try {
      // Explicit user-initiated permission prompt.
      const perm = await window.Notification.requestPermission();
      setPermission(perm);
      if (perm !== 'granted') {
        return;
      }

      const registration = await navigator.serviceWorker.register('/sw.js');
      const existing = await registration.pushManager.getSubscription();
      const subscription =
        existing ||
        (await registration.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: urlBase64ToUint8Array(pushConfig.vapidKey),
        }));

      const json = subscription.toJSON();
      if (!json?.endpoint || !json?.keys?.p256dh || !json?.keys?.auth) {
        throw new Error('Browser returned an incomplete push subscription.');
      }

      await registerPushSubscription({
        endpoint: json.endpoint,
        keys: { p256dh: json.keys.p256dh, auth: json.keys.auth },
        matchId: matchId || null,
      });
      setSubscribed(true);
    } catch (err) {
      setError(err?.message || 'Could not enable wicket alerts. Please try again.');
    } finally {
      setBusy(false);
    }
  };

  const handleDisable = async () => {
    if (busy || !supported) return;
    setBusy(true);
    setError(null);

    try {
      const registration = await navigator.serviceWorker.getRegistration('/sw.js');
      const subscription = registration ? await registration.pushManager.getSubscription() : null;
      if (subscription) {
        const endpoint = subscription.endpoint;
        if (isAuthenticated && endpoint) {
          try {
            await removePushSubscription({ endpoint });
          } catch {
            // Still unsubscribe locally so browser stops receiving notifications.
          }
        }
        await subscription.unsubscribe();
      }
      setSubscribed(false);
    } catch (err) {
      setError(err?.message || 'Could not disable wicket alerts.');
    } finally {
      setBusy(false);
    }
  };

  if (!supported) {
    return (
      <span
        role="note"
        className="inline-flex items-center gap-1.5 text-[11px] sm:text-xs text-slate-400 px-2.5 py-1.5 rounded-md bg-surface border border-borderline"
      >
        <BellOff className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        Push notifications not supported in this browser
      </span>
    );
  }

  if (permission === 'denied') {
    return (
      <span
        role="note"
        className="inline-flex items-center gap-1.5 text-[11px] sm:text-xs text-amber-200 px-2.5 py-1.5 rounded-md bg-amber-950/40 border border-amber-500/40"
      >
        <BellOff className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        Notifications blocked in browser settings
      </span>
    );
  }

  if (pushConfig.loaded && !pushConfig.enabled) {
    return (
      <span
        role="note"
        className="inline-flex items-center gap-1.5 text-[11px] sm:text-xs text-slate-400 px-2.5 py-1.5 rounded-md bg-surface border border-borderline"
      >
        <BellOff className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        Wicket alerts unavailable
      </span>
    );
  }

  if (!isAuthenticated) {
    return (
      <Link
        to={`/login?next=${encodeURIComponent(`/matches/${matchId}`)}`}
        className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-300 hover:text-white px-2.5 py-1.5 rounded-md bg-surface border border-borderline hover:border-accent/50 transition-colors"
      >
        <Bell className="h-3.5 w-3.5 text-accent shrink-0" aria-hidden="true" />
        Sign in for Wicket Alerts
      </Link>
    );
  }

  return (
    <div className="flex flex-col items-end gap-1">
      <button
        type="button"
        onClick={subscribed ? handleDisable : handleEnable}
        disabled={busy || (!subscribed && !pushConfig.loaded)}
        aria-pressed={subscribed}
        className={
          subscribed
            ? 'kb-btn-secondary text-xs px-3 py-1.5 min-h-[34px] border-accent/50 text-accent'
            : 'kb-btn-secondary text-xs px-3 py-1.5 min-h-[34px]'
        }
      >
        {busy ? (
          <Spinner size="sm" label="" />
        ) : subscribed ? (
          <BellOff className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        ) : (
          <Bell className="h-3.5 w-3.5 text-accent shrink-0" aria-hidden="true" />
        )}
        <span>{subscribed ? 'Disable Wicket Alerts' : 'Enable Wicket Alerts'}</span>
      </button>

      {error ? (
        <span
          role="alert"
          className="inline-flex items-center gap-1 text-[11px] text-red-300"
        >
          <AlertCircle className="h-3 w-3 shrink-0" aria-hidden="true" />
          {error}
        </span>
      ) : null}
    </div>
  );
}
