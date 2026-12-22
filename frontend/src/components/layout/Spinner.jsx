import { Loader2 } from 'lucide-react';

export function Spinner({ size = 'md', label = 'Loading...' }) {
  const sizeClass =
    size === 'sm' ? 'h-4 w-4' : size === 'lg' ? 'h-8 w-8' : 'h-5 w-5';

  return (
    <span className="inline-flex items-center gap-2 text-slate-300" role="status" aria-live="polite">
      <Loader2 className={`${sizeClass} animate-spin text-accent`} aria-hidden="true" />
      {label ? <span className="text-sm">{label}</span> : null}
    </span>
  );
}
