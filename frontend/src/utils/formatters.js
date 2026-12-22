export function formatRunRate(value) {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '0.00';
  return value.toFixed(2);
}

export function formatTime(isoString) {
  if (!isoString) return '';
  try {
    const date = new Date(isoString);
    if (Number.isNaN(date.getTime())) return '';
    return date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
  } catch {
    return '';
  }
}

export function formatRelativeTime(isoString) {
  if (!isoString) return '';
  try {
    const date = new Date(isoString);
    if (Number.isNaN(date.getTime())) return '';
    return date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  } catch {
    return '';
  }
}

export function getBallBadgeInfo(ball) {
  if (!ball) {
    return { label: '•', title: 'Delivery', className: 'bg-slate-700/80 text-slate-200 border-slate-600' };
  }

  const eventType = ball.event_type;
  if (eventType === 'wicket' || ball.is_wicket) {
    return {
      label: 'W',
      title: `Wicket${ball.wicket_kind ? ` (${ball.wicket_kind})` : ''}`,
      className: 'bg-red-500/20 text-red-300 border-red-500/50',
    };
  }
  if (eventType === 'six') {
    return {
      label: '6',
      title: 'Six runs',
      className: 'bg-accent/20 text-accent border-accent/60',
    };
  }
  if (eventType === 'four') {
    return {
      label: '4',
      title: 'Four runs',
      className: 'bg-sky-500/20 text-sky-300 border-sky-500/50',
    };
  }
  if (eventType === 'wide') {
    const runs = Number(ball.runs_extra || ball.runs_total || 1);
    return {
      label: runs > 1 ? `${runs}Wd` : 'Wd',
      title: `Wide (${runs} extra${runs === 1 ? '' : 's'})`,
      className: 'bg-amber-500/20 text-amber-300 border-amber-500/50',
    };
  }
  if (eventType === 'no_ball') {
    const runs = Number(ball.runs_total || 1);
    return {
      label: runs > 1 ? `${runs}Nb` : 'Nb',
      title: `No ball (${runs} total run${runs === 1 ? '' : 's'})`,
      className: 'bg-amber-500/20 text-amber-300 border-amber-500/50',
    };
  }
  if (eventType === 'bye') {
    const runs = Number(ball.runs_extra || ball.runs_total || 1);
    return {
      label: `${runs}B`,
      title: `${runs} bye${runs === 1 ? '' : 's'}`,
      className: 'bg-indigo-500/20 text-indigo-300 border-indigo-500/50',
    };
  }
  if (eventType === 'leg_bye') {
    const runs = Number(ball.runs_extra || ball.runs_total || 1);
    return {
      label: `${runs}Lb`,
      title: `${runs} leg bye${runs === 1 ? '' : 's'}`,
      className: 'bg-indigo-500/20 text-indigo-300 border-indigo-500/50',
    };
  }
  if (eventType === 'dot' || ball.runs_total === 0) {
    return {
      label: '•',
      title: 'Dot ball',
      className: 'bg-slate-800 text-slate-300 border-slate-600',
    };
  }
  const runs = Number(ball.runs_total ?? ball.runs_batter ?? 0);
  return {
    label: String(runs),
    title: `${runs} run${runs === 1 ? '' : 's'}`,
    className: 'bg-slate-700/70 text-slate-100 border-slate-500/60',
  };
}

export function getDisplayName(user) {
  if (!user) return 'Guest';
  return user.name || user.username || 'Fan';
}

export function formatModerationReason(reason) {
  if (!reason) return 'prohibited content';
  return String(reason).replace(/_/g, ' ');
}

export function getOversLabel(oversDisplay) {
  if (!oversDisplay) return '0.0';
  return String(oversDisplay);
}

export function safeJsonParse(raw, fallback = null) {
  if (!raw) return fallback;
  try {
    return JSON.parse(raw);
  } catch {
    return fallback;
  }
}

export function isCommentaryReady(status) {
  return status === 'generated' || status === 'ready';
}

export function formatEventLabel(eventType) {
  if (!eventType) return 'Ball';
  return String(eventType).replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
}
