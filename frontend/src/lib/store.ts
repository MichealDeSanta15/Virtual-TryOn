import { create } from 'zustand';
import { api, auth, type Facets, type Product, type SearchPartial, type SearchReport, type SortKey, type SourceStatus } from '../lib/api';

export type Route = 'discover' | 'mirror' | 'studio' | 'lookbook';

export interface Filters {
  event: string;
  budget: string;
  sources: string[];
  category: string;
  color_family: string;
  pattern: string;
  fabric: string;
  gender: string;
  min_quality: number;
  min_discount: number;
  available_only: boolean;
  sort: SortKey;
  display_currency: string;
  live: boolean;
}

const DEFAULT_FILTERS: Filters = {
  event: '',
  budget: '',
  sources: [],
  category: '',
  color_family: '',
  pattern: '',
  fabric: '',
  gender: '',
  min_quality: 0,
  min_discount: 0,
  available_only: false,
  sort: 'relevance',
  display_currency: 'INR',
  live: true,
};

interface State {
  route: Route;
  paired: boolean;
  status: Record<string, unknown> | null;
  filters: Filters;
  results: Product[];
  facets: Facets | null;
  sources: SourceStatus[];
  report: SearchReport | null;
  searching: boolean;
  searchError: string | null;
  /** Products found so far while a live search is still streaming. */
  liveTotal: number;
  /** Number of stores the current search is reading, for a progress bar. */
  storesTotal: number;
  page: number;
  selected: Product | null;
  favourites: Product[];
  toast: { text: string; tone: 'info' | 'error' | 'ok' } | null;

  navigate: (route: Route) => void;
  pair: () => Promise<boolean>;
  setFilters: (patch: Partial<Filters>) => void;
  resetFilters: () => void;
  search: (opts?: { append?: boolean; live?: boolean }) => Promise<void>;
  select: (product: Product | null) => void;
  toggleFavourite: (product: Product) => Promise<void>;
  loadFavourites: () => Promise<void>;
  notify: (text: string, tone?: 'info' | 'error' | 'ok') => void;
  refreshStatus: () => Promise<void>;
}

let toastTimer: number | undefined;

/** True when this instance cannot scan storefronts and reads only its database. */
function hostedSavedOnly(status: Record<string, unknown> | null): boolean {
  const deployment = (status?.deployment ?? null) as { live_search?: boolean } | null;
  return deployment?.live_search === false;
}

export const useStore = create<State>((set, get) => ({
  route: 'discover',
  paired: !!auth.get(),
  status: null,
  filters: { ...DEFAULT_FILTERS },
  results: [],
  facets: null,
  sources: [],
  report: null,
  searching: false,
  searchError: null,
  liveTotal: 0,
  storesTotal: 0,
  page: 0,
  selected: null,
  favourites: [],
  toast: null,

  navigate: route => set({ route }),

  pair: async () => {
    try {
      const status = await api.status();
      set(state => ({ paired: true, status,
        filters: hostedSavedOnly(status) ? { ...state.filters, live: false } : state.filters }));
      await get().loadFavourites().catch(() => undefined);
      return true;
    } catch {
      set({ paired: false });
      return false;
    }
  },

  refreshStatus: async () => {
    try {
      const status = await api.status();
      set(state => ({ status, paired: true,
        filters: hostedSavedOnly(status) ? { ...state.filters, live: false } : state.filters }));
    } catch {
      set({ paired: false });
    }
  },

  setFilters: patch => set(state => ({ filters: { ...state.filters, ...patch }, page: 0 })),

  resetFilters: () => set({ filters: { ...DEFAULT_FILTERS }, page: 0 }),

  search: async ({ append = false, live } = {}) => {
    const { filters, page, results, searching } = get();
    if (searching) return;
    // Refinements (sort, a filter chip, another page) must read what was just
    // fetched. Only an explicit search re-scrapes the stores.
    const useLive = live === undefined ? filters.live : live;
    const offset = append ? (page + 1) * 24 : 0;
    set({ searching: true, searchError: null, liveTotal: append ? get().liveTotal : 0 });
    try {
      const { id } = await api.searchCatalog({
        event: filters.event,
        budget: filters.budget,
        sources: filters.sources,
        category: filters.category || undefined,
        color_family: filters.color_family || undefined,
        pattern: filters.pattern || undefined,
        fabric: filters.fabric || undefined,
        gender: filters.gender || undefined,
        min_quality: filters.min_quality || undefined,
        min_discount: filters.min_discount || undefined,
        available_only: filters.available_only,
        sort: filters.sort,
        limit: 24,
        offset,
        display_currency: filters.display_currency,
        live: useLive,
      });
      // Live search publishes a snapshot as each store finishes. Show those
      // products while the rest are still being read, instead of a blank page
      // and one spinner for the whole scrape.
      const report = await pollSearch(id, partial => {
        if (append) return;
        set(state => ({
          results: partial.products,
          sources: partial.sources?.length ? partial.sources : state.sources,
          liveTotal: partial.total ?? partial.products.length,
          storesTotal: partial.stores_total ?? state.storesTotal,
        }));
      });
      set({
        results: append ? [...results, ...report.products] : report.products,
        facets: report.facets,
        sources: report.sources,
        report,
        searching: false,
        liveTotal: report.total,
        storesTotal: report.sources.length,
        page: append ? page + 1 : 0,
      });
    } catch (error) {
      set({
        searching: false,
        searchError: error instanceof Error ? error.message : 'Search failed',
      });
    }
  },

  select: product => set({ selected: product, route: product ? 'studio' : get().route }),

  toggleFavourite: async product => {
    try {
      const { favourite } = await api.favourite(product.id);
      set(state => ({
        favourites: favourite
          ? [product, ...state.favourites.filter(p => p.id !== product.id)]
          : state.favourites.filter(p => p.id !== product.id),
        results: state.results.map(p => (p.id === product.id ? { ...p, favourite } : p)),
      }));
      get().notify(favourite ? 'Saved to favourites' : 'Removed from favourites', 'ok');
    } catch (error) {
      get().notify(error instanceof Error ? error.message : 'Could not save', 'error');
    }
  },

  loadFavourites: async () => {
    const { products } = await api.favourites();
    set({ favourites: products });
  },

  notify: (text, tone = 'info') => {
    set({ toast: { text, tone } });
    window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(() => set({ toast: null }), 5200);
  },
}));

async function pollSearch(
  id: string,
  onPartial?: (partial: SearchPartial) => void,
  retries = 0,
): Promise<SearchReport> {
  const job = await api.searchStatus(id);
  if (job.state === 'done') return job.result as unknown as SearchReport;
  if (job.state === 'failed' || job.state === 'cancelled') {
    throw new Error(job.error || 'Search cancelled');
  }
  if (job.partial && onPartial) onPartial(job.partial as SearchPartial);
  if (retries > 300) throw new Error('Search is taking unusually long. Check the server log.');
  await new Promise(resolve => setTimeout(resolve, 700));
  return pollSearch(id, onPartial, retries + 1);
}
