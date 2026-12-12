import {
  AnimatePresence, motion, useMotionValueEvent, useScroll, useSpring, useTransform,
} from 'framer-motion';
import { useEffect, useRef, useState } from 'react';
import { api, type Product } from '../lib/api';
import { garmentCutout, type Cutout } from '../lib/cutout';
import { colourFor, formatMoney, timeAgo, titleCase } from '../lib/format';
import { useStore } from '../lib/store';

/** Shopify vendors are often placeholders like "STUDIO"; do not headline those. */
const GENERIC_VENDOR = new Set(['studio', 'unbranded', 'n/a', 'na', 'none', '']);

/**
 * Scroll-driven runway.
 *
 * A tall section pins one viewport, and scrolling through it swaps the garment
 * on the stand. Only saved products are used — opening the page never starts a
 * scrape — and each is cut out of its white studio background so it floats on
 * the dark section instead of arriving as a white card.
 *
 * The swap is driven by scroll position, not a timer, so it is scrubbable in
 * both directions and works with a trackpad, wheel or keyboard.
 */
export function Runway() {
  const [items, setItems] = useState<Product[]>([]);
  const [cuts, setCuts] = useState<Record<number, Cutout>>({});
  const [active, setActive] = useState(0);
  const [loaded, setLoaded] = useState(false);
  const select = useStore(s => s.select);
  const sectionRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let alive = true;
    api.featured(6)
      .then(async ({ products }) => {
        if (!alive) return;
        setItems(products);
        setLoaded(true);
        await Promise.all(products.map(async product => {
          try {
            const blob = await api.productImage(product.id);
            const cut = await garmentCutout(product.id, blob);
            if (alive) setCuts(current => ({ ...current, [product.id]: cut }));
          } catch {
            // A missing photo falls back to the plain card, not an empty slot.
          }
        }));
      })
      .catch(() => alive && setLoaded(true));
    return () => { alive = false; };
  }, []);

  const { scrollYProgress } = useScroll({
    target: sectionRef,
    offset: ['start start', 'end end'],
  });
  const smooth = useSpring(scrollYProgress, { stiffness: 120, damping: 28, mass: 0.35 });
  const index = useTransform(smooth, value => {
    if (items.length < 2) return 0;
    return Math.min(items.length - 1, Math.max(0, Math.floor(value * items.length)));
  });
  useMotionValueEvent(index, 'change', value => {
    if (Number.isFinite(value)) setActive(value);
  });

  const tilt = useTransform(smooth, [0, 1], [-8, 8]);
  const drift = useTransform(smooth, [0, 1], [26, -26]);
  const progressWidth = useTransform(smooth, value => `${Math.round(value * 100)}%`);

  const product = items[active];
  const cut = product ? cuts[product.id] : undefined;
  const glow = colourFor(product?.color_family ?? null);
  const brandLabel = product?.brand
    && !GENERIC_VENDOR.has(product.brand.trim().toLowerCase()) ? product.brand : null;

  const jumpTo = (target: number) => {
    const section = sectionRef.current;
    if (!section) return;
    const span = section.offsetHeight - window.innerHeight;
    const ratio = items.length > 1 ? target / (items.length - 1) : 0;
    window.scrollTo({ top: section.offsetTop + span * ratio, behavior: 'smooth' });
  };

  return (
    <section
      ref={sectionRef}
      className={`relative ${items.length ? 'h-[300vh]' : 'h-[52vh]'}`}
      aria-label="Scroll through the collection"
    >
      <div className="sticky top-16 flex h-[calc(100vh-4rem)] items-center overflow-hidden">
        {/* Colour field follows the active garment. */}
        <motion.div
          aria-hidden="true"
          className="pointer-events-none absolute inset-0"
          animate={{ opacity: product ? 0.55 : 0.25 }}
          transition={{ duration: 0.8 }}
          style={{
            background: `radial-gradient(48% 58% at 52% 42%, ${glow}44 0%, transparent 72%)`,
          }}
        />

        <div className="relative mx-auto grid w-full max-w-[1400px] items-center gap-8
                        px-5 sm:px-8 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.15fr)_auto]">
          {/* ── Left: meta ───────────────────────────────────────────── */}
          <div className="order-2 lg:order-1">
            {product ? (
              <AnimatePresence mode="wait">
                <motion.div
                  key={`meta-${product.id}`}
                  initial={{ opacity: 0, y: 26 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -18 }}
                  transition={{ duration: 0.5, ease: [0.22, 1, 0.36, 1] }}
                >
                  <p className="eyebrow">
                    {String(active + 1).padStart(2, '0')} / {String(items.length).padStart(2, '0')}
                    {' · '}{timeAgo(product.observed_at) || 'saved'}
                  </p>
                  <h2 className="mt-3 font-display text-4xl leading-[1.02] tracking-tight
                                 text-balance sm:text-5xl">
                    {titleCase(product.category) || 'Piece'}
                    <span className="block italic text-lime">
                      {product.source_name || product.brand || 'Saved piece'}
                    </span>
                  </h2>
                  <p className="mt-3 max-w-sm text-[13px] leading-relaxed text-bone/70
                            line-clamp-2 sm:mt-4 sm:text-sm sm:line-clamp-3">
                    {product.title}
                  </p>

                  <div className="mt-4 hidden flex-wrap items-center gap-2 sm:mt-5 sm:flex">
                    <span className="rounded-full border border-line/80 px-3 py-1 text-[11px] text-muted">
                      {product.source_name || product.source}
                    </span>
                    {[brandLabel, product.fabric, product.pattern, product.fit]
                      .filter(Boolean).slice(0, 4).map(tag => (
                      <span key={String(tag)} className="rounded-full border border-line/80 px-3 py-1 text-[11px] text-muted">
                        {titleCase(String(tag))}
                      </span>
                    ))}
                  </div>

                  <div className="mt-6 flex items-baseline gap-3">
                    <p className="font-display text-3xl text-lime">
                      {formatMoney(product.price, product.currency, product.currency_symbol)}
                    </p>
                    {product.price_approx && (
                      <span className="text-[11px] text-muted">
                        ≈ {formatMoney(product.price_display, product.display_currency)}
                      </span>
                    )}
                  </div>

                  <button
                    className="btn-primary mt-5"
                    onClick={() => select(product)}
                    disabled={!product.tryon_supported}
                  >
                    {product.tryon_supported ? 'Wear this one' : 'Not a single garment'}
                  </button>
                </motion.div>
              </AnimatePresence>
            ) : (
              <div>
                <p className="eyebrow">The runway</p>
                <h2 className="mt-3 font-display text-4xl leading-tight sm:text-5xl">
                  Nothing on the rail yet.
                </h2>
                <p className="mt-3 max-w-sm text-sm leading-relaxed text-muted">
                  {loaded
                    ? 'Run one live scan below and the pieces you find take over this runway.'
                    : 'Reading the saved catalog…'}
                </p>
              </div>
            )}
          </div>

          {/* ── Centre: the garment ──────────────────────────────────── */}
          <div className="order-1 lg:order-2">
            <motion.div
              style={{ rotateY: tilt, y: drift }}
              className="relative mx-auto flex h-[30vh] w-full max-w-[380px]
                         items-center justify-center [perspective:1200px] sm:h-[52vh]"
            >
              <AnimatePresence mode="wait">
                {product && (
                  <motion.div
                    key={`art-${product.id}`}
                    initial={{ opacity: 0, scale: 0.9, rotate: -2 }}
                    animate={{ opacity: 1, scale: 1, rotate: 0 }}
                    exit={{ opacity: 0, scale: 1.06, rotate: 2 }}
                    transition={{ duration: 0.55, ease: [0.22, 1, 0.36, 1] }}
                    className="absolute inset-0 grid place-items-center"
                  >
                    {cut ? (
                      cut.clean ? (
                        <img
                          src={cut.url}
                          alt={product.title}
                          draggable={false}
                          className="max-h-full max-w-full object-contain drop-shadow-[0_30px_60px_rgba(0,0,0,0.55)]"
                        />
                      ) : (
                        <div className="rounded-2xl bg-[#efece2] p-3 shadow-2xl">
                          <img src={cut.url} alt={product.title} draggable={false}
                               className="max-h-[38vh] max-w-full rounded-lg object-contain" />
                        </div>
                      )
                    ) : (
                      <div className="skeleton h-2/3 w-2/3 rounded-2xl" />
                    )}
                  </motion.div>
                )}
              </AnimatePresence>

              {/* Plinth ring, drawn under the garment. */}
              <div aria-hidden="true"
                   className="absolute bottom-2 h-3 w-[62%] rounded-[50%]
                              bg-lime/10 blur-md" />
            </motion.div>
          </div>

          {/* ── Right: rail ──────────────────────────────────────────── */}
          <div className="order-3 hidden lg:block">
            <div className="flex flex-col items-end gap-1">
              {items.map((item, i) => (
                <button
                  key={item.id}
                  onClick={() => jumpTo(i)}
                  className={`group flex items-center gap-3 py-1 text-[11px] transition-colors
                    ${i === active ? 'text-lime' : 'text-muted hover:text-bone'}`}
                >
                  <span className={`h-px transition-all duration-300
                    ${i === active ? 'w-10 bg-lime' : 'w-4 bg-line group-hover:w-7'}`} />
                  <span className="max-w-[130px] truncate text-right">
                    {titleCase(item.color_family) || titleCase(item.category)
                      || item.source_name}
                  </span>
                </button>
              ))}
            </div>
          </div>
        </div>

        {/* Scroll progress + hint. */}
        <div className="absolute inset-x-0 bottom-6 px-5 sm:px-8">
          <div className="mx-auto flex max-w-[1400px] items-center gap-4">
            <span className="eyebrow shrink-0">Scroll to change the look</span>
            <div className="h-px flex-1 bg-line/70">
              <motion.div className="h-px bg-lime" style={{ width: progressWidth }} />
            </div>
            <div className="hidden shrink-0 gap-1.5 sm:flex">
              {items.map((item, i) => (
                <span key={item.id}
                      className={`h-1.5 w-1.5 rounded-full transition-colors
                        ${i === active ? 'bg-lime' : 'bg-line'}`} />
              ))}
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}