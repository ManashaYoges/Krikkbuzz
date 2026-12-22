import { AuthProvider, useAuth } from './context/AuthContext';
import { RouterProvider, Link, useRouter } from './context/RouterContext';
import { AppShell } from './components/layout/AppShell';
import { ErrorBoundary } from './components/layout/ErrorBoundary';
import { ProtectedRoute } from './components/layout/ProtectedRoute';
import { MatchesDashboardPage } from './pages/MatchesDashboardPage';
import { LiveMatchPage } from './pages/LiveMatchPage';
import { LoginPage } from './pages/LoginPage';
import { RegisterPage } from './pages/RegisterPage';
import { getDisplayName } from './utils/formatters';

function ProfilePage() {
  const { user, logout } = useAuth();
  const { navigate } = useRouter();

  return (
    <div className="max-w-md mx-auto py-8">
      <div className="kb-card p-6 space-y-4">
        <h1 className="text-xl font-bold text-white">Your Profile</h1>
        <dl className="space-y-2 text-sm">
          <div>
            <dt className="text-xs uppercase tracking-wider text-slate-400">Name</dt>
            <dd className="text-slate-100 font-medium">{getDisplayName(user)}</dd>
          </div>
          <div>
            <dt className="text-xs uppercase tracking-wider text-slate-400">Email</dt>
            <dd className="text-slate-100">{user?.email}</dd>
          </div>
          <div>
            <dt className="text-xs uppercase tracking-wider text-slate-400">Role</dt>
            <dd className="text-accent font-semibold uppercase text-xs">{user?.role}</dd>
          </div>
        </dl>
        <div className="flex gap-2 pt-2">
          <Link to="/" className="kb-btn-secondary flex-1">
            Matches
          </Link>
          <button
            type="button"
            onClick={() => {
              logout();
              navigate('/');
            }}
            className="kb-btn-primary flex-1"
          >
            Logout
          </button>
        </div>
      </div>
    </div>
  );
}

function AppRoutes() {
  const { pathname } = useRouter();

  if (pathname === '/login') {
    return <LoginPage />;
  }
  if (pathname === '/register') {
    return <RegisterPage />;
  }
  if (pathname === '/profile') {
    return (
      <ProtectedRoute>
        <ProfilePage />
      </ProtectedRoute>
    );
  }
  const matchRoute = pathname.match(/^\/matches\/([^/]+)$/);
  if (matchRoute) {
    return <LiveMatchPage matchId={decodeURIComponent(matchRoute[1])} />;
  }
  if (pathname === '/') {
    return <MatchesDashboardPage />;
  }

  return (
    <div className="max-w-md mx-auto my-12 kb-card p-6 text-center space-y-3">
      <h1 className="text-xl font-bold text-white">Page not found</h1>
      <p className="text-sm text-slate-400">The requested route does not exist.</p>
      <Link to="/" className="kb-btn-primary">
        Go to Matches
      </Link>
    </div>
  );
}

export default function App() {
  return (
    <ErrorBoundary>
      <AuthProvider>
        <RouterProvider>
          <AppShell>
            <AppRoutes />
          </AppShell>
        </RouterProvider>
      </AuthProvider>
    </ErrorBoundary>
  );
}
