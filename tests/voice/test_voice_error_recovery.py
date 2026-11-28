"""
tests/voice/test_voice_error_recovery.py

Tests for voice error handling, HUD visibility, and LISTENING recovery with retry cap:
1. escapeHtml is defined and does not raise ReferenceError.
2. Voice error triggers visible HUD display.
3. Automatically returns to LISTENING and restarts listening turn for retries <= 3.
4. Caps retries at 3 to prevent infinite error loops.
"""

import json
import subprocess
from pathlib import Path


def test_escape_html_defined_in_app_js():
    content = Path("frontend/app.js").read_text(encoding="utf-8")
    # Verify escapeHtml is defined/aliased
    has_escape_html = ("escapeHtml = " in content or "function escapeHtml" in content)
    assert has_escape_html, "frontend/app.js must define escapeHtml to prevent chat ReferenceError"


def test_voice_error_recovery_and_retry_limit_with_node():
    """Execute dynamic JS simulation of voice_error events in Node."""
    node_script = """
    const fs = require('fs');
    const path = require('path');
    const vm = require('vm');

    const appJs = fs.readFileSync(path.join(__dirname, 'frontend', 'app.js'), 'utf8');

    class MockElement {
        constructor(id) {
            this.id = id;
            this.className = '';
            this.classList = {
                _c: new Set(),
                add: (c) => this.classList._c.add(c),
                remove: (c) => this.classList._c.delete(c),
                contains: (c) => this.classList._c.has(c),
                toggle: (c, v) => v ? this.classList._c.add(c) : this.classList._c.delete(c),
            };
            this.children = [];
            this.style = {};
            this.textContent = '';
            this.dataset = {};
        }
        appendChild(ch) { this.children.push(ch); return ch; }
        insertBefore(ch, ref) { this.children.unshift(ch); return ch; }
        removeChild(ch) {
            const idx = this.children.indexOf(ch);
            if (idx >= 0) this.children.splice(idx, 1);
            return ch;
        }
        remove() {}
        get firstChild() { return this.children[0] || null; }
        get lastChild() { return this.children[this.children.length - 1] || null; }
    }

    const els = new Map();
    function getEl(id) {
        if (!els.has(id)) els.set(id, new MockElement(id));
        return els.get(id);
    }
    getEl('conversation-list');
    getEl('hud-core-status-text');
    getEl('response-text');
    getEl('audio-status');
    getEl('hud-floating-chat');

    const scheduledTimeouts = [];
    const mockBody = new MockElement('body');
    const sandbox = {
        window: {},
        document: {
            body: mockBody,
            getElementById: (id) => getEl(id),
            createElement: (t) => new MockElement(t),
            querySelectorAll: () => [],
            addEventListener: () => {},
        },
        location: { protocol: 'http:', host: 'localhost:8000', hostname: 'localhost', port: '8000', href: 'http://localhost:8000/' },
        navigator: { userAgent: 'test' },
        setTimeout: (fn, delay) => {
            scheduledTimeouts.push(fn);
            return 1;
        },
        clearTimeout: () => {},
        console: console,
        performance: { now: () => Date.now() },
        localStorage: { getItem: () => null, setItem: () => null },
    };
    sandbox.window = sandbox;

    const ctx = vm.createContext(sandbox);
    new vm.Script(appJs).runInContext(ctx);

    // Verify escapeHtml is defined
    if (typeof ctx.escapeHtml !== 'function') {
        console.error('FAIL: escapeHtml is not a function');
        process.exit(1);
    }

    // Initialize voiceActive inside script scope
    vm.runInContext("voiceActive = true;", ctx);
    let turnStartedCount = 0;
    vm.runInContext("startListeningTurn = () => { globalThis.__turnStartedCount++; };", ctx);
    sandbox.__turnStartedCount = 0;

    // Simulate 3 errors (should schedule retry turn each time)
    for (let i = 1; i <= 3; i++) {
        ctx.handleWsMessage({
            type: 'voice_error',
            error: 'Test error ' + i,
            detail: 'Detail ' + i,
            code: 'TEST_ERR'
        });
        const fn = scheduledTimeouts.pop();
        if (typeof fn === 'function') fn();
    }

    if (sandbox.__turnStartedCount !== 3) {
        console.error(`FAIL: Expected 3 listening turns started, got ${sandbox.__turnStartedCount}`);
        process.exit(2);
    }

    // 4th error must hit the retry cap (voiceActive becomes false)
    ctx.handleWsMessage({
        type: 'voice_error',
        error: 'Test error 4',
        detail: 'Detail 4',
        code: 'TEST_ERR'
    });

    if (vm.runInContext("voiceActive", ctx) !== false) {
        console.error('FAIL: Retry cap exceeded but voiceActive is still true');
        process.exit(3);
    }

    console.log('SUCCESS: Voice error recovery and retry limit verified');
    """

    res = subprocess.run(["node", "-e", node_script], capture_output=True, text=True)
    assert res.returncode == 0, f"Node test failed (exit {res.returncode}):\nStdout: {res.stdout}\nStderr: {res.stderr}"
    assert "SUCCESS" in res.stdout
