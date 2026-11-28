/**
 * J.A.R.V.I.S. Core Speaking Orb Particle Engine
 * High-performance WebGL particle renderer reproducing the Reference Speaking Orb design.
 * Features 12,000 deterministic jittered Fibonacci particles, real 3D perspective projection,
 * continuous multi-state weight morphing, and live audio reactivity.
 *
 * Supported J.A.R.V.I.S. States:
 * - IDLE: Gold calm and continuous rotation with gentle breathing motion
 * - LISTENING: Gold audio-reactive expansion and contraction based on microphone input
 * - THINKING: Violet / purple swirling 3D intertwined toroidal loop structure
 * - EXECUTING: Cyan dynamic 3-band orbital particle streams with differential harmonic rotation
 * - SPEAKING: Pink / magenta audio-synchronized spherical wave lobes with traveling syllable rings
 * - DONE: Mint-green outer circular ring with self-drawing checkmark
 * - ERROR: Crimson red perturbed particle sphere
 */

(function () {
    "use strict";

    const tau = Math.PI * 2;
    const STATE_NAMES = ["idle", "listening", "thinking", "executing", "speaking", "done", "error"];

    // Precise RGB color vectors for each state
    const STATE_COLORS = [
        [255, 176, 32],  // 0: idle (warm amber gold)
        [255, 185, 105], // 1: listening (gold with amber highlights)
        [178, 151, 255], // 2: thinking (violet / purple)
        [97, 219, 249],  // 3: executing / searching (electric cyan)
        [255, 150, 214], // 4: speaking (magenta / pink)
        [136, 239, 194], // 5: done (mint green)
        [255, 77, 77]    // 6: error (crimson red)
    ];

    // 3 tilted orbital ring normal / rotation vectors for executing state
    const BAND_TILT = [[0.32, 0], [-0.72, 1.02], [1.08, -0.82]].map(([tilt, rot]) => [
        Math.cos(tilt + 1), Math.sin(tilt + 1), Math.cos(rot), Math.sin(rot)
    ]);

    const clamp = (v, a = 0, b = 1) => Math.max(a, Math.min(b, v));

    // Cache for Fibonacci sphere sampling with deterministic moire-breaking jitter
    const seedCache = new Map();
    function seedsFor(count) {
        if (seedCache.has(count)) return seedCache.get(count);
        const jitter = count > 1000 ? (1 - 1000 / count) * 1.6 / Math.sqrt(count) : 0;
        const rnd = (n) => {
            const x = Math.sin(n * 12.9898) * 43758.5453;
            return x - Math.floor(x);
        };
        const seeds = Array.from({ length: count }, (_, i) => {
            const y0 = 1 - 2 * (i + 0.5) / count;
            const a = i * 2.399963229728653 + (rnd(i) - 0.5) * jitter * 6; // golden angle
            const y = Math.max(-1, Math.min(1, y0 + (rnd(i + 0.37) - 0.5) * jitter));
            const r = Math.sqrt(Math.max(0, 1 - y * y));
            return {
                x: Math.cos(a) * r,
                y: y,
                z: Math.sin(a) * r,
                a: a,
                u: i / count,
                sa: Math.sin(a),
                ca: Math.cos(a)
            };
        });
        seedCache.set(count, seeds);
        return seeds;
    }

    // WebGL Shaders
    const VS = `
        attribute vec2 p;
        attribute vec3 d;
        uniform vec2 res;
        varying float a;
        varying float s;
        void main() {
            float size = max(d.x, 2.0);
            float k = min(1.0, d.x * d.x / (size * size));
            a = d.y * k;
            s = d.z * k;
            gl_Position = vec4(p / res * 2.0 - 1.0, 0.0, 1.0) * vec4(1, -1, 1, 1);
            gl_PointSize = size;
        }
    `;

    const FS = `
        precision mediump float;
        uniform vec3 col;
        varying float a;
        varying float s;
        void main() {
            float r = length(gl_PointCoord - 0.5) * 2.0;
            if (r > 1.0) discard;
            float dot = mix(1.0, 0.065, smoothstep(0.17, 0.23, r)) * (1.0 - smoothstep(0.9, 1.0, r));
            float sp = mix(1.0, 0.065, smoothstep(0.08, 0.12, r)) * (1.0 - smoothstep(0.17, 0.2, r));
            gl_FragColor = vec4(col * dot * a + vec3(sp * s), min(1.0, dot * a + sp * s));
        }
    `;

    function setupGL(canvas) {
        const gl = canvas.getContext("webgl", { premultipliedAlpha: true, preserveDrawingBuffer: false, antialias: false });
        if (!gl) return null;
        const sh = (type, src) => {
            const s = gl.createShader(type);
            gl.shaderSource(s, src);
            gl.compileShader(s);
            return s;
        };
        const prog = gl.createProgram();
        gl.attachShader(prog, sh(gl.VERTEX_SHADER, VS));
        gl.attachShader(prog, sh(gl.FRAGMENT_SHADER, FS));
        gl.linkProgram(prog);
        if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) return null;
        gl.useProgram(prog);

        const buf = gl.createBuffer();
        gl.bindBuffer(gl.ARRAY_BUFFER, buf);
        const lp = gl.getAttribLocation(prog, "p");
        const ld = gl.getAttribLocation(prog, "d");
        gl.enableVertexAttribArray(lp);
        gl.enableVertexAttribArray(ld);
        gl.vertexAttribPointer(lp, 2, gl.FLOAT, false, 20, 0);
        gl.vertexAttribPointer(ld, 3, gl.FLOAT, false, 20, 8);
        gl.enable(gl.BLEND);
        gl.blendFunc(gl.ONE, gl.ONE);
        return {
            gl,
            buf,
            res: gl.getUniformLocation(prog, "res"),
            col: gl.getUniformLocation(prog, "col")
        };
    }

    function createParticleSprite(rgb, core) {
        const c = document.createElement("canvas");
        c.width = c.height = 64;
        const g = c.getContext("2d");
        const grad = g.createRadialGradient(32, 32, 0, 32, 32, 32);
        grad.addColorStop(0, `rgba(${rgb},1)`);
        grad.addColorStop(core, `rgba(${rgb},1)`);
        grad.addColorStop(core + 0.03, `rgba(${rgb},.065)`);
        grad.addColorStop(0.94, `rgba(${rgb},.065)`);
        grad.addColorStop(1, `rgba(${rgb},0)`);
        g.fillStyle = grad;
        g.fillRect(0, 0, 64, 64);
        return c;
    }

    class SpeakingOrbEngine {
        constructor() {
            this.container = null;
            this.haloCanvas = null;
            this.dotsCanvas = null;
            this.hctx = null;
            this.dctx = null;
            this.gl = null;
            this.observer = null;

            // Geometry & State Weights
            this.particleCount = 12000;
            this.stateNames = STATE_NAMES;
            this.currentState = "idle";
            this.weights = STATE_NAMES.map((n) => (n === "idle" ? 1.0 : 0.0));

            // Timers & Time
            this.lastTime = 0;
            this.time = 0;
            this.animId = null;

            // Audio & Waveform Reactivity
            this.micLevel = 0.0;
            this.smoothedMic = 0.0;
            this.ttsLevel = 0.0;
            this.smoothedTts = 0.0;
            this.env = 0.0;
            this.onsets = [];

            // Dynamic float buffer: 5 floats per particle (x, y, size, alpha, specular)
            this.buf = new Float32Array(this.particleCount * 5);

            // Sprite cache for 2D fallback
            this.spriteColor = "";
            this.dotSprite = null;
            this.sparkSprite = null;

            this.isInitialized = false;
            this.render = this.render.bind(this);
        }

        init(containerId) {
            this.container = document.getElementById(containerId);
            if (!this.container) {
                console.warn("[OrbEngine] Target container not found:", containerId);
                return;
            }

            // Remove any legacy canvases in container
            const oldHalo = document.getElementById("orb-halo-canvas");
            const oldDots = document.getElementById("orb-canvas");
            if (oldHalo) oldHalo.remove();
            if (oldDots) oldDots.remove();

            // Background Atmospheric Glow Halo Canvas
            this.haloCanvas = document.createElement("canvas");
            this.haloCanvas.id = "orb-halo-canvas";
            this.haloCanvas.setAttribute("aria-hidden", "true");
            this.haloCanvas.style.position = "absolute";
            this.haloCanvas.style.inset = "0";
            this.haloCanvas.style.width = "100%";
            this.haloCanvas.style.height = "100%";
            this.haloCanvas.style.zIndex = "4";
            this.haloCanvas.style.pointerEvents = "none";
            this.hctx = this.haloCanvas.getContext("2d");
            this.container.appendChild(this.haloCanvas);

            // Foreground Particle WebGL Canvas
            this.dotsCanvas = document.createElement("canvas");
            this.dotsCanvas.id = "orb-canvas";
            this.dotsCanvas.setAttribute("aria-hidden", "true");
            this.dotsCanvas.style.position = "absolute";
            this.dotsCanvas.style.inset = "0";
            this.dotsCanvas.style.width = "100%";
            this.dotsCanvas.style.height = "100%";
            this.dotsCanvas.style.zIndex = "5";
            this.dotsCanvas.style.pointerEvents = "none";
            this.container.appendChild(this.dotsCanvas);

            // Initialize WebGL (with 2D context fallback)
            this.gl = setupGL(this.dotsCanvas);
            if (!this.gl) {
                console.warn("[OrbEngine] WebGL not supported, falling back to 2D canvas.");
                this.dctx = this.dotsCanvas.getContext("2d");
            }

            // Particle count determination (12,000 on desktop, 6,000 on touch / coarse pointer)
            const isTouch = window.matchMedia && window.matchMedia("(pointer: coarse)").matches;
            this.particleCount = isTouch ? 6000 : 12000;
            this.buf = new Float32Array(this.particleCount * 5);

            // Setup Resize Handling
            this.resize();
            if (window.ResizeObserver) {
                this.observer = new ResizeObserver(() => this.resize());
                this.observer.observe(this.container);
            } else {
                window.addEventListener("resize", () => this.resize());
            }

            this.isInitialized = true;
            this.lastTime = performance.now();
            this.animId = requestAnimationFrame(this.render);
        }

        resize() {
            if (!this.container || !this.haloCanvas || !this.dotsCanvas) return;
            const rect = this.container.getBoundingClientRect();
            const w = rect.width || 380;
            const h = rect.height || 380;
            const dpr = Math.min(window.devicePixelRatio || 1, 2);
            const pixelW = Math.max(1, Math.round(w * dpr));
            const pixelH = Math.max(1, Math.round(h * dpr));

            this.haloCanvas.width = pixelW;
            this.haloCanvas.height = pixelH;
            this.dotsCanvas.width = pixelW;
            this.dotsCanvas.height = pixelH;

            if (this.gl) {
                this.gl.gl.viewport(0, 0, pixelW, pixelH);
            }
        }

        setState(name) {
            let stateKey = (name || "idle").toLowerCase();
            if (stateKey === "search" || stateKey === "searching") stateKey = "executing";
            if (!this.stateNames.includes(stateKey)) stateKey = "idle";
            this.currentState = stateKey;
        }

        setMicLevel(level) {
            const raw = typeof level === "number" ? level : 0.0;
            this.micLevel = clamp(raw, 0.0, 1.0);
        }

        setTtsLevel(level) {
            const raw = typeof level === "number" ? level : 0.0;
            this.ttsLevel = clamp(raw, 0.0, 1.0);
        }

        render(now) {
            this.animId = requestAnimationFrame(this.render);

            const dt = this.lastTime ? Math.min((now - this.lastTime) / 1000, 0.05) : 0.016;
            this.lastTime = now;
            this.time += dt;

            // Exponential lerp of state weights for fluid, continuous morphing
            const k = 1 - Math.exp(-dt * 6.5);
            for (let i = 0; i < this.stateNames.length; i++) {
                const target = this.stateNames[i] === this.currentState ? 1.0 : 0.0;
                this.weights[i] += (target - this.weights[i]) * k;
            }

            // Smooth audio envelope and amplitudes
            this.smoothedMic += (this.micLevel - this.smoothedMic) * 0.22;
            this.smoothedTts += (this.ttsLevel - this.smoothedTts) * 0.28;

            const prevEnv = this.env;
            const rawEnv = this.smoothedTts;
            this.env += (rawEnv - this.env) * (rawEnv > this.env ? 0.55 : 0.18);

            // Syllable onset detection: rising envelope edge sends an illuminated ring up the sphere
            if (this.env - prevEnv > 0.045 && this.time - (this.onsets.at(-1) ?? -1) > 0.12) {
                this.onsets.push(this.time);
            }
            this.onsets = this.onsets.filter((o) => this.time - o < 1.2);

            this.paint(this.time, this.weights, {
                env: this.env,
                onsets: this.onsets,
                mic: this.smoothedMic
            });
        }

        paint(t, w, { env, onsets, mic }) {
            const canvasSize = this.dotsCanvas ? this.dotsCanvas.width : 720;
            if (!canvasSize) return;
            const unit = canvasSize / 720;

            // Interpolate active composite color across weights
            const [wIdle, wListen, wThink, wExec, wSpeak, wDone, wErr] = w;
            const rgb = [0, 1, 2].map((c) => Math.round(STATE_COLORS.reduce((s, col, i) => s + col[c] * w[i], 0)));
            const colorStr = rgb.join(",");

            // ── LAYER 1: ATMOSPHERIC RADIAL HALO GRADIENT ──────────────
            if (this.hctx) {
                const hctx = this.hctx;
                hctx.setTransform(unit, 0, 0, unit, 0, 0);
                hctx.clearRect(0, 0, 720, 720);

                const ws = wSpeak;
                const glow = 0.14 + 0.08 * (wIdle + wListen) + 0.09 * env * ws;
                const haloRadius = 315 + 35 * env * ws;
                const halo = hctx.createRadialGradient(360, 360, 0, 360, 360, haloRadius);
                halo.addColorStop(0, `rgba(${colorStr}, ${glow * 1.3})`);
                halo.addColorStop(0.26, `rgba(${colorStr}, ${glow * 0.8})`);
                halo.addColorStop(0.60, `rgba(${colorStr}, ${glow * 0.26})`);
                halo.addColorStop(1, `rgba(${colorStr}, 0)`);
                hctx.fillStyle = halo;
                hctx.fillRect(0, 0, 720, 720);
            }

            // ── LAYER 2: 12,000 GLOWING WEBGL PARTICLES ───────────────
            const count = this.particleCount;
            const seeds = seedsFor(count);
            const ring = Math.round(count * 0.65);
            const fine = Math.max(0.58, Math.pow(1000 / count, 0.55));
            const light = Math.min(1.15, Math.pow(1000 / (count * fine * fine), 0.35) * 1.25);

            if (!this.buf || this.buf.length < count * 5) {
                this.buf = new Float32Array(count * 5);
            }
            const buf = this.buf;

            // Continuous rotation angle and mic wave factor
            const spin = t * 0.23;
            const cs = Math.cos(spin);
            const sn = Math.sin(spin);
            const wave = 5.0 * wIdle + (7.5 + mic * 35.0) * wListen;

            // Syllable upward ripple rings
            const rings = onsets.map((o) => {
                const a = t - o;
                return { h: -1.15 + a * 2.1, g: Math.pow(1 - a / 1.2, 2) };
            });

            for (let i = 0; i < count; i++) {
                const p = seeds[i];
                let vx = 0, vy = 0, vz = 0, lit = 0;

                // 1. STATE 0 & 1: IDLE & LISTENING (Dense Fibonacci Sphere with Audio Waves)
                const wSphere = wIdle + wListen;
                if (wSphere > 0.001) {
                    const x = p.x * cs + p.z * sn;
                    const z = p.z * cs - p.x * sn;
                    const r = (238 + Math.sin(p.y * 11 - t * 3 + p.a * 0.03) * wave + Math.sin(p.a * 0.17 + t * 2) * 6) * wSphere;
                    vx += x * r;
                    vy += p.y * r;
                    vz += z * r;
                }

                // 2. STATE 2: THINKING (Violet/Purple Intertwined 3D Toroidal Trefoil Structure)
                if (wThink > 0.001) {
                    const theta = p.u * tau * 3 + t * 0.57;
                    const phi = p.u * tau * 8 - t * 0.48;
                    const rt = 170 + 51 * Math.cos(phi) + 30 * p.sa;
                    const bx = rt * Math.cos(theta);
                    const bz = rt * Math.sin(theta);
                    const by = 81 * Math.sin(phi) + 21 * p.y;
                    vx += bx * wThink;
                    vy += (by * 0.77 - bz * 0.52) * wThink;
                    vz += (by * 0.52 + bz * 0.77) * wThink;
                }

                // 3. STATE 3: EXECUTING (Cyan Dynamic 3-Band Tilted Orbital Rings with Fast Streaming)
                if (wExec > 0.001) {
                    const band = i % 3;
                    const angle = p.u * tau * 5 + t * (0.7 + band * 0.2);
                    const radius = 244 + 14 * p.sa;
                    const sx = Math.cos(angle) * radius;
                    const sy = Math.sin(angle) * radius;
                    const sy2 = sy * BAND_TILT[band][0];
                    const sz = sy * BAND_TILT[band][1];
                    const cr = BAND_TILT[band][2];
                    const sr = BAND_TILT[band][3];
                    vx += (sx * cr - sy2 * sr) * wExec;
                    vy += (sx * sr + sy2 * cr) * wExec;
                    vz += sz * wExec;
                }

                // 4. STATE 4: SPEAKING (Pink Spherical Harmonic Lobes + Traveling Syllable Pulse Wavefronts)
                if (wSpeak > 0.001) {
                    const x = p.x * cs + p.z * sn;
                    const z = p.z * cs - p.x * sn;
                    const lobe = Math.sin(x * 2.3 + t * 1.4) * Math.sin(p.y * 2.9 - t * 1.1) * Math.cos(z * 2.1 + t * 0.8);
                    let r = 228 + 22 * env + lobe * (6 + 25 * env) + Math.sin(p.y * 7 - t * 2.2) * 4 * env;
                    for (const R of rings) {
                        const d = (p.y - R.h) / 0.15;
                        const g = Math.exp(-d * d) * R.g;
                        r += 8.5 * g;
                        lit += g;
                    }
                    vx += x * r * wSpeak;
                    vy += p.y * r * wSpeak;
                    vz += z * r * wSpeak;
                    lit *= wSpeak;
                }

                // 5. STATE 5: DONE (Mint-Green Outer Ring and Checkmark)
                if (wDone > 0.001) {
                    if (i < ring) {
                        const q = (i / ring) * tau;
                        const rr = 215 + 11 * p.sa;
                        vx += Math.cos(q) * rr * wDone;
                        vy += Math.sin(q) * rr * wDone;
                        vz += 10 * p.sa * wDone;
                    } else {
                        const q = (i - ring) / (count - ring);
                        const first = q < 0.38;
                        const v = first ? q / 0.38 : (q - 0.38) / 0.62;
                        vx += ((first ? -101 + 72 * v : -29 + 145 * v) + 7.5 * p.sa) * wDone;
                        vy += ((first ? 71 * v : 71 - 166 * v) + 7.5 * p.ca) * wDone;
                    }
                }

                // 6. STATE 6: ERROR (Crimson Red Perturbed Sphere)
                if (wErr && wErr > 0.001) {
                    const x = p.x * cs + p.z * sn;
                    const z = p.z * cs - p.x * sn;
                    const jitter = Math.sin(t * 18 + i) * 17 * wErr;
                    const r = (236 + jitter) * wErr;
                    vx += x * r;
                    vy += p.y * r;
                    vz += z * r;
                }

                // 3D Camera Perspective Projection & Depth Cueing
                const depth = (vz + 240) / 480;
                const persp = 850 / (850 - vz);
                const alpha = 0.22 + 0.72 * depth + 0.35 * env * wSpeak;
                const r = (0.8 + depth * 1.35) * (0.75 + 0.25 * Math.sin(p.a + t * 1.6)) * fine * (1 + 0.5 * Math.min(1, lit));
                const o = i * 5;

                buf[o] = (360 + vx * persp) * unit;
                buf[o + 1] = (360 + vy * persp) * unit;
                buf[o + 2] = r * 10.5 * unit;
                buf[o + 3] = Math.min(1, (alpha + 1.2 * lit) * light);
                buf[o + 4] = vz > 75 || lit > 0.25 ? (Math.max(alpha - 0.5, 0) + lit * 0.8) * 0.75 * light : 0;
            }

            if (this.gl) {
                this.drawGL(buf, count, rgb, canvasSize);
            } else if (this.dctx) {
                this.draw2D(buf, count, colorStr, canvasSize);
            }
        }

        drawGL(buf, count, rgb, size) {
            const { gl, res, col } = this.gl;
            gl.viewport(0, 0, size, size);
            gl.clearColor(0, 0, 0, 0);
            gl.clear(gl.COLOR_BUFFER_BIT);
            gl.uniform2f(res, size, size);
            gl.uniform3f(col, rgb[0] / 255, rgb[1] / 255, rgb[2] / 255);
            gl.bufferData(gl.ARRAY_BUFFER, buf.subarray(0, count * 5), gl.DYNAMIC_DRAW);
            gl.drawArrays(gl.POINTS, 0, count);
        }

        draw2D(buf, count, color, size) {
            const ctx = this.dctx;
            if (this.spriteColor !== color) {
                this.spriteColor = color;
                this.dotSprite = createParticleSprite(color, 0.2);
                this.sparkSprite = createParticleSprite("255,255,255", 0.5);
            }
            ctx.setTransform(1, 0, 0, 1, 0, 0);
            ctx.clearRect(0, 0, size, size);
            ctx.globalCompositeOperation = "lighter";
            for (let i = 0; i < count; i++) {
                const o = i * 5;
                const x = buf[o];
                const y = buf[o + 1];
                const s = buf[o + 2];
                ctx.globalAlpha = buf[o + 3];
                ctx.drawImage(this.dotSprite, x - s / 2, y - s / 2, s, s);
                if (buf[o + 4] > 0) {
                    const h = s * 0.2;
                    ctx.globalAlpha = buf[o + 4];
                    ctx.drawImage(this.sparkSprite, x - h / 2, y - h / 2, h, h);
                }
            }
            ctx.globalAlpha = 1;
            ctx.globalCompositeOperation = "source-over";
        }

        destroy() {
            if (this.animId) cancelAnimationFrame(this.animId);
            if (this.observer) this.observer.disconnect();
            if (this.haloCanvas) this.haloCanvas.remove();
            if (this.dotsCanvas) this.dotsCanvas.remove();
            this.isInitialized = false;
        }
    }

    // Export singleton OrbEngine
    window.OrbEngine = new SpeakingOrbEngine();
})();
