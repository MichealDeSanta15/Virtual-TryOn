/** Infinite store rail. Duplicated rows slide by half their width, so the loop is seamless. */
export function Marquee({ items }: { items: string[] }) {
  if (!items.length) return null;
  const row = (key: string) => (
    <div key={key} className="flex shrink-0 items-center gap-10 pr-10">
      {items.map(name => (
        <span key={`${key}-${name}`}
              className="flex items-center gap-2.5 whitespace-nowrap text-[10px]
                         uppercase tracking-[0.28em] text-muted">
          <span className="h-1 w-1 rounded-full bg-lime/70" />
          {name}
        </span>
      ))}
    </div>
  );

  return (
    <div className="relative overflow-hidden border-y border-line/60 py-3.5">
      <div className="flex w-max animate-marquee will-change-transform">
        {row('a')}
        {row('b')}
      </div>
      <div className="pointer-events-none absolute inset-y-0 left-0 w-20
                      bg-gradient-to-r from-ink to-transparent" />
      <div className="pointer-events-none absolute inset-y-0 right-0 w-20
                      bg-gradient-to-l from-ink to-transparent" />
    </div>
  );
}