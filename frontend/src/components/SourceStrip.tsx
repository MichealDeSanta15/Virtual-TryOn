import type { SourceStatus } from '../lib/api';

const TONE: Record<string, string> = {
  ok: 'bg-lime',
  partial: 'bg-amber-400',
  empty: 'bg-muted',
  error: 'bg-red-400',
  blocked: 'bg-red-400',
  timeout: 'bg-amber-400',
};

export function SourceStrip({ sources, searching }: { sources: SourceStatus[]; searching: boolean }) {
  if (!sources.length && !searching) return null;

  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-lg border border-line/60
                    bg-carbon/50 px-4 py-2.5 text-[11px]">
      <span className="eyebrow shrink-0">Store status</span>
      {searching && !sources.length && (
        <span className="flex items-center gap-2 text-muted">
          <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-lime" />
          Reading public feeds…
        </span>
      )}
      {sources.map(source => (
        <span key={source.source} className="flex items-center gap-1.5" title={source.message}>
          <span className={`h-1.5 w-1.5 rounded-full ${TONE[source.status] || 'bg-muted'}`} />
          <span className="text-bone/80">{source.source}</span>
          <span className="font-mono text-muted/70">
            {source.usable ?? 0}
            {source.scanned ? `/${source.scanned}` : ''}
          </span>
        </span>
      ))}
    </div>
  );
}
