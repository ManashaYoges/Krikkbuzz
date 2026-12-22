import { formatRunRate } from '../../utils/formatters';

export function PreviousInningsBar({ previous }) {
  if (!previous) return null;

  const teamCode = previous.batting_team?.code || '1st';
  const teamName = previous.batting_team?.name || 'Previous Innings';
  const reasonLabel = previous.reason === 'all_out' ? 'All out' : 'Overs completed';

  return (
    <div
      aria-label="Previous innings summary"
      className="px-4 sm:px-6 py-3 bg-canvas/80 border-t border-borderline flex flex-wrap items-center justify-between gap-2 text-xs sm:text-sm"
    >
      <div className="flex flex-wrap items-center gap-2">
        <span className="px-2 py-0.5 rounded bg-elevated border border-borderline text-[11px] font-semibold uppercase tracking-wider text-slate-300">
          Innings {previous.innings} Summary
        </span>
        <span className="font-semibold text-white">
          {teamName} ({teamCode}):
        </span>
        <span className="tabular-score font-bold text-slate-100">
          {previous.runs}/{previous.wickets} ({previous.overs_display} ov)
        </span>
      </div>
      <div className="flex flex-wrap items-center gap-3 text-xs text-slate-400 tabular-score">
        <span>RR {formatRunRate(previous.run_rate)}</span>
        <span>4s: {previous.fours ?? 0}</span>
        <span>6s: {previous.sixes ?? 0}</span>
        <span className="text-slate-300">{reasonLabel}</span>
      </div>
    </div>
  );
}
