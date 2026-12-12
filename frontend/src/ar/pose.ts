/**
 * Browser pose tracking with MediaPipe Tasks (WASM, runs on the user's machine).
 *
 * The model file is served from this app's own /models route, never a third
 * party CDN, so the page keeps working offline on a trusted LAN and no video
 * leaves the device.
 */
import { FilesetResolver, PoseLandmarker } from '@mediapipe/tasks-vision';
import type { Landmark } from './warp';

let landmarker: PoseLandmarker | null = null;
let loading: Promise<PoseLandmarker> | null = null;

export const MODEL_URL = '/models/pose_landmarker_lite.task';
// Served by the Python app from edgeai/web/wasm so the mirror works offline and
// the video/landmarks never leave the device. No third-party CDN at runtime.
export const WASM_URL = '/wasm';

export function poseLoading() { return loading !== null && landmarker === null; }

export async function loadPose(): Promise<PoseLandmarker> {
  if (landmarker) return landmarker;
  if (loading) return loading;
  loading = (async () => {
    const vision = await FilesetResolver.forVisionTasks(WASM_URL);
    landmarker = await PoseLandmarker.createFromOptions(vision, {
      baseOptions: { modelAssetPath: MODEL_URL, delegate: 'GPU' },
      runningMode: 'VIDEO',
      numPoses: 1,
      minPoseDetectionConfidence: 0.5,
      minPosePresenceConfidence: 0.5,
      minTrackingConfidence: 0.5,
      outputSegmentationMasks: false,
    });
    return landmarker;
  })();
  return loading;
}

export async function disposePose() {
  await landmarker?.close();
  landmarker = null;
  loading = null;
}

export interface TrackResult {
  landmarks: Landmark[] | undefined;
  inferenceMs: number;
}

/** Detect on a video element. `timestamp` must strictly increase. */
export function detect(video: HTMLVideoElement, timestamp: number): TrackResult {
  if (!landmarker) return { landmarks: undefined, inferenceMs: 0 };
  const started = performance.now();
  let landmarks: Landmark[] | undefined;
  try {
    const result = landmarker.detectForVideo(video, timestamp);
    const first = result.landmarks?.[0];
    if (first) {
      landmarks = first.map(p => ({ x: p.x, y: p.y, z: p.z, visibility: (p as unknown as { visibility?: number }).visibility }));
    }
  } catch {
    landmarks = undefined;
  }
  return { landmarks, inferenceMs: performance.now() - started };
}
