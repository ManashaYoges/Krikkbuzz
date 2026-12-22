export function getApiBaseUrl() {
  const raw = import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000';
  return raw.replace(/\/+$/, '');
}

export function getWsBaseUrl() {
  const configured = import.meta.env.VITE_WS_BASE_URL;
  if (configured) {
    return configured.replace(/\/+$/, '');
  }
  const apiBase = getApiBaseUrl();
  if (apiBase.startsWith('https://')) {
    return apiBase.replace(/^https:\/\//, 'wss://');
  }
  if (apiBase.startsWith('http://')) {
    return apiBase.replace(/^http:\/\//, 'ws://');
  }
  return 'ws://localhost:8000';
}

export function buildMatchWsUrl(matchId, since = 0, token = null) {
  const params = new URLSearchParams({
    matchId: String(matchId),
    since: String(Math.max(0, Number.isFinite(since) ? Math.floor(since) : 0)),
  });
  if (token) {
    params.set('token', token);
  }
  return `${getWsBaseUrl()}/ws?${params.toString()}`;
}

export class ApiError extends Error {
  constructor(message, { status = 0, code = 'NETWORK_ERROR', data = null, retryAfterSeconds = null } = {}) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.data = data;
    this.retryAfterSeconds = retryAfterSeconds;
  }
}

let tokenGetter = () => null;
let unauthorizedHandler = () => {};

export function configureApiAuth({ getToken, onUnauthorized }) {
  if (typeof getToken === 'function') {
    tokenGetter = getToken;
  }
  if (typeof onUnauthorized === 'function') {
    unauthorizedHandler = onUnauthorized;
  }
}

function parseRetryAfter(response, payload) {
  if (payload && typeof payload.retry_after_seconds === 'number' && payload.retry_after_seconds > 0) {
    return Math.ceil(payload.retry_after_seconds);
  }
  const headerVal = response.headers?.get?.('Retry-After');
  if (!headerVal) return null;
  const parsed = Number.parseFloat(headerVal);
  return Number.isFinite(parsed) && parsed > 0 ? Math.ceil(parsed) : null;
}

function extractErrorMessage(response, payload) {
  if (payload && typeof payload.detail === 'string' && payload.detail.trim()) {
    return payload.detail;
  }
  if (response.status === 401) {
    return 'Your session has expired. Please sign in again.';
  }
  if (response.status === 403) {
    return 'You do not have permission to perform this action.';
  }
  if (response.status === 404) {
    return 'The requested resource could not be found.';
  }
  if (response.status === 429) {
    return 'Too many requests. Please wait a moment and try again.';
  }
  if (response.status === 503) {
    return 'This service is temporarily unavailable. Please try again shortly.';
  }
  return 'Request failed. Please try again.';
}

export async function apiRequest(path, { method = 'GET', body, auth = true, signal } = {}) {
  const headers = {
    Accept: 'application/json',
  };

  if (body !== undefined) {
    headers['Content-Type'] = 'application/json';
  }

  if (auth) {
    const token = tokenGetter();
    if (token) {
      headers.Authorization = `Bearer ${token}`;
    }
  }

  let response;
  try {
    response = await fetch(`${getApiBaseUrl()}${path}`, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal,
    });
  } catch (err) {
    if (err && err.name === 'AbortError') {
      throw err;
    }
    throw new ApiError('Unable to reach the server. Check your connection and try again.', {
      status: 0,
      code: 'NETWORK_ERROR',
    });
  }

  let payload = null;
  const contentType = response.headers?.get?.('content-type') || '';
  if (contentType.includes('application/json')) {
    try {
      payload = await response.json();
    } catch {
      payload = null;
    }
  }

  if (!response.ok) {
    const retryAfterSeconds = parseRetryAfter(response, payload);
    const code = (payload && payload.code) || `HTTP_${response.status}`;
    const message = extractErrorMessage(response, payload);

    // Trigger automatic session cleanup only on authenticated requests returning 401.
    if (response.status === 401 && auth && tokenGetter()) {
      unauthorizedHandler();
    }

    throw new ApiError(message, {
      status: response.status,
      code,
      data: payload,
      retryAfterSeconds,
    });
  }

  return payload;
}
