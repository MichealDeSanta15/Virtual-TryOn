import { create } from 'zustand';
import { api, auth, type Facets, type Product, type SearchReport, type SortKey, type SourceStatus } from '../lib/api';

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
  page: number;
  selected: Product | null;
  favourites: Product[];
  toast: { text: string; tone: 'info' | 'error' | 'ok' } | null;

  navigate: (route: Route) => void;
  pair: () => Promise<boolean>;
  setFilters: (patch: Partial<Filters>) => void;
  resetFilters: () => void;
  search: (opts?: { append?: boolean }) => Promise<void>;
  select: (product: Product | null) => void;
  toggleFavourite: (product: Product) => Promise<void>;
  loadFavourites: () => Promise<void>;
  notify: (text: string, tone?: 'info' | 'error' | 'ok') => void;
  refreshStatus: () => Promise<void>;
}

let toastTimer: number | undefined;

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
  page: 0,
  selected: null,
  favourites: [],
  toast: null,

  navigate: route => set({ route }),

  pair: async () => {
    try {
      const status = await api.status();
      set({ paired: true, status });
      await get().loadFavourites().catch(() => undefined);
      return true;
    } catch {
      set({ paired: false });
      return false;
    }
  },

  refreshStatus: async () => {
    try {
      set({ status: await api.status(), paired: true });
    } catch {
      set({ paired: false });
    }
  },

  setFilters: patch => set(state => ({ filters: { ...state.filters, ...patch }, page: 0 })),

  resetFilters: () => set({ filters: { ...DEFAULT_FILTERS }, page: 0 }),

  search: async ({ append = false } = {}) => {
    const { filters, page, results, searching } = get();
    if (searching) return;
    const offset = append ? (page + 1) * 24 : 0;
    set({ searching: true, searchError: null });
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
        live: filters.live,
      });
      const report = await pollSearch(id);
      set({
        results: append ? [...results, ...report.products] : report.products,
        facets: report.facets,
        sources: report.sources,
        report,
        searching: false,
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

async function pollSearch(id: string, retries = 0): Promise<SearchReport> {
  const job = await api.searchStatus(id);
  if (job.state === 'done') return job.result as unknown as SearchReport;
  if (job.state === 'failed' || job.state === 'cancelled') {
    throw new Error(job.error || 'Search cancelled');
  }
  if (retries > 200) throw new Error('Search is taking unusually long. Check the server log.');
  await new Promise(resolve => setTimeout(resolve, 900));
  return pollSearch(id, retries + 1);
}
