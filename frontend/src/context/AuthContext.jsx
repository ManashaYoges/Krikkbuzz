import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { configureApiAuth } from '../api/client';
import { loginUser, signupUser } from '../api/endpoints';
import { safeJsonParse } from '../utils/formatters';

const AUTH_STORAGE_KEY = 'krikbuzz_auth_session';

const AuthContext = createContext(null);

function sanitizeUser(user) {
  if (!user || typeof user !== 'object') return null;
  return {
    id: String(user.id || ''),
    email: String(user.email || ''),
    username: String(user.username || user.name || ''),
    name: String(user.name || user.username || ''),
    role: user.role === 'admin' ? 'admin' : 'fan',
  };
}

function loadStoredSession() {
  try {
    const raw = window.localStorage.getItem(AUTH_STORAGE_KEY);
    const parsed = safeJsonParse(raw, null);
    if (!parsed || typeof parsed.token !== 'string' || !parsed.token || !parsed.user) {
      return null;
    }
    if (typeof parsed.expiresAt !== 'number' || parsed.expiresAt <= Date.now()) {
      window.localStorage.removeItem(AUTH_STORAGE_KEY);
      return null;
    }
    return {
      token: parsed.token,
      user: sanitizeUser(parsed.user),
      expiresAt: parsed.expiresAt,
    };
  } catch {
    return null;
  }
}

function saveSession(session) {
  try {
    if (!session) {
      window.localStorage.removeItem(AUTH_STORAGE_KEY);
    } else {
      window.localStorage.setItem(AUTH_STORAGE_KEY, JSON.stringify(session));
    }
  } catch {
    // Ignore storage quota or private browsing write failures.
  }
}

export function AuthProvider({ children }) {
  const [session, setSession] = useState(() => loadStoredSession());
  const [authNotice, setAuthNotice] = useState(null);
  const tokenRef = useRef(session?.token || null);

  useEffect(() => {
    tokenRef.current = session?.token || null;
  }, [session]);

  const clearSession = useCallback((notice = null) => {
    tokenRef.current = null;
    setSession(null);
    saveSession(null);
    // Remove user-specific prediction caches on logout or expiry so account switches never leak data.
    try {
      const keysToRemove = [];
      for (let i = 0; i < window.sessionStorage.length; i += 1) {
        const key = window.sessionStorage.key(i);
        if (key && key.startsWith('krikbuzz_predictions_')) {
          keysToRemove.push(key);
        }
      }
      for (const key of keysToRemove) {
        window.sessionStorage.removeItem(key);
      }
    } catch {
      // Ignore storage failures.
    }
    if (notice) {
      setAuthNotice(notice);
    }
  }, []);

  // Configure centralized API client auth headers and 401 expiry handling.
  useEffect(() => {
    configureApiAuth({
      getToken: () => tokenRef.current,
      onUnauthorized: () => {
        clearSession('Your session expired. Please sign in again.');
      },
    });
  }, [clearSession]);

  // Automatically clear session when token expiration timestamp arrives.
  useEffect(() => {
    if (!session?.expiresAt) return undefined;
    const remainingMs = session.expiresAt - Date.now();
    if (remainingMs <= 0) {
      clearSession('Your session expired. Please sign in again.');
      return undefined;
    }
    const timerId = window.setTimeout(() => {
      clearSession('Your session expired. Please sign in again.');
    }, Math.min(remainingMs, 2147483647));
    return () => window.clearTimeout(timerId);
  }, [session?.expiresAt, clearSession]);

  const applyAuthResponse = useCallback((payload) => {
    const token = payload?.access_token || payload?.token;
    const user = sanitizeUser(payload?.user);
    if (!token || !user) {
      throw new Error('Authentication response was incomplete.');
    }
    const expiresInSec = typeof payload.expires_in === 'number' && payload.expires_in > 0 ? payload.expires_in : 86400;
    const nextSession = {
      token,
      user,
      expiresAt: Date.now() + expiresInSec * 1000,
    };
    tokenRef.current = token;
    setSession(nextSession);
    saveSession(nextSession);
    setAuthNotice(null);
    return user;
  }, []);

  const login = useCallback(
    async ({ email, password }) => {
      const response = await loginUser({ email: email.trim(), password });
      return applyAuthResponse(response);
    },
    [applyAuthResponse]
  );

  const register = useCallback(
    async ({ name, email, password }) => {
      const response = await signupUser({ name: name.trim(), email: email.trim(), password });
      return applyAuthResponse(response);
    },
    [applyAuthResponse]
  );

  const logout = useCallback(() => {
    clearSession(null);
  }, [clearSession]);

  const clearAuthNotice = useCallback(() => {
    setAuthNotice(null);
  }, []);

  const value = useMemo(
    () => ({
      token: session?.token || null,
      user: session?.user || null,
      isAuthenticated: Boolean(session?.token && session?.user),
      isAdmin: session?.user?.role === 'admin',
      authNotice,
      clearAuthNotice,
      login,
      register,
      logout,
    }),
    [session, authNotice, clearAuthNotice, login, register, logout]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error('useAuth must be used inside an AuthProvider.');
  }
  return ctx;
}
