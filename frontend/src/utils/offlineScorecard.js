import { safeJsonParse } from './formatters';

const SCORECARDS_STORAGE_KEY = 'krikbuzz_public_scorecards_v1';
const MATCHES_LIST_STORAGE_KEY = 'krikbuzz_public_matches_v1';

// Explicitly allowlist ONLY public match scorecard fields (never tokens, chat, predictions, or user data).
function pickPublicScorecard(match) {
  if (!match || typeof match !== 'object' || !match.id) {
    return null;
  }
  return {
    id: match.id,
    title: match.title || '',
    format: match.format || 'T20',
    status: match.status || 'live',
    venue: match.venue || '',
    max_overs: match.max_overs ?? 20,
    teams: match.teams || null,
    cycle: match.cycle ?? 1,
    innings: match.innings ?? 1,
    last_seq: match.last_seq ?? 0,
    scoreboard: match.scoreboard || null,
    previous_innings: match.previous_innings || null,
    is_demo: Boolean(match.is_demo),
    updated_at: match.updated_at || null,
  };
}

export function saveScorecardSnapshot(match) {
  const sanitized = pickPublicScorecard(match);
  if (!sanitized) return;
  try {
    const existingRaw = window.localStorage.getItem(SCORECARDS_STORAGE_KEY);
    const store = safeJsonParse(existingRaw, {});
    const nextStore = store && typeof store === 'object' ? store : {};
    nextStore[sanitized.id] = {
      match: sanitized,
      cachedAt: new Date().toISOString(),
    };
    window.localStorage.setItem(SCORECARDS_STORAGE_KEY, JSON.stringify(nextStore));
  } catch {
    // Ignore storage quota or private browsing errors.
  }
}

export function loadScorecardSnapshot(matchId) {
  if (!matchId) return null;
  try {
    const store = safeJsonParse(window.localStorage.getItem(SCORECARDS_STORAGE_KEY), null);
    const entry = store && typeof store === 'object' ? store[matchId] : null;
    if (!entry || !entry.match) return null;
    return {
      match: pickPublicScorecard(entry.match),
      cachedAt: entry.cachedAt || null,
    };
  } catch {
    return null;
  }
}

export function saveMatchesSnapshot(matches) {
  if (!Array.isArray(matches)) return;
  const sanitizedList = matches.map(pickPublicScorecard).filter(Boolean);
  try {
    window.localStorage.setItem(
      MATCHES_LIST_STORAGE_KEY,
      JSON.stringify({
        matches: sanitizedList,
        cachedAt: new Date().toISOString(),
      })
    );
    for (const item of sanitizedList) {
      saveScorecardSnapshot(item);
    }
  } catch {
    // Ignore storage errors.
  }
}

export function loadMatchesSnapshot() {
  try {
    const parsed = safeJsonParse(window.localStorage.getItem(MATCHES_LIST_STORAGE_KEY), null);
    if (!parsed || !Array.isArray(parsed.matches) || parsed.matches.length === 0) {
      return null;
    }
    return {
      matches: parsed.matches.map(pickPublicScorecard).filter(Boolean),
      cachedAt: parsed.cachedAt || null,
    };
  } catch {
    return null;
  }
}

export function clearOfflineScorecardCache() {
  try {
    window.localStorage.removeItem(SCORECARDS_STORAGE_KEY);
    window.localStorage.removeItem(MATCHES_LIST_STORAGE_KEY);
  } catch {
    // Ignore storage errors.
  }
}
