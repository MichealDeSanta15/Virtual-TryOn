import { AnimatePresence, motion } from 'framer-motion';
import { useEffect, useState } from 'react';
import { useStore, type Route } from '../lib/store';
import { auth } from '../lib/api';

const NAV: { id: Route; label: string; hint: string }[] = [
  { id: 'discover', label: 'Discover', hint: 'Find a piece' },
  { id: 'mirror', label: 'Mirror', hint: 'Live AR preview' },
  { id: 'studio', label: 'Studio', hint: 'AI try-on' },
  { id: 'lookbook', label: 'Lookbook', hint: 'Saved looks' },
];

function PairDialog({ onClose }: { onClose: () => void }) {
  const pair = useStore(s => s.pair);
  const [value, setValue] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  return (
    <div className="fixed inset-0 z-[70] grid place-items-center bg-ink/80 p-4 backdrop-blur-sm"
         role="dialog" aria-modal="true" aria-label="Pair this browser">
      <motion.div
        initial={{ opacity: 0, scale: 0.96, y: 12 }}
        animate={{ opacity: 1, scale: 1, y: 0 }}
        className="w-full max-w-md rounded-2xl border border-line bg-panel p-7 shadow-2xl"
      >
        <p className="eyebrow">Trusted device pairing</p>
        <h2 className="mt-3 font-display text-3xl leading-tight">Your studio, your machine.</h2>
        <p className="mt-2 text-sm text-muted">
          Paste the token printed in the Python terminal. It stays in this tab and is
          never written to a URL, a log, or a cookie.
        </p>
        <label className="label mt-6" htmlFor="token">Pairing token</label>
        <input
          id="token"
          className="field font-mono"
          type="password"
          autoComplete="off"
          spellCheck={false}
          value={value}
          onChange={e => { setValue(e.target.value); setError(''); }}
          placeholder="Paste terminal token"
          onKeyDown={e => { if (e.key === 'Enter') void submit(); }}
        />
        {error && <p className="mt-2 text-xs text-red-300" role="alert">{error}</p>}
        <div className="mt-5 flex gap-3">
          <button className="btn-ghost flex-1" onClick={onClose}>Cancel</button>
          <button className="btn-primary flex-1" disabled={busy || value.trim().length < 8}
                  onClick={() => void submit()}>
            {busy ? 'Checking…' : 'Pair browser'}
          </button>
        </div>
        <p className="mt-4 text-[11px] leading-relaxed text-muted/80">
          No GPU or weights installed? You can still browse the catalog and interface
          here — generation will report exactly what is missing instead of faking a result.
        </p>
      </motion.div>
    </div>
  );

  async function submit() {
    setBusy(true);
    auth.set(value);
    const ok = await pair();
    setBusy(false);
    if (ok) { onClose(); useStore.getState().notify('Browser paired', 'ok'); }
    else { auth.clear(); setError('That token was rejected. Copy the current line from the terminal.'); }
  }
}

export function Shell({ children }: { children: React.ReactNode }) {
  const route = useStore(s => s.route);
  const navigate = useStore(s => s.navigate);
  const paired = useStore(s => s.paired);
  const status = useStore(s => s.status);
  const toast = useStore(s => s.toast);
  const refreshStatus = useStore(s => s.refreshStatus);
  const [pairing, setPairing] = useState(false);

  useEffect(() => {
    if (paired) void refreshStatus();
    else setPairing(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const mode = String(status?.memory_mode || '');
  const modelsReady = Boolean(status?.models_present);
  const pipelineReady = Boolean(status?.pipeline_loaded);

  return (
    <div className="relative min-h-full">
      <header className="sticky top-0 z-50 border-b border-line/70 bg-ink/80 backdrop-blur-xl">
        <div className="mx-auto flex h-16 max-w-[1500px] items-center gap-6 px-4 sm:px-6">
          <button onClick={() => navigate('discover')} className="group flex items-baseline gap-1"
                  aria-label="FORM home">
            <span className="font-display text-2xl tracking-tight">F</span>
            <span className="font-display text-2xl italic tracking-tight text-lime">O</span>
            <span className="font-display text-2xl tracking-tight">RM</span>
            <span className="ml-3 hidden border-l border-line pl-3 text-[9px] uppercase
                             tracking-[0.22em] text-muted sm:inline">
              Try-On Studio
            </span>
          </button>

          <nav className="ml-auto flex min-w-0 items-center gap-1" aria-label="Main">
            {NAV.map(item => {
              const active = route === item.id;
              return (
                <button
                  key={item.id}
                  onClick={() => navigate(item.id)}
                  aria-current={active ? 'page' : undefined}
                  className={`relative whitespace-nowrap rounded-full px-2.5 py-2 text-[13px]
                    transition-colors sm:px-3.5 sm:text-sm
                    ${active ? 'text-ink' : 'text-muted hover:text-bone'}`}
                >
                  {active && (
                    <motion.span
                      layoutId="nav-pill"
                      className="absolute inset-0 -z-10 rounded-full bg-lime"
                      transition={{ type: 'spring', stiffness: 380, damping: 32 }}
                    />
                  )}
                  {item.label}
                </button>
              );
            })}
          </nav>

          <button
            onClick={() => setPairing(true)}
            className="hidden items-center gap-2 rounded-full border border-line px-3 py-1.5
                       text-[11px] text-muted transition-colors hover:border-lime/50 hover:text-lime sm:flex"
            title={paired ? 'Paired' : 'Not paired'}
          >
            <span className={`h-1.5 w-1.5 rounded-full ${paired ? 'bg-lime' : 'bg-amber-400'}`} />
            {paired ? (pipelineReady ? 'Model ready' : modelsReady ? 'Weights found' : 'Weights missing')
                    : 'Pair device'}
            {mode && <span className="text-muted/60">· {mode}</span>}
          </button>
        </div>
      </header>

      <main className="relative mx-auto max-w-[1500px] px-4 pb-24 pt-6 sm:px-6">
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-x-0 top-0 h-72
                     bg-[radial-gradient(50%_70%_at_50%_0%,rgba(210,243,155,0.06),transparent_75%)]"
        />
        <div className="relative">{children}</div>
      </main>

      <AnimatePresence>
        {toast && (
          <motion.div
            key={toast.text}
            initial={{ opacity: 0, y: 24, scale: 0.97 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 12, scale: 0.98 }}
            role="status"
            aria-live="polite"
            className={`fixed bottom-5 left-1/2 z-[80] max-w-[92vw] -translate-x-1/2 rounded-xl
              border px-4 py-3 text-sm shadow-2xl backdrop-blur-xl
              ${toast.tone === 'error' ? 'border-red-500/40 bg-red-950/80 text-red-100'
                : toast.tone === 'ok' ? 'border-lime/40 bg-lime/10 text-lime'
                : 'border-line bg-panel/90 text-bone'}`}
          >
            {toast.text}
          </motion.div>
        )}
      </AnimatePresence>

      <AnimatePresence>
        {pairing && !paired && <PairDialog onClose={() => setPairing(false)} />}
      </AnimatePresence>
    </div>
  );
}
