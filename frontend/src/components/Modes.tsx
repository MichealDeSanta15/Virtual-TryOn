import { motion, useMotionValue, useSpring, useTransform } from 'framer-motion';
import { useStore, type Route } from '../lib/store';
import { Reveal } from './Reveal';

const MODES: {
  route: Route; index: string; title: string; blurb: string; tag: string;
}[] = [
  {
    route: 'mirror', index: '01', title: 'The mirror',
    blurb: 'A 2D garment warp anchored to your shoulders and hips, tracking at video rate in the browser.',
    tag: 'On-device · video rate',
  },
  {
    route: 'studio', index: '02', title: 'The studio',
    blurb: 'Garment-conditioned diffusion on your own GPU. Real model output — a failure is reported, never faked.',
    tag: 'Local GPU · seconds',
  },
  {
    route: 'lookbook', index: '03', title: 'The lookbook',
    blurb: 'Renders you kept and pieces you liked, in a local database on this machine. Nothing synced.',
    tag: 'Saved · local only',
  },
];

export function Modes() {
  const navigate = useStore(s => s.navigate);

  return (
    <section className="space-y-5">
      <Reveal>
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <p className="eyebrow">Three speeds</p>
            <h2 className="mt-2 font-display text-4xl leading-none sm:text-5xl">
              One piece, <span className="italic text-lime">three ways</span> to wear it.
            </h2>
          </div>
          <p className="max-w-sm text-xs leading-relaxed text-muted">
            The catalog is shared. What changes is where the pixels are made — your browser,
            your GPU, or the local database.
          </p>
        </div>
      </Reveal>

      <div className="grid gap-4 md:grid-cols-3">
        {MODES.map((mode, i) => (
          <Reveal key={mode.route} delay={i * 0.08}>
            <ModeCard {...mode} onOpen={() => navigate(mode.route)} />
          </Reveal>
        ))}
      </div>
    </section>
  );
}

function ModeCard({ index, title, blurb, tag, onOpen }: {
  index: string; title: string; blurb: string; tag: string; onOpen: () => void;
}) {
  // A 3D tilt that follows the pointer, released back to flat on exit.
  const px = useMotionValue(0.5);
  const py = useMotionValue(0.5);
  const rotateY = useSpring(useTransform(px, [0, 1], [-9, 9]), { stiffness: 150, damping: 18 });
  const rotateX = useSpring(useTransform(py, [0, 1], [7, -7]), { stiffness: 150, damping: 18 });

  return (
    <motion.button
      onClick={onOpen}
      onPointerMove={event => {
        const rect = event.currentTarget.getBoundingClientRect();
        px.set((event.clientX - rect.left) / rect.width);
        py.set((event.clientY - rect.top) / rect.height);
      }}
      onPointerLeave={() => { px.set(0.5); py.set(0.5); }}
      style={{ rotateX, rotateY, transformPerspective: 1000 }}
      whileHover={{ y: -6 }}
      className="group relative h-full w-full overflow-hidden rounded-2xl border border-line
                 bg-panel/60 p-6 text-left transition-colors hover:border-lime/45"
    >
      <div className="pointer-events-none absolute -right-16 -top-16 h-40 w-40 rounded-full
                      bg-lime/10 opacity-0 blur-2xl transition-opacity duration-500
                      group-hover:opacity-100" />
      <div className="relative flex items-start justify-between">
        <span className="font-display text-5xl text-lime/35 transition-colors group-hover:text-lime/70">
          {index}
        </span>
        <span className="rounded-full border border-line/80 px-2.5 py-1 text-[9px]
                         uppercase tracking-[0.18em] text-muted">
          {tag}
        </span>
      </div>
      <h3 className="relative mt-6 font-display text-3xl leading-none">{title}</h3>
      <p className="relative mt-2 text-[13px] leading-relaxed text-muted">{blurb}</p>
      <span className="relative mt-4 inline-flex items-center gap-2 text-[11px] text-lime
                       opacity-70 transition-opacity group-hover:opacity-100">
        Open
        <span className="transition-transform duration-300 group-hover:translate-x-1">→</span>
      </span>
    </motion.button>
  );
}