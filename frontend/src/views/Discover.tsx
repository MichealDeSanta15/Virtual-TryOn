import { AnimatePresence, motion } from 'framer-motion';
import { useEffect, useMemo, useRef, useState } from 'react';
import { api, type Product } from '../lib/api';
import { colourFor, formatMoney, qualityBar, timeAgo, titleCase } from '../lib/format';
import { useStore } from '../lib/store';
import { HeroCanvas } from '../components/HeroCanvas';
import { FilterRail } from '../components/FilterRail';
import { ProductCard } from '../components/ProductCard';
import { SourceStrip } from '../components/SourceStrip';

export function Discover() {
  const filters = useStore(s => s.filters);
  const setFilters = useStore(s => s.setFilters);
  const resetFilters = useStore(s => s.resetFilters);
  const results = useStore(s => s.results);
  const report = useStore(s => s.report);
  const facets = useStore(s => s.facets);
  const sources = useStore(s => s.sources);
  const searching = useStore(s => s.searching);
  const liveTotal = useStore(s => s.liveTotal);
  const storesTotal = useStore(s => s.storesTotal);
  const error = useStore(s => s.searchError);
  const search = useStore(s => s.search);
  const select = useStore(s => s.select);
  const refreshStatus = useStore(s => s.refreshStatus);

  const [query, setQuery] = useState(filters.event);
  const [showFilters, setShowFilters] = useState(false);
  const ran = useRef(false);

  useEffect(() => {
    if (ran.current) return;
    ran.current = true;
    void refreshStatus();
  }, [refreshStatus]);

  useEffect(() => setQuery(filters.event), [filters.event]);

  const activeChips = useMemo(() => {
    const chips: { key: string; label: string; clear: () => void }[] = [];
    if (filters.budget) chips.push({ key: 'budget', label: filters.budget, clear: () => setFilters({ budget: '' }) });
    filters.sources.forEach(slug => chips.push({
      key: `source:${slug}`, label: titleCase(slug),
      clear: () => setFilters({ sources: filters.sources.filter(s => s !== slug) }),
    }));
    (['category', 'color_family', 'pattern', 'fabric', 'gender'] as const).forEach(key => {
      if (filters[key]) chips.push({
        key, label: titleCase(filters[key]),
        clear: () => setFilters({ [key]: '' } as Partial<typeof filters>),
      });
    });
    if (filters.min_quality > 0) chips.push({
      key: 'quality', label: `Try-on ≥ ${Math.round(filters.min_quality * 100)}%`,
      clear: () => setFilters({ min_quality: 0 }),
    });
    if (filters.min_discount > 0) chips.push({
      key: 'discount', label: `≥ ${filters.min_discount}% off`,
      clear: () => setFilters({ min_discount: 0 }),
    });
    if (filters.available_only) chips.push({
      key: 'available', label: 'In stock', clear: () => setFilters({ available_only: false }),
    });
    return chips;
  }, [filters, setFilters]);

  const activeCount = activeChips.length;
  const shownCount = searching ? Math.max(liveTotal, results.length) : (report?.total ?? results.length);
  const storeCount = report
    ? Math.max(0, (report.sources_available?.length ?? 1) - 1)
    : 18;

  const submit = () => {
    setFilters({ event: query.trim() });
    void search();
  };
  // Sorting or narrowing the set should not re-read every storefront: the rows
  // were just fetched, so re-query the saved catalog instead.
  const refine = () => void search({ live: report ? false : undefined });
  const applyFilters = () => {
    setFilters({ event: query.trim() });
    refine();
  };

  return (
    <div className="space-y-6">
      {/* ── Hero ─────────────────────────────────────────────────────── */}
      <section className="relative overflow-hidden rounded-2xl border border-line">
        <HeroCanvas className="absolute inset-0 h-full w-full" />
        <div className="relative z-10 grid gap-6 p-7 sm:p-10 lg:grid-cols-[1.35fr_1fr]">
          <div>
            <p className="eyebrow">Free public catalogs · pose-anchored AR · local AI</p>
            <h1 className="mt-4 font-display text-5xl leading-[0.95] tracking-tight text-balance sm:text-6xl">
              Find a real piece.
              <br />
              <span className="italic text-lime">See it on you.</span>
            </h1>
            <p className="mt-4 max-w-md text-sm leading-relaxed text-bone/75">
              Live product photos from{' '}
              <span className="text-bone">{storeCount}</span>{' '}
              verified storefronts, filtered down to what actually works on a body — then
              previewed live in your camera or rendered by diffusion on your own GPU.
            </p>

            <form
              className="mt-6 flex flex-col gap-2 sm:flex-row"
              onSubmit={e => { e.preventDefault(); submit(); }}
            >
              <div className="relative flex-1">
                <input
                  className="field h-12 pl-10 text-base"
                  value={query}
                  onChange={e => setQuery(e.target.value)}
                  placeholder="navy linen shirt, wedding guest dress, gym fit…"
                  maxLength={160}
                  aria-label="What are you looking for"
                />
                <span className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 text-muted">
                  ⌕
                </span>
              </div>
              <button className="btn-primary h-12 px-6" type="submit" disabled={searching}>
                {searching ? 'Searching…' : 'Search stores'}
              </button>
            </form>

            <div className="mt-3 flex flex-wrap items-center gap-2">
              {['dress', 'linen shirt', 'saree', 'oversized tee', 'wedding', 'gym'].map(term => (
                <button
                  key={term}
                  className="chip text-[11px]"
                  onClick={() => { setQuery(term); setFilters({ event: term }); void search(); }}
                >
                  {term}
                </button>
              ))}
            </div>

            {searching && (
              <div className="mt-5 flex items-center gap-3" role="status" aria-live="polite">
                <div className="h-1 flex-1 overflow-hidden rounded-full bg-line/70">
                  <div
                    className="h-full rounded-full bg-lime transition-all duration-700 ease-out"
                    style={{
                      width: storesTotal
                        ? `${Math.max(4, Math.min(100, (sources.length / storesTotal) * 100))}%`
                        : '12%',
                    }}
                  />
                </div>
                <span className="shrink-0 font-mono text-[10px] text-muted">
                  {sources.length}
                  {storesTotal ? `/${storesTotal}` : ''} stores
                  {shownCount > 0 ? ` · ${shownCount} found` : ''}
                </span>
              </div>
            )}
          </div>

          <div className="glass hidden self-end rounded-xl p-5 lg:block">
            <div className="flex items-baseline justify-between">
              <span className="eyebrow">{searching ? 'Streaming' : 'This search'}</span>
              <span className={`font-mono text-[10px] ${searching ? 'text-lime' : 'text-muted'}`}>
                {searching ? 'LIVE' : report?.mode === 'live' ? 'LIVE FETCH' : 'SAVED ONLY'}
              </span>
            </div>
            <p className="mt-2 font-display text-4xl tabular-nums">{shownCount}</p>
            <p className="text-xs text-muted">
              {searching ? 'found so far — more arrive as stores finish'
                : 'products with validated photos'}
            </p>
            <div className="mt-4 space-y-1.5 border-t border-line/60 pt-3 text-[11px] text-muted">
              <p>Quality filter removes photos the AI cannot use.</p>
              <p>Prices in other currencies are converted, marked approximate.</p>
            </div>
            {report?.facets?.price_range && (
              <p className="mt-3 font-mono text-[10px] text-muted/70">
                ₹{Math.round(report.facets.price_range.min ?? 0).toLocaleString('en-IN')} –{' '}
                ₹{Math.round(report.facets.price_range.max ?? 0).toLocaleString('en-IN')}
              </p>
            )}
          </div>
        </div>
      </section>

        {/* ── Controls ───────────────────────────────────────────────────── */}
      <div className="flex flex-wrap items-center gap-3">
        <button
          className={`btn-ghost ${showFilters ? 'border-lime/60 text-lime' : ''}`}
          onClick={() => setShowFilters(v => !v)}
          aria-expanded={showFilters}
        >
          Filters {activeCount > 0 && (
            <span className="ml-1 rounded-full bg-lime px-1.5 py-0.5 text-[10px] font-bold text-ink">
              {activeCount}
            </span>
          )}
        </button>

        <label className="flex items-center gap-2 text-xs text-muted">
          Sort
          <select
            className="rounded-lg border border-line bg-carbon px-2.5 py-2 text-xs text-bone
                       focus:border-lime/60 focus:outline-none"
            value={filters.sort}
            onChange={e => {
              setFilters({ sort: e.target.value as typeof filters.sort });
              refine();
            }}
          >
            {['relevance', 'quality', 'price_asc', 'price_desc', 'discount', 'newest', 'brand']
              .map(value => (
                <option key={value} value={value}>
                  {({ relevance: 'Best match', quality: 'Best for try-on',
                      price_asc: 'Price ↑', price_desc: 'Price ↓',
                      discount: 'Biggest discount', newest: 'Newest', brand: 'Brand A–Z' })[value]}
                </option>
              ))}
          </select>
        </label>

        <label className="flex items-center gap-2 text-xs text-muted">
          Show prices in
          <select
            className="rounded-lg border border-line bg-carbon px-2.5 py-2 text-xs text-bone
                       focus:border-lime/60 focus:outline-none"
            value={filters.display_currency}
            onChange={e => { setFilters({ display_currency: e.target.value }); refine(); }}
          >
            {['INR', 'USD', 'EUR', 'GBP', 'ZAR', 'AED'].map(code => (
              <option key={code} value={code}>{code}</option>
            ))}
          </select>
        </label>

        <label className="ml-auto flex items-center gap-2 text-xs text-muted">
          <input
            type="checkbox"
            className="h-4 w-4 accent-lime"
            checked={filters.live}
            onChange={e => setFilters({ live: e.target.checked })}
          />
          Fetch fresh from stores
        </label>
      </div>

      {/* ── Active filters ───────────────────────────────────────────── */}
      {activeChips.length > 0 && (
        <div className="flex flex-wrap items-center gap-2">
          <span className="eyebrow">Refined by</span>
          {activeChips.map(chip => (
            <button
              key={chip.key}
              onClick={() => { chip.clear(); refine(); }}
              className="group flex items-center gap-1.5 rounded-full border border-lime/40
                         bg-lime/10 px-3 py-1 text-[11px] text-lime"
            >
              {chip.label}
              <span className="text-lime/60 transition-colors group-hover:text-lime">×</span>
            </button>
          ))}
          <button
            className="text-[11px] text-muted transition-colors hover:text-bone"
            onClick={() => { resetFilters(); refine(); }}
          >
            Clear all
          </button>
        </div>
      )}

      <AnimatePresence initial={false}>
        {showFilters && (
          <motion.div
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: 'auto', opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            className="overflow-hidden"
          >
            <FilterRail facets={facets} onApply={applyFilters} />
          </motion.div>
        )}
      </AnimatePresence>

      {/* ── Sources ──────────────────────────────────────────────────── */}
      <SourceStrip sources={sources} searching={searching}
                   total={searching ? shownCount : undefined}
                   storesTotal={storesTotal} />

      {/* ── Results ──────────────────────────────────────────────────── */}
      {error && (
        <div className="rounded-xl border border-red-500/40 bg-red-950/40 p-4 text-sm text-red-100"
             role="alert">
          {error}
        </div>
      )}

      {(searching || report) && (
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <p className="eyebrow">
              {searching ? 'Streaming in'
                : report?.mode === 'live' ? 'Fetched live' : 'Saved catalog'}
            </p>
            <h2 className="mt-1 font-display text-3xl">
              {shownCount} {shownCount === 1 ? 'piece' : 'pieces'}
              {filters.event && (
                <span className="text-muted"> for “{filters.event}”</span>
              )}
            </h2>
          </div>
          {searching && (
            <span className="rounded-full border border-lime/40 bg-lime/10 px-3 py-1
                             text-[11px] text-lime">
              updating as stores finish
            </span>
          )}
        </div>
      )}

      {searching && results.length === 0 && <SkeletonGrid />}

      {!searching && !report && !error && (
        <div className="relative overflow-hidden rounded-2xl border border-line bg-panel/40 p-8 sm:p-12">
          <div className="pointer-events-none absolute -right-24 -top-24 h-64 w-64 rounded-full
                          bg-lime/10 blur-3xl" />
          <div className="relative grid gap-8 lg:grid-cols-[1.15fr_1fr]">
            <div>
              <p className="font-display text-3xl">Nothing yet.</p>
              <p className="mt-2 max-w-md text-sm leading-relaxed text-muted">
                Search a garment, an occasion, or a colour. The catalog reads the public
                product feeds of every verified store, keeps only photos a try-on can use,
                and shows results as each store finishes.
              </p>
              <div className="mt-5 flex flex-wrap gap-2">
                {['wedding guest dress', 'navy linen shirt', 'silk saree', 'gym set',
                  'oversized tee', 'under 2000'].map(term => (
                  <button
                    key={term}
                    className="chip text-[11px]"
                    onClick={() => { setQuery(term); setFilters({ event: term }); void search(); }}
                  >
                    {term}
                  </button>
                ))}
              </div>
            </div>
            <div className="grid grid-cols-3 gap-3 self-center">
              {[['18', 'verified stores'], ['8', 'filters'], ['100%', 'real photos']].map(
                ([big, small]) => (
                  <div key={small} className="rounded-xl border border-line/70 bg-carbon/50 p-3">
                    <p className="font-display text-2xl text-lime">{big}</p>
                    <p className="mt-1 text-[10px] uppercase tracking-wider text-muted">{small}</p>
                  </div>
                ))}
            </div>
          </div>
        </div>
      )}

      {results.length > 0 && (
        <>
          <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4">
            {results.map((product, index) => (
              <ProductCard key={product.id} product={product} index={index} onSelect={select} />
            ))}
          </div>

          {report && report.total > results.length && (
            <div className="flex justify-center pt-2">
              <button className="btn-ghost" onClick={() => void search({ append: true, live: false })}>
                Load more · {report.total - results.length} remaining
              </button>
            </div>
          )}

          <p className="pt-2 text-[11px] leading-relaxed text-muted/70">{report?.notice}</p>
        </>
      )}
    </div>
  );
}

function SkeletonGrid() {
  return (
    <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4">
      {Array.from({ length: 8 }).map((_, index) => (
        <div key={index} className="overflow-hidden rounded-xl border border-line bg-panel">
          <div className="skeleton aspect-[3/4] w-full" />
          <div className="space-y-2 p-3">
            <div className="skeleton h-3 w-3/4" />
            <div className="skeleton h-3 w-1/2" />
          </div>
        </div>
      ))}
    </div>
  );
}

/** Export a compact summary used by the studio header when a product is chosen. */
export function useSelectedSummary(product: Product | null) {
  return useMemo(() => {
    if (!product) return null;
    return {
      title: product.title,
      swatch: colourFor(product.color_family),
      price: formatMoney(product.price, product.currency, product.currency_symbol),
      meta: [titleCase(product.category), product.brand, timeAgo(product.observed_at)]
        .filter(Boolean).join(' · '),
      quality: product.tryon_quality,
      qualityBar: qualityBar(product.tryon_quality),
      imageId: product.id,
      fetchImage: () => api.productImage(product.id),
    };
  }, [product]);
}
