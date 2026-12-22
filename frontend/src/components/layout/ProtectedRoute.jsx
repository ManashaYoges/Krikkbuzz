import { useEffect } from 'react';
import { useAuth } from '../../context/AuthContext';
import { useRouter } from '../../context/RouterContext';

export function ProtectedRoute({ children, requireAdmin = false }) {
  const { isAuthenticated, isAdmin } = useAuth();
  const { navigate, fullPath } = useRouter();

  useEffect(() => {
    if (!isAuthenticated) {
      const next = encodeURIComponent(fullPath || '/');
      navigate(`/login?next=${next}`, { replace: true });
    }
  }, [isAuthenticated, fullPath, navigate]);

  if (!isAuthenticated) {
    return null;
  }

  if (requireAdmin && !isAdmin) {
    return (
      <div className="max-w-lg mx-auto my-12 px-4">
        <div className="kb-card p-6 text-center space-y-3">
          <h1 className="text-lg font-bold text-white">Admin access required</h1>
          <p className="text-sm text-slate-300">
            Your account does not have permission to view this page.
          </p>
        </div>
      </div>
    );
  }

  return children;
}
