import { describe, expect, it, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import App from '../App';
import { MatchesDashboardPage } from '../pages/MatchesDashboardPage';
import { RouterProvider } from '../context/RouterContext';
import { ScoreboardCard } from '../components/scoreboard/ScoreboardCard';
import { RecentBallsStrip } from '../components/scoreboard/RecentBallsStrip';
import { BallFeed } from '../components/feed/BallFeed';
import { sampleBalls, sampleMatch, sampleMatchInnings2 } from './fixtures';

function mockJsonResponse(body, status = 200) {
  return Promise.resolve({
    ok: status >= 200 && status < 300,
    status,
    headers: new Headers({ 'content-type': 'application/json' }),
    json: () => Promise.resolve(body),
  });
}

describe('Match display components', () => {
  it('6. dashboard displays actual match data returned by the API', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => mockJsonResponse({ matches: [sampleMatch] }))
    );

    render(
      <RouterProvider>
        <MatchesDashboardPage />
      </RouterProvider>
    );

    expect(await screen.findByText('India vs Australia — Demo T20')).toBeInTheDocument();
    expect(screen.getByText('22/1')).toBeInTheDocument();
    expect(screen.getByText('(2.2 ov)')).toBeInTheDocument();
    expect(screen.getByText('9.43')).toBeInTheDocument();
    expect(screen.getByText('Live')).toBeInTheDocument();
  });

  it('7. scoreboard renders runs, wickets, overs, run rate, and active players', () => {
    render(<ScoreboardCard match={sampleMatch} connectionStatus="live" pollingActive={false} />);

    expect(screen.getByText('22/1')).toBeInTheDocument();
    expect(screen.getByText('(2.2 ov)')).toBeInTheDocument();
    expect(screen.getByText('9.43')).toBeInTheDocument();
    expect(screen.getByText('V. Kohli*')).toBeInTheDocument();
    expect(screen.getByText('M. Starc')).toBeInTheDocument();
  });

  it('8. recent deliveries strip renders deliveries in sequence order', () => {
    render(<RecentBallsStrip balls={sampleBalls} />);

    const list = screen.getByRole('list', { name: /sequence of recent deliveries/i });
    const items = within(list).getAllByRole('listitem');
    expect(items).toHaveLength(2);
    expect(items[0]).toHaveTextContent('2.1');
    expect(items[1]).toHaveTextContent('2.2');
  });

  it('9. ball feed shows generated commentary and pending indicator', () => {
    render(<BallFeed balls={[sampleBalls[1], sampleBalls[0]]} />);

    expect(screen.getByText('Good length delivery, respectfully defended.')).toBeInTheDocument();
    expect(screen.getByText(/ai commentary generating/i)).toBeInTheDocument();
  });

  it('10. displays previous innings summary and target during innings 2', () => {
    render(<ScoreboardCard match={sampleMatchInnings2} connectionStatus="live" pollingActive={false} />);

    const prev = screen.getByLabelText(/previous innings summary/i);
    expect(prev).toHaveTextContent('Innings 1 Summary');
    expect(prev).toHaveTextContent('168/6 (20.0 ov)');
    expect(screen.getByText(/target 169/i)).toBeInTheDocument();
  });

  it('32-33. renders full App without runtime errors and prevents horizontal overflow', async () => {
    vi.stubGlobal('fetch', vi.fn(() => mockJsonResponse({ matches: [sampleMatch] })));
    window.history.replaceState({}, '', '/');
    const { container } = render(<App />);
    expect(await screen.findByText('India vs Australia — Demo T20')).toBeInTheDocument();
    expect(container.firstChild.className).toContain('overflow-x-hidden');
  });
});
