/**
 * WebGL garment compositor.
 *
 * Draws the camera frame, then warps the garment texture through a triangle mesh
 * using a small custom shader. Two passes make it read as fabric rather than a
 * sticker: a luminance multiply (folds follow the body) and a soft alpha edge.
 */

const VERT = `
attribute vec2 aTex;
attribute vec2 aPos;
uniform vec4 uViewport;
varying vec2 vTex;
varying vec2 vPos;
void main() {
  // Normalised landmark space (0..1, y down) -> clip space.
  vec2 p = aPos * 2.0 - 1.0;
  gl_Position = vec4(p.x, -p.y, 0.0, 1.0);
  vTex = aTex;
  vPos = aPos;
}`;

const FRAG = `
precision mediump float;
varying vec2 vTex;
varying vec2 vPos;
uniform sampler2D uGarment;
uniform sampler2D uFrame;
uniform sampler2D uAlpha;
uniform float uHasAlpha;
uniform float uFeather;
uniform float uShade;
uniform float uOpacity;
uniform vec4 uBodyBox;
uniform float uUseBodyShade;

void main() {
  vec4 g = texture2D(uGarment, vTex);
  float a = g.a;
  if (uHasAlpha > 0.5) {
    a = texture2D(uAlpha, vTex).a;
  }
  // Feather the outline so the cut edge does not look cut out with scissors.
  vec2 edge = min(vTex, 1.0 - vTex);
  float edgeFade = smoothstep(0.0, uFeather, min(edge.x, edge.y));
  a *= edgeFade * uOpacity;

  vec3 colour = g.rgb;

  // Shading: sample the camera behind the garment and multiply, which makes the
  // garment inherit the person's actual lighting and vertical body shading.
  if (uUseBodyShade > 0.5) {
    vec2 frameUV = (vPos - uBodyBox.xy) / max(uBodyBox.zw, vec2(1e-4));
    float lum = dot(texture2D(uFrame, frameUV).rgb, vec3(0.299, 0.587, 0.114));
    float shade = mix(1.0, 0.55 + lum * 0.9, uShade);
    colour *= shade;
  }

  gl_FragColor = vec4(colour, a);
}`;

export interface GarmentTextures {
  colour: WebGLTexture;
  alpha: WebGLTexture | null;
}

function compile(gl: WebGLRenderingContext, type: number, source: string) {
  const shader = gl.createShader(type)!;
  gl.shaderSource(shader, source);
  gl.compileShader(shader);
  if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
    const log = gl.getShaderInfoLog(shader);
    gl.deleteShader(shader);
    throw new Error(`Shader compile failed: ${log}`);
  }
  return shader;
}

function uploadTexture(gl: WebGLRenderingContext, source: TexImageSource): WebGLTexture {
  const tex = gl.createTexture()!;
  gl.bindTexture(gl.TEXTURE_2D, tex);
  gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, 0);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, source);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
  return tex;
}

export class GarmentRenderer {
  private gl: WebGLRenderingContext;
  private program: WebGLProgram;
  private frameTex: WebGLTexture | null = null;
  private colourTex: WebGLTexture | null = null;
  private alphaTex: WebGLTexture | null = null;
  private loc: Record<string, WebGLUniformLocation | null> = {};
  private aPos = 0;
  private aTex = 0;
  private buffer: WebGLBuffer;

  constructor(private canvas: HTMLCanvasElement) {
    const gl = canvas.getContext('webgl', {
      alpha: false, antialias: true, premultipliedAlpha: false,
      preserveDrawingBuffer: true,
    });
    if (!gl) throw new Error('WebGL is unavailable in this browser.');
    this.gl = gl;

    const program = gl.createProgram()!;
    gl.attachShader(program, compile(gl, gl.VERTEX_SHADER, VERT));
    gl.attachShader(program, compile(gl, gl.FRAGMENT_SHADER, FRAG));
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
      throw new Error(`Shader link failed: ${gl.getProgramInfoLog(program)}`);
    }
    this.program = program;
    gl.useProgram(program);

    this.aPos = gl.getAttribLocation(program, 'aPos');
    this.aTex = gl.getAttribLocation(program, 'aTex');
    for (const name of ['uGarment', 'uFrame', 'uAlpha', 'uHasAlpha', 'uFeather',
                        'uShade', 'uOpacity', 'uBodyBox', 'uUseBodyShade']) {
      this.loc[name] = gl.getUniformLocation(program, name);
    }
    this.buffer = gl.createBuffer()!;
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
  }

  resize(width: number, height: number) {
    if (this.canvas.width !== width || this.canvas.height !== height) {
      this.canvas.width = width;
      this.canvas.height = height;
    }
    this.gl.viewport(0, 0, width, height);
  }

  setGarment(colour: TexImageSource, alpha: TexImageSource | null) {
    const gl = this.gl;
    if (this.colourTex) gl.deleteTexture(this.colourTex);
    this.colourTex = uploadTexture(gl, colour);
    // A garment without a mask must clear any previous mask, or the shader keeps
    // sampling a stale alpha texture from the last garment.
    if (this.alphaTex) {
      gl.deleteTexture(this.alphaTex);
      this.alphaTex = null;
    }
    if (alpha) {
      this.alphaTex = uploadTexture(gl, alpha);
    }
  }

  private drawFrame(frame: TexImageSource) {
    const gl = this.gl;
    if (!this.frameTex) this.frameTex = uploadTexture(gl, frame);
    else {
      gl.bindTexture(gl.TEXTURE_2D, this.frameTex);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, frame);
    }
    // Full-screen quad for the camera pass.
    gl.useProgram(this.program);
    gl.uniform1f(this.loc.uHasAlpha!, 0);
    gl.uniform1f(this.loc.uOpacity!, 1);
    gl.uniform1f(this.loc.uUseBodyShade!, 0);
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, this.frameTex);
    gl.uniform1i(this.loc.uGarment!, 0);
    this.uploadQuad([[0, 0], [1, 0], [1, 1], [0, 1]], [[0, 0], [1, 0], [1, 1], [0, 1]]);
  }

  private uploadQuad(dst: number[][], src: number[][]) {
    const gl = this.gl;
    const verts: number[] = [];
    for (let i = 0; i < 4; i++) {
      verts.push(dst[i][0], dst[i][1], src[i][0], src[i][1]);
    }
    gl.bindBuffer(gl.ARRAY_BUFFER, this.buffer);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(verts), gl.DYNAMIC_DRAW);
    gl.enableVertexAttribArray(this.aPos);
    gl.enableVertexAttribArray(this.aTex);
    const stride = 4 * 4;
    gl.vertexAttribPointer(this.aPos, 2, gl.FLOAT, false, stride, 0);
    gl.vertexAttribPointer(this.aTex, 2, gl.FLOAT, false, stride, 8);
    gl.drawArrays(gl.TRIANGLE_FAN, 0, 4);
  }

  /**
   * Full frame. `mesh` is the warped garment mesh; `src` are texture UVs in 0..1
   * and `dst` are landmark-space positions.
   */
  render(
    frame: TexImageSource,
    mesh: { src: { x: number; y: number }[]; dst: { x: number; y: number }[]; cols: number; rows: number },
    options: { feather?: number; shade?: number; opacity?: number; hasAlpha?: boolean;
               bodyBox?: [number, number, number, number] } = {},
  ) {
    const gl = this.gl;
    gl.clearColor(0.05, 0.06, 0.05, 1);
    gl.clear(gl.COLOR_BUFFER_BIT);

    this.drawFrame(frame);
    if (!this.colourTex) return;

    const { feather = 0.02, shade = 0.55, opacity = 1, hasAlpha = true,
            bodyBox = [0, 0, 1, 1] } = options;

    gl.useProgram(this.program);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
    gl.uniform1f(this.loc.uHasAlpha!, hasAlpha ? 1 : 0);
    gl.uniform1f(this.loc.uFeather!, feather);
    gl.uniform1f(this.loc.uShade!, shade);
    gl.uniform1f(this.loc.uOpacity!, opacity);
    gl.uniform1f(this.loc.uUseBodyShade!, 1);
    gl.uniform4f(this.loc.uBodyBox!, ...bodyBox);

    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, this.colourTex);
    gl.uniform1i(this.loc.uGarment!, 0);

    if (this.frameTex) {
      gl.activeTexture(gl.TEXTURE1);
      gl.bindTexture(gl.TEXTURE_2D, this.frameTex);
      gl.uniform1i(this.loc.uFrame!, 1);
    }
    if (this.alphaTex) {
      gl.activeTexture(gl.TEXTURE2);
      gl.bindTexture(gl.TEXTURE_2D, this.alphaTex);
      gl.uniform1i(this.loc.uAlpha!, 2);
    } else {
      // Point the sampler at a bound texture anyway. An unbound sampler reads as
      // opaque white on some drivers, which is exactly how a garment turns into
      // a solid rectangle.
      gl.activeTexture(gl.TEXTURE2);
      gl.bindTexture(gl.TEXTURE_2D, this.colourTex);
      gl.uniform1i(this.loc.uAlpha!, 2);
    }

    // Triangulate the mesh. Each cell is two triangles.
    const { cols, rows } = mesh;
    const at = (c: number, r: number) => r * (cols + 1) + c;
    const verts: number[] = [];
    for (let r = 0; r < rows; r++) {
      for (let c = 0; c < cols; c++) {
        const i0 = at(c, r), i1 = at(c + 1, r), i2 = at(c + 1, r + 1), i3 = at(c, r + 1);
        for (const idx of [i0, i1, i2, i0, i2, i3]) {
          verts.push(mesh.dst[idx].x, mesh.dst[idx].y, mesh.src[idx].x, mesh.src[idx].y);
        }
      }
    }
    gl.bindBuffer(gl.ARRAY_BUFFER, this.buffer);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(verts), gl.DYNAMIC_DRAW);
    gl.enableVertexAttribArray(this.aPos);
    gl.enableVertexAttribArray(this.aTex);
    const stride = 4 * 4;
    gl.vertexAttribPointer(this.aPos, 2, gl.FLOAT, false, stride, 0);
    gl.vertexAttribPointer(this.aTex, 2, gl.FLOAT, false, stride, 8);
    gl.drawArrays(gl.TRIANGLES, 0, verts.length / 4);
  }

  dispose() {
    const gl = this.gl;
    [this.frameTex, this.colourTex, this.alphaTex].forEach(t => t && gl.deleteTexture(t));
    gl.deleteBuffer(this.buffer);
    gl.deleteProgram(this.program);
  }
}
