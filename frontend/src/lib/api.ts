/** Typed client for the local FastAPI service. Bearer token only, never in a URL. */

export interface Product {
  id: number;
  title: string;
  brand: string | null;
  price: number | null;
  currency: string;
  category: string | null;
  color: string | null;
  occasion: string | null;
  source: string;
  source_name: string;
  source_url: string;
  image_url: string | null;
  observed_at: string | null;
  freshness: 'fetched_this_search' | 'saved_observation' | null;
  price_note: string | null;
  tryon_category: string | null;
  tryon_supported: boolean;
  quality_note: string | null;
  price_inr: number | null;
  compare_at: number | null;
  discount_pct: number | null;
  available: boolean | null;
  color_family: string | null;
  pattern: string | null;
  fabric: string | null;
  sleeve: string | null;
  neckline: string | null;
  fit: string | null;
  gender: string | null;
  tryon_quality: number | null;
  quality_label: string | null;
  currency_symbol: string;
  price_display: number | null;
  display_currency: string;
  price_approx: boolean;
  favourite?: boolean;
}

export interface SourceStatus {
  source: string;
  name?: string;
  status: string;
  message: string;
  found?: number;
  usable?: number;
  scanned?: number;
  pages?: number;
  checked_at?: string | null;
  currency?: string;
}

export interface FacetValue { value: string; count: number; label?: string }

export interface Facets {
  source?: FacetValue[];
  category?: FacetValue[];
  color_family?: FacetValue[];
  pattern?: FacetValue[];
  fabric?: FacetValue[];
  sleeve?: FacetValue[];
  neckline?: FacetValue[];
  gender?: FacetValue[];
  brand?: FacetValue[];
  occasion?: FacetValue[];
  price_range: { min: number | null; max: number | null };
  total: number;
}

export interface SourceMeta {
  slug: string; name: string; currency: string | null;
  country: string | null; verified_at: string | null; notes: string;
}

export interface CatalogMeta {
  sources: SourceMeta[];
  currencies: string[];
  fx: { base: string; rates: Record<string, number>; updated: string; approx: boolean; note: string };
  colors: string[];
  patterns: string[];
  fabrics: string[];
  sleeves: string[];
  necklines: string[];
  fits: string[];
  genders: string[];
  categories: string[];
  sorts: { value: string; label: string }[];
}

export interface SearchReport {
  products: Product[];
  sources: SourceStatus[];
  used_live: boolean;
  mode: 'live' | 'local_cache';
  message: string;
  total: number;
  offset: number;
  limit: number;
  sort: string;
  facets: Facets;
  fx: CatalogMeta['fx'];
  sources_available: SourceMeta[];
  notice: string;
  completed_at: string;
}

export interface SearchPartial {
  products: Product[];
  total: number;
  sources: SourceStatus[];
  stores_total?: number;
  used_live?: boolean;
  mode?: 'live' | 'local_cache';
  query?: string;
  message?: string;
}

export interface StepProgress { step: number; total: number }

export interface Job {
  id: string;
  state: string;
  submitted: number;
  started: number | null;
  finished: number | null;
  error: string | null;
  cancel_requested: boolean;
  /** Live snapshot while a job is still running (catalog search or denoising). */
  partial?: SearchPartial | StepProgress | null;
  result?: {
    image: string; mask: string; raw: string; preparation?: string | null;
    parsing?: string | null; condition?: string | null;
    metrics: Record<string, unknown>;
  };
}

export type SortKey = 'relevance' | 'quality' | 'price_asc' | 'price_desc'
  | 'discount' | 'newest' | 'brand';

export interface SearchParams {
  event?: string;
  budget?: string;
  sources?: string[];
  brand?: string;
  category?: string;
  color_family?: string;
  pattern?: string;
  fabric?: string;
  sleeve?: string;
  fit?: string;
  gender?: string;
  min_quality?: number;
  min_discount?: number;
  available_only?: boolean;
  sort?: SortKey;
  limit?: number;
  offset?: number;
  display_currency?: string;
  live?: boolean;
}

const TOKEN_KEY = 'form.token';

export const auth = {
  get: () => sessionStorage.getItem(TOKEN_KEY) || '',
  set: (t: string) => sessionStorage.setItem(TOKEN_KEY, t.trim()),
  clear: () => sessionStorage.removeItem(TOKEN_KEY),
};

export interface Account {
  id: string;
  email: string;
  name: string;
  google?: boolean;
}

/** Who the current bearer token belongs to, as the server sees it. */
export interface Identity {
  kind: 'operator' | 'user';
  email: string | null;
  name: string;
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  const token = auth.get();
  if (token) headers.set('Authorization', `Bearer ${token}`);
  if (init.body && !(init.body instanceof FormData)) {
    headers.set('Content-Type', 'application/json');
  }
  const response = await fetch(path, { ...init, headers });
  if (!response.ok) {
    let detail = response.statusText;
    try {
      const body = await response.json();
      detail = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail);
    } catch { /* non-JSON error body */ }
    throw new ApiError(response.status, detail);
  }
  if (response.status === 204) return null as T;
  const type = response.headers.get('content-type') || '';
  return (type.includes('json') ? response.json() : response.blob()) as Promise<T>;
}

export const api = {
  status: () => request<Record<string, unknown>>('/api/status'),
  meta: () => request<CatalogMeta>('/api/catalog/meta'),

  // ── Accounts ─────────────────────────────────────────────────────────
  // The token these return is the only credential the browser ever holds; it is
  // kept in sessionStorage by the caller, never in a URL or a cookie.
  register: (email: string, password: string, name?: string) =>
    request<{ token: string; user: Account }>('/api/auth/register', {
      method: 'POST', body: JSON.stringify({ email, password, name }),
    }),
  // What the server allows before we hold any credential. `/api/status` is
  // authenticated, so a signed-out browser has to ask this separately.
  login: (email: string, password: string) =>
    request<{ token: string; user: Account }>('/api/auth/login', {
      method: 'POST', body: JSON.stringify({ email, password }),
    }),
  authConfig: () =>
    request<{ signup: boolean; min_password: number; session_days: number;
              google: boolean }>('/api/auth/config'),
  // Google sign-in is a redirect flow; the callback hands back a one-time code.
  googleStartUrl: () => '/api/auth/google/start',
  oauthExchange: (code: string) =>
    request<{ token: string; user: Account }>('/api/auth/oauth/exchange', {
      method: 'POST', body: JSON.stringify({ code }),
    }),
  logout: () => request<{ status: string }>('/api/auth/logout', { method: 'POST' }),
  me: () => request<Identity & { limits: Record<string, number> | null }>('/api/auth/me'),
  changePassword: (current: string, next: string) =>
    request<{ status: string }>('/api/auth/password', {
      method: 'POST', body: JSON.stringify({ current, next }),
    }),

  searchCatalog: (body: SearchParams) =>
    request<{ id: string }>('/api/catalog/search', {
      method: 'POST', body: JSON.stringify(body),
    }),
  searchStatus: (id: string) => request<Job>(`/api/catalog/search/${id}`),
  featured: (limit = 8) =>
    request<{ products: Product[] }>(`/api/catalog/featured?limit=${limit}`),
  facets: (params: Partial<SearchParams>) => {
    const query = new URLSearchParams();
    for (const [key, value] of Object.entries(params)) {
      if (value === undefined || value === null || value === '') continue;
      query.set(key, Array.isArray(value) ? value.join(',') : String(value));
    }
    return request<Facets>(`/api/catalog/facets?${query}`);
  },
  productImage: (id: number) => request<Blob>(`/api/catalog/products/${id}/image`),
  selectProduct: (id: number) =>
    request<{ garment: string; category: string; product: Product }>(
      `/api/catalog/products/${id}/select`, { method: 'POST' }),
  favourite: (id: number, note?: string) =>
    request<{ product_id: number; favourite: boolean }>(
      `/api/catalog/products/${id}/favourite`,
      { method: 'POST', body: JSON.stringify({ note: note ?? null }) }),
  favourites: () => request<{ products: Product[] }>('/api/catalog/favourites'),

  upload: async (blob: Blob, mask = false) => {
    const form = new FormData();
    form.append('file', blob, 'image.png');
    return request<{ id: string }>(`/api/assets?mask=${mask}`, { method: 'POST', body: form });
  },
  asset: (key: string) => request<Blob>(`/api/assets/${key}`),

  prepareGarment: (garment: string, category: string, mask?: string) =>
    request<{ id: string }>('/api/garments/prepare', {
      method: 'POST', body: JSON.stringify({ garment, category, mask: mask ?? null }),
    }),
  prepareStatus: (id: string) => request<Job>(`/api/garments/prepare/${id}`),

  autoMask: (body: {
    person: string; category: string; profile?: string;
    hem_fraction?: number; flare?: number; sleeves?: boolean;
  }) => request<{ mask: string; parsing: string }>('/api/mask', {
    method: 'POST', body: JSON.stringify(body),
  }),

  generate: (body: {
    person: string; garment: string; mask?: string | null; category: string;
    preset: string; seed: number; preparation?: string | null; garment_reviewed?: boolean;
  }) => request<{ id: string }>('/api/jobs', {
    method: 'POST', body: JSON.stringify(body),
  }),
  job: (id: string) => request<Job>(`/api/jobs/${id}`),
  cancel: (id: string) => request<{ status: string }>(`/api/jobs/${id}`, { method: 'DELETE' }),

  cameraOpen: (source: string) =>
    request<{ status: string }>('/api/camera/open', {
      method: 'POST', body: JSON.stringify({ source }),
    }),
  cameraClose: () => request<{ status: string }>('/api/camera/close', { method: 'POST' }),
  cameraCapture: () => request<{ id: string }>('/api/camera/capture', { method: 'POST' }),

  looks: () => request<{ looks: Look[] }>('/api/looks'),
  saveLook: (body: Partial<Look>) =>
    request<{ id: number }>('/api/looks', { method: 'POST', body: JSON.stringify(body) }),
  deleteLook: (id: number) =>
    request<{ status: string }>(`/api/looks/${id}`, { method: 'DELETE' }),
  clearSession: () =>
    request<{ status: string }>('/api/session', { method: 'DELETE' }),
};

export interface Look {
  id: number;
  name: string;
  person_path: string | null;
  result_path: string | null;
  garment_path: string | null;
  product_id: number | null;
  category: string | null;
  preset: string | null;
  seed: number | null;
  metrics: Record<string, unknown> | null;
  created_at: string;
}
