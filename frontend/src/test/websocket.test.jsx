import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useMatchFeed } from '../hooks/useMatchFeed';
import { MockWebSocket } from './mockWebSocket';
import { sampleBalls, sampleLeaderboard, sampleMatch } from './fixtures';

function mockJsonResponse(body, status = 200) {
  return Promise.resolve({
    ok: status >= 200 && status < 300,
    status,
    headers: new Headers({ 'content-type': 'application/json' }),
    json: () => Promise.resolve(body),
  });
}

describe('WebSocket integration & sequence handling', () => {
  beforeEach(() => {
    MockWebSocket.reset();
    vi.stubGlobal('WebSocket', MockWebSocket);
    vi.stubGlobal(
      'fetch',
      vi.fn((url) => {
        if (url.endsWith('/api/matches')) return mockJsonResponse({ matches: [sampleMatch] });
        if (url.includes('/balls')) return mockJsonResponse({ match_id: 'demo', latest_seq: 14, balls: sampleBalls });
        if (url.includes('/leaderboard')) return mockJsonResponse({ entries: sampleLeaderboard, updated_at: '2026-12-22T12:00:00Z' });
        if (url.includes('/commentary')) return mockJsonResponse({ items: [] });
        return mockJsonResponse({});
      })
    );
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  async function mountFeed(token = 'test-jwt-token') {
    const rendered = renderHook(() =>
      useMatchFeed({ matchId: 'demo', token, userId: 'u1' })
    );
    await waitFor(() => expect(rendered.result.current.loading).toBe(false));
    await waitFor(() => expect(MockWebSocket.instances.length).toBeGreaterThanOrEqual(1));
    const ws = MockWebSocket.instances[MockWebSocket.instances.length - 1];
    act(() => ws.open());
    return { ...rendered, ws };
  }

  it('11-12. updates scoreboard on ball event and ignores duplicate sequence numbers', async () => {
    const { result, ws } = await mountFeed();

    const ball15 = {
      ...sampleBalls[1],
      seq: 15,
      ball_in_over: 3,
      over_ball_label: '2.3',
      event_type: 'six',
      runs_batter: 6,
      runs_total: 6,
      description: 'Launched over long-on for SIX!',
      scoreboard_snapshot: {
        runs: 28,
        runs_batter: 26,
        wickets: 1,
        legal_balls: 15,
        overs_display: '2.3',
        run_rate: 11.2,
        extras: 2,
        current_over: 3,
      },
    };

    act(() => {
      ws.receive({ type: 'ball', match_id: 'demo', seq: 15, replayed: false, data: ball15 });
      ws.receive({ type: 'ball', match_id: 'demo', seq: 15, replayed: false, data: ball15 });
    });

    expect(result.current.match.scoreboard.runs).toBe(28);
    expect(result.current.match.scoreboard.overs_display).toBe('2.3');
    const matchingSeq15 = result.current.balls.filter((b) => b.seq === 15);
    expect(matchingSeq15).toHaveLength(1);
  });

  it('13. handles replay sequence (sync_start -> replayed ball -> replay_complete) and ping/pong', async () => {
    const { result, ws } = await mountFeed();

    act(() => {
      ws.receive({
        type: 'sync_start',
        match_id: 'demo',
        seq: 15,
        data: { latest_seq: 15, cycle: 1, innings: 1, scoreboard: sampleMatch.scoreboard },
      });
      ws.receive({
        type: 'ball',
        match_id: 'demo',
        seq: 15,
        replayed: true,
        data: {
          ...sampleBalls[1],
          seq: 15,
          over_ball_label: '2.3',
          scoreboard_snapshot: { ...sampleBalls[1].scoreboard_snapshot, runs: 25, overs_display: '2.3' },
        },
      });
      ws.receive({ type: 'replay_complete', match_id: 'demo', seq: 15, data: { last_seq: 15 } });
      ws.receive({ type: 'ping', match_id: 'demo', seq: null, data: {} });
    });

    expect(result.current.connectionStatus).toBe('live');
    expect(result.current.balls.some((b) => b.seq === 15)).toBe(true);
    expect(ws.url).not.toContain('token=');
    expect(ws.sent[0]).toEqual({ type: 'auth', token: 'test-jwt-token' });
    expect(ws.sent).toContainEqual({ type: 'pong' });
  });

  it('does not open WebSocket without token and sends no query-string token', async () => {
    const rendered = renderHook(() =>
      useMatchFeed({ matchId: 'demo', token: null, userId: null })
    );
    await waitFor(() => expect(rendered.result.current.loading).toBe(false));
    expect(MockWebSocket.instances).toHaveLength(0);
    expect(rendered.result.current.connectionStatus).toBe('auth_required');
  });

  it('14. reconnects with since equal to the last processed sequence', async () => {
    const { ws } = await mountFeed();

    vi.useFakeTimers();

    act(() => {
      ws.receive({
        type: 'ball',
        match_id: 'demo',
        seq: 19,
        replayed: false,
        data: {
          ...sampleBalls[1],
          seq: 19,
          over_ball_label: '3.1',
          scoreboard_snapshot: { ...sampleBalls[1].scoreboard_snapshot, runs: 31 },
        },
      });
      ws.close(1006, 'Network dropped');
    });

    expect(window.sessionStorage.getItem('krikbuzz_last_seq_demo')).toBe('19');

    act(() => {
      vi.advanceTimersByTime(2000);
    });

    expect(MockWebSocket.instances.length).toBe(2);
    expect(MockWebSocket.instances[1].url).toContain('matchId=demo');
    expect(MockWebSocket.instances[1].url).toContain('since=19');
  });

  it('15. handles match_cycle_reset while preserving monotonic sequence', async () => {
    const { result, ws } = await mountFeed();

    act(() => {
      ws.receive({
        type: 'match_cycle_reset',
        match_id: 'demo',
        seq: 120,
        data: {
          previous_cycle: 1,
          previous_innings: 1,
          new_cycle: 1,
          new_innings: 2,
          teams: {
            batting: { code: 'AUS', name: 'Australia' },
            bowling: { code: 'IND', name: 'India' },
          },
          scoreboard: { runs: 0, wickets: 0, legal_balls: 0, overs_display: '0.0', run_rate: 0, current_over: 1 },
          previous_innings_summary: {
            cycle: 1,
            innings: 1,
            batting_team: { code: 'IND', name: 'India' },
            bowling_team: { code: 'AUS', name: 'Australia' },
            runs: 150,
            wickets: 5,
            overs_display: '20.0',
            run_rate: 7.5,
            fours: 12,
            sixes: 5,
            reason: 'overs_completed',
            target_runs: 151,
          },
        },
      });
    });

    expect(result.current.match.innings).toBe(2);
    expect(result.current.match.teams.batting.code).toBe('AUS');
    expect(result.current.match.previous_innings.runs).toBe(150);
    expect(window.sessionStorage.getItem('krikbuzz_last_seq_demo')).toBe('120');
  });

  it('16. accepts chat_message events only for the matching matchId', async () => {
    const { result, ws } = await mountFeed();

    act(() => {
      ws.receive({
        type: 'chat_message',
        match_id: 'other-match',
        data: { id: 'm-other', match_id: 'other-match', user_id: 'u2', display_name: 'Other', text: 'Wrong room', created_at: '2026-12-22T12:00:05Z' },
      });
      ws.receive({
        type: 'chat_message',
        match_id: 'demo',
        data: { id: 'm-demo', match_id: 'demo', user_id: 'u2', display_name: 'Fan2', text: 'Great over!', created_at: '2026-12-22T12:00:06Z' },
      });
    });

    expect(result.current.chatMessages).toHaveLength(1);
    expect(result.current.chatMessages[0].text).toBe('Great over!');
  });

  it('17. commentary_update patches the matching delivery sequence', async () => {
    const { result, ws } = await mountFeed();

    act(() => {
      ws.receive({
        type: 'commentary_update',
        match_id: 'demo',
        seq: 14,
        data: {
          seq: 14,
          commentary: 'Crisp single nudged into the gap!',
          commentary_status: 'generated',
          commentary_source: 'gemini',
        },
      });
    });

    const ball14 = result.current.balls.find((b) => b.seq === 14);
    expect(ball14.commentary).toBe('Crisp single nudged into the gap!');
    expect(ball14.commentary_status).toBe('generated');
  });

  it('18. prediction_settled and leaderboard_update refresh state', async () => {
    const { result, ws } = await mountFeed();

    act(() => {
      result.current.recordSubmittedPrediction({
        id: 'p1',
        cycle: 1,
        innings: 1,
        over: 4,
        bucket: '6-10',
        status: 'pending',
        points: 0,
      });
      ws.receive({
        type: 'prediction_settled',
        match_id: 'demo',
        data: { cycle: 1, innings: 1, over: 4, actual_runs: 8, actual_bucket: '6-10', scored_count: 2 },
      });
      ws.receive({
        type: 'leaderboard_update',
        match_id: 'demo',
        data: {
          scope: 'cumulative_match',
          cycle: 1,
          entries: [{ ...sampleLeaderboard[0], total_points: 33 }],
        },
      });
    });

    expect(result.current.lastSettlement.actual_runs).toBe(8);
    expect(result.current.userPredictions[0].status).toBe('scored');
    expect(result.current.userPredictions[0].points).toBe(10);
    expect(result.current.leaderboard[0].total_points).toBe(33);
  });
});
