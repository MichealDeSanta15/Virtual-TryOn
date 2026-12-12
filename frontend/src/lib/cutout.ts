import { matteGarment } from '../ar/matte';

/**
 * Turn a catalog photo into a transparent garment cut-out for the showcase.
 *
 * Store photos are shot on white, so drawing one over a dark section shows a
 * white rectangle. `matteGarment` already solves this for the AR mirror; here
 * its colour and alpha bitmaps are composited once and cached as an object URL.
 *
 * Returns `clean: false` when the photo did not look like a studio shot. The
 * caller then shows it in a light card instead of pretending it was cut out.
 */
export interface Cutout {
  url: string;
  clean: boolean;
  width: number;
  height: number;
}

const cache = new Map<number, Promise<Cutout>>();

export function garmentCutout(productId: number, blob: Blob): Promise<Cutout> {
  const hit = cache.get(productId);
  if (hit) return hit;
  const job = build(blob);
  cache.set(productId, job);
  return job;
}

async function build(blob: Blob): Promise<Cutout> {
  const bitmap = await createImageBitmap(blob);
  try {
    const { colour, alpha } = await matteGarment(bitmap);
    const width = colour.width;
    const height = colour.height;
    const canvas = document.createElement('canvas');
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext('2d')!;
    ctx.drawImage(colour, 0, 0);
    if (alpha) {
      ctx.globalCompositeOperation = 'destination-in';
      ctx.drawImage(alpha, 0, 0, width, height);
    }
    const url = await new Promise<string>((resolve, reject) => {
      canvas.toBlob(
        out => (out ? resolve(URL.createObjectURL(out)) : reject(new Error('cutout failed'))),
        'image/png',
      );
    });
    return { url, clean: Boolean(alpha), width, height };
  } finally {
    bitmap.close();
  }
}