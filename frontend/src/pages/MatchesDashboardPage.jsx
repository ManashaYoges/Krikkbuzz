import { useCallback, useEffect, useState } from 'react';
import { AlertCircle, ArrowRight, RefreshCw, Tv } from 'lucide-react';
import { listMatches } from '../api/endpoints';
import { Link } from '../context/RouterContext';
import { formatRunRate, getOversLabel } from '../utils/formatters';
import { loadMatchesSnapshot, saveMatchesSnapshot } from '../utils/offlineScorecard';
import { useOnlineStatus } from '../hooks/useOnlineStatus';
import { Spinner } from '../components/layout/Spinner';
import { OfflineStatusBanner } from '../components/pwa/OfflineStatusBanner';

export function MatchesDashboardPage() {
  const isOnline = useOnlineStatus();
  const [matches, setMatches] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [isOfflineCached, setIsOfflineCached] = useState(false);
  const [cachedAt, setCachedAt] = useState(null);

  const loadMatches = useCallback(async (signal) => {
    setLoading(true);
    setError(null);
    try {
      const response = await listMatches({ signal });
      const list = Array.isArray(response?.matches) ? response.matches : [];
      setMatches(list);
      setIsOfflineCached(false);
      setCachedAt(null);
      if (list.length > 0) {
        saveMatchesSnapshot(list);
      }
    } catch (err) {
      if (err?.name === 'AbortError') return;
      const cached = loadMatchesSnapshot();
      if (cached?.matches?.length) {
        setMatches(cached.matches);
        setIsOfflineCached(true);
        setCachedAt(cached.cachedAt);
        setError(null);
      } else {
        setIsOfflineCached(false);
        setCachedAt(null);
        setError(err?.message || 'Unable to load matches right now.');
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (isOnline && isOfflineCached) {
      loadMatches();
    }
  }, [isOnline, isOfflineCached, loadMatches]);

  useEffect(() => {
    const controller = new AbortController();
    loadMatches(controller.signal);
    return () => controller.abort();
  }, [loadMatches]);

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-3">
        <div>
          <p className="text-xs font-bold uppercase tracking-widest text-accent mb-1">
            Match Centre
          </p>
          <h1 className="text-2xl sm:text-3xl font-extrabold tracking-tight text-white">
            Live & Featured Matches
          </h1>
          <p className="text-sm text-slate-400 mt-1">
            Follow ball-by-ball updates, AI commentary, over predictions, and fan chat in real time.
          </p>
        </div>

        <button
          type="button"
          onClick={() => loadMatches()}
          disabled={loading}
          className="kb-btn-secondary self-start sm:self-auto"
        >
          <RefreshCw className={`h-4 w-4 ${loading ? 'animate-spin' : ''}`} aria-hidden="true" />
          Refresh
        </button>
      </div>

      <OfflineStatusBanner
        isOnline={isOnline}
        isCached={isOfflineCached}
        cachedAt={cachedAt}
        onRetry={() => loadMatches()}
        retrying={loading}
      />

      {loading ? (
        <div className="kb-card p-12 flex items-center justify-center">
          <Spinner size="lg" label="Loading live matches..." />
        </div>
      ) : error ? (
        <div
          role="alert"
          className="kb-card p-6 border-red-500/40 bg-red-950/30 flex flex-col sm:flex-row sm:items-center justify-between gap-4"
        >
          <div className="flex items-start gap-3">
            <AlertCircle className="h-5 w-5 text-red-400 shrink-0 mt-0.5" aria-hidden="true" />
            <div>
              <h2 className="text-sm font-bold text-red-200">Could not load matches</h2>
              <p className="text-xs sm:text-sm text-red-300/90 mt-0.5">{error}</p>
            </div>
          </div>
          <button type="button" onClick={() => loadMatches()} className="kb-btn-secondary shrink-0">
            Retry
          </button>
        </div>
      ) : matches.length === 0 ? (
        <div className="kb-card p-10 text-center space-y-2">
          <Tv className="h-8 w-8 text-slate-600 mx-auto" aria-hidden="true" />
          <h2 className="text-base font-bold text-slate-200">No matches available</h2>
          <p className="text-sm text-slate-400">
            Once a match is created on the server, it will appear here automatically.
          </p>
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {matches.map((match) => {
            const sb = match.scoreboard || {};
            const batting = match.teams?.batting || { code: 'BAT', name: 'Batting Team' };
            const bowling = match.teams?.bowling || { code: 'BWL', name: 'Bowling Team' };
            const isLive = match.status === 'live';

            return (
              <Link
                key={match.id}
                to={`/matches/${encodeURIComponent(match.id)}`}
                className="kb-card p-5 hover:border-accent/60 transition-colors flex flex-col justify-between gap-4 group"
              >
                <div className="space-y-3">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                      {match.format || 'Match'} • Innings {match.innings || 1}
                    </span>
                    {isOfflineCached || !isOnline ? (
                      <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-semibold uppercase bg-amber-500/15 text-amber-300 border border-amber-500/40">
                        Cached
                      </span>
                    ) : isLive ? (
                      <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full text-[11px] font-bold uppercase tracking-wider bg-accent/15 text-accent border border-accent/40">
                        <span className="h-1.5 w-1.5 rounded-full bg-accent animate-live-pulse" aria-hidden="true" />
                        Live
                      </span>
                    ) : (
                      <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-semibold uppercase bg-elevated text-slate-300 border border-borderline">
                        {match.status || 'Scheduled'}
                      </span>
                    )}
                  </div>

                  <div>
                    <h2 className="text-base sm:text-lg font-bold text-white group-hover:text-accent transition-colors">
                      {match.title || `${batting.name} vs ${bowling.name}`}
                    </h2>
                    {match.venue ? (
                      <p className="text-xs text-slate-400 mt-0.5">{match.venue}</p>
                    ) : null}
                  </div>

                  <div className="flex items-baseline justify-between gap-3 pt-2 border-t border-borderline">
                    <div className="space-y-0.5">
                      <span className="block text-xs text-slate-400">
                        {batting.name} ({batting.code}) vs {bowling.code}
                      </span>
                      <div className="flex items-baseline gap-2">
                        <span className="tabular-score text-2xl sm:text-3xl font-extrabold text-white">
                          {sb.runs ?? 0}/{sb.wickets ?? 0}
                        </span>
                        <span className="tabular-score text-sm text-slate-300">
                          ({getOversLabel(sb.overs_display)} ov)
                        </span>
                      </div>
                    </div>

                    <div className="text-right tabular-score">
                      <span className="block text-[10px] uppercase tracking-wider text-slate-400">
                        CRR
                      </span>
                      <span className="text-base font-bold text-accent">
                        {formatRunRate(sb.run_rate)}
                      </span>
                    </div>
                  </div>
                </div>

                <div className="flex items-center justify-between text-xs pt-2 border-t border-borderline/70">
                  <span className="text-slate-400 truncate max-w-[70%]">
                    {sb.last_ball_summary || `Cycle ${match.cycle || 1}`}
                  </span>
                  <span className="inline-flex items-center gap-1 font-semibold text-accent group-hover:translate-x-0.5 transition-transform">
                    Watch live
                    <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                  </span>
                </div>
              </Link>
            );
          })}
        </div>
      )}
    </div>
  );
}
