import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AuthProvider } from '../context/AuthContext';
import { RouterProvider } from '../context/RouterContext';
import { PredictionPanel } from '../components/predictions/PredictionPanel';
import { LeaderboardPanel } from '../components/predictions/LeaderboardPanel';
import { ChatPanel } from '../components/chat/ChatPanel';
import { AskMatchPanel } from '../components/ask/AskMatchPanel';
import { AdminSimulatePanel } from '../components/admin/AdminSimulatePanel';
import {
  sampleAdminUser,
  sampleFanUser,
  sampleLeaderboard,
  sampleMatch,
  seedAuthSession,
} from './fixtures';

function mockJsonResponse(body, status = 200, extraHeaders = {}) {
  return Promise.resolve({
    ok: status >= 200 && status < 300,
    status,
    headers: new Headers({ 'content-type': 'application/json', ...extraHeaders }),
    json: () => Promise.resolve(body),
  });
}

function wrap(ui) {
  return render(
    <AuthProvider>
      <RouterProvider>{ui}</RouterProvider>
    </AuthProvider>
  );
}

describe('Predictions, Leaderboard, Chat, Ask AI, and Admin controls', () => {
  it('19. submits a valid prediction and calls onPredictionSubmitted', async () => {
    seedAuthSession(sampleFanUser);
    const user = userEvent.setup();
    const onSubmitted = vi.fn();
    const fetchMock = vi.fn(() =>
      mockJsonResponse(
        {
          prediction: {
            id: 'pred-1',
            match_id: 'demo',
            cycle: 1,
            innings: 1,
            over: 4,
            user_id: 'u1',
            display_name: 'CricketFan07',
            bucket: '11+',
            status: 'pending',
            points: 0,
          },
        },
        201
      )
    );
    vi.stubGlobal('fetch', fetchMock);

    wrap(<PredictionPanel match={sampleMatch} onPredictionSubmitted={onSubmitted} />);

    await user.click(screen.getByText('11+ runs'));
    await user.click(screen.getByRole('button', { name: /lock prediction for over 4/i }));

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledTimes(1);
      expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({
        innings: 1,
        over: 4,
        bucket: '11+',
      });
      expect(onSubmitted).toHaveBeenCalledTimes(1);
    });
    expect(await screen.findByText(/prediction locked in/i)).toBeInTheDocument();
  });

  it('20. displays locked over notice when current over has started', () => {
    seedAuthSession(sampleFanUser);
    wrap(<PredictionPanel match={sampleMatch} />);
    expect(screen.getByText(/over 3 is locked/i)).toBeInTheDocument();
    expect(screen.getByText(/earliest open over is over 4/i)).toBeInTheDocument();
  });

  it('21. displays useful feedback for duplicate prediction (409)', async () => {
    seedAuthSession(sampleFanUser);
    const user = userEvent.setup();
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        mockJsonResponse({ detail: 'Duplicate prediction.', code: 'PREDICTION_DUPLICATE' }, 409)
      )
    );

    wrap(<PredictionPanel match={sampleMatch} />);
    await user.click(screen.getByRole('button', { name: /lock prediction for over 4/i }));
    expect(await screen.findByRole('alert')).toHaveTextContent(/already submitted a prediction/i);
  });

  it('22. renders leaderboard entries with backend rankings and stats', () => {
    wrap(<LeaderboardPanel entries={sampleLeaderboard} currentUserId="u1" />);
    expect(screen.getByText('CricketFan07')).toBeInTheDocument();
    expect(screen.getByText('YorkerKing')).toBeInTheDocument();
    expect(screen.getByText('23')).toBeInTheDocument();
    expect(screen.getByText('You')).toBeInTheDocument();
  });

  it('23-24. sends accepted chat message and reconciles via callback without duplicates', async () => {
    seedAuthSession(sampleFanUser);
    const user = userEvent.setup();
    const accepted = {
      id: 'chat-1',
      match_id: 'demo',
      user_id: 'u1',
      display_name: 'CricketFan07',
      text: 'Brilliant shot!',
      created_at: '2026-12-22T12:00:00Z',
    };
    const onAccepted = vi.fn();
    vi.stubGlobal('fetch', vi.fn(() => mockJsonResponse({ message: accepted }, 201)));

    wrap(<ChatPanel matchId="demo" messages={[accepted]} onMessageAccepted={onAccepted} />);

    await user.type(screen.getByLabelText(/^chat message$/i), 'Brilliant shot!');
    await user.click(screen.getByRole('button', { name: /send chat message/i }));

    await waitFor(() => expect(onAccepted).toHaveBeenCalledWith(accepted));
    // Message rendered once even if present in state already.
    expect(screen.getAllByText('Brilliant shot!')).toHaveLength(1);
  });

  it('25. shows moderation rejection feedback on 422 without claiming message sent', async () => {
    seedAuthSession(sampleFanUser);
    const user = userEvent.setup();
    const onAccepted = vi.fn();
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        mockJsonResponse(
          { detail: 'Message blocked.', code: 'CHAT_MODERATION_BLOCKED', reason: 'abusive_content' },
          422
        )
      )
    );

    wrap(<ChatPanel matchId="demo" messages={[]} onMessageAccepted={onAccepted} />);
    await user.type(screen.getByLabelText(/^chat message$/i), 'bad message');
    await user.click(screen.getByRole('button', { name: /send chat message/i }));

    expect(await screen.findByRole('alert')).toHaveTextContent(/rejected by moderation/i);
    expect(onAccepted).not.toHaveBeenCalled();
  });

  it('26. shows rate limit retry countdown on 429', async () => {
    seedAuthSession(sampleFanUser);
    const user = userEvent.setup();
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        mockJsonResponse(
          { detail: 'Rate limit exceeded.', code: 'CHAT_RATE_LIMITED', retry_after_seconds: 4 },
          429,
          { 'Retry-After': '4' }
        )
      )
    );

    wrap(<ChatPanel matchId="demo" messages={[]} />);
    await user.type(screen.getByLabelText(/^chat message$/i), 'fast message');
    await user.click(screen.getByRole('button', { name: /send chat message/i }));

    expect(await screen.findByRole('alert')).toHaveTextContent(/retry in 4s/i);
  });

  it('27. shows service unavailable feedback on 503', async () => {
    seedAuthSession(sampleFanUser);
    const user = userEvent.setup();
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        mockJsonResponse(
          { detail: 'Unavailable.', code: 'CHAT_MODERATION_UNAVAILABLE' },
          503
        )
      )
    );

    wrap(<ChatPanel matchId="demo" messages={[]} />);
    await user.type(screen.getByLabelText(/^chat message$/i), 'hello world');
    await user.click(screen.getByRole('button', { name: /send chat message/i }));

    expect(await screen.findByRole('alert')).toHaveTextContent(/temporarily unavailable/i);
  });

  it('28-29. submits valid Ask the Match question and displays answer + citations', async () => {
    seedAuthSession(sampleFanUser);
    const user = userEvent.setup();
    const fetchMock = vi.fn(() =>
      mockJsonResponse({
        match_id: 'demo',
        question: 'How many runs have been scored?',
        answer: 'India have scored 22 runs for 1 wicket in 2.2 overs.',
        supported: true,
        citations: [{ seq: 14, over_ball: '2.2', event_type: 'run' }],
        grounded_on_seq: 14,
        cycle: 1,
        innings: 1,
        model: 'gemini-2.5-flash',
        fallback: false,
      })
    );
    vi.stubGlobal('fetch', fetchMock);

    wrap(<AskMatchPanel matchId="demo" />);
    await user.click(screen.getByRole('button', { name: 'How many runs have been scored?' }));

    expect(await screen.findByText(/india have scored 22 runs/i)).toBeInTheDocument();
    expect(screen.getByText('#14')).toBeInTheDocument();
    expect(screen.getByText('Grounded Answer')).toBeInTheDocument();
  });

  it('30. handles unsupported Ask the Match responses clearly', async () => {
    seedAuthSession(sampleFanUser);
    const user = userEvent.setup();
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        mockJsonResponse({
          match_id: 'demo',
          question: 'Will it rain tomorrow?',
          answer: 'That information is not available in the match records.',
          supported: false,
          citations: [],
          grounded_on_seq: 14,
          cycle: 1,
          innings: 1,
          model: 'gemini-2.5-flash',
          fallback: false,
        })
      )
    );

    wrap(<AskMatchPanel matchId="demo" />);
    await user.type(screen.getByLabelText(/ask a question/i), 'Will it rain tomorrow?');
    await user.click(screen.getByRole('button', { name: /submit question/i }));

    expect(await screen.findByText('Information Unavailable')).toBeInTheDocument();
  });

  it('31. handles Gemini unavailable (503) in Ask the Match', async () => {
    seedAuthSession(sampleFanUser);
    const user = userEvent.setup();
    vi.stubGlobal(
      'fetch',
      vi.fn(() => mockJsonResponse({ detail: 'AI down.', code: 'ASK_SERVICE_UNAVAILABLE' }, 503))
    );

    wrap(<AskMatchPanel matchId="demo" />);
    await user.type(screen.getByLabelText(/ask a question/i), 'What is the run rate?');
    await user.click(screen.getByRole('button', { name: /submit question/i }));

    expect(await screen.findByRole('alert')).toHaveTextContent(/currently unavailable/i);
  });

  it('hides admin simulate panel from fans and enables it for admins', async () => {
    seedAuthSession(sampleFanUser);
    const { unmount } = wrap(<AdminSimulatePanel matchId="demo" />);
    expect(screen.queryByText(/admin simulator control/i)).not.toBeInTheDocument();
    unmount();

    seedAuthSession(sampleAdminUser);
    const user = userEvent.setup();
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        mockJsonResponse(
          {
            match_id: 'demo',
            ball: { seq: 15, over_ball_label: '2.3', event_type: 'six' },
            cycle_reset: false,
          },
          201
        )
      )
    );
    wrap(<AdminSimulatePanel matchId="demo" />);
    expect(screen.getByText(/admin simulator control/i)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /trigger delivery/i }));
    expect(await screen.findByText(/injected #15/i)).toBeInTheDocument();
  });
});
