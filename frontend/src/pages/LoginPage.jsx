import { useEffect, useState } from 'react';
import { AlertCircle, LogIn } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { Link, useRouter } from '../context/RouterContext';
import { Spinner } from '../components/layout/Spinner';

function getSafeNextPath(search) {
  const params = new URLSearchParams(search || '');
  const next = params.get('next');
  if (!next || !next.startsWith('/') || next.startsWith('//')) {
    return '/';
  }
  return next;
}

export function LoginPage() {
  const { login, isAuthenticated } = useAuth();
  const { navigate, search } = useRouter();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState(null);

  const nextPath = getSafeNextPath(search);

  useEffect(() => {
    if (isAuthenticated) {
      navigate(nextPath, { replace: true });
    }
  }, [isAuthenticated, nextPath, navigate]);

  if (isAuthenticated) {
    return null;
  }

  const handleSubmit = async (event) => {
    event.preventDefault();
    setError(null);

    if (!email.trim() || !password) {
      setError('Please enter both your email address and password.');
      return;
    }

    setSubmitting(true);
    try {
      await login({ email: email.trim(), password });
      navigate(nextPath, { replace: true });
    } catch (err) {
      setError(err?.message || 'Invalid email or password.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="max-w-md mx-auto py-8 sm:py-12">
      <div className="kb-card p-6 sm:p-8 space-y-6">
        <div className="space-y-1.5 text-center">
          <div className="h-11 w-11 rounded-lg bg-accent/15 border border-accent/40 flex items-center justify-center text-accent mx-auto">
            <LogIn className="h-5 w-5" aria-hidden="true" />
          </div>
          <h1 className="text-2xl font-extrabold text-white tracking-tight">Sign in</h1>
          <p className="text-sm text-slate-400">
            Access live predictions, moderated fan chat, and Ask the Match.
          </p>
        </div>

        {error ? (
          <div
            role="alert"
            className="flex items-start gap-2.5 rounded-md bg-red-950/60 border border-red-500/40 px-3.5 py-2.5 text-sm text-red-200"
          >
            <AlertCircle className="h-4 w-4 text-red-400 shrink-0 mt-0.5" aria-hidden="true" />
            <span>{error}</span>
          </div>
        ) : null}

        <form onSubmit={handleSubmit} noValidate className="space-y-4">
          <div>
            <label htmlFor="login-email" className="kb-label">
              Email address
            </label>
            <input
              id="login-email"
              name="email"
              type="email"
              autoComplete="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="fan@example.com"
              className="kb-input"
            />
          </div>

          <div>
            <label htmlFor="login-password" className="kb-label">
              Password
            </label>
            <input
              id="login-password"
              name="password"
              type="password"
              autoComplete="current-password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="Enter your password"
              className="kb-input"
            />
          </div>

          <button type="submit" disabled={submitting} className="kb-btn-primary w-full">
            {submitting ? <Spinner size="sm" label="Signing in..." /> : 'Sign in'}
          </button>
        </form>

        <p className="text-center text-sm text-slate-400">
          New to Krikbuzz Live?{' '}
          <Link to="/register" className="text-accent font-semibold hover:underline">
            Create an account
          </Link>
        </p>
      </div>
    </div>
  );
}
