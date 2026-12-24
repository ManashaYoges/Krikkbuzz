import { useCallback, useEffect, useState } from 'react';
import { AlertCircle, CheckCircle2, Clock, RotateCw, Sparkles } from 'lucide-react';
import { getInningsSummary } from '../../api/endpoints';
import { formatRunRate } from '../../utils/formatters';
import { Spinner } from '../layout/Spinner';

export function InningsHighlightsCard({ match }) {
  const matchId = match?.id;
  const activeInnings = Number(match?.innings || 1);
  const [selectedInnings, setSelectedInnings] = useState(activeInnings);
  const [loading, setLoading] = useState(false);
  const [summary, setSummary] = useState(null);
  const [error, setError] = useState(null);

  // Follow active innings automatically when a match rolls over to innings 2.
  useEffect(() => {
    setSelectedInnings(activeInnings);
  }, [activeInnings, matchId]);

  const loadSummary = useCallback(
    async (inningsToLoad, signal) => {
      if (!matchId) return;
      setLoading(true);
      setError(null);

      try {
        const data = await getInningsSummary(matchId, {
          innings: inningsToLoad,
          signal,
        });
        if (!signal?.aborted) {
          setSummary(data);
        }
      } catch (err) {
        if (signal?.aborted || err?.name === 'AbortError') return;
        setSummary(null);
        if (err?.status === 503) {
          setError('Innings highlights are temporarily unavailable. Please retry.');
        } else {
          setError(err?.message || 'Could not load innings highlights. Please try again.');
        }
      } finally {
        if (!signal?.aborted) {
          setLoading(false);
        }
      }
    },
    [matchId]
  );

  useEffect(() => {
    const controller = new AbortController();
    loadSummary(selectedInnings, controller.signal);
    return () => controller.abort();
  }, [selectedInnings, loadSummary]);

  const handleRefresh = () => {
    if (loading) return;
    loadSummary(selectedInnings);
  };

  const canSwitchToInnings1 = activeInnings === 2 || Number(match?.cycle || 1) > 1;
  const showTabs = canSwitchToInnings1 || selectedInnings !== activeInnings;

  return (
    <section aria-label="Innings Highlights" className="kb-card p-4 sm:p-5 space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-sm font-bold uppercase tracking-wider text-slate-100 flex items-center gap-2">
              <Sparkles className="h-4 w-4 text-accent shrink-0" aria-hidden="true" />
              Innings Highlights
            </h2>
            {summary?.status === 'ready' ? (
              <span
                className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-bold uppercase tracking-wider border ${
                  summary.innings_complete
                    ? 'bg-emerald-950/60 border-emerald-500/40 text-emerald-300'
                    : 'bg-sky-950/60 border-sky-500/40 text-sky-300'
                }`}
              >
                {summary.innings_complete ? (
                  <>
                    <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
                    Completed
                  </>
                ) : (
                  <>
                    <Clock className="h-3 w-3" aria-hidden="true" />
                    In Progress
                  </>
                )}
              </span>
            ) : null}
          </div>
          <p className="text-xs text-slate-400 mt-0.5">
            Three concise highlights generated strictly from persisted ball records.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {showTabs ? (
            <div
              role="tablist"
              aria-label="Select innings highlights"
              className="inline-flex rounded-md bg-canvas border border-borderline p-0.5"
            >
              {[1, 2].map((inn) => {
                const active = selectedInnings === inn;
                return (
                  <button
                    key={inn}
                    type="button"
                    role="tab"
                    aria-selected={active}
                    onClick={() => setSelectedInnings(inn)}
                    disabled={loading}
                    className={`px-2.5 py-1 rounded text-[11px] font-bold transition-colors disabled:opacity-60 ${
                      active
                        ? 'bg-accent text-slate-950'
                        : 'text-slate-300 hover:text-white hover:bg-elevated'
                    }`}
                  >
                    Inn {inn}
                  </button>
                );
              })}
            </div>
          ) : null}

          <button
            type="button"
            onClick={handleRefresh}
            disabled={loading}
            aria-label="Refresh innings highlights"
            className="kb-btn-secondary px-2.5 py-1.5 text-xs min-h-[34px]"
          >
            <RotateCw
              className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`}
              aria-hidden="true"
            />
            <span className="hidden sm:inline">Refresh</span>
          </button>
        </div>
      </div>

      {loading ? (
        <div className="rounded-md bg-canvas/70 border border-borderline p-5 flex items-center justify-center">
          <Spinner size="sm" label={`Loading innings ${selectedInnings} highlights...`} />
        </div>
      ) : error ? (
        <div
          role="alert"
          className="rounded-md bg-red-950/60 border border-red-500/40 p-3.5 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3"
        >
          <div className="flex items-start gap-2 text-xs sm:text-sm text-red-200">
            <AlertCircle className="h-4 w-4 text-red-400 shrink-0 mt-0.5" aria-hidden="true" />
            <span>{error}</span>
          </div>
          <button
            type="button"
            onClick={handleRefresh}
            className="kb-btn-secondary text-xs shrink-0 self-start sm:self-center"
          >
            <RotateCw className="h-3.5 w-3.5" aria-hidden="true" />
            Retry
          </button>
        </div>
      ) : summary?.status === 'empty' ? (
        <div
          role="status"
          className="rounded-md bg-canvas/70 border border-borderline p-4 text-center text-xs sm:text-sm text-slate-400"
        >
          {summary.message || `No deliveries recorded for innings ${selectedInnings} yet.`}
        </div>
      ) : summary?.status === 'insufficient_data' ? (
        <div
          role="status"
          className="rounded-md bg-amber-950/35 border border-amber-500/35 p-4 text-xs sm:text-sm text-amber-100 space-y-1"
        >
          <p className="font-semibold">Not enough deliveries yet</p>
          <p className="text-amber-200/80 text-xs">
            {summary.message || 'More deliveries are needed before generating 3 verified highlights.'}
          </p>
        </div>
      ) : summary?.status === 'ready' && Array.isArray(summary.highlights) && summary.highlights.length === 3 ? (
        <div className="space-y-3">
          <ol className="space-y-2.5" aria-label="Three innings highlights">
            {summary.highlights.map((line, idx) => (
              <li
                key={`${summary.cycle}-${summary.innings}-${idx}`}
                className="flex items-start gap-3 rounded-md bg-canvas/80 border border-borderline px-3.5 py-2.5"
              >
                <span className="shrink-0 h-5 w-5 rounded-full bg-accent/15 border border-accent/40 text-accent text-[11px] font-bold flex items-center justify-center tabular-score mt-0.5">
                  {idx + 1}
                </span>
                <p className="text-xs sm:text-sm text-slate-100 leading-relaxed min-w-0">
                  {line}
                </p>
              </li>
            ))}
          </ol>

          <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-borderline/70 text-[11px] text-slate-400 tabular-score">
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
              {summary.batting_team?.name ? (
                <span className="font-semibold text-slate-200">
                  {summary.batting_team.name}
                </span>
              ) : null}
              {summary.stats ? (
                <>
                  <span>
                    {summary.stats.runs}/{summary.stats.wickets} ({summary.stats.overs_display} ov)
                  </span>
                  <span>RR {formatRunRate(summary.stats.run_rate)}</span>
                  <span>4s: {summary.stats.fours}</span>
                  <span>6s: {summary.stats.sixes}</span>
                </>
              ) : null}
            </div>
            <span>
              Innings {summary.innings} &bull; Seq #{summary.grounded_on_seq}
            </span>
          </div>
        </div>
      ) : (
        <div
          role="status"
          className="rounded-md bg-canvas/70 border border-borderline p-4 text-center text-xs sm:text-sm text-slate-400"
        >
          No innings highlights available yet.
        </div>
      )}
    </section>
  );
}
