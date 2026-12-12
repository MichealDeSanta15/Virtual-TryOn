import { AnimatePresence, motion } from 'framer-motion';
import { useEffect, useMemo, useState } from 'react';
import { api, type Look, type Product } from '../lib/api';
import { colourFor, formatMoney, timeAgo, titleCase } from '../lib/format';
import { useStore } from '../lib/store';

type Tab = 'looks' | 'favourites';

export function Lookbook() {
  const [tab, setTab] = useState<Tab>('looks');
  const [looks, setLooks] = useState<Look[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const favourites = useStore(s => s.favourites);
  const loadFavourites = useStore(s => s.loadFavourites);
  const select = useStore(s => s.select);
  const toggleFavourite = useStore(s => s.toggleFavourite);
  const notify = useStore(s => s.notify);
  const navigate = useStore(s => s.navigate);

  const refresh = async () => {
    setLoading(true);
    setError('');
    try {
      const [{ looks: rows }] = await Promise.all([api.looks(), loadFavourites()]);
      setLooks(rows);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not load your lookbook');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => { void refresh(); /* eslint-disable-next-line */ }, []);

  const remove = async (look: Look) => {
    try {
      await api.deleteLook(look.id);
      setLooks(current => current.filter(item => item.id !== look.id));
      notify('Look deleted', 'ok');
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Could not delete that look', 'error');
    }
  };

  const counts = useMemo(
    () => ({ looks: looks.length, favourites: favourites.length }),
    [looks.length, favourites.length],
  );

  return (
    <div className="space-y-6">
      <header>
        <p className="eyebrow">Saved</p>
        <h1 className="mt-2 font-display text-4xl leading-none sm:text-5xl">The lookbook.</h1>
        <p className="mt-2 max-w-xl text-sm text-muted">
          Renders you kept and pieces you liked. Everything lives in the local database on
          this machine — nothing is synced to a cloud account.
        </p>
      </header>

      <div className="flex gap-2 border-b border-line pb-3" role="tablist">
        {([['looks', `Looks · ${counts.looks}`], ['favourites', `Favourites · ${counts.favourites}`]] as const)
          .map(([id, label]) => (
            <button
              key={id}
              role="tab"
              aria-selected={tab === id}
              onClick={() => setTab(id)}
              className={`relative rounded-full px-4 py-1.5 text-sm transition-colors
                ${tab === id ? 'text-ink' : 'text-muted hover:text-bone'}`}
            >
              {tab === id && (
                <motion.span layoutId="lookbook-pill"
                             className="absolute inset-0 -z-10 rounded-full bg-lime"
                             transition={{ type: 'spring', stiffness: 380, damping: 32 }} />
              )}
              {label}
            </button>
          ))}
      </div>

      {error && (
        <div className="rounded-xl border border-red-500/40 bg-red-950/40 p-4 text-sm text-red-100"
             role="alert">
          {error}
        </div>
      )}

      {loading && <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4">
        {Array.from({ length: 4 }).map((_, index) => (
          <div key={index} className="skeleton aspect-[3/4] rounded-xl" />
        ))}
      </div>}

      <AnimatePresence mode="wait">
        {!loading && tab === 'looks' && (
          <motion.div key="looks" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}>
            {looks.length === 0 ? (
              <Empty title="No renders yet"
                     body="Generate a try-on in the Studio and save it here to build your lookbook."
                     action={<>
                       <button className="btn-primary" onClick={() => navigate('studio')}>
                         Open the Studio
                       </button>
                       <button className="btn-ghost" onClick={() => navigate('discover')}>
                         Find a garment
                       </button>
                     </>} />
            ) : (
              <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4">
                {looks.map(look => (
                  <LookCard key={look.id} look={look} onDelete={() => void remove(look)} />
                ))}
              </div>
            )}
          </motion.div>
        )}

        {!loading && tab === 'favourites' && (
          <motion.div key="favourites" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}>
            {favourites.length === 0 ? (
              <Empty title="Nothing saved yet"
                     body="Tap the heart on any product in Discover to keep it for later."
                     action={
                       <button className="btn-primary" onClick={() => navigate('discover')}>
                         Browse Discover
                       </button>
                     } />
            ) : (
              <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4">
                {favourites.map(product => (
                  <FavouriteCard key={product.id} product={product}
                                 onWear={() => select(product)}
                                 onRemove={() => void toggleFavourite(product)} />
                ))}
              </div>
            )}
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

function Empty({ title, body, action }: {
  title: string; body: string; action?: React.ReactNode;
}) {
  return (
    <div className="relative overflow-hidden rounded-2xl border border-line bg-panel/40 p-10 text-center">
      <div className="pointer-events-none absolute -top-24 left-1/2 h-56 w-56 -translate-x-1/2
                      rounded-full bg-lime/10 blur-3xl" />
      <p className="relative font-display text-3xl">{title}</p>
      <p className="relative mx-auto mt-2 max-w-sm text-sm leading-relaxed text-muted">{body}</p>
      {action && (
        <div className="relative mt-5 flex flex-wrap justify-center gap-2">{action}</div>
      )}
    </div>
  );
}

function LookCard({ look, onDelete }: { look: Look; onDelete: () => void }) {
  const [url, setUrl] = useState<string | null>(null);

  useEffect(() => {
    if (!look.result_path) return;
    let alive = true;
    let objectUrl: string | null = null;
    api.asset(look.result_path)
      .then(blob => {
        if (!alive) return;
        objectUrl = URL.createObjectURL(blob);
        setUrl(objectUrl);
      })
      .catch(() => undefined);
    return () => { alive = false; if (objectUrl) URL.revokeObjectURL(objectUrl); };
  }, [look.result_path]);

  return (
    <motion.article
      layout
      initial={{ opacity: 0, y: 14 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, scale: 0.96 }}
      className="group overflow-hidden rounded-xl border border-line bg-panel"
    >
      <div className="relative aspect-[3/4] bg-carbon">
        {url ? (
          <img src={url} alt={look.name} className="h-full w-full object-cover" />
        ) : (
          <div className="skeleton h-full w-full" />
        )}
        <button
          onClick={onDelete}
          aria-label={`Delete ${look.name}`}
          className="absolute right-2 top-2 grid h-7 w-7 place-items-center rounded-full
                     bg-ink/75 text-xs text-bone/80 opacity-0 backdrop-blur transition-opacity
                     group-hover:opacity-100 focus:opacity-100 hover:text-red-300"
        >
          ✕
        </button>
      </div>
      <div className="space-y-1 p-3">
        <p className="truncate text-[13px] font-medium">{look.name}</p>
        <p className="font-mono text-[10px] text-muted">
          {[titleCase(look.category), look.preset, look.seed !== null ? `seed ${look.seed}` : null]
            .filter(Boolean).join(' · ')}
        </p>
        <p className="text-[10px] text-muted/60">{timeAgo(look.created_at)}</p>
      </div>
    </motion.article>
  );
}

function FavouriteCard({ product, onWear, onRemove }: {
  product: Product; onWear: () => void; onRemove: () => void;
}) {
  const [url, setUrl] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    let objectUrl: string | null = null;
    api.productImage(product.id)
      .then(blob => {
        if (!alive) return;
        objectUrl = URL.createObjectURL(blob);
        setUrl(objectUrl);
      })
      .catch(() => undefined);
    return () => { alive = false; if (objectUrl) URL.revokeObjectURL(objectUrl); };
  }, [product.id]);

  return (
    <motion.article
      layout
      initial={{ opacity: 0, y: 14 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, scale: 0.96 }}
      className="group overflow-hidden rounded-xl border border-line bg-panel"
    >
      <div className="relative aspect-[3/4] bg-[#efece2]">
        {url ? (
          <img src={url} alt={product.title}
               className="h-full w-full object-contain transition-transform duration-500
                          group-hover:scale-[1.03]" />
        ) : (
          <div className="skeleton h-full w-full" />
        )}
        <button
          onClick={onRemove}
          aria-label="Remove from favourites"
          className="absolute right-2 top-2 grid h-8 w-8 place-items-center rounded-full
                     bg-ink/70 text-base backdrop-blur transition-colors hover:bg-ink"
        >
          <span className="text-red-300">♥</span>
        </button>
        <span
          className="absolute bottom-2 left-2 h-4 w-4 rounded-full border border-white/40"
          style={{ background: colourFor(product.color_family) }}
          title={titleCase(product.color_family) || 'Colour not stated'}
        />
      </div>
      <div className="space-y-1.5 p-3">
        <p className="line-clamp-2 text-[13px] font-medium leading-snug">{product.title}</p>
        <p className="truncate text-[11px] text-muted">{product.brand || product.source_name}</p>
        <div className="flex items-center justify-between gap-2 pt-1">
          <span className="text-xs font-semibold text-lime">
            {formatMoney(product.price, product.currency, product.currency_symbol)}
          </span>
          <button
            className="rounded-full bg-bone px-3 py-1 text-[11px] font-semibold text-ink
                       transition-colors hover:bg-lime disabled:opacity-40"
            onClick={onWear}
            disabled={!product.tryon_supported}
          >
            {product.tryon_supported ? 'Wear it' : 'N/A'}
          </button>
        </div>
      </div>
    </motion.article>
  );
}
