import { BarChart3 } from 'lucide-react';
import { formatRunRate } from '../../utils/formatters';

export function MatchStatsCard({ match }) {
  if (!match) return null;
  const sb = match.scoreboard || {};
  const extras = sb.extras_breakdown || {};

  const stats = [
    { label: 'Batter Runs', value: sb.runs_batter ?? '—' },
    { label: 'Extras', value: sb.extras ?? '—' },
    { label: 'Fours', value: sb.fours ?? '—' },
    { label: 'Sixes', value: sb.sixes ?? '—' },
    { label: 'Run Rate', value: formatRunRate(sb.run_rate) },
    { label: 'Max Overs', value: match.max_overs ?? '—' },
  ];

  return (
    <section aria-label="Match statistics" className="kb-card p-4 sm:p-5 space-y-3">
      <div className="flex items-center gap-2">
        <BarChart3 className="h-4 w-4 text-accent" aria-hidden="true" />
        <h2 className="text-sm font-bold uppercase tracking-wider text-slate-200">
          Match Info & Stats
        </h2>
      </div>

      <dl className="grid grid-cols-2 sm:grid-cols-3 gap-3">
        {stats.map((item) => (
          <div key={item.label} className="bg-canvas/70 border border-borderline rounded-md px-3 py-2">
            <dt className="text-[11px] uppercase tracking-wider text-slate-400">{item.label}</dt>
            <dd className="tabular-score text-base font-bold text-white mt-0.5">{item.value}</dd>
          </div>
        ))}
      </dl>

      <div className="text-xs text-slate-400 flex flex-wrap gap-x-4 gap-y-1 pt-1 border-t border-borderline tabular-score">
        <span>Legal balls: {sb.legal_balls ?? 0}</span>
        <span>Wides: {extras.wides ?? 0}</span>
        <span>No-balls: {extras.no_balls ?? 0}</span>
        <span>Byes: {extras.byes ?? 0}</span>
        <span>Leg-byes: {extras.leg_byes ?? 0}</span>
        <span>Seq: #{match.last_seq ?? 0}</span>
      </div>
    </section>
  );
}
