import { useCallback, useEffect, useRef, useState } from 'react';
import {
  Sparkles,
  Send,
  AlertCircle,
  CheckCircle2,
  HelpCircle,
  Mic,
  MicOff,
  Volume2,
  VolumeX,
  Square,
} from 'lucide-react';
import { askMatch } from '../../api/endpoints';
import { useAuth } from '../../context/AuthContext';
import { Link } from '../../context/RouterContext';
import { formatEventLabel } from '../../utils/formatters';
import {
  cancelSpeech,
  getSpeechRecognitionCtor,
  isSpeechRecognitionSupported,
  isSpeechSynthesisSupported,
  mapSpeechErrorMessage,
} from '../../utils/speech';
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

  // Voice input & spoken output state (B3)
  const [recognitionSupported] = useState(() => isSpeechRecognitionSupported());
  const [synthesisSupported] = useState(() => isSpeechSynthesisSupported());
  const [isListening, setIsListening] = useState(false);
  const [interimTranscript, setInterimTranscript] = useState('');
  const [voiceError, setVoiceError] = useState(null);
  const [autoSpeak, setAutoSpeak] = useState(true);
  const [isSpeaking, setIsSpeaking] = useState(false);
  const [speechError, setSpeechError] = useState(null);

  const recognitionRef = useRef(null);
  const submittedForSessionRef = useRef(false);
  const requestIdRef = useRef(0);
  const activeMatchIdRef = useRef(matchId);
  const loadingRef = useRef(false);
  const autoSpeakRef = useRef(autoSpeak);

  useEffect(() => {
    loadingRef.current = loading;
  }, [loading]);

  useEffect(() => {
    autoSpeakRef.current = autoSpeak;
  }, [autoSpeak]);

  const stopSpeech = useCallback(() => {
    cancelSpeech();
    setIsSpeaking(false);
  }, []);

  const stopListening = useCallback(() => {
    const rec = recognitionRef.current;
    recognitionRef.current = null;
    if (rec) {
      try {
        rec.stop();
      } catch {
        try {
          rec.abort();
        } catch {
          // Ignore stop/abort errors.
        }
      }
    }
    setIsListening(false);
    setInterimTranscript('');
  }, []);

  const speakText = useCallback(
    (text) => {
      if (!synthesisSupported || typeof text !== 'string' || !text.trim()) {
        return;
      }
      setSpeechError(null);
      cancelSpeech();
      try {
        const utterance = new window.SpeechSynthesisUtterance(text.trim());
        utterance.lang = 'en-US';
        utterance.onstart = () => setIsSpeaking(true);
        utterance.onend = () => setIsSpeaking(false);
        utterance.onerror = () => {
          setIsSpeaking(false);
          setSpeechError('Could not play spoken answer in this browser.');
        };
        setIsSpeaking(true);
        window.speechSynthesis.speak(utterance);
      } catch {
        setIsSpeaking(false);
        setSpeechError('Could not play spoken answer in this browser.');
      }
    },
    [synthesisSupported]
  );

  // Reset state and cancel voice/speech when switching matches (prevents stale answers).
  useEffect(() => {
    activeMatchIdRef.current = matchId;
    requestIdRef.current += 1;
    stopListening();
    stopSpeech();
    setQuestion('');
    setResult(null);
    setError(null);
    setVoiceError(null);
    setSpeechError(null);
    setLoading(false);
  }, [matchId, stopListening, stopSpeech]);

  // Clean up on unmount.
  useEffect(() => {
    return () => {
      requestIdRef.current += 1;
      const rec = recognitionRef.current;
      recognitionRef.current = null;
      if (rec) {
        try {
          rec.abort();
        } catch {
          // Ignore abort errors on unmount.
        }
      }
      cancelSpeech();
    };
  }, []);

  const submitQuestion = useCallback(
    async (rawQuestion) => {
      const cleaned = rawQuestion.trim();
      if (cleaned.length < 3 || loadingRef.current || !isAuthenticated) return;

      // Cancel any ongoing speech so stale answers never overlap a new question.
      stopSpeech();
      setSpeechError(null);
      setVoiceError(null);
      setQuestion(cleaned);
      setInterimTranscript('');
      setLoading(true);
      loadingRef.current = true;
      setError(null);
      setResult(null);

      const currentReqId = requestIdRef.current + 1;
      requestIdRef.current = currentReqId;
      const targetMatchId = matchId;

      try {
        const response = await askMatch(targetMatchId, { question: cleaned });
        // Ignore stale responses if the user switched matches or sent a newer question.
        if (requestIdRef.current !== currentReqId || activeMatchIdRef.current !== targetMatchId) {
          return;
        }
        setResult(response);
        if (synthesisSupported && autoSpeakRef.current && response?.answer) {
          speakText(response.answer);
        }
      } catch (err) {
        if (requestIdRef.current !== currentReqId || activeMatchIdRef.current !== targetMatchId) {
          return;
        }
        if (err?.status === 503) {
          setError('Ask the Match AI service is currently unavailable. Please try again later.');
        } else {
          setError(err?.message || 'Could not process your question. Please try again.');
        }
      } finally {
        if (requestIdRef.current === currentReqId) {
          setLoading(false);
          loadingRef.current = false;
        }
      }
    },
    [isAuthenticated, matchId, speakText, stopSpeech, synthesisSupported]
  );

  const handleSubmit = (event) => {
    event.preventDefault();
    submitQuestion(question);
  };

  const handleStartListening = () => {
    if (!recognitionSupported || !isAuthenticated || loadingRef.current) return;
    stopSpeech();
    setVoiceError(null);
    setSpeechError(null);
    setInterimTranscript('');
    submittedForSessionRef.current = false;

    const RecognitionCtor = getSpeechRecognitionCtor();
    if (!RecognitionCtor) {
      setVoiceError('Voice input is not supported in this browser.');
      return;
    }

    let recognition;
    try {
      recognition = new RecognitionCtor();
    } catch {
      setVoiceError('Could not initialize voice recognition.');
      return;
    }

    recognition.lang = 'en-US';
    recognition.interimResults = true;
    recognition.maxAlternatives = 1;
    recognition.continuous = false;

    let latestFinal = '';

    recognition.onstart = () => {
      setIsListening(true);
    };

    recognition.onresult = (event) => {
      let interim = '';
      let finalText = '';
      for (let i = event.resultIndex || 0; i < event.results.length; i += 1) {
        const res = event.results[i];
        const transcript = res?.[0]?.transcript || '';
        if (res.isFinal) {
          finalText += transcript;
        } else {
          interim += transcript;
        }
      }

      if (interim.trim()) {
        setInterimTranscript(interim.trim());
      }

      if (finalText.trim()) {
        latestFinal = finalText.trim();
        setQuestion(latestFinal);
        setInterimTranscript('');
        if (!submittedForSessionRef.current && latestFinal.length >= 3) {
          submittedForSessionRef.current = true;
          recognitionRef.current = null;
          setIsListening(false);
          submitQuestion(latestFinal);
        }
      }
    };

    recognition.onerror = (event) => {
      const friendly = mapSpeechErrorMessage(event?.error);
      if (friendly) {
        setVoiceError(friendly);
      }
      recognitionRef.current = null;
      setIsListening(false);
      setInterimTranscript('');
    };

    recognition.onend = () => {
      recognitionRef.current = null;
      setIsListening(false);
      setInterimTranscript('');
      if (!submittedForSessionRef.current && latestFinal.length >= 3) {
        submittedForSessionRef.current = true;
        submitQuestion(latestFinal);
      }
    };

    recognitionRef.current = recognition;
    try {
      recognition.start();
    } catch (err) {
      recognitionRef.current = null;
      setIsListening(false);
      const code = err?.name === 'NotAllowedError' ? 'not-allowed' : 'error';
      setVoiceError(mapSpeechErrorMessage(code));
    }
  };

  const handleToggleAutoSpeak = () => {
    setAutoSpeak((prev) => {
      const next = !prev;
      if (!next) {
        stopSpeech();
      }
      return next;
    });
  };

  return (
    <section aria-label="Ask the Match AI" className="kb-card p-4 sm:p-5 space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <h2 className="text-sm font-bold uppercase tracking-wider text-slate-100 flex items-center gap-2">
            <Sparkles className="h-4 w-4 text-accent" aria-hidden="true" />
            Ask the Match
          </h2>
          <p className="text-xs text-slate-400 mt-0.5">
            Answers are grounded strictly in persisted match statistics.
          </p>
        </div>

        {synthesisSupported && isAuthenticated ? (
          <button
            type="button"
            onClick={handleToggleAutoSpeak}
            aria-pressed={autoSpeak}
            aria-label={autoSpeak ? 'Disable spoken answers' : 'Enable spoken answers'}
            className={`inline-flex items-center gap-1 px-2 py-1 rounded text-[11px] font-semibold border transition-colors ${
              autoSpeak
                ? 'bg-accent/15 border-accent/40 text-accent'
                : 'bg-canvas border-borderline text-slate-400 hover:text-white'
            }`}
          >
            {autoSpeak ? (
              <Volume2 className="h-3.5 w-3.5" aria-hidden="true" />
            ) : (
              <VolumeX className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            <span>{autoSpeak ? 'Voice On' : 'Voice Off'}</span>
          </button>
        ) : null}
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

            {recognitionSupported ? (
              <button
                type="button"
                onClick={isListening ? stopListening : handleStartListening}
                disabled={loading}
                aria-pressed={isListening}
                aria-label={isListening ? 'Stop voice recording' : 'Ask with microphone'}
                className={`px-3 shrink-0 rounded-md border inline-flex items-center justify-center transition-colors disabled:opacity-50 ${
                  isListening
                    ? 'bg-red-600/20 border-red-500/60 text-red-300 hover:bg-red-600/30'
                    : 'bg-canvas border-borderline text-slate-200 hover:border-accent/60 hover:text-accent'
                }`}
              >
                {isListening ? (
                  <MicOff className="h-4 w-4" aria-hidden="true" />
                ) : (
                  <Mic className="h-4 w-4" aria-hidden="true" />
                )}
              </button>
            ) : null}

            <button
              type="submit"
              disabled={loading || question.trim().length < 3}
              aria-label="Submit question"
              className="kb-btn-primary px-3.5 shrink-0"
            >
              {loading ? <Spinner size="sm" label="" /> : <Send className="h-4 w-4" aria-hidden="true" />}
            </button>
          </div>

          {!recognitionSupported ? (
            <p className="text-[11px] text-slate-400">
              Voice input is not supported in this browser. Type your question above.
            </p>
          ) : null}

          {isListening ? (
            <p
              className="text-xs text-accent flex items-center gap-1.5"
              role="status"
              aria-live="polite"
            >
              <span className="h-2 w-2 rounded-full bg-red-400 animate-pulse shrink-0" aria-hidden="true" />
              <span>
                Listening{interimTranscript ? `: "${interimTranscript}"` : '...'}
              </span>
            </p>
          ) : null}

          {loading ? (
            <p className="text-xs text-slate-400" role="status" aria-live="polite">
              Checking persisted match records and generating grounded answer...
            </p>
          ) : null}
        </form>
      )}

      {voiceError ? (
        <div
          role="alert"
          className="flex items-start gap-2 rounded-md bg-amber-950/50 border border-amber-500/40 px-3 py-2 text-xs text-amber-200"
        >
          <AlertCircle className="h-4 w-4 text-amber-400 shrink-0 mt-0.5" aria-hidden="true" />
          <span>{voiceError}</span>
        </div>
      ) : null}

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
          <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] font-semibold uppercase tracking-wider">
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

            <div className="flex items-center gap-2">
              {synthesisSupported ? (
                isSpeaking ? (
                  <button
                    type="button"
                    onClick={stopSpeech}
                    aria-label="Stop speaking answer"
                    className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-canvas border border-red-500/50 text-red-300 hover:bg-red-950/50 normal-case font-semibold"
                  >
                    <Square className="h-3 w-3" aria-hidden="true" />
                    Stop
                  </button>
                ) : (
                  <button
                    type="button"
                    onClick={() => speakText(result.answer)}
                    aria-label="Speak answer"
                    className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-canvas border border-borderline text-slate-200 hover:border-accent/50 hover:text-accent normal-case font-semibold"
                  >
                    <Volume2 className="h-3 w-3" aria-hidden="true" />
                    Speak
                  </button>
                )
              ) : null}

              <span className="text-slate-400 tabular-score">
                Up to seq #{result.grounded_on_seq}
              </span>
            </div>
          </div>

          <p className="text-sm text-slate-100 leading-relaxed">{result.answer}</p>

          {speechError ? (
            <p className="text-[11px] text-amber-300" role="status">
              {speechError}
            </p>
          ) : null}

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
