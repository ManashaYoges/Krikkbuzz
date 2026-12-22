import { useEffect, useState } from 'react';
import { AlertCircle, UserPlus } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { Link, useRouter } from '../context/RouterContext';
import { Spinner } from '../components/layout/Spinner';

const NAME_PATTERN = /^[A-Za-z0-9_ ]+$/;

export function RegisterPage() {
  const { register, isAuthenticated } = useAuth();
  const { navigate } = useRouter();
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState(null);

  useEffect(() => {
    if (isAuthenticated) {
      navigate('/', { replace: true });
    }
  }, [isAuthenticated, navigate]);

  if (isAuthenticated) {
    return null;
  }

  const validate = () => {
    const cleanedName = name.trim();
    if (cleanedName.length < 3 || cleanedName.length > 30) {
      return 'Name must be between 3 and 30 characters.';
    }
    if (!NAME_PATTERN.test(cleanedName)) {
      return 'Name may only contain letters, numbers, spaces, and underscores.';
    }
    if (!email.trim() || !email.includes('@')) {
      return 'Please enter a valid email address.';
    }
    if (password.trim().length < 8) {
      return 'Password must be at least 8 characters long.';
    }
    return null;
  };

  const handleSubmit = async (event) => {
    event.preventDefault();
    setError(null);

    const validationError = validate();
    if (validationError) {
      setError(validationError);
      return;
    }

    setSubmitting(true);
    try {
      await register({
        name: name.trim(),
        email: email.trim(),
        password,
      });
      navigate('/', { replace: true });
    } catch (err) {
      setError(err?.message || 'Unable to create your account. Please try again.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="max-w-md mx-auto py-8 sm:py-12">
      <div className="kb-card p-6 sm:p-8 space-y-6">
        <div className="space-y-1.5 text-center">
          <div className="h-11 w-11 rounded-lg bg-accent/15 border border-accent/40 flex items-center justify-center text-accent mx-auto">
            <UserPlus className="h-5 w-5" aria-hidden="true" />
          </div>
          <h1 className="text-2xl font-extrabold text-white tracking-tight">Create account</h1>
          <p className="text-sm text-slate-400">
            Join Krikbuzz Live to predict overs, chat with fans, and ask AI match stats.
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
            <label htmlFor="register-name" className="kb-label">
              Name
            </label>
            <input
              id="register-name"
              name="name"
              type="text"
              autoComplete="name"
              required
              minLength={3}
              maxLength={30}
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="CricketFan07"
              className="kb-input"
            />
            <p className="mt-1 text-[11px] text-slate-500">
              3–30 characters: letters, numbers, spaces, or underscores.
            </p>
          </div>

          <div>
            <label htmlFor="register-email" className="kb-label">
              Email address
            </label>
            <input
              id="register-email"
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
            <label htmlFor="register-password" className="kb-label">
              Password
            </label>
            <input
              id="register-password"
              name="password"
              type="password"
              autoComplete="new-password"
              required
              minLength={8}
              maxLength={128}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="At least 8 characters"
              className="kb-input"
            />
          </div>

          <button type="submit" disabled={submitting} className="kb-btn-primary w-full">
            {submitting ? <Spinner size="sm" label="Creating account..." /> : 'Create account'}
          </button>
        </form>

        <p className="text-center text-sm text-slate-400">
          Already have an account?{' '}
          <Link to="/login" className="text-accent font-semibold hover:underline">
            Sign in
          </Link>
        </p>
      </div>
    </div>
  );
}
