import { useEffect, useRef } from 'react';

/**
 * Animated fabric surface. A fragment shader folds a flowing noise field into a
 * silk-like drape that leans toward the pointer — the studio's visual signature,
 * and the only place where "cloth" is decorative rather than functional.
 */
const VERT = `
attribute vec2 aPos;
varying vec2 vUv;
void main(){ vUv = aPos * .5 + .5; gl_Position = vec4(aPos, 0., 1.); }`;

const FRAG = `
precision highp float;
varying vec2 vUv;
uniform float uTime;
uniform vec2 uPointer;
uniform vec3 uA;
uniform vec3 uB;
uniform float uReduce;

float hash(vec2 p){ return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }

float noise(vec2 p){
  vec2 i = floor(p), f = fract(p);
  vec2 u = f * f * (3. - 2. * f);
  return mix(mix(hash(i), hash(i + vec2(1.,0.)), u.x),
             mix(hash(i + vec2(0.,1.)), hash(i + vec2(1.,1.)), u.x), u.y);
}

float fbm(vec2 p){
  float v = 0., a = .5;
  for(int i = 0; i < 5; i++){ v += a * noise(p); p *= 2.02; a *= .5; }
  return v;
}

void main(){
  vec2 uv = vUv;
  float t = uTime * (0.5 - uReduce * 0.49);
  // Pointer parallax warps the cloth around the cursor.
  vec2 p = uv - 0.5;
  float reach = smoothstep(.9, 0., length(p - (uPointer - .5)));
  vec2 flow = vec2(fbm(uv * 2.6 + t * .18), fbm(uv * 2.6 - t * .14));
  vec2 warped = uv + (flow - .5) * (.16 + reach * .1);

  float fold = fbm(warped * 4.2 + vec2(0., t * .3));
  // Vertical pleats read as a hanging garment rather than a cloudy texture.
  float pleat = sin((warped.x * 26.) + fold * 5.2 + t * .8) * .5 + .5;
  float shade = mix(fold, pleat, .42);

  vec3 col = mix(uA, uB, smoothstep(.25, .85, shade));
  // A soft directional sheen, as if lit from the upper left.
  float sheen = smoothstep(.65, 1., shade) * (1. - length(uv - vec2(.25, .8)));
  col += sheen * .22;
  // Vignette keeps the centre content readable over it.
  col *= 1. - smoothstep(.35, 1.05, length(p) * 1.55) * .55;
  gl_FragColor = vec4(col, 1.);
}`;

interface HeroCanvasProps {
  className?: string;
  colourA?: [number, number, number];
  colourB?: [number, number, number];
}

export function HeroCanvas({
  className = '',
  colourA = [0.043, 0.055, 0.039],
  colourB = [0.36, 0.45, 0.20],
}: HeroCanvasProps) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const pointer = useRef({ x: 0.5, y: 0.5, tx: 0.5, ty: 0.5 });

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;

    const gl = canvas.getContext('webgl', { antialias: false, alpha: false });
    if (!gl) return;

    const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

    const compile = (type: number, src: string) => {
      const shader = gl.createShader(type)!;
      gl.shaderSource(shader, src);
      gl.compileShader(shader);
      return shader;
    };
    const program = gl.createProgram()!;
    gl.attachShader(program, compile(gl.VERTEX_SHADER, VERT));
    gl.attachShader(program, compile(gl.FRAGMENT_SHADER, FRAG));
    gl.linkProgram(program);
    gl.useProgram(program);

    const buffer = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
    gl.bufferData(gl.ARRAY_BUFFER,
      new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    const aPos = gl.getAttribLocation(program, 'aPos');
    gl.enableVertexAttribArray(aPos);
    gl.vertexAttribPointer(aPos, 2, gl.FLOAT, false, 0, 0);

    const uTime = gl.getUniformLocation(program, 'uTime');
    const uPointer = gl.getUniformLocation(program, 'uPointer');
    const uA = gl.getUniformLocation(program, 'uA');
    const uB = gl.getUniformLocation(program, 'uB');
    const uReduce = gl.getUniformLocation(program, 'uReduce');
    gl.uniform3fv(uA, colourA);
    gl.uniform3fv(uB, colourB);
    gl.uniform1f(uReduce, reduce ? 1 : 0);

    const resize = () => {
      const ratio = Math.min(window.devicePixelRatio || 1, 1.75);
      const width = canvas.clientWidth * ratio;
      const height = canvas.clientHeight * ratio;
      if (canvas.width !== width || canvas.height !== height) {
        canvas.width = width;
        canvas.height = height;
        gl.viewport(0, 0, width, height);
      }
    };

    const onPointer = (event: PointerEvent) => {
      const rect = canvas.getBoundingClientRect();
      pointer.current.tx = (event.clientX - rect.left) / rect.width;
      pointer.current.ty = 1 - (event.clientY - rect.top) / rect.height;
    };
    window.addEventListener('pointermove', onPointer, { passive: true });
    window.addEventListener('resize', resize);
    resize();

    let frame = 0;
    const start = performance.now();
    const loop = () => {
      frame = requestAnimationFrame(loop);
      // Spring toward the pointer so motion has weight instead of teleporting.
      pointer.current.x += (pointer.current.tx - pointer.current.x) * 0.05;
      pointer.current.y += (pointer.current.ty - pointer.current.y) * 0.05;
      resize();
      gl.uniform1f(uTime, (performance.now() - start) / 1000);
      gl.uniform2f(uPointer, pointer.current.x, pointer.current.y);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    };
    loop();

    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener('pointermove', onPointer);
      window.removeEventListener('resize', resize);
      gl.deleteProgram(program);
      gl.deleteBuffer(buffer);
    };
  }, [colourA, colourB]);

  return <canvas ref={canvasRef} className={className} aria-hidden="true" />;
}
