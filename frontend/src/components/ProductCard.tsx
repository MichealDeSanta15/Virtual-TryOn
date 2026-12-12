import { motion } from 'framer-motion';
import { useEffect, useState } from 'react';
import { api, type Product } from '../lib/api';
import { colourFor, formatMoney, qualityBar, titleCase } from '../lib/format';
import { useStore } from '../lib/store';

interface Props { product: Product; index: number; onSelect: (p: Product) => void }

export function ProductCard({ product, index, onSelect }: Props) {
  const [url, setUrl] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  const favourites = useStore(s => s.favourites);
  const toggleFavourite = useStore(s => s.toggleFavourite);
  const notify = useStore(s => s.notify);

  const isFavourite = favourites.some(f => f.id === product.id);

  useEffect(() => {
    let alive = true;
    let objectUrl: string | null = null;
    // Thumbnails are authenticated, so they are fetched as blobs rather than
    // embedded as a token-bearing <img src>.
    api.productImage(product.id)
      .then(blob => {
        if (!alive) return;
        objectUrl = URL.createObjectURL(blob);
        setUrl(objectUrl);
      })
      .catch(() => alive && setFailed(true));
    return () => { alive = false; if (objectUrl) URL.revokeObjectURL(objectUrl); };
  }, [product.id]);

  const open = async () => {
    if (!product.tryon_supported) {
      notify('This listing is not a single mapped garment. Try another, or upload a photo in Studio.', 'error');
      return;
    }
    setBusy(true);
    try {
      await api.selectProduct(product.id);
      onSelect(product);
      notify('Garment selected — extract and review it in the Studio', 'ok');
    } catch (error) {
      notify(error instanceof Error ? error.message : 'Could not select this product', 'error');
    } finally {
      setBusy(false);
    }
  };

  const quality = product.tryon_quality;

  return (
    <motion.article
      initial={{ opacity: 0, y: 18 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ delay: Math.min(index * 0.045, 0.45), duration: 0.45, ease: [0.22, 1, 0.36, 1] }}
      className="group card-hover flex flex-col overflow-hidden rounded-xl border border-line bg-panel"
    >
      <div className="relative aspect-[3/4] overflow-hidden bg-[#efece2]">
        {url ? (
          <img
            src={url}
            alt={product.title}
            loading="lazy"
            className="h-full w-full object-contain transition-transform duration-500 group-hover:scale-[1.04]"
          />
        ) : (
          <div className="skeleton h-full w-full" aria-label={failed ? 'Photo unavailable' : 'Loading photo'} />
        )}

        {/* Freshness + source */}
        <div className="absolute left-2 top-2 flex flex-wrap gap-1">
          <span className="rounded-full bg-ink/75 px-2 py-0.5 text-[9px] font-medium
                           uppercase tracking-wider text-bone/90 backdrop-blur">
            {product.source_name || product.source}
          </span>
          {product.freshness === 'fetched_this_search' && (
            <span className="rounded-full bg-lime/90 px-2 py-0.5 text-[9px] font-bold uppercase text-ink">
              live
            </span>
          )}
        </div>

        <button
          onClick={e => { e.stopPropagation(); void toggleFavourite(product); }}
          aria-label={isFavourite ? 'Remove from favourites' : 'Save to favourites'}
          className="absolute right-2 top-2 grid h-8 w-8 place-items-center rounded-full
                     bg-ink/70 text-base backdrop-blur transition-colors hover:bg-ink"
        >
          <span className={isFavourite ? 'text-red-300' : 'text-bone/70'}>
            {isFavourite ? '♥' : '♡'}
          </span>
        </button>

        {product.discount_pct !== null && product.discount_pct !== undefined && product.discount_pct > 0 && (
          <span className="absolute bottom-2 left-2 rounded bg-ink/80 px-2 py-0.5 text-[10px]
                           font-bold text-lime backdrop-blur">
            −{Math.round(product.discount_pct)}%
          </span>
        )}

        {quality !== null && quality !== undefined && (
          <div className="absolute bottom-2 right-2 flex items-center gap-1 rounded-full
                          bg-ink/80 px-2 py-1 backdrop-blur" title="Photo suitability for try-on">
            <span className={`h-1 w-6 overflow-hidden rounded-full bg-line`}>
              <span className={`block h-full ${qualityBar(quality)}`}
                    style={{ width: `${Math.round(quality * 100)}%` }} />
            </span>
            <span className="font-mono text-[9px] text-bone/80">
              {Math.round(quality * 100)}
            </span>
          </div>
        )}
      </div>

      <div className="flex flex-1 flex-col gap-1.5 p-3">
        <div className="flex items-start gap-2">
          <span className="mt-1 h-3 w-3 shrink-0 rounded-full border border-line"
                style={{ background: colourFor(product.color_family) }}
                title={titleCase(product.color_family) || 'Colour not stated'} />
          <h3 className="line-clamp-2 text-[13px] font-medium leading-snug">{product.title}</h3>
        </div>
        <p className="truncate text-[11px] text-muted">{product.brand || 'Unbranded'}</p>

        <div className="mt-auto flex items-end justify-between gap-2 pt-1.5">
          <div>
            <p className="text-sm font-semibold text-lime">
              {formatMoney(product.price, product.currency, product.currency_symbol)}
              {product.price_approx && (
                <span className="ml-1 text-[10px] font-normal text-muted" title="Converted at a static reference rate">
                  ≈ {formatMoney(product.price_display, product.display_currency)}
                </span>
              )}
            </p>
            {product.compare_at && product.compare_at > (product.price ?? 0) && (
              <p className="text-[10px] text-muted line-through">
                {formatMoney(product.compare_at, product.currency, product.currency_symbol)}
              </p>
            )}
          </div>
          <button
            className="rounded-full bg-bone px-3 py-1.5 text-[11px] font-semibold text-ink
                       transition-all hover:bg-lime hover:shadow-[0_0_20px_-6px] hover:shadow-lime/70
                       disabled:opacity-40"
            onClick={() => void open()}
            disabled={busy || !product.tryon_supported}
            title={product.tryon_supported ? 'Use this garment' : 'Not a single mapped garment'}
          >
            {busy ? '…' : product.tryon_supported ? 'Wear it' : 'N/A'}
          </button>
        </div>

        <div className="flex flex-wrap gap-1 pt-1">
          {[product.category, product.fabric, product.pattern].filter(Boolean).slice(0, 3).map(tag => (
            <span key={String(tag)} className="rounded bg-carbon px-1.5 py-0.5 text-[9px] text-muted">
              {titleCase(String(tag))}
            </span>
          ))}
        </div>
      </div>
    </motion.article>
  );
}
