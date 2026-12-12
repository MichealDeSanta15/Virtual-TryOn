import type { SourceStatus } from '../lib/api';
import { titleCase } from '../lib/format';

const TONE: Record<string, string> = {
  ok: 'bg-lime',
  partial: 'bg-amber-400',
  empty: 'bg-muted/60',
  error: 'bg-red-400',
  blocked: 'bg-red-400',
  timeout: 'bg-amber-400',
  starting: 'bg-muted/40',
};

const LABEL: Record<string, string> = {
  ok: 'read', partial: 'partial', empty: 'no match', error: 'failed',
  blocked: 'blocked', timeout: 'partial', starting: 'reading',
};

interface Props {
  sources: SourceStatus[];
  searching: boolean;
  total?: number;
  storesTotal?: number;
}

export function SourceStrip({ sources, searching, total, storesTotal }: Props) {
  if (!sources.length && !searching) return null;

  const done = sources.length;
  const goal = storesTotal || done;
  const percent = goal ? Math.min(100, Math.round((done / goal) * 100)) : 0;
  // Count by what a store actually delivered, not by how it finished: a store
  // that hit the time limit after returning products has still contributed.
  const contributing = sources.filter(s => (s.usable ?? 0) > 0).length;

  return (
    <section className="overflow-hidden rounded-xl border border-line/60 bg-carbon/40">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 px-4 pt-3 text-[11px]">
        <span className="eyebrow shrink-0">Store feed</span>
        {searching ? (
          <span className="flex items-center gap-2 text-lime">
            <span className="relative flex h-1.5 w-1.5">
              <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-lime opacity-70" />
              <span className="relative inline-flex h-1.5 w-1.5 rounded-full bg-lime" />
            </span>
            Reading live feeds
          </span>
        ) : (
          <span className="text-muted">
            {done} store{done === 1 ? '' : 's'} checked · {contributing} with matches
          </span>
        )}
        {searching && (
          <span className="font-mono text-muted">
            {done}{goal ? `/${goal}` : ''} stores
          </span>
        )}
        {typeof total === 'number' && total > 0 && (
          <span className="text-bone/80">
            {total} product{total === 1 ? '' : 's'} so far
          </span>
        )}
      </div>

      {(searching || done > 0) && (
        <div className="mx-4 mt-2.5 h-0.5 overflow-hidden rounded-full bg-line/60">
          <div
            className={`h-full rounded-full transition-all duration-700 ease-out ${
              searching ? 'bg-lime' : 'bg-lime/50'}`}
            style={{ width: `${searching ? Math.max(4, percent) : 100}%` }}
          />
        </div>
      )}

      <div className="flex flex-wrap gap-x-4 gap-y-2 px-4 pb-3 pt-2.5">
        {sources.map(source => (
          <span key={source.source} className="flex items-center gap-1.5" title={source.message}>
            <span className={`h-1.5 w-1.5 rounded-full ${TONE[source.status] || 'bg-muted'}`} />
            <span className="text-bone/80">
              {source.name || titleCase(source.source)}
            </span>
            <span className="font-mono text-[10px] text-muted/70">
              {source.usable ?? 0}
            </span>
            {source.status !== 'ok' && (
              <span className="text-[9px] uppercase tracking-wide text-muted/50">
                {source.status === 'timeout' && !(source.usable ?? 0)
                  ? 'no reply' : (LABEL[source.status] || source.status)}
              </span>
            )}
          </span>
        ))}
        {searching && !sources.length && (
          <span className="text-muted">Working through the verified registry…</span>
        )}
      </div>
    </section>
  );
}