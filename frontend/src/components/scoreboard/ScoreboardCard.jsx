import { formatRunRate, getOversLabel } from '../../utils/formatters';
import { ConnectionStatusBadge } from '../layout/ConnectionBanner';
import { PreviousInningsBar } from './PreviousInningsBar';

export function ScoreboardCard({ match, connectionStatus, pollingActive, flashKey }) {
  if (!match) return null;

  const sb = match.scoreboard || {};
  const batting = match.teams?.batting || { code: 'BAT', name: 'Batting Team' };
  const bowling = match.teams?.bowling || { code: 'BWL', name: 'Bowling Team' };
  const extrasBreakdown = sb.extras_breakdown || {};
  const previous = match.previous_innings;
  const target = previous && match.innings === 2 ? previous.target_runs || (previous.runs ?? 0) + 1 : null;
  const runsNeeded = target !== null ? Math.max(0, target - (sb.runs ?? 0)) : null;

  return (
    <section
      aria-label="Live scoreboard"
      className="kb-card overflow-hidden"
    >
      {/* Broadcast top strip */}
      <div className="px-4 sm:px-6 py-2.5 bg-elevated/80 border-b border-borderline flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex flex-wrap items-center gap-2 text-slate-300">
          <span className="font-bold uppercase tracking-wider text-white">
            {match.format || 'T20'}
          </span>
          <span aria-hidden="true" className="text-slate-600">•</span>
          <span>Cycle {match.cycle || 1}</span>
          <span aria-hidden="true" className="text-slate-600">•</span>
          <span>Innings {match.innings || 1}</span>
          {match.venue ? (
            <>
              <span aria-hidden="true" className="text-slate-600 hidden sm:inline">•</span>
              <span className="hidden sm:inline text-slate-400">{match.venue}</span>
            </>
          ) : null}
        </div>
        <ConnectionStatusBadge status={connectionStatus} pollingActive={pollingActive} />
      </div>

      {/* Main score display */}
      <div key={flashKey || 'initial'} className={`px-4 sm:px-6 py-5 sm:py-6 ${flashKey ? 'animate-score-flash' : ''}`}>
        <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-4">
          <div className="space-y-1 min-w-0">
            <div className="flex items-center gap-2.5 flex-wrap">
              <span className="inline-flex items-center px-2 py-0.5 rounded text-xs font-extrabold tracking-wider bg-accent/15 text-accent border border-accent/30">
                {batting.code}
              </span>
              <h1 className="text-lg sm:text-xl font-bold text-white truncate">
                {batting.name}
                <span className="text-slate-400 font-normal text-sm sm:text-base ml-2">
                  vs {bowling.name} ({bowling.code})
                </span>
              </h1>
            </div>

            {/* Aria-live region updates politely for screen readers */}
            <div aria-live="polite" aria-atomic="true" className="flex items-baseline gap-3 pt-1 flex-wrap">
              <span className="tabular-score text-4xl sm:text-5xl font-extrabold tracking-tight text-white">
                {sb.runs ?? 0}/{sb.wickets ?? 0}
              </span>
              <span className="tabular-score text-lg sm:text-xl font-semibold text-slate-300">
                ({getOversLabel(sb.overs_display)} ov)
              </span>
            </div>
          </div>

          {/* Right side key rates */}
          <div className="grid grid-cols-3 sm:flex sm:items-center gap-3 sm:gap-5 border-t sm:border-t-0 border-borderline pt-3 sm:pt-0">
            <div>
              <span className="block text-[11px] uppercase tracking-wider text-slate-400">CRR</span>
              <span className="tabular-score text-lg font-bold text-accent">
                {formatRunRate(sb.run_rate)}
              </span>
            </div>
            <div>
              <span className="block text-[11px] uppercase tracking-wider text-slate-400">Over</span>
              <span className="tabular-score text-lg font-bold text-white">
                {sb.current_over ?? 1}
              </span>
            </div>
            <div>
              <span className="block text-[11px] uppercase tracking-wider text-slate-400">Extras</span>
              <span className="tabular-score text-lg font-bold text-slate-200">
                {sb.extras ?? 0}
              </span>
            </div>
          </div>
        </div>

        {/* Target line when chasing in innings 2 */}
        {target !== null ? (
          <div className="mt-3 text-xs sm:text-sm font-medium text-accent">
            Target {target} — {runsNeeded === 0 ? 'Target reached' : `${batting.name} need ${runsNeeded} more run${runsNeeded === 1 ? '' : 's'}`}
          </div>
        ) : null}

        {/* Active players strip (only when provided by backend) */}
        {(sb.striker || sb.non_striker || sb.bowler) ? (
          <div className="mt-4 pt-4 border-t border-borderline grid grid-cols-1 sm:grid-cols-3 gap-2 text-xs sm:text-sm">
            {sb.striker ? (
              <div className="flex items-center justify-between sm:justify-start gap-2">
                <span className="text-slate-400">Striker:</span>
                <span className="font-semibold text-white truncate">{sb.striker}*</span>
              </div>
            ) : null}
            {sb.non_striker ? (
              <div className="flex items-center justify-between sm:justify-start gap-2">
                <span className="text-slate-400">Non-striker:</span>
                <span className="font-medium text-slate-200 truncate">{sb.non_striker}</span>
              </div>
            ) : null}
            {sb.bowler ? (
              <div className="flex items-center justify-between sm:justify-start gap-2">
                <span className="text-slate-400">Bowler:</span>
                <span className="font-semibold text-slate-100 truncate">{sb.bowler}</span>
              </div>
            ) : null}
          </div>
        ) : null}

        {/* Last ball summary */}
        {sb.last_ball_summary ? (
          <p className="mt-3 text-xs sm:text-sm text-slate-300 bg-canvas/70 border border-borderline rounded-md px-3 py-2">
            <span className="text-slate-400 font-semibold uppercase text-[11px] mr-2">Last ball:</span>
            {sb.last_ball_summary}
          </p>
        ) : null}

        {/* Extras breakdown line */}
        {(extrasBreakdown.wides || extrasBreakdown.no_balls || extrasBreakdown.byes || extrasBreakdown.leg_byes) ? (
          <p className="mt-2 text-xs text-slate-400 tabular-score">
            Extras breakdown: Wd {extrasBreakdown.wides ?? 0}, Nb {extrasBreakdown.no_balls ?? 0}, B {extrasBreakdown.byes ?? 0}, Lb {extrasBreakdown.leg_byes ?? 0}
          </p>
        ) : null}
      </div>

      {previous ? <PreviousInningsBar previous={previous} /> : null}
    </section>
  );
}
