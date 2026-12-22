import { Component } from 'react';
import { AlertTriangle, RotateCw } from 'lucide-react';

export class ErrorBoundary extends Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false };
  }

  static getDerivedStateFromError() {
    return { hasError: true };
  }

  componentDidCatch() {
    // Intentionally avoid logging sensitive state or stack traces to end users.
  }

  handleReload = () => {
    this.setState({ hasError: false });
    window.location.reload();
  };

  render() {
    if (this.state.hasError) {
      return (
        <div className="min-h-screen bg-canvas flex items-center justify-center p-4">
          <div className="kb-card max-w-md w-full p-6 text-center space-y-4">
            <AlertTriangle className="h-10 w-10 text-red-400 mx-auto" aria-hidden="true" />
            <h1 className="text-xl font-bold text-white">Something went wrong</h1>
            <p className="text-sm text-slate-300">
              An unexpected display error occurred. Reload the page to reconnect to live updates.
            </p>
            <button type="button" onClick={this.handleReload} className="kb-btn-primary w-full">
              <RotateCw className="h-4 w-4" aria-hidden="true" />
              Reload Krikbuzz Live
            </button>
          </div>
        </div>
      );
    }

    return this.props.children;
  }
}
