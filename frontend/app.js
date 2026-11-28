// ── UI STRINGS (Neutral) ──────────────────────
const UI_STRINGS = {
    listening_try_again: "Listening. Try asking again.",
    listening_speak: "Listening. Speak naturally or say 'stop' to cancel.",
    image_prompt_default: "What do you see in this image?",
    file_prompt_default: (filename) => `Analyze this file: ${filename}`,
    inspecting_image: "Inspecting the image...",
    reading_file: "Reading your file...",
    processing: "Processing...",
    error_unreachable: "Unable to reach the local language model. Is Ollama running?",
    error_timeout: "The request timed out or was cancelled after 65 seconds.",
    file_process_failed: (err) => `Could not process that file: ${err}`,
    memory_cleared: "Memory cleared. Starting fresh.",
    agent_restarting: "Restarting voice agent...",
    agent_restarted: "Agent restarted.",
    agent_stopped: "Agent stopped.",
    agent_started: "Agent started.",
    awaiting_command: "Ready.",
};
window.UI_STRINGS = UI_STRINGS;

// ── CONFIG ─────────────────────────────────────────────
// Same-origin when UI is served by FastAPI (port 8000).
// Falls back to localhost:8000 for standalone static previews (:3000 / :5500 / file://).
const BACKEND_URL = (() => {
    const { protocol, host, hostname, port } = window.location;
    if (protocol === "http:" || protocol === "https:") {
        if (port === "3000" || port === "5500" || port === "5173") {
            return `${protocol}//${hostname}:8000`;
        }
        return `${protocol}//${host}`;
    }
    return "http://localhost:8000";
})();

const WS_URL = (() => {
    const { protocol, host, hostname, port } = window.location;
    const wsProto = protocol === "https:" ? "wss:" : "ws:";
    if (protocol === "http:" || protocol === "https:") {
        if (port === "3000" || port === "5500" || port === "5173") {
            return `${wsProto}//${hostname}:8000/ws/conversation`;
        }
        return `${wsProto}//${host}/ws/conversation`;
    }
    return "ws://127.0.0.1:8000/ws/conversation";
})();

// ── AUTH (Shared Token & HUD Fetch Helper) ───────────────────
let _bootstrapPromise = null;
let _authFailedPermanently = false;

function getApiToken() {
    try {
        return localStorage.getItem("jarvis_api_token") || sessionStorage.getItem("jarvis_api_token") || "";
    } catch (e) {
        return "";
    }
}

function setApiToken(token) {
    try {
        if (token) {
            localStorage.setItem("jarvis_api_token", token);
            sessionStorage.setItem("jarvis_api_token", token);
        } else {
            localStorage.removeItem("jarvis_api_token");
            sessionStorage.removeItem("jarvis_api_token");
        }
    } catch (e) {
        // ignore storage errors
    }
}

async function bootstrapAuthToken() {
    if (_bootstrapPromise) return _bootstrapPromise;
    _bootstrapPromise = (async () => {
        try {
            const res = await _nativeFetch(`${BACKEND_URL}/api/auth/token`, {
                headers: { "X-Jarvis-Client": "hud" }
            });
            if (res.ok) {
                const data = await res.json();
                if (data && data.token) {
                    setApiToken(data.token);
                    _authFailedPermanently = false;
                    return data.token;
                }
            }
        } catch (e) {
            console.warn("[HUD Auth] Bootstrap token fetch failed:", e);
        } finally {
            _bootstrapPromise = null;
        }
        return "";
    })();
    return _bootstrapPromise;
}

/**
 * Shared HUD fetch helper.
 * - Injects Authorization: Bearer <token>.
 * - On 401 Unauthorized, re-bootstraps the token ONCE and retries ONCE.
 * - Stops after one retry (prevents infinite loops).
 * - Notifies UI of authorization state.
 */
async function hudFetch(url, options = {}, _isRetry = false) {
    let token = getApiToken();
    if (!token && !_authFailedPermanently) {
        token = await bootstrapAuthToken();
    }

    const opts = { ...options };
    opts.headers = opts.headers || {};

    const attachAuth = (tok) => {
        if (!tok) return;
        if (opts.headers instanceof Headers) {
            opts.headers.set("Authorization", `Bearer ${tok}`);
        } else if (Array.isArray(opts.headers)) {
            const idx = opts.headers.findIndex(([k]) => k.toLowerCase() === "authorization");
            if (idx >= 0) opts.headers[idx] = ["Authorization", `Bearer ${tok}`];
            else opts.headers.push(["Authorization", `Bearer ${tok}`]);
        } else {
            opts.headers["Authorization"] = `Bearer ${tok}`;
        }
    };

    if (token) {
        attachAuth(token);
    }

    const res = await _nativeFetch(url, opts);

    if (res.status === 401 && !_isRetry) {
        // Token might be invalid or expired; attempt re-bootstrap once
        const newToken = await bootstrapAuthToken();
        if (newToken) {
            return hudFetch(url, options, true);
        } else {
            _authFailedPermanently = true;
            _notifyAuthFailure();
        }
    } else if (res.status === 401 && _isRetry) {
        _authFailedPermanently = true;
        _notifyAuthFailure();
    }

    return res;
}

function _notifyAuthFailure() {
    console.error("[HUD Auth] Authentication failed. Protected endpoints returned 401.");
    if (typeof HUD !== "undefined" && typeof HUD.showNotAuthorized === "function") {
        HUD.showNotAuthorized();
    }
}

// Transparent fetch wrapper ensuring all fetch calls to backend routes use hudFetch
const _nativeFetch = window.fetch;
window.fetch = function (url, options = {}) {
    if (typeof url === "string" && (url.startsWith(BACKEND_URL) || url.startsWith("/"))) {
        return hudFetch(url, options);
    }
    return _nativeFetch.call(this, url, options);
};

// Export helpers to window
window.getApiToken = getApiToken;
window.setApiToken = setApiToken;
window.bootstrapAuthToken = bootstrapAuthToken;
window.hudFetch = hudFetch;

// ── STATE ──────────────────────────────────────────────
let sessionId        = null;
let ws               = null;
let wsReconnectTimer = null;
let voiceActive      = false;
let micStream        = null;
let jarvisSpeaking   = false;
/** Resolves when agent session can actually hear (voice_state listening/speaking). */
let voiceSessionReadyResolver = null;
let audioContext     = null;
let analyser         = null;
let waveformAnimId   = null;
let statusInterval   = null;
let statsInterval    = null;
let eventsInterval   = null;
let typewriterInterval = null;

// ── Section 5: MARKDOWN RENDERING ──────────────────────
// marked.js parses Markdown -> HTML, DOMPurify sanitizes that HTML
// before it's ever inserted into the DOM (never trust rendered HTML,
// even from our own backend), highlight.js syntax-highlights code
// blocks. All three are optional (loaded from cdnjs in index.html) —
// if any failed to load (offline dev environment, blocked CDN, etc.)
// this degrades to plain escaped text rather than throwing.
let _markedReady = false;
function _ensureMarkedConfigured() {
    if (_markedReady || typeof marked === "undefined") return;
    marked.setOptions({
        breaks: true,
        gfm: true,
        highlight: function (code, lang) {
            if (typeof hljs === "undefined") return code;
            try {
                if (lang && hljs.getLanguage(lang)) {
                    return hljs.highlight(code, { language: lang }).value;
                }
                return hljs.highlightAuto(code).value;
            } catch (e) {
                return code;
            }
        },
    });
    _markedReady = true;
}

function _escapeHtml(text) {
    const div = document.createElement("div");
    div.textContent = text;
    return div.innerHTML;
}
const escapeHtml = _escapeHtml;
if (typeof window !== "undefined") {
    window.escapeHtml = _escapeHtml;
}

// Renders `text` as sanitized Markdown HTML. Falls back to plain
// (escaped, newline-preserving) text if marked/DOMPurify aren't
// available. Used for JARVIS's own replies (bubble text + response
// panel) — user messages are always rendered as plain text (see
// addChatBubble), since nothing the user types needs Markdown parsing.
function renderMarkdown(text) {
    if (typeof marked === "undefined") {
        return `<span class="md-plain">${_escapeHtml(text)}</span>`;
    }
    _ensureMarkedConfigured();
    let html;
    try {
        html = marked.parse(text || "");
    } catch (e) {
        return `<span class="md-plain">${_escapeHtml(text)}</span>`;
    }
    if (typeof DOMPurify !== "undefined") {
        html = DOMPurify.sanitize(html, { ADD_ATTR: ["target"] });
    } else {
        html = html.replace(/<script\b[^<]*(?:(?!<\/script>)<[^<]*)*<\/script>/gi, "")
                   .replace(/\s+on\w+\s*=\s*(?:'[^']*'|"[^"]*"|[^\s>]+)/gi, "")
                   .replace(/(?:href|src)\s*=\s*["']?\s*(?:javascript|data):[^"'>\s]*/gi, "");
    }
    return html;
}

// After Markdown HTML has been inserted into `container`, attach a
// copy button to every fenced code block (Section 5: "code blocks
// should support ... a copy button"). Safe to call repeatedly — it
// skips blocks that already have one.
function enhanceCodeBlocks(container) {
    if (!container) return;
    container.querySelectorAll("pre > code").forEach((codeEl) => {
        const pre = codeEl.parentElement;
        if (!pre || pre.dataset.enhanced) return;
        pre.dataset.enhanced = "1";
        pre.classList.add("code-block-wrap");
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "code-copy-btn";
        btn.textContent = "Copy";
        btn.setAttribute("aria-label", "Copy code");
        btn.addEventListener("click", () => {
            navigator.clipboard.writeText(codeEl.textContent || "").then(() => {
                btn.textContent = "Copied";
                setTimeout(() => { btn.textContent = "Copy"; }, 1500);
            }).catch(() => {
                btn.textContent = "Failed";
                setTimeout(() => { btn.textContent = "Copy"; }, 1500);
            });
        });
        pre.appendChild(btn);
    });
}

// ── Section 10: IMAGE LIGHTBOX (click-to-expand) ───────
function openImageLightbox(src, label) {
    let overlay = document.getElementById("image-lightbox");
    if (!overlay) {
        overlay = document.createElement("div");
        overlay.id = "image-lightbox";
        overlay.className = "image-lightbox";
        overlay.innerHTML = `
            <div class="image-lightbox-backdrop"></div>
            <div class="image-lightbox-content">
                <img id="image-lightbox-img" alt="" />
                <div class="image-lightbox-caption" id="image-lightbox-caption"></div>
                <button type="button" class="image-lightbox-close" aria-label="Close">×</button>
            </div>`;
        document.body.appendChild(overlay);
        overlay.querySelector(".image-lightbox-backdrop").addEventListener("click", closeImageLightbox);
        overlay.querySelector(".image-lightbox-close").addEventListener("click", closeImageLightbox);
        document.addEventListener("keydown", (e) => {
            if (e.key === "Escape") closeImageLightbox();
        });
    }
    document.getElementById("image-lightbox-img").src = src;
    document.getElementById("image-lightbox-caption").textContent = label || "";
    overlay.classList.add("open");
}
function closeImageLightbox() {
    const overlay = document.getElementById("image-lightbox");
    if (overlay) overlay.classList.remove("open");
}

// ── JARVIS-STYLE SOUND CUES ────────────────────────────
// Short synthesized chimes via Web Audio API — no audio files needed.
// A distinct sound on connect/disconnect and before/after JARVIS speaks
// sells the "system" feeling much more than the voice alone.
let _chimeCtx = null;
function _getChimeCtx() {
    if (!_chimeCtx) {
        _chimeCtx = new (window.AudioContext || window.webkitAudioContext)();
    }
    return _chimeCtx;
}
function playChime(kind) {
    try {
        const ctx = _getChimeCtx();
        const now = ctx.currentTime;
        // [freq Hz, start offset, duration] pairs per cue — short,
        // clean two-tone blips rather than anything melodic/jingly.
        const patterns = {
            connect:    [[660, 0, 0.09], [880, 0.10, 0.12]],   // rising — "online"
            disconnect: [[660, 0, 0.10], [440, 0.10, 0.14]],   // falling — "offline"
            listenStart:[[520, 0, 0.06]],                       // single soft tick
            speakStart: [[740, 0, 0.05]],                       // single soft tick, higher
        };
        const seq = patterns[kind];
        if (!seq) return;
        for (const [freq, offset, dur] of seq) {
            const osc  = ctx.createOscillator();
            const gain = ctx.createGain();
            osc.type = "sine";
            osc.frequency.value = freq;
            gain.gain.setValueAtTime(0, now + offset);
            gain.gain.linearRampToValueAtTime(0.06, now + offset + 0.01);
            gain.gain.exponentialRampToValueAtTime(0.0001, now + offset + dur);
            osc.connect(gain);
            gain.connect(ctx.destination);
            osc.start(now + offset);
            osc.stop(now + offset + dur + 0.02);
        }
    } catch (e) {
        console.warn("[CHIME] Could not play sound cue:", e);
    }
}

// ── SCENE CONTROLLER ───────────────────────────────────
// Constructs / dissolves holographic scenes. Never hard-cuts panels.
const SceneController = {
    current: "IDLE",
    phase: "idle", // idle | constructing | settled | dissolving
    _timer: null,
    _queue: null,
    CONSTRUCT_MS: 520,
    DISSOLVE_MS: 380,

    stage() { return document.getElementById("scene-stage"); },
    body() { return document.body; },
    label() { return document.getElementById("scene-label"); },

    _setBodyScene(name) {
        const b = this.body();
        if (!b) return;
        b.classList.remove(
            "scene-idle", "scene-active", "scene-constructing", "scene-dissolving", "scene-decision"
        );
        if (name === "IDLE") b.classList.add("scene-idle");
        else {
            b.classList.add("scene-active");
            if (this.phase === "constructing") b.classList.add("scene-constructing");
            if (this.phase === "dissolving") b.classList.add("scene-dissolving");
            if (name === "DECISION") b.classList.add("scene-decision");
        }
    },

    _setStagePhase(phase) {
        const stage = this.stage();
        if (!stage) return;
        stage.classList.remove("is-idle", "is-constructing", "is-settled", "is-dissolving");
        if (phase === "idle") stage.classList.add("is-idle");
        else if (phase === "constructing") stage.classList.add("is-constructing");
        else if (phase === "settled") stage.classList.add("is-settled");
        else if (phase === "dissolving") stage.classList.add("is-dissolving");
        this.phase = phase;
    },

    _hideAllLayers() {
        document.querySelectorAll(".scene-layer").forEach((el) => {
            el.hidden = true;
        });
    },

    _showLayer(scene) {
        this._hideAllLayers();
        const layer = document.querySelector(`.scene-layer[data-scene="${scene}"]`);
        if (layer) layer.hidden = false;
    },

    _updateLabel(scene) {
        const el = this.label();
        if (el) el.textContent = scene;
    },

    enter(scene, payload) {
        if (!scene) return;
        if (scene === this.current && this.phase === "settled") {
            this.update(scene, payload);
            return;
        }
        if (this.phase === "constructing" || this.phase === "dissolving") {
            this._queue = { scene, payload };
            return;
        }
        if (this.current !== "IDLE" && scene !== this.current) {
            this._dissolveThen(() => this._construct(scene, payload));
            return;
        }
        if (scene === "IDLE") {
            this.dissolveToIdle();
            return;
        }
        this._construct(scene, payload);
    },

    update(scene, payload) {
        if (scene !== this.current) {
            this.enter(scene, payload);
            return;
        }
        this._applyPayload(scene, payload);
    },

    dissolveToIdle() {
        clearTimeout(this._actionWatchdog);
        if (this.current === "IDLE" && this.phase === "idle") return;
        this._dissolveThen(() => {
            this.current = "IDLE";
            this._hideAllLayers();
            this._setStagePhase("idle");
            this._setBodyScene("IDLE");
            this._updateLabel("IDLE");
            this._flushQueue();
        });
    },

    _construct(scene, payload) {
        clearTimeout(this._timer);
        clearTimeout(this._actionWatchdog);
        this.current = scene;
        this._showLayer(scene);
        this._applyPayload(scene, payload);
        this._setStagePhase("constructing");
        this._setBodyScene(scene);
        this._updateLabel(scene);
        if (typeof AnimationSystem !== "undefined") {
            AnimationSystem.onSceneConstruct(scene);
            if (scene === "DECISION") AnimationSystem.enterDecisionFocus();
        }
        if (typeof CinematicSystem !== "undefined") {
            CinematicSystem.onScene(scene);
        }
        if (scene === "SYSTEM_ACTION") {
            this._actionWatchdog = setTimeout(() => {
                if (this.current === "SYSTEM_ACTION") {
                    console.warn("[UI] SYSTEM_ACTION safety watchdog expired — dissolving to IDLE.");
                    if (typeof AnimationSystem !== "undefined") {
                        AnimationSystem.advanceSystemPipeline("COMPLETE");
                        AnimationSystem.setCoreState("READY");
                    }
                    if (typeof CinematicSystem !== "undefined") {
                        CinematicSystem.setExecComplete();
                    }
                    this.dissolveToIdle();
                }
            }, 8000);
        }
        this._timer = setTimeout(() => {
            this._setStagePhase("settled");
            this._setBodyScene(scene);
            this._flushQueue();
        }, this.CONSTRUCT_MS);
    },

    _dissolveThen(next) {
        clearTimeout(this._timer);
        if (this.current === "IDLE" || this.phase === "idle") {
            next();
            return;
        }
        this._setStagePhase("dissolving");
        this._setBodyScene(this.current);
        if (typeof AnimationSystem !== "undefined") {
            AnimationSystem.onSceneDissolve(this.current);
        }
        if (typeof CinematicSystem !== "undefined") {
            CinematicSystem.onSceneDissolve();
        }
        this._timer = setTimeout(() => {
            if (typeof AnimationSystem !== "undefined") AnimationSystem.exitDecisionFocus();
            if (typeof CinematicSystem !== "undefined") CinematicSystem.onScene("IDLE");
            next();
        }, this.DISSOLVE_MS);
    },

    _flushQueue() {
        if (!this._queue) return;
        const next = this._queue;
        this._queue = null;
        this.enter(next.scene, next.payload);
    },

    _applyPayload(scene, payload) {
        if (!payload) return;
        if (scene === "VOICE") {
            const cap = document.getElementById("voice-scene-caption");
            if (cap && payload.state) cap.textContent = payload.state;
        }
        if (scene === "FILES") {
            const name = document.getElementById("scene-files-name");
            const status = document.getElementById("scene-files-status");
            const thumb = document.getElementById("scene-files-thumb");
            if (name && payload.name) name.textContent = payload.name;
            if (status && payload.status) status.textContent = payload.status;
            if (thumb) {
                if (payload.preview) {
                    thumb.src = payload.preview;
                    thumb.hidden = false;
                } else if (payload.clearThumb) {
                    thumb.hidden = true;
                    thumb.src = "";
                }
            }
            if (typeof AnimationSystem !== "undefined") {
                AnimationSystem.setFileScanState(payload.status || "");
            }
            if (typeof CinematicSystem !== "undefined" && payload.status) {
                const s = String(payload.status).toLowerCase();
                if (/fail|error/.test(s)) CinematicSystem.setFileResult(false);
                else if (/done|complete|success|ready|analys/.test(s) && !/standby|upload|pending|scan/.test(s)) {
                    CinematicSystem.setFileResult(true);
                }
            }
        }
        if (scene === "SYSTEM_ACTION") {
            const steps = document.getElementById("scene-system-steps");
            if (steps && payload.detail) {
                steps.innerHTML = `<div class="system-step-label">${_escapeHtml(payload.detail)}</div>`;
            }
            if (typeof AnimationSystem !== "undefined") {
                AnimationSystem.advanceSystemPipeline(payload.detail || "");
            }
            if (typeof CinematicSystem !== "undefined" && payload.detail) {
                const t = String(payload.detail).toUpperCase();
                if (/INIT/.test(t)) CinematicSystem.advanceExec(0);
                else if (/EXEC|RUN|START/.test(t)) CinematicSystem.advanceExec(1);
                else if (/VERIFY|CHECK|VALID/.test(t)) CinematicSystem.advanceExec(2);
                else if (/COMPLETE|DONE|SUCCESS|FINISH/.test(t)) CinematicSystem.setExecComplete();
                else if (/FAIL|ERROR/.test(t)) {
                    const g = CinematicSystem.el("cin-exec-graph");
                    if (g) g.classList.add("failed");
                    CinematicSystem.playError();
                }
            }
        }
        if (scene === "DECISION") {
            const body = document.getElementById("scene-decision-body");
            if (body && payload.reason) body.textContent = payload.reason;
        }
    },
};

// ── ANIMATION SYSTEM (spritesheet language) ────────────
const AnimationSystem = {
    reduced: typeof matchMedia !== "undefined" && matchMedia("(prefers-reduced-motion: reduce)").matches,
    _activateLock: false,
    particleMode: "idle", // idle | voice | thinking | speaking | action | error

    setCoreState(state) {
        const wrap = document.getElementById("hud-wrapper");
        if (!wrap) return;
        const map = {
            READY: "ready",
            LISTENING: "listening",
            THINKING: "thinking",
            SPEAKING: "speaking",
            ERROR: "error",
            EXECUTING: "executing",
            VERIFYING: "verifying",
            ACTIVATING: "activating",
        };
        const key = map[state] || "ready";
        wrap.className = wrap.className
            .split(/\s+/)
            .filter((c) => c && !c.startsWith("core-state-"))
            .concat([`core-state-${key}`])
            .join(" ");
        wrap.dataset.coreState = state;
        document.body.classList.remove(
            "core-thinking", "core-speaking", "core-listening", "core-error"
        );
        if (key === "thinking") document.body.classList.add("core-thinking");
        if (key === "speaking") document.body.classList.add("core-speaking");
        if (key === "listening") document.body.classList.add("core-listening");
        if (key === "error") document.body.classList.add("core-error");

        this.particleMode =
            key === "thinking" ? "thinking" :
            key === "speaking" ? "speaking" :
            key === "listening" || key === "activating" ? "voice" :
            key === "error" ? "error" :
            key === "executing" || key === "verifying" ? "action" : "idle";
    },

    async playActivationSequence() {
        if (this.reduced) return;
        if (this._activateLock) return;
        this._activateLock = true;
        this.setCoreState("ACTIVATING");
        this.burst();
        this.travelLight("core", "core", "outward");
        await new Promise((r) => setTimeout(r, 720));
        this._activateLock = false;
    },

    onSceneConstruct(scene) {
        if (this.reduced) return;
        const from = "core";
        const to =
            scene === "RESPONSE" ? "response" :
            scene === "FILES" ? "files" :
            scene === "SYSTEM_ACTION" ? "system" :
            scene === "DECISION" ? "decision" : "core";
        this.travelLight(from, to, "outward");
        if (scene === "SYSTEM_ACTION") {
            this.resetSystemPipeline();
            this.advanceSystemPipeline("INITIALIZE");
            this.particleMode = "action";
            this.setCoreState("EXECUTING");
        }
        if (scene === "FILES") this.setFileScanState("scanning");
    },

    onSceneDissolve(scene) {
        if (this.reduced) return;
        this.travelLight(
            scene === "RESPONSE" ? "response" :
            scene === "FILES" ? "files" :
            scene === "SYSTEM_ACTION" ? "system" :
            scene === "DECISION" ? "decision" : "core",
            "core",
            "inward"
        );
        this.exitDecisionFocus();
        this.particleMode = "idle";
        this.setCoreState("READY");
    },

    enterDecisionFocus() {
        document.body.classList.add("decision-focus", "scene-decision");
    },
    exitDecisionFocus() {
        document.body.classList.remove("decision-focus", "scene-decision");
    },

    _anchor(name) {
        const map = {
            core: document.getElementById("hud-wrapper") || document.getElementById("voice-btn"),
            response: document.getElementById("response-panel") || document.getElementById("scene-response"),
            files: document.getElementById("files-scan-frame") || document.getElementById("scene-files"),
            system: document.getElementById("scene-system-steps") || document.getElementById("scene-system"),
            decision: document.getElementById("scene-decision-body") || document.getElementById("scene-decision"),
            conversation: document.getElementById("conversation-panel"),
        };
        return map[name] || map.core;
    },

    travelLight(fromName, toName) {
        if (this.reduced) return;
        const svg = document.getElementById("light-trail");
        const path = document.getElementById("light-trail-path");
        const bead = document.getElementById("light-trail-bead");
        if (!svg || !path || !bead) return;

        const fromEl = this._anchor(fromName);
        const toEl = this._anchor(toName);
        if (!fromEl || !toEl) return;

        const vw = window.innerWidth || 1;
        const vh = window.innerHeight || 1;
        const a = fromEl.getBoundingClientRect();
        const b = toEl.getBoundingClientRect();
        const x1 = ((a.left + a.width / 2) / vw) * 100;
        const y1 = ((a.top + a.height / 2) / vh) * 100;
        const x2 = ((b.left + b.width / 2) / vw) * 100;
        const y2 = ((b.top + b.height / 2) / vh) * 100;
        const mx = (x1 + x2) / 2;
        const my = (y1 + y2) / 2 - 6;

        path.setAttribute("d", `M${x1} ${y1} Q${mx} ${my} ${x2} ${y2}`);
        const len = path.getTotalLength ? path.getTotalLength() : 100;
        path.style.strokeDasharray = String(len);
        path.style.strokeDashoffset = String(len);

        svg.classList.add("active", "traveling");
        path.style.transition = "none";
        path.getBoundingClientRect();
        path.style.transition = "stroke-dashoffset 880ms cubic-bezier(0.22, 1, 0.36, 1)";
        path.style.strokeDashoffset = "0";

        const start = performance.now();
        const dur = 880;
        const step = (now) => {
            const t = Math.min(1, (now - start) / dur);
            // smoother ease-out cubic
            const ease = 1 - Math.pow(1 - t, 3);
            try {
                const pt = path.getPointAtLength(ease * len);
                bead.setAttribute("cx", pt.x);
                bead.setAttribute("cy", pt.y);
            } catch (_) {}
            if (t < 1) requestAnimationFrame(step);
            else {
                svg.classList.remove("traveling");
                setTimeout(() => svg.classList.remove("active"), 280);
                if (toName === "conversation" || toName === "response") {
                    const panel = document.getElementById("conversation-panel");
                    if (panel) {
                        panel.classList.add("energy-hit");
                        setTimeout(() => panel.classList.remove("energy-hit"), 500);
                    }
                }
            }
        };
        requestAnimationFrame(step);
    },

    burst() {
        if (this.reduced) return;
        const fx = document.getElementById("fx-overlay");
        if (!fx) return;
        fx.classList.remove("burst", "success", "error");
        void fx.offsetWidth;
        fx.classList.add("burst");
        const core = document.getElementById("hud-wrapper") || document.getElementById("voice-btn");
        if (core && typeof window.__jarvisParticleBurst === "function") {
            const r = core.getBoundingClientRect();
            window.__jarvisParticleBurst(r.left + r.width / 2, r.top + r.height / 2, "255,176,0");
        }
        setTimeout(() => fx.classList.remove("burst"), 750);
    },

    success() {
        if (this.reduced) return;
        const fx = document.getElementById("fx-overlay");
        if (!fx) return;
        fx.classList.remove("burst", "success", "error");
        void fx.offsetWidth;
        fx.classList.add("success");
        setTimeout(() => fx.classList.remove("success"), 850);
    },

    error() {
        if (this.reduced) return;
        const fx = document.getElementById("fx-overlay");
        if (!fx) return;
        fx.classList.remove("burst", "success", "error");
        void fx.offsetWidth;
        fx.classList.add("error");
        document.body.classList.add("fx-error-ambient");
        setTimeout(() => {
            fx.classList.remove("error");
            document.body.classList.remove("fx-error-ambient");
        }, 900);
    },

    setFileScanState(status) {
        const frame = document.getElementById("files-scan-frame");
        if (!frame) return;
        const s = String(status || "").toLowerCase();
        frame.classList.remove("scanning", "success", "error");
        if (/fail|error/.test(s)) {
            frame.classList.add("error");
            this.error();
        } else if (/done|complete|success|ready|analys/.test(s) && !/standby|upload|pending|scan/.test(s)) {
            frame.classList.add("success");
            this.success();
        } else if (s && s !== "standby") {
            frame.classList.add("scanning");
        }
    },

    resetSystemPipeline() {
        const pipe = document.getElementById("system-pipeline");
        if (!pipe) return;
        pipe.classList.add("running");
        pipe.querySelectorAll(".sys-step").forEach((el) => {
            el.classList.remove("active", "done", "fail");
        });
    },

    advanceSystemPipeline(detail) {
        const pipe = document.getElementById("system-pipeline");
        if (!pipe) return;
        const text = String(detail || "").toUpperCase();
        const steps = [...pipe.querySelectorAll(".sys-step")];
        let idx = 0;
        if (/EXEC|RUN|START/.test(text)) idx = 1;
        if (/VERIF|CHECK/.test(text)) idx = 2;
        if (/COMPLETE|DONE|SUCCESS|FINISH/.test(text)) idx = 3;
        if (/FAIL|ERROR/.test(text)) {
            steps.forEach((el, i) => {
                el.classList.toggle("done", i < 1);
                el.classList.toggle("fail", i === 1);
                el.classList.remove("active");
            });
            this.error();
            return;
        }
        steps.forEach((el, i) => {
            el.classList.toggle("done", i < idx);
            el.classList.toggle("active", i === idx);
            el.classList.remove("fail");
        });
        if (idx === 3) {
            this.success();
            pipe.classList.remove("running");
        } else {
            pipe.classList.add("running");
        }
    },

    onSpeakingEnergy() {
        // Keep speaking energy on the reactor — no outward throw to panels
    },
};

// ── CINEMATIC HERO SYSTEM (large contextual FX) ────────
const CinematicSystem = {
    reduced: typeof matchMedia !== "undefined" && matchMedia("(prefers-reduced-motion: reduce)").matches,
    _bootDone: false,
    _neuralTimer: null,
    _heroMode: false,
    _execStep: 0,

    el(id) { return document.getElementById(id); },

    _setEnv(mode) {
        document.body.classList.remove(
            "env-light-listen", "env-light-think", "env-light-exec",
            "env-light-success", "env-light-error"
        );
        if (mode) document.body.classList.add(`env-light-${mode}`);
    },

    _setHero(on) {
        this._heroMode = !!on;
        document.body.classList.toggle("cin-hero-active", !!on);
        document.body.classList.toggle("cin-dim-ui", !!on);
    },

    _show(id, ms) {
        const node = this.el(id);
        if (!node) return;
        node.classList.add("active");
        if (ms) {
            clearTimeout(node._cinHide);
            node._cinHide = setTimeout(() => node.classList.remove("active"), ms);
        }
    },

    _hide(id) {
        const node = this.el(id);
        if (node) node.classList.remove("active", "success", "error", "complete", "failed", "leaving", "collapsing");
    },

    _hideAllHero() {
        [
            "cin-hero-ring", "cin-neural-field", "cin-energy-flow", "cin-data-wall",
            "cin-data-rain", "cin-speak-field", "cin-voice-activate",
            "cin-scan-field", "cin-exec-graph", "cin-decision-field",
            "cin-success-burst", "cin-error-collapse", "cin-dissolve"
        ].forEach((id) => this._hide(id));
        this._setHero(false);
        document.body.classList.remove("cin-voice-activate");
    },

    async playBoot() {
        if (this._bootDone) return;
        this._bootDone = true;
        if (this.reduced) return;
        const boot = this.el("cin-boot");
        if (!boot) return;
        document.body.classList.add("cin-booting");
        boot.classList.add("active");
        boot.style.display = "";
        await new Promise((r) => setTimeout(r, 1600));
        boot.classList.add("leaving");
        await new Promise((r) => setTimeout(r, 350));
        boot.classList.remove("active", "leaving");
        document.body.classList.remove("cin-booting");
        this._show("cin-ambient");
        if (typeof playChime === "function") playChime("connect");
    },

    onVoiceActivate() {
        if (this.reduced) return;
        this._setHero(true);
        this._setEnv("listen");
        this._show("cin-hero-ring");
        this._show("cin-voice-activate", 1600);
        this._show("cin-energy-flow", 2000);
        this._show("cin-data-rain", 2200);
        setTimeout(() => {
            if (!document.body.classList.contains("core-listening") &&
                !document.body.classList.contains("core-thinking") &&
                !document.body.classList.contains("core-speaking")) {
                // keep hero if still in voice scene
            }
        }, 1800);
    },

    onVoiceState(state) {
        if (this.reduced) return;
        const s = state;
        if (s === "LISTENING") {
            this._setHero(true);
            this._setEnv("listen");
            this._hide("cin-hero-ring");
            this._hide("cin-energy-flow");
            this._hide("cin-voice-activate");
            this._show("cin-data-rain");
            this._hide("cin-neural-field");
            this._hide("cin-speak-field");
            this._hide("cin-data-wall");
        } else if (s === "THINKING") {
            this._setHero(true);
            this._setEnv("think");
            this._hide("cin-hero-ring");
            this._show("cin-data-wall");
            this._show("cin-data-rain");
            this._hide("cin-energy-flow");
            this._hide("cin-speak-field");
            this._hide("cin-neural-field");
        } else if (s === "SPEAKING") {
            this._setHero(true);
            this._setEnv("listen");
            this._hide("cin-neural-field");
            this._hide("cin-energy-flow");
            this._hide("cin-hero-ring");
            this._show("cin-speak-field");
            this._show("cin-data-wall");
            this._show("cin-data-rain");
            if (typeof AnimationSystem !== "undefined") {
                AnimationSystem.onSpeakingEnergy();
            }
        } else if (s === "ERROR") {
            this.playError();
        } else if (s === "READY" || s === "IDLE") {
            this._setEnv(null);
            this._hide("cin-neural-field");
            this._hide("cin-energy-flow");
            this._hide("cin-speak-field");
            this._hide("cin-data-wall");
            this._hide("cin-data-rain");
            this._hide("cin-hero-ring");
            this._setHero(false);
        }
    },

    onScene(scene) {
        if (this.reduced) return;
        this._hide("cin-decision-field");
        this._hide("cin-scan-field");
        this._hide("cin-exec-graph");
        this._hide("cin-dissolve");

        if (scene === "VOICE") {
            this._setHero(true);
            this._show("cin-hero-ring");
            this._show("cin-data-rain");
        } else if (scene === "RESPONSE") {
            this._setHero(true);
            this._hide("cin-hero-ring");
            this._show("cin-speak-field");
            this._show("cin-data-wall");
            this._show("cin-data-rain");
        } else if (scene === "FILES") {
            this._setHero(true);
            this._setEnv("think");
            this._show("cin-hero-ring");
            this._show("cin-scan-field");
            this._show("cin-data-rain");
        } else if (scene === "SYSTEM_ACTION") {
            this._setHero(true);
            this._setEnv("exec");
            this._execStep = 0;
            this._show("cin-hero-ring");
            this._show("cin-exec-graph");
            this._show("cin-data-rain");
            this.advanceExec(0);
            if (typeof AnimationSystem !== "undefined") {
                AnimationSystem.setCoreState("EXECUTING");
            }
        } else if (scene === "DECISION") {
            this._setHero(true);
            this._setEnv("error");
            this._show("cin-decision-field");
            this._show("cin-hero-ring");
        } else if (scene === "IDLE") {
            this._setEnv(null);
            this._hideAllHero();
            this._show("cin-ambient");
        }
    },

    onSceneDissolve() {
        if (this.reduced) return;
        this._show("cin-dissolve", 750);
        this._hide("cin-data-wall");
        this._hide("cin-neural-field");
        this._hide("cin-scan-field");
        this._hide("cin-exec-graph");
        this._hide("cin-decision-field");
        this._hide("cin-speak-field");
        this._hide("cin-energy-flow");
        this._hide("cin-data-rain");
        this._setHero(false);
        if (typeof AnimationSystem !== "undefined") {
            AnimationSystem.travelLight("response", "core");
            const wrap = document.getElementById("hud-wrapper");
            if (wrap && /executing|verifying/i.test(wrap.dataset.coreState || "")) {
                AnimationSystem.setCoreState("READY");
            }
        }
    },

    advanceExec(step) {
        const g = this.el("cin-exec-graph");
        if (!g) return;
        this._execStep = step;
        g.querySelectorAll(".cin-exec-step").forEach((el) => {
            const n = Number(el.getAttribute("data-step"));
            el.classList.toggle("on", n < step);
            el.classList.toggle("active-step", n === step);
        });
        if (typeof AnimationSystem !== "undefined") {
            AnimationSystem.setCoreState(step >= 2 ? "VERIFYING" : "EXECUTING");
        }
    },

    setFileResult(ok) {
        const scan = this.el("cin-scan-field");
        if (!scan || !scan.classList.contains("active")) return;
        scan.classList.toggle("success", !!ok);
        scan.classList.toggle("error", !ok);
        if (ok) this.playSuccess();
        else this.playError();
    },

    setExecComplete() {
        const g = this.el("cin-exec-graph");
        if (g) {
            g.classList.add("complete");
            g.querySelectorAll(".cin-exec-step").forEach((el) => {
                el.classList.add("on");
                el.classList.remove("active-step");
            });
        }
        this.advanceExec(3);
        this.playSuccess();
        setTimeout(() => {
            if (typeof AnimationSystem !== "undefined") AnimationSystem.setCoreState("READY");
        }, 900);
    },

    playSuccess() {
        if (this.reduced) return;
        this._setEnv("success");
        this._show("cin-success-burst", 1050);
        setTimeout(() => this._setEnv(null), 1100);
        if (typeof AnimationSystem !== "undefined") AnimationSystem.success();
    },

    playError() {
        if (this.reduced) return;
        this._setEnv("error");
        this._setHero(true);
        this._show("cin-error-collapse", 1100);
        setTimeout(() => {
            this._setEnv(null);
            if (!document.body.classList.contains("core-listening") &&
                !document.body.classList.contains("core-thinking") &&
                !document.body.classList.contains("core-speaking")) {
                this._setHero(false);
            }
        }, 1200);
        if (typeof AnimationSystem !== "undefined") AnimationSystem.error();
    },

    buildNeuralField() {
        const svg = this.el("cin-neural-field");
        if (!svg) return;
        svg.innerHTML = "";
        svg.classList.remove("collapsing");
        const W = 900, H = 560;
        const nodes = [];
        const count = window.innerWidth < 900 ? 28 : 48;
        // staged layout: sparse ring → denser cloud around center
        for (let i = 0; i < count; i++) {
            const ang = (i / count) * Math.PI * 2;
            const ring = 0.25 + (i % 4) * 0.18;
            const jitter = (Math.random() - 0.5) * 70;
            nodes.push({
                x: W / 2 + Math.cos(ang) * (ring * Math.min(W, H) * 0.42) + jitter,
                y: H / 2 + Math.sin(ang) * (ring * Math.min(W, H) * 0.38) + jitter * 0.6,
                r: 2.2 + Math.random() * 3.2,
            });
        }
        nodes[0] = { x: W / 2, y: H / 2, r: 6 };
        const ns = "http://www.w3.org/2000/svg";
        const maxDist = window.innerWidth < 900 ? 150 : 170;
        for (let i = 0; i < nodes.length; i++) {
            for (let j = i + 1; j < nodes.length; j++) {
                const dx = nodes[i].x - nodes[j].x;
                const dy = nodes[i].y - nodes[j].y;
                const d = Math.sqrt(dx * dx + dy * dy);
                if (d < maxDist || (i === 0 && d < 260)) {
                    const line = document.createElementNS(ns, "line");
                    line.setAttribute("x1", nodes[i].x);
                    line.setAttribute("y1", nodes[i].y);
                    line.setAttribute("x2", nodes[j].x);
                    line.setAttribute("y2", nodes[j].y);
                    line.setAttribute("class", "nn-link");
                    line.style.opacity = "0";
                    line.style.transition = `opacity 0.5s ease ${40 + i * 8}ms`;
                    svg.appendChild(line);
                    requestAnimationFrame(() => {
                        line.style.opacity = String(0.2 + Math.random() * 0.45);
                    });
                }
            }
        }
        nodes.forEach((n, idx) => {
            const c = document.createElementNS(ns, "circle");
            c.setAttribute("cx", n.x);
            c.setAttribute("cy", n.y);
            c.setAttribute("r", n.r);
            c.setAttribute("class", "nn-node");
            c.style.opacity = "0";
            c.style.transition = `opacity 0.4s ease ${idx * 14}ms, transform 0.4s ease`;
            svg.appendChild(c);
            requestAnimationFrame(() => { c.style.opacity = "1"; });
        });
        const packetCount = window.innerWidth < 900 ? 5 : 8;
        for (let p = 0; p < packetCount; p++) {
            const a = nodes[1 + (p * 5) % (nodes.length - 1)];
            const b = nodes[0];
            if (!a) continue;
            const pkt = document.createElementNS(ns, "circle");
            pkt.setAttribute("r", "3");
            pkt.setAttribute("fill", "#FFB000");
            pkt.style.filter = "drop-shadow(0 0 4px #FFB000)";
            const anim = document.createElementNS(ns, "animateMotion");
            anim.setAttribute("dur", `${1.2 + p * 0.22}s`);
            anim.setAttribute("repeatCount", "indefinite");
            anim.setAttribute("path", `M${a.x} ${a.y} Q${(a.x + b.x) / 2} ${(a.y + b.y) / 2 - 40} ${b.x} ${b.y}`);
            pkt.appendChild(anim);
            svg.appendChild(pkt);
        }
    },

    collapseNeural() {
        const svg = this.el("cin-neural-field");
        if (!svg || !svg.classList.contains("active")) return;
        svg.classList.add("collapsing");
        setTimeout(() => this._hide("cin-neural-field"), 520);
    },

    initParallax() {
        // Parallax disabled — page should stay fixed under mouse move
    },
};

// ── CHAT HISTORY popup (previous conversations, center-stage) ──────
// Independent of the shared HUD popup layer (openHudPopup/closeHudPopup
// above) by design: those popups dim the whole screen and float over
// everything, but this must ONLY replace the Arc Reactor while every
// other panel — including the right-side CURRENT Chats panel — stays
// untouched. See #scene-stage.chat-history-open in style.css.
const ChatHistory = {
    open: false,
    view: "list",       // "list" | "conversation"
    sessions: null,     // cached list, refetched each time the popup opens
    activeSessionId: null,

    init() {
        const btn = document.getElementById("chat-history-btn");
        const closeBtn = document.getElementById("chat-history-close");
        const backBtn = document.getElementById("chat-history-back");
        if (btn) btn.addEventListener("click", () => this.toggle());
        if (closeBtn) closeBtn.addEventListener("click", () => this.close());
        if (backBtn) backBtn.addEventListener("click", () => this.showList());
        document.addEventListener("keydown", (e) => {
            if (e.key === "Escape" && this.open) this.close();
        });
    },

    toggle() {
        if (this.open) {
            this.close();
        } else {
            this.openPopup();
        }
    },

    openPopup() {
        const stage = document.getElementById("scene-stage");
        const popup = document.getElementById("chat-history-popup");
        const btn = document.getElementById("chat-history-btn");
        if (!stage || !popup) return;
        this.open = true;
        popup.hidden = false;
        // Force layout so the opacity/transform transition actually
        // runs instead of the class landing on the same frame.
        void popup.offsetWidth;
        stage.classList.add("chat-history-open");
        if (btn) {
            btn.classList.add("active");
            btn.setAttribute("aria-expanded", "true");
        }
        this.showList();
    },

    close() {
        const stage = document.getElementById("scene-stage");
        const popup = document.getElementById("chat-history-popup");
        const btn = document.getElementById("chat-history-btn");
        if (!stage || !popup) return;
        this.open = false;
        stage.classList.remove("chat-history-open");
        if (btn) {
            btn.classList.remove("active");
            btn.setAttribute("aria-expanded", "false");
        }
        // Match the existing popup-close timing (see closeHudPopup)
        // rather than yanking the panel out mid-transition.
        setTimeout(() => {
            if (!this.open) popup.hidden = true;
        }, 280);
    },

    showList() {
        this.view = "list";
        this.activeSessionId = null;
        const backBtn = document.getElementById("chat-history-back");
        const title = document.getElementById("chat-history-title");
        const subtitle = document.getElementById("chat-history-subtitle");
        const list = document.getElementById("chat-history-list");
        const conv = document.getElementById("chat-history-conversation");
        if (backBtn) backBtn.hidden = true;
        if (title) title.textContent = "CHAT HISTORY";
        if (subtitle) subtitle.textContent = "Your previous conversations";
        if (conv) conv.hidden = true;
        if (list) list.hidden = false;
        this._fetchSessions();
    },

    async _fetchSessions() {
        const list = document.getElementById("chat-history-list");
        if (!list) return;
        list.innerHTML = `<div class="chat-history-loading">Loading previous conversations…</div>`;
        try {
            // exclude_session_id keeps the CURRENT conversation (already
            // shown in the right-side Chats panel) out of this list —
            // the one hard rule this feature must never violate.
            const res = await hudFetch(
                `${BACKEND_URL}/sessions/previous?exclude_session_id=${encodeURIComponent(sessionId || "")}&limit=50`
            );
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            const data = await res.json();
            this.sessions = data.sessions || [];
            this._renderList();
        } catch (e) {
            list.innerHTML = `
                <div class="chat-history-error">
                    Couldn't load previous conversations.
                    <button type="button" class="chat-history-retry">Retry</button>
                </div>`;
            const retry = list.querySelector(".chat-history-retry");
            if (retry) retry.addEventListener("click", () => this._fetchSessions());
        }
    },

    _renderList() {
        const list = document.getElementById("chat-history-list");
        if (!list) return;
        if (!this.sessions || this.sessions.length === 0) {
            list.innerHTML = `<div class="chat-history-empty">No previous conversations yet.</div>`;
            return;
        }
        list.innerHTML = "";
        this.sessions.forEach((s) => {
            const item = document.createElement("button");
            item.type = "button";
            item.className = "chat-history-item";
            item.setAttribute("data-session-id", s.session_id);
            const when = s.updated_at ? this._formatWhen(s.updated_at) : "";
            item.innerHTML = `
                <span class="chat-history-item-icon">💬</span>
                <span class="chat-history-item-text">
                    <span class="chat-history-item-name"></span>
                    <span class="chat-history-item-meta"></span>
                </span>
                <span class="chat-history-item-chevron">›</span>`;
            item.querySelector(".chat-history-item-name").textContent = s.title || "JARVIS Session";
            item.querySelector(".chat-history-item-meta").textContent = when;
            item.addEventListener("click", () => this.openConversation(s.session_id, s.title));
            list.appendChild(item);
        });
    },

    _formatWhen(isoTimestamp) {
        try {
            const d = new Date(isoTimestamp + "Z");
            const datePart = d.toLocaleDateString(undefined, { day: "2-digit", month: "short", year: "numeric" });
            const timePart = d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
            return `${datePart} · ${timePart}`;
        } catch (e) {
            return "";
        }
    },

    async openConversation(targetSessionId, titleText) {
        this.view = "conversation";
        this.activeSessionId = targetSessionId;
        const backBtn = document.getElementById("chat-history-back");
        const title = document.getElementById("chat-history-title");
        const subtitle = document.getElementById("chat-history-subtitle");
        const list = document.getElementById("chat-history-list");
        const conv = document.getElementById("chat-history-conversation");
        if (backBtn) backBtn.hidden = false;
        if (title) title.textContent = titleText || "Conversation";
        if (subtitle) subtitle.textContent = "Read-only · previous conversation";
        if (list) list.hidden = true;
        if (conv) {
            conv.hidden = false;
            conv.innerHTML = `<div class="chat-history-loading">Loading conversation…</div>`;
        }

        try {
            const res = await hudFetch(
                `${BACKEND_URL}/history?session_id=${encodeURIComponent(targetSessionId)}&limit=200`
            );
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            const data = await res.json();
            this._renderConversation(data.messages || []);
        } catch (e) {
            if (conv) {
                conv.innerHTML = `
                    <div class="chat-history-error">
                        Couldn't load this conversation.
                        <button type="button" class="chat-history-retry">Retry</button>
                    </div>`;
                const retry = conv.querySelector(".chat-history-retry");
                if (retry) retry.addEventListener("click", () => this.openConversation(targetSessionId, titleText));
            }
        }
    },

    _renderConversation(messages) {
        const conv = document.getElementById("chat-history-conversation");
        if (!conv) return;
        if (!messages.length) {
            conv.innerHTML = `<div class="chat-history-empty">This conversation has no messages.</div>`;
            return;
        }
        conv.innerHTML = "";
        messages.forEach((m) => {
            const bubble = document.createElement("div");
            const role = m.role === "user" ? "user" : "assistant";
            bubble.className = `chat-history-msg chat-history-msg-${role}`;
            const roleLabel = document.createElement("span");
            roleLabel.className = "chat-history-msg-role";
            roleLabel.textContent = role === "user" ? "YOU" : "JARVIS";
            bubble.appendChild(roleLabel);
            bubble.appendChild(document.createTextNode(m.content || ""));
            conv.appendChild(bubble);
        });
        conv.scrollTop = conv.scrollHeight;
    },
};

// ── HUD POPUPS (declutter docks) ───────────────────────
function initHudPopups() {
    document.querySelectorAll("[data-open-popup]").forEach((btn) => {
        btn.addEventListener("click", () => openHudPopup(btn.getAttribute("data-open-popup")));
    });
    const backdrop = document.getElementById("hud-popup-backdrop");
    if (backdrop) backdrop.addEventListener("click", () => closeHudPopup());
    document.querySelectorAll("[data-close-popup]").forEach((btn) => {
        btn.addEventListener("click", () => closeHudPopup());
    });
    document.addEventListener("keydown", (e) => {
        if (e.key === "Escape") closeHudPopup();
    });
}

function openHudPopup(name) {
    if (!name || name === "system-overview" || name === "system-health") return;
    const layer = document.getElementById("hud-popup-layer");
    if (!layer) return;
    layer.hidden = false;
    document.body.classList.add("hud-popup-open");
    layer.querySelectorAll(".hud-popup").forEach((panel) => {
        const match = panel.getAttribute("data-popup") === name;
        panel.hidden = !match;
        panel.classList.toggle("is-open", match);
        if (match) {
            panel.classList.remove("is-closing", "is-settled", "is-constructing");
            void panel.offsetWidth;
            panel.classList.add("is-entering");
            setTimeout(() => {
                panel.classList.remove("is-entering");
                panel.classList.add("is-settled");
            }, 360);
        } else {
            panel.classList.remove("is-open", "is-entering", "is-constructing", "is-settled", "is-closing");
        }
    });
    document.querySelectorAll(".ref-tool, .dock-btn").forEach((btn) => {
        btn.classList.toggle("active", btn.getAttribute("data-open-popup") === name);
    });
}

function closeHudPopup() {
    const layer = document.getElementById("hud-popup-layer");
    if (!layer || layer.hidden) return;
    const open = layer.querySelector(".hud-popup.is-open");
    if (open) {
        open.classList.remove("is-settled", "is-entering", "is-constructing");
        open.classList.add("is-closing");
        setTimeout(() => {
            open.hidden = true;
            open.classList.remove("is-open", "is-closing");
            layer.hidden = true;
            document.body.classList.remove("hud-popup-open");
        }, 280);
    } else {
        layer.hidden = true;
        document.body.classList.remove("hud-popup-open");
    }
    document.querySelectorAll(".ref-tool, .dock-btn").forEach((btn) => btn.classList.remove("active"));
}

// ── INIT ───────────────────────────────────────────────
document.addEventListener("DOMContentLoaded", () => {
    generateSessionId();
    startClock();
    initParticles();
    initWaveform();
    connectWebSocket();
    startStatusPolling();
    buildRingTicks();
    // NOT calling loadConversationHistory() here — see its definition
    // below for why. The right-side Chats panel represents ONLY the
    // current session; generateSessionId() above just minted a brand
    // new one, so there is nothing of "this session" to load yet.
    initProactiveToggle();
    SceneController._setStagePhase("idle");
    SceneController._setBodyScene("IDLE");
    initHudPopups();
    ChatHistory.init();
    if (typeof CinematicSystem !== "undefined") {
        CinematicSystem.initParallax();
        CinematicSystem.playBoot();
    }

    // Preview: ?fx=exec | ?fx=verify
    const fx = new URLSearchParams(location.search).get("fx");
    if (fx === "exec" || fx === "verify") {
        setTimeout(() => {
            if (typeof AnimationSystem === "undefined") return;
            if (fx === "verify") {
                AnimationSystem.setCoreState("VERIFYING");
                setTimeout(() => AnimationSystem.setCoreState("READY"), 4500);
            } else {
                AnimationSystem.setCoreState("EXECUTING");
                setTimeout(() => AnimationSystem.setCoreState("VERIFYING"), 2200);
                setTimeout(() => AnimationSystem.setCoreState("READY"), 4500);
            }
        }, 1700);
    }

    // Interactive HUD affordances
    document.querySelectorAll(".module-row[role='button']").forEach((row) => {
        const activate = () => {
            const label = row.querySelector(".mod-label")?.textContent?.trim() || "module";
            quickCmd(`Status check: ${label}`);
            closeHudPopup();
        };
        row.addEventListener("click", activate);
        row.addEventListener("keydown", (e) => {
            if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                activate();
            }
        });
    });

    // Section 21: hide the "new messages" pill once the user scrolls
    // back down near the bottom themselves.
    const convList = document.getElementById("conversation-list");
    if (convList) {
        convList.addEventListener("scroll", () => {
            const nearBottom = (convList.scrollHeight - convList.scrollTop - convList.clientHeight) < 60;
            if (nearBottom) hideNewMessagesIndicator();
        });
    }
});

// ── SESSION ────────────────────────────────────────────
function generateSessionId() {
    sessionId = "sess-" + Math.random().toString(36).substr(2, 9);
    const el = document.getElementById("session-id-display");
    if (el) el.textContent = sessionId.toUpperCase();
}

// ── CLOCK ──────────────────────────────────────────────
function startClock() {
    const days = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
    const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sept", "Oct", "Nov", "Dec"];
    function tick() {
        const now  = new Date();
        const hh = String(now.getHours()).padStart(2, "0");
        const mm = String(now.getMinutes()).padStart(2, "0");
        const time = `${hh}:${mm}`;
        const dd = now.getDate();
        const date = `${days[now.getDay()]}, ${dd} ${months[now.getMonth()]} ${now.getFullYear()}`;
        const clockEl = document.getElementById("clock-display");
        const dateEl  = document.getElementById("date-display");
        if (clockEl) clockEl.textContent = time;
        if (dateEl)  dateEl.textContent  = date;
        const healthClock = document.getElementById("health-clock");
        const healthDate = document.getElementById("health-date");
        if (healthClock) healthClock.textContent = time;
        if (healthDate) healthDate.textContent = date;
    }
    tick();
    setInterval(tick, 1000);
}

// ── WEBSOCKET ──────────────────────────────────────────
function connectWebSocket() {
    clearTimeout(wsReconnectTimer);
    try {
        ws = new WebSocket(WS_URL);
    } catch (e) {
        setWsStatus("OFFLINE");
        scheduleReconnect();
        return;
    }

    ws.onopen = () => {
        setWsStatus("ONLINE");
        addLogEntry("WebSocket connected.", "success");
        const token = getApiToken();
        if (token) {
            ws.send(JSON.stringify({ type: "auth", token: token }));
        } else {
            bootstrapAuthToken().then((tok) => {
                if (tok && ws && ws.readyState === WebSocket.OPEN) {
                    ws.send(JSON.stringify({ type: "auth", token: tok }));
                }
            });
        }
        ws.send(JSON.stringify({ type: "ping" }));
    };

    ws.onmessage = (event) => {
        try {
            const data = JSON.parse(event.data);
            handleWsMessage(data);
        } catch (e) {
            console.error("[JARVIS] WS parse error:", e);
        }
    };

    ws.onerror = () => {
        setWsStatus("ERROR");
        addLogEntry("WebSocket error.", "error");
    };

    ws.onclose = () => {
        setWsStatus("RECONNECTING");
        addLogEntry("WebSocket disconnected. Reconnecting...", "error");
        scheduleReconnect();
    };
}

let _reconnectAttempts = 0;
function scheduleReconnect() {
    clearTimeout(wsReconnectTimer);
    _reconnectAttempts++;
    const delay = Math.min(30000, Math.round(1500 * Math.pow(1.5, Math.min(_reconnectAttempts, 8))));
    wsReconnectTimer = setTimeout(() => {
        addLogEntry(`Attempting reconnect (attempt ${_reconnectAttempts})...`, "info");
        connectWebSocket();
    }, delay);
}

function reconnectWebSocketNow() {
    clearTimeout(wsReconnectTimer);
    _reconnectAttempts = 0;
    setWsStatus("RECONNECTING");
    connectWebSocket();
}
window.reconnectWebSocketNow = reconnectWebSocketNow;

async function ensureWebSocketConnected(timeoutMs = 4000) {
    if (ws && ws.readyState === WebSocket.OPEN) return true;
    if (!ws || ws.readyState === WebSocket.CLOSED || ws.readyState === WebSocket.CLOSING) {
        connectWebSocket();
    }
    const start = performance.now();
    while (performance.now() - start < timeoutMs) {
        if (ws && ws.readyState === WebSocket.OPEN) return true;
        await new Promise(r => setTimeout(r, 100));
    }
    return Boolean(ws && ws.readyState === WebSocket.OPEN);
}

let isStreamingChat = false;
let activeStreamingBubble = null;
let activeStreamingText = "";

function setChatStreamingState(streaming) {
    isStreamingChat = streaming;
    const sendBtn = document.getElementById("send-btn");
    const stopBtn = document.getElementById("chat-stop-btn");
    if (stopBtn) {
        if (streaming) {
            stopBtn.classList.remove("hidden");
            stopBtn.style.display = "flex";
        } else {
            stopBtn.classList.add("hidden");
            stopBtn.style.display = "none";
        }
    }
    if (sendBtn) {
        if (streaming) {
            sendBtn.classList.add("hidden");
            sendBtn.style.display = "none";
            sendBtn.disabled = true;
        } else {
            sendBtn.classList.remove("hidden");
            sendBtn.style.display = "";
            sendBtn.disabled = false;
        }
    }
}

function cancelChatStream() {
    if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({
            type: "chat_cancel",
            session_id: sessionId || "",
        }));
    }
    setChatStreamingState(false);
}

function handleWsMessage(data) {
    switch (data.type) {

        case "connected":
            addLogEntry("JARVIS interface ready.", "success");
            break;

        case "auth_success":
            addLogEntry("WebSocket authenticated.", "success");
            break;

        case "auth_error":
            addLogEntry("WebSocket authentication failed.", "error");
            break;

        case "pong":
            break;

        case "message":
            // ── FIX 3: All messages go to conversation panel ──
            if (data.role === "user") {
                addChatBubble("user", data.content, data.timestamp, null, data.attachment || null);
            } else if (data.role === "assistant") {
                _clearThinkingTimeout();
                clearTurnTimeout();
                removeChatThinking();
                addChatBubble("assistant", data.content, data.timestamp);
                // Update response text, but NEVER leave VOICE while the
                // mic session is live — RESPONSE dims the reactor to 15%
                // (see style.css), which made thinking/speaking look like
                // the UI was frozen on LISTENING after integration.
                updateResponsePanel(data.content, { stayInVoice: voiceActive });
                setResponseStatus("STANDBY");
                if (!voiceActive) {
                    SceneController.enter("RESPONSE");
                }
            }
            break;

        case "chat_stream_start":
            removeChatThinking();
            setChatStreamingState(true);
            setResponseStatus("PROCESSING", true);
            if (window.setHudOrbState) window.setHudOrbState("thinking", "Responding...");
            activeStreamingText = "";
            activeStreamingBubble = addChatBubble("assistant", "", new Date().toISOString());
            break;

        case "chat_token":
            if (data.token) {
                activeStreamingText += data.token;
                if (activeStreamingBubble) {
                    const textEl = activeStreamingBubble.querySelector(".bubble-text");
                    if (textEl) {
                        textEl.textContent = activeStreamingText;
                    }
                }
                updateResponsePanel(activeStreamingText, { stayInVoice: voiceActive });
                const convList = document.getElementById("conversation-list");
                if (convList) convList.scrollTop = convList.scrollHeight;
            }
            break;

        case "chat_stream_end":
            clearTurnTimeout();
            removeChatThinking();
            setChatStreamingState(false);
            setResponseStatus("STANDBY");
            if (window.setHudOrbState) window.setHudOrbState("done", "Complete");
            if (data.session_id) sessionId = data.session_id;
            const finalStreamText = data.response || activeStreamingText;
            if (activeStreamingBubble) {
                const textEl = activeStreamingBubble.querySelector(".bubble-text");
                if (textEl) {
                    textEl.innerHTML = renderMarkdown(finalStreamText);
                    enhanceCodeBlocks(textEl);
                }
                activeStreamingBubble.dataset.rawText = finalStreamText;
            } else if (finalStreamText) {
                addChatBubble("assistant", finalStreamText, new Date().toISOString());
            }
            updateResponsePanel(finalStreamText, { stayInVoice: voiceActive });
            activeStreamingBubble = null;
            activeStreamingText = "";
            break;

        case "chat_stream_cancelled":
            clearTurnTimeout();
            removeChatThinking();
            setChatStreamingState(false);
            setResponseStatus("STANDBY");
            if (window.setHudOrbState) window.setHudOrbState("idle", "Cancelled");
            const partial = data.partial_response || activeStreamingText;
            if (activeStreamingBubble) {
                const textEl = activeStreamingBubble.querySelector(".bubble-text");
                if (textEl) {
                    textEl.innerHTML = renderMarkdown(partial ? `${partial} *(cancelled)*` : "*(cancelled)*");
                }
            }
            activeStreamingBubble = null;
            activeStreamingText = "";
            break;

        case "chat_error":
            clearTurnTimeout();
            removeChatThinking();
            setChatStreamingState(false);
            setResponseStatus("ERROR");
            if (window.setHudOrbState) window.setHudOrbState("error", "Attention Required");
            if (activeStreamingBubble) {
                activeStreamingBubble.remove();
                activeStreamingBubble = null;
            }
            activeStreamingText = "";
            addChatErrorBubble(data.code || "CHAT_ERROR", data.message || "Turn processing failed.", _lastSubmittedTurn ? _lastSubmittedTurn.message : "");
            updateResponsePanel(`⚠ ${data.message || "Error"}`);
            break;
            break;

        case "status":
            updateStatusFromData(data);
            break;

        case "notification":
            if (window.HUD && typeof window.HUD.onNotificationReceived === "function") {
                window.HUD.onNotificationReceived(data.data);
            }
            break;

        case "task_created":
        case "task_updated":
        case "task_deleted":
            if (window.HUD && typeof window.HUD.loadTasks === "function") {
                window.HUD.loadTasks();
            }
            break;

        case "notifications_cleared":
            if (window.HUD && typeof window.HUD.loadNotifications === "function") {
                window.HUD.loadNotifications();
            }
            break;

        case "backend_state":
            // Real backend state machine broadcast from state.py —
            // distinct from "voice_state" above (which is the LiveKit
            // voice agent's own turn-scoped state). This fires for
            // every JarvisState transition AND every same-state detail
            // update, which is what makes multi-step progress (a debug
            // investigation's "step 3/8: analyzing code") visible here
            // instead of the UI just freezing on step 1 — see
            // state.py's set_state() docstring for why same-state
            // calls are allowed through.
            updateBackendProgress(data);
            if (data.state === "EXECUTING") {
                SceneController.enter("SYSTEM_ACTION", { detail: data.detail || "EXECUTING…" });
            } else if (data.state === "IDLE" || data.state === "READY" || data.state === "SPEAKING") {
                if (SceneController.current === "SYSTEM_ACTION") {
                    if (typeof AnimationSystem !== "undefined") {
                        AnimationSystem.advanceSystemPipeline("COMPLETE");
                    }
                    if (typeof CinematicSystem !== "undefined") {
                        CinematicSystem.setExecComplete();
                    }
                    setTimeout(() => {
                        if (SceneController.current === "SYSTEM_ACTION") {
                            SceneController.dissolveToIdle();
                        }
                    }, 800);
                }
            } else if (data.state === "ERROR") {
                if (SceneController.current === "SYSTEM_ACTION") {
                    if (typeof AnimationSystem !== "undefined") {
                        AnimationSystem.advanceSystemPipeline("ERROR");
                    }
                    setTimeout(() => {
                        if (SceneController.current === "SYSTEM_ACTION") {
                            SceneController.dissolveToIdle();
                        }
                    }, 1200);
                }
            }
            break;

        case "cancellation":
            if (SceneController.current === "SYSTEM_ACTION" || SceneController.current === "DECISION") {
                if (typeof AnimationSystem !== "undefined") {
                    AnimationSystem.advanceSystemPipeline("ERROR");
                    AnimationSystem.setCoreState("READY");
                }
                SceneController.dissolveToIdle();
            }
            hidePermissionModal();
            break;

        case "voice_state":
            // Real agent-side state pushed from backend
            {
                const raw = String(data.state || "").toLowerCase();
                if (
                    voiceSessionReadyResolver &&
                    (raw === "listening" || raw === "speaking" || raw === "idle")
                ) {
                    const resolve = voiceSessionReadyResolver;
                    voiceSessionReadyResolver = null;
                    resolve();
                }
                if (!voiceActive) break;
                if (raw === "thinking") {
                    setVoiceState("THINKING");
                    SceneController.enter("VOICE", { state: "THINKING" });
                } else if (raw === "speaking") {
                    _clearThinkingTimeout();
                    jarvisSpeaking = true;
                    setVoiceState("SPEAKING");
                    playChime("speakStart");
                    SceneController.enter("VOICE", { state: "SPEAKING" });
                } else if (raw === "listening" || raw === "idle") {
                    _clearThinkingTimeout();
                    jarvisSpeaking = false;
                    setVoiceState("LISTENING");
                    playChime("listenStart");
                    SceneController.enter("VOICE", { state: "LISTENING" });
                    const resp = document.getElementById("response-text");
                    if (resp && resp.classList.contains("thinking")) {
                        resp.classList.remove("thinking");
                    }
                    if (data.detail && data.detail.includes("no speech detected")) {
                        if (resp) {
                            resp.textContent = "Didn't catch that. Please speak clearly into your microphone.";
                        }
                    }
                    if (typeof startListeningTurn === "function") {
                        startListeningTurn();
                    }
                }
            }
            break;

        case "voice_error":
            {
                voiceErrorRetryCount++;
                const errText = data.error || data.detail || "Speech recognition failed.";
                const errCode = data.code || "VOICE_ERROR";
                addLogEntry(`[VOICE ERROR] (${errCode}) ${errText}`, "error");

                // 1. Visible error in conversation list
                if (typeof addChatErrorBubble === "function") {
                    addChatErrorBubble(errCode, errText);
                }

                // 2. Visible readout in HUD status
                const hudStatus = document.getElementById("hud-core-status-text");
                if (hudStatus) {
                    hudStatus.textContent = "Speech Recognition Failed";
                }

                const resp = document.getElementById("response-text");
                if (resp) {
                    clearTypewriter();
                    resp.classList.remove("thinking");
                    resp.textContent = `[Voice Error] ${errText}\n\nTip: Check microphone input, speak closer to the mic, and try again.`;
                }
                setVoiceState("ERROR");
                const audioStatus = document.getElementById("audio-status");
                if (audioStatus) audioStatus.textContent = "ERROR";

                if (voiceErrorRetryCount <= MAX_VOICE_ERROR_RETRIES) {
                    setTimeout(() => {
                        if (voiceActive && !jarvisSpeaking) {
                            setVoiceState("LISTENING");
                            if (audioStatus) audioStatus.textContent = "ACTIVE";
                            if (typeof startListeningTurn === "function") {
                                startListeningTurn();
                            }
                        }
                    }, 3000);
                } else {
                    addLogEntry(`[VOICE] Maximum error retries (${MAX_VOICE_ERROR_RETRIES}) reached. Disabling auto-listen to avoid loop.`, "warn");
                    if (hudStatus) {
                        hudStatus.textContent = "Mic paused (click mic to retry)";
                    }
                    voiceActive = false;
                    try {
                        if (typeof deactivateVoice === "function") deactivateVoice();
                    } catch (_) {}
                }
            }
            break;

        case "voice_transcript":
            if (data.text) {
                if (data.text !== "(no speech detected)" && data.text !== "(unclear audio)") {
                    voiceErrorRetryCount = 0; // Reset error retry counter on valid speech turn
                }
                const isCloud = !!(data.cloud_call || data.provider === "groq");
                addLogEntry(`[VOICE] Recognized: "${data.text}" (${isCloud ? "Cloud/Groq" : "Local/Whisper"})`, "info");
                if (data.text !== "(no speech detected)" && data.text !== "(unclear audio)") {
                    const meta = isCloud ? { cloud_call: true, timings: { model_used: "groq" } } : null;
                    addChatBubble("user", data.text, new Date().toISOString(), null, null, meta);
                }
                if (isCloud && window.showHudCloudTurnIndicator) {
                    window.showHudCloudTurnIndicator("Groq STT");
                }
                const resp = document.getElementById("response-text");
                if (resp && voiceActive) {
                    clearTypewriter();
                    if (data.text === "(no speech detected)") {
                        resp.classList.remove("thinking");
                        resp.textContent = "Didn't catch that. Please speak clearly into your microphone.";
                    } else if (data.text === "(unclear audio)") {
                        resp.classList.remove("thinking");
                        resp.textContent = "Audio was unclear. Could you repeat that?";
                    } else {
                        resp.classList.add("thinking");
                        resp.textContent = `Heard: "${data.text}"\n\nThinking...`;
                    }
                }
            }
            break;

        case "voice_diagnostic":
            if (data.diagnostic) {
                const d = data.diagnostic;
                const confText = d.confidence !== null ? ` (conf: ${Math.round(d.confidence * 100)}%)` : "";
                addLogEntry(`[VOICE-DIAG] STT: ${d.stt_provider} (${d.transcription_latency_ms}ms)${confText} | Total: ${d.total_response_latency_ms}ms`, "info");
            }
            break;

        case "voice_audio_chunk":
            handleIncomingVoiceAudioChunk(data);
            break;

        case "system_alert":
            // Legacy alias — the old SystemHealthMonitor emitted this
            // type; superseded by "proactive_event" below, but handled
            // the same way in case anything still sends it.
        case "proactive_event":
            // New — proactive_engine.py's SYSTEM/SECURITY/STORAGE/VOICE
            // detectors, with real debouncing/cooldown/severity/
            // recovery already applied server-side (see
            // proactive_engine.py's docstring). Never fired on a fixed
            // timer regardless of conditions.
            handleProactiveNotification(normalizeProactiveEvent(data));
            break;

        case "background_task_notification":
            // Pre-existing (background_tasks.py's TaskManager) —
            // DEVELOPMENT category build/test/dev-server failures.
            // This broadcast already existed; it simply had nothing on
            // the frontend rendering it until now.
            handleProactiveNotification(normalizeBackgroundTaskEvent(data));
            break;

        case "health_alert":
            // Pre-existing (project_health.py's ProjectHealthMonitor) —
            // PROJECT category (git/test/dependency signals). Same
            // situation: already implemented server-side, never
            // surfaced client-side until now.
            handleProactiveNotification(normalizeHealthAlertEvent(data));
            break;

        case "active_mode":
            // Section 15 — "ACTIVE MODE should become SYSTEM" while a
            // security/storage request runs, reverting afterward. Real
            // backend-driven text swap, not a client-side guess.
            {
                const el = document.getElementById("active-mode-value");
                if (el) el.textContent = data.mode || "ASSISTANT";
                const chip = document.getElementById("idle-mode-chip");
                if (chip) chip.textContent = data.mode || "ASSISTANT";
            }
            break;

        case "confirmation_request":
            // A CONFIRM-tier tool (Section 13: terminal commands, git
            // commits, screen capture, and now system_security_scan /
            // system_clean_junk) is waiting on the user. This already
            // fired from the backend for every such tool before this
            // change — it just had nothing listening for it, so the
            // only way to approve/deny was never actually reachable
            // from the UI. Rendered as a plain assistant bubble with
            // two buttons, using the existing conversation panel per
            // Section 15 ("use the existing JARVIS response/
            // conversation system"), not a new dashboard.
            renderConfirmationRequest(data);
            SceneController.enter("DECISION", {
                reason: data.reason || `Confirm "${data.tool}"?`,
            });
            break;

        default:
            break;
    }
}

function setWsStatus(status) {
    const el = document.getElementById("status-ws");
    if (el) {
        el.textContent = status;
        el.className   = "info-value " + (
            status === "ONLINE"       ? "online"  :
            status === "RECONNECTING" ? "warning" : "offline"
        );
    }
    const link = document.getElementById("idle-link-status");
    if (link) {
        link.textContent = status === "ONLINE" ? "ONLINE" : status;
        link.className = "plate-val" + (status === "ONLINE" ? " ok" : "");
    }
    const dot = document.getElementById("dot-backend");
    if (dot && status === "RECONNECTING") {
        dot.classList.add("reconnecting");
    }

    // Persistent failure banner
    const banner = document.getElementById("hud-connection-banner");
    const bannerText = document.getElementById("hud-banner-text");
    if (banner) {
        if (status === "ONLINE") {
            banner.classList.add("hidden");
        } else {
            banner.classList.remove("hidden");
            if (bannerText) {
                if (status === "RECONNECTING") {
                    bannerText.textContent = `Disconnected from J.A.R.V.I.S. backend. Reconnecting... (attempt ${_reconnectAttempts})`;
                } else {
                    bannerText.textContent = "Cannot connect to J.A.R.V.I.S. backend on port 8000. Is the server running?";
                }
            }
        }
    }
}

// ── FAILURE VISIBILITY & TURN TIMEOUT ───────────────────
let _turnTimeoutTimer = null;
let _lastSubmittedTurn = null;

function showChatThinking(label = "Thinking...") {
    removeChatThinking();
    const list = document.getElementById("conversation-list");
    if (!list) return;
    const item = document.createElement("div");
    item.className = "chat-bubble assistant chat-thinking-bubble";
    item.id = "chat-thinking-bubble";
    item.innerHTML = `<div class="bubble-role">J.A.R.V.I.S</div><div class="bubble-text"><span class="thinking-spinner"></span> <span class="thinking-label">${escapeHtml(label)}</span></div>`;
    list.appendChild(item);
    list.scrollTop = list.scrollHeight;
}

function removeChatThinking() {
    const el = document.getElementById("chat-thinking-bubble");
    if (el) el.remove();
}

function startTurnTimeout(message, options = {}) {
    clearTurnTimeout();
    _lastSubmittedTurn = { message, options };
    const timeoutSeconds = window.JARVIS_TURN_TIMEOUT_S || 45;
    _turnTimeoutTimer = setTimeout(() => {
        removeChatThinking();
        setChatStreamingState(false);
        setResponseStatus("ERROR");
        if (window.setHudOrbState) window.setHudOrbState("error", "Attention Required");

        let reason = `No reply received within ${timeoutSeconds}s.`;
        if (!ws || ws.readyState !== WebSocket.OPEN) {
            reason = "Backend connection lost during turn execution (WebSocket disconnected).";
        } else if (_authFailedPermanently) {
            reason = "Authorization failed (HTTP 401). Access to backend services was rejected.";
        } else {
            reason = "Model not responding (local Ollama instance may be offline, still loading weights, or hung).";
        }
        addChatErrorBubble("TIMEOUT", reason, message);
        updateResponsePanel(`⚠ ${reason}`);
    }, timeoutSeconds * 1000);
}

function clearTurnTimeout() {
    if (_turnTimeoutTimer) {
        clearTimeout(_turnTimeoutTimer);
        _turnTimeoutTimer = null;
    }
}

function addChatErrorBubble(code, reason, retryText = "") {
    removeChatThinking();
    const list = document.getElementById("conversation-list");
    if (!list) return;
    const bubble = document.createElement("div");
    bubble.className = "chat-bubble assistant chat-bubble-error";
    bubble.dataset.role = "assistant";
    bubble.dataset.ts = Date.now().toString();

    const role = document.createElement("div");
    role.className = "bubble-role";
    role.textContent = "J.A.R.V.I.S";

    const text = document.createElement("div");
    text.className = "bubble-text";
    text.innerHTML = `<span style="color:#ff5555;font-weight:600;">⚠ [${escapeHtml(code)}] ${escapeHtml(reason)}</span>`;

    if (retryText) {
        const retryDiv = document.createElement("div");
        retryDiv.style.marginTop = "8px";
        const retryBtn = document.createElement("button");
        retryBtn.type = "button";
        retryBtn.className = "hud-pill-btn chat-retry-btn";
        retryBtn.textContent = "↺ Retry Message";
        retryBtn.onclick = () => {
            const input = document.getElementById("chat-input");
            if (input) input.value = retryText;
            sendMessage();
        };
        retryDiv.appendChild(retryBtn);
        text.appendChild(retryDiv);
    }

    bubble.appendChild(role);
    bubble.appendChild(text);
    list.appendChild(bubble);
    list.scrollTop = list.scrollHeight;
}

let thinkingTimeoutTimer = null;
function _clearThinkingTimeout() {
    if (thinkingTimeoutTimer) {
        clearTimeout(thinkingTimeoutTimer);
        thinkingTimeoutTimer = null;
    }
}

function _startThinkingTimeout() {
    _clearThinkingTimeout();
    thinkingTimeoutTimer = setTimeout(() => {
        if (voiceActive) {
            console.warn("[JARVIS] Thinking timeout expired (45s) — resetting to LISTENING");
            setVoiceState("LISTENING");
            SceneController.enter("VOICE", { state: "LISTENING" });
            const resp = document.getElementById("response-text");
            if (resp) {
                resp.classList.remove("thinking");
                resp.textContent = UI_STRINGS.listening_try_again;
            }
            setResponseStatus("STANDBY");
        }
    }, 45000);
}

// ── FIX 4: Visual voice state ─────────────────────────
function setVoiceState(state) {
    const label = document.getElementById("voice-label");
    const btn   = document.getElementById("voice-btn");
    const normalized = (state === "ACTIVATE" || state === "IDLE") ? "READY" : state;
    const statusReadout = document.getElementById("voice-status-value");
    if (statusReadout) statusReadout.textContent = normalized === "READY" ? "IDLE" : normalized;
    if (!label || !btn) return;

    label.textContent = normalized === "READY" ? "READY" : normalized;

    btn.classList.remove("active", "speaking", "thinking", "error");
    if (normalized === "LISTENING") {
        _clearThinkingTimeout();
        btn.classList.add("active");
    }
    if (normalized === "HEARING") {
        _clearThinkingTimeout();
        btn.classList.add("active", "hearing");
    }
    if (normalized === "SPEAKING") {
        _clearThinkingTimeout();
        btn.classList.add("speaking");
    }
    if (normalized === "THINKING") {
        btn.classList.add("thinking");
        _startThinkingTimeout();
    }
    if (normalized === "ERROR") {
        _clearThinkingTimeout();
        btn.classList.add("error");
    }
    if (normalized === "READY") {
        _clearThinkingTimeout();
    }

    const voiceChip = document.getElementById("idle-voice-chip");
    if (voiceChip) voiceChip.textContent = normalized;

    if (typeof AnimationSystem !== "undefined") {
        AnimationSystem.setCoreState(normalized);
        if (normalized === "ERROR") AnimationSystem.error();
    }
    if (typeof CinematicSystem !== "undefined") {
        CinematicSystem.onVoiceState(normalized);
    }
    if (window.setHudOrbState) {
        const stateMap = {
            READY: ["idle", "System Ready"],
            LISTENING: ["listening", "Listening..."],
            HEARING: ["listening", "Hearing you..."],
            THINKING: ["thinking", "Thinking..."],
            SPEAKING: ["speaking", "Speaking..."],
            ERROR: ["error", "Speech Not Understood"],
            EXECUTING: ["executing", "Executing..."]
        };
        const pair = stateMap[normalized] || ["idle", "System Ready"];
        window.setHudOrbState(pair[0], pair[1]);
    }
}

// ── STATUS POLLING ─────────────────────────────────────
function startStatusPolling() {
    fetchStatus();
    fetchStats();
    fetchEvents();
    statusInterval = setInterval(fetchStatus, 5000);
    statsInterval  = setInterval(fetchStats,  10000);
    eventsInterval = setInterval(fetchEvents, 8000);
}

async function fetchStatus() {
    try {
        const res  = await hudFetch(`${BACKEND_URL}/status`);
        if (!res.ok) {
            setOfflineStatus();
            return;
        }
        const data = await res.json();
        updateStatusFromData(data);
    } catch (e) {
        setOfflineStatus();
    }
}

function updateStatusFromData(data) {
    setStatusValue("status-backend", data.backend || "offline");
    setStatusValue("status-agent",   data.agent   || "offline");
    setStatusValue("status-livekit", data.livekit || "offline");
    // Reads the real "ollama" field now, not the back-compat "gemini"
    // alias main.py still sends for older clients — see /status's
    // comment for why that alias exists.
    setStatusValue("status-ollama",  data.ollama  || "offline");

    const pid = document.getElementById("status-pid");
    if (pid) pid.textContent = data.agent_pid || "—";

    const dot = document.getElementById("dot-backend");
    const onlineLabel = document.getElementById("header-online-label");
    const isDegraded = data.backend === "online" && (data.ollama === "offline" || data.status === "degraded" || data.overall_status === "degraded");

    if (dot) {
        dot.className = "status-dot " + (
            data.backend !== "online" ? "offline" :
            isDegraded ? "degraded" : "online"
        );
    }
    if (onlineLabel) {
        if (data.backend !== "online") {
            onlineLabel.textContent = "OFFLINE";
            onlineLabel.style.color = "var(--red)";
        } else if (isDegraded) {
            onlineLabel.textContent = "DEGRADED";
            onlineLabel.style.color = "var(--gold, #f59e0b)";
        } else {
            onlineLabel.textContent = "ONLINE";
            onlineLabel.style.color = "";
        }
    }

    // Section 8 / redesign: reflect the real backend/vision state
    // already returned by /status onto the Core Modules list, instead
    // of a static "ONLINE" label for everything. No new data is
    // invented — Conversational/Code/System modules track the same
    // `backend` signal every other status row already uses, and Vision
    // Analyzer tracks the real `vision_available` flag (true only when
    // JARVIS_VISION_MODEL is actually configured).
    const backendUp = data.backend === "online";
    setModuleStatus("mod-conversational", backendUp);
    setModuleStatus("mod-code",           backendUp);
    setModuleStatus("mod-vision",         !!data.vision_available);
    setModuleStatus("mod-architect",      backendUp);
    setModuleStatus("mod-files",          backendUp);
}

function setModuleStatus(id, isOnline) {
    const row = document.getElementById(id);
    if (!row) return;
    const dot   = row.querySelector(".mod-dot");
    const label = row.querySelector(".mod-status-label");
    if (dot)   dot.className = "mod-dot " + (isOnline ? "online" : "offline");
    if (label) label.textContent = isOnline ? "ONLINE" : "OFFLINE";
}

function setStatusValue(id, value) {
    const el = document.getElementById(id);
    if (!el) return;
    const raw = String(value || "").toLowerCase();
    el.textContent = String(value || "").toUpperCase();
    el.className = "info-value " + (
        raw === "online" || raw === "configured" || raw === "connected" ? "online" :
        raw === "offline" || raw === "error" ? "offline" :
        raw.includes("reconnect") || raw === "connecting" || raw === "not configured" ? "warning" : ""
    );
}

function setOfflineStatus() {
    ["status-backend","status-agent","status-livekit","status-ollama"].forEach(id => {
        setStatusValue(id, "offline");
    });
    ["mod-conversational","mod-code","mod-vision","mod-architect","mod-files"].forEach(id => {
        setModuleStatus(id, false);
    });
}

async function fetchStats() {
    try {
        const res  = await hudFetch(`${BACKEND_URL}/stats`);
        if (!res.ok) return;
        const data = await res.json();
        const total    = document.getElementById("stat-total");
        const sessions = document.getElementById("stat-sessions");
        const today    = document.getElementById("stat-today");
        if (total)    total.textContent    = data.total_messages || 0;
        if (sessions) sessions.textContent = data.total_sessions || 0;
        if (today)    today.textContent    = data.messages_today || 0;
    } catch (e) {}
}

async function fetchEvents() {
    try {
        const res  = await hudFetch(`${BACKEND_URL}/events?limit=15`);
        if (!res.ok) return;
        const data = await res.json();
        renderEvents(data.events || []);
    } catch (e) {}
}

function renderEvents(events) {
    const list = document.getElementById("events-list");
    if (!list) return;
    list.innerHTML = "";
    if (!events.length) {
        const empty = document.createElement("div");
        empty.className = "ref-event";
        empty.innerHTML = `<span class="ref-event-time">—</span><span class="ref-event-msg">No events yet</span>`;
        list.appendChild(empty);
        return;
    }
    events.slice().reverse().forEach((ev) => {
        const entry = document.createElement("div");
        entry.className = "ref-event log-entry " + (
            ev.event_type === "error" ? "error" :
            ev.event_type === "agent_start" || ev.event_type === "system_start" ? "success" : "info"
        );
        const d = new Date(ev.timestamp);
        const time = Number.isNaN(d.getTime())
            ? "—"
            : `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
        entry.innerHTML = `<span class="ref-event-time">${time}</span><span class="ref-event-msg"></span>`;
        entry.querySelector(".ref-event-msg").textContent = ev.message || ev.event_type || "Event";
        list.appendChild(entry);
    });
}

// ── CHAT ───────────────────────────────────────────────
let currentChatAbortController = null;

async function sendMessage() {
    const input = document.getElementById("chat-input");
    if (!input) return;
    const message = input.value.trim();
    const file    = selectedFile;

    // Unchanged behavior: nothing to send, do nothing. Now also covers
    // the file-only case (empty text is fine as long as a file is attached).
    if (!message && !file) return;

    input.value = "";
    const floatInput = document.getElementById("hud-floating-input");
    if (floatInput) floatInput.value = "";

    // FIX: render the user's own bubble immediately instead of relying
    // solely on the websocket echo. POST /chat already broadcasts this
    // same message back over the socket with role:"user" (see main.py's
    // chat() handler) — addChatBubble()'s recent-message guard absorbs
    // that duplicate. Doing it here means the Live Conversation panel
    // still shows what was typed even if the socket is momentarily
    // disconnected/reconnecting, which it previously would not.
    // Section 6/10: for an image, pass along the local preview data URL
    // (captured at selection time — see handleFileSelect) so the
    // outgoing bubble shows the actual image immediately, not just a
    // filename, without waiting on the round trip.
    const isImage = file && IMAGE_FILE_EXTENSIONS.includes("." + (file.name.split(".").pop() || "").toLowerCase());
    const localAttachment = file
        ? (isImage
            ? { kind: "image", filename: file.name, data_url_b64: selectedFilePreviewB64, media_type: file.type || "image/png" }
            : { kind: "file", filename: file.name })
        : null;

    addChatBubble(
        "user",
        message || (isImage ? UI_STRINGS.image_prompt_default : UI_STRINGS.file_prompt_default(file.name)),
        new Date().toISOString(),
        null,
        localAttachment
    );

    // Visibility: ensure floating chat is open so the user sees their echoed prompt
    if (window.HUD && window.HUD.openFloatingChat) {
        window.HUD.openFloatingChat();
    } else {
        const floatWin = document.getElementById("hud-floating-chat");
        if (floatWin) floatWin.classList.remove("hidden");
    }

    setResponseStatus("PROCESSING", true);
    setResponseThinking(
        file ? (isImage ? UI_STRINGS.inspecting_image : UI_STRINGS.reading_file)
             : UI_STRINGS.processing
    );
    showChatThinking(file ? "Inspecting attachment..." : "Thinking...");
    startTurnTimeout(message);

    if (file) {
        await sendMessageWithFile(message, file);
        return;
    }

    if (ws && ws.readyState === WebSocket.OPEN) {
        setChatStreamingState(true);
        if (window.setHudOrbState) window.setHudOrbState("thinking", "Thinking...");
        ws.send(JSON.stringify({
            type: "chat_text",
            message: message,
            session_id: sessionId || "",
            user_id: "default_user",
        }));
        return;
    }

    if (currentChatAbortController) {
        currentChatAbortController.abort();
        currentChatAbortController = null;
    }
    if (window.setHudOrbState) window.setHudOrbState("thinking", "Thinking...");
    const controller = new AbortController();
    currentChatAbortController = controller;
    const timeoutId = setTimeout(() => {
        controller.abort();
    }, 65000); // 65s timeout > 60s backend generation deadline

    try {
        const res = await hudFetch(`${BACKEND_URL}/chat`, {
            method:  "POST",
            headers: { "Content-Type": "application/json" },
            body:    JSON.stringify({ message, session_id: sessionId }),
            signal:  controller.signal,
        });

        if (!res.ok) {
            let errorDetail = `Backend returned HTTP ${res.status}`;
            try {
                const errData = await res.json();
                if (errData && (errData.detail || errData.response || errData.error)) {
                    errorDetail = errData.detail || errData.response || errData.error;
                }
            } catch (_) {}
            throw new Error(errorDetail);
        }

        const data = await res.json();
        clearTurnTimeout();
        removeChatThinking();
        updateResponsePanel(data.response);
        // FIX: the assistant's reply was never added to the Live
        // Conversation panel for typed commands — main.py's /chat only
        // ever broadcasts the USER half of the exchange over the
        // websocket (voice replies get there via a separate
        // /voice/transcript call that broadcasts both roles). Adding it
        // here client-side keeps this a frontend-only fix.
        addChatBubble("assistant", data.response, data.timestamp);
        setResponseStatus("STANDBY");
        if (window.setHudOrbState) window.setHudOrbState("done", "Complete");
        if (data.session_id) sessionId = data.session_id;
    } catch (e) {
        clearTurnTimeout();
        removeChatThinking();
        if (window.setHudOrbState) window.setHudOrbState("error", "Attention Required");
        let msg = UI_STRINGS.error_unreachable;
        if (e.name === "AbortError") {
            msg = UI_STRINGS.error_timeout;
        } else if (e.message) {
            msg = e.message;
        }
        updateResponsePanel(msg);
        addChatErrorBubble("REQUEST_FAILED", msg, message);
        setResponseStatus("ERROR");
        addLogEntry(`Chat request failed: ${msg}`, "error");
    } finally {
        clearTimeout(timeoutId);
        removeChatThinking();
        if (currentChatAbortController === controller) {
            currentChatAbortController = null;
        }
        setResponseStatus("STANDBY");
    }
}

function handleKey(event) {
    if (event.key === "Enter") sendMessage();
}

function quickCmd(text) {
    const input = document.getElementById("chat-input");
    if (input) {
        input.value = text;
        sendMessage();
    }
}

// ── FILE UPLOAD ─────────────────────────────────────────
// Frontend-only state for the file currently attached to the command
// input (see index.html's #file-input / .upload-btn / #file-chip).
let selectedFile = null;
// Section 6/10: base64 (no data: prefix) of the selected image, read
// client-side via FileReader at selection time so the command bar and
// the outgoing chat bubble can show a real thumbnail before the
// backend round-trip completes.
let selectedFilePreviewB64 = null;

// main.py's POST /chat/upload now runs uploads through one of two real
// pipelines: images go to the vision model (main.py's
// _handle_image_upload -> ask_ollama_vision), everything else goes
// through code_analysis.py's structural analysis and, if the user
// asked a question, real text extraction fed to the LLM
// (main.py's _handle_file_upload). Each category has its own size cap
// on the backend (code_analysis._MAX_FILE_BYTES /
// _MAX_BINARY_FILE_BYTES) — mirrored here so the UI rejects an
// oversized file before it's even sent.
const CODE_FILE_EXTENSIONS = [
    ".py", ".js", ".ts", ".tsx", ".jsx", ".json", ".txt", ".md",
    ".c", ".cpp", ".h", ".hpp", ".java", ".html", ".css",
    ".yml", ".yaml", ".log",
];
const IMAGE_FILE_EXTENSIONS = [".jpg", ".jpeg", ".png", ".webp"];
// Legacy .doc is deliberately excluded — python-docx (the backend
// reader) only handles modern .docx, and there's no reliable
// pure-Python reader for the old binary format.
const BINARY_FILE_EXTENSIONS = [...IMAGE_FILE_EXTENSIONS, ".pdf", ".docx"];
const ALLOWED_FILE_EXTENSIONS = [...CODE_FILE_EXTENSIONS, ...BINARY_FILE_EXTENSIONS];

const MAX_CODE_FILE_SIZE_BYTES   = 500 * 1024;        // matches code_analysis._MAX_FILE_BYTES
const MAX_BINARY_FILE_SIZE_BYTES = 5 * 1024 * 1024;   // matches code_analysis._MAX_BINARY_FILE_BYTES

function triggerFileSelect() {
    const fileInput = document.getElementById("file-input");
    if (fileInput) fileInput.click();
}

function handleFileSelect(event) {
    const file = event.target.files && event.target.files[0];
    event.target.value = ""; // allow re-selecting the same file later
    if (!file) return;

    const ext = "." + (file.name.split(".").pop() || "").toLowerCase();
    if (!ALLOWED_FILE_EXTENSIONS.includes(ext)) {
        selectedFile = null;
        selectedFilePreviewB64 = null;
        showFileChip(file.name);
        setFileChipState("error", `Unsupported type (${ext})`);
        return;
    }

    const maxSize = BINARY_FILE_EXTENSIONS.includes(ext) ? MAX_BINARY_FILE_SIZE_BYTES : MAX_CODE_FILE_SIZE_BYTES;
    if (file.size > maxSize) {
        selectedFile = null;
        selectedFilePreviewB64 = null;
        showFileChip(file.name);
        setFileChipState("error", `Too large (max ${(maxSize / (1024 * 1024)).toFixed(maxSize < 1024 * 1024 ? 1 : 0)}MB)`);
        return;
    }

    selectedFile = file;
    selectedFilePreviewB64 = null;

    SceneController.enter("FILES", {
        name: file.name,
        status: "QUEUED",
        clearThumb: true,
    });

    if (IMAGE_FILE_EXTENSIONS.includes(ext)) {
        // Section 6: real image preview (not just the filename) in the
        // command bar chip, generated client-side so it's instant.
        const reader = new FileReader();
        reader.onload = () => {
            const dataUrl = reader.result || "";
            const comma = dataUrl.indexOf(",");
            selectedFilePreviewB64 = comma >= 0 ? dataUrl.slice(comma + 1) : null;
            showFileChip(file.name, dataUrl);
            setFileChipState("idle", "");
            SceneController.update("FILES", {
                name: file.name,
                status: "READY",
                preview: dataUrl,
            });
        };
        reader.onerror = () => {
            showFileChip(file.name);
            setFileChipState("idle", "");
        };
        reader.readAsDataURL(file);
    } else {
        showFileChip(file.name);
        setFileChipState("idle", "");
        SceneController.update("FILES", {
            name: file.name,
            status: "READY",
            clearThumb: true,
        });
    }
}

function clearSelectedFile() {
    selectedFile = null;
    selectedFilePreviewB64 = null;
    const chip = document.getElementById("file-chip");
    if (chip) chip.style.display = "none";
    const thumb = document.getElementById("file-chip-thumb");
    if (thumb) { thumb.style.display = "none"; thumb.src = ""; }
    const fileInput = document.getElementById("file-input");
    if (fileInput) fileInput.value = "";
    if (SceneController.current === "FILES") SceneController.dissolveToIdle();
}

function showFileChip(name, previewDataUrl) {
    const chip   = document.getElementById("file-chip");
    const nameEl = document.getElementById("file-chip-name");
    const thumb  = document.getElementById("file-chip-thumb");
    const icon   = document.getElementById("file-chip-icon");
    if (!chip || !nameEl) return;
    chip.style.display = "flex";
    nameEl.textContent = name;
    if (thumb) {
        if (previewDataUrl) {
            thumb.src = previewDataUrl;
            thumb.style.display = "block";
            if (icon) icon.style.display = "none";
        } else {
            thumb.style.display = "none";
            thumb.src = "";
            if (icon) icon.style.display = "inline";
        }
    }
}

function setFileChipState(state, message) {
    const chip     = document.getElementById("file-chip");
    const statusEl = document.getElementById("file-chip-status");
    if (!chip) return;
    chip.className = "file-chip" + (state && state !== "idle" ? ` ${state}` : "");
    if (statusEl) statusEl.textContent = message || "";
}

// Sends multipart/form-data to POST /chat/upload. Images are routed
// server-side to the real vision-model pipeline; every other supported
// type goes through structural analysis + (if the user asked something)
// real text extraction fed to the LLM. See main.py's chat_upload().
async function sendMessageWithFile(message, file) {
    setFileChipState("uploading", "Uploading…");
    if (window.setHudOrbState) window.setHudOrbState("executing", "Analyzing file...");
    if (window.HUD && window.HUD.openFloatingChat) window.HUD.openFloatingChat();

    const formData = new FormData();
    formData.append("message", message || "");
    formData.append("session_id", sessionId || "");
    formData.append("file", file, file.name);

    try {
        const res = await hudFetch(`${BACKEND_URL}/chat/upload`, {
            method: "POST",
            body:   formData,
        });
        if (!res.ok) throw new Error(`Backend returned ${res.status}`);

        const data = await res.json();
        setFileChipState("success", "Received");
        updateResponsePanel(data.response);
        addChatBubble("assistant", data.response, data.timestamp);
        setResponseStatus("STANDBY");
        if (window.setHudOrbState) window.setHudOrbState("done", "Complete");
        if (data.session_id) sessionId = data.session_id;
        setTimeout(clearSelectedFile, 2500);
    } catch (e) {
        if (window.setHudOrbState) window.setHudOrbState("error", "Attention Required");
        setFileChipState("error", "Upload failed");
        updateResponsePanel(UI_STRINGS.file_process_failed(e.message));
        setResponseStatus("ERROR");
        addLogEntry(`File upload failed: ${e.message}`, "error");
    } finally {
        setResponseStatus("STANDBY");
    }
}


// ── RESPONSE PANEL ─────────────────────────────────────
function clearTypewriter() {
    if (typewriterInterval) {
        clearInterval(typewriterInterval);
        typewriterInterval = null;
    }
    const el = document.getElementById("response-text");
    if (el) el.classList.remove("typing-cursor");
}

function updateBackendProgress(data) {
    const progressEl = document.getElementById("response-progress");
    if (!progressEl) return;

    if (data.state === "EXECUTING" && data.detail) {
        progressEl.textContent = data.detail;
        progressEl.style.display = "block";
        SceneController.update("SYSTEM_ACTION", { detail: data.detail });
    } else {
        // Any other state (IDLE, SPEAKING, THINKING with no detail,
        // ERROR) means whatever multi-step work was running is done —
        // hide the line rather than leave a stale "step 3/8" message
        // sitting there after the investigation finished.
        progressEl.style.display = "none";
        progressEl.textContent = "";
    }

    if (data.state === "ERROR" && data.detail) {
        addLogEntry(`Backend error: ${data.detail}`, "error");
    }
}

function updateResponsePanel(text, opts = {}) {
    const el = document.getElementById("response-text");
    if (!el) return;
    const stayInVoice = !!(opts && opts.stayInVoice);
    if (text && !stayInVoice) SceneController.enter("RESPONSE");
    clearTypewriter();
    el.classList.remove("thinking");
    el.classList.remove("markdown-body");
    el.textContent = "";
    el.classList.add("typing-cursor");
    let i = 0;
    typewriterInterval = setInterval(() => {
        if (i < text.length) {
            el.textContent += text[i];
            i++;
            // FIX: response-text scrolls internally instead of growing
            // unbounded, so keep it pinned to the latest line while typing.
            el.scrollTop = el.scrollHeight;
        } else {
            clearTypewriter();
            // Section 5: once the full reply has "typed out", render it
            // as sanitized Markdown (headings, code blocks with
            // highlighting + copy button, tables, etc.) instead of
            // leaving raw Markdown syntax visible.
            el.classList.add("markdown-body");
            el.innerHTML = renderMarkdown(text);
            enhanceCodeBlocks(el);
            // After a response settles, quietly return to idle if no
            // other scene has taken over — but never dissolve away from
            // an active voice session.
            setTimeout(() => {
                if (voiceActive) return;
                if (SceneController.current === "RESPONSE" && SceneController.phase === "settled") {
                    SceneController.dissolveToIdle();
                }
            }, 12000);
        }
    }, 18);
}

function setResponseThinking(text) {
    const el = document.getElementById("response-text");
    if (!el) return;
    el.classList.add("thinking");
    el.classList.remove("typing-cursor");
    el.textContent = text;
    el.scrollTop = el.scrollHeight;
}

function setResponseStatus(status, active = false) {
    const el = document.getElementById("response-status");
    if (!el) return;
    el.textContent = status;
    el.className   = "response-status" + (active ? " active" : "");
}

// ── CONVERSATION ───────────────────────────────────────
// attachment (optional): { filename, kind: "image"|"file", data_url_b64?, media_type? }
// Section 10: images render inline (aspect-ratio preserved, capped
// size, click-to-expand, load/error states) instead of just a filename
// tag; Section 5: assistant text renders as sanitized Markdown.
function addChatBubble(role, content, timestamp, attachmentName, attachment, metadata = null) {
    const list = document.getElementById("conversation-list");
    if (!list) return;

    // Explicitly hide the empty state standby placeholder
    const emptyEl = document.getElementById("conv-empty");
    if (emptyEl) {
        emptyEl.style.display = "none";
    }

    // FIX: the old dedupe compared `content` against EVERY bubble ever
    // added — now scoped to just the immediate previous bubble (same
    // role, same text, added in the last few seconds) so it only
    // catches a genuine websocket echo of something we just rendered.
    const last = list.lastElementChild;
    if (last && last.dataset.role === role) {
        const lastRaw = last.dataset.rawText || "";
        const lastTs = Number(last.dataset.ts || 0);
        if (lastRaw === content && Date.now() - lastTs < 2500) return;
    }

    // Section 21: only auto-scroll if the user was already at (or near)
    // the bottom before this bubble was added — otherwise a manual
    // scroll-up to review earlier messages gets yanked back down.
    const wasNearBottom = (list.scrollHeight - list.scrollTop - list.clientHeight) < 60;

    const bubble = document.createElement("div");
    bubble.className    = `chat-bubble ${role}`;
    bubble.dataset.role  = role;
    bubble.dataset.ts    = Date.now().toString();
    bubble.dataset.rawText = content;

    const roleLabel = document.createElement("div");
    roleLabel.className   = "bubble-role";
    roleLabel.textContent = role === "user" ? "YOU" : "J.A.R.V.I.S";

    const text = document.createElement("div");
    text.className = "bubble-text";
    if (role === "assistant") {
        text.classList.add("markdown-body");
        text.innerHTML = renderMarkdown(content);
        enhanceCodeBlocks(text);
    } else {
        // User text stays plain (no Markdown parsing needed/wanted for
        // what the user typed themselves).
        text.textContent = content;
    }

    // Cloud call indicator if metadata indicates off-laptop model was used
    const meta = (typeof metadata !== "undefined" && metadata) ? metadata : null;
    if (meta && (meta.cloud_call || (meta.timings && (meta.timings.model_used === "gemini" || meta.timings.model_used === "groq")))) {
        const cloudBadge = document.createElement("span");
        cloudBadge.className = "cloud-call-indicator";
        const cloudName = (meta.timings && meta.timings.model_used === "groq") ? "Groq" : "Gemini";
        cloudBadge.textContent = `☁ CLOUD (${cloudName})`;
        cloudBadge.title = "This turn required off-laptop cloud processing";
        roleLabel.appendChild(cloudBadge);
    }
    bubble.appendChild(roleLabel);
    bubble.appendChild(text);

    // Section 10: real inline image rendering for an image attachment.
    if (attachment && attachment.kind === "image") {
        const wrap = document.createElement("div");
        wrap.className = "bubble-image-wrap";

        const img = document.createElement("img");
        img.className = "bubble-image loading";
        img.alt = attachment.filename || "attached image";

        const fallback = document.createElement("div");
        fallback.className = "bubble-image-error";
        fallback.style.display = "none";
        fallback.textContent = `⚠ Couldn't load ${attachment.filename || "image"}`;

        img.addEventListener("load", () => img.classList.remove("loading"));
        img.addEventListener("error", () => {
            wrap.replaceChild(fallback, img);
            fallback.style.display = "block";
        });
        img.addEventListener("click", () => openImageLightbox(img.src, attachment.filename));

        if (attachment.data_url_b64) {
            const mime = attachment.media_type || "image/png";
            img.src = `data:${mime};base64,${attachment.data_url_b64}`;
        } else {
            // No inline bytes available (very large image, or a
            // websocket echo that didn't carry the payload) — show the
            // filename tag instead of a broken <img>.
            fallback.style.display = "block";
            fallback.textContent = `📎 ${attachment.filename || "image"}`;
            wrap.appendChild(fallback);
            bubble.appendChild(wrap);
            list.appendChild(bubble);
            if (wasNearBottom) list.scrollTop = list.scrollHeight;
            return;
        }

        wrap.appendChild(img);
        bubble.appendChild(wrap);
    } else if (attachment && attachment.kind === "file") {
        const tag = document.createElement("div");
        tag.className   = "bubble-attachment";
        tag.textContent = `📎 ${attachment.filename}`;
        bubble.appendChild(tag);
    } else if (attachmentName) {
        const tag = document.createElement("div");
        tag.className   = "bubble-attachment";
        tag.textContent = `📎 ${attachmentName}`;
        bubble.appendChild(tag);
    }

    const time = document.createElement("div");
    time.className   = "bubble-time";
    time.textContent = timestamp
        ? new Date(timestamp).toLocaleTimeString()
        : new Date().toLocaleTimeString();
    bubble.appendChild(time);

    list.appendChild(bubble);

    if (role === "user" || wasNearBottom) {
        list.scrollTop = list.scrollHeight;
        hideNewMessagesIndicator();
    } else if (role === "assistant") {
        showNewMessagesIndicator();
    }
    return bubble;
}

// ── Section 21: "new messages" indicator when scrolled up ─────
function showNewMessagesIndicator() {
    const panel = document.getElementById("conversation-panel");
    if (!panel) return;
    let indicator = document.getElementById("new-messages-indicator");
    if (!indicator) {
        indicator = document.createElement("button");
        indicator.id = "new-messages-indicator";
        indicator.type = "button";
        indicator.className = "new-messages-indicator";
        indicator.textContent = "↓ New message";
        indicator.addEventListener("click", () => {
            const list = document.getElementById("conversation-list");
            if (list) list.scrollTop = list.scrollHeight;
            hideNewMessagesIndicator();
        });
        panel.appendChild(indicator);
    }
    indicator.classList.add("visible");
}
function hideNewMessagesIndicator() {
    const indicator = document.getElementById("new-messages-indicator");
    if (indicator) indicator.classList.remove("visible");
}

// ── PROACTIVE INTELLIGENCE ──────────────────────────────
// Normalizes the three distinct backend broadcast shapes (this
// feature's own "proactive_event", plus the two pre-existing types
// that had nothing rendering them before this change) into one common
// shape so there's a single render path — Section 16's "keep detection
// separate from presentation" applies just as much on this side.
function normalizeProactiveEvent(data) {
    return {
        id: data.event_id, category: data.category, severity: data.severity,
        title: data.title, message: data.message, actions: data.actions || [],
        timestamp: data.timestamp,
    };
}
function normalizeBackgroundTaskEvent(data) {
    const task = data.task || {};
    const sev = data.severity === "ERROR" ? "WARNING" : (data.severity || "INFO");
    return {
        id: `bg:${task.id || task.name}`, category: "DEVELOPMENT", severity: sev,
        title: sev === "INFO" ? "TASK COMPLETE" : "BUILD/TASK FAILURE",
        message: data.message || `Task '${task.name}' finished.`,
        actions: sev === "INFO" ? [] : ["VIEW_DETAILS"],
        timestamp: Date.now() / 1000,
    };
}
function normalizeHealthAlertEvent(data) {
    const attention = data.attention || [];
    return {
        id: `health:${data.project_path}`, category: "PROJECT",
        severity: attention.length ? "WARNING" : "INFO",
        title: "PROJECT HEALTH",
        message: attention.length ? attention.join(" — ") : "Project health looks fine.",
        actions: attention.length ? ["VIEW_DETAILS"] : [],
        timestamp: Date.now() / 1000,
    };
}

// Section 11 — every action maps to a real, already-working chat
// command (system_security_scan / system_storage_analyze / etc. via
// the normal intent pipeline), never a new tool-call surface.
const PROACTIVE_ACTION_COMMANDS = {
    ANALYZE_STORAGE: "Analyze my storage.",
    CLEAN:           "Clean junk files.",
    RUN_SCAN:        "Run a quick security scan.",
};

let _proactiveToastCount = { WARNING: 0, CRITICAL: 0 };

function handleProactiveNotification(event) {
    if (!event || !event.title) return;

    // Section 26 (lightweight local echo — memory.log_event() on the
    // backend is the durable record; this is just the visible log).
    const logType = event.severity === "CRITICAL" ? "error" : (event.severity === "WARNING" ? "warning" : "info");
    addLogEntry(`${event.title}: ${event.message}`, logType);

    // Section 10/23 — becomes part of the existing conversation, so a
    // follow-up like "how much can I safely clean?" has real context
    // to resolve against.
    const icon = event.severity === "INFO" ? "ℹ" : "⚠";
    addChatBubble("assistant", `${icon} ${event.title}\n\n${event.message}`, event.timestamp ? event.timestamp * 1000 : Date.now());

    showProactiveToast(event);
    updateReactorAlertState(event.severity, +1);
}

function showProactiveToast(event) {
    const stack = document.getElementById("proactive-toast-stack");
    if (!stack) return;

    const toast = document.createElement("div");
    toast.className = `proactive-toast severity-${event.severity}`;

    const title = document.createElement("div");
    title.className = "toast-title";
    title.textContent = (event.severity === "CRITICAL" ? "⚠ " : (event.severity === "WARNING" ? "⚠ " : "")) + event.title;

    const message = document.createElement("div");
    message.className = "toast-message";
    message.textContent = event.message;

    const actions = document.createElement("div");
    actions.className = "toast-actions";

    let dismissed = false;
    function dismiss() {
        if (dismissed) return;
        dismissed = true;
        toast.remove();
        if (event.severity === "WARNING" || event.severity === "CRITICAL") {
            updateReactorAlertState(event.severity, -1);
        }
    }

    (event.actions || []).forEach((action) => {
        const command = PROACTIVE_ACTION_COMMANDS[action];
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "toast-btn";
        btn.textContent = action.replace(/_/g, " ");
        btn.addEventListener("click", () => {
            dismiss();
            if (command) {
                quickCmd(command);
            } else {
                // VIEW_DETAILS / INSPECT — no dedicated tool command;
                // ask JARVIS about the event using the conversation
                // context it was just added to.
                quickCmd(`Tell me more about: ${event.title}`);
            }
        });
        actions.appendChild(btn);
    });

    const dismissBtn = document.createElement("button");
    dismissBtn.type = "button";
    dismissBtn.className = "toast-btn dismiss";
    dismissBtn.textContent = "DISMISS";
    dismissBtn.addEventListener("click", dismiss);
    actions.appendChild(dismissBtn);

    toast.appendChild(title);
    toast.appendChild(message);
    toast.appendChild(actions);
    stack.appendChild(toast);

    // Section 2 — don't linger forever. INFO clears itself quickly;
    // WARNING gives more time to notice; CRITICAL stays until the user
    // dismisses it or takes the action.
    if (event.severity === "INFO") {
        setTimeout(dismiss, 8000);
    } else if (event.severity === "WARNING") {
        setTimeout(dismiss, 20000);
    }
}

// Section 22 — subtle reactor alert state while at least one WARNING/
// CRITICAL toast is currently visible; clears back to normal once none
// remain. Counting (not just a boolean) so two overlapping warnings
// don't have the second one's dismissal wrongly clear the first's glow.
function updateReactorAlertState(severity, delta) {
    if (severity !== "WARNING" && severity !== "CRITICAL") return;
    _proactiveToastCount[severity] = Math.max(0, (_proactiveToastCount[severity] || 0) + delta);
    const wrapper = document.querySelector(".hud-wrapper");
    if (!wrapper) return;
    wrapper.classList.toggle("proactive-critical", _proactiveToastCount.CRITICAL > 0);
    wrapper.classList.toggle("proactive-warning", _proactiveToastCount.CRITICAL === 0 && _proactiveToastCount.WARNING > 0);
}

// ── Section 19: minimal ON/OFF control ──────────────────
async function initProactiveToggle() {
    const btn = document.getElementById("proactive-toggle");
    const dot = document.getElementById("proactive-toggle-dot");
    if (!btn) return;

    async function refresh() {
        try {
            const res = await hudFetch(`${BACKEND_URL}/proactive/status`);
            const data = await res.json();
            btn.classList.toggle("on", !!data.enabled);
        } catch (e) {}
    }

    btn.addEventListener("click", async () => {
        const nextEnabled = !btn.classList.contains("on");
        btn.classList.toggle("on", nextEnabled);
        try {
            await hudFetch(`${BACKEND_URL}/proactive/toggle`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ enabled: nextEnabled }),
            });
        } catch (e) {
            refresh(); // revert to actual server state on failure
        }
    });

    refresh();
}

// ── CONFIRM-TIER TOOL REQUESTS ──────────────────────────
// Renders an inline Allow/Deny prompt for any pending tool
// confirmation (see permissions.py's request_confirmation() — this
// fires for every CONFIRM-tier tool call, not just the storage
// cleanup one). POSTs straight to the existing /confirmations/{id}
// endpoint; that endpoint runs the tool itself on approval, so this
// never re-implements any tool logic client-side.
function renderConfirmationRequest(data) {
    const list = document.getElementById("conversation-list");
    if (!list) return;

    const wasNearBottom = (list.scrollHeight - list.scrollTop - list.clientHeight) < 60;

    const bubble = document.createElement("div");
    bubble.className = "chat-bubble assistant confirmation-bubble";
    bubble.dataset.role = "assistant";
    bubble.dataset.ts = Date.now().toString();

    const roleLabel = document.createElement("div");
    roleLabel.className = "bubble-role";
    roleLabel.textContent = "J.A.R.V.I.S";

    const text = document.createElement("div");
    text.className = "bubble-text";
    text.textContent = data.reason || `JARVIS wants to run "${data.tool}".`;

    const actions = document.createElement("div");
    actions.className = "confirmation-actions";

    const allowBtn = document.createElement("button");
    allowBtn.type = "button";
    allowBtn.className = "confirm-btn confirm-allow";
    allowBtn.setAttribute("data-action", "approve");
    allowBtn.setAttribute("aria-label", "Approve");
    allowBtn.textContent = "APPROVE";

    const denyBtn = document.createElement("button");
    denyBtn.type = "button";
    denyBtn.className = "confirm-btn confirm-deny";
    denyBtn.setAttribute("data-action", "reject");
    denyBtn.setAttribute("aria-label", "Reject");
    denyBtn.textContent = "REJECT";

    const statusEl = document.createElement("div");
    statusEl.className = "confirmation-status";

    async function resolve(approved) {
        allowBtn.disabled = true;
        denyBtn.disabled = true;
        (approved ? allowBtn : denyBtn).classList.add("energy-select");
        if (typeof AnimationSystem !== "undefined") {
            AnimationSystem.burst();
            if (!approved) AnimationSystem.error();
            else AnimationSystem.success();
        }
        statusEl.textContent = approved ? "Running..." : "Cancelling...";
        try {
            const res = await hudFetch(`${BACKEND_URL}/confirmations/${data.id}`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ approved }),
            });
            const result = await res.json();
            if (!approved) {
                statusEl.textContent = "Denied.";
                if (SceneController.current === "DECISION") SceneController.dissolveToIdle();
                return;
            }
            const execution = result.execution || {};
            if (execution.status === "ok") {
                statusEl.textContent = "Done.";
            } else if (execution.status) {
                statusEl.textContent = `${execution.status}: ${execution.message || ""}`;
            } else {
                statusEl.textContent = "Done.";
            }
            if (SceneController.current === "DECISION") SceneController.dissolveToIdle();
        } catch (e) {
            statusEl.textContent = `Request failed: ${e.message}`;
            setVoiceState("ERROR");
        }
    }

    allowBtn.addEventListener("click", () => resolve(true));
    denyBtn.addEventListener("click", () => resolve(false));

    actions.appendChild(allowBtn);
    actions.appendChild(denyBtn);

    // Cloud call indicator if metadata indicates off-laptop model was used
    const meta = (data && data.metadata) ? data.metadata : null;
    if (meta && (meta.cloud_call || (meta.timings && meta.timings.model_used === "gemini"))) {
        const cloudBadge = document.createElement("span");
        cloudBadge.className = "cloud-call-indicator";
        cloudBadge.textContent = "☁ CLOUD (Gemini)";
        cloudBadge.title = "This turn required off-laptop cloud fallback";
        roleLabel.appendChild(cloudBadge);
    }
    bubble.appendChild(roleLabel);
    bubble.appendChild(text);
    bubble.appendChild(actions);
    bubble.appendChild(statusEl);

    const time = document.createElement("div");
    time.className = "bubble-time";
    time.textContent = data.timestamp ? new Date(data.timestamp).toLocaleTimeString() : new Date().toLocaleTimeString();
    bubble.appendChild(time);

    list.appendChild(bubble);
    if (wasNearBottom) list.scrollTop = list.scrollHeight;
}

// REMOVED the on-load call to loadConversationHistory() (was in
// DOMContentLoaded above). ROOT CAUSE of "old messages show up on
// restart": this function calls GET /history with NO session_id,
// which is memory.get_all_history() — the most recent messages across
// EVERY stored session, not just the current one. On every fresh page
// load, generateSessionId() had already minted a brand-new empty
// session, and this then immediately filled the right-side Chats panel
// with the tail of whatever session was most recently active — making
// "restart" look like it silently resumed the old conversation.
//
// The right-side Chats panel is defined (both by the original HUD
// spec and the newer Chat History spec) as CURRENT SESSION ONLY. A
// brand-new session has no prior messages by definition, so on load
// there is nothing to fetch — the panel simply starts on its existing
// empty state (ensureConvEmptyState, already called elsewhere).
//
// This function is kept, unused by the init path, only because
// something else may still reference it defensively; it is NOT wired
// into any automatic flow, and must not be reintroduced into
// DOMContentLoaded without also passing session_id, or the exact bug
// this note describes comes back.
async function loadConversationHistory() {
    try {
        const res  = await hudFetch(`${BACKEND_URL}/history?limit=20`);
        const data = await res.json();
        const messages = data.messages || [];
        messages.slice(-10).forEach(msg => {
            const attachment = msg.metadata && msg.metadata.attachment ? msg.metadata.attachment : null;
            addChatBubble(msg.role, msg.content, msg.timestamp, null, attachment);
        });
    } catch (e) {}
}

function ensureConvEmptyState() {
    const list = document.getElementById("conversation-list");
    if (!list) return;
    if (list.querySelector(".chat-bubble")) return;
    const existing = document.getElementById("conv-empty");
    if (existing) {
        existing.style.display = "flex";
        return;
    }
    list.innerHTML = `
        <div class="conv-empty" id="conv-empty">
            <div class="conv-empty-frame">
                <span class="conv-empty-bracket tl"></span>
                <span class="conv-empty-bracket tr"></span>
                <span class="conv-empty-bracket bl"></span>
                <span class="conv-empty-bracket br"></span>
                <div class="conv-empty-scan"></div>
                <div class="conv-empty-title">STREAM STANDBY</div>
                <div class="conv-empty-copy">Dialogue will assemble here as you speak or issue commands.</div>
                <div class="conv-empty-channels">
                    <span>TEXT</span>
                    <span>VOICE</span>
                    <span>SYSTEM</span>
                </div>
            </div>
        </div>`;
}

function clearConversation() {
    const list = document.getElementById("conversation-list");
    if (list) list.innerHTML = "";
    ensureConvEmptyState();
    hudFetch(`${BACKEND_URL}/sessions/clear`, {
        method:  "POST",
        headers: { "Content-Type": "application/json" },
        body:    JSON.stringify({ session_id: sessionId }),
    }).catch(() => {});
    updateResponsePanel(UI_STRINGS.memory_cleared);
    addLogEntry("Conversation cleared.", "info");
    generateSessionId();
}

function addLogEntry(message, type = "info") {
    const list = document.getElementById("events-list");
    if (!list) return;
    const entry = document.createElement("div");
    entry.className   = `log-entry ${type}`;
    entry.textContent = `[${new Date().toLocaleTimeString()}] ${message}`;
    list.insertBefore(entry, list.firstChild);
    while (list.children.length > 30) list.removeChild(list.lastChild);
}

// ── AUDIO LEVEL & dBFS RMS METERING ──────────────────────
function computeDbfsMetrics(samples) {
    let sumSq = 0;
    let peak = 0;
    const len = samples ? samples.length : 0;
    if (len === 0) return { rmsDbfs: -100, peakDbfs: -100, pct: 0, isPeakRed: false };

    for (let i = 0; i < len; i++) {
        const val = samples[i];
        const absVal = Math.abs(val);
        if (absVal > peak) peak = absVal;
        sumSq += val * val;
    }
    const rms = Math.sqrt(sumSq / len);
    const rmsDbfs = rms > 0 ? (20 * Math.log10(rms)) : -100;
    const peakDbfs = peak > 0 ? (20 * Math.log10(peak)) : -100;

    // Linear mapping from -60 dBFS .. 0 dBFS to 0% .. 100%
    const pct = Math.max(0, Math.min(100, Math.round(((rmsDbfs - (-60.0)) / 60.0) * 100)));
    const isPeakRed = peakDbfs > -3.0;

    return { rmsDbfs, peakDbfs, pct, isPeakRed };
}
if (typeof window !== "undefined") {
    window.computeDbfsMetrics = computeDbfsMetrics;
}

// ── LOCAL VOICE ARCHITECTURE (WebSockets + Faster-Whisper + Piper) ──
let localMediaRecorder        = null;
let recordedAudioChunks       = [];
let dropCurrentRecording      = false;
let voiceErrorRetryCount      = 0;
const MAX_VOICE_ERROR_RETRIES = 3;
let isRecordingUtterance      = false;
let localVoiceAudioQueue      = [];
let isPlayingLocalVoiceAudio  = false;
let currentLocalVoiceAudio    = null;
let activeVoiceUtteranceId    = null;
let vadCheckInterval          = null;
let vadEngine                 = null;
let lastTurnWasTruncated      = false;

class JarvisVadEngine {
    constructor(config = {}) {
        this.sampleIntervalMs = config.sampleIntervalMs || 50;
        this.startDelta = config.startDelta !== undefined ? config.startDelta : 8.0;
        this.endDelta = config.endDelta !== undefined ? config.endDelta : 4.0;
        this.hangoverShort = config.hangoverShort !== undefined ? config.hangoverShort : 700;
        this.hangoverLong = config.hangoverLong !== undefined ? config.hangoverLong : 1100;
        this.hangoverDecisive = config.hangoverDecisive !== undefined ? config.hangoverDecisive : 400;
        this.longSpeechThreshold = config.longSpeechThreshold !== undefined ? config.longSpeechThreshold : 4000;
        this.minSpeechMs = config.minSpeechMs !== undefined ? config.minSpeechMs : 250;
        this.maxRecordMs = config.maxRecordMs !== undefined ? config.maxRecordMs : 35000;
        this.historyFrames = config.historyFrames || 40; // ~2s at 50ms interval

        this.idleHistory = [];
        this.ambientFloor = config.initialFloor !== undefined ? config.initialFloor : 10.0;
        this.speechActive = false;
        this.speechCandidateFrames = 0;
        this.speechStartTimestamp = 0;
        this.speechEndTimestamp = 0;
        this.silenceStartTimestamp = 0;
        this.turnStartTime = 0;
        this.state = "idle";
    }

    resetTurn(now = performance.now()) {
        this.turnStartTime = now;
        this.speechActive = false;
        this.speechCandidateFrames = 0;
        this.speechStartTimestamp = 0;
        this.speechEndTimestamp = 0;
        this.silenceStartTimestamp = 0;
        this.state = "idle";
    }

    computeBandEnergy(frequencyData, sampleRate = 48000, fftSize = 256) {
        if (!frequencyData || frequencyData.length === 0) return 0;
        const binWidth = (sampleRate && fftSize) ? (sampleRate / fftSize) : 187.5;
        const minBin = Math.max(0, Math.floor(300 / binWidth));
        const maxBin = Math.min(frequencyData.length - 1, Math.ceil(3400 / binWidth));
        if (minBin > maxBin) return 0;
        let sum = 0;
        let count = 0;
        for (let i = minBin; i <= maxBin; i++) {
            sum += frequencyData[i];
            count++;
        }
        return count > 0 ? (sum / count) : 0;
    }

    updateIdleFloor(bandEnergy) {
        if (this.idleHistory.length >= 5 && bandEnergy > (this.ambientFloor + 10.0)) {
            return this.ambientFloor;
        }
        this.idleHistory.push(bandEnergy);
        if (this.idleHistory.length > this.historyFrames) {
            this.idleHistory.shift();
        }
        const sorted = [...this.idleHistory].sort((a, b) => a - b);
        const mid = Math.floor(sorted.length / 2);
        this.ambientFloor = (sorted.length % 2 === 0)
            ? (sorted[mid - 1] + sorted[mid]) / 2.0
            : sorted[mid];
        return this.ambientFloor;
    }

    processFrame(bandEnergy, now = performance.now()) {
        if (this.turnStartTime > 0 && (now - this.turnStartTime >= this.maxRecordMs)) {
            this.state = "sending";
            return { action: "cap", state: "sending", truncated: true };
        }

        const startThresh = this.ambientFloor + this.startDelta;
        const endThresh = this.ambientFloor + this.endDelta;

        if (!this.speechActive) {
            if (bandEnergy >= startThresh) {
                this.speechCandidateFrames++;
                if (this.speechCandidateFrames >= 2) {
                    this.speechActive = true;
                    this.speechStartTimestamp = now - (this.speechCandidateFrames * this.sampleIntervalMs);
                    this.speechEndTimestamp = now;
                    this.silenceStartTimestamp = 0;
                    this.state = "hearing";
                    return { action: "none", state: "hearing", truncated: false };
                }
            } else {
                this.speechCandidateFrames = 0;
                this.updateIdleFloor(bandEnergy);
                this.state = "idle";
            }
            return { action: "none", state: this.state, truncated: false };
        }

        // In active speech turn: floor is frozen
        if (bandEnergy >= endThresh) {
            this.speechEndTimestamp = now;
            this.silenceStartTimestamp = 0;
            this.state = "hearing";
            return { action: "none", state: "hearing", truncated: false };
        } else {
            if (this.silenceStartTimestamp === 0) {
                this.silenceStartTimestamp = now;
            }
            this.state = "paused";
            const silenceDuration = now - this.silenceStartTimestamp;
            const spokenDuration = Math.max(0, this.speechEndTimestamp - this.speechStartTimestamp);

            let hangover;
            if (spokenDuration >= this.longSpeechThreshold) {
                hangover = this.hangoverLong;
            } else if (bandEnergy <= (this.ambientFloor + 1.0) && spokenDuration >= 800) {
                hangover = this.hangoverDecisive;
            } else {
                hangover = this.hangoverShort;
            }

            if (silenceDuration >= hangover) {
                if (spokenDuration < this.minSpeechMs) {
                    this.speechActive = false;
                    this.speechCandidateFrames = 0;
                    this.state = "idle";
                    return { action: "discard", state: "idle", truncated: false };
                }
                this.speechActive = false;
                this.state = "sending";
                return { action: "endpoint", state: "sending", truncated: false };
            }

            return { action: "none", state: "paused", truncated: false };
        }
    }
}
window.JarvisVadEngine = JarvisVadEngine;

function getVadConfig() {
    return {
        startDelta: parseFloat(localStorage.getItem("jarvis_vad_start_delta") || "8"),
        endDelta: parseFloat(localStorage.getItem("jarvis_vad_end_delta") || "4"),
        hangoverShort: parseInt(localStorage.getItem("jarvis_vad_hangover_short") || "700", 10),
        hangoverLong: parseInt(localStorage.getItem("jarvis_vad_hangover_long") || "1100", 10),
        hangoverDecisive: parseInt(localStorage.getItem("jarvis_vad_hangover_decisive") || "400", 10),
        longSpeechThreshold: parseInt(localStorage.getItem("jarvis_vad_long_speech_threshold") || "4000", 10),
        minSpeechMs: parseInt(localStorage.getItem("jarvis_vad_min_speech_ms") || "250", 10),
        maxRecordMs: parseInt(localStorage.getItem("jarvis_vad_max_record_ms") || "35000", 10),
        sampleIntervalMs: 50,
        historyFrames: 40,
    };
}

function setHudVadState(state) {
    const audioStatus = document.getElementById("audio-status");
    const voiceLabel = document.getElementById("voice-label");
    const voiceStatus = document.getElementById("voice-status-value");
    const btn = document.getElementById("voice-btn");
    const mic = document.getElementById("mic-indicator");

    if (btn) {
        btn.classList.remove("vad-hearing", "vad-paused", "vad-sending", "vad-idle");
        btn.classList.add(`vad-${state}`);
    }
    if (mic) {
        mic.classList.remove("vad-hearing", "vad-paused", "vad-sending", "vad-idle");
        mic.classList.add(`vad-${state}`);
    }

    if (state === "hearing") {
        if (audioStatus) audioStatus.textContent = "HEARING YOU";
        if (voiceLabel) voiceLabel.textContent = "HEARING";
        if (voiceStatus) voiceStatus.textContent = "HEARING YOU";
    } else if (state === "paused") {
        if (audioStatus) audioStatus.textContent = "PAUSED";
        if (voiceLabel) voiceLabel.textContent = "PAUSED";
        if (voiceStatus) voiceStatus.textContent = "PAUSED";
    } else if (state === "sending") {
        if (audioStatus) audioStatus.textContent = "SENDING";
        if (voiceLabel) voiceLabel.textContent = "SENDING";
        if (voiceStatus) voiceStatus.textContent = "SENDING";
    } else {
        if (audioStatus && audioStatus.textContent !== "PROCESSING") audioStatus.textContent = "LISTENING";
        if (voiceLabel && voiceLabel.textContent !== "READY") voiceLabel.textContent = "LISTENING";
        if (voiceStatus && voiceStatus.textContent !== "IDLE") voiceStatus.textContent = "LISTENING";
    }
}

async function toggleVoice() {
    if (voiceActive) {
        if (jarvisSpeaking) {
            // Instant interruption if user clicks while JARVIS is speaking
            stopVoiceAudioPlayback();
            if (ws && ws.readyState === WebSocket.OPEN) {
                ws.send(JSON.stringify({ type: "voice_cancel" }));
            }
            setVoiceState("LISTENING");
            startListeningTurn();
            return;
        }
        await deactivateVoice();
    } else {
        await activateVoice();
    }
}

async function activateVoice() {
    voiceErrorRetryCount = 0;
    const btn   = document.getElementById("voice-btn");
    const mic   = document.getElementById("mic-indicator");

    try {
        if (typeof AnimationSystem !== "undefined") {
            await AnimationSystem.playActivationSequence();
        }
        if (typeof CinematicSystem !== "undefined") {
            CinematicSystem.onVoiceActivate();
        }
        playChime("listenStart");

        // 1. Ensure WebSocket connection is open before starting voice capture
        const wsConnected = await ensureWebSocketConnected(3000);
        if (!wsConnected) {
            throw new Error(`WebSocket connection to workstation backend (${WS_URL}) is offline. Please ensure the backend is running.`);
        }

        // 2. Validate browser microphone API availability (must be a Secure Context: localhost / 127.0.0.1 / HTTPS)
        if (!navigator.mediaDevices || typeof navigator.mediaDevices.getUserMedia !== "function") {
            throw new Error("Microphone API (navigator.mediaDevices.getUserMedia) is not available. Please access J.A.R.V.I.S. via http://127.0.0.1:8000, http://localhost:8000, or HTTPS.");
        }

        // 3. Request local laptop microphone stream
        const stream = await navigator.mediaDevices.getUserMedia({
            audio: {
                echoCancellation: true,
                noiseSuppression: true,
                autoGainControl:  true,
            }
        });
        micStream = stream;

        // 4. Start visualizer and resume AudioContext if suspended by browser autoplay policy
        startAudioVisualiser(stream);
        if (audioContext && audioContext.state === "suspended") {
            try { await audioContext.resume(); } catch (_) {}
        }

        // 5. Initialize local MediaRecorder
        initLocalVoiceRecording(stream);

        voiceActive = true;
        if (btn) btn.classList.add("active");
        if (mic) mic.classList.add("active");

        setVoiceState("LISTENING");
        SceneController.enter("VOICE", { state: "LISTENING" });
        const audioStatus = document.getElementById("audio-status");
        if (audioStatus) audioStatus.textContent = "ACTIVE";
        addLogEntry("Local voice activated (Faster-Whisper STT + Piper TTS). Speak now.", "success");

        const resp = document.getElementById("response-text");
        if (resp) {
            clearTypewriter();
            resp.classList.remove("thinking", "markdown-body", "typing-cursor");
            resp.textContent = UI_STRINGS.listening_speak;
        }

        // 6. Notify backend that voice session is open
        ws.send(JSON.stringify({ type: "voice_start", session_id: sessionId }));

        // 7. Start first listening turn
        startListeningTurn();

    } catch (e) {
        console.error("[JARVIS] Local voice error:", e);
        let errorMsg = e.message || String(e);
        if (e.name === "NotAllowedError" || e.name === "PermissionDeniedError") {
            errorMsg = "Microphone access was denied by your browser. Please grant microphone permission in your browser address bar.";
        } else if (e.name === "NotFoundError" || e.name === "DevicesNotFoundError") {
            errorMsg = "No microphone hardware was detected on your computer. Please connect a microphone or headset.";
        }
        addLogEntry("Voice activation failed: " + errorMsg, "error");
        updateResponsePanel(errorMsg);
        voiceActive = false;
        try { await deactivateVoice(); } catch (_) {}
    }
}

function initLocalVoiceRecording(stream) {
    recordedAudioChunks = [];
    const mimeTypes = [
        "audio/webm;codecs=opus",
        "audio/webm",
        "audio/ogg;codecs=opus",
        "audio/wav",
    ];
    let selectedMime = "";
    for (const m of mimeTypes) {
        if (typeof MediaRecorder !== "undefined" && MediaRecorder.isTypeSupported(m)) {
            selectedMime = m;
            break;
        }
    }

    const options = selectedMime ? { mimeType: selectedMime } : {};
    try {
        localMediaRecorder = new MediaRecorder(stream, options);
    } catch (e) {
        console.warn("[VOICE] MediaRecorder init with options failed, using default:", e);
        localMediaRecorder = new MediaRecorder(stream);
    }

    vadEngine = new JarvisVadEngine(getVadConfig());
    lastTurnWasTruncated = false;

    localMediaRecorder.ondataavailable = (e) => {
        if (e.data && e.data.size > 0) {
            recordedAudioChunks.push(e.data);
        }
    };

    localMediaRecorder.onstop = () => {
        if (dropCurrentRecording) {
            dropCurrentRecording = false;
            recordedAudioChunks = [];
            console.log("[VOICE] Discarded transient recording cleanly dropped; restarting turn with fresh container header.");
            if (voiceActive && !jarvisSpeaking) {
                startListeningTurn();
            }
            return;
        }

        if (recordedAudioChunks.length === 0) return;
        const mimeType = localMediaRecorder.mimeType || "audio/webm";
        const blob = new Blob(recordedAudioChunks, { type: mimeType });
        recordedAudioChunks = [];

        const wasTruncated = !!lastTurnWasTruncated;
        lastTurnWasTruncated = false;

        // Convert recorded audio to base64 and dispatch via WebSocket
        const reader = new FileReader();
        reader.onloadend = () => {
            const resultStr = String(reader.result || "");
            const base64Data = resultStr.includes(",") ? resultStr.split(",")[1] : resultStr;
            if (base64Data && ws && ws.readyState === WebSocket.OPEN) {
                setVoiceState("THINKING");
                setHudVadState("sending");
                SceneController.enter("VOICE", { state: "THINKING" });
                document.getElementById("audio-status").textContent = "PROCESSING";

                let formatHint = "webm";
                if (mimeType.includes("wav")) formatHint = "wav";
                else if (mimeType.includes("ogg")) formatHint = "ogg";
                else if (mimeType.includes("mp4")) formatHint = "mp4";
                ws.send(JSON.stringify({
                    type: "voice_audio",
                    audio: base64Data,
                    format: formatHint,
                    session_id: sessionId,
                    truncated: wasTruncated
                }));
            }
        };
        reader.readAsDataURL(blob);
    };

    // Voice Activity Detection loop using AnalyserNode (50ms frames)
    if (vadCheckInterval) clearInterval(vadCheckInterval);
    let sustainedBargeInFrames = 0;

    vadCheckInterval = setInterval(() => {
        if (!voiceActive || !analyser) return;

        let timeDomainBuf = null;
        if (analyser.getFloatTimeDomainData) {
            timeDomainBuf = new Float32Array(analyser.fftSize);
            analyser.getFloatTimeDomainData(timeDomainBuf);
        } else if (analyser.getByteTimeDomainData) {
            const byteBuf = new Uint8Array(analyser.fftSize);
            analyser.getByteTimeDomainData(byteBuf);
            timeDomainBuf = new Float32Array(byteBuf.length);
            for (let i = 0; i < byteBuf.length; i++) {
                timeDomainBuf[i] = (byteBuf[i] - 128) / 128.0;
            }
        }
        if (timeDomainBuf && window.updateHudMicLevel) {
            const meterMetrics = computeDbfsMetrics(timeDomainBuf);
            window.updateHudMicLevel(meterMetrics.pct / 100.0, meterMetrics.isPeakRed);
        }

        const now = performance.now();

        // Optional Barge-In: active while JARVIS speaks (Default: OFF via localStorage 'jarvis_barge_in')
        // NOTE: Barge-in requires headphones to prevent speaker audio acoustic feedback.
        if (jarvisSpeaking) {
            const bargeInEnabled = (localStorage.getItem("jarvis_barge_in") === "true");
            if (bargeInEnabled) {
                const bargeThreshold = vadEngine ? (vadEngine.ambientFloor + 20) : 30;
                if (avg > bargeThreshold) {
                    sustainedBargeInFrames++;
                    if (sustainedBargeInFrames >= 6) { // ~300ms at 50ms interval
                        console.log("[VOICE] Barge-in detected (sustained speech > 300ms while speaking). Cancelling playback.");
                        stopVoiceAudioPlayback();
                        if (ws && ws.readyState === WebSocket.OPEN) {
                            ws.send(JSON.stringify({ type: "voice_cancel" }));
                        }
                        sustainedBargeInFrames = 0;
                        setVoiceState("LISTENING");
                        startListeningTurn();
                    }
                } else {
                    sustainedBargeInFrames = 0;
                }
            }
            return;
        }

        if (!vadEngine) return;

        const sampleRate = (audioContext && audioContext.sampleRate) ? audioContext.sampleRate : 48000;
        const bandEnergy = vadEngine.computeBandEnergy(buf, sampleRate, analyser.fftSize);

        if (!isRecordingUtterance) {
            // Idle pre-turn calibration
            vadEngine.updateIdleFloor(bandEnergy);
            setHudVadState("idle");
            return;
        }

        const result = vadEngine.processFrame(bandEnergy, now);
        setHudVadState(result.state);

        if (result.action === "discard") {
            console.log("[VOICE] Discarded transient noise (< 250ms speech duration). Stopping recorder to ensure fresh EBML header.");
            dropCurrentRecording = true;
            if (localMediaRecorder && localMediaRecorder.state !== "inactive") {
                try {
                    localMediaRecorder.stop();
                } catch (e) {
                    console.warn("[VOICE] Error stopping recorder on discard:", e);
                    dropCurrentRecording = false;
                    recordedAudioChunks = [];
                    startListeningTurn();
                }
            } else {
                dropCurrentRecording = false;
                recordedAudioChunks = [];
                startListeningTurn();
            }
        } else if (result.action === "endpoint") {
            console.log(`[VOICE] VAD Endpoint triggered: speech=${Math.round(result.speech_duration_ms || 0)}ms.`);
            lastTurnWasTruncated = false;
            stopListeningAndTranscribe();
        } else if (result.action === "cap") {
            console.log("[VOICE] VAD 35s hard cap reached. Forcing send with truncated=true.");
            lastTurnWasTruncated = true;
            stopListeningAndTranscribe();
        }
    }, 50);
}

function startListeningTurn() {
    if (!voiceActive || !localMediaRecorder || jarvisSpeaking) return;
    recordedAudioChunks = [];
    lastTurnWasTruncated = false;
    if (vadEngine) {
        vadEngine.resetTurn(performance.now());
    }
    try {
        if (localMediaRecorder.state === "inactive") {
            localMediaRecorder.start(250);
            isRecordingUtterance = true;
            setVoiceState("LISTENING");
            setHudVadState("idle");
            SceneController.enter("VOICE", { state: "LISTENING" });
            const audioStatus = document.getElementById("audio-status");
            if (audioStatus) audioStatus.textContent = "LISTENING";
        }
    } catch (e) {
        console.warn("[VOICE] startListeningTurn error:", e);
    }
}

function stopListeningAndTranscribe() {
    if (localMediaRecorder && localMediaRecorder.state === "recording") {
        isRecordingUtterance = false;
        try {
            localMediaRecorder.stop();
        } catch (e) {
            console.warn("[VOICE] stop error:", e);
        }
    }
}

function handleIncomingVoiceAudioChunk(data) {
    if (data.utterance_id !== undefined) {
        if (activeVoiceUtteranceId !== null && data.utterance_id < activeVoiceUtteranceId) {
            console.log(`[VOICE] Discarded stale audio chunk (chunk u_id=${data.utterance_id} < active=${activeVoiceUtteranceId})`);
            return;
        }
        if (data.index === 0) {
            activeVoiceUtteranceId = data.utterance_id;
        }
    }
    localVoiceAudioQueue.push(data);
    if (!isPlayingLocalVoiceAudio) {
        playNextVoiceAudioChunk();
    }
}

function playNextVoiceAudioChunk() {
    if (localVoiceAudioQueue.length === 0) {
        isPlayingLocalVoiceAudio = false;
        return;
    }

    isPlayingLocalVoiceAudio = true;
    jarvisSpeaking = true;
    setVoiceState("SPEAKING");
    SceneController.enter("VOICE", { state: "SPEAKING" });
    document.getElementById("audio-status").textContent = "SPEAKING";

    const chunk = localVoiceAudioQueue.shift();
    if (activeVoiceUtteranceId !== null && chunk && chunk.utterance_id !== undefined && chunk.utterance_id < activeVoiceUtteranceId) {
        console.log(`[VOICE] Dropping stale queued chunk: u_id=${chunk.utterance_id} < active=${activeVoiceUtteranceId}`);
        playNextVoiceAudioChunk();
        return;
    }
    if (chunk.index === 0) {
        playChime("speakStart");
    }

    // Update response panel smoothly sentence-by-sentence
    if (chunk.text) {
        const resp = document.getElementById("response-text");
        if (resp) {
            resp.classList.remove("thinking");
            if (chunk.index === 0) {
                resp.textContent = chunk.text;
            } else {
                resp.textContent += " " + chunk.text;
            }
        }
    }

    try {
        const mime = chunk.mime_type || "audio/wav";
        const audio = new Audio(`data:${mime};base64,` + chunk.audio);
        currentLocalVoiceAudio = audio;

        let ttsRhythmTimer = setInterval(() => {
            if (!currentLocalVoiceAudio || currentLocalVoiceAudio.ended || currentLocalVoiceAudio.paused) {
                clearInterval(ttsRhythmTimer);
                if (window.updateHudTtsLevel) window.updateHudTtsLevel(0.0);
                return;
            }
            const t = performance.now() / 1000;
            const amp = 0.35 + 0.65 * Math.abs(Math.sin(t * 15.0) * Math.cos(t * 9.0));
            if (window.updateHudTtsLevel) window.updateHudTtsLevel(amp);
        }, 40);

        audio.onended = () => {
            clearInterval(ttsRhythmTimer);
            if (window.updateHudTtsLevel) window.updateHudTtsLevel(0.0);
            currentLocalVoiceAudio = null;
            isPlayingLocalVoiceAudio = false;

            if (localVoiceAudioQueue.length > 0) {
                // Next chunk is ready in the queue — play immediately
                playNextVoiceAudioChunk();
            } else if (chunk.is_final) {
                // Entire sentence sequence finished
                jarvisSpeaking = false;
                playChime("speakEnd");
                if (voiceActive) {
                    setVoiceState("LISTENING");
                    SceneController.enter("VOICE", { state: "LISTENING" });
                    document.getElementById("audio-status").textContent = "LISTENING";
                    startListeningTurn();
                } else {
                    setVoiceState("READY");
                    document.getElementById("audio-status").textContent = "IDLE";
                }
            } else {
                // Still streaming subsequent sentences from backend LLM/TTS
                // Keep jarvisSpeaking = true to prevent acoustic self-interruption
            }
        };

        audio.onerror = (err) => {
            console.error("[VOICE] Audio playback error:", err);
            currentLocalVoiceAudio = null;
            playNextVoiceAudioChunk();
        };

        audio.play().catch((err) => {
            console.warn("[VOICE] Autoplay prevented, click anywhere to enable audio playback:", err);
            currentLocalVoiceAudio = null;
            playNextVoiceAudioChunk();
        });

    } catch (e) {
        console.error("[VOICE] Could not instantiate audio playback:", e);
        isPlayingLocalVoiceAudio = false;
        jarvisSpeaking = false;
    }
}

function stopVoiceAudioPlayback() {
    activeVoiceUtteranceId = (activeVoiceUtteranceId !== null ? activeVoiceUtteranceId + 1 : 1);
    localVoiceAudioQueue = [];
    if (currentLocalVoiceAudio) {
        try {
            currentLocalVoiceAudio.pause();
            currentLocalVoiceAudio = null;
        } catch (_) {}
    }
    isPlayingLocalVoiceAudio = false;
    jarvisSpeaking = false;
}

async function deactivateVoice() {
    const btn = document.getElementById("voice-btn");
    const mic = document.getElementById("mic-indicator");

    if (voiceActive) playChime("disconnect");

    stopVoiceAudioPlayback();

    if (vadCheckInterval) {
        clearInterval(vadCheckInterval);
        vadCheckInterval = null;
    }

    if (localMediaRecorder && localMediaRecorder.state !== "inactive") {
        try { localMediaRecorder.stop(); } catch (_) {}
    }
    localMediaRecorder = null;
    recordedAudioChunks = [];
    isRecordingUtterance = false;

    if (micStream) {
        try {
            micStream.getTracks().forEach(t => t.stop());
        } catch (_) {}
        micStream = null;
    }

    if (audioContext) {
        try { await audioContext.close(); } catch (_) {}
        audioContext = null;
        analyser = null;
    }

    if (ws && ws.readyState === WebSocket.OPEN) {
        try {
            ws.send(JSON.stringify({ type: "voice_stop" }));
        } catch (_) {}
    }

    voiceActive = false;
    jarvisSpeaking = false;
    voiceSessionReadyResolver = null;
    vadEngine = null;

    if (btn) btn.classList.remove("active", "speaking", "thinking", "error");
    if (mic) mic.classList.remove("active");
    setHudVadState("idle");
    setVoiceState("READY");
    if (SceneController.current === "VOICE") SceneController.dissolveToIdle();

    document.getElementById("audio-status").textContent = "IDLE";
    addLogEntry("Local voice assistant deactivated.", "info");
}

// ── AUDIO VISUALISER ───────────────────────────────────
function startAudioVisualiser(stream) {
    if (audioContext) {
        try { audioContext.close(); } catch (e) {}
    }
    audioContext = new (window.AudioContext || window.webkitAudioContext)();
    analyser     = audioContext.createAnalyser();
    analyser.fftSize = 256;
    const source = audioContext.createMediaStreamSource(stream);
    source.connect(analyser);
    drawWaveform();
}

function initWaveform() {
    drawWaveform();
    drawRadialWaveform();
}

// Radial/circular waveform drawn directly into the HUD's SVG, centered
// on the voice button — reuses the same `analyser` audio data as the
// flat waveform card, just plotted as spikes around a ring instead of
// left-to-right. This is what gives the arc-reactor "system is alive"
// feel rather than a flat oscilloscope line.
function drawRadialWaveform() {
    const poly = document.getElementById("radial-waveform");
    if (!poly) return;

    const CX = 200, CY = 200;      // matches the SVG viewBox center (400x400)
    const BASE_R = 90;
    const MAX_SPIKE = 22;
    const POINTS = 48;
    let lastIdle = 0;
    let idlePts = "";

    function frame(now) {
        requestAnimationFrame(frame);
        poly.classList.toggle("jarvis-speaking", jarvisSpeaking);

        if (analyser && voiceActive) {
            const bufLen = analyser.frequencyBinCount;
            const data = new Uint8Array(bufLen);
            analyser.getByteTimeDomainData(data);
            const pts = [];
            for (let i = 0; i < POINTS; i++) {
                const dataIdx = Math.floor((i / POINTS) * bufLen);
                const v = (data[dataIdx] - 128) / 128.0;
                const r = BASE_R + v * MAX_SPIKE;
                const angle = (i / POINTS) * Math.PI * 2;
                pts.push(`${(CX + r * Math.cos(angle)).toFixed(1)},${(CY + r * Math.sin(angle)).toFixed(1)}`);
            }
            poly.setAttribute("points", pts.join(" "));
            return;
        }

        // Idle: update infrequently — static soft circle
        if (now - lastIdle < 200) return;
        lastIdle = now;
        const t = now / 1000;
        const breathe = Math.sin(t * 0.6) * 1.5;
        const pts = [];
        for (let i = 0; i < POINTS; i++) {
            const angle = (i / POINTS) * Math.PI * 2;
            const r = BASE_R * 0.5 + breathe;
            pts.push(`${(CX + r * Math.cos(angle)).toFixed(1)},${(CY + r * Math.sin(angle)).toFixed(1)}`);
        }
        idlePts = pts.join(" ");
        poly.setAttribute("points", idlePts);
    }
    requestAnimationFrame(frame);
}

function drawWaveform() {
    const canvas = document.getElementById("waveform-canvas");
    if (!canvas) return;
    const ctx = canvas.getContext("2d", { alpha: true });
    let lastIdleDraw = 0;

    function size() {
        const w = Math.max(1, Math.floor(canvas.clientWidth || 240));
        if (canvas.width !== w) canvas.width = w;
    }

    function drawIdleLine() {
        size();
        const W = canvas.width;
        const H = canvas.height;
        ctx.clearRect(0, 0, W, H);
        ctx.beginPath();
        ctx.strokeStyle = "rgba(212, 160, 23, 0.28)";
        ctx.lineWidth = 1.25;
        ctx.shadowBlur = 0;
        const midY = H / 2;
        ctx.moveTo(0, midY);
        ctx.lineTo(W, midY);
        ctx.stroke();
    }

    function draw() {
        waveformAnimId = requestAnimationFrame(draw);
        if (!(analyser && voiceActive)) {
            const now = performance.now();
            if (now - lastIdleDraw > 400) {
                drawIdleLine();
                lastIdleDraw = now;
            }
            return;
        }
        size();
        const W = canvas.width;
        const H = canvas.height;
        ctx.clearRect(0, 0, W, H);
        const bufLen = analyser.frequencyBinCount;
        const data = new Uint8Array(bufLen);
        analyser.getByteTimeDomainData(data);
        // downsample for smoother/cheaper draw
        const step = Math.max(1, Math.floor(bufLen / Math.min(W, 180)));
        ctx.beginPath();
        ctx.strokeStyle = jarvisSpeaking
            ? "rgba(111, 164, 125, 0.9)"
            : "rgba(255, 176, 0, 0.9)";
        ctx.lineWidth = 1.5;
        ctx.shadowBlur = 0;
        let x = 0;
        const sliceW = (W * step) / bufLen;
        for (let i = 0; i < bufLen; i += step) {
            const v = data[i] / 128.0;
            const y = (v * H) / 2;
            if (i === 0) ctx.moveTo(x, y);
            else ctx.lineTo(x, y);
            x += sliceW;
        }
        ctx.stroke();
    }
    drawIdleLine();
    draw();
}

// ── RING TICKS ─────────────────────────────────────────
function buildRingTicks() {
    buildTicks("tick-outer", 60, 0.5,   4, 8);
    buildTicks("tick-mid",   36, 0.408, 3, 6);
}

function buildTicks(containerId, count, radiusFactor, shortLen, longLen) {
    const container = document.getElementById(containerId);
    if (!container) return;
    for (let i = 0; i < count; i++) {
        const angle  = (i / count) * 360;
        const isLong = i % 5 === 0;
        const len    = isLong ? longLen : shortLen;
        const tick   = document.createElement("div");
        tick.className = "ring-tick";
        // Viewport fix: radius is expressed as calc(var(--reactor) *
        // factor) instead of a fixed px number, so these ticks stay
        // locked to the ring's actual (possibly shrunk) edge on short
        // viewports instead of drifting outside it — --reactor is set
        // on the .hud-wrapper ancestor and CSS custom properties
        // inherit into this inline style's var() reference normally.
        tick.style.cssText = `
            height: ${len}px;
            transform: rotate(${angle}deg) translate(-50%, calc(var(--reactor) * -${radiusFactor}));
            opacity: ${isLong ? 0.7 : 0.3};
        `;
        container.appendChild(tick);
    }
}

// ── PARTICLE FIELD ─────────────────────────────────────
function initParticles() {
    const canvas = document.getElementById("particle-canvas");
    if (!canvas) return;
    const ctx = canvas.getContext("2d", { alpha: true });
    const reduced = typeof matchMedia !== "undefined" && matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (reduced) {
        canvas.style.display = "none";
        return;
    }

    function resize() {
        const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
        canvas.width = Math.floor(window.innerWidth * dpr);
        canvas.height = Math.floor(window.innerHeight * dpr);
        canvas.style.width = window.innerWidth + "px";
        canvas.style.height = window.innerHeight + "px";
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }
    resize();
    let resizeTimer = 0;
    window.addEventListener("resize", () => {
        clearTimeout(resizeTimer);
        resizeTimer = setTimeout(resize, 120);
    });

    const isNarrow = window.innerWidth < 1100;
    const PARTICLE_COUNT = isNarrow ? 16 : 24;
    const particles = [];
    let burstSparks = [];
    let coreCache = { x: window.innerWidth / 2, y: window.innerHeight / 2 };
    let coreTick = 0;
    let lastFrame = 0;

    for (let i = 0; i < PARTICLE_COUNT; i++) {
        particles.push({
            x: Math.random() * window.innerWidth,
            y: Math.random() * window.innerHeight,
            vx: (Math.random() - 0.5) * 0.18,
            vy: (Math.random() - 0.5) * 0.18,
            radius: Math.random() * 1.1 + 0.25,
            opacity: Math.random() * 0.28 + 0.06,
            attract: Math.random() > 0.6,
        });
    }

    window.__jarvisParticleBurst = function (cx, cy, color) {
        const n = isNarrow ? 12 : 18;
        for (let i = 0; i < n; i++) {
            const ang = (Math.PI * 2 * i) / n + Math.random() * 0.2;
            const sp = 1.1 + Math.random() * 2;
            burstSparks.push({
                x: cx, y: cy,
                vx: Math.cos(ang) * sp,
                vy: Math.sin(ang) * sp,
                life: 1,
                radius: 1 + Math.random(),
                color: color || "255,176,0",
            });
        }
    };

    function refreshCore() {
        const el = document.getElementById("hud-wrapper") || document.getElementById("voice-btn");
        if (!el) return;
        const r = el.getBoundingClientRect();
        coreCache = { x: r.left + r.width / 2, y: r.top + r.height / 2 };
    }

    function drawParticles(now) {
        requestAnimationFrame(drawParticles);
        const mode = (typeof AnimationSystem !== "undefined" && AnimationSystem.particleMode) || "idle";
        const active = mode !== "idle";
        // Idle: ~20fps. Active: full rate.
        const minDelta = active ? 16 : 48;
        if (now - lastFrame < minDelta) return;
        lastFrame = now;

        const w = window.innerWidth;
        const h = window.innerHeight;
        ctx.clearRect(0, 0, w, h);

        if (++coreTick % 30 === 0) refreshCore();

        const linkAlpha = active ? 0.08 : 0;
        const speed = mode === "thinking" ? 1.5 : mode === "voice" ? 1.25 : mode === "speaking" ? 1.35 : 1;
        let rgb = "255,176,0";
        if (mode === "error") rgb = "200,60,60";

        // Skip expensive link graph when idle
        if (active && linkAlpha > 0) {
            const maxD = mode === "thinking" ? 110 : 90;
            for (let i = 0; i < particles.length; i++) {
                for (let j = i + 1; j < particles.length; j++) {
                    const dx = particles[i].x - particles[j].x;
                    const dy = particles[i].y - particles[j].y;
                    const dist = Math.sqrt(dx * dx + dy * dy);
                    if (dist < maxD) {
                        ctx.beginPath();
                        ctx.strokeStyle = `rgba(${rgb}, ${linkAlpha * (1 - dist / maxD)})`;
                        ctx.lineWidth = 0.5;
                        ctx.moveTo(particles[i].x, particles[i].y);
                        ctx.lineTo(particles[j].x, particles[j].y);
                        ctx.stroke();
                    }
                }
            }
        }

        ctx.shadowBlur = 0;
        particles.forEach((p) => {
            if ((mode === "voice" || mode === "thinking") && p.attract) {
                p.vx += (coreCache.x - p.x) * 0.00003;
                p.vy += (coreCache.y - p.y) * 0.00003;
            }
            ctx.beginPath();
            ctx.arc(p.x, p.y, p.radius, 0, Math.PI * 2);
            ctx.fillStyle = `rgba(${rgb}, ${p.opacity * (active ? 1.3 : 0.85)})`;
            ctx.fill();
            p.x += p.vx * speed;
            p.y += p.vy * speed;
            p.vx *= 0.996;
            p.vy *= 0.996;
            if (p.x < 0) p.x = w;
            if (p.x > w) p.x = 0;
            if (p.y < 0) p.y = h;
            if (p.y > h) p.y = 0;
        });

        if (burstSparks.length) {
            burstSparks = burstSparks.filter((s) => s.life > 0.02);
            burstSparks.forEach((s) => {
                ctx.beginPath();
                ctx.arc(s.x, s.y, s.radius * s.life, 0, Math.PI * 2);
                ctx.fillStyle = `rgba(${s.color}, ${s.life})`;
                ctx.fill();
                s.x += s.vx;
                s.y += s.vy;
                s.life *= 0.93;
            });
        }
    }
    refreshCore();
    requestAnimationFrame(drawParticles);
}

// ── AGENT CONTROLS ─────────────────────────────────────
async function restartAgent() {
    addLogEntry("Restarting agent...", "info");
    updateResponsePanel(UI_STRINGS.agent_restarting);
    try {
        const res  = await hudFetch(`${BACKEND_URL}/agent/restart`, { method: "POST" });
        const data = await res.json();
        addLogEntry(`Agent restarted. PID: ${data.pid}`, "success");
        updateResponsePanel(data.message || UI_STRINGS.agent_restarted);
    } catch (e) {
        addLogEntry("Agent restart failed.", "error");
    }
}

async function stopAgent() {
    addLogEntry("Stopping agent...", "info");
    try {
        const res  = await hudFetch(`${BACKEND_URL}/agent/stop`, { method: "POST" });
        const data = await res.json();
        addLogEntry("Agent stopped.", "info");
        updateResponsePanel(data.message || UI_STRINGS.agent_stopped);
    } catch (e) {
        addLogEntry("Agent stop failed.", "error");
    }
}

async function startAgent() {
    addLogEntry("Starting agent...", "info");
    try {
        const res  = await hudFetch(`${BACKEND_URL}/agent/start`, { method: "POST" });
        const data = await res.json();
        if (data.status === "already_running") {
            addLogEntry(`Agent already running. PID: ${data.pid}`, "info");
        } else {
            addLogEntry(`Agent started. PID: ${data.pid}`, "success");
            updateResponsePanel(data.message || UI_STRINGS.agent_started);
        }
    } catch (e) {
        addLogEntry("Agent start failed.", "error");
    }
}
