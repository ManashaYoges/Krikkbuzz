import { Trophy, RefreshCw } from 'lucide-react';
import { formatRelativeTime } from '../../utils/formatters';

export function LeaderboardPanel({
  entries = [],
  updatedAt = null,
  currentUserId = null,
  loading = false,
  onRefresh,
}) {
  return (
    <section aria-label="Prediction leaderboard" className="kb-card overflow-hidden">
      <div className="px-4 sm:px-5 py-3 bg-elevated/60 border-b border-borderline flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Trophy className="h-4 w-4 text-accent" aria-hidden="true" />
          <h2 className="text-sm font-bold uppercase tracking-wider text-slate-100">
            Leaderboard
          </h2>
        </div>
        <div className="flex items-center gap-2">
          {updatedAt ? (
            <span className="text-[11px] text-slate-500 hidden sm:inline">
              Updated {formatRelativeTime(updatedAt)}
            </span>
          ) : null}
          {onRefresh ? (
            <button
              type="button"
              onClick={onRefresh}
              aria-label="Refresh leaderboard"
              className="p-1.5 rounded text-slate-400 hover:text-white hover:bg-elevated"
            >
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          ) : null}
        </div>
      </div>

      {loading ? (
        <div className="p-6 text-center text-xs text-slate-400">Loading leaderboard...</div>
      ) : entries.length === 0 ? (
        <div className="p-6 text-center space-y-1">
          <p className="text-sm font-medium text-slate-300">No scored predictions yet</p>
          <p className="text-xs text-slate-500">
            Rankings appear automatically after predicted overs are completed.
          </p>
        </div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs sm:text-sm">
            <thead>
              <tr className="border-b border-borderline text-[11px] uppercase tracking-wider text-slate-400 bg-canvas/50">
                <th scope="col" className="py-2.5 pl-4 pr-2">#</th>
                <th scope="col" className="py-2.5 px-2">Fan</th>
                <th scope="col" className="py-2.5 px-2 text-right">Pts</th>
                <th scope="col" className="py-2.5 px-2 text-right hidden sm:table-cell">Exact</th>
                <th scope="col" className="py-2.5 px-2 text-right hidden sm:table-cell">Part</th>
                <th scope="col" className="py-2.5 pl-2 pr-4 text-right">Tot</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-borderline tabular-score">
              {entries.map((row) => {
                const isMe = currentUserId && row.user_id === currentUserId;
                return (
                  <tr
                    key={row.user_id}
                    className={isMe ? 'bg-accent/10' : 'hover:bg-elevated/30'}
                  >
                    <td className="py-2.5 pl-4 pr-2 font-bold text-slate-300">
                      {row.rank === 1 ? (
                        <span className="text-accent">1</span>
                      ) : (
                        row.rank
                      )}
                    </td>
                    <td className="py-2.5 px-2 font-medium text-white max-w-[140px] truncate">
                      {row.display_name}
                      {isMe ? (
                        <span className="ml-1.5 text-[10px] font-bold uppercase text-accent">
                          You
                        </span>
                      ) : null}
                    </td>
                    <td className="py-2.5 px-2 text-right font-extrabold text-accent">
                      {row.total_points}
                    </td>
                    <td className="py-2.5 px-2 text-right text-slate-300 hidden sm:table-cell">
                      {row.correct_predictions}
                    </td>
                    <td className="py-2.5 px-2 text-right text-slate-300 hidden sm:table-cell">
                      {row.partial_predictions}
                    </td>
                    <td className="py-2.5 pl-2 pr-4 text-right text-slate-400">
                      {row.total_predictions}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
