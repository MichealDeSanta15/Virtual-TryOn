/**
 * Pose-anchored garment warping.
 *
 * This is deliberately 2D: landmarks give a torso quad, a 4x6 mesh is warped
 * onto it, and the result is shaded by local body luminance so folds read. It is
 * NOT cloth simulation and NOT generative AI — the UI says so everywhere.
 */

export type Landmark = { x: number; y: number; z?: number; visibility?: number };

/** MediaPipe Pose landmark indices we actually use. */
export const POSE = {
  nose: 0,
  leftShoulder: 11, rightShoulder: 12,
  leftElbow: 13, rightElbow: 14,
  leftWrist: 15, rightWrist: 16,
  leftHip: 23, rightHip: 24,
  leftKnee: 25, rightKnee: 26,
  leftAnkle: 27, rightAnkle: 28,
} as const;

export type GarmentCategory = 'upper' | 'lower' | 'overall';

export interface AnchorRig {
  /** Shoulder inset as a fraction of shoulder width. */
  shoulderInset: number;
  /** How far the garment hangs past the hip line, as a fraction of torso length. */
  hemDrop: number;
  /** Extra width on each side at the hem, as a fraction of hip width. */
  flare: number;
  /** Horizontal reach of the sleeve as a fraction of upper-arm length. */
  sleeve: number;
  /** Vertical offset of the collar above the shoulder line. */
  collarLift: number;
}

export const RIGS: Record<GarmentCategory, AnchorRig> = {
  upper:   { shoulderInset: 0.08, hemDrop: 0.22, flare: 0.10, sleeve: 0.55, collarLift: 0.10 },
  lower:   { shoulderInset: 0.16, hemDrop: 0.95, flare: 0.16, sleeve: 0.00, collarLift: 0.28 },
  overall: { shoulderInset: 0.08, hemDrop: 0.85, flare: 0.22, sleeve: 0.55, collarLift: 0.10 },
};

const dist = (a: Landmark, b: Landmark) => Math.hypot(b.x - a.x, b.y - a.y);
const mid = (a: Landmark, b: Landmark): Landmark => ({
  x: (a.x + b.x) / 2, y: (a.y + b.y) / 2, z: ((a.z ?? 0) + (b.z ?? 0)) / 2,
});

const visible = (l?: Landmark, threshold = 0.4) =>
  !!l && (l.visibility === undefined || l.visibility >= threshold);

export interface PoseFrame {
  ready: boolean;
  shoulderMid: Landmark;
  hipMid: Landmark;
  shoulderWidth: number;
  hipWidth: number;
  torsoLength: number;
  /** Rotation of the shoulder line in radians, for leaning bodies. */
  tilt: number;
  leftElbow?: Landmark;
  rightElbow?: Landmark;
  leftWrist?: Landmark;
  rightWrist?: Landmark;
  leftHip?: Landmark;
  rightHip?: Landmark;
}

export function readPose(lm: Landmark[] | undefined): PoseFrame {
  const empty: PoseFrame = {
    ready: false,
    shoulderMid: { x: 0.5, y: 0.35 }, hipMid: { x: 0.5, y: 0.6 },
    shoulderWidth: 0.2, hipWidth: 0.18, torsoLength: 0.25, tilt: 0,
  };
  if (!lm || lm.length < 25) return empty;

  const ls = lm[POSE.leftShoulder], rs = lm[POSE.rightShoulder];
  const lh = lm[POSE.leftHip], rh = lm[POSE.rightHip];
  // A garment cannot be anchored without both shoulders; hips are preferred but
  // a rough estimate keeps the rig stable when the legs are out of frame.
  if (!visible(ls) || !visible(rs)) return empty;

  const shoulderMid = mid(ls, rs);
  let hipMid: Landmark;
  let hipWidth: number;
  if (visible(lh) && visible(rh)) {
    hipMid = mid(lh, rh);
    hipWidth = dist(lh, rh);
  } else {
    hipWidth = dist(ls, rs) * 0.85;
    hipMid = { x: shoulderMid.x, y: shoulderMid.y + hipWidth * 1.15 };
  }

  const shoulderWidth = dist(ls, rs);
  const torsoLength = Math.max(1e-4, dist(shoulderMid, hipMid));

  return {
    ready: true,
    shoulderMid, hipMid, shoulderWidth, hipWidth, torsoLength,
    tilt: Math.atan2(rs.y - ls.y, rs.x - ls.x),
    leftElbow: lm[POSE.leftElbow], rightElbow: lm[POSE.rightElbow],
    leftWrist: lm[POSE.leftWrist], rightWrist: lm[POSE.rightWrist],
    leftHip: lh, rightHip: rh,
  };
}

/**
 * The garment quad in normalised video space: top-left, top-right, bottom-right,
 * bottom-left. This is the destination the garment texture is warped into.
 */
export function garmentQuad(pose: PoseFrame, category: GarmentCategory): Landmark[] {
  const rig = RIGS[category];
  const sw = pose.shoulderWidth;
  const hw = pose.hipWidth;

  // Garments sit outside the shoulder joints a little, not inside.
  const topInset = 1 - rig.shoulderInset;
  const topHalf = (sw / 2) * topInset;
  const bottomHalf = (hw / 2) * (1 + rig.flare);

  const topY = pose.shoulderMid.y - pose.torsoLength * rig.collarLift;
  const bottomY = category === 'upper'
    ? pose.hipMid.y + pose.torsoLength * rig.hemDrop
    : pose.hipMid.y + pose.torsoLength * rig.hemDrop;

  const halfHeight = Math.max(1e-4, bottomY - topY);
  // Leaning: shift the hem with the body's tilt so the garment does not stay
  // axis-aligned while the person rotates.
  const shift = Math.tan(pose.tilt) * halfHeight * 0.5;

  return [
    { x: pose.shoulderMid.x - topHalf, y: topY },
    { x: pose.shoulderMid.x + topHalf, y: topY },
    { x: pose.hipMid.x + bottomHalf + shift, y: bottomY },
    { x: pose.hipMid.x - bottomHalf + shift, y: bottomY },
  ];
}

export interface MeshPoint { x: number; y: number }

/**
 * Build a `cols` x `rows` mesh inside a quad by bilinear interpolation, with a
 * vertical bow so the garment curves with the torso instead of looking flat.
 * Returns source (texture) and destination (screen) coordinates for each vertex.
 */
export function buildMesh(
  quad: Landmark[], cols: number, rows: number,
  bow = 0.06, sway = 0,
): { src: MeshPoint[]; dst: MeshPoint[]; cols: number; rows: number } {
  const [tl, tr, br, bl] = quad;
  const src: MeshPoint[] = [];
  const dst: MeshPoint[] = [];

  const lerp = (a: number, b: number, t: number) => a + (b - a) * t;

  for (let r = 0; r <= rows; r++) {
    const v = r / rows;
    for (let c = 0; c <= cols; c++) {
      const u = c / cols; // explicit: u spans columns
      // Bilinear point inside the quad.
      const topX = lerp(tl.x, tr.x, u), topY = lerp(tl.y, tr.y, u);
      const botX = lerp(bl.x, br.x, u), botY = lerp(bl.y, br.y, u);
      let x = lerp(topX, botX, v);
      let y = lerp(topY, botY, v);

      // Bulge the middle outward from the centre line: cloth over a chest.
      const centre = 0.5;
      const bulge = Math.sin(u * Math.PI) * bow * (0.35 + v * 0.65);
      x += (u < centre ? -1 : 1) * bulge * 0.35;
      // Sway: hem lag behind fast body motion, strongest at the bottom edge.
      x += sway * Math.pow(v, 2);

      dst.push({ x, y });
      src.push({ x: u, y: v });
    }
  }
  return { src, dst, cols, rows };
}

/** One-euro-ish smoother: low latency, kills landmark jitter. */
export class Smoother {
  private value: number | null = null;
  private readonly minAlpha: number;
  private readonly maxAlpha: number;

  constructor(minAlpha = 0.12, maxAlpha = 0.75) {
    this.minAlpha = minAlpha;
    this.maxAlpha = maxAlpha;
  }

  step(next: number): number {
    if (this.value === null) { this.value = next; return next; }
    const delta = Math.abs(next - this.value);
    // Fast motion -> trust the new sample; slow motion -> smooth hard.
    const alpha = Math.min(this.maxAlpha, this.minAlpha + delta * 4);
    this.value = this.value + alpha * (next - this.value);
    return this.value;
  }

  reset() { this.value = null; }
}

/** Smooth a whole quad with persistent per-vertex smoothers. */
export class QuadSmoother {
  private sx = [0, 1, 2, 3].map(() => new Smoother());
  private sy = [0, 1, 2, 3].map(() => new Smoother());

  step(quad: Landmark[]): Landmark[] {
    return quad.map((p, i) => ({
      x: this.sx[i].step(p.x),
      y: this.sy[i].step(p.y),
    }));
  }

  reset() { this.sx.forEach(s => s.reset()); this.sy.forEach(s => s.reset()); }
}

export const clamp01 = (v: number) => Math.max(0, Math.min(1, v));
