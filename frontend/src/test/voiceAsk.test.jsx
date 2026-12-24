import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AuthProvider } from '../context/AuthContext';
import { RouterProvider } from '../context/RouterContext';
import { AskMatchPanel } from '../components/ask/AskMatchPanel';
import { sampleFanUser, seedAuthSession } from './fixtures';

function mockJsonResponse(body, status = 200) {
  return Promise.resolve({
    ok: status >= 200 && status < 300,
    status,
    headers: new Headers({ 'content-type': 'application/json' }),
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

function installSpeechMocks() {
  const instances = [];
  class MockSpeechRecognition {
    constructor() {
      this.lang = '';
      this.interimResults = false;
      this.continuous = false;
      this.maxAlternatives = 1;
      this.onstart = null;
      this.onresult = null;
      this.onerror = null;
      this.onend = null;
      this.start = vi.fn(() => {
        if (this.onstart) this.onstart();
      });
      this.stop = vi.fn(() => {
        if (this.onend) this.onend();
      });
      this.abort = vi.fn();
      instances.push(this);
    }
  }

  const spokenUtterances = [];
  class MockUtterance {
    constructor(text) {
      this.text = text;
      this.lang = '';
      this.onstart = null;
      this.onend = null;
      this.onerror = null;
    }
  }
  const speak = vi.fn((utt) => {
    spokenUtterances.push(utt);
    if (utt.onstart) utt.onstart();
  });
  const cancel = vi.fn();

  window.SpeechRecognition = MockSpeechRecognition;
  window.SpeechSynthesisUtterance = MockUtterance;
  Object.defineProperty(window, 'speechSynthesis', {
    configurable: true,
    value: { speak, cancel },
  });

  return { instances, spokenUtterances, speak, cancel };
}

afterEach(() => {
  delete window.SpeechRecognition;
  delete window.webkitSpeechRecognition;
  delete window.SpeechSynthesisUtterance;
  delete window.speechSynthesis;
  vi.unstubAllGlobals();
});

const sampleAskResp = {
  match_id: 'demo',
  question: 'How many runs have been scored?',
  answer: 'India have scored 22 runs for 1 wicket in 2.2 overs.',
  supported: true,
  citations: [{ seq: 14, over_ball: '2.2', event_type: 'run' }],
  grounded_on_seq: 14,
  cycle: 1,
  innings: 1,
  model: 'gemini-3.5-flash-lite',
  fallback: false,
};

describe('B3 — Voice Ask the Match', () => {
  it('shows unsupported fallback message while typed Ask the Match continues working', async () => {
    seedAuthSession(sampleFanUser);
    const user = userEvent.setup();
    vi.stubGlobal('fetch', vi.fn(() => mockJsonResponse(sampleAskResp)));

    wrap(<AskMatchPanel matchId="demo" />);
    expect(screen.getByText(/voice input is not supported/i)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /ask with microphone/i })).not.toBeInTheDocument();

    await user.type(screen.getByLabelText(/ask a question/i), 'How many runs?');
    await user.click(screen.getByRole('button', { name: /submit question/i }));
    expect(await screen.findByText(/22 runs for 1 wicket/i)).toBeInTheDocument();
  });

  it('captures interim & final speech transcript, submits once, and speaks grounded answer', async () => {
    seedAuthSession(sampleFanUser);
    const user = userEvent.setup();
    const mocks = installSpeechMocks();
    const fetchMock = vi.fn(() => mockJsonResponse(sampleAskResp));
    vi.stubGlobal('fetch', fetchMock);

    wrap(<AskMatchPanel matchId="demo" />);
    await user.click(screen.getByRole('button', { name: /ask with microphone/i }));
    expect(mocks.instances).toHaveLength(1);
    const rec = mocks.instances[0];
    expect(rec.start).toHaveBeenCalledTimes(1);

    // Emit interim transcript.
    act(() => {
      rec.onresult({
        resultIndex: 0,
        results: [{ 0: { transcript: 'How many' }, isFinal: false }],
      });
    });
    expect(screen.getByText(/listening: "how many"/i)).toBeInTheDocument();

    // Emit final transcript + duplicate onend -> MUST submit only ONCE.
    act(() => {
      rec.onresult({
        resultIndex: 0,
        results: [{ 0: { transcript: 'How many runs have been scored?' }, isFinal: true }],
      });
      rec.onend();
    });

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    expect(fetchMock.mock.calls[0][0]).toContain('/api/matches/demo/ask');
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({
      question: 'How many runs have been scored?',
    });

    expect(await screen.findByText(/22 runs for 1 wicket/i)).toBeInTheDocument();
    expect(mocks.speak).toHaveBeenCalledTimes(1);
    expect(mocks.spokenUtterances[0].text).toBe(sampleAskResp.answer);
  });

  it('handles permission denied, mic errors, and stop recording cleanly', async () => {
    seedAuthSession(sampleFanUser);
    const user = userEvent.setup();
    const mocks = installSpeechMocks();

    wrap(<AskMatchPanel matchId="demo" />);

    // Permission denied
    await user.click(screen.getByRole('button', { name: /ask with microphone/i }));
    act(() => {
      mocks.instances[0].onerror({ error: 'not-allowed' });
    });
    expect(await screen.findByRole('alert')).toHaveTextContent(/microphone permission denied/i);

    // Audio capture unavailable
    await user.click(screen.getByRole('button', { name: /ask with microphone/i }));
    act(() => {
      mocks.instances[1].onerror({ error: 'audio-capture' });
    });
    expect(await screen.findByRole('alert')).toHaveTextContent(/no microphone was found/i);

    // Stop recording button
    await user.click(screen.getByRole('button', { name: /ask with microphone/i }));
    const stopBtn = screen.getByRole('button', { name: /stop voice recording/i });
    await user.click(stopBtn);
    expect(mocks.instances[2].stop).toHaveBeenCalledTimes(1);
  });

  it('supports disabling spoken answers, stopping speech, and canceling prior speech on new question', async () => {
    seedAuthSession(sampleFanUser);
    const user = userEvent.setup();
    const mocks = installSpeechMocks();
    const fetchMock = vi.fn(() => mockJsonResponse(sampleAskResp));
    vi.stubGlobal('fetch', fetchMock);

    wrap(<AskMatchPanel matchId="demo" />);

    // First question speaks automatically.
    await user.click(screen.getByRole('button', { name: 'How many runs have been scored?' }));
    expect(await screen.findByText(/22 runs for 1 wicket/i)).toBeInTheDocument();
    expect(mocks.speak).toHaveBeenCalledTimes(1);

    // Stop button cancels active speech.
    await user.click(screen.getByRole('button', { name: /stop speaking answer/i }));
    expect(mocks.cancel).toHaveBeenCalled();

    // Disable Voice On -> Voice Off, submit again -> MUST NOT speak automatically.
    await user.click(screen.getByRole('button', { name: /disable spoken answers/i }));
    expect(screen.getByText('Voice Off')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'How many wickets have fallen?' }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(mocks.speak).toHaveBeenCalledTimes(1);

    // Manual Speak button still works when clicked explicitly.
    await user.click(screen.getByRole('button', { name: /speak answer/i }));
    expect(mocks.speak).toHaveBeenCalledTimes(2);
  });

  it('does not speak API error messages on 503 failure', async () => {
    seedAuthSession(sampleFanUser);
    const user = userEvent.setup();
    const mocks = installSpeechMocks();
    vi.stubGlobal(
      'fetch',
      vi.fn(() => mockJsonResponse({ detail: 'Down', code: 'ASK_SERVICE_UNAVAILABLE' }, 503))
    );

    wrap(<AskMatchPanel matchId="demo" />);
    await user.click(screen.getByRole('button', { name: 'What is the current run rate?' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(/currently unavailable/i);
    expect(mocks.speak).not.toHaveBeenCalled();
  });

  it('resets state, cancels speech, and discards stale responses when matchId changes', async () => {
    seedAuthSession(sampleFanUser);
    const user = userEvent.setup();
    const mocks = installSpeechMocks();

    let resolveOld;
    const oldPromise = new Promise((resolve) => {
      resolveOld = resolve;
    });
    vi.stubGlobal('fetch', vi.fn(() => oldPromise));

    const { rerender } = wrap(<AskMatchPanel matchId="match-1" />);
    await user.click(screen.getByRole('button', { name: 'How many runs have been scored?' }));

    // Switch to match-2 while match-1's request is still in flight.
    rerender(
      <AuthProvider>
        <RouterProvider>
          <AskMatchPanel matchId="match-2" />
        </RouterProvider>
      </AuthProvider>
    );
    expect(mocks.cancel).toHaveBeenCalled();

    // Resolve stale match-1 response -> MUST NOT render or speak!
    await act(async () => {
      resolveOld(mockJsonResponse(sampleAskResp));
    });
    expect(screen.queryByText(/22 runs for 1 wicket/i)).not.toBeInTheDocument();
    expect(mocks.speak).not.toHaveBeenCalled();
  });
});
