import { useEffect, useMemo, useState } from 'react';
import { CheckCircle2, Lock, Target, AlertCircle } from 'lucide-react';
import { submitPrediction } from '../../api/endpoints';
import { useAuth } from '../../context/AuthContext';
import { Link } from '../../context/RouterContext';
import { Spinner } from '../layout/Spinner';

const BUCKETS = [
  { value: '0-5', label: '0–5 runs', hint: 'Quiet over' },
  { value: '6-10', label: '6–10 runs', hint: 'Balanced over' },
  { value: '11+', label: '11+ runs', hint: 'Big over' },
];

export function PredictionPanel({
  match,
  userPredictions = [],
  lastSettlement = null,
  onPredictionSubmitted,
}) {
  const { isAuthenticated } = useAuth();

  const sb = match?.scoreboard || {};
  const maxOvers = match?.max_overs || 20;
  const currentInnings = match?.innings || 1;
  const currentCycle = match?.cycle || 1;
  const currentOver = sb.current_over || 1;
  const currentOverStarted = (sb.delivery_attempt_in_over ?? 0) > 0;

  const defaultTargetOver = useMemo(() => {
    const candidate = currentOverStarted ? currentOver + 1 : currentOver;
    return Math.min(maxOvers, Math.max(1, candidate));
  }, [currentOver, currentOverStarted, maxOvers]);

  const [selectedOver, setSelectedOver] = useState(defaultTargetOver);
  const [selectedBucket, setSelectedBucket] = useState('6-10');
  const [submitting, setSubmitting] = useState(false);
  const [feedback, setFeedback] = useState(null);

  useEffect(() => {
    setSelectedOver((prev) => {
      if (prev < defaultTargetOver || prev > maxOvers) return defaultTargetOver;
      return prev;
    });
  }, [defaultTargetOver, maxOvers]);

  const isTargetOverLocked =
    selectedOver < currentOver || (selectedOver === currentOver && currentOverStarted);

  const existingForSelected = useMemo(
    () =>
      userPredictions.find(
        (p) =>
          p.cycle === currentCycle &&
          p.innings === currentInnings &&
          p.over === selectedOver
      ),
    [userPredictions, currentCycle, currentInnings, selectedOver]
  );

  const overOptions = useMemo(() => {
    const list = [];
    for (let ov = defaultTargetOver; ov <= maxOvers; ov += 1) {
      list.push(ov);
    }
    return list;
  }, [defaultTargetOver, maxOvers]);

  const handleSubmit = async (event) => {
    event.preventDefault();
    if (!match || !isAuthenticated || submitting) return;

    setSubmitting(true);
    setFeedback(null);

    try {
      const response = await submitPrediction(match.id, {
        innings: currentInnings,
        over: selectedOver,
        bucket: selectedBucket,
      });
      if (response?.prediction) {
        onPredictionSubmitted?.(response.prediction);
        setFeedback({
          type: 'success',
          message: `Prediction locked in: ${response.prediction.bucket} runs for Over ${response.prediction.over} (Innings ${response.prediction.innings}).`,
        });
      }
    } catch (err) {
      if (err?.code === 'PREDICTION_DUPLICATE') {
        setFeedback({
          type: 'error',
          message: `You already submitted a prediction for Over ${selectedOver} in Innings ${currentInnings}.`,
        });
      } else if (err?.code === 'PREDICTION_OVER_LOCKED' || err?.code === 'PREDICTION_INNINGS_LOCKED') {
        setFeedback({
          type: 'error',
          message: err.message || 'That over is already locked. Please pick an upcoming over.',
        });
      } else {
        setFeedback({
          type: 'error',
          message: err?.message || 'Unable to submit prediction. Please try again.',
        });
      }
    } finally {
      setSubmitting(false);
    }
  };

  const recentMyPredictions = userPredictions.slice(0, 5);

  return (
    <section aria-label="Over predictions" className="kb-card p-4 sm:p-5 space-y-4">
      <div className="flex items-start justify-between gap-2">
        <div>
          <h2 className="text-sm font-bold uppercase tracking-wider text-slate-100 flex items-center gap-2">
            <Target className="h-4 w-4 text-accent" aria-hidden="true" />
            Predict the Over
          </h2>
          <p className="text-xs text-slate-400 mt-0.5">
            Exact match: <span className="text-accent font-semibold">+10</span> • Adjacent:{' '}
            <span className="text-sky-300 font-semibold">+3</span> • Miss: 0
          </p>
        </div>
        <span className="text-[11px] font-semibold px-2 py-0.5 rounded bg-elevated border border-borderline text-slate-300 tabular-score">
          Inn {currentInnings}
        </span>
      </div>

      {lastSettlement ? (
        <div
          role="status"
          aria-live="polite"
          className="px-3 py-2 rounded-md bg-elevated/80 border border-accent/30 text-xs text-slate-200"
        >
          Over {lastSettlement.over} settled: <strong className="text-white">{lastSettlement.actual_runs} runs</strong>{' '}
          (bucket <span className="text-accent font-semibold">{lastSettlement.actual_bucket}</span>)
          {typeof lastSettlement.scored_count === 'number'
            ? ` • ${lastSettlement.scored_count} scored`
            : ''}
        </div>
      ) : null}

      {!isAuthenticated ? (
        <div className="p-4 rounded-md bg-canvas/80 border border-borderline text-center space-y-3">
          <p className="text-sm text-slate-300">
            Sign in to predict upcoming overs and climb the live leaderboard.
          </p>
          <div className="flex flex-wrap justify-center gap-2">
            <Link to={`/login?next=${encodeURIComponent(`/matches/${match?.id || 'demo'}`)}`} className="kb-btn-primary">
              Sign in
            </Link>
            <Link to="/register" className="kb-btn-secondary">
              Register
            </Link>
          </div>
        </div>
      ) : (
        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label htmlFor="prediction-over-select" className="kb-label">
              Target Over (1-indexed)
            </label>
            {overOptions.length === 0 ? (
              <p className="text-xs text-amber-300 flex items-center gap-1.5 py-2">
                <Lock className="h-3.5 w-3.5" aria-hidden="true" />
                Final over is already in progress. Next innings opens soon.
              </p>
            ) : (
              <select
                id="prediction-over-select"
                className="kb-input tabular-score"
                value={selectedOver}
                onChange={(e) => {
                  setSelectedOver(Number(e.target.value));
                  setFeedback(null);
                }}
              >
                {overOptions.map((ov) => (
                  <option key={ov} value={ov}>
                    Over {ov} {ov === defaultTargetOver ? '(Upcoming)' : ''}
                  </option>
                ))}
              </select>
            )}
            <p className="mt-1 text-[11px] text-slate-500">
              {currentOverStarted
                ? `Over ${currentOver} is locked (in progress). Earliest open over is Over ${defaultTargetOver}.`
                : `Over ${currentOver} has not started yet. Server enforces final lock status.`}
            </p>
          </div>

          <fieldset>
            <legend className="kb-label">Predicted Total Runs</legend>
            <div className="grid grid-cols-3 gap-2">
              {BUCKETS.map((option) => {
                const active = selectedBucket === option.value;
                return (
                  <label
                    key={option.value}
                    className={`cursor-pointer min-h-[56px] rounded-md border px-2 py-2 flex flex-col items-center justify-center text-center transition-colors ${
                      active
                        ? 'bg-accent/15 border-accent text-white'
                        : 'bg-canvas border-borderline text-slate-300 hover:border-slate-500'
                    }`}
                  >
                    <input
                      type="radio"
                      name="prediction-bucket"
                      value={option.value}
                      checked={active}
                      onChange={() => setSelectedBucket(option.value)}
                      className="sr-only"
                    />
                    <span className="text-sm font-bold tabular-score">{option.label}</span>
                    <span className="text-[10px] text-slate-400">{option.hint}</span>
                  </label>
                );
              })}
            </div>
          </fieldset>

          {existingForSelected ? (
            <div className="flex items-center gap-2 text-xs px-3 py-2 rounded-md bg-elevated border border-borderline text-slate-200">
              <CheckCircle2 className="h-4 w-4 text-accent shrink-0" aria-hidden="true" />
              <span>
                Your prediction for Over {selectedOver}: <strong>{existingForSelected.bucket}</strong>{' '}
                ({existingForSelected.status})
              </span>
            </div>
          ) : null}

          {feedback ? (
            <div
              role={feedback.type === 'error' ? 'alert' : 'status'}
              className={`flex items-start gap-2 text-xs px-3 py-2.5 rounded-md border ${
                feedback.type === 'success'
                  ? 'bg-accent/10 border-accent/40 text-emerald-200'
                  : 'bg-red-950/60 border-red-500/40 text-red-200'
              }`}
            >
              {feedback.type === 'success' ? (
                <CheckCircle2 className="h-4 w-4 text-accent shrink-0 mt-0.5" aria-hidden="true" />
              ) : (
                <AlertCircle className="h-4 w-4 text-red-400 shrink-0 mt-0.5" aria-hidden="true" />
              )}
              <span>{feedback.message}</span>
            </div>
          ) : null}

          <button
            type="submit"
            disabled={submitting || overOptions.length === 0 || isTargetOverLocked}
            className="kb-btn-primary w-full"
          >
            {submitting ? <Spinner size="sm" label="Submitting..." /> : `Lock Prediction for Over ${selectedOver}`}
          </button>
        </form>
      )}

      {recentMyPredictions.length > 0 ? (
        <div className="pt-3 border-t border-borderline space-y-2">
          <h3 className="text-[11px] font-bold uppercase tracking-wider text-slate-400">
            Your Session Predictions
          </h3>
          <ul className="space-y-1.5">
            {recentMyPredictions.map((pred) => {
              const badgeColor =
                pred.result === 'exact'
                  ? 'bg-accent/20 text-accent border-accent/40'
                  : pred.result === 'partial'
                  ? 'bg-sky-500/20 text-sky-300 border-sky-500/40'
                  : pred.status === 'scored'
                  ? 'bg-slate-800 text-slate-400 border-slate-600'
                  : 'bg-amber-500/15 text-amber-300 border-amber-500/40';
              return (
                <li
                  key={pred.id}
                  className="flex items-center justify-between gap-2 text-xs bg-canvas/70 border border-borderline rounded-md px-3 py-2"
                >
                  <span className="text-slate-200 tabular-score">
                    Inn {pred.innings} • Ov {pred.over}: <strong className="text-white">{pred.bucket}</strong>
                  </span>
                  <span className={`px-2 py-0.5 rounded-full border text-[10px] font-bold uppercase ${badgeColor}`}>
                    {pred.status === 'scored'
                      ? `${pred.result || 'scored'} (+${pred.points ?? 0})`
                      : pred.status}
                  </span>
                </li>
              );
            })}
          </ul>
        </div>
      ) : null}
    </section>
  );
}
