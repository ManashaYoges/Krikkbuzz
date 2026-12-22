import '@testing-library/jest-dom';
import { afterEach, beforeEach, vi } from 'vitest';
import { cleanup } from '@testing-library/react';

function createMemoryStorage() {
  const store = new Map();
  return {
    get length() {
      return store.size;
    },
    key(index) {
      return Array.from(store.keys())[index] ?? null;
    },
    getItem(key) {
      const k = String(key);
      return store.has(k) ? store.get(k) : null;
    },
    setItem(key, value) {
      store.set(String(key), String(value));
    },
    removeItem(key) {
      store.delete(String(key));
    },
    clear() {
      store.clear();
    },
  };
}

function ensureStorage(name) {
  const existing = window[name];
  if (!existing || typeof existing.clear !== 'function' || typeof existing.getItem !== 'function') {
    const polyfill = createMemoryStorage();
    Object.defineProperty(window, name, { value: polyfill, configurable: true, writable: true });
    Object.defineProperty(globalThis, name, { value: polyfill, configurable: true, writable: true });
  }
}

beforeEach(() => {
  ensureStorage('localStorage');
  ensureStorage('sessionStorage');
  window.localStorage.clear();
  window.sessionStorage.clear();
  window.history.replaceState({}, '', '/');
  // jsdom does not implement scrollIntoView or scrollTo
  if (!Element.prototype.scrollIntoView) {
    Element.prototype.scrollIntoView = vi.fn();
  }
  window.scrollTo = vi.fn();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});
