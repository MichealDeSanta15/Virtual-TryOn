/**
 * Pose inference, off the main thread.
 *
 * MediaPipe's landmarker is synchronous. On a CPU/WASM fallback a single frame
 * costs around 100 ms, and running that inside the render loop pinned the mirror
 * at 5 fps however cheap the drawing was — measured, not assumed. Detection in a
 * worker keeps the compositor at display rate: the garment is warped with the
 * newest landmarks and catches up the moment a fresh pose arrives.
 *
 * A *classic* worker is deliberate. MediaPipe loads its WASM runtime with
 * `importScripts`, which module workers refuse; the bundle is still written with
 * ES imports and Vite flattens it into a single script.
 */
import { FilesetResolver, PoseLandmarker } from '@mediapipe/tasks-vision';
import type { Landmark } from './warp';

const MODEL_URL = '/models/pose_landmarker_lite.task';
const WASM_URL = '/wasm';

export type PoseRequest =
  | { type: 'init' }
  | { type: 'frame'; bitmap: ImageBitmap; timestamp: number };

export type PoseResponse =
  | { type: 'ready'; delegate: string }
  | { type: 'result'; landmarks: Landmark[] | undefined; inferenceMs: number }
  | { type: 'failed'; message: string };

// DOM types describe `self` as a window here; the worker global has the methods
// this file actually needs, so name them rather than pulling in a whole lib.
const ctx = self as unknown as {
  onmessage: ((event: MessageEvent<PoseRequest>) => void) | null;
  postMessage: (message: PoseResponse, transfer?: Transferable[]) => void;
};

type Delegate = 'GPU' | 'CPU';

let landmarker: PoseLandmarker | null = null;
let lastTimestamp = 0;

function build(delegate: Delegate) {
  return FilesetResolver.forVisionTasks(WASM_URL).then(vision =>
    PoseLandmarker.createFromOptions(vision, {
      baseOptions: { modelAssetPath: MODEL_URL, delegate },
      runningMode: 'VIDEO',
      numPoses: 1,
      minPoseDetectionConfidence: 0.5,
      minPosePresenceConfidence: 0.5,
      minTrackingConfidence: 0.5,
      outputSegmentationMasks: false,
    }));
}

/**
 * Prefer the GPU delegate, which is several times faster on real hardware, but
 * keep the mirror working where it is unavailable (software rendering, some
 * drivers) instead of failing the whole feature.
 */
async function init(): Promise<string> {
  try {
    landmarker = await build('GPU');
    return 'GPU';
  } catch {
    landmarker = await build('CPU');
    return 'CPU';
  }
}

function onFrame(bitmap: ImageBitmap, timestamp: number) {
  if (!landmarker) {
    bitmap.close();
    return;
  }

  const started = performance.now();
  let landmarks: Landmark[] | undefined;
  try {
    // MediaPipe requires strictly increasing timestamps; the main thread's clock
    // and this one share an origin but a queued frame could still arrive out of
    // order, so enforce it.
    lastTimestamp = Math.max(lastTimestamp + 1, timestamp);
    const result = landmarker.detectForVideo(bitmap, lastTimestamp);
    const first = result.landmarks?.[0];
    if (first) {
      landmarks = first.map(p => ({
        x: p.x,
        y: p.y,
        z: p.z,
        visibility: (p as unknown as { visibility?: number }).visibility,
      }));
    }
  } catch {
    landmarks = undefined;
  }
  // Release the frame before reporting, so the main thread can send another.
  bitmap.close();

  ctx.postMessage({ type: 'result', landmarks, inferenceMs: performance.now() - started });
}

ctx.onmessage = event => {
  const message = event.data;
  if (message.type === 'init') {
    init()
      .then(delegate => ctx.postMessage({ type: 'ready', delegate }))
      .catch(error =>
        ctx.postMessage({
          type: 'failed',
          message: error instanceof Error ? error.message : String(error),
        }));
    return;
  }
  onFrame(message.bitmap, message.timestamp);
};
