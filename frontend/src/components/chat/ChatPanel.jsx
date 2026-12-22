import { useEffect, useRef, useState } from 'react';
import { MessageSquare, Send, ShieldAlert, Clock, AlertTriangle } from 'lucide-react';
import { sendChatMessage } from '../../api/endpoints';
import { useAuth } from '../../context/AuthContext';
import { Link } from '../../context/RouterContext';
import { formatModerationReason, formatRelativeTime } from '../../utils/formatters';
import { Spinner } from '../layout/Spinner';

const MAX_LENGTH = 300;

export function ChatPanel({ matchId, messages = [], onMessageAccepted }) {
  const { isAuthenticated, user } = useAuth();
  const [text, setText] = useState('');
  const [sending, setSending] = useState(false);
  const [errorState, setErrorState] = useState(null);
  const [cooldownSeconds, setCooldownSeconds] = useState(0);
  const listEndRef = useRef(null);

  useEffect(() => {
    if (cooldownSeconds <= 0) return undefined;
    const timerId = window.setTimeout(() => {
      setCooldownSeconds((prev) => Math.max(0, prev - 1));
    }, 1000);
    return () => window.clearTimeout(timerId);
  }, [cooldownSeconds]);

  useEffect(() => {
    listEndRef.current?.scrollIntoView?.({ behavior: 'smooth', block: 'end' });
  }, [messages.length]);

  const handleSubmit = async (event) => {
    event.preventDefault();
    const cleaned = text.trim();
    if (!cleaned || sending || cooldownSeconds > 0 || !isAuthenticated) return;

    setSending(true);
    setErrorState(null);

    try {
      const response = await sendChatMessage(matchId, { text: cleaned });
      if (response?.message) {
        // Reconcile immediately; WS dedup by message.id prevents duplicate rendering.
        onMessageAccepted?.(response.message);
        setText('');
      }
    } catch (err) {
      if (err?.status === 422 && err?.code === 'CHAT_MODERATION_BLOCKED') {
        const reason = formatModerationReason(err.data?.reason);
        setErrorState({
          kind: 'moderation',
          message: `Message rejected by moderation (${reason}). It was not sent.`,
        });
      } else if (err?.status === 429) {
        const retrySec = err.retryAfterSeconds || 5;
        setCooldownSeconds(retrySec);
        setErrorState({
          kind: 'rate_limit',
          message: `Rate limit reached (max 5 messages / 10s). Try again in ${retrySec}s.`,
        });
      } else if (err?.status === 503) {
        setErrorState({
          kind: 'unavailable',
          message: 'Moderation service is temporarily unavailable. Your message was not sent.',
        });
      } else {
        setErrorState({
          kind: 'error',
          message: err?.message || 'Unable to send message. Please try again.',
        });
      }
    } finally {
      setSending(false);
    }
  };

  return (
    <section aria-label="Live fan chat" className="kb-card flex flex-col overflow-hidden">
      <div className="px-4 sm:px-5 py-3 bg-elevated/60 border-b border-borderline flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <MessageSquare className="h-4 w-4 text-accent" aria-hidden="true" />
          <h2 className="text-sm font-bold uppercase tracking-wider text-slate-100">
            Live Chat
          </h2>
        </div>
        <span className="text-[11px] text-slate-400">AI Moderated • 5 / 10s</span>
      </div>

      {/* Messages list */}
      <div
        role="log"
        aria-live="polite"
        aria-relevant="additions"
        className="flex-1 min-h-[220px] max-h-[340px] overflow-y-auto p-3.5 space-y-2.5 bg-canvas/40"
      >
        {messages.length === 0 ? (
          <div className="h-full min-h-[180px] flex flex-col items-center justify-center text-center px-4">
            <MessageSquare className="h-6 w-6 text-slate-600 mb-2" aria-hidden="true" />
            <p className="text-xs sm:text-sm text-slate-400">
              No messages in this live session yet. Say hello to other fans!
            </p>
          </div>
        ) : (
          messages.map((msg) => {
            const isOwn = user && msg.user_id === user.id;
            return (
              <div
                key={msg.id}
                className={`rounded-md px-3 py-2 border text-xs sm:text-sm ${
                  isOwn
                    ? 'bg-accent/10 border-accent/30 ml-4'
                    : 'bg-surface border-borderline mr-4'
                }`}
              >
                <div className="flex items-baseline justify-between gap-2 mb-0.5">
                  <span className={`font-semibold text-xs ${isOwn ? 'text-accent' : 'text-slate-200'}`}>
                    {msg.display_name || 'Fan'}
                  </span>
                  {msg.created_at ? (
                    <span className="text-[10px] text-slate-500 tabular-score shrink-0">
                      {formatRelativeTime(msg.created_at)}
                    </span>
                  ) : null}
                </div>
                <p className="text-slate-100 break-words leading-snug">{msg.text}</p>
              </div>
            );
          })
        )}
        <div ref={listEndRef} />
      </div>

      {/* Composer */}
      <div className="p-3.5 border-t border-borderline bg-surface space-y-2.5">
        {errorState ? (
          <div
            role="alert"
            className={`flex items-start gap-2 rounded-md px-3 py-2 text-xs border ${
              errorState.kind === 'moderation'
                ? 'bg-red-950/60 border-red-500/50 text-red-200'
                : errorState.kind === 'rate_limit'
                ? 'bg-amber-950/60 border-amber-500/50 text-amber-200'
                : 'bg-slate-800 border-slate-600 text-slate-200'
            }`}
          >
            {errorState.kind === 'moderation' ? (
              <ShieldAlert className="h-4 w-4 text-red-400 shrink-0 mt-0.5" aria-hidden="true" />
            ) : errorState.kind === 'rate_limit' ? (
              <Clock className="h-4 w-4 text-amber-400 shrink-0 mt-0.5" aria-hidden="true" />
            ) : (
              <AlertTriangle className="h-4 w-4 text-slate-300 shrink-0 mt-0.5" aria-hidden="true" />
            )}
            <span>
              {errorState.kind === 'rate_limit' && cooldownSeconds > 0
                ? `Rate limit reached (max 5 messages / 10s). Retry in ${cooldownSeconds}s.`
                : errorState.message}
            </span>
          </div>
        ) : null}

        {!isAuthenticated ? (
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-300">
            <span>Sign in to join the live chat.</span>
            <Link to={`/login?next=${encodeURIComponent(`/matches/${matchId}`)}`} className="text-accent font-semibold hover:underline">
              Sign in →
            </Link>
          </div>
        ) : (
          <form onSubmit={handleSubmit} className="space-y-2">
            <div className="flex items-stretch gap-2">
              <label htmlFor="chat-message-input" className="sr-only">
                Chat message
              </label>
              <input
                id="chat-message-input"
                type="text"
                maxLength={MAX_LENGTH}
                value={text}
                onChange={(e) => setText(e.target.value)}
                placeholder="Share a reaction..."
                disabled={sending}
                className="kb-input flex-1 min-w-0"
              />
              <button
                type="submit"
                disabled={sending || !text.trim() || cooldownSeconds > 0}
                aria-label="Send chat message"
                className="kb-btn-primary px-3.5 shrink-0"
              >
                {sending ? (
                  <Spinner size="sm" label="" />
                ) : cooldownSeconds > 0 ? (
                  <span className="tabular-score text-xs font-bold">{cooldownSeconds}s</span>
                ) : (
                  <Send className="h-4 w-4" aria-hidden="true" />
                )}
              </button>
            </div>
            <div className="flex justify-between text-[11px] text-slate-500">
              <span>Messages are checked before appearing.</span>
              <span className="tabular-score">{text.length}/{MAX_LENGTH}</span>
            </div>
          </form>
        )}
      </div>
    </section>
  );
}
