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
  const results = useStore(s => s.results);
  const report = useStore(s => s.report);
  const facets = useStore(s => s.facets);
  const sources = useStore(s => s.sources);
  const searching = useStore(s => s.searching);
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

  const activeCount = useMemo(() => {
    let count = 0;
    if (filters.budget) count++;
    if (filters.sources.length) count++;
    if (filters.category) count++;
    if (filters.color_family) count++;
    if (filters.pattern) count++;
    if (filters.fabric) count++;
    if (filters.gender) count++;
    if (filters.min_quality > 0) count++;
    if (filters.min_discount > 0) count++;
    if (filters.available_only) count++;
    return count;
  }, [filters]);

  const submit = () => {
    setFilters({ event: query.trim() });
    void search();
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
              <span className="text-bone">
                {report ? Math.max(0, (report.sources_available?.length ?? 1) - 1) : 18}
              </span>{' '}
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
          </div>

          <div className="glass hidden self-end rounded-xl p-5 lg:block">
            <div className="flex items-baseline justify-between">
              <span className="eyebrow">This search</span>
              <span className="font-mono text-[10px] text-muted">
                {report?.mode === 'live' ? 'LIVE FETCH' : 'SAVED ONLY'}
              </span>
            </div>
            <p className="mt-2 font-display text-4xl">{report?.total ?? 0}</p>
            <p className="text-xs text-muted">products with validated photos</p>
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
              void search();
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
            onChange={e => { setFilters({ display_currency: e.target.value }); void search(); }}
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

      <AnimatePresence initial={false}>
        {showFilters && (
          <motion.div
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: 'auto', opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            className="overflow-hidden"
          >
            <FilterRail facets={facets} onApply={submit} />
          </motion.div>
        )}
      </AnimatePresence>

      {/* ── Sources ──────────────────────────────────────────────────── */}
      <SourceStrip sources={sources} searching={searching} />

      {/* ── Results ──────────────────────────────────────────────────── */}
      {error && (
        <div className="rounded-xl border border-red-500/40 bg-red-950/40 p-4 text-sm text-red-100"
             role="alert">
          {error}
        </div>
      )}

      {searching && results.length === 0 && <SkeletonGrid />}

      {!searching && results.length === 0 && !error && (
        <div className="rounded-2xl border border-line bg-panel/40 p-10 text-center">
          <p className="font-display text-3xl">Nothing yet.</p>
          <p className="mx-auto mt-2 max-w-md text-sm text-muted">
            Type what you want and hit search. Live search reads the public product feeds of
            each store and downloads real photos — it can take a minute on a cold start.
          </p>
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
              <button className="btn-ghost" onClick={() => void search({ append: true })}>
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
