import { AnimatePresence, motion } from 'framer-motion';
import { useEffect, useRef, useState } from 'react';
import { api, type Job, type StepProgress } from '../lib/api';
import { useStore } from '../lib/store';
import { GarmentStage } from '../components/GarmentStage';

type Step = 'person' | 'garment' | 'mask' | 'render';

// Step counts are the fallback; `/api/status` reports the live preset table so
// these labels cannot drift away from what the engine actually runs.
const PRESETS = [
  { id: 'draft', label: 'Draft', note: 'fastest' },
  { id: 'balanced', label: 'Balanced', note: '' },
  { id: 'dress', label: 'Dress detail', note: '' },
  { id: 'quality', label: 'Quality', note: 'slowest' },
];

const STAGE_LABEL: Record<string, string> = {
  loading: 'Loading weights', masking: 'Building the edit mask',
  generating: 'Denoising', finishing: 'Compositing',
};

export function Studio() {
  const selected = useStore(s => s.selected);
  const notify = useStore(s => s.notify);

  const [step, setStep] = useState<Step>('person');
  const [personId, setPersonId] = useState<string | null>(null);
  const [personUrl, setPersonUrl] = useState<string | null>(null);
  const [garmentId, setGarmentId] = useState<string | null>(null);
  const [garmentUrl, setGarmentUrl] = useState<string | null>(null);
  const [preparationId, setPreparationId] = useState<string | null>(null);
  const [prepWarnings, setPrepWarnings] = useState<string[]>([]);
  const [reviewed, setReviewed] = useState(false);
  const [category, setCategory] = useState<'upper' | 'lower' | 'overall'>('upper');
  const [preset, setPreset] = useState('draft');
  const [seed, setSeed] = useState(42);
  const [job, setJob] = useState<Job | null>(null);
  const [resultUrl, setResultUrl] = useState<string | null>(null);
  const [busy, setBusy] = useState('');
  const [maskReady, setMaskReady] = useState(false);
  const [maskUrl, setMaskUrl] = useState<string | null>(null);
  // The server-side asset key for the mask. Kept separately from the blob URL
  // used for display: the key is what generation consumes, the blob is not.
  const [maskKey, setMaskKey] = useState<string | null>(null);
  const [compare, setCompare] = useState(50);

  // The engine reports whether the diffusion weights are on disk. Until they
  // are, the Studio cannot render anything, so it says so rather than offering a
  // button whose only outcome is an error.
  const status = useStore(s => s.status);
  const weightsMissing = Boolean(status) && status?.models_present === false;
  const presetTable = status?.presets as
    Record<string, { width: number; height: number; steps: number }> | undefined;
  const presetDetail = (id: string, note: string) => {
    const p = presetTable?.[id];
    const base = p ? `${p.width}×${p.height} · ${p.steps} steps` : 'steps';
    return note ? `${base} · ${note}` : base;
  };

  const pollRef = useRef<number | undefined>(undefined);

  /** Pull in the product the user clicked in Discover. */
  useEffect(() => {
    if (!selected) return;
    let alive = true;
    setBusy('Extracting garment from the selected product photo…');
    api.productImage(selected.id)
      .then(blob => { if (alive) setGarmentUrl(URL.createObjectURL(blob)); })
      .catch(() => notify('Could not load that product photo', 'error'))
      .finally(() => alive && setBusy(''));
    setCategory((selected.tryon_category as typeof category) || 'upper');
    setReviewed(false);
    setPreparationId(null);
    setGarmentId(null);
    setStep('person');
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selected?.id]);

  const uploadPerson = async (file: File) => {
    setBusy('Uploading your photo…');
    try {
      const blob = await normalise(file);
      const { id } = await api.upload(blob);
      setPersonId(id);
      setPersonUrl(URL.createObjectURL(blob));
      setMaskReady(false);
      setMaskUrl(null);
      setStep('garment');
      notify('Person photo ready', 'ok');
    } catch (error) {
      notify(error instanceof Error ? error.message : 'Upload failed', 'error');
    } finally {
      setBusy('');
    }
  };

  const extractGarment = async () => {
    if (!garmentUrl || !selected) return;
    setBusy('Extracting the garment on CPU…');
    try {
      // Re-use the already-selected product asset on the server.
      const selection = await api.selectProduct(selected.id);
      const { id } = await api.prepareGarment(selection.garment, category);
      setPreparationId(id);
      const prepared = await waitFor(() => api.prepareStatus(id));
      const result = prepared.result as { garment: string; metadata: { warnings?: string[] } } | undefined;
      if (!result) throw new Error(prepared.error || 'Extraction produced nothing');
      setGarmentId(result.garment);
      setPrepWarnings(result.metadata?.warnings ?? []);
      setStep('mask');
      notify('Garment extracted. Confirm the cutout, then mask the person.', 'ok');
    } catch (error) {
      notify(error instanceof Error ? error.message : 'Extraction failed', 'error');
    } finally {
      setBusy('');
    }
  };

  const autoMask = async () => {
    if (!personId) return;
    setBusy('Building an edit mask from your pose…');
    try {
      const { mask } = await api.autoMask({
        person: personId, category,
        profile: category === 'overall' ? 'long_dress' : 'standard',
      });
      const blob = await api.asset(mask);
      setMaskUrl(URL.createObjectURL(blob));
      setMaskKey(mask);
      setMaskReady(true);
      notify('Mask ready — the Studio will use it exactly as shown', 'ok');
    } catch (error) {
      notify(error instanceof Error ? error.message : 'Auto mask failed. Paint one instead.', 'error');
    } finally {
      setBusy('');
    }
  };

  const generate = async () => {
    if (!personId || !garmentId || !preparationId || !maskReady || !maskKey) return;
    setBusy('Running diffusion on your GPU…');
    setStep('render');
    setResultUrl(null);
    try {
      // `/api/mask` already stored the mask and returned its key; no re-upload.
      const { id } = await api.generate({
        person: personId, garment: garmentId, mask: maskKey, category, preset, seed,
        preparation: preparationId, garment_reviewed: true,
      });
      pollRef.current = window.setInterval(async () => {
        try {
          const current = await api.job(id);
          setJob(current);
          if (['done', 'failed', 'cancelled'].includes(current.state)) {
            window.clearInterval(pollRef.current);
            setBusy('');
            if (current.state === 'done' && current.result) {
              const image = await api.asset(current.result.image);
              setResultUrl(URL.createObjectURL(image));
              notify('Try-on complete', 'ok');
            } else {
              notify(current.error || 'Generation was cancelled', 'error');
            }
          }
        } catch { /* keep polling; the job outlives a transient fetch error */ }
      }, 600);
    } catch (error) {
      setBusy('');
      notify(error instanceof Error ? error.message : 'Could not start generation', 'error');
    }
  };

  useEffect(() => () => window.clearInterval(pollRef.current), []);

  const rendering = Boolean(job) && !['done', 'failed', 'cancelled'].includes(job!.state);
  const stepProgress = (job?.partial && 'step' in job.partial
    ? job.partial as StepProgress : null);
  const renderPercent = stepProgress?.total
    ? Math.round((stepProgress.step / stepProgress.total) * 100)
    : job?.state === 'finishing' ? 98
      : job?.state === 'generating' ? 10
        : job?.state === 'masking' ? 6
          : job?.state === 'loading' ? 2 : 4;

  return (
    <div className="space-y-5">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="eyebrow">Mode 02 · Diffusion try-on</p>
          <h1 className="mt-2 font-display text-4xl leading-none sm:text-5xl">The studio.</h1>
          <p className="mt-2 max-w-xl text-sm text-muted">
            Garment-conditioned diffusion on your own GPU. Real model output only —
            nothing is pasted, and a failure is reported instead of hidden.
          </p>
        </div>
        <StepRail step={step} />
      </header>

      {weightsMissing && (
        <div className="rounded-xl border border-amber-500/30 bg-amber-500/5 p-4 text-xs leading-relaxed text-amber-100/85">
          <p className="mb-1 font-semibold uppercase tracking-wider text-amber-200/90">
            Diffusion weights are not installed on this machine
          </p>
          <p>
            The mirror and the catalogue work without them, because the pose model runs in
            your browser. Rendering here needs the CatVTON weights: run{' '}
            <code className="rounded bg-black/30 px-1 py-0.5">
              python scripts/download_models.py --accept-research-licenses
            </code>{' '}
            and restart the service. Nothing will be generated until then — this page does
            not fake a result.
          </p>
        </div>
      )}

      <div className="grid gap-5 lg:grid-cols-[1fr_360px]">
        <div className="space-y-5">
          {/* Person */}
          <Panel index="01" title="Your photo" active={step === 'person'}
                 done={Boolean(personId)}>
            {personUrl ? (
              <div className="grid gap-4 sm:grid-cols-[minmax(0,220px)_1fr]">
                <img src={personUrl} alt="Your uploaded photo"
                     className="w-full rounded-lg border border-line object-cover" />
                <div className="space-y-3">
                  <p className="text-xs text-muted">
                    One person, facing forward, good light. Full body for trousers and dresses.
                  </p>
                  <label className="btn-ghost cursor-pointer text-xs">
                    Replace photo
                    <input type="file" hidden accept="image/jpeg,image/png,image/webp"
                           onChange={e => e.target.files?.[0] && void uploadPerson(e.target.files[0])} />
                  </label>
                  {!maskReady && (
                    <button className="btn-primary w-full text-xs" onClick={() => void autoMask()}>
                      Auto-detect the garment region
                    </button>
                  )}
                </div>
              </div>
            ) : (
              <label className="grid cursor-pointer place-items-center rounded-lg border border-dashed
                                border-line px-6 py-12 text-center transition-colors hover:border-lime/50">
                <div>
                  <p className="font-display text-2xl">Drop a photo, or click</p>
                  <p className="mt-1 text-xs text-muted">JPG, PNG or WebP · up to 15 MB</p>
                </div>
                <input type="file" hidden accept="image/jpeg,image/png,image/webp"
                       onChange={e => e.target.files?.[0] && void uploadPerson(e.target.files[0])} />
              </label>
            )}
          </Panel>

          {/* Garment */}
          <Panel index="02" title="The garment" active={step === 'garment'}
                 done={Boolean(garmentId)}>
            {selected ? (
              <div className="space-y-3">
                <div className="flex items-center gap-3">
                  {garmentUrl && (
                    <img src={garmentUrl} alt="" className="h-20 w-16 rounded border border-line object-cover" />
                  )}
                  <div className="min-w-0">
                    <p className="truncate text-sm">{selected.title}</p>
                    <p className="text-xs text-muted">
                      {selected.brand} · {selected.source_name}
                    </p>
                  </div>
                </div>
                <div className="flex flex-wrap gap-2">
                  {(['upper', 'lower', 'overall'] as const).map(value => (
                    <button key={value} className={`chip ${category === value ? 'chip-on' : ''}`}
                            onClick={() => setCategory(value)}>
                      {value === 'overall' ? 'Full body' : value}
                    </button>
                  ))}
                </div>
                <button className="btn-ghost text-xs" disabled={Boolean(busy)}
                        onClick={() => void extractGarment()}>
                  {garmentId ? 'Re-extract clothing' : 'Extract clothing automatically'}
                </button>
                {prepWarnings.length > 0 && (
                  <ul className="space-y-1 rounded-lg border border-amber-500/25 bg-amber-500/5 p-3
                                 text-[11px] leading-relaxed text-amber-100/80">
                    {prepWarnings.map(warning => <li key={warning}>· {warning}</li>)}
                  </ul>
                )}
              </div>
            ) : (
              <p className="text-sm text-muted">
                Pick a product in <span className="text-lime">Discover</span> and choose
                “Wear it”, or upload a clean garment photo below.
              </p>
            )}
          </Panel>

          {/* Mask + generation */}
          <Panel index="03" title="Edit region & render" active={step === 'mask' || step === 'render'}
                 done={Boolean(resultUrl)}>
            <div className="grid gap-4 sm:grid-cols-2">
              <div className="space-y-3">
                <p className="text-xs text-muted">
                  The mask is the only area the model is allowed to change. Everything outside
                  it is copied from your photo, pixel for pixel.
                </p>
                {maskUrl && (
                  <img src={maskUrl} alt="Edit mask"
                       className="w-full rounded-lg border border-line bg-white object-contain" />
                )}
                <label className="flex items-start gap-2 text-[11px] text-muted">
                  <input type="checkbox" className="mt-0.5 h-4 w-4 accent-lime"
                         checked={reviewed}
                         onChange={e => setReviewed(e.target.checked)} />
                  I reviewed the garment cutout and the mask. Face, hands and background are
                  protected.
                </label>
              </div>

              <div className="space-y-3">
                <div>
                  <span className="label">Quality</span>
                  <div className="grid grid-cols-2 gap-1.5">
                    {PRESETS.map(option => (
                      <button key={option.id}
                              className={`rounded-lg border px-2.5 py-2 text-left text-[11px]
                                ${preset === option.id ? 'border-lime bg-lime/10 text-lime'
                                  : 'border-line text-muted hover:border-lime/40'}`}
                              onClick={() => setPreset(option.id)}>
                        <span className="block font-medium">{option.label}</span>
                        <span className="block text-[9px] opacity-70">
                          {presetDetail(option.id, option.note)}
                        </span>
                      </button>
                    ))}
                  </div>
                </div>

                <label className="block">
                  <span className="label">Seed</span>
                  <div className="flex gap-2">
                    <input type="number" className="field h-9 font-mono text-xs" value={seed}
                           min={0} max={4294967295}
                           onChange={e => setSeed(Number(e.target.value))} />
                    <button className="btn-ghost h-9 px-3 text-xs"
                            onClick={() => setSeed(Math.floor(Math.random() * 4294967295))}>
                      Random
                    </button>
                  </div>
                </label>

                <button className="btn-primary w-full"
                        disabled={Boolean(busy) || !reviewed || !maskReady || !garmentId
                                  || weightsMissing}
                        onClick={() => void generate()}>
                  {job && job.state !== 'done' ? 'Rendering…' : 'Generate try-on'}
                </button>
                {rendering && (
                  <div className="space-y-1.5" role="status" aria-live="polite">
                    <div className="h-1 overflow-hidden rounded-full bg-line/70">
                      <div className="h-full rounded-full bg-lime transition-all duration-300"
                           style={{ width: `${renderPercent}%` }} />
                    </div>
                    <p className="flex items-center justify-between font-mono text-[10px] text-muted">
                      <span>{STAGE_LABEL[job!.state] || 'Working'} · keep this tab open</span>
                      <span>
                        {stepProgress
                          ? `${stepProgress.step}/${stepProgress.total}`
                          : `${renderPercent}%`}
                      </span>
                    </p>
                  </div>
                )}
              </div>
            </div>
          </Panel>

          <AnimatePresence>
            {resultUrl && personUrl && (
              <motion.section
                initial={{ opacity: 0, y: 20 }} animate={{ opacity: 1, y: 0 }}
                className="rounded-xl border border-line bg-panel/60 p-5"
              >
                <div className="mb-3 flex items-center justify-between">
                  <h2 className="font-display text-2xl">Your result</h2>
                  <a className="btn-ghost text-xs" href={resultUrl} download="form-tryon.png">
                    Download
                  </a>
                </div>
                <div className="relative overflow-hidden rounded-lg">
                  <img src={personUrl} alt="Original" className="w-full" />
                  <div className="absolute inset-0 overflow-hidden"
                       style={{ clipPath: `inset(0 0 0 ${compare}%)` }}>
                    <img src={resultUrl} alt="AI try-on result" className="w-full" />
                  </div>
                  <div className="absolute inset-y-0 w-px bg-lime shadow-[0_0_16px] shadow-lime/80"
                       style={{ left: `${compare}%` }} />
                </div>
                <input type="range" min={0} max={100} value={compare}
                       className="mt-3 w-full accent-lime"
                       onChange={e => setCompare(Number(e.target.value))}
                       aria-label="Compare original and result" />
                <Metrics job={job} />
              </motion.section>
            )}
          </AnimatePresence>
        </div>

        <aside className="space-y-4">
          <GarmentStage product={selected} />
          {busy && (
            <div className="rounded-xl border border-lime/30 bg-lime/5 p-4">
              <p className="flex items-center gap-2 text-xs text-lime">
                <span className="h-2 w-2 animate-pulse rounded-full bg-lime" />
                {busy}
              </p>
            </div>
          )}
          <div className="rounded-xl border border-line bg-panel/60 p-4 text-[11px] leading-relaxed text-muted">
            <p className="mb-1 font-semibold uppercase tracking-wider text-bone/70">Honest output</p>
            Diffusion can change logos, patterns and proportions. This is an appearance
            simulation, not a size, fit or fabric guarantee.
          </div>
        </aside>
      </div>
    </div>
  );
}

function Panel({ index, title, active, done, children }: {
  index: string; title: string; active: boolean; done: boolean; children: React.ReactNode;
}) {
  return (
    <section className={`rounded-xl border p-5 transition-colors
      ${active ? 'border-lime/40 bg-panel/70' : 'border-line bg-panel/40'}`}>
      <div className="mb-3 flex items-center gap-2">
        <span className={`grid h-6 w-6 place-items-center rounded-full text-[10px] font-mono
          ${done ? 'bg-lime text-ink' : active ? 'bg-lime/20 text-lime' : 'bg-carbon text-muted'}`}>
          {done ? '✓' : index}
        </span>
        <h2 className="text-sm font-medium uppercase tracking-wider">{title}</h2>
      </div>
      {children}
    </section>
  );
}

function StepRail({ step }: { step: Step }) {
  const order: Step[] = ['person', 'garment', 'mask', 'render'];
  const current = order.indexOf(step);
  return (
    <div className="flex items-center gap-1.5" aria-label="Progress">
      {order.map((value, index) => (
        <span key={value}
              className={`h-1.5 rounded-full transition-all
                ${index <= current ? 'w-8 bg-lime' : 'w-4 bg-line'}`} />
      ))}
    </div>
  );
}

function Metrics({ job }: { job: Job | null }) {
  const metrics = (job?.result?.metrics ?? {}) as Record<string, unknown>;
  if (!Object.keys(metrics).length) return null;
  const rows: [string, string][] = [
    ['Resolution', Array.isArray(metrics.resolution) ? (metrics.resolution as number[]).join(' × ') : '—'],
    ['Steps', String(metrics.steps ?? '—')],
    ['Diffusion', `${metrics.diffusion_seconds ?? '—'} s`],
    ['Total', `${metrics.total_seconds ?? '—'} s`],
    ['Peak VRAM', `${metrics.peak_allocated_gb ?? '—'} GB`],
    ['GPU', String(metrics.gpu ?? '—')],
  ];
  return (
    <dl className="mt-4 grid grid-cols-2 gap-x-4 gap-y-1.5 border-t border-line/70 pt-3 text-[11px]">
      {rows.map(([label, value]) => (
        <div key={label} className="flex justify-between gap-2">
          <dt className="text-muted">{label}</dt>
          <dd className="truncate font-mono text-bone/80">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

async function waitFor(fn: () => Promise<Job>, tries = 240): Promise<Job> {
  for (let attempt = 0; attempt < tries; attempt++) {
    const job = await fn();
    if (['done', 'failed', 'cancelled'].includes(job.state)) return job;
    await new Promise(resolve => setTimeout(resolve, 900));
  }
  throw new Error('Timed out waiting for the server');
}

async function normalise(file: File): Promise<Blob> {
  if (file.size > 15 * 1024 ** 2) throw new Error('Image exceeds 15 MB');
  const url = URL.createObjectURL(file);
  try {
    const image = await new Promise<HTMLImageElement>((resolve, reject) => {
      const el = new Image();
      el.onload = () => resolve(el);
      el.onerror = () => reject(new Error('Could not read that image'));
      el.src = url;
    });
    const scale = Math.min(1, 1600 / Math.max(image.width, image.height));
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(image.width * scale);
    canvas.height = Math.round(image.height * scale);
    const context = canvas.getContext('2d')!;
    context.fillStyle = '#fff';
    context.fillRect(0, 0, canvas.width, canvas.height);
    context.drawImage(image, 0, 0, canvas.width, canvas.height);
    return await new Promise<Blob>((resolve, reject) =>
      canvas.toBlob(blob => (blob ? resolve(blob) : reject(new Error('Could not process image'))), 'image/png'));
  } finally {
    URL.revokeObjectURL(url);
  }
}
