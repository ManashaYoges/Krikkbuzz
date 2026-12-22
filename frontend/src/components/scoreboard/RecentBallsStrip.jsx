import { getBallBadgeInfo } from '../../utils/formatters';

export function RecentBallsStrip({ balls = [] }) {
  return (
    <section aria-label="Recent deliveries" className="kb-card px-4 sm:px-5 py-3.5">
      <div className="flex items-center justify-between gap-2 mb-2.5">
        <h2 className="text-xs font-bold uppercase tracking-wider text-slate-300">
          Recent Deliveries
        </h2>
        <span className="text-[11px] text-slate-500">
          Oldest → Latest
        </span>
      </div>

      {balls.length === 0 ? (
        <p className="text-xs text-slate-400 py-1">
          Waiting for deliveries in the current innings...
        </p>
      ) : (
        <div
          className="flex items-center gap-2 overflow-x-auto pb-1"
          role="list"
          aria-label="Sequence of recent deliveries"
        >
          {balls.map((ball) => {
            const badge = getBallBadgeInfo(ball);
            return (
              <div
                key={ball.seq}
                role="listitem"
                title={`#${ball.seq} (${ball.over_ball_label}) — ${badge.title}: ${ball.description || ''}`}
                className="flex flex-col items-center gap-1 shrink-0"
              >
                <span
                  className={`inline-flex items-center justify-center min-w-[36px] h-9 px-2 rounded-full border text-xs font-bold tabular-score ${badge.className}`}
                >
                  {badge.label}
                </span>
                <span className="text-[10px] text-slate-500 tabular-score">
                  {ball.over_ball_label}
                </span>
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}
