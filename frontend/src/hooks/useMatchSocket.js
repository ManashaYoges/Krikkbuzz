import { useCallback, useEffect, useRef, useState } from 'react';
import { buildMatchWsUrl } from '../api/client';
import { getMatchBalls } from '../api/endpoints';

const MAX_BACKOFF_MS = 15000;
const BASE_BACKOFF_MS = 1000;
const JITTER_MS = 500;
const SILENCE_TIMEOUT_MS = 45000;
const REST_POLL_THRESHOLD = 3;
const REST_POLL_INTERVAL_MS = 5000;

export function getSeqStorageKey(matchId) {
  return `krikbuzz_last_seq_${matchId}`;
}

export function readStoredSeq(matchId) {
  if (!matchId) return 0;
  try {
    const raw = window.sessionStorage.getItem(getSeqStorageKey(matchId));
    const parsed = Number.parseInt(raw || '0', 10);
    return Number.isFinite(parsed) && parsed >= 0 ? parsed : 0;
  } catch {
    return 0;
  }
}

export function writeStoredSeq(matchId, seq) {
  if (!matchId || typeof seq !== 'number' || !Number.isFinite(seq) || seq < 0) return;
  try {
    window.sessionStorage.setItem(getSeqStorageKey(matchId), String(Math.floor(seq)));
  } catch {
    // Ignore storage failures.
  }
}

export function useMatchSocket({
  matchId,
  token = null,
  enabled = true,
  initialLastSeq = 0,
  onEvent,
  onPollBalls,
}) {
  const [status, setStatus] = useState(enabled && matchId ? 'connecting' : 'disconnected');
  const [pollingActive, setPollingActive] = useState(false);
  const [reconnectAttempt, setReconnectAttempt] = useState(0);
  const [lastError, setLastError] = useState(null);

  const lastSeqRef = useRef(Math.max(initialLastSeq || 0, readStoredSeq(matchId)));
  const wsRef = useRef(null);
  const reconnectTimerRef = useRef(null);
  const silenceTimerRef = useRef(null);
  const pollTimerRef = useRef(null);
  const attemptRef = useRef(0);
  const unmountedRef = useRef(false);
  const onEventRef = useRef(onEvent);
  const onPollBallsRef = useRef(onPollBalls);

  useEffect(() => {
    onEventRef.current = onEvent;
  }, [onEvent]);

  useEffect(() => {
    onPollBallsRef.current = onPollBalls;
  }, [onPollBalls]);

  // Keep lastSeqRef monotonic when switching matchId or receiving REST baseline.
  const matchIdRef = useRef(matchId);
  useEffect(() => {
    if (matchIdRef.current !== matchId) {
      matchIdRef.current = matchId;
      lastSeqRef.current = Math.max(initialLastSeq || 0, readStoredSeq(matchId));
    } else if (typeof initialLastSeq === 'number' && initialLastSeq > lastSeqRef.current) {
      lastSeqRef.current = initialLastSeq;
      writeStoredSeq(matchId, lastSeqRef.current);
    }
  }, [matchId, initialLastSeq]);

  const advanceLastSeq = useCallback(
    (seq) => {
      if (typeof seq === 'number' && Number.isFinite(seq) && seq > lastSeqRef.current) {
        lastSeqRef.current = seq;
        writeStoredSeq(matchIdRef.current, seq);
      }
      return lastSeqRef.current;
    },
    []
  );

  const clearTimers = useCallback(() => {
    if (reconnectTimerRef.current !== null) {
      window.clearTimeout(reconnectTimerRef.current);
      reconnectTimerRef.current = null;
    }
    if (silenceTimerRef.current !== null) {
      window.clearTimeout(silenceTimerRef.current);
      silenceTimerRef.current = null;
    }
  }, []);

  const stopPolling = useCallback(() => {
    if (pollTimerRef.current !== null) {
      window.clearInterval(pollTimerRef.current);
      pollTimerRef.current = null;
    }
    setPollingActive(false);
  }, []);

  useEffect(() => {
    if (!enabled || !matchId) {
      setStatus('disconnected');
      clearTimers();
      stopPolling();
      return undefined;
    }

    if (!token) {
      setStatus('auth_required');
      setLastError(null);
      clearTimers();
      stopPolling();
      return undefined;
    }

    unmountedRef.current = false;
    attemptRef.current = 0;

    const resetSilenceWatchdog = (socket) => {
      if (silenceTimerRef.current !== null) {
        window.clearTimeout(silenceTimerRef.current);
      }
      silenceTimerRef.current = window.setTimeout(() => {
        if (wsRef.current === socket && socket.readyState === WebSocket.OPEN) {
          try {
            socket.close(4000, 'Heartbeat silence timeout');
          } catch {
            // Ignore close failure.
          }
        }
      }, SILENCE_TIMEOUT_MS);
    };

    const startPollingFallback = () => {
      if (pollTimerRef.current !== null) return;
      setPollingActive(true);
      pollTimerRef.current = window.setInterval(async () => {
        if (unmountedRef.current || !matchIdRef.current) return;
        try {
          const data = await getMatchBalls(matchIdRef.current, {
            since: lastSeqRef.current,
            limit: 200,
          });
          if (data && typeof data.latest_seq === 'number') {
            advanceLastSeq(data.latest_seq);
          }
          if (onPollBallsRef.current) {
            onPollBallsRef.current(data);
          }
        } catch {
          // Keep retrying while WS reconnects.
        }
      }, REST_POLL_INTERVAL_MS);
    };

    let connect;

    const scheduleReconnect = (reasonMessage = null) => {
      if (unmountedRef.current) return;
      const attempt = attemptRef.current;
      attemptRef.current += 1;
      setReconnectAttempt(attemptRef.current);
      setStatus('reconnecting');
      if (reasonMessage) {
        setLastError(reasonMessage);
      }

      if (attemptRef.current >= REST_POLL_THRESHOLD) {
        startPollingFallback();
      }

      const expDelay = Math.min(MAX_BACKOFF_MS, BASE_BACKOFF_MS * Math.pow(2, attempt));
      const jitter = Math.floor(Math.random() * JITTER_MS);
      const delay = expDelay + jitter;

      if (reconnectTimerRef.current !== null) {
        window.clearTimeout(reconnectTimerRef.current);
      }
      reconnectTimerRef.current = window.setTimeout(() => {
        if (!unmountedRef.current) {
          connect();
        }
      }, delay);
    };

    connect = () => {
      if (unmountedRef.current) return;
      clearTimers();

      const since = lastSeqRef.current;
      const wsUrl = buildMatchWsUrl(matchId, since);
      setStatus(attemptRef.current > 0 ? 'reconnecting' : 'connecting');

      let socket;
      try {
        socket = new WebSocket(wsUrl);
      } catch {
        scheduleReconnect('Unable to open live WebSocket connection.');
        return;
      }

      wsRef.current = socket;

      socket.onopen = () => {
        if (unmountedRef.current || wsRef.current !== socket) return;
        setLastError(null);
        // Authenticate via post-connect JSON frame — never pass JWT in query string.
        try {
          socket.send(JSON.stringify({ type: 'auth', token }));
        } catch {
          scheduleReconnect('Unable to authenticate live WebSocket connection.');
          return;
        }
        resetSilenceWatchdog(socket);
      };

      socket.onmessage = (messageEvent) => {
        if (unmountedRef.current || wsRef.current !== socket) return;
        resetSilenceWatchdog(socket);

        let envelope;
        try {
          envelope = JSON.parse(messageEvent.data);
        } catch {
          return;
        }
        if (!envelope || typeof envelope.type !== 'string') return;

        if (envelope.type === 'ping') {
          try {
            if (socket.readyState === WebSocket.OPEN) {
              socket.send(JSON.stringify({ type: 'pong' }));
            }
          } catch {
            // Ignore send error; onclose will reconnect.
          }
          return;
        }

        if (envelope.type === 'sync_start') {
          setStatus('syncing');
        } else if (envelope.type === 'ball') {
          if (typeof envelope.seq === 'number') {
            advanceLastSeq(envelope.seq);
          }
        } else if (envelope.type === 'replay_complete') {
          if (typeof envelope.seq === 'number') {
            advanceLastSeq(envelope.seq);
          }
          attemptRef.current = 0;
          setReconnectAttempt(0);
          setLastError(null);
          stopPolling();
          setStatus('live');
        } else if (envelope.type === 'match_cycle_reset') {
          if (typeof envelope.seq === 'number') {
            advanceLastSeq(envelope.seq);
          }
        }

        if (onEventRef.current) {
          onEventRef.current(envelope);
        }
      };

      socket.onerror = () => {
        // Close event handles scheduling reconnect.
      };

      socket.onclose = (closeEvent) => {
        if (silenceTimerRef.current !== null) {
          window.clearTimeout(silenceTimerRef.current);
          silenceTimerRef.current = null;
        }
        if (unmountedRef.current || wsRef.current !== socket) return;
        wsRef.current = null;

        // 4401 means authentication failed/expired — do not spam reconnects.
        if (closeEvent?.code === 4401) {
          setStatus('disconnected');
          setLastError('Live stream authentication failed. Please sign in again.');
          stopPolling();
          return;
        }

        // 4404 means match not found — do not spam reconnects.
        if (closeEvent?.code === 4404) {
          setStatus('disconnected');
          setLastError('Match was not found on the live server.');
          stopPolling();
          return;
        }

        scheduleReconnect(closeEvent?.reason || null);
      };
    };

    connect();

    return () => {
      unmountedRef.current = true;
      clearTimers();
      stopPolling();
      const socket = wsRef.current;
      wsRef.current = null;
      if (socket) {
        socket.onopen = null;
        socket.onmessage = null;
        socket.onerror = null;
        socket.onclose = null;
        try {
          if (socket.readyState === WebSocket.OPEN || socket.readyState === WebSocket.CONNECTING) {
            socket.close(1000, 'Component unmounted');
          }
        } catch {
          // Ignore close errors.
        }
      }
    };
  }, [matchId, token, enabled, advanceLastSeq, clearTimers, stopPolling]);

  return {
    status,
    pollingActive,
    reconnectAttempt,
    lastError,
    lastSeqRef,
    advanceLastSeq,
  };
}
