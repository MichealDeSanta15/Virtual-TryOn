/**
 * Turn a catalog product photo into a garment cut-out.
 *
 * Store photos are shot on a flat white studio background, and the garment
 * occupies maybe the middle third of the frame. Drawing that photo straight onto
 * the body quad produces a white card floating over the person — which is what
 * this module exists to prevent.
 *
 * Two steps, both cheap enough to run once per garment at load time:
 *
 *  1. **Background matte.** Estimate the backdrop colour from the border, then
 *     flood-fill inward from the edges, so only background *connected to the
 *     edge* is removed. A white stripe printed inside the garment survives,
 *     because it is not reachable from the border. The boundary is softened by a
 *     couple of pixels so the cut edge does not alias.
 *  2. **Content crop.** Trim to the bounding box of the surviving pixels, so the
 *     quad is filled by the garment instead of by its margins.
 *
 * If the matte would remove almost everything, the photo is assumed not to be a
 * studio shot and is returned unchanged — a garment that renders oddly is far
 * better than one that vanishes.
 */

export interface Matte {
  /** Garment pixels, cropped to content. */
  colour: ImageBitmap;
  /** Matching alpha mask, or null when no useful background was found. */
  alpha: ImageBitmap | null;
}

const MAX_EDGE = 640;          // working resolution; the mesh is 12x18 cells
const BG_TOLERANCE = 26;       // RGB distance still considered "background"
const ERODE = 1;               // px shaved off the cut before softening
const SOFT_EDGE = 2;           // px of alpha ramp along the cut
const MIN_KEEP = 0.06;         // give up if less than this fraction survives

type Pixels = { data: Uint8ClampedArray; width: number; height: number };

function readPixels(source: ImageBitmap): Pixels {
  const scale = Math.min(1, MAX_EDGE / Math.max(source.width, source.height));
  const width = Math.max(1, Math.round(source.width * scale));
  const height = Math.max(1, Math.round(source.height * scale));
  const canvas = document.createElement('canvas');
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext('2d', { willReadFrequently: true })!;
  ctx.drawImage(source, 0, 0, width, height);
  return { data: ctx.getImageData(0, 0, width, height).data, width, height };
}

/** Median-ish backdrop colour sampled from the four corners. */
function backgroundColour({ data, width, height }: Pixels) {
  const patch = Math.max(2, Math.round(Math.min(width, height) * 0.04));
  const points: [number, number][] = [];
  for (const [ox, oy] of [[0, 0], [width - patch, 0], [0, height - patch],
                          [width - patch, height - patch]] as [number, number][]) {
    for (let y = oy; y < oy + patch; y += 1) {
      for (let x = ox; x < ox + patch; x += 1) points.push([x, y]);
    }
  }
  const channel = (offset: number) => {
    const values = points.map(([x, y]) => data[(y * width + x) * 4 + offset]);
    values.sort((a, b) => a - b);
    return values[Math.floor(values.length / 2)];
  };
  return { r: channel(0), g: channel(1), b: channel(2) };
}

/**
 * Alpha for every pixel: 255 inside the garment, 0 in background reachable from
 * an edge. Iterative flood fill keeps the stack off the call stack for the
 * ~400k pixels a typical photo has.
 */
function buildAlpha(pixels: Pixels) {
  const { data, width, height } = pixels;
  const bg = backgroundColour(pixels);
  const count = width * height;
  const alpha = new Uint8ClampedArray(count).fill(255);
  const visited = new Uint8Array(count);
  const queue = new Int32Array(count);
  let head = 0;
  let tail = 0;

  const isBackground = (index: number) => {
    const p = index * 4;
    const dr = data[p] - bg.r;
    const dg = data[p + 1] - bg.g;
    const db = data[p + 2] - bg.b;
    return dr * dr + dg * dg + db * db <= BG_TOLERANCE * BG_TOLERANCE;
  };

  const push = (index: number) => {
    if (visited[index] || !isBackground(index)) return;
    visited[index] = 1;
    alpha[index] = 0;
    queue[tail++] = index;
  };

  for (let x = 0; x < width; x += 1) {
    push(x);
    push((height - 1) * width + x);
  }
  for (let y = 0; y < height; y += 1) {
    push(y * width);
    push(y * width + width - 1);
  }

  while (head < tail) {
    const index = queue[head++];
    const x = index % width;
    const y = (index - x) / width;
    if (x > 0) push(index - 1);
    if (x < width - 1) push(index + 1);
    if (y > 0) push(index - width);
    if (y < height - 1) push(index + width);
  }

  // The boundary pixels are a blend of garment and white backdrop, so they are
  // outside the tolerance and stay opaque. Over a light page that reads as a
  // clean edge; over the dark runway it reads as a white halo. Shave one pixel
  // off the silhouette before softening, using a snapshot so the erosion cannot
  // cascade through the same pass.
  if (ERODE > 0) {
    const before = new Uint8ClampedArray(alpha);
    for (let y = 1; y < height - 1; y += 1) {
      for (let x = 1; x < width - 1; x += 1) {
        const i = y * width + x;
        if (before[i] === 0) continue;
        if (before[i - 1] === 0 || before[i + 1] === 0 ||
            before[i - width] === 0 || before[i + width] === 0) {
          alpha[i] = 0;
        }
      }
    }
  }

  // Soften the cut edge by one pass of a 3x3 box blur over alpha only.
  if (SOFT_EDGE > 0) {
    const blurred = new Uint8ClampedArray(alpha);
    for (let y = 1; y < height - 1; y += 1) {
      for (let x = 1; x < width - 1; x += 1) {
        const i = y * width + x;
        blurred[i] = (
          alpha[i - width - 1] + alpha[i - width] + alpha[i - width + 1] +
          alpha[i - 1] + alpha[i] + alpha[i + 1] +
          alpha[i + width - 1] + alpha[i + width] + alpha[i + width + 1]
        ) / 9;
      }
    }
    return blurred;
  }
  return alpha;
}

function contentBox(alpha: Uint8ClampedArray, width: number, height: number) {
  let minX = width, minY = height, maxX = -1, maxY = -1;
  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      if (alpha[y * width + x] > 8) {
        if (x < minX) minX = x;
        if (x > maxX) maxX = x;
        if (y < minY) minY = y;
        if (y > maxY) maxY = y;
      }
    }
  }
  if (maxX < minX || maxY < minY) return null;
  return { x: minX, y: minY, w: maxX - minX + 1, h: maxY - minY + 1 };
}

/** Build the cut-out. Returns the original photo unchanged if keying fails. */
export async function matteGarment(source: ImageBitmap): Promise<Matte> {
  const pixels = readPixels(source);
  const alpha = buildAlpha(pixels);
  const box = contentBox(alpha, pixels.width, pixels.height);

  // If the flood fill ate nearly everything, this is not a studio shot.
  const kept = box ? (box.w * box.h) / (pixels.width * pixels.height) : 0;
  if (!box || kept < MIN_KEEP) {
    return { colour: source, alpha: null };
  }

  // Crop the colour image to the content box, at a size the GPU likes.
  const out = document.createElement('canvas');
  out.width = box.w;
  out.height = box.h;
  const outCtx = out.getContext('2d')!;
  outCtx.drawImage(source, box.x * source.width / pixels.width,
                   box.y * source.height / pixels.height,
                   box.w * source.width / pixels.width,
                   box.h * source.height / pixels.height,
                   0, 0, box.w, box.h);

  // Crop the alpha the same way.
  const mask = document.createElement('canvas');
  mask.width = box.w;
  mask.height = box.h;
  const maskCtx = mask.getContext('2d')!;
  const maskData = maskCtx.createImageData(box.w, box.h);
  for (let y = 0; y < box.h; y += 1) {
    for (let x = 0; x < box.w; x += 1) {
      const value = alpha[(y + box.y) * pixels.width + (x + box.x)];
      const p = (y * box.w + x) * 4;
      maskData.data[p] = 255;
      maskData.data[p + 1] = 255;
      maskData.data[p + 2] = 255;
      maskData.data[p + 3] = value;
    }
  }
  maskCtx.putImageData(maskData, 0, 0);

  const [colour, alphaBitmap] = await Promise.all([
    createImageBitmap(out),
    createImageBitmap(mask),
  ]);
  return { colour, alpha: alphaBitmap };
}
