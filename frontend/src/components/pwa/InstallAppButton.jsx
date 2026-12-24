import { useEffect, useState } from 'react';
import { Download } from 'lucide-react';

export function InstallAppButton({ className = '' }) {
  const [deferredPrompt, setDeferredPrompt] = useState(null);
  const [installed, setInstalled] = useState(false);

  useEffect(() => {
    const handleBeforeInstall = (event) => {
      event.preventDefault();
      setDeferredPrompt(event);
    };

    const handleInstalled = () => {
      setInstalled(true);
      setDeferredPrompt(null);
    };

    window.addEventListener('beforeinstallprompt', handleBeforeInstall);
    window.addEventListener('appinstalled', handleInstalled);
    return () => {
      window.removeEventListener('beforeinstallprompt', handleBeforeInstall);
      window.removeEventListener('appinstalled', handleInstalled);
    };
  }, []);

  const handleInstall = async () => {
    if (!deferredPrompt) return;
    try {
      await deferredPrompt.prompt();
      const choice = await deferredPrompt.userChoice;
      if (choice?.outcome === 'accepted') {
        setInstalled(true);
      }
    } catch {
      // Ignore dismissed or unsupported prompt errors.
    } finally {
      setDeferredPrompt(null);
    }
  };

  if (installed || !deferredPrompt) {
    return null;
  }

  return (
    <button
      type="button"
      onClick={handleInstall}
      className={`kb-btn-secondary text-xs px-3 py-1.5 min-h-[36px] ${className}`}
    >
      <Download className="h-3.5 w-3.5 text-accent shrink-0" aria-hidden="true" />
      <span>Install App</span>
    </button>
  );
}
