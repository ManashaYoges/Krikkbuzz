import { useState } from 'react';
import { LogOut, Menu, Shield, User, X, Radio } from 'lucide-react';
import { useAuth } from '../../context/AuthContext';
import { Link, useRouter } from '../../context/RouterContext';
import { getDisplayName } from '../../utils/formatters';
import { InstallAppButton } from '../pwa/InstallAppButton';

export function Header() {
  const { user, isAuthenticated, isAdmin, logout } = useAuth();
  const { pathname, navigate } = useRouter();
  const [menuOpen, setMenuOpen] = useState(false);

  const handleLogout = () => {
    logout();
    setMenuOpen(false);
    navigate('/');
  };

  const navLinkClass = (active) =>
    `px-3 py-2 rounded-md text-sm font-medium transition-colors ${
      active ? 'bg-elevated text-accent' : 'text-slate-300 hover:text-white hover:bg-elevated/70'
    }`;

  return (
    <header className="sticky top-0 z-40 bg-canvas/95 backdrop-blur border-b border-borderline">
      <div className="max-w-7xl mx-auto px-4 sm:px-6 h-16 flex items-center justify-between gap-4">
        <Link to="/" className="flex items-center gap-2.5 shrink-0 group">
          <span className="h-9 w-9 rounded-md bg-accent/15 border border-accent/40 flex items-center justify-center text-accent">
            <Radio className="h-5 w-5" aria-hidden="true" />
          </span>
          <div className="leading-tight">
            <span className="block text-base sm:text-lg font-extrabold tracking-tight text-white">
              Krikbuzz <span className="text-accent">Live</span>
            </span>
            <span className="hidden sm:block text-[10px] font-semibold uppercase tracking-widest text-slate-400">
              Match Centre
            </span>
          </div>
        </Link>

        {/* Desktop navigation */}
        <nav aria-label="Primary" className="hidden md:flex items-center gap-1">
          <Link to="/" className={navLinkClass(pathname === '/')}>
            Matches
          </Link>
          <Link
            to="/matches/demo"
            className={navLinkClass(pathname.startsWith('/matches/'))}
          >
            Live Centre
          </Link>
        </nav>

        {/* Desktop auth area */}
        <div className="hidden md:flex items-center gap-3">
          <InstallAppButton />
          {isAuthenticated ? (
            <>
              <div className="flex items-center gap-2 px-3 py-1.5 rounded-md bg-surface border border-borderline">
                {isAdmin ? (
                  <Shield className="h-4 w-4 text-accent" aria-hidden="true" />
                ) : (
                  <User className="h-4 w-4 text-slate-400" aria-hidden="true" />
                )}
                <span className="text-sm font-medium text-slate-100 max-w-[140px] truncate">
                  {getDisplayName(user)}
                </span>
                {isAdmin ? (
                  <span className="text-[10px] font-bold uppercase px-1.5 py-0.5 rounded bg-accent/20 text-accent border border-accent/40">
                    Admin
                  </span>
                ) : null}
              </div>
              <button type="button" onClick={handleLogout} className="kb-btn-ghost">
                <LogOut className="h-4 w-4" aria-hidden="true" />
                Logout
              </button>
            </>
          ) : (
            <>
              <Link to="/login" className="kb-btn-ghost">
                Sign in
              </Link>
              <Link to="/register" className="kb-btn-primary">
                Create account
              </Link>
            </>
          )}
        </div>

        {/* Mobile menu button */}
        <button
          type="button"
          className="md:hidden inline-flex items-center justify-center min-h-[44px] min-w-[44px] rounded-md text-slate-200 hover:bg-elevated"
          onClick={() => setMenuOpen((prev) => !prev)}
          aria-expanded={menuOpen}
          aria-controls="mobile-nav-menu"
          aria-label={menuOpen ? 'Close navigation menu' : 'Open navigation menu'}
        >
          {menuOpen ? <X className="h-5 w-5" aria-hidden="true" /> : <Menu className="h-5 w-5" aria-hidden="true" />}
        </button>
      </div>

      {/* Mobile navigation drawer */}
      {menuOpen ? (
        <div
          id="mobile-nav-menu"
          className="md:hidden border-t border-borderline bg-surface px-4 py-3 space-y-2"
        >
          <nav aria-label="Mobile" className="flex flex-col gap-1">
            <Link to="/" onClick={() => setMenuOpen(false)} className={navLinkClass(pathname === '/')}>
              Matches
            </Link>
            <Link
              to="/matches/demo"
              onClick={() => setMenuOpen(false)}
              className={navLinkClass(pathname.startsWith('/matches/'))}
            >
              Live Centre
            </Link>
          </nav>

          <div className="pt-2 border-t border-borderline flex flex-col gap-2">
            <InstallAppButton className="w-full justify-center" />
            {isAuthenticated ? (
              <>
                <div className="flex items-center gap-2 px-3 py-2 text-sm text-slate-200">
                  {isAdmin ? (
                    <Shield className="h-4 w-4 text-accent" aria-hidden="true" />
                  ) : (
                    <User className="h-4 w-4 text-slate-400" aria-hidden="true" />
                  )}
                  <span className="font-medium truncate">{getDisplayName(user)}</span>
                  {isAdmin ? (
                    <span className="text-[10px] font-bold uppercase px-1.5 py-0.5 rounded bg-accent/20 text-accent">
                      Admin
                    </span>
                  ) : null}
                </div>
                <button type="button" onClick={handleLogout} className="kb-btn-secondary w-full">
                  <LogOut className="h-4 w-4" aria-hidden="true" />
                  Logout
                </button>
              </>
            ) : (
              <>
                <Link to="/login" onClick={() => setMenuOpen(false)} className="kb-btn-secondary w-full">
                  Sign in
                </Link>
                <Link to="/register" onClick={() => setMenuOpen(false)} className="kb-btn-primary w-full">
                  Create account
                </Link>
              </>
            )}
          </div>
        </div>
      ) : null}
    </header>
  );
}
