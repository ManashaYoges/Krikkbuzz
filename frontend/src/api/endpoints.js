import { apiRequest } from './client';

export function getHealth() {
  return apiRequest('/api/health', { auth: false });
}

export function signupUser({ name, email, password }) {
  return apiRequest('/api/auth/signup', {
    method: 'POST',
    auth: false,
    body: { name, email, password },
  });
}

export function loginUser({ email, password }) {
  return apiRequest('/api/auth/login', {
    method: 'POST',
    auth: false,
    body: { email, password },
  });
}

export function listMatches(options = {}) {
  return apiRequest('/api/matches', { auth: false, signal: options.signal });
}

export function getMatchBalls(matchId, { since = 0, limit = 200, signal } = {}) {
  const params = new URLSearchParams({
    since: String(Math.max(0, since)),
    limit: String(limit),
  });
  return apiRequest(`/api/matches/${encodeURIComponent(matchId)}/balls?${params.toString()}`, {
    auth: false,
    signal,
  });
}

export function getCommentaryHistory(matchId, { limit = 50, cycle, innings, signal } = {}) {
  const params = new URLSearchParams({ limit: String(limit) });
  if (cycle !== undefined && cycle !== null) params.set('cycle', String(cycle));
  if (innings !== undefined && innings !== null) params.set('innings', String(innings));
  return apiRequest(`/api/matches/${encodeURIComponent(matchId)}/commentary?${params.toString()}`, {
    auth: false,
    signal,
  });
}

export function getLeaderboard(matchId, { limit = 20, signal } = {}) {
  const params = new URLSearchParams({ limit: String(limit) });
  return apiRequest(`/api/matches/${encodeURIComponent(matchId)}/leaderboard?${params.toString()}`, {
    auth: false,
    signal,
  });
}

export function submitPrediction(matchId, { innings, over, bucket }) {
  return apiRequest(`/api/matches/${encodeURIComponent(matchId)}/predictions`, {
    method: 'POST',
    auth: true,
    body: { innings, over, bucket },
  });
}

export function sendChatMessage(matchId, { text }) {
  return apiRequest(`/api/matches/${encodeURIComponent(matchId)}/chat`, {
    method: 'POST',
    auth: true,
    body: { text },
  });
}

export function askMatch(matchId, { question }) {
  return apiRequest(`/api/matches/${encodeURIComponent(matchId)}/ask`, {
    method: 'POST',
    auth: true,
    body: { question },
  });
}

export function getInningsSummary(matchId, { innings, cycle, signal } = {}) {
  const params = new URLSearchParams();
  if (innings !== undefined && innings !== null) params.set('innings', String(innings));
  if (cycle !== undefined && cycle !== null) params.set('cycle', String(cycle));
  const query = params.toString();
  return apiRequest(
    `/api/matches/${encodeURIComponent(matchId)}/innings-summary${query ? `?${query}` : ''}`,
    { auth: false, signal }
  );
}

export function simulateDelivery(matchId, payload = {}) {
  return apiRequest(`/api/matches/${encodeURIComponent(matchId)}/simulate`, {
    method: 'POST',
    auth: true,
    body: payload,
  });
}

export function getPushConfig({ signal } = {}) {
  return apiRequest('/api/push/config', { auth: false, signal });
}

export function registerPushSubscription({ endpoint, keys, matchId = null }) {
  return apiRequest('/api/push/subscriptions', {
    method: 'POST',
    auth: true,
    body: { endpoint, keys, match_id: matchId },
  });
}

export function removePushSubscription({ endpoint }) {
  return apiRequest('/api/push/subscriptions', {
    method: 'DELETE',
    auth: true,
    body: { endpoint },
  });
}
