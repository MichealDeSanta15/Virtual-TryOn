import { AnimatePresence, motion } from 'framer-motion';
import { useCallback, useEffect, useRef, useState } from 'react';
import { detect, disposePose, loadPose, poseEngine } from '../ar/pose';
import { GarmentRenderer } from '../ar/renderer';
import { matteGarment } from '../ar/matte';
import {
  buildMesh, garmentQuad, QuadSmoother, readPose,
  type GarmentCategory, type Landmark,
} from '../ar/warp';
import { api } from '../lib/api';
import { useStore } from '../lib/store';
import { HeroCanvas } from '../components/HeroCanvas';

type Status = 'idle' | 'loading' | 'tracking' | 'nobody' | 'error';

export function Mirror() {
  const selected = useStore(s => s.selected);
  const notify = useStore(s => s.notify);
  const videoRef = useRef<HTMLVideoElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const rendererRef = useRef<GarmentRenderer | null>(null);
  const smoother = useRef(new QuadSmoother());
  const raf = useRef(0);
  const stream = useRef<MediaStream | null>(null);
  // Whether the current garment has a keyed-out alpha mask. Held in a ref
  // because the render loop reads it every frame and must not re-subscribe.
  const hasAlpha = useRef(false);
  // Mirrors `status` so the render loop can skip redundant React updates.
  const statusRef = useRef<Status>('idle');

  const [status, setStatus] = useState<Status>('idle');
  const [category, setCategory] = useState<GarmentCategory>('upper');
  const [opacity, setOpacacity] = useState(1);
  const [shade, setShade] = useState(0.6);
  const [feather, setFeather] = useState(0.03);
  const [fps, setFps] = useState(0);
  const [garmentReady, setGarmentReady] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!selected) return;
    setCategory((selected.tryon_category as GarmentCategory) || 'upper');
  }, [selected]);

  /** Load the active garment as a WebGL-usable image. */
  const loadGarment = useCallback(async () => {
    if (!selected) return;
    try {
      const blob = await api.productImage(selected.id);
      const bitmap = await createImageBitmap(blob);
      // Catalog photos are shot on white; key the backdrop out and crop to the
      // garment, or the quad renders as a white card over the body.
      const matted = await matteGarment(bitmap);
      rendererRef.current?.setGarment(matted.colour, matted.alpha);
      hasAlpha.current = matted.alpha !== null;
      setGarmentReady(true);
    } catch {
      notify('Could not load the garment image for preview', 'error');
    }
  }, [selected, notify]);

  const start = async () => {
    const video = videoRef.current;
    const canvas = canvasRef.current;
    if (!video || !canvas) return;
    setError('');
    setStatus('loading');
    try {
      if (!navigator.mediaDevices?.getUserMedia) {
        throw new Error('This browser or page context cannot access a camera. Use HTTPS or localhost.');
      }
      stream.current = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: 'user', width: { ideal: 1280 }, height: { ideal: 720 } },
        audio: false,
      });
      video.srcObject = stream.current;
      await video.play();

      await loadPose();
      if (!rendererRef.current) rendererRef.current = new GarmentRenderer(canvas);
      await loadGarment();
      setStatus('tracking');
      loop();
    } catch (err) {
      const message = err instanceof Error ? err.message : 'Camera failed to start';
      setError(message);
      setStatus('error');
      notify(message, 'error');
    }
  };

  const loop = () => {
    const video = videoRef.current;
    const canvas = canvasRef.current;
    const renderer = rendererRef.current;
    if (!video || !canvas || !renderer) return;

    let frames = 0;
    let fpsAt = performance.now();

    // `detect` hands the frame to a worker and returns the newest landmarks
    // without blocking, so this loop always runs at display rate. The last pose
    // is reused between results and the smoother turns that into continuous
    // motion, which is why inference no longer has to match the refresh rate.
    let landmarks: Landmark[] | undefined;

    const tick = () => {
      raf.current = requestAnimationFrame(tick);
      if (video.readyState < 2) return;

      const width = video.videoWidth;
      const height = video.videoHeight;
      if (!width || !height) return;
      renderer.resize(width, height);

      const now = performance.now();
      const result = detect(video, now);
      if (result.landmarks) landmarks = result.landmarks;

      const pose = readPose(landmarks);
      const fresh = pose.ready;

      const quad = fresh
        ? smoother.current.step(garmentQuad(pose, category))
        : smoother.current.step(fallbackQuad(landmarks, category));

      const mesh = buildMesh(quad as Landmark[], 12, 18, 0.05, 0);

      renderer.render(video, mesh, {
        feather, shade, opacity,
        hasAlpha: hasAlpha.current,
        bodyBox: [0, 0, 1, 1],
      });

      // Only re-render React when the label actually changes. Calling setStatus
      // every frame re-rendered the whole view at video rate and was the single
      // largest cost in the loop (it also made the FPS badge dishonest).
      const next = fresh ? 'tracking' : 'nobody';
      if (next !== statusRef.current) {
        statusRef.current = next;
        setStatus(next);
      }

      frames++;
      if (now - fpsAt > 700) {
        setFps(Math.round((frames * 1000) / (now - fpsAt)));
        frames = 0;
        fpsAt = now;
      }
    };
    cancelAnimationFrame(raf.current);
    tick();
  };

  const stop = useCallback(() => {
    cancelAnimationFrame(raf.current);
    stream.current?.getTracks().forEach(track => track.stop());
    stream.current = null;
    const video = videoRef.current;
    if (video) video.srcObject = null;
    setStatus('idle');
    setFps(0);
  }, []);

  useEffect(() => () => {
    stop();
    rendererRef.current?.dispose();
    rendererRef.current = null;
    void disposePose();
  }, [stop]);

  useEffect(() => { if (garmentReady) void loadGarment(); }, [garmentReady, loadGarment]);

  return (
    <div className="space-y-5">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="eyebrow">Mode 01 · Pose-anchored AR</p>
          <h1 className="mt-2 font-display text-4xl leading-none sm:text-5xl">
            The mirror.
          </h1>
          <p className="mt-2 max-w-xl text-sm text-muted">
            A 2D garment warp anchored to your shoulders and hips, running at video rate on
            your device. This is a fast spatial preview — not diffusion, not cloth physics.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <StatusPill status={status} fps={fps} />
        </div>
      </header>

      <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_320px]">
        <div className="relative overflow-hidden rounded-2xl border border-line bg-ink">
          <div className="relative aspect-[4/3] w-full sm:aspect-video">
            <video
              ref={videoRef}
              playsInline
              muted
              className="absolute inset-0 h-full w-full object-cover opacity-0"
              aria-hidden="true"
            />
            <canvas ref={canvasRef} className="h-full w-full object-cover" />

            {/* HUD */}
            <div className="pointer-events-none absolute inset-0">
              <div className="absolute inset-x-0 top-0 flex items-center justify-between p-3">
                <span className="rounded-full bg-ink/80 px-2.5 py-1 text-[10px] uppercase
                                 tracking-[0.16em] backdrop-blur">
                  <span className={`mr-1.5 inline-block h-1.5 w-1.5 rounded-full
                    ${status === 'tracking' ? 'bg-lime' : status === 'nobody' ? 'bg-amber-400' : 'bg-muted'}`} />
                  AR preview · 2D warp
                </span>
                <span className="rounded-full bg-ink/80 px-2 py-1 font-mono text-[10px] backdrop-blur">
                  {fps} fps
                </span>
              </div>

              {!garmentReady && status === 'tracking' && (
                <div className="absolute inset-0 grid place-items-center">
                  <p className="rounded-lg bg-ink/85 px-4 py-2 text-sm backdrop-blur">
                    Choose a garment in Discover, then return here.
                  </p>
                </div>
              )}
              {status === 'nobody' && (
                <div className="absolute bottom-3 left-1/2 -translate-x-1/2">
                  <p className="rounded-lg bg-ink/85 px-3 py-1.5 text-[11px] backdrop-blur">
                    Step back so head, shoulders and hips are in frame
                  </p>
                </div>
              )}
              {status === 'error' && (
                <div className="absolute inset-0 grid place-items-center bg-ink/85 p-6 text-center">
                  <div>
                    <p className="font-display text-2xl">Camera unavailable</p>
                    <p className="mx-auto mt-2 max-w-sm text-xs text-muted">{error}</p>
                  </div>
                </div>
              )}
              {status === 'idle' && (
                <div className="absolute inset-0 overflow-hidden">
                  <HeroCanvas className="absolute inset-0 h-full w-full" />
                  <div className="absolute inset-0 bg-gradient-to-t from-ink/95 via-ink/45 to-ink/75" />
                  <div className="relative grid h-full place-items-center px-6 text-center">
                    <div>
                      <span className="eyebrow">Live preview · processed on this device</span>
                      <p className="mt-2 font-display text-3xl sm:text-4xl">Ready when you are.</p>
                      <p className="mx-auto mt-3 max-w-sm text-xs leading-relaxed text-muted">
                        Stand back so your head, shoulders and hips are in frame, then pick a
                        garment in Discover. Nothing is uploaded — frames stay in this tab.
                      </p>
                      <div className="mt-5 flex flex-wrap items-center justify-center gap-2 text-[10px]">
                        {['Stand back', 'Shoulders in frame', 'Choose a garment'].map(step => (
                          <span key={step}
                                className="rounded-full border border-line/70 bg-ink/60 px-2.5 py-1
                                           text-muted backdrop-blur">
                            {step}
                          </span>
                        ))}
                      </div>
                    </div>
                  </div>
                </div>
              )}
            </div>
          </div>
        </div>

        <aside className="space-y-4">
          <div className="space-y-4 rounded-xl border border-line bg-panel/60 p-5">
            {status === 'idle' || status === 'error' ? (
              <button className="btn-primary w-full" onClick={() => void start()}>
                Start camera
              </button>
            ) : (
              <button className="btn-ghost w-full" onClick={stop}>Stop camera</button>
            )}

            <div className="flex flex-wrap gap-2">
              {(['upper', 'lower', 'overall'] as GarmentCategory[]).map(value => (
                <button key={value}
                        className={`chip flex-1 ${category === value ? 'chip-on' : ''}`}
                        onClick={() => { setCategory(value); smoother.current.reset(); }}>
                  {value === 'overall' ? 'Full body' : value}
                </button>
              ))}
            </div>

            <Slider label="Opacity" value={opacity} min={0.4} max={1} step={0.02}
                    onChange={setOpacacity} />
            <Slider label="Body shading" value={shade} min={0} max={0.95} step={0.02}
                    onChange={setShade} />
            <Slider label="Edge softness" value={feather} min={0} max={0.18} step={0.005}
                    onChange={setFeather} />

            {selected && (
              <div className="border-t border-line/70 pt-3">
                <p className="eyebrow">Wearing</p>
                <p className="mt-1 line-clamp-2 text-[13px]">{selected.title}</p>
                <p className="text-[11px] text-muted">{selected.brand}</p>
              </div>
            )}
          </div>

          <div className="rounded-xl border border-amber-500/25 bg-amber-500/5 p-4 text-[11px]
                          leading-relaxed text-amber-100/80">
            <p className="mb-1 font-semibold uppercase tracking-wider text-amber-200/90">
              What this is not
            </p>
            Not generative AI, not real fabric simulation, and not a fit or size guarantee.
            It is a pose-tracked overlay that turns with your body. Use Studio for the
            photoreal diffusion result.
          </div>
        </aside>
      </div>

      <AnimatePresence>
        {selected && status === 'tracking' && (
          <motion.p initial={{ opacity: 0 }} animate={{ opacity: 1 }}
                    className="text-[11px] text-muted">
            Garment anchor is smoothed with a low-latency filter. If it drifts, stand square
            to the camera and keep both shoulders visible.
          </motion.p>
        )}
      </AnimatePresence>
    </div>
  );
}

function StatusPill({ status, fps }: { status: Status; fps: number }) {
  const label = {
    idle: 'Standby', loading: 'Starting…', tracking: `Tracking · ${fps} fps`,
    nobody: 'No pose detected', error: 'Unavailable',
  }[status];
  const tone = status === 'tracking' ? 'border-lime/50 text-lime'
    : status === 'error' ? 'border-red-500/40 text-red-200'
    : 'border-line text-muted';
  // Which backend is inferring the pose. Worth surfacing: on a machine without
  // GPU acceleration the pose rate drops, and this explains why.
  const engine = poseEngine();
  return (
    <span className={`rounded-full border px-3 py-1.5 text-[11px] ${tone}`}
          title={engine ? `Pose backend: ${engine}` : undefined}>
      {label}
    </span>
  );
}

function Slider({ label, value, min, max, step, onChange }: {
  label: string; value: number; min: number; max: number; step: number;
  onChange: (v: number) => void;
}) {
  return (
    <label className="block">
      <span className="mb-1 flex justify-between text-[11px] text-muted">
        {label}
        <span className="font-mono">{Math.round((value - min) / (max - min) * 100)}%</span>
      </span>
      <input type="range" min={min} max={max} step={step} value={value}
             className="w-full accent-lime"
             onChange={e => onChange(Number(e.target.value))} />
    </label>
  );
}

/** When no pose exists, keep the last shape centred instead of exploding. */
function fallbackQuad(landmarks: Landmark[] | undefined, category: GarmentCategory): Landmark[] {
  if (landmarks && landmarks.length > 12) {
    return garmentQuad(readPose(landmarks), category);
  }
  const width = category === 'lower' ? 0.22 : 0.26;
  const top = 0.34;
  const bottom = category === 'lower' ? 0.92 : category === 'overall' ? 0.9 : 0.6;
  return [
    { x: 0.5 - width / 2, y: top },
    { x: 0.5 + width / 2, y: top },
    { x: 0.5 + width / 2 + 0.02, y: bottom },
    { x: 0.5 - width / 2 - 0.02, y: bottom },
  ];
}
