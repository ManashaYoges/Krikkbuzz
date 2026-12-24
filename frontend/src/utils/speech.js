export function getSpeechRecognitionCtor() {
  if (typeof window === 'undefined') {
    return null;
  }
  return window.SpeechRecognition || window.webkitSpeechRecognition || null;
}

export function isSpeechRecognitionSupported() {
  return Boolean(getSpeechRecognitionCtor());
}

export function isSpeechSynthesisSupported() {
  return (
    typeof window !== 'undefined' &&
    'speechSynthesis' in window &&
    typeof window.SpeechSynthesisUtterance === 'function'
  );
}

export function cancelSpeech() {
  if (!isSpeechSynthesisSupported()) {
    return;
  }
  try {
    window.speechSynthesis.cancel();
  } catch {
    // Ignore synthesis cancel errors in restricted browsers.
  }
}

export function mapSpeechErrorMessage(errorCode) {
  switch (errorCode) {
    case 'not-allowed':
    case 'service-not-allowed':
      return 'Microphone permission denied. Allow microphone access in browser settings or type your question below.';
    case 'audio-capture':
      return 'No microphone was found or it is unavailable. Please type your question below.';
    case 'no-speech':
      return 'No speech was detected. Try speaking again or type your question below.';
    case 'network':
      return 'Speech recognition network error. Check your connection or type your question below.';
    case 'aborted':
      return null;
    default:
      return 'Voice input encountered an error. You can still type your question below.';
  }
}
