import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import App from '../App';
import { sampleFanUser, seedAuthSession } from './fixtures';

function mockJsonResponse(body, status = 200) {
  return Promise.resolve({
    ok: status >= 200 && status < 300,
    status,
    headers: new Headers({ 'content-type': 'application/json' }),
    json: () => Promise.resolve(body),
  });
}

describe('Authentication flows', () => {
  it('1. submits registration payload with name, email, and password', async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn((url) => {
      if (url.endsWith('/api/auth/signup')) {
        return mockJsonResponse(
          {
            access_token: 'tok-signup',
            token: 'tok-signup',
            token_type: 'bearer',
            expires_in: 3600,
            user: sampleFanUser,
          },
          201
        );
      }
      if (url.endsWith('/api/matches')) {
        return mockJsonResponse({ matches: [] });
      }
      return mockJsonResponse({});
    });
    vi.stubGlobal('fetch', fetchMock);

    window.history.replaceState({}, '', '/register');
    render(<App />);

    await user.type(screen.getByLabelText(/^name$/i), 'CricketFan07');
    await user.type(screen.getByLabelText(/email address/i), 'fan@example.com');
    await user.type(screen.getByLabelText(/password/i), 'StrongPassword123!');
    await user.click(screen.getByRole('button', { name: /create account/i }));

    await waitFor(() => {
      const signupCall = fetchMock.mock.calls.find(([url]) => url.endsWith('/api/auth/signup'));
      expect(signupCall).toBeTruthy();
      expect(JSON.parse(signupCall[1].body)).toEqual({
        name: 'CricketFan07',
        email: 'fan@example.com',
        password: 'StrongPassword123!',
      });
    });

    await waitFor(() => expect(window.location.pathname).toBe('/'));
    expect(screen.getByText('CricketFan07')).toBeInTheDocument();
  });

  it('2. submits login payload with email and password', async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn((url) => {
      if (url.endsWith('/api/auth/login')) {
        return mockJsonResponse({
          access_token: 'tok-login',
          token: 'tok-login',
          token_type: 'bearer',
          expires_in: 3600,
          user: sampleFanUser,
        });
      }
      if (url.endsWith('/api/matches')) {
        return mockJsonResponse({ matches: [] });
      }
      return mockJsonResponse({});
    });
    vi.stubGlobal('fetch', fetchMock);

    window.history.replaceState({}, '', '/login');
    render(<App />);

    await user.type(screen.getByLabelText(/email address/i), 'fan@example.com');
    await user.type(screen.getByLabelText(/password/i), 'StrongPassword123!');
    await user.click(screen.getByRole('button', { name: /^sign in$/i }));

    await waitFor(() => {
      const loginCall = fetchMock.mock.calls.find(([url]) => url.endsWith('/api/auth/login'));
      expect(loginCall).toBeTruthy();
      expect(JSON.parse(loginCall[1].body)).toEqual({
        email: 'fan@example.com',
        password: 'StrongPassword123!',
      });
    });
  });

  it('3. shows an error message on invalid credentials', async () => {
    const user = userEvent.setup();
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        mockJsonResponse({ detail: 'Invalid email or password.', code: 'INVALID_CREDENTIALS' }, 401)
      )
    );

    window.history.replaceState({}, '', '/login');
    render(<App />);

    await user.type(screen.getByLabelText(/email address/i), 'wrong@example.com');
    await user.type(screen.getByLabelText(/password/i), 'badpass123');
    await user.click(screen.getByRole('button', { name: /^sign in$/i }));

    expect(await screen.findByRole('alert')).toHaveTextContent(/invalid email or password/i);
  });

  it('4. redirects unauthenticated users away from protected routes', async () => {
    vi.stubGlobal('fetch', vi.fn(() => mockJsonResponse({ matches: [] })));
    window.history.replaceState({}, '', '/profile');
    render(<App />);

    await waitFor(() => {
      expect(window.location.pathname).toBe('/login');
      expect(window.location.search).toContain('next=%2Fprofile');
    });
    expect(screen.getByRole('heading', { name: /sign in/i })).toBeInTheDocument();
  });

  it('5. clears stored session on logout', async () => {
    const user = userEvent.setup();
    seedAuthSession(sampleFanUser, 'session-tok');
    vi.stubGlobal('fetch', vi.fn(() => mockJsonResponse({ matches: [] })));

    window.history.replaceState({}, '', '/');
    render(<App />);

    expect(screen.getByText('CricketFan07')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /logout/i }));

    await waitFor(() => {
      expect(window.localStorage.getItem('krikbuzz_auth_session')).toBeNull();
    });
    expect(screen.getByRole('link', { name: /sign in/i })).toBeInTheDocument();
  });
});
