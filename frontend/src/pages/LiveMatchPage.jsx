import { useEffect, useState } from 'react';
import { AlertCircle, ArrowLeft, RotateCw } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { Link } from '../context/RouterContext';
import { useMatchFeed } from '../hooks/useMatchFeed';
import { useOnlineStatus } from '../hooks/useOnlineStatus';
import { ConnectionBanner } from '../components/layout/ConnectionBanner';
import { Spinner } from '../components/layout/Spinner';
import { OfflineStatusBanner } from '../components/pwa/OfflineStatusBanner';
import { ScoreboardCard } from '../components/scoreboard/ScoreboardCard';
import { RecentBallsStrip } from '../components/scoreboard/RecentBallsStrip';
import { MatchStatsCard } from '../components/scoreboard/MatchStatsCard';
import { InningsHighlightsCard } from '../components/scoreboard/InningsHighlightsCard';
import { BallFeed } from '../components/feed/BallFeed';
import { PredictionPanel } from '../components/predictions/PredictionPanel';
import { LeaderboardPanel } from '../components/predictions/LeaderboardPanel';
import { ChatPanel } from '../components/chat/ChatPanel';
import { AskMatchPanel } from '../components/ask/AskMatchPanel';
import { AdminSimulatePanel } from '../components/admin/AdminSimulatePanel';
import { WicketAlertsButton } from '../components/notifications/WicketAlertsButton';

const SIDEBAR_TABS = [
  { id: 'predict', label: 'Predict' },
  { id: 'chat', label: 'Chat' },
  { id: 'ask', label: 'Ask AI' },
  { id: 'board', label: 'Leaders' },
];

export function LiveMatchPage({ matchId }) {
  const { token, user } = useAuth();
  const [mobileTab, setMobileTab] = useState('predict');
  const isOnline = useOnlineStatus();

  const feed = useMatchFeed({
    matchId,
    token,
    userId: user?.id || null,
  });

  // Automatically refresh cached scorecard when connectivity returns.
  useEffect(() => {
    if (isOnline && feed.isOfflineCached) {
      feed.reload();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isOnline]);

  const effectiveStatus =
    !isOnline || feed.isOfflineCached ? 'offline_cached' : feed.connectionStatus;

  if (feed.loading) {
    return (
      <div className="kb-card p-12 flex items-center justify-center my-8">
        <Spinner size="lg" label="Loading live match centre..." />
      </div>
    );
  }

  if (feed.error || !feed.match) {
    return (
      <div className="max-w-lg mx-auto my-10 kb-card p-6 text-center space-y-4">
        <AlertCircle className="h-9 w-9 text-red-400 mx-auto" aria-hidden="true" />
        <h1 className="text-lg font-bold text-white">Match unavailable</h1>
        <p className="text-sm text-slate-300">
          {feed.error || 'This match could not be loaded.'}
        </p>
        <div className="flex flex-wrap justify-center gap-2">
          <button type="button" onClick={() => feed.reload()} className="kb-btn-primary">
            <RotateCw className="h-4 w-4" aria-hidden="true" />
            Retry
          </button>
          <Link to="/" className="kb-btn-secondary">
            <ArrowLeft className="h-4 w-4" aria-hidden="true" />
            Back to Matches
          </Link>
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Link
          to="/"
          className="inline-flex items-center gap-1.5 text-xs sm:text-sm font-medium text-slate-400 hover:text-white transition-colors"
        >
          <ArrowLeft className="h-4 w-4" aria-hidden="true" />
          All Matches
        </Link>
        <WicketAlertsButton matchId={matchId} />
      </div>

      <OfflineStatusBanner
        isOnline={isOnline}
        isCached={feed.isOfflineCached}
        cachedAt={feed.cachedAt}
        onRetry={() => feed.reload()}
        retrying={feed.loading}
      />

      <ConnectionBanner
        status={effectiveStatus}
        pollingActive={feed.pollingActive}
        reconnectAttempt={feed.reconnectAttempt}
        wsError={feed.wsError}
        resyncNotice={feed.resyncNotice}
      />

      <ScoreboardCard
        match={feed.match}
        connectionStatus={effectiveStatus}
        pollingActive={feed.pollingActive}
        flashKey={feed.lastBallFlashSeq}
      />

      <RecentBallsStrip balls={feed.recentOverBalls} />

      <AdminSimulatePanel matchId={matchId} />

      {/* Mobile tabbed switcher for interactive fan panels */}
      <div className="lg:hidden">
        <div
          role="tablist"
          aria-label="Interactive match panels"
          className="grid grid-cols-4 gap-1 p-1 rounded-lg bg-surface border border-borderline mb-4"
        >
          {SIDEBAR_TABS.map((tab) => {
            const active = mobileTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setMobileTab(tab.id)}
                className={`min-h-[40px] rounded-md text-xs font-bold transition-colors ${
                  active
                    ? 'bg-accent text-slate-950'
                    : 'text-slate-300 hover:text-white hover:bg-elevated'
                }`}
              >
                {tab.label}
              </button>
            );
          })}
        </div>

        <div role="tabpanel">
          {mobileTab === 'predict' ? (
            <PredictionPanel
              match={feed.match}
              userPredictions={feed.userPredictions}
              lastSettlement={feed.lastSettlement}
              onPredictionSubmitted={feed.recordSubmittedPrediction}
            />
          ) : mobileTab === 'chat' ? (
            <ChatPanel
              matchId={matchId}
              messages={feed.chatMessages}
              onMessageAccepted={feed.appendChatMessage}
            />
          ) : mobileTab === 'ask' ? (
            <AskMatchPanel matchId={matchId} />
          ) : (
            <LeaderboardPanel
              entries={feed.leaderboard}
              updatedAt={feed.leaderboardUpdatedAt}
              currentUserId={user?.id}
              onRefresh={feed.refreshLeaderboard}
            />
          )}
        </div>
      </div>

      {/* Main 2-column broadcast layout on desktop */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
        <div className="lg:col-span-7 xl:col-span-8 space-y-5 min-w-0">
          <InningsHighlightsCard match={feed.match} />
          <BallFeed balls={feed.balls} />
          <MatchStatsCard match={feed.match} />
        </div>

        <div className="hidden lg:block lg:col-span-5 xl:col-span-4 space-y-5 min-w-0">
          <PredictionPanel
            match={feed.match}
            userPredictions={feed.userPredictions}
            lastSettlement={feed.lastSettlement}
            onPredictionSubmitted={feed.recordSubmittedPrediction}
          />
          <ChatPanel
            matchId={matchId}
            messages={feed.chatMessages}
            onMessageAccepted={feed.appendChatMessage}
          />
          <AskMatchPanel matchId={matchId} />
          <LeaderboardPanel
            entries={feed.leaderboard}
            updatedAt={feed.leaderboardUpdatedAt}
            currentUserId={user?.id}
            onRefresh={feed.refreshLeaderboard}
          />
        </div>
      </div>
    </div>
  );
}
