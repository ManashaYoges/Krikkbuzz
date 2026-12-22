import { Fragment } from 'react';
import { Radio } from 'lucide-react';
import { BallItem } from './BallItem';

export function BallFeed({ balls = [] }) {
  return (
    <section aria-label="Ball-by-ball commentary" className="kb-card overflow-hidden">
      <div className="px-4 sm:px-5 py-3 bg-elevated/60 border-b border-borderline flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Radio className="h-4 w-4 text-accent" aria-hidden="true" />
          <h2 className="text-sm font-bold uppercase tracking-wider text-slate-100">
            Ball-by-Ball & AI Commentary
          </h2>
        </div>
        <span className="text-xs text-slate-400 tabular-score">
          {balls.length} {balls.length === 1 ? 'ball' : 'balls'}
        </span>
      </div>

      {balls.length === 0 ? (
        <div className="p-8 text-center space-y-2">
          <p className="text-sm font-medium text-slate-300">No deliveries recorded yet</p>
          <p className="text-xs text-slate-500">
            Live balls and AI commentary will stream here automatically as soon as play begins.
          </p>
        </div>
      ) : (
        <div className="divide-y divide-borderline max-h-[680px] overflow-y-auto">
          {balls.map((ball, index) => {
            const prev = index > 0 ? balls[index - 1] : null;
            const showCycleDivider =
              prev &&
              ((prev.cycle ?? 1) !== (ball.cycle ?? 1) ||
                (prev.innings ?? 1) !== (ball.innings ?? 1));

            return (
              <Fragment key={ball.seq}>
                {showCycleDivider ? (
                  <div className="px-4 py-1.5 bg-canvas/90 text-[11px] font-bold uppercase tracking-wider text-accent border-y border-accent/20">
                    Earlier: Cycle {ball.cycle ?? 1} • Innings {ball.innings ?? 1}
                  </div>
                ) : null}
                <BallItem ball={ball} />
              </Fragment>
            );
          })}
        </div>
      )}
    </section>
  );
}
