import { motion } from 'framer-motion';
import { useEffect, useRef, useState } from 'react';
import * as THREE from 'three';
import { api, type Product } from '../lib/api';
import { colourFor, formatMoney } from '../lib/format';

/**
 * Small Three.js turntable for the selected garment.
 *
 * A billboarded plane with the real product photo, floating on a plinth with a
 * soft ground shadow. It is a showcase object, not a physics simulation — the
 * copy on screen says exactly that.
 */
export function GarmentStage({ product }: { product: Product | null }) {
  const mountRef = useRef<HTMLDivElement>(null);
  const [empty, setEmpty] = useState(!product);

  useEffect(() => {
    setEmpty(!product);
    const mount = mountRef.current;
    if (!mount) return;

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(38, 1, 0.1, 100);
    camera.position.set(0, 0.05, 4.2);

    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 1.8));
    renderer.setClearAlpha(0);
    mount.appendChild(renderer.domElement);
    renderer.domElement.style.width = '100%';
    renderer.domElement.style.height = '100%';
    renderer.domElement.style.display = 'block';

    const group = new THREE.Group();
    scene.add(group);

    // Plinth: a thin dark disc that catches the garment visually.
    const plinth = new THREE.Mesh(
      new THREE.CylinderGeometry(1.45, 1.5, 0.04, 64),
      new THREE.MeshStandardMaterial({ color: 0x1b1f18, roughness: 0.85, metalness: 0.1 }),
    );
    plinth.position.y = -1.42;
    scene.add(plinth);

    const rim = new THREE.Mesh(
      new THREE.TorusGeometry(1.47, 0.008, 8, 96),
      new THREE.MeshBasicMaterial({ color: 0xd2f39b, transparent: true, opacity: 0.55 }),
    );
    rim.rotation.x = Math.PI / 2;
    rim.position.y = -1.4;
    scene.add(rim);

    scene.add(new THREE.AmbientLight(0xffffff, 1.25));
    const key = new THREE.DirectionalLight(0xf2ffd9, 2.1);
    key.position.set(2.5, 3.5, 3);
    scene.add(key);
    const fill = new THREE.DirectionalLight(0x9fc47a, 0.7);
    fill.position.set(-3, -1, 2);
    scene.add(fill);

    const plane = new THREE.Mesh(
      new THREE.PlaneGeometry(1.7, 2.27),
      new THREE.MeshBasicMaterial({ transparent: true, opacity: 0 }),
    );
    plane.position.y = -0.05;
    group.add(plane);

    let texture: THREE.Texture | null = null;
    let disposed = false;

    if (product) {
      api.productImage(product.id)
        .then(blob => {
          if (disposed) return;
          const url = URL.createObjectURL(blob);
          new THREE.TextureLoader().load(url, loaded => {
            URL.revokeObjectURL(url);
            if (disposed) { loaded.dispose(); return; }
            texture = loaded;
            (plane.material as THREE.MeshBasicMaterial).map = loaded;
            (plane.material as THREE.MeshBasicMaterial).transparent = true;
            (plane.material as THREE.MeshBasicMaterial).needsUpdate = true;
            setEmpty(false);
          });
        })
        .catch(() => undefined);
    }

    const resize = () => {
      const { clientWidth: width, clientHeight: height } = mount;
      if (!width || !height) return;
      renderer.setSize(width, height, false);
      camera.aspect = width / height;
      camera.updateProjectionMatrix();
    };
    resize();
    const observer = new ResizeObserver(resize);
    observer.observe(mount);

    const pointer = { x: 0, y: 0, tx: 0, ty: 0 };
    const onMove = (event: PointerEvent) => {
      const rect = mount.getBoundingClientRect();
      pointer.tx = ((event.clientX - rect.left) / rect.width - 0.5) * 2;
      pointer.ty = ((event.clientY - rect.top) / rect.height - 0.5) * 2;
    };
    mount.addEventListener('pointermove', onMove, { passive: true });

    const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    let frame = 0;
    const clock = new THREE.Clock();

    const tick = () => {
      frame = requestAnimationFrame(tick);
      const t = clock.getElapsedTime();
      pointer.x += (pointer.tx - pointer.x) * 0.06;
      pointer.y += (pointer.ty - pointer.y) * 0.06;

      // Slow idle rotation, offset by the pointer: the garment turns, the plinth stays.
      group.rotation.y = (reduce ? 0 : Math.sin(t * 0.22) * 0.42) + pointer.x * 0.5;
      group.position.y = reduce ? 0 : Math.sin(t * 0.85) * 0.03;
      plane.rotation.x = pointer.y * 0.06;
      rim.material.opacity = 0.4 + Math.sin(t * 1.4) * 0.12;

      renderer.render(scene, camera);
    };
    tick();

    return () => {
      disposed = true;
      cancelAnimationFrame(frame);
      observer.disconnect();
      mount.removeEventListener('pointermove', onMove);
      texture?.dispose();
      plane.geometry.dispose();
      (plane.material as THREE.Material).dispose();
      plinth.geometry.dispose();
      (plinth.material as THREE.Material).dispose();
      rim.geometry.dispose();
      (rim.material as THREE.Material).dispose();
      renderer.dispose();
      if (renderer.domElement.parentNode === mount) mount.removeChild(renderer.domElement);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [product?.id]);

  return (
    <div className="overflow-hidden rounded-xl border border-line bg-gradient-to-b from-panel to-carbon">
      <div className="flex items-center justify-between px-4 pt-3">
        <p className="eyebrow">Garment</p>
        <span className="font-mono text-[9px] text-muted/70">webgl · turntable</span>
      </div>

      <div className="relative">
        <div ref={mountRef} className="h-[300px] w-full" />
        {empty && (
          <div className="pointer-events-none absolute inset-0 grid place-items-center p-6 text-center">
            <div>
              <div
                className="mx-auto mb-3 h-10 w-10 rounded-full border border-line"
                style={{ background: colourFor(product?.color_family ?? null) }}
              />
              <p className="text-xs text-muted">
                {product ? 'Loading garment…' : 'Pick a product in Discover'}
              </p>
            </div>
          </div>
        )}
      </div>

      {product && (
        <motion.div
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          className="space-y-1 border-t border-line/70 px-4 py-3"
        >
          <p className="truncate text-[13px]">{product.title}</p>
          <p className="flex items-center justify-between text-[11px] text-muted">
            <span className="truncate">{product.brand || product.source_name}</span>
            <span className="shrink-0 font-mono text-lime/90">
              {formatMoney(product.price, product.currency, product.currency_symbol)}
            </span>
          </p>
          {product.tryon_quality !== null && (
            <p className="font-mono text-[10px] text-muted/70">
              try-on suitability {Math.round(product.tryon_quality * 100)}%
            </p>
          )}
        </motion.div>
      )}
    </div>
  );
}
