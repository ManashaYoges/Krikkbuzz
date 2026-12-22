import { useState } from 'react';
import { Shield, Zap, CheckCircle2, AlertCircle } from 'lucide-react';
import { simulateDelivery } from '../../api/endpoints';
import { useAuth } from '../../context/AuthContext';
import { Spinner } from '../layout/Spinner';

const EVENT_PRESETS = [
  { value: '', label: 'Random Realistic Delivery' },
  { value: 'dot', label: 'Dot Ball (0)' },
  { value: 'run', label: 'Single (1 run)' },
  { value: 'four', label: 'Boundary Four (4)' },
  { value: 'six', label: 'Six (6)' },
  { value: 'wicket', label: 'Wicket' },
  { value: 'wide', label: 'Wide (1 extra)' },
  { value: 'no_ball', label: 'No Ball (1 extra)' },
];

function buildPayload(eventType) {
  if (!eventType) return {};
  if (eventType === 'run') return { event_type: 'run', runs_batter: 1 };
  if (eventType === 'four') return { event_type: 'four', runs_batter: 4 };
  if (eventType === 'six') return { event_type: 'six', runs_batter: 6 };
  if (eventType === 'dot') return { event_type: 'dot', runs_batter: 0 };
  if (eventType === 'wicket') return { event_type: 'wicket', is_wicket: true };
  if (eventType === 'wide') return { event_type: 'wide', runs_extra: 1, extra_type: 'wide' };
  if (eventType === 'no_ball') return { event_type: 'no_ball', runs_extra: 1, extra_type: 'no_ball' };
  return { event_type: eventType };
}

export function AdminSimulatePanel({ matchId }) {
  const { isAuthenticated, isAdmin } = useAuth();
  const [eventType, setEventType] = useState('');
  const [loading, setLoading] = useState(false);
  const [feedback, setFeedback] = useState(null);

  // Only render for authenticated admins; backend independently enforces RBAC (401/403).
  if (!isAuthenticated || !isAdmin) {
    return null;
  }

  const handleSimulate = async () => {
    if (loading) return;
    setLoading(true);
    setFeedback(null);

    try {
      const response = await simulateDelivery(matchId, buildPayload(eventType));
      const ball = response?.ball;
      setFeedback({
        type: 'success',
        message: ball
          ? `Injected #${ball.seq} (${ball.over_ball_label} — ${ball.event_type}).${
              response.cycle_reset ? ' Match rolled over to next innings/cycle.' : ''
            }`
          : 'Delivery simulated successfully.',
      });
    } catch (err) {
      if (err?.status === 403) {
        setFeedback({ type: 'error', message: 'Forbidden: Admin role is required to simulate deliveries.' });
      } else if (err?.status === 401) {
        setFeedback({ type: 'error', message: 'Authentication required. Please sign in again.' });
      } else {
        setFeedback({ type: 'error', message: err?.message || 'Failed to simulate delivery.' });
      }
    } finally {
      setLoading(false);
    }
  };

  return (
    <section
      aria-label="Admin simulator controls"
      className="kb-card p-4 sm:p-5 border-accent/40 space-y-3"
    >
      <div className="flex items-center gap-2">
        <Shield className="h-4 w-4 text-accent" aria-hidden="true" />
        <h2 className="text-sm font-bold uppercase tracking-wider text-accent">
          Admin Simulator Control
        </h2>
      </div>

      <p className="text-xs text-slate-400">
        Inject a validated delivery into the live match stream. Enforced server-side by admin RBAC.
      </p>

      <div className="flex flex-col sm:flex-row gap-2">
        <label htmlFor="admin-event-select" className="sr-only">
          Delivery event type
        </label>
        <select
          id="admin-event-select"
          value={eventType}
          onChange={(e) => setEventType(e.target.value)}
          className="kb-input flex-1"
        >
          {EVENT_PRESETS.map((preset) => (
            <option key={preset.value || 'random'} value={preset.value}>
              {preset.label}
            </option>
          ))}
        </select>
        <button
          type="button"
          onClick={handleSimulate}
          disabled={loading}
          className="kb-btn-primary shrink-0"
        >
          {loading ? (
            <Spinner size="sm" label="Sending..." />
          ) : (
            <>
              <Zap className="h-4 w-4" aria-hidden="true" />
              Trigger Delivery
            </>
          )}
        </button>
      </div>

      {feedback ? (
        <div
          role={feedback.type === 'error' ? 'alert' : 'status'}
          className={`flex items-start gap-2 rounded-md border px-3 py-2 text-xs ${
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
    </section>
  );
}
