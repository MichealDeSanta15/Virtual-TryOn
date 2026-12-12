import { useState } from 'react';
import type { Facets } from '../lib/api';
import { colourFor, titleCase } from '../lib/format';
import { useStore, type Filters } from '../lib/store';

const PRICE_BANDS = [
  { label: 'Under ₹1,000', value: 'under 1000' },
  { label: '₹1,000 – 2,500', value: '1000-2500' },
  { label: '₹2,500 – 5,000', value: '2500-5000' },
  { label: '₹5,000 – 10,000', value: '5000-10000' },
  { label: '₹10,000+', value: 'above 10000' },
];

interface Props { facets: Facets | null; onApply: () => void }

export function FilterRail({ facets, onApply }: Props) {
  const filters = useStore(s => s.filters);
  const setFilters = useStore(s => s.setFilters);
  const resetFilters = useStore(s => s.resetFilters);
  const [customBudget, setCustomBudget] = useState(filters.budget);

  const toggleSource = (slug: string) => {
    const next = filters.sources.includes(slug)
      ? filters.sources.filter(s => s !== slug)
      : [...filters.sources, slug];
    setFilters({ sources: next });
  };

  const pick = <K extends keyof Filters>(key: K, value: Filters[K]) => {
    setFilters({ [key]: filters[key] === value ? ('' as Filters[K]) : value } as Partial<Filters>);
  };

  return (
    <div className="rounded-xl border border-line bg-panel/60 p-5">
      <div className="grid gap-6 lg:grid-cols-[1.1fr_1fr_1fr]">
        {/* Sources */}
        <section>
          <h3 className="label">Stores</h3>
          <div className="flex flex-wrap gap-1.5">
            {facets?.source?.length
              ? facets.source.map(item => (
                  <button
                    key={item.value}
                    className={`chip ${filters.sources.includes(item.value) ? 'chip-on' : ''}`}
                    onClick={() => toggleSource(item.value)}
                  >
                    {item.label || titleCase(item.value)}
                    <span className="ml-1 text-[10px] opacity-60">{item.count}</span>
                  </button>
                ))
              : <p className="text-xs text-muted">Search once to see which stores have matches.</p>}
          </div>
          {filters.sources.length > 0 && (
            <button className="mt-2 text-[11px] text-lime/80 hover:text-lime"
                    onClick={() => setFilters({ sources: [] })}>
              Clear stores
            </button>
          )}
        </section>

        {/* Category / colour / material */}
        <section className="space-y-4">
          <div>
            <h3 className="label">Category</h3>
            <div className="flex flex-wrap gap-1.5">
              {(facets?.category?.length ? facets.category : []).map(item => (
                <button key={item.value}
                        className={`chip ${filters.category === item.value ? 'chip-on' : ''}`}
                        onClick={() => pick('category', item.value)}>
                  {titleCase(item.value)}
                  <span className="ml-1 text-[10px] opacity-60">{item.count}</span>
                </button>
              ))}
              {!facets?.category?.length && (
                <p className="text-xs text-muted">Categories appear after a search.</p>
              )}
            </div>
          </div>

          <div>
            <h3 className="label">Colour family</h3>
            <div className="flex flex-wrap gap-2">
              {(facets?.color_family?.length ? facets.color_family : []).map(item => (
                <button
                  key={item.value}
                  title={`${titleCase(item.value)} (${item.count})`}
                  aria-label={`Colour ${item.value}`}
                  className={`h-6 w-6 rounded-full border-2 transition-transform hover:scale-110
                    ${filters.color_family === item.value ? 'border-lime scale-110' : 'border-line'}`}
                  style={{ background: colourFor(item.value) }}
                  onClick={() => pick('color_family', item.value)}
                />
              ))}
              {!facets?.color_family?.length && <p className="text-xs text-muted">No colour data yet.</p>}
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <h3 className="label">Material</h3>
              <select className="field text-xs" value={filters.fabric}
                      onChange={e => setFilters({ fabric: e.target.value })}>
                <option value="">Any</option>
                {(facets?.fabric?.length ? facets.fabric : []).map(item => (
                  <option key={item.value} value={item.value}>
                    {titleCase(item.value)} ({item.count})
                  </option>
                ))}
              </select>
            </div>
            <div>
              <h3 className="label">Pattern</h3>
              <select className="field text-xs" value={filters.pattern}
                      onChange={e => setFilters({ pattern: e.target.value })}>
                <option value="">Any</option>
                {(facets?.pattern?.length ? facets.pattern : []).map(item => (
                  <option key={item.value} value={item.value}>
                    {titleCase(item.value)} ({item.count})
                  </option>
                ))}
              </select>
            </div>
          </div>
        </section>

        {/* Budget + quality */}
        <section className="space-y-4">
          <div>
            <h3 className="label">Budget (INR)</h3>
            <div className="flex flex-wrap gap-1.5">
              {PRICE_BANDS.map(band => (
                <button key={band.value}
                        className={`chip ${filters.budget === band.value ? 'chip-on' : ''}`}
                        onClick={() => {
                          setFilters({ budget: filters.budget === band.value ? '' : band.value });
                          setCustomBudget(filters.budget === band.value ? '' : band.value);
                        }}>
                  {band.label}
                </button>
              ))}
            </div>
            <div className="mt-2 flex gap-2">
              <input
                className="field h-9 text-xs"
                placeholder="custom: 1500-5000"
                value={customBudget}
                onChange={e => setCustomBudget(e.target.value)}
                onKeyDown={e => { if (e.key === 'Enter') setFilters({ budget: customBudget }); }}
              />
              <button className="btn-ghost h-9 px-3 text-xs"
                      onClick={() => setFilters({ budget: customBudget })}>
                Set
              </button>
            </div>
          </div>

          <div>
            <h3 className="label">
              Try-on suitability ≥ {Math.round(filters.min_quality * 100)}%
            </h3>
            <input
              type="range" min={0} max={0.9} step={0.05}
              value={filters.min_quality}
              className="w-full accent-lime"
              onChange={e => setFilters({ min_quality: Number(e.target.value) })}
            />
            <p className="mt-1 text-[10px] leading-relaxed text-muted/80">
              Filters out product photos with busy backgrounds, cropped hems, or a model
              covering the garment — the usual reasons a render fails.
            </p>
          </div>

          <div className="grid grid-cols-2 gap-2 text-xs">
            <label className="flex items-center gap-2 text-muted">
              <input type="checkbox" className="h-4 w-4 accent-lime"
                     checked={filters.available_only}
                     onChange={e => setFilters({ available_only: e.target.checked })} />
              In stock
            </label>
            <div>
              <select className="field h-9 text-xs" value={filters.gender}
                      onChange={e => setFilters({ gender: e.target.value })}>
                <option value="">Any gender</option>
                {['women', 'men', 'unisex', 'kids'].map(value => (
                  <option key={value} value={value}>{titleCase(value)}</option>
                ))}
              </select>
            </div>
          </div>
        </section>
      </div>

      <div className="mt-5 flex items-center justify-between border-t border-line/70 pt-4">
        <button className="text-[11px] text-muted hover:text-bone" onClick={() => {
          resetFilters(); setCustomBudget('');
        }}>
          Reset all filters
        </button>
        <button className="btn-primary px-6" onClick={onApply}>Apply & search</button>
      </div>
    </div>
  );
}
