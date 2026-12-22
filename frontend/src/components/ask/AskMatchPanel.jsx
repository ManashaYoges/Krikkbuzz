import { useState } from 'react';
import { Sparkles, Send, AlertCircle, CheckCircle2, HelpCircle } from 'lucide-react';
import { askMatch } from '../../api/endpoints';
import { useAuth } from '../../context/AuthContext';
import { Link } from '../../context/RouterContext';
import { formatEventLabel } from '../../utils/formatters';
import { Spinner } from '../layout/Spinner';

const SUGGESTED_QUESTIONS = [
  'How many runs have been scored?',
  'How many wickets have fallen?',
  'What is the current run rate?',
  'How many sixes have been hit?',
  'What happened in the last over?',
];

export function AskMatchPanel({ matchId }) {
  const { isAuthenticated } = useAuth();
  const [question, setQuestion] = useState('');
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState(null);
  const [error, setError] = useState(null);

  const submitQuestion = async (rawQuestion) => {
    const cleaned = rawQuestion.trim();
    if (cleaned.length < 3 || loading || !isAuthenticated) return;

    setQuestion(cleaned);
    setLoading(true);
    setError(null);
    setResult(null);

    try {
      const response = await askMatch(matchId, { question: cleaned });
      setResult(response);
    } catch (err) {
      if (err?.status === 503) {
        setError('Ask the Match AI service is currently unavailable. Please try again later.');
      } else {
        setError(err?.message || 'Could not process your question. Please try again.');
      }
    } finally {
      setLoading(false);
    }
  };

  const handleSubmit = (event) => {
    event.preventDefault();
    submitQuestion(question);
  };

  return (
    <section aria-label="Ask the Match AI" className="kb-card p-4 sm:p-5 space-y-4">
      <div className="flex items-start justify-between gap-2">
        <div>
          <h2 className="text-sm font-bold uppercase tracking-wider text-slate-100 flex items-center gap-2">
            <Sparkles className="h-4 w-4 text-accent" aria-hidden="true" />
            Ask the Match
          </h2>
          <p className="text-xs text-slate-400 mt-0.5">
            Answers are grounded strictly in persisted match statistics.
          </p>
        </div>
      </div>

      {/* Suggested prompts (questions only — answers always come from backend) */}
      <div className="flex flex-wrap gap-1.5" aria-label="Suggested questions">
        {SUGGESTED_QUESTIONS.map((item) => (
          <button
            key={item}
            type="button"
            disabled={loading || !isAuthenticated}
            onClick={() => submitQuestion(item)}
            className="text-left text-[11px] px-2.5 py-1.5 rounded-full bg-canvas border border-borderline text-slate-300 hover:border-accent/60 hover:text-white transition-colors disabled:opacity-50"
          >
            {item}
          </button>
        ))}
      </div>

      {!isAuthenticated ? (
        <div className="p-4 rounded-md bg-canvas/80 border border-borderline text-center space-y-2.5">
          <p className="text-xs sm:text-sm text-slate-300">
            Sign in to ask grounded questions about this match.
          </p>
          <Link to={`/login?next=${encodeURIComponent(`/matches/${matchId}`)}`} className="kb-btn-primary">
            Sign in to Ask AI
          </Link>
        </div>
      ) : (
        <form onSubmit={handleSubmit} className="space-y-2">
          <label htmlFor="ask-match-input" className="sr-only">
            Ask a question about the match
          </label>
          <div className="flex items-stretch gap-2">
            <input
              id="ask-match-input"
              type="text"
              minLength={3}
              maxLength={300}
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              placeholder="Ask about runs, wickets, run rate, last over..."
              disabled={loading}
              className="kb-input flex-1 min-w-0"
            />
            <button
              type="submit"
              disabled={loading || question.trim().length < 3}
              aria-label="Submit question"
              className="kb-btn-primary px-3.5 shrink-0"
            >
              {loading ? <Spinner size="sm" label="" /> : <Send className="h-4 w-4" aria-hidden="true" />}
            </button>
          </div>
          {loading ? (
            <p className="text-xs text-slate-400" role="status" aria-live="polite">
              Checking persisted match records and generating grounded answer...
            </p>
          ) : null}
        </form>
      )}

      {error ? (
        <div
          role="alert"
          className="flex items-start gap-2 rounded-md bg-red-950/60 border border-red-500/40 px-3 py-2.5 text-xs text-red-200"
        >
          <AlertCircle className="h-4 w-4 text-red-400 shrink-0 mt-0.5" aria-hidden="true" />
          <span>{error}</span>
        </div>
      ) : null}

      {result ? (
        <div
          role="region"
          aria-label="Answer from Ask the Match"
          className={`rounded-md border p-3.5 space-y-2.5 ${
            result.supported
              ? 'bg-accent/5 border-accent/35'
              : 'bg-amber-950/40 border-amber-500/40'
          }`}
        >
          <div className="flex items-center justify-between gap-2 text-[11px] font-semibold uppercase tracking-wider">
            {result.supported ? (
              <span className="inline-flex items-center gap-1.5 text-accent">
                <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                Grounded Answer
              </span>
            ) : (
              <span className="inline-flex items-center gap-1.5 text-amber-300">
                <HelpCircle className="h-3.5 w-3.5" aria-hidden="true" />
                Information Unavailable
              </span>
            )}
            <span className="text-slate-400 tabular-score">
              Up to seq #{result.grounded_on_seq}
            </span>
          </div>

          <p className="text-sm text-slate-100 leading-relaxed">{result.answer}</p>

          {Array.isArray(result.citations) && result.citations.length > 0 ? (
            <div className="pt-2 border-t border-borderline/70 space-y-1.5">
              <span className="block text-[10px] font-bold uppercase tracking-wider text-slate-400">
                Source Citations
              </span>
              <div className="flex flex-wrap gap-1.5">
                {result.citations.map((cite) => (
                  <span
                    key={`${cite.seq}-${cite.over_ball}`}
                    className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-canvas border border-borderline text-[11px] text-slate-200 tabular-score"
                  >
                    <strong className="text-accent">#{cite.seq}</strong>
                    <span>Ov {cite.over_ball}</span>
                    <span className="text-slate-500">({formatEventLabel(cite.event_type)})</span>
                  </span>
                ))}
              </div>
            </div>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
