/**
 * J.A.R.V.I.S. HUD UI Controller
 * Manages Navigation Rails, Sidebars, Floating Chat Window, System Vitals, and State Mappings.
 */

(function () {
    "use strict";

    const HUD = {
        activeLeftPanel: "history",
        activeRightPanel: "quick",
        floatingChat: {
            el: null,
            isOpen: false,
            isMinimized: false,
            isMaximized: false,
            x: 0,
            y: 0,
            w: 480,
            h: 560
        },
        sessionsCache: [],
        vitalsInterval: null,
        activeTab: "all",

        init() {
            // Apply body class
            document.body.classList.add("hud-active");

            // Init Lucide Icons
            if (typeof lucide !== "undefined") {
                lucide.createIcons();
            }

            // Init Particle Orb
            if (typeof OrbEngine !== "undefined") {
                OrbEngine.init("orb-stage-wrapper");
            }

            // Init Rails and Panels
            this.initNavRails();
            this.initFloatingChat();
            this.initSystemVitals();
            this.initChatHistory();
            this.initQuickActions();
            this.initAiTools();
            this.initDeepSearch();
            this.initShortcuts();
            this.initClock();
            this.initTasks();
            this.initNotifications();
            this.initBuildLabel();
            this.hookAppLifecycle();

            // Set initial panel states
            this.setLeftPanel("history");
            this.setRightPanel("quick");

            // Click outside to collapse sidebars
            document.addEventListener("pointerdown", (e) => {
                const leftWrap = document.getElementById("hud-left-wrapper");
                const rightWrap = document.getElementById("hud-right-wrapper");
                const leftRail = document.getElementById("hud-left-rail");
                const rightRail = document.getElementById("hud-right-rail");
                const floating = document.getElementById("hud-floating-chat");

                if (leftWrap && !leftWrap.contains(e.target) && !leftRail?.contains(e.target) && !floating?.contains(e.target)) {
                    const panel = document.getElementById("hud-left-slide-panel");
                    if (panel && !panel.classList.contains("collapsed")) {
                        this.setLeftPanel(null);
                    }
                }

                if (rightWrap && !rightWrap.contains(e.target) && !rightRail?.contains(e.target) && !floating?.contains(e.target)) {
                    const panel = document.getElementById("hud-right-slide-panel");
                    if (panel && !panel.classList.contains("collapsed")) {
                        this.setRightPanel(null);
                    }
                }
            });
        },

        // ── NAVIGATION RAILS ─────────────────────────────────────────
        initNavRails() {
            // Left Rail Buttons
            const leftButtons = document.querySelectorAll("#hud-left-rail .hud-rail-btn");
            leftButtons.forEach((btn) => {
                btn.addEventListener("click", (e) => {
                    e.stopPropagation();
                    const target = btn.getAttribute("data-panel");
                    if (target === "new-chat") {
                        this.startNewChat();
                        return;
                    }
                    if (this.activeLeftPanel === target) {
                        this.setLeftPanel(null); // toggle close
                    } else {
                        this.setLeftPanel(target);
                    }
                });
            });

            // Right Rail Buttons
            const rightButtons = document.querySelectorAll("#hud-right-rail .hud-rail-btn");
            rightButtons.forEach((btn) => {
                btn.addEventListener("click", (e) => {
                    e.stopPropagation();
                    const target = btn.getAttribute("data-panel");
                    if (this.activeRightPanel === target) {
                        this.setRightPanel(null); // toggle close
                    } else {
                        this.setRightPanel(target);
                    }
                });
            });
        },

        setLeftPanel(panelName) {
            this.activeLeftPanel = panelName;
            const panel = document.getElementById("hud-left-slide-panel");
            const buttons = document.querySelectorAll("#hud-left-rail .hud-rail-btn");

            buttons.forEach((b) => {
                b.classList.toggle("active", b.getAttribute("data-panel") === panelName);
            });

            if (!panel) return;

            if (!panelName) {
                panel.classList.add("collapsed");
            } else {
                panel.classList.remove("collapsed");
                this.renderLeftPanelView(panelName);
            }
        },

        setRightPanel(panelName) {
            this.activeRightPanel = panelName;
            const panel = document.getElementById("hud-right-slide-panel");
            const buttons = document.querySelectorAll("#hud-right-rail .hud-rail-btn");

            buttons.forEach((b) => {
                b.classList.toggle("active", b.getAttribute("data-panel") === panelName);
            });

            if (!panel) return;

            if (!panelName) {
                panel.classList.add("collapsed");
            } else {
                panel.classList.remove("collapsed");
                this.renderRightPanelView(panelName);
            }
        },

        renderLeftPanelView(panelName) {
            const historyView = document.getElementById("hud-left-view-history");
            const vitalsView = document.getElementById("hud-left-view-vitals");
            const searchView = document.getElementById("hud-left-view-search");
            const settingsView = document.getElementById("hud-left-view-settings");
            const filesView = document.getElementById("hud-left-view-files");

            if (historyView) {
                historyView.hidden = panelName !== "history";
                historyView.style.display = panelName === "history" ? "flex" : "none";
            }
            if (vitalsView) {
                vitalsView.hidden = panelName !== "vitals";
                vitalsView.style.display = panelName === "vitals" ? "flex" : "none";
            }
            if (searchView) {
                searchView.hidden = panelName !== "search";
                searchView.style.display = panelName === "search" ? "flex" : "none";
            }
            if (filesView) {
                filesView.hidden = panelName !== "files";
                filesView.style.display = panelName === "files" ? "flex" : "none";
            }
            if (settingsView) {
                settingsView.hidden = panelName !== "settings";
                settingsView.style.display = panelName === "settings" ? "flex" : "none";
            }

            if (panelName === "history") {
                this.fetchChatHistory();
            } else if (panelName === "vitals") {
                this.fetchVitals();
            } else if (panelName === "search") {
                const sInput = document.getElementById("hud-deep-search-input");
                if (sInput) sInput.focus();
            }
        },

        renderRightPanelView(panelName) {
            const quickView = document.getElementById("hud-right-view-quick");
            const toolsView = document.getElementById("hud-right-view-tools");
            const tasksView = document.getElementById("hud-right-view-tasks");
            const notifsView = document.getElementById("hud-right-view-notifs");

            if (quickView) {
                quickView.hidden = panelName !== "quick";
                quickView.style.display = panelName === "quick" ? "flex" : "none";
            }
            if (toolsView) {
                toolsView.hidden = panelName !== "tools";
                toolsView.style.display = panelName === "tools" ? "flex" : "none";
            }
            if (tasksView) {
                tasksView.hidden = panelName !== "tasks";
                tasksView.style.display = panelName === "tasks" ? "flex" : "none";
                if (panelName === "tasks") this.loadTasks();
            }
            if (notifsView) {
                notifsView.hidden = panelName !== "notifs";
                notifsView.style.display = panelName === "notifs" ? "flex" : "none";
                if (panelName === "notifs") this.loadNotifications();
            }
        },

        // ── FLOATING CHAT WINDOW ─────────────────────────────────────
        initFloatingChat() {
            const win = document.getElementById("hud-floating-chat");
            if (!win) return;
            this.floatingChat.el = win;

            // Restore position & dimensions from localStorage
            try {
                const saved = JSON.parse(localStorage.getItem("jarvis_chat_pos") || "{}");
                if (saved.w && saved.h) {
                    this.floatingChat.w = Math.max(340, Math.min(saved.w, window.innerWidth - 40));
                    this.floatingChat.h = Math.max(280, Math.min(saved.h, window.innerHeight - 40));
                }
                if (saved.x !== undefined && saved.y !== undefined) {
                    this.floatingChat.x = Math.max(10, Math.min(saved.x, window.innerWidth - this.floatingChat.w - 10));
                    this.floatingChat.y = Math.max(60, Math.min(saved.y, window.innerHeight - this.floatingChat.h - 10));
                } else {
                    // Default centered right
                    this.floatingChat.x = Math.max(10, window.innerWidth - this.floatingChat.w - 80);
                    this.floatingChat.y = 80;
                }
            } catch (_) {
                this.floatingChat.x = 200;
                this.floatingChat.y = 80;
            }

            this.applyFloatingChatPos();

            // Dragging via Title Bar
            const head = document.getElementById("hud-chat-drag-head");
            let isDragging = false;
            let startX = 0, startY = 0;
            let initialX = 0, initialY = 0;

            if (head) {
                head.addEventListener("mousedown", (e) => {
                    if (e.target.closest(".hud-chat-window-controls")) return;
                    isDragging = true;
                    startX = e.clientX;
                    startY = e.clientY;
                    initialX = this.floatingChat.x;
                    initialY = this.floatingChat.y;
                    document.body.style.userSelect = "none";
                });

                window.addEventListener("mousemove", (e) => {
                    if (!isDragging) return;
                    const dx = e.clientX - startX;
                    const dy = e.clientY - startY;

                    this.floatingChat.x = Math.max(0, Math.min(initialX + dx, window.innerWidth - this.floatingChat.w));
                    this.floatingChat.y = Math.max(0, Math.min(initialY + dy, window.innerHeight - 60));
                    this.applyFloatingChatPos();
                });

                window.addEventListener("mouseup", () => {
                    if (isDragging) {
                        isDragging = false;
                        document.body.style.userSelect = "";
                        this.saveFloatingChatPos();
                    }
                });
            }

            // Resizing via Resize Grip
            const grip = document.getElementById("hud-chat-resize-grip");
            let isResizing = false;
            let resizeStartX = 0, resizeStartY = 0;
            let initW = 0, initH = 0;

            if (grip) {
                grip.addEventListener("mousedown", (e) => {
                    e.stopPropagation();
                    isResizing = true;
                    resizeStartX = e.clientX;
                    resizeStartY = e.clientY;
                    initW = this.floatingChat.w;
                    initH = this.floatingChat.h;
                    document.body.style.userSelect = "none";
                });

                window.addEventListener("mousemove", (e) => {
                    if (!isResizing) return;
                    const dw = e.clientX - resizeStartX;
                    const dh = e.clientY - resizeStartY;
                    this.floatingChat.w = Math.max(340, Math.min(initW + dw, window.innerWidth - this.floatingChat.x - 10));
                    this.floatingChat.h = Math.max(260, Math.min(initH + dh, window.innerHeight - this.floatingChat.y - 10));
                    this.applyFloatingChatPos();
                });

                window.addEventListener("mouseup", () => {
                    if (isResizing) {
                        isResizing = false;
                        document.body.style.userSelect = "";
                        this.saveFloatingChatPos();
                    }
                });
            }

            // Window Controls: Minimize, Maximize, Close
            const btnClose = document.getElementById("hud-chat-btn-close");
            const btnMin = document.getElementById("hud-chat-btn-min");
            const btnMax = document.getElementById("hud-chat-btn-max");

            if (btnClose) {
                btnClose.addEventListener("click", () => this.closeFloatingChat());
            }

            if (btnMin) {
                btnMin.addEventListener("click", () => {
                    this.floatingChat.isMinimized = !this.floatingChat.isMinimized;
                    win.classList.toggle("minimized", this.floatingChat.isMinimized);
                });
            }

            if (btnMax) {
                btnMax.addEventListener("click", () => {
                    this.floatingChat.isMaximized = !this.floatingChat.isMaximized;
                    if (this.floatingChat.isMaximized) {
                        win.style.top = "64px";
                        win.style.left = "64px";
                        win.style.width = "calc(100vw - 128px)";
                        win.style.height = "calc(100vh - 84px)";
                    } else {
                        this.applyFloatingChatPos();
                    }
                });
            }
        },

        applyFloatingChatPos() {
            const win = this.floatingChat.el;
            if (!win || this.floatingChat.isMaximized) return;
            win.style.left = `${this.floatingChat.x}px`;
            win.style.top = `${this.floatingChat.y}px`;
            win.style.width = `${this.floatingChat.w}px`;
            win.style.height = `${this.floatingChat.h}px`;
        },

        saveFloatingChatPos() {
            try {
                localStorage.setItem("jarvis_chat_pos", JSON.stringify({
                    x: this.floatingChat.x,
                    y: this.floatingChat.y,
                    w: this.floatingChat.w,
                    h: this.floatingChat.h
                }));
            } catch (_) {}
        },

        openFloatingChat() {
            const win = this.floatingChat.el;
            if (!win) return;
            win.classList.remove("hidden");
            this.floatingChat.isOpen = true;
            win.style.zIndex = "1000";

            // If minimized, restore
            if (this.floatingChat.isMinimized) {
                this.floatingChat.isMinimized = false;
                win.classList.remove("minimized");
            }

            // Focus floating input
            const input = document.getElementById("hud-floating-input") || document.getElementById("chat-input");
            if (input) setTimeout(() => input.focus(), 80);

            // Scroll conversation to bottom
            const conv = document.getElementById("conversation-list");
            if (conv) conv.scrollTop = conv.scrollHeight;
        },

        closeFloatingChat() {
            const win = this.floatingChat.el;
            if (!win) return;
            win.classList.add("hidden");
            this.floatingChat.isOpen = false;
        },

        toggleFloatingChat() {
            const win = this.floatingChat.el;
            if (!win) return;
            if (win.classList.contains("hidden")) {
                this.openFloatingChat();
            } else {
                this.closeFloatingChat();
            }
        },

        // ── SHORTCUT BUTTONS (Below Central Orb) ───────────────────────
        initShortcuts() {
            // 1. Chat shortcut: opens floating draggable chat window
            const btnChat = document.getElementById("hud-shortcut-chat");
            if (btnChat) {
                btnChat.addEventListener("click", () => this.toggleFloatingChat());
            }

            // 2. Vision shortcut: opens image file selector / vision analyzer
            const btnVision = document.getElementById("hud-shortcut-vision");
            if (btnVision) {
                btnVision.addEventListener("click", () => {
                    const fileInput = document.getElementById("file-input");
                    if (fileInput) {
                        fileInput.accept = "image/png,image/jpeg,image/webp";
                        fileInput.click();
                    }
                });
            }

            // 3. Microphone central button: activates voice pipeline
            const btnMic = document.getElementById("hud-mic-main-btn");
            if (btnMic) {
                btnMic.addEventListener("click", () => {
                    if (typeof toggleVoice === "function") {
                        toggleVoice();
                    }
                });
            }

            // 4. Files shortcut: opens file manager / left files panel
            const btnFiles = document.getElementById("hud-shortcut-files");
            if (btnFiles) {
                btnFiles.addEventListener("click", () => {
                    this.setLeftPanel("files");
                });
            }

            // 5. Code shortcut: opens Developer Assistant
            const btnCode = document.getElementById("hud-shortcut-code");
            if (btnCode) {
                btnCode.addEventListener("click", () => {
                    this.activateDeveloperMode();
                });
            }
        },

        activateDeveloperMode() {
            this.openFloatingChat();
            const input = document.getElementById("chat-input");
            if (input) {
                input.value = "Jarvis, enter developer mode.";
                if (typeof sendMessage === "function") {
                    sendMessage();
                }
            }
        },

        // ── AI TOOLS (Right Sidebar) ──────────────────────────────────
        initAiTools() {
            document.querySelectorAll("[data-hud-tool]").forEach((btn) => {
                btn.addEventListener("click", () => {
                    const tool = btn.getAttribute("data-hud-tool");
                    if (tool === "web-search") {
                        this.sendQuickPrompt("Search the web and provide the latest information on...");
                    } else if (tool === "file-analyzer") {
                        this.setLeftPanel("files");
                    } else if (tool === "vision") {
                        const fileInput = document.getElementById("file-input");
                        if (fileInput) {
                            fileInput.accept = "image/png,image/jpeg,image/webp";
                            fileInput.click();
                        }
                    } else if (tool === "dev-assistant") {
                        this.activateDeveloperMode();
                    } else if (tool === "system-control") {
                        this.setLeftPanel("vitals");
                    } else if (tool === "research-mode") {
                        this.sendQuickPrompt("Activate deep research mode and provide comprehensive analysis.");
                    }
                });
            });
        },

        // ── CONVERSATION SEARCH (Left Sidebar) ────────────────────────
        initDeepSearch() {
            const sInput = document.getElementById("hud-deep-search-input");
            const resultsContainer = document.getElementById("hud-search-results-list");
            if (!sInput || !resultsContainer) return;

            sInput.addEventListener("input", (e) => {
                const query = (e.target.value || "").trim().toLowerCase();
                if (!query) {
                    resultsContainer.innerHTML = `<div style="font-size:11px;color:var(--hud-text-dim);padding:8px 0;">Type to search across conversation history.</div>`;
                    return;
                }

                const matches = (this.sessionsCache || []).filter((s) => {
                    const title = (s.title || s.summary || s.first_message || "").toLowerCase();
                    return title.includes(query);
                });

                if (matches.length === 0) {
                    resultsContainer.innerHTML = `<div style="font-size:11px;color:var(--hud-text-mute);padding:8px 0;">No matching conversations found.</div>`;
                    return;
                }

                resultsContainer.innerHTML = matches.map((s) => `
                    <div class="hud-chat-card" data-sid="${s.session_id}" style="cursor:pointer;padding:8px 10px;background:var(--hud-surface-card);border-radius:8px;margin-bottom:6px;">
                        <div style="font-size:12px;font-weight:500;color:var(--hud-text);">${this.escapeHtml(s.title || s.summary || "Conversation")}</div>
                        <div style="font-size:10px;color:var(--hud-text-dim);margin-top:2px;">${this.formatTime(s.last_activity || s.created_at)}</div>
                    </div>
                `).join("");

                resultsContainer.querySelectorAll(".hud-chat-card").forEach((card) => {
                    card.addEventListener("click", () => {
                        const sid = card.getAttribute("data-sid");
                        if (sid) {
                            this.loadConversationSession(sid);
                            this.openFloatingChat();
                        }
                    });
                });
            });
        },

        // ── REAL SYSTEM VITALS POLLING ────────────────────────────────
        initSystemVitals() {
            this.fetchVitals();
            if (this.vitalsInterval) clearInterval(this.vitalsInterval);
            this.vitalsInterval = setInterval(() => this.fetchVitals(), 5000);
            if (typeof document !== "undefined" && !this._visibilityHandlerBound) {
                document.addEventListener("visibilitychange", () => {
                    if (!document.hidden) {
                        this.fetchVitals();
                    }
                });
                this._visibilityHandlerBound = true;
            }
        },

        async fetchVitals() {
            if (typeof document !== "undefined" && document.hidden) {
                return;
            }
            try {
                const fetchFn = window.hudFetch || fetch;
                const res = await fetchFn(`${BACKEND_URL}/api/workstation/metrics`);
                if (res && (res.status === 401 || res.status === 403)) {
                    this.showNotAuthorized();
                    return;
                }
                if (!res || !res.ok) return;
                const data = await res.json();
                if (data.status === "ok" && data.metrics) {
                    this.updateVitalsDisplay(data.metrics);
                }
            } catch (e) {
                // Ignore background polling errors
            }
        },

        showNotAuthorized() {
            const elCpu = document.getElementById("vitals-cpu-val");
            const elRam = document.getElementById("vitals-ram-val");
            const elGpu = document.getElementById("vitals-gpu-val");
            if (elCpu) elCpu.textContent = "AUTH ERR";
            if (elRam) elRam.textContent = "AUTH ERR";
            if (elGpu) elGpu.textContent = "AUTH ERR";
            const elStorageText = document.getElementById("vitals-storage-text");
            if (elStorageText) elStorageText.textContent = "Not Authorized";
        },

        updateVitalsDisplay(m) {
            const cpuVal = Math.round(m.cpu_percent || 0);
            const ramVal = Math.round(m.ram_percent || 0);
            const gpuVal = Math.round(m.gpu_percent || 0);

            // Update Text
            const elCpu = document.getElementById("vitals-cpu-val");
            const elRam = document.getElementById("vitals-ram-val");
            const elGpu = document.getElementById("vitals-gpu-val");
            if (elCpu) elCpu.textContent = `${cpuVal}%`;
            if (elRam) elRam.textContent = `${ramVal}%`;
            if (elGpu) elGpu.textContent = `${gpuVal}%`;

            // Update SVG Circular Progress Rings
            // Perimeter for r=24 is 2 * PI * 24 ≈ 150.8
            const perimeter = 150.8;
            this.setGaugeProgress("vitals-cpu-ring", cpuVal, perimeter);
            this.setGaugeProgress("vitals-ram-ring", ramVal, perimeter);
            this.setGaugeProgress("vitals-gpu-ring", gpuVal, perimeter);

            // Storage
            const elStorageText = document.getElementById("vitals-storage-text");
            const elStorageBar = document.getElementById("vitals-storage-bar");
            if (elStorageText) {
                elStorageText.textContent = `${Math.round(m.disk_used_gb || 0)} GB / ${Math.round(m.disk_total_gb || 0)} GB`;
            }
            if (elStorageBar) {
                elStorageBar.style.width = `${Math.min(100, Math.round(m.disk_percent || 0))}%`;
            }

            // Network
            const elNetUp = document.getElementById("vitals-net-up");
            const elNetDown = document.getElementById("vitals-net-down");
            if (elNetUp) elNetUp.textContent = `${Number(m.net_upload_mbps || 0).toFixed(1)} Mbps`;
            if (elNetDown) elNetDown.textContent = `${Number(m.net_download_mbps || 0).toFixed(1)} Mbps`;

            // GPU name and hardware details
            const elGpuName = document.getElementById("vitals-gpu-name");
            if (elGpuName && m.gpu_name) {
                elGpuName.textContent = m.gpu_name;
            }
            const elRamDetail = document.getElementById("vitals-ram-detail");
            if (elRamDetail && m.ram_used_gb !== undefined && m.ram_total_gb !== undefined) {
                elRamDetail.textContent = `RAM: ${m.ram_used_gb} GB / ${m.ram_total_gb} GB`;
            }
        },

        setGaugeProgress(elementId, percent, perimeter) {
            const el = document.getElementById(elementId);
            if (!el) return;
            const offset = perimeter - (perimeter * Math.min(100, Math.max(0, percent))) / 100;
            el.style.strokeDasharray = `${perimeter}`;
            el.style.strokeDashoffset = `${offset}`;
        },

        // ── CHAT HISTORY & TABS ──────────────────────────────────────
        initChatHistory() {
            // Tab Buttons
            const tabs = document.querySelectorAll(".hud-filter-tabs .hud-tab-btn");
            tabs.forEach((tab) => {
                tab.addEventListener("click", () => {
                    tabs.forEach((t) => t.classList.remove("active"));
                    tab.classList.add("active");
                    this.activeTab = tab.getAttribute("data-tab") || "all";
                    this.renderChatHistoryList();
                });
            });

            // Search input filter
            const sInput = document.getElementById("hud-history-search");
            if (sInput) {
                sInput.addEventListener("input", () => {
                    this.renderChatHistoryList(sInput.value.trim().toLowerCase());
                });
            }

            // New chat plus button
            const btnPlus = document.getElementById("hud-new-chat-plus");
            if (btnPlus) {
                btnPlus.addEventListener("click", () => this.startNewChat());
            }

            this.fetchChatHistory();
        },

        async fetchChatHistory() {
            const listEl = document.getElementById("hud-chat-history-list");
            if (!listEl) return;

            try {
                const fetchFn = window.hudFetch || fetch;
                const res = await fetchFn(`${BACKEND_URL}/sessions/previous?exclude_session_id=${encodeURIComponent(sessionId || "")}&limit=60`);
                if (!res.ok) return;
                const data = await res.json();
                this.sessionsCache = data.sessions || [];
                this.renderChatHistoryList();
            } catch (_) {
                if (this.sessionsCache.length === 0) {
                    listEl.innerHTML = `<div style="padding:16px;font-size:11px;color:var(--hud-text-dim);text-align:center;">No previous chats yet.</div>`;
                }
            }
        },

        renderChatHistoryList(filterQuery = "") {
            const listEl = document.getElementById("hud-chat-history-list");
            if (!listEl) return;

            let items = this.sessionsCache || [];

            // Apply tab filter
            const now = Date.now();
            const oneDay = 24 * 60 * 60 * 1000;
            const oneWeek = 7 * oneDay;

            if (this.activeTab === "today") {
                items = items.filter((s) => {
                    const ts = s.updated_at ? new Date(s.updated_at).getTime() : 0;
                    return now - ts < oneDay;
                });
            } else if (this.activeTab === "week") {
                items = items.filter((s) => {
                    const ts = s.updated_at ? new Date(s.updated_at).getTime() : 0;
                    return now - ts < oneWeek;
                });
            } else if (this.activeTab === "older") {
                items = items.filter((s) => {
                    const ts = s.updated_at ? new Date(s.updated_at).getTime() : 0;
                    return now - ts >= oneWeek;
                });
            }

            // Apply search query
            if (filterQuery) {
                items = items.filter((s) => {
                    const title = (s.title || s.name || s.session_id || "").toLowerCase();
                    const snippet = (s.last_message || s.snippet || "").toLowerCase();
                    return title.includes(filterQuery) || snippet.includes(filterQuery);
                });
            }

            if (items.length === 0) {
                listEl.innerHTML = `<div style="padding:20px;font-size:11px;color:var(--hud-text-dim);text-align:center;">No conversations found.</div>`;
                return;
            }

            listEl.innerHTML = "";
            items.forEach((s) => {
                const card = document.createElement("div");
                card.className = `hud-chat-card ${s.session_id === sessionId ? "active" : ""}`;
                const timeStr = s.updated_at ? this.formatTime(s.updated_at) : "";
                const title = s.title || s.name || "Conversation " + s.session_id.slice(0, 6);
                const snippet = s.last_message || s.snippet || (window.UI_STRINGS ? window.UI_STRINGS.awaiting_command : "Ready.");

                card.innerHTML = `
                    <div class="hud-chat-card-icon">
                        <i data-lucide="message-square"></i>
                    </div>
                    <div class="hud-chat-card-content">
                        <div class="hud-chat-card-top">
                            <span class="hud-chat-card-title">${this.escapeHtml(title)}</span>
                            <span class="hud-chat-card-time">${timeStr}</span>
                        </div>
                        <div class="hud-chat-card-snippet">${this.escapeHtml(snippet)}</div>
                    </div>
                `;

                card.addEventListener("click", () => {
                    this.loadConversationSession(s.session_id);
                });

                listEl.appendChild(card);
            });

            if (typeof lucide !== "undefined") {
                lucide.createIcons();
            }
        },

        formatTime(dateStr) {
            try {
                const d = new Date(dateStr);
                let h = d.getHours();
                const m = String(d.getMinutes()).padStart(2, "0");
                const ampm = h >= 12 ? "PM" : "AM";
                h = h % 12 || 12;
                return `${h}:${m} ${ampm}`;
            } catch (_) {
                return "";
            }
        },

        escapeHtml(text) {
            return String(text || "")
                .replace(/&/g, "&amp;")
                .replace(/</g, "&lt;")
                .replace(/>/g, "&gt;")
                .replace(/"/g, "&quot;");
        },

        startNewChat() {
            if (typeof clearConversation === "function") {
                clearConversation();
            }
            this.openFloatingChat();
        },

        loadConversationSession(sid) {
            sessionId = sid;
            const display = document.getElementById("session-id-display");
            if (display) display.textContent = sid.slice(0, 8);

            // Fetch session conversation
            const fetchFn = window.hudFetch || fetch;
            fetchFn(`${BACKEND_URL}/history?session_id=${encodeURIComponent(sid)}`)
                .then((r) => r.json())
                .then((data) => {
                    const list = document.getElementById("conversation-list");
                    if (list) {
                        list.innerHTML = "";
                        const msgs = data.messages || [];
                        if (msgs.length === 0) {
                            if (typeof ensureConvEmptyState === "function") ensureConvEmptyState();
                        } else {
                            msgs.forEach((msg) => {
                                if (typeof addChatBubble === "function") {
                                    addChatBubble(msg.role, msg.content, msg.timestamp);
                                }
                            });
                        }
                    }
                    this.openFloatingChat();
                    this.renderChatHistoryList();
                })
                .catch((e) => console.error("Error loading session:", e));
        },

        // ── QUICK ACTIONS & TOOLS ────────────────────────────────────
        initQuickActions() {
            const prompts = {
                explain: "Explain the current topic in detail with clear examples.",
                summarize: "Summarize the key points concisely.",
                research: "Conduct deep research on this subject and provide insights.",
                plan: "Create a detailed step-by-step action plan.",
                code: "Write clean, modular, production-ready code for...",
                file: "Analyze the uploaded file and summarize findings."
            };

            document.querySelectorAll("[data-quick-action]").forEach((btn) => {
                btn.addEventListener("click", () => {
                    const key = btn.getAttribute("data-quick-action");
                    if (prompts[key]) {
                        this.sendQuickPrompt(prompts[key]);
                    }
                });
            });

            // Clear all notifications
            const clearNotifs = document.getElementById("hud-clear-notifs");
            if (clearNotifs) {
                clearNotifs.addEventListener("click", () => {
                    const list = document.getElementById("hud-notifs-list");
                    if (list) list.innerHTML = `<div style="padding:10px;font-size:11px;color:var(--hud-text-dim);text-align:center;">No active alerts.</div>`;
                });
            }
        },

        sendQuickPrompt(text) {
            const mainInput = document.getElementById("chat-input");
            if (mainInput) {
                mainInput.value = text;
                mainInput.focus();
            }
            this.openFloatingChat();
        },

        // ── TOP BAR CLOCK & DATE ─────────────────────────────────────
        initClock() {
            const elClock = document.getElementById("hud-clock-text");
            const update = () => {
                if (!elClock) return;
                const now = new Date();
                const days = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
                const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

                const day = days[now.getDay()];
                const date = now.getDate();
                const month = months[now.getMonth()];
                let h = now.getHours();
                const m = String(now.getMinutes()).padStart(2, "0");
                const ampm = h >= 12 ? "PM" : "AM";
                h = h % 12 || 12;

                elClock.textContent = `${day}, ${date} ${month} | ${h}:${m} ${ampm}`;
            };
            update();
            setInterval(update, 1000);
        },

        // ── LIFECYCLE & ORB STATE HOOKS ──────────────────────────────
        hookAppLifecycle() {
            // Hook Voice & Orb States
            const statusLabel = document.getElementById("hud-core-status-text");
            const statusIcon = document.getElementById("hud-core-status-icon");
            const micBtn = document.getElementById("hud-mic-main-btn");

            window.setHudOrbState = (stateName, labelText) => {
                if (typeof OrbEngine !== "undefined") {
                    OrbEngine.setState(stateName);
                }

                if (statusLabel) {
                    statusLabel.textContent = labelText || this.capitalize(stateName);
                }

                if (micBtn) {
                    micBtn.classList.toggle("active", stateName === "listening");
                }
            };

            window.showHudCloudTurnIndicator = (providerName) => {
                const badge = document.getElementById("hud-cloud-turn-badge");
                if (badge) {
                    badge.textContent = `☁ ${providerName || "Cloud"}`;
                    badge.style.display = "inline-flex";
                    clearTimeout(window._cloudBadgeTimer);
                    window._cloudBadgeTimer = setTimeout(() => {
                        badge.style.display = "none";
                    }, 5000);
                }
            };

            // Hook mic audio level
            // Analyser node connection is hooked inside app.js VAD loop
            window.updateHudMicLevel = (level, isPeakRed = false) => {
                if (typeof OrbEngine !== "undefined") {
                    OrbEngine.setMicLevel(level);
                }
                const meterFill = document.getElementById("hud-mic-meter-fill");
                if (meterFill) {
                    const pct = Math.min(100, Math.max(0, Math.round(level * 100)));
                    meterFill.style.width = pct + "%";
                    if (isPeakRed) {
                        meterFill.style.background = "#ff5555";
                    } else if (pct > 75) {
                        meterFill.style.background = "#ffaa00";
                    } else {
                        meterFill.style.background = "#00d4ff";
                    }
                }
            };

            window.updateHudTtsLevel = (level) => {
                if (typeof OrbEngine !== "undefined") {
                    OrbEngine.setTtsLevel(level);
                }
            };
        },

        // ── REAL TASKS DASHBOARD SYNC (P2 Phase 3) ───────────────────
        initTasks() {
            const addBtn = document.getElementById("hud-add-task-btn");
            if (addBtn) {
                addBtn.addEventListener("click", () => {
                    const title = prompt("Enter task title:");
                    if (title && title.trim()) {
                        this.createTask(title.trim());
                    }
                });
            }
            this.loadTasks();
        },

        async loadTasks() {
            const listEl = document.getElementById("hud-tasks-list");
            if (!listEl) return;
            try {
                const fetchFn = window.hudFetch || fetch;
                const res = await fetchFn(`${BACKEND_URL}/tasks`);
                if (!res.ok) throw new Error(`HTTP ${res.status}`);
                const data = await res.json();
                const tasks = data.tasks || [];
                if (tasks.length === 0) {
                    listEl.innerHTML = `<div style="padding:16px;text-align:center;color:var(--hud-text-dim);font-size:11px;">No active tasks. Say "Add task: ..." or click + above.</div>`;
                    return;
                }
                listEl.innerHTML = tasks.map(t => {
                    const isDone = t.status === "completed";
                    const iconName = isDone ? "check-circle" : (t.status === "in_progress" ? "loader" : "clock");
                    const iconColor = isDone ? "var(--hud-green)" : (t.priority === "high" || t.priority === "urgent" ? "var(--hud-gold)" : "var(--hud-cyan)");
                    const spinStyle = t.status === "in_progress" ? "animation: spin 3s linear infinite;" : "";
                    const prioBadge = t.priority.toUpperCase();
                    return `
                        <div class="hud-task-item" data-task-id="${t.id}">
                            <i data-lucide="${iconName}" class="hud-task-icon" style="color:${iconColor};${spinStyle}"></i>
                            <div class="hud-task-details">
                                <div class="hud-task-title" style="${isDone ? 'text-decoration:line-through;opacity:0.7;' : ''}">${this.escapeHtml(t.title)}</div>
                                <div class="hud-task-sub">${prioBadge} • ${this.capitalize(t.status)}</div>
                                <div class="hud-progress-track" style="margin-top:4px;height:3px;">
                                    <div class="hud-progress-fill" style="width:${t.progress}%;"></div>
                                </div>
                            </div>
                            <span style="font-size:10px;color:var(--hud-gold);margin-left:4px;">${t.progress}%</span>
                            <button type="button" class="hud-task-toggle-btn" data-id="${t.id}" data-status="${t.status}" title="Toggle status" style="background:none;border:none;color:var(--hud-text-dim);cursor:pointer;padding:4px;margin-left:4px;">
                                <i data-lucide="${isDone ? 'rotate-ccw' : 'check'}" style="width:13px;height:13px;"></i>
                            </button>
                        </div>
                    `;
                }).join("");

                // Hook status toggles
                listEl.querySelectorAll(".hud-task-toggle-btn").forEach(btn => {
                    btn.addEventListener("click", (e) => {
                        e.stopPropagation();
                        const id = btn.getAttribute("data-id");
                        const currStatus = btn.getAttribute("data-status");
                        const newStatus = currStatus === "completed" ? "pending" : "completed";
                        this.updateTaskStatus(id, newStatus);
                    });
                });

                if (typeof lucide !== "undefined") {
                    lucide.createIcons();
                }
            } catch (err) {
                console.error("[HUD] Failed to load tasks:", err);
            }
        },

        async createTask(title) {
            try {
                const fetchFn = window.hudFetch || fetch;
                const res = await fetchFn(`${BACKEND_URL}/tasks`, {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ title }),
                });
                if (res.ok) {
                    await this.loadTasks();
                }
            } catch (err) {
                console.error("[HUD] Failed to create task:", err);
            }
        },

        async updateTaskStatus(taskId, newStatus) {
            try {
                const fetchFn = window.hudFetch || fetch;
                const res = await fetchFn(`${BACKEND_URL}/tasks/${taskId}`, {
                    method: "PUT",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ status: newStatus }),
                });
                if (res.ok) {
                    await this.loadTasks();
                }
            } catch (err) {
                console.error("[HUD] Failed to update task:", err);
            }
        },

        // ── REAL NOTIFICATIONS DASHBOARD SYNC (P2 Phase 3) ────────────
        initNotifications() {
            const clearBtn = document.getElementById("hud-clear-notifs");
            if (clearBtn) {
                clearBtn.addEventListener("click", async () => {
                    try {
                        const fetchFn = window.hudFetch || fetch;
                        await fetchFn(`${BACKEND_URL}/notifications/clear`, { method: "POST" });
                        const list = document.getElementById("hud-notifs-list");
                        if (list) list.innerHTML = `<div style="padding:16px;text-align:center;color:var(--hud-text-dim);font-size:11px;">No active alerts.</div>`;
                    } catch (err) {
                        console.error("[HUD] Failed to clear notifications:", err);
                    }
                });
            }
            this.loadNotifications();
        },

        async loadNotifications() {
            const listEl = document.getElementById("hud-notifs-list");
            if (!listEl) return;
            try {
                const fetchFn = window.hudFetch || fetch;
                const res = await fetchFn(`${BACKEND_URL}/notifications`);
                if (!res.ok) throw new Error(`HTTP ${res.status}`);
                const data = await res.json();
                const notifs = data.notifications || [];
                if (notifs.length === 0) {
                    listEl.innerHTML = `<div style="padding:16px;text-align:center;color:var(--hud-text-dim);font-size:11px;">No active alerts.</div>`;
                    return;
                }
                listEl.innerHTML = notifs.map(n => {
                    const isWarn = n.type === "warning" || n.type === "error";
                    const iconName = n.type === "error" || n.type === "warning" ? "alert-triangle" : (n.type === "success" ? "check-circle" : "info");
                    const timeStr = this.formatNotifTime(n.created_at);
                    return `
                        <div class="hud-notif-item" data-notif-id="${n.id}">
                            <i data-lucide="${iconName}" class="hud-notif-icon ${isWarn ? 'warn' : 'ok'}"></i>
                            <div class="hud-notif-details">
                                <div class="hud-notif-title">${this.escapeHtml(n.title)}</div>
                                <div class="hud-notif-sub">${this.escapeHtml(n.message)}</div>
                            </div>
                            <span class="hud-notif-sub" style="font-size:9px;">${timeStr}</span>
                        </div>
                    `;
                }).join("");

                if (typeof lucide !== "undefined") {
                    lucide.createIcons();
                }
            } catch (err) {
                console.error("[HUD] Failed to load notifications:", err);
            }
        },

        onNotificationReceived(n) {
            const listEl = document.getElementById("hud-notifs-list");
            if (!listEl || !n) return;
            if (listEl.textContent.includes("No active alerts")) {
                listEl.innerHTML = "";
            }
            const isWarn = n.type === "warning" || n.type === "error";
            const iconName = n.type === "error" || n.type === "warning" ? "alert-triangle" : (n.type === "success" ? "check-circle" : "info");
            const timeStr = this.formatNotifTime(n.created_at);
            const itemHtml = `
                <div class="hud-notif-item" data-notif-id="${n.id}" style="animation: fadeIn 0.3s ease;">
                    <i data-lucide="${iconName}" class="hud-notif-icon ${isWarn ? 'warn' : 'ok'}"></i>
                    <div class="hud-notif-details">
                        <div class="hud-notif-title">${this.escapeHtml(n.title)}</div>
                        <div class="hud-notif-sub">${this.escapeHtml(n.message)}</div>
                    </div>
                    <span class="hud-notif-sub" style="font-size:9px;">${timeStr}</span>
                </div>
            `;
            listEl.insertAdjacentHTML("afterbegin", itemHtml);
            if (typeof lucide !== "undefined") {
                lucide.createIcons();
            }
        },

        formatNotifTime(isoStr) {
            if (!isoStr) return "";
            try {
                const d = new Date(isoStr);
                return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
            } catch (_) {
                return "";
            }
        },

        escapeHtml(str) {
            if (!str) return "";
            return String(str)
                .replace(/&/g, "&amp;")
                .replace(/</g, "&lt;")
                .replace(/>/g, "&gt;")
                .replace(/"/g, "&quot;")
                .replace(/'/g, "&#039;");
        },

        capitalize(s) {
            if (!s) return "";
            return s.charAt(0).toUpperCase() + s.slice(1);
        },

        async initBuildLabel() {
            try {
                const fetchFn = window.hudFetch || fetch;
                const res = await fetchFn(`${BACKEND_URL}/api/version`);
                if (!res || !res.ok) return;
                const data = await res.json();
                const hash = data.git_commit || (data.build && data.build.git_commit) || "unknown";
                const branch = data.branch || (data.build && data.build.branch) || "unknown";
                const startTime = data.start_time || (data.build && data.build.start_time) || "";

                let timeStr = "";
                if (startTime) {
                    try {
                        const d = new Date(startTime);
                        timeStr = d.toLocaleDateString([], { month: "short", day: "numeric" }) + " " +
                                  d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
                    } catch (_) {
                        timeStr = startTime;
                    }
                }
                const labelText = `${hash} (${branch})${timeStr ? " • " + timeStr : ""}`;
                const el = document.getElementById("hud-build-label");
                if (el) {
                    el.textContent = labelText;
                    el.title = `Commit: ${hash}\nBranch: ${branch}\nStarted: ${startTime}`;
                }
            } catch (_) {
                // Ignore background errors
            }
        }
    };

    window.HUD = HUD;
    window.JARVIS_HUD = HUD;
    document.addEventListener("DOMContentLoaded", () => {
        HUD.init();
    });
})();
