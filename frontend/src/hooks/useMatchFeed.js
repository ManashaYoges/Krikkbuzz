import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { getCommentaryHistory, getLeaderboard, getMatchBalls, listMatches } from '../api/endpoints';
import { useMatchSocket } from './useMatchSocket';
import { safeJsonParse } from '../utils/formatters';
import { loadScorecardSnapshot, saveMatchesSnapshot, saveScorecardSnapshot } from '../utils/offlineScorecard';

const MAX_DISPLAY_BALLS = 200;

function getPredictionsStorageKey(matchId, userId) {
  return `krikbuzz_predictions_${matchId}_${userId}`;
}

function loadStoredPredictions(matchId, userId) {
  if (!matchId || !userId) return [];
  try {
    const parsed = safeJsonParse(window.sessionStorage.getItem(getPredictionsStorageKey(matchId, userId)), []);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

function saveStoredPredictions(matchId, userId, items) {
  if (!matchId || !userId) return;
  try {
    window.sessionStorage.setItem(getPredictionsStorageKey(matchId, userId), JSON.stringify(items));
  } catch {
    // Ignore storage failures.
  }
}

function sortBallsDescending(ballMap) {
  return Array.from(ballMap.values())
    .sort((a, b) => b.seq - a.seq)
    .slice(0, MAX_DISPLAY_BALLS);
}

function trimBallMap(ballMap) {
  if (ballMap.size <= MAX_DISPLAY_BALLS) return;
  const sortedSeqs = Array.from(ballMap.keys()).sort((a, b) => a - b);
  const removeCount = ballMap.size - MAX_DISPLAY_BALLS;
  for (let i = 0; i < removeCount; i += 1) {
    ballMap.delete(sortedSeqs[i]);
  }
}

function mergeScoreboardSnapshot(prevScoreboard, snapshot, ball) {
  if (!snapshot) return prevScoreboard;
  const base = prevScoreboard || {};
  const next = {
    ...base,
    runs: snapshot.runs ?? base.runs ?? 0,
    runs_batter: snapshot.runs_batter ?? base.runs_batter ?? 0,
    wickets: snapshot.wickets ?? base.wickets ?? 0,
    legal_balls: snapshot.legal_balls ?? base.legal_balls ?? 0,
    overs_display: snapshot.overs_display ?? base.overs_display ?? '0.0',
    run_rate: snapshot.run_rate ?? base.run_rate ?? 0,
    extras: snapshot.extras ?? base.extras ?? 0,
    current_over: snapshot.current_over ?? base.current_over ?? 1,
  };
  if (ball) {
    next.last_ball_summary = ball.description || `${ball.runs_total ?? 0} run(s)`;
    if (ball.batter) next.striker = ball.batter;
    if (ball.bowler) next.bowler = ball.bowler;
    if (typeof ball.over === 'number' && typeof ball.is_legal === 'boolean') {
      if (next.legal_balls % 6 === 0 && ball.is_legal) {
        next.next_ball_in_over = 1;
        next.delivery_attempt_in_over = 0;
      } else {
        next.next_ball_in_over = (next.legal_balls % 6) + 1;
        next.delivery_attempt_in_over = Math.max(
          Number(base.delivery_attempt_in_over || 0) + 1,
          Number(ball.delivery_attempt || 1)
        );
      }
    }
  }
  return next;
}

export function useMatchFeed({ matchId, token = null, userId = null }) {
  const [match, setMatch] = useState(null);
  const [balls, setBalls] = useState([]);
  const [leaderboard, setLeaderboard] = useState([]);
  const [leaderboardUpdatedAt, setLeaderboardUpdatedAt] = useState(null);
  const [chatMessages, setChatMessages] = useState([]);
  const [userPredictions, setUserPredictions] = useState([]);
  const [lastSettlement, setLastSettlement] = useState(null);
  const [lastBallFlashSeq, setLastBallFlashSeq] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [resyncNotice, setResyncNotice] = useState(null);
  const [initialLastSeq, setInitialLastSeq] = useState(0);
  const [isOfflineCached, setIsOfflineCached] = useState(false);
  const [cachedAt, setCachedAt] = useState(null);

  const ballsMapRef = useRef(new Map());
  const chatIdsRef = useRef(new Set());
  const highestScoreboardSeqRef = useRef(0);
  const currentCycleRef = useRef(1);
  const currentInningsRef = useRef(1);

  // Load persisted session predictions when user/match changes.
  useEffect(() => {
    setUserPredictions(loadStoredPredictions(matchId, userId));
  }, [matchId, userId]);

  const applyCommentaryItem = useCallback((item) => {
    if (!item || typeof item.seq !== 'number') return false;
    const existing = ballsMapRef.current.get(item.seq);
    if (!existing) return false;
    ballsMapRef.current.set(item.seq, {
      ...existing,
      commentary: item.commentary ?? existing.commentary,
      commentary_status: item.commentary_status ?? existing.commentary_status,
      commentary_source: item.commentary_source ?? existing.commentary_source,
      commentary_generated_at: item.commentary_generated_at ?? existing.commentary_generated_at,
    });
    return true;
  }, []);

  const mergeIncomingBall = useCallback(
    (ball, { isLive = false } = {}) => {
      if (!ball || typeof ball.seq !== 'number') return false;
      const existing = ballsMapRef.current.get(ball.seq);

      if (existing) {
        // Duplicate sequence: never duplicate card; merge commentary fields only.
        const merged = {
          ...existing,
          commentary: ball.commentary ?? existing.commentary,
          commentary_status:
            ball.commentary_status && ball.commentary_status !== 'pending'
              ? ball.commentary_status
              : existing.commentary_status,
          commentary_source: ball.commentary_source ?? existing.commentary_source,
          commentary_generated_at: ball.commentary_generated_at ?? existing.commentary_generated_at,
        };
        ballsMapRef.current.set(ball.seq, merged);
        return false;
      }

      ballsMapRef.current.set(ball.seq, ball);
      trimBallMap(ballsMapRef.current);

      // Guard against older scoreboard snapshots overwriting newer ones.
      if (ball.seq > highestScoreboardSeqRef.current) {
        highestScoreboardSeqRef.current = ball.seq;
        setMatch((prev) => {
          if (!prev) return prev;
          const ballCycle = ball.cycle ?? prev.cycle;
          const ballInnings = ball.innings ?? prev.innings;
          // Ignore snapshot from an already superseded cycle/innings if live state moved on.
          if (ballCycle < prev.cycle || (ballCycle === prev.cycle && ballInnings < prev.innings)) {
            return { ...prev, last_seq: Math.max(prev.last_seq || 0, ball.seq) };
          }
          return {
            ...prev,
            last_seq: Math.max(prev.last_seq || 0, ball.seq),
            cycle: ballCycle,
            innings: ballInnings,
            scoreboard: mergeScoreboardSnapshot(prev.scoreboard, ball.scoreboard_snapshot, ball),
            updated_at: ball.created_at || prev.updated_at,
          };
        });
        if (isLive) {
          setLastBallFlashSeq(ball.seq);
        }
      }
      return true;
    },
    []
  );

  const appendChatMessage = useCallback(
    (msg) => {
      if (!msg || !msg.id) return;
      if (msg.match_id && msg.match_id !== matchId) return;
      if (chatIdsRef.current.has(msg.id)) return;
      chatIdsRef.current.add(msg.id);
      setChatMessages((prev) => {
        const next = [...prev, msg];
        next.sort((a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime());
        return next;
      });
    },
    [matchId]
  );

  const recordSubmittedPrediction = useCallback(
    (prediction) => {
      if (!prediction) return;
      setUserPredictions((prev) => {
        const filtered = prev.filter((p) => p.id !== prediction.id);
        const next = [prediction, ...filtered];
        saveStoredPredictions(matchId, userId, next);
        return next;
      });
    },
    [matchId, userId]
  );

  const loadInitialData = useCallback(async (signal) => {
    if (!matchId) return;
    setLoading(true);
    setError(null);
    setResyncNotice(null);
    ballsMapRef.current = new Map();
    chatIdsRef.current = new Set();
    highestScoreboardSeqRef.current = 0;
    setChatMessages([]);
    setLastSettlement(null);

    try {
      const [matchesResp, leaderboardResp, commentaryResp] = await Promise.all([
        listMatches({ signal }),
        getLeaderboard(matchId, { limit: 20, signal }).catch(() => null),
        getCommentaryHistory(matchId, { limit: 100, signal }).catch(() => null),
      ]);

      const found = (matchesResp?.matches || []).find((m) => m.id === matchId);
      if (!found) {
        setMatch(null);
        setIsOfflineCached(false);
        setCachedAt(null);
        setError(`Match "${matchId}" was not found.`);
        setLoading(false);
        return;
      }

      if (Array.isArray(matchesResp?.matches)) {
        saveMatchesSnapshot(matchesResp.matches);
      }
      saveScorecardSnapshot(found);
      setIsOfflineCached(false);
      setCachedAt(null);

      const baselineSince = Math.max(0, (found.last_seq || 0) - 60);
      const ballsResp = await getMatchBalls(matchId, { since: baselineSince, limit: 200, signal }).catch(() => null);

      currentCycleRef.current = found.cycle || 1;
      currentInningsRef.current = found.innings || 1;
      highestScoreboardSeqRef.current = found.last_seq || 0;
      setMatch(found);

      if (ballsResp?.balls && Array.isArray(ballsResp.balls)) {
        for (const ball of ballsResp.balls) {
          ballsMapRef.current.set(ball.seq, ball);
          if (ball.seq > highestScoreboardSeqRef.current) {
            highestScoreboardSeqRef.current = ball.seq;
          }
        }
        trimBallMap(ballsMapRef.current);
      }

      if (commentaryResp?.items && Array.isArray(commentaryResp.items)) {
        for (const item of commentaryResp.items) {
          applyCommentaryItem(item);
        }
      }

      setBalls(sortBallsDescending(ballsMapRef.current));
      setInitialLastSeq(Math.max(found.last_seq || 0, ballsResp?.latest_seq || 0));

      if (leaderboardResp?.entries) {
        setLeaderboard(leaderboardResp.entries);
        setLeaderboardUpdatedAt(leaderboardResp.updated_at || null);
      }
    } catch (err) {
      if (err?.name === 'AbortError') return;
      // Offline / network fallback: show the last cached public scorecard (clearly marked stale).
      const cached = loadScorecardSnapshot(matchId);
      if (cached?.match) {
        setMatch(cached.match);
        setIsOfflineCached(true);
        setCachedAt(cached.cachedAt);
        setError(null);
      } else {
        setIsOfflineCached(false);
        setCachedAt(null);
        setError(err?.message || 'Failed to load match details.');
      }
    } finally {
      setLoading(false);
    }
  }, [matchId, applyCommentaryItem]);

  useEffect(() => {
    const controller = new AbortController();
    loadInitialData(controller.signal);
    return () => controller.abort();
  }, [loadInitialData]);

  const handleWsEvent = useCallback(
    (envelope) => {
      if (!envelope || envelope.match_id !== matchId) return;
      const { type, data, replayed } = envelope;

      switch (type) {
        case 'sync_start': {
          if (data?.scoreboard) {
            setMatch((prev) => {
              if (!prev) return prev;
              const nextCycle = data.cycle ?? prev.cycle;
              const nextInnings = data.innings ?? prev.innings;
              currentCycleRef.current = nextCycle;
              currentInningsRef.current = nextInnings;
              const nextSeq = data.latest_seq ?? prev.last_seq;
              if (typeof nextSeq === 'number' && nextSeq >= highestScoreboardSeqRef.current) {
                highestScoreboardSeqRef.current = nextSeq;
              }
              return {
                ...prev,
                cycle: nextCycle,
                innings: nextInnings,
                last_seq: Math.max(prev.last_seq || 0, nextSeq || 0),
                teams: data.teams || prev.teams,
                scoreboard: { ...prev.scoreboard, ...data.scoreboard },
                previous_innings:
                  data.previous_innings !== undefined ? data.previous_innings : prev.previous_innings,
              };
            });
          }
          if (data?.resync_required) {
            setResyncNotice(
              `You were offline for more than 500 balls. Synced the latest ${data.replayed_count || 500} deliveries.`
            );
          }
          break;
        }

        case 'ball': {
          const inserted = mergeIncomingBall(data, { isLive: !replayed });
          if (inserted || ballsMapRef.current.has(data?.seq)) {
            setBalls(sortBallsDescending(ballsMapRef.current));
          }
          break;
        }

        case 'replay_complete': {
          setBalls(sortBallsDescending(ballsMapRef.current));
          break;
        }

        case 'commentary_update': {
          if (applyCommentaryItem(data)) {
            setBalls(sortBallsDescending(ballsMapRef.current));
          }
          break;
        }

        case 'chat_message': {
          appendChatMessage(data);
          break;
        }

        case 'match_cycle_reset': {
          const newCycle = data?.new_cycle ?? currentCycleRef.current;
          const newInnings = data?.new_innings ?? currentInningsRef.current;
          currentCycleRef.current = newCycle;
          currentInningsRef.current = newInnings;
          setMatch((prev) => {
            if (!prev) return prev;
            return {
              ...prev,
              cycle: newCycle,
              innings: newInnings,
              teams: data?.teams || prev.teams,
              scoreboard: data?.scoreboard
                ? {
                    ...prev.scoreboard,
                    ...data.scoreboard,
                    extras_breakdown: { wides: 0, no_balls: 0, byes: 0, leg_byes: 0 },
                    fours: 0,
                    sixes: 0,
                    next_ball_in_over: 1,
                    delivery_attempt_in_over: 0,
                  }
                : prev.scoreboard,
              previous_innings:
                data?.previous_innings_summary !== undefined
                  ? data.previous_innings_summary
                  : prev.previous_innings,
            };
          });
          setBalls(sortBallsDescending(ballsMapRef.current));
          break;
        }

        case 'prediction_settled': {
          setLastSettlement(data);
          if (data && typeof data.over === 'number') {
            const bucketOrder = ['0-5', '6-10', '11+'];
            setUserPredictions((prev) => {
              let changed = false;
              const next = prev.map((p) => {
                if (
                  p.status === 'pending' &&
                  p.cycle === data.cycle &&
                  p.innings === data.innings &&
                  p.over === data.over
                ) {
                  changed = true;
                  const pIdx = bucketOrder.indexOf(p.bucket);
                  const aIdx = bucketOrder.indexOf(data.actual_bucket);
                  const dist = pIdx >= 0 && aIdx >= 0 ? Math.abs(pIdx - aIdx) : 2;
                  const result = dist === 0 ? 'exact' : dist === 1 ? 'partial' : 'miss';
                  const points = dist === 0 ? 10 : dist === 1 ? 3 : 0;
                  return {
                    ...p,
                    status: 'scored',
                    actual_runs: data.actual_runs,
                    actual_bucket: data.actual_bucket,
                    result,
                    points,
                  };
                }
                return p;
              });
              if (changed) {
                saveStoredPredictions(matchId, userId, next);
              }
              return next;
            });
          }
          break;
        }

        case 'leaderboard_update': {
          if (Array.isArray(data?.entries)) {
            setLeaderboard(data.entries);
            setLeaderboardUpdatedAt(envelope.timestamp || new Date().toISOString());
          }
          break;
        }

        case 'error': {
          if (data?.code === 'RESYNC_REQUIRED') {
            setResyncNotice(data.message || 'Large gap detected; showing latest deliveries.');
          }
          break;
        }

        default:
          break;
      }
    },
    [matchId, userId, mergeIncomingBall, applyCommentaryItem, appendChatMessage]
  );

  const handlePollBalls = useCallback(
    (response) => {
      if (!response) return;
      let changed = false;
      if (Array.isArray(response.balls)) {
        for (const ball of response.balls) {
          if (mergeIncomingBall(ball, { isLive: true })) {
            changed = true;
          }
        }
      }
      if (changed) {
        setBalls(sortBallsDescending(ballsMapRef.current));
      }
      if (response.scoreboard) {
        setMatch((prev) => {
          if (!prev) return prev;
          if (typeof response.latest_seq === 'number' && response.latest_seq < highestScoreboardSeqRef.current) {
            return prev;
          }
          return {
            ...prev,
            last_seq: Math.max(prev.last_seq || 0, response.latest_seq || 0),
            scoreboard: { ...prev.scoreboard, ...response.scoreboard },
          };
        });
      }
    },
    [mergeIncomingBall]
  );

  // Persist latest public scorecard whenever live updates advance the match state.
  useEffect(() => {
    if (match && !isOfflineCached) {
      saveScorecardSnapshot(match);
    }
  }, [match, isOfflineCached]);

  const socket = useMatchSocket({
    matchId,
    token,
    enabled: Boolean(matchId && !loading && !error && !isOfflineCached),
    initialLastSeq,
    onEvent: handleWsEvent,
    onPollBalls: handlePollBalls,
  });

  const refreshLeaderboard = useCallback(async () => {
    if (!matchId) return;
    try {
      const resp = await getLeaderboard(matchId, { limit: 20 });
      if (resp?.entries) {
        setLeaderboard(resp.entries);
        setLeaderboardUpdatedAt(resp.updated_at || null);
      }
    } catch {
      // Non-fatal manual refresh failure.
    }
  }, [matchId]);

  const currentCycleBalls = useMemo(() => {
    if (!match) return balls;
    return balls.filter(
      (b) => (b.cycle ?? match.cycle) === match.cycle && (b.innings ?? match.innings) === match.innings
    );
  }, [balls, match]);

  const recentOverBalls = useMemo(() => {
    return currentCycleBalls.slice(0, 12).reverse();
  }, [currentCycleBalls]);

  return {
    match,
    balls,
    currentCycleBalls,
    recentOverBalls,
    leaderboard,
    leaderboardUpdatedAt,
    chatMessages,
    userPredictions,
    lastSettlement,
    lastBallFlashSeq,
    loading,
    error,
    resyncNotice,
    isOfflineCached,
    cachedAt,
    connectionStatus: isOfflineCached ? 'offline_cached' : socket.status,
    pollingActive: isOfflineCached ? false : socket.pollingActive,
    reconnectAttempt: socket.reconnectAttempt,
    wsError: socket.lastError,
    reload: loadInitialData,
    appendChatMessage,
    recordSubmittedPrediction,
    refreshLeaderboard,
  };
}
