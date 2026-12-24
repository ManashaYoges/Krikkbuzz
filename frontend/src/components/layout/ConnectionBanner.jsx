import { Radio, WifiOff, RefreshCw } from 'lucide-react';

export function ConnectionStatusBadge({ status, pollingActive = false }) {
  if (status === 'live') {
    return (
      <span
        className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold bg-accent/15 text-accent border border-accent/40"
        aria-live="polite"
      >
        <span className="h-2 w-2 rounded-full bg-accent animate-live-pulse" aria-hidden="true" />
        Live
      </span>
    );
  }

  if (status === 'syncing' || status === 'connecting') {
    return (
      <span
        className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold bg-sky-500/15 text-sky-300 border border-sky-500/40"
        aria-live="polite"
      >
        <RefreshCw className="h-3 w-3 animate-spin" aria-hidden="true" />
        {status === 'syncing' ? 'Syncing' : 'Connecting'}
      </span>
    );
  }

  if (status === 'reconnecting') {
    return (
      <span
        className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold bg-amber-500/15 text-amber-300 border border-amber-500/40"
        aria-live="polite"
      >
        <Radio className="h-3 w-3 animate-pulse" aria-hidden="true" />
        {pollingActive ? 'Reconnecting (REST fallback)' : 'Reconnecting'}
      </span>
    );
  }

  if (status === 'offline_cached') {
    return (
      <span
        className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold bg-amber-500/15 text-amber-300 border border-amber-500/40"
        aria-live="polite"
      >
        <WifiOff className="h-3 w-3" aria-hidden="true" />
        Offline (Cached)
      </span>
    );
  }

  if (status === 'auth_required') {
    return (
      <span
        className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold bg-slate-700/60 text-slate-200 border border-slate-500/40"
        aria-live="polite"
      >
        <WifiOff className="h-3 w-3" aria-hidden="true" />
        Sign in for Live
      </span>
    );
  }

  return (
    <span
      className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold bg-red-500/15 text-red-300 border border-red-500/40"
      aria-live="polite"
    >
      <WifiOff className="h-3 w-3" aria-hidden="true" />
      Disconnected
    </span>
  );
}

export function ConnectionBanner({ status, pollingActive, reconnectAttempt, wsError, resyncNotice }) {
  if (status === 'offline_cached') return null;
  if (status === 'live' && !resyncNotice) return null;

  if (status === 'auth_required') {
    return (
      <div
        role="status"
        aria-live="polite"
        className="mb-4 px-4 py-2.5 rounded-lg bg-slate-800/80 border border-slate-600/60 text-slate-200 text-xs sm:text-sm"
      >
        Viewing persisted match snapshot. Sign in to connect to the live authenticated WebSocket stream.
      </div>
    );
  }

  if (resyncNotice && status === 'live') {
    return (
      <div
        role="status"
        className="mb-4 px-4 py-2.5 rounded-lg bg-sky-950/60 border border-sky-500/40 text-sky-200 text-xs sm:text-sm"
      >
        {resyncNotice}
      </div>
    );
  }

  if (status === 'reconnecting') {
    return (
      <div
        role="status"
        aria-live="polite"
        className="mb-4 px-4 py-2.5 rounded-lg bg-amber-950/50 border border-amber-500/40 text-amber-200 text-xs sm:text-sm flex flex-wrap items-center justify-between gap-2"
      >
        <span>
          Live stream interrupted — attempting to reconnect (attempt {reconnectAttempt}).
          {pollingActive ? ' Polling REST API every 5s in the meantime.' : ''}
        </span>
      </div>
    );
  }

  if (status === 'disconnected') {
    return (
      <div
        role="alert"
        className="mb-4 px-4 py-2.5 rounded-lg bg-red-950/50 border border-red-500/40 text-red-200 text-xs sm:text-sm"
      >
        {wsError || 'Disconnected from live updates. Refresh the page to reconnect.'}
      </div>
    );
  }

  return null;
}
