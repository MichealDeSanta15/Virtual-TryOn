export const formatMoney = (
  amount: number | null,
  currency: string,
  symbol?: string,
): string => {
  if (amount === null || amount === undefined) return 'Price unavailable';
  try {
    return new Intl.NumberFormat(currency === 'INR' ? 'en-IN' : 'en-US', {
      style: 'currency',
      currency,
      maximumFractionDigits: amount >= 100 ? 0 : 2,
    }).format(amount);
  } catch {
    return `${symbol || ''}${amount}`;
  }
};

export const qualityColor = (score: number | null): string => {
  if (score === null || score === undefined) return 'text-muted';
  if (score >= 0.78) return 'text-lime';
  if (score >= 0.62) return 'text-emerald-300';
  if (score >= 0.45) return 'text-amber-300';
  return 'text-red-300';
};

export const qualityBar = (score: number | null): string => {
  const value = Math.round((score ?? 0) * 100);
  if (value >= 78) return 'bg-lime';
  if (value >= 62) return 'bg-emerald-400';
  if (value >= 45) return 'bg-amber-400';
  return 'bg-red-400';
};

/** Stable colour for a swatch label, so the same family always looks the same. */
const SWATCHES: Record<string, string> = {
  black: '#141414', white: '#f3f1e8', grey: '#8b8f88', beige: '#d8c7a8',
  brown: '#7a5236', red: '#b4232b', pink: '#e8a0b4', orange: '#e07a3f',
  yellow: '#e3c93f', green: '#3f7a4e', blue: '#2f4f8f', purple: '#6b4d8f',
  multi: 'linear-gradient(135deg,#b4232b,#e3c93f,#3f7a4e,#2f4f8f)',
};

export const colourFor = (family: string | null): string =>
  (family && SWATCHES[family]) || '#4a4f45';

export const timeAgo = (iso: string | null): string => {
  if (!iso) return '';
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return '';
  const seconds = Math.round((Date.now() - then) / 1000);
  if (seconds < 60) return 'just now';
  if (seconds < 3600) return `${Math.round(seconds / 60)}m ago`;
  if (seconds < 86400) return `${Math.round(seconds / 3600)}h ago`;
  return `${Math.round(seconds / 86400)}d ago`;
};

export const titleCase = (value: string | null): string =>
  (value || '').replace(/[_-]/g, ' ').replace(/\b\w/g, c => c.toUpperCase());
