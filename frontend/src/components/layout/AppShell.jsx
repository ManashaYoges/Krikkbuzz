import { Header } from './Header';
import { useAuth } from '../../context/AuthContext';
import { X } from 'lucide-react';

export function AppShell({ children }) {
  const { authNotice, clearAuthNotice } = useAuth();

  return (
    <div className="min-h-screen flex flex-col bg-canvas text-slate-100 overflow-x-hidden">
      <a href="#main-content" className="skip-link">
        Skip to main content
      </a>
      <Header />
      {authNotice ? (
        <div
          role="status"
          aria-live="polite"
          className="bg-amber-950/70 border-b border-amber-500/40 px-4 py-2.5 text-sm text-amber-100"
        >
          <div className="max-w-7xl mx-auto flex items-center justify-between gap-3">
            <span>{authNotice}</span>
            <button
              type="button"
              onClick={clearAuthNotice}
              aria-label="Dismiss notification"
              className="p-1 rounded hover:bg-amber-900/50 text-amber-200"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>
        </div>
      ) : null}
      <main id="main-content" className="flex-1 w-full max-w-7xl mx-auto px-4 sm:px-6 py-5 sm:py-6">
        {children}
      </main>
      <footer className="border-t border-borderline py-4 px-4 sm:px-6 text-center text-xs text-slate-500">
        Krikbuzz Live — Real-time cricket broadcasting, predictions, moderated fan chat & grounded AI commentary.
      </footer>
    </div>
  );
}
