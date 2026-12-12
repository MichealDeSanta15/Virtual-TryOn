/**
 * Browser pose tracking with MediaPipe Tasks (WASM, runs on the user's machine).
 *
 * The model file is served from this app's own /models route, never a third
 * party CDN, so the page keeps working offline on a trusted LAN and no video
 * leaves the device.
 *
 * Detection lives in a worker (see poseWorker.ts). This module owns the frame
 * hand-off: it snapshots the camera into a downscaled `ImageBitmap` — copied off
 * the main thread — and posts one only while the worker is idle. `detect` never
 * blocks; it returns the most recent landmarks, so a slow device drops the pose
 * rate instead of the frame rate. If workers or the WASM runtime are unusable
 * the whole thing falls back to detecting inline.
 */
import type { PoseLandmarker } from '@mediapipe/tasks-vision';
import type { Landmark } from './warp';
import type { PoseResponse } from './poseWorker';

export const MODEL_URL = '/models/pose_landmarker_lite.task';
// Served by the Python app from edgeai/web/wasm so the mirror works offline and
// the video/landmarks never leave the device. No third-party CDN at runtime.
export const WASM_URL = '/wasm';

/**
 * Frames are downscaled before inference. MediaPipe normalises landmark
 * coordinates, so a 480px frame anchors the garment exactly as a 1280px one
 * would, for a fraction of the work.
 */
const DETECT_WIDTH = 480;

/**
 * Fastest pose rate we ever ask for. A mirror does not need more: the garment is
 * warped every render frame, and the smoother interpolates between poses.
 */
const MIN_SEND_INTERVAL = 30;

/**
 * Inference is allowed to occupy this multiple of the interval it is measured
 * at. Anything above 2.0 would keep the worker permanently busy; 1.6 leaves
 * roughly a third of the machine for the compositor, the camera pipeline and
 * the rest of the page.
 */
const INFERENCE_SHARE = 1.6;

export interface TrackResult {
  landmarks: Landmark[] | undefined;
  inferenceMs: number;
}

let worker: Worker | null = null;
let workerReady = false;
let inFlight = false;
/** Latest pose from the worker, replayed on every animation frame. */
let landmarks: Landmark[] | undefined;
let inferenceMs = 0;
let delegate = '';
/** Pacing: how long to wait between frames, derived from the measured cost. */
let sendInterval = MIN_SEND_INTERVAL;
let lastSend = -Infinity;

/** Inline fallback, used only when the worker cannot run. */
let inline: PoseLandmarker | null = null;
let scratch: HTMLCanvasElement | null = null;
let scratchCtx: CanvasRenderingContext2D | null = null;

let starting: Promise<void> | null = null;
let started = false;

export function poseLoading() { return starting !== null && !started; }

function accept(data: PoseResponse) {
  if (data.type === 'result') {
    if (data.landmarks) landmarks = data.landmarks;
    inferenceMs = data.inferenceMs;
    // The worker is free for another frame. Pacing on this rather than a timer
    // means the pose rate self-tunes to whatever the device can actually do.
    inFlight = false;
    // Keep inference from owning the machine. A slow device gets a lower pose
    // rate but a smooth mirror, which is the right way round: the render loop
    // is what the user notices.
    sendInterval = Math.max(MIN_SEND_INTERVAL, inferenceMs * INFERENCE_SHARE);
  }
}

/** The inline engine: same model, but it blocks the caller. */
async function startInline() {
  if (inline) return;
  // Imported here rather than at the top of the file so the Discover page does
  // not download a pose runtime it cannot use; only the mirror pulls it in.
  const { FilesetResolver, PoseLandmarker } = await import('@mediapipe/tasks-vision');
  const vision = await FilesetResolver.forVisionTasks(WASM_URL);
  inline = await PoseLandmarker.createFromOptions(vision, {
    baseOptions: { modelAssetPath: MODEL_URL, delegate: 'GPU' },
    runningMode: 'VIDEO',
    numPoses: 1,
    minPoseDetectionConfidence: 0.5,
    minPosePresenceConfidence: 0.5,
    minTrackingConfidence: 0.5,
    outputSegmentationMasks: false,
  });
  delegate = 'inline';
}

function startWorker(): Promise<void> {
  return new Promise<void>((resolve, reject) => {
    const w = new Worker(new URL('./poseWorker.ts', import.meta.url));
    let settled = false;

    w.onmessage = (event: MessageEvent<PoseResponse>) => {
      const data = event.data;
      if (data.type === 'ready') {
        delegate = data.delegate;
        settled = true;
        resolve();
        return;
      }
      if (data.type === 'failed') {
        settled = true;
        w.terminate();
        reject(new Error(data.message));
        return;
      }
      accept(data);
    };

    w.onerror = event => {
      const message = event.message || 'pose worker failed to start';
      if (!settled) {
        settled = true;
        w.terminate();
        reject(new Error(message));
        return;
      }
      // Died after startup: give the feature back to the inline engine rather
      // than leaving the mirror frozen on stale landmarks.
      worker = null;
      workerReady = false;
      inFlight = false;
      w.terminate();
      void startInline().catch(() => { /* mirror degrades to the fallback quad */ });
    };

    worker = w;
    w.postMessage({ type: 'init' });
  });
}

export function loadPose(): Promise<void> {
  if (started) return Promise.resolve();
  if (starting) return starting;
  starting = (async () => {
    if (typeof Worker !== 'undefined') {
      try {
        await startWorker();
        workerReady = true;
        started = true;
        return;
      } catch {
        worker = null;
      }
    }
    await startInline();
    started = true;
  })();
  return starting;
}

export async function disposePose() {
  worker?.terminate();
  worker = null;
  workerReady = false;
  inFlight = false;
  landmarks = undefined;
  inferenceMs = 0;
  delegate = '';
  sendInterval = MIN_SEND_INTERVAL;
  lastSend = -Infinity;
  await inline?.close();
  inline = null;
  starting = null;
  started = false;
}

function downscaled(video: HTMLVideoElement, width: number, height: number) {
  if (!scratch) {
    scratch = document.createElement('canvas');
    scratchCtx = scratch.getContext('2d', { willReadFrequently: false });
  }
  if (scratch.width !== width || scratch.height !== height) {
    scratch.width = width;
    scratch.height = height;
  }
  if (!scratchCtx) return null;
  scratchCtx.drawImage(video, 0, 0, width, height);
  return scratch;
}

/** A downscaled snapshot of the current camera frame, or null if there is none. */
async function grabFrame(video: HTMLVideoElement): Promise<ImageBitmap | null> {
  const vw = video.videoWidth;
  const vh = video.videoHeight;
  if (!vw || !vh) return null;

  const scale = Math.min(1, DETECT_WIDTH / vw);
  const width = Math.max(1, Math.round(vw * scale));
  const height = Math.max(1, Math.round(vh * scale));

  try {
    // Resize during the copy so the transfer carries ~480px, not 720p.
    return await createImageBitmap(video, {
      resizeWidth: width, resizeHeight: height, resizeQuality: 'low',
    });
  } catch {
    const canvas = downscaled(video, width, height);
    return canvas ? await createImageBitmap(canvas) : null;
  }
}

async function sendFrame(video: HTMLVideoElement, timestamp: number) {
  try {
    const bitmap = await grabFrame(video);
    if (!bitmap) {
      inFlight = false;
      return;
    }
    if (!worker) {
      bitmap.close();
      inFlight = false;
      return;
    }
    worker.postMessage({ type: 'frame', bitmap, timestamp }, [bitmap]);
  } catch {
    inFlight = false;
  }
}

function detectInline(video: HTMLVideoElement, timestamp: number): TrackResult {
  if (!inline) return { landmarks: undefined, inferenceMs: 0 };
  const started = performance.now();
  let found: Landmark[] | undefined;
  try {
    const result = inline.detectForVideo(video, timestamp);
    const first = result.landmarks?.[0];
    if (first) {
      found = first.map(p => ({
        x: p.x, y: p.y, z: p.z,
        visibility: (p as unknown as { visibility?: number }).visibility,
      }));
    }
  } catch {
    found = undefined;
  }
  return { landmarks: found, inferenceMs: performance.now() - started };
}

/**
 * Latest pose. Never blocks: it kicks off a worker frame when one is free and
 * returns immediately, so the render loop always runs at display rate.
 */
export function detect(video: HTMLVideoElement, timestamp: number): TrackResult {
  if (inline) return detectInline(video, timestamp);
  if (worker && workerReady && !inFlight && timestamp - lastSend >= sendInterval) {
    inFlight = true;
    lastSend = timestamp;
    void sendFrame(video, timestamp);
  }
  return { landmarks, inferenceMs };
}

/** Which engine is running; surfaced in the mirror's status line. */
export function poseEngine() { return delegate; }
