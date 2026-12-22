import { Sparkles, AlertCircle, Loader2 } from 'lucide-react';
import { formatEventLabel, formatTime, getBallBadgeInfo, isCommentaryReady } from '../../utils/formatters';

export function BallItem({ ball }) {
  const badge = getBallBadgeInfo(ball);
  const ready = isCommentaryReady(ball.commentary_status) && ball.commentary;
  const pending = ball.commentary_status === 'pending' || (!ball.commentary_status && !ball.commentary);
  const failed = ball.commentary_status === 'failed';

  return (
    <article
      aria-label={`Over ${ball.over_ball_label}, ${formatEventLabel(ball.event_type)}`}
      className="px-4 py-3.5 hover:bg-elevated/40 transition-colors"
    >
      <div className="flex items-start gap-3">
        <div className="flex flex-col items-center gap-1 shrink-0 w-12">
          <span
            className={`inline-flex items-center justify-center min-w-[36px] h-9 px-2 rounded-full border text-xs font-extrabold tabular-score ${badge.className}`}
            title={badge.title}
          >
            {badge.label}
          </span>
          <span className="text-[11px] font-semibold text-slate-400 tabular-score">
            {ball.over_ball_label}
          </span>
        </div>

        <div className="flex-1 min-w-0 space-y-1.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span className="font-semibold text-slate-100">
                {ball.bowler} to {ball.batter}
              </span>
              <span className="px-1.5 py-0.5 rounded bg-elevated text-slate-300 text-[10px] font-semibold uppercase tracking-wide">
                {formatEventLabel(ball.event_type)}
              </span>
              {ball.innings ? (
                <span className="text-[11px] text-slate-500">
                  Inn {ball.innings}
                </span>
              ) : null}
            </div>
            <div className="flex items-center gap-2 text-[11px] text-slate-500 tabular-score">
              <span>#{ball.seq}</span>
              {ball.created_at ? <span>{formatTime(ball.created_at)}</span> : null}
            </div>
          </div>

          {ball.description ? (
            <p className="text-sm text-slate-200 leading-snug">{ball.description}</p>
          ) : null}

          {ball.scoreboard_snapshot ? (
            <p className="text-[11px] text-slate-400 tabular-score">
              Score: <span className="text-slate-200 font-semibold">{ball.scoreboard_snapshot.runs}/{ball.scoreboard_snapshot.wickets}</span>
              {' '}({ball.scoreboard_snapshot.overs_display} ov, RR {Number(ball.scoreboard_snapshot.run_rate || 0).toFixed(2)})
            </p>
          ) : null}

          {/* Asynchronous AI commentary block — never blocks ball display */}
          <div className="pt-1">
            {ready ? (
              <div className="flex items-start gap-2 rounded-md bg-accent/5 border border-accent/25 px-3 py-2 text-xs sm:text-sm text-slate-100">
                <Sparkles className="h-4 w-4 text-accent shrink-0 mt-0.5" aria-hidden="true" />
                <div className="min-w-0">
                  <span className="sr-only">AI Commentary: </span>
                  <p className="leading-relaxed">{ball.commentary}</p>
                </div>
              </div>
            ) : pending ? (
              <div className="inline-flex items-center gap-1.5 text-xs text-slate-400">
                <Loader2 className="h-3.5 w-3.5 animate-spin text-accent/80" aria-hidden="true" />
                <span>AI commentary generating...</span>
              </div>
            ) : failed ? (
              <div className="inline-flex items-center gap-1.5 text-xs text-slate-500">
                <AlertCircle className="h-3.5 w-3.5 text-slate-500" aria-hidden="true" />
                <span>AI commentary unavailable for this delivery</span>
              </div>
            ) : null}
          </div>
        </div>
      </div>
    </article>
  );
}
