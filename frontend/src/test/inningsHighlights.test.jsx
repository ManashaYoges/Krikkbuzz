import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { InningsHighlightsCard } from '../components/scoreboard/InningsHighlightsCard';
import { sampleMatch } from './fixtures';

function mockJsonResponse(body, status = 200) {
  return Promise.resolve({
    ok: status >= 200 && status < 300,
    status,
    headers: new Headers({ 'content-type': 'application/json' }),
    json: () => Promise.resolve(body),
  });
}

const readySummary = {
  match_id: 'demo',
  cycle: 1,
  innings: 1,
  status: 'ready',
  innings_complete: false,
  batting_team: { code: 'IND', name: 'India' },
  bowling_team: { code: 'AUS', name: 'Australia' },
  highlights: [
    'India reached 22/1 in 2.2 overs at RR 9.43.',
    'R. Sharma top-scored with 14 runs off 8 balls.',
    'M. Starc bowled R. Sharma in over 2 (1.4).',
  ],
  stats: {
    runs: 22,
    wickets: 1,
    overs_display: '2.2',
    run_rate: 9.43,
    fours: 2,
    sixes: 1,
    extras: 1,
    deliveries_count: 14,
  },
  grounded_on_seq: 14,
  deliveries_count: 14,
  model: 'gemini-3.5-flash-lite',
  cached: false,
  message: null,
};

describe('InningsHighlightsCard (G2)', () => {
  it('shows loading state then renders exactly 3 highlights', async () => {
    let resolveFetch;
    const fetchPromise = new Promise((resolve) => {
      resolveFetch = resolve;
    });
    vi.stubGlobal('fetch', vi.fn(() => fetchPromise));

    render(<InningsHighlightsCard match={sampleMatch} />);
    expect(screen.getByRole('status')).toHaveTextContent(/loading innings 1 highlights/i);

    resolveFetch(mockJsonResponse(readySummary));

    expect(await screen.findByText(/india reached 22\/1/i)).toBeInTheDocument();
    const list = screen.getByRole('list', { name: /three innings highlights/i });
    expect(list.querySelectorAll('li')).toHaveLength(3);
    expect(screen.getByText(/in progress/i)).toBeInTheDocument();
    expect(screen.getByText(/seq #14/i)).toBeInTheDocument();
  });

  it('renders empty state cleanly', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        mockJsonResponse({
          ...readySummary,
          status: 'empty',
          highlights: [],
          stats: null,
          deliveries_count: 0,
          message: 'No deliveries recorded for this innings yet.',
        })
      )
    );

    render(<InningsHighlightsCard match={sampleMatch} />);
    expect(await screen.findByText(/no deliveries recorded/i)).toBeInTheDocument();
  });

  it('renders insufficient data state cleanly', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        mockJsonResponse({
          ...readySummary,
          status: 'insufficient_data',
          highlights: [],
          deliveries_count: 2,
          message: 'At least 3 persisted deliveries are required to generate 3 grounded innings highlights.',
        })
      )
    );

    render(<InningsHighlightsCard match={sampleMatch} />);
    expect(await screen.findByText(/not enough deliveries yet/i)).toBeInTheDocument();
    expect(screen.getByText(/at least 3 persisted deliveries/i)).toBeInTheDocument();
  });

  it('shows error state on 503 and recovers when clicking Retry', async () => {
    const user = userEvent.setup();
    const fetchMock = vi
      .fn()
      .mockImplementationOnce(() =>
        mockJsonResponse({ detail: 'Unavailable', code: 'INNINGS_SUMMARY_UNAVAILABLE' }, 503)
      )
      .mockImplementationOnce(() => mockJsonResponse(readySummary));
    vi.stubGlobal('fetch', fetchMock);

    render(<InningsHighlightsCard match={sampleMatch} />);
    expect(await screen.findByRole('alert')).toHaveTextContent(/temporarily unavailable/i);

    await user.click(screen.getByRole('button', { name: /retry/i }));
    expect(await screen.findByText(/india reached 22\/1/i)).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it('shows innings switcher in innings 2 and loads selected innings', async () => {
    const user = userEvent.setup();
    const inn2Match = { ...sampleMatch, cycle: 2, innings: 2 };
    const fetchMock = vi
      .fn()
      .mockImplementationOnce(() =>
        mockJsonResponse({ ...readySummary, cycle: 2, innings: 2, innings_complete: false })
      )
      .mockImplementationOnce(() =>
        mockJsonResponse({
          ...readySummary,
          cycle: 1,
          innings: 1,
          innings_complete: true,
          highlights: [
            'India finished on 22/1 in 2.2 overs.',
            'R. Sharma top-scored with 14 runs.',
            'M. Starc bowled R. Sharma in over 2.',
          ],
        })
      );
    vi.stubGlobal('fetch', fetchMock);

    render(<InningsHighlightsCard match={inn2Match} />);
    expect(await screen.findByText(/india reached 22\/1/i)).toBeInTheDocument();

    await user.click(screen.getByRole('tab', { name: /inn 1/i }));
    await waitFor(() => {
      expect(screen.getByText(/india finished on 22\/1/i)).toBeInTheDocument();
    });
    expect(screen.getByText(/completed/i)).toBeInTheDocument();
    expect(fetchMock.mock.calls[1][0]).toContain('innings=1');
  });
});
