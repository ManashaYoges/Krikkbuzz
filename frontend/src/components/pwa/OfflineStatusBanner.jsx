import { RotateCw, WifiOff, Clock } from 'lucide-react';

function formatCachedTimestamp(iso) {
  if (!iso) return 'unknown time';
  try {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return 'unknown time';
    return d.toLocaleString(undefined, {
      month: 'short',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    });
  } catch {
    return 'unknown time';
  }
}

export function OfflineStatusBanner({
  isOnline = true,
  isCached = false,
  cachedAt = null,
  onRetry,
  retrying = false,
}) {
  if (isOnline && !isCached) {
    return null;
  }

  return (
    <div
      role="status"
      aria-live="polite"
      className="rounded-lg bg-amber-950/50 border border-amber-500/40 px-4 py-3 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 text-xs sm:text-sm text-amber-100"
    >
      <div className="space-y-1 min-w-0">
        <div className="flex flex-wrap items-center gap-2 font-semibold text-amber-200">
          <WifiOff className="h-4 w-4 text-amber-400 shrink-0" aria-hidden="true" />
          <span>{isOnline ? 'Showing cached scorecard (stale)' : 'You are offline — showing cached scorecard'}</span>
        </div>
        <p className="text-xs text-amber-100/80 flex flex-wrap items-center gap-1.5">
          <Clock className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          <span>
            Last updated: {formatCachedTimestamp(cachedAt)}. This snapshot is not live data.
          </span>
        </p>
      </div>

      {onRetry ? (
        <button
          type="button"
          onClick={onRetry}
          disabled={retrying}
          className="kb-btn-secondary text-xs shrink-0 self-start sm:self-center border-amber-500/40 text-amber-100 hover:bg-amber-900/40"
        >
          <RotateCw className={`h-3.5 w-3.5 ${retrying ? 'animate-spin' : ''}`} aria-hidden="true" />
          Retry
        </button>
      ) : null}
    </div>
  );
}
