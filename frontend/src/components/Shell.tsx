import { AnimatePresence, motion } from 'framer-motion';
import { useEffect, useState } from 'react';
import { useStore, type Route } from '../lib/store';
import { api, auth, type Identity } from '../lib/api';

const NAV: { id: Route; label: string; hint: string }[] = [
  { id: 'discover', label: 'Discover', hint: 'Find a piece' },
  { id: 'mirror', label: 'Mirror', hint: 'Live AR preview' },
  { id: 'studio', label: 'Studio', hint: 'AI try-on' },
  { id: 'lookbook', label: 'Lookbook', hint: 'Saved looks' },
];

type AuthMode = 'login' | 'register' | 'operator';

function AuthDialog({ onClose }: { onClose: () => void }) {
  const pair = useStore(s => s.pair);
  const status = useStore(s => s.status);
  const identity = (status?.identity ?? null) as Identity | null;

  // Sign-up availability has to be asked for separately: /api/status is
  // authenticated and a signed-out browser has no token to read it with.
  const [signupOpen, setSignupOpen] = useState(true);
  const [minPassword, setMinPassword] = useState(10);
  useEffect(() => {
    api.authConfig()
      .then(config => { setSignupOpen(config.signup); setMinPassword(config.min_password); })
      .catch(() => undefined);
  }, []);

  const [mode, setMode] = useState<AuthMode>('login');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [name, setName] = useState('');
  const [token, setToken] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const signedIn = Boolean(identity);

  async function submit() {
    setBusy(true);
    setError('');
    try {
      if (mode === 'operator') {
        auth.set(token);
      } else {
        const result = mode === 'register'
          ? await api.register(email, password, name || undefined)
          : await api.login(email, password);
        auth.set(result.token);
      }
      const ok = await pair();
      if (!ok) {
        auth.clear();
        setError(mode === 'operator'
          ? 'That token was rejected. Copy the current line from the terminal.'
          : 'The server accepted you but refused the session. Try again.');
        return;
      }
      useStore.getState().notify(
        mode === 'register' ? 'Account created' : mode === 'login' ? 'Signed in' : 'Browser paired',
        'ok');
      onClose();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Could not sign in');
    } finally {
      setBusy(false);
    }
  }

  async function signOut() {
    setBusy(true);
    try {
      await api.logout().catch(() => undefined);
    } finally {
      auth.clear();
      useStore.setState({ paired: false, status: null });
      setBusy(false);
      // Stay open: the dialog flips back to the sign-in form, which is more
      // honest than dropping the person into a UI they can no longer use.
    }
  }

  const canSubmit = mode === 'operator'
    ? token.trim().length >= 16
    : email.includes('@') && password.length >= minPassword;

  return (
    <div className="fixed inset-0 z-[70] grid place-items-center bg-ink/80 p-4 backdrop-blur-sm"
         role="dialog" aria-modal="true"
         aria-label={signedIn ? 'Your account' : 'Sign in'}>
      <motion.div
        initial={{ opacity: 0, scale: 0.96, y: 12 }}
        animate={{ opacity: 1, scale: 1, y: 0 }}
        className="w-full max-w-md rounded-2xl border border-line bg-panel p-7 shadow-2xl"
      >
        {signedIn ? (
          <>
            <p className="eyebrow">Signed in</p>
            <h2 className="mt-3 font-display text-3xl leading-tight">
              {identity?.name || 'This machine'}
            </h2>
            <p className="mt-1 text-sm text-muted">
              {identity?.kind === 'operator'
                ? 'The operator token from the terminal. Unlimited, scoped to this machine.'
                : identity?.email}
            </p>
            <p className="mt-4 rounded-lg border border-line/70 bg-carbon/40 p-3 text-[11px]
                          leading-relaxed text-muted">
              Your uploads, renders and saved looks live in your own directory. Another
              account cannot read them, and neither can you see theirs.
            </p>
            <div className="mt-5 flex gap-3">
              <button className="btn-ghost flex-1" onClick={onClose}>Close</button>
              {identity?.kind === 'user' && (
                <button className="btn-primary flex-1" disabled={busy}
                        onClick={() => void signOut()}>
                  {busy ? 'Signing out…' : 'Sign out'}
                </button>
              )}
            </div>
          </>
        ) : (
          <>
            <p className="eyebrow">Your account</p>
            <h2 className="mt-3 font-display text-3xl leading-tight">Bring your own work.</h2>
            <p className="mt-2 text-sm text-muted">
              An account keeps your photos, renders and saved pieces separate from everyone
              else's on this server.
            </p>

            <div className="mt-5 flex rounded-full border border-line/80 p-1 text-[11px]">
              {([['login', 'Sign in'], ['register', 'Create account'],
                 ['operator', 'This machine']] as [AuthMode, string][])
                .filter(([id]) => id !== 'register' || signupOpen)
                .map(([id, label]) => (
                  <button key={id}
                          onClick={() => { setMode(id); setError(''); }}
                          className={`flex-1 rounded-full px-2 py-1.5 transition-colors
                            ${mode === id ? 'bg-lime text-ink' : 'text-muted hover:text-bone'}`}>
                    {label}
                  </button>
                ))}
            </div>

            {mode === 'operator' ? (
              <>
                <label className="label mt-5" htmlFor="token">Pairing token</label>
                <input id="token" className="field font-mono" type="password"
                       autoComplete="off" spellCheck={false} value={token}
                       onChange={e => { setToken(e.target.value); setError(''); }}
                       placeholder="Paste terminal token"
                       onKeyDown={e => { if (e.key === 'Enter') void submit(); }} />
                <p className="mt-2 text-[11px] leading-relaxed text-muted/80">
                  Printed when the service starts. It is the machine owner's credential and
                  is never written to a URL, a log or a cookie.
                </p>
                <button className="btn-primary mt-4 w-full" disabled={busy || !canSubmit}
                        onClick={() => void submit()}>
                  {busy ? 'Checking…' : 'Pair this browser'}
                </button>
              </>
            ) : (
              <form className="space-y-3 pt-4"
                    onSubmit={e => { e.preventDefault(); void submit(); }}>
                {mode === 'register' && (
                  <>
                    <label className="label" htmlFor="name">Name</label>
                    <input id="name" className="field" autoComplete="nickname"
                           value={name} onChange={e => setName(e.target.value)}
                           placeholder="Optional" />
                  </>
                )}
                <label className="label" htmlFor="email">Email</label>
                <input id="email" className="field" type="email" autoComplete="email"
                       value={email}
                       onChange={e => { setEmail(e.target.value); setError(''); }}
                       placeholder="you@example.com" />
                <label className="label" htmlFor="password">Password</label>
                <input id="password" className="field" type="password"
                       autoComplete={mode === 'register' ? 'new-password' : 'current-password'}
                       value={password}
                       onChange={e => { setPassword(e.target.value); setError(''); }}
                       placeholder={mode === 'register' ? `At least ${minPassword} characters` : 'Your password'} />
                <button className="btn-primary w-full" type="submit" disabled={busy || !canSubmit}>
                  {busy ? 'Checking…' : mode === 'register' ? 'Create account' : 'Sign in'}
                </button>
              </form>
            )}

            {error && <p className="mt-3 text-xs text-red-300" role="alert">{error}</p>}
            <p className="mt-4 text-[11px] leading-relaxed text-muted/80">
              No GPU or weights installed? You can still browse the catalog here —
              generation reports exactly what is missing instead of faking a result.
            </p>
          </>
        )}
      </motion.div>
    </div>
  );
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
  const identity = (status?.identity ?? null) as Identity | null;
  const remaining = (status?.remaining ?? null) as Record<string, number | null> | null;
  const rendersLeft = remaining?.render ?? null;
  const canRender = ((status?.deployment ?? null) as { diffusion?: boolean } | null)
    ?.diffusion !== false;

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
            title={[
              paired
                ? (identity?.kind === 'operator' ? 'Operator token' : identity?.email || 'Signed in')
                : 'Not signed in',
              pipelineReady ? 'Model loaded' : modelsReady ? 'Weights found, model idle' : 'Weights missing',
              mode ? `memory ${mode}` : '',
            ].filter(Boolean).join(' · ')}
          >
            <span className={`h-1.5 w-1.5 rounded-full ${
              !paired ? 'bg-amber-400'
                : pipelineReady ? 'bg-lime'
                  : modelsReady ? 'bg-lime/50' : 'bg-red-400'}`} />
            {paired
              ? (identity?.kind === 'operator' ? 'This machine'
                : identity?.name || identity?.email || 'Signed in')
              : 'Sign in'}
            {paired && canRender && rendersLeft !== null && rendersLeft !== undefined && (
              <span className="text-muted/60">· {rendersLeft} renders left</span>
            )}
            {paired && !canRender && (
              <span className="text-muted/60">· browse only</span>
            )}
            {paired && canRender && !modelsReady && (
              <span className="text-muted/60">· no weights</span>
            )}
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
        {pairing && <AuthDialog onClose={() => setPairing(false)} />}
      </AnimatePresence>
    </div>
  );
}
