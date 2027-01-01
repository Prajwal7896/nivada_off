(() => {
    "use strict";

    if (window.__civixAssistantInitialized) return;
    window.__civixAssistantInitialized = true;

    const STORAGE_KEY = "civix_assistant_session_v1";
    const API_URL = "/api/user/assistant/chat";
    const CSRF_URL = "/api/csrf-token";

    let state = { conversationId: null, messages: [] };
    let csrfToken = null;
    let sending = false;

    try {
        const saved = JSON.parse(sessionStorage.getItem(STORAGE_KEY) || "null");
        if (saved && typeof saved === "object") {
            state.conversationId = saved.conversationId || null;
            state.messages = Array.isArray(saved.messages)
                ? saved.messages.slice(-40)
                : [];
        }
    } catch (_) {
        state = { conversationId: null, messages: [] };
    }

    function persist() {
        try {
            sessionStorage.setItem(STORAGE_KEY, JSON.stringify(state));
        } catch (error) {
            console.warn("CIVIX assistant session could not be saved.");
        }
    }

    const launcher = document.createElement("button");
    launcher.type = "button";
    launcher.id = "civix-assistant-launcher";
    launcher.setAttribute("aria-label", "Open CIVIX Assistant");
    launcher.innerHTML = `
        <span class="civix-orb-canvas-wrap" id="civix-orb-canvas-wrap">
            <span class="civix-orb-fallback" aria-hidden="true"></span>
        </span>
        <span class="civix-launcher-label">Ask CIVIX</span>
    `;

    const panel = document.createElement("section");
    panel.id = "civix-assistant-panel";
    panel.setAttribute("role", "dialog");
    panel.setAttribute("aria-label", "CIVIX Assistant");
    panel.setAttribute("aria-modal", "false");
    panel.hidden = true;

    panel.innerHTML = `
        <header class="civix-assistant-header">
            <div class="civix-assistant-brand">
                <div class="civix-assistant-avatar">✦</div>
                <div>
                    <div class="civix-assistant-title">CIVIX Assistant</div>
                    <div class="civix-assistant-subtitle">
                        <span class="civix-status-dot"></span> Citizen support
                    </div>
                </div>
            </div>
            <div class="civix-assistant-controls">
                <button type="button" data-action="minimize" aria-label="Minimize">−</button>
                <button type="button" data-action="close" aria-label="Close">×</button>
            </div>
        </header>
        <div class="civix-assistant-body">
            <div class="civix-assistant-welcome">
                <strong>How can I help?</strong>
                <p>Ask about complaints, healthcare, water services or your CIVIX account.</p>
            </div>
            <div class="civix-assistant-messages" aria-live="polite"></div>
            <div class="civix-assistant-error" role="alert" hidden></div>
            <div class="civix-voice-toolbar">
                <select class="civix-voice-language" aria-label="Voice language">
                    <option value="en-IN">English</option>
                    <option value="hi-IN">Hindi</option>
                    <option value="mr-IN">Marathi</option>
                </select>
                <button type="button" class="civix-mic-button" aria-label="Start voice input">
                    ðŸŽ™ Mic
                </button>
                <button type="button" class="civix-speech-toggle" aria-pressed="false">
                    ðŸ”Š Voice replies: Off
                </button>
                <span class="civix-listening-indicator" hidden>Listening...</span>
            </div>            <form class="civix-assistant-form">
                <textarea
                    name="message"
                    rows="1"
                    maxlength="4000"
                    placeholder="Type your message..."
                    aria-label="Your message"
                    required
                ></textarea>
                <button type="submit" aria-label="Send message">âž¤</button>
            </form>
            <div class="civix-assistant-footer">CIVIX AI Â· Verify important information before acting</div>
        </div>
    `;

    document.body.append(launcher, panel);

    // Load the 3D renderer from the same directory as this assistant script.
    if (!document.querySelector("script[data-civix-orb]")) {
        const assistantScript = Array.from(document.scripts).find(script =>
            script.src && /civix-assistant\.js(?:[?#]|$)/.test(script.src)
        );

        if (assistantScript) {
            const orbUrl = new URL(assistantScript.src, document.baseURI);
            orbUrl.pathname = orbUrl.pathname.replace(/civix-assistant\.js$/, "civix-orb.js");
            orbUrl.search = "";
            orbUrl.hash = "";

            const orbScript = document.createElement("script");
            orbScript.src = orbUrl.href;
            orbScript.async = true;
            orbScript.dataset.civixOrb = "true";
            document.head.appendChild(orbScript);
        } else {
            console.warn("CIVIX orb script URL could not be resolved.");
        }
    }

    const messagesEl = panel.querySelector(".civix-assistant-messages");
    const form = panel.querySelector("form");
    const input = form.querySelector("textarea");
    const sendButton = form.querySelector("button");
    const errorEl = panel.querySelector(".civix-assistant-error");
    const welcome = panel.querySelector(".civix-assistant-welcome");
    const voiceLanguage = panel.querySelector(".civix-voice-language");
    const micButton = panel.querySelector(".civix-mic-button");
    const speechToggle = panel.querySelector(".civix-speech-toggle");
    const listeningIndicator = panel.querySelector(".civix-listening-indicator");

    let recognition = null;
    let voiceRepliesEnabled = false;
    let isListening = false;

    function setOrbState(nextState) {
        if (window.CivixOrb && typeof window.CivixOrb.setState === "function") {
            window.CivixOrb.setState(nextState);
        }
        launcher.dataset.state = nextState;
    }

    launcher.addEventListener("mouseenter", () => {
        if (!sending && !isListening && (!launcher.dataset.state || launcher.dataset.state === "idle")) {
            setOrbState("hover");
        }
    });

    launcher.addEventListener("mouseleave", () => {
        if (!sending && !isListening && launcher.dataset.state === "hover") {
            setOrbState("idle");
        }
    });

    function showPanel() {
        panel.hidden = false;
        panel.classList.remove("is-minimized");
        launcher.classList.add("is-active");
        input.focus();
    }

    function hidePanel() {
        panel.hidden = true;
        launcher.classList.remove("is-active");
    }

    launcher.addEventListener("click", () => {
        if (panel.hidden) showPanel();
        else if (panel.classList.contains("is-minimized")) {
            panel.classList.remove("is-minimized");
            input.focus();
        } else {
            hidePanel();
        }
    });

    panel.querySelector('[data-action="close"]').addEventListener("click", hidePanel);

    panel.querySelector('[data-action="minimize"]').addEventListener("click", () => {
        panel.classList.add("is-minimized");
    });

    function addMessage(content, role, save = true) {
        const message = String(content);
        const item = document.createElement("div");
        item.className = `civix-message civix-message-${role}`;

        const normalizedMessage = message.replace(/\*/g, "");
        const complaintMatch = role === "assistant"
            ? normalizedMessage.match(/(?:Complaint Details\s*\(\s*|details for your complaint\s*)(CMP-\d+)/i)
            : null;

        if (complaintMatch) {
            const fields = {};
            const patterns = {
                Category: /Category\s*:\s*([^\r\n*]+)/i,
                Department: /Department\s*:\s*([^\r\n*]+)/i,
                Priority: /Priority\s*:\s*([^\r\n*]+)/i,
                Status: /Status\s*:\s*([^\r\n*]+)/i,
                Submitted: /Submitted(?:\s+Date)?\s*:\s*([^\r\n*]+)/i
            };

            for (const [key, pattern] of Object.entries(patterns)) {
                const match = normalizedMessage.match(pattern);
                fields[key] = match ? match[1].trim() : "Not available";
            }

            item.classList.add("civix-complaint-card");

            const header = document.createElement("div");
            header.className = "civix-complaint-header";

            const heading = document.createElement("div");
            heading.className = "civix-complaint-heading";
            heading.textContent = "Complaint Details";

            const status = document.createElement("span");
            status.className = "civix-complaint-status";
            status.textContent = fields.Status;

            const complaintId = document.createElement("div");
            complaintId.className = "civix-complaint-id";
            complaintId.textContent = complaintMatch[1].toUpperCase();

            header.append(heading, status);

            const divider = document.createElement("div");
            divider.className = "civix-complaint-divider";

            const details = document.createElement("div");
            details.className = "civix-complaint-details";

            for (const key of ["Category", "Department", "Priority", "Submitted"]) {
                const row = document.createElement("div");
                row.className = "civix-complaint-row";

                const label = document.createElement("span");
                label.className = "civix-complaint-label";
                label.textContent = key === "Submitted" ? "Submitted date" : key;

                const value = document.createElement("span");
                value.className = "civix-complaint-value";
                value.textContent = fields[key];

                row.append(label, value);
                details.appendChild(row);
            }

            item.append(header, complaintId, divider, details);
        } else {
            item.textContent = message;
        }

        messagesEl.appendChild(item);
        messagesEl.scrollTop = messagesEl.scrollHeight;
        welcome.hidden = true;

        if (save) {
            state.messages.push({ role, content: message.slice(0, 4000) });
            state.messages = state.messages.slice(-40);
            persist();
        }
    }
    function renderHistory() {
        for (const message of state.messages) {
            if (
                message &&
                ["user", "assistant"].includes(message.role) &&
                typeof message.content === "string"
            ) {
                addMessage(message.content, message.role, false);
            }
        }

        welcome.hidden = state.messages.length > 0;
    }

    async function getCsrfToken() {
        if (csrfToken) return csrfToken;

        const response = await fetch(CSRF_URL, {
            method: "GET",
            credentials: "same-origin",
            cache: "no-store"
        });

        if (!response.ok) {
            throw new Error(
                response.status === 401
                    ? "Your session has expired. Please sign in again."
                    : "Unable to establish a secure session."
            );
        }

        const data = await response.json();
        if (!data.csrf_token) {
            throw new Error("Security token unavailable. Refresh the page.");
        }

        csrfToken = data.csrf_token;
        return csrfToken;
    }

    function showError(message) {
        errorEl.textContent = message;
        errorEl.hidden = false;
        setOrbState("error");
    }

// CIVIX_VOICE_FEATURES_V1

    function getVoiceLanguage() {
        return voiceLanguage.value || "en-IN";
    }

    function stopListening() {
        if (recognition && isListening) {
            recognition.stop();
        }
        isListening = false;
        micButton.classList.remove("is-listening");
        micButton.textContent = "ðŸŽ™ Mic";
        listeningIndicator.hidden = true;
    }

    function speakResponse(message) {
        if (!voiceRepliesEnabled || !("speechSynthesis" in window)) return;

        window.speechSynthesis.cancel();

        const utterance = new SpeechSynthesisUtterance(message);
        utterance.lang = getVoiceLanguage();
        utterance.rate = 1;
        utterance.pitch = 1;

        setOrbState("speaking");
        utterance.onend = () => {
            if (!sending && !isListening) setOrbState("idle");
        };
        utterance.onerror = () => {
            if (!sending && !isListening) setOrbState("idle");
        };

        window.speechSynthesis.speak(utterance);
    }

    micButton.addEventListener("click", () => {
        const SpeechRecognition =
            window.SpeechRecognition || window.webkitSpeechRecognition;

        if (!SpeechRecognition) {
            showError("Voice input is not supported in this browser. Please use text chat.");
            return;
        }

        if (isListening) {
            stopListening();
            return;
        }

        errorEl.hidden = true;

        try {
            recognition = new SpeechRecognition();
            recognition.lang = getVoiceLanguage();
            recognition.continuous = false;
            recognition.interimResults = true;
            recognition.maxAlternatives = 1;

            recognition.onstart = () => {
                isListening = true;
                micButton.classList.add("is-listening");
                micButton.textContent = "â–  Stop";
                listeningIndicator.hidden = false;
                setOrbState("listening");
            };

            recognition.onresult = (event) => {
                let transcript = "";

                for (let i = event.resultIndex; i < event.results.length; i++) {
                    transcript += event.results[i][0].transcript;
                }

                input.value = transcript.trim();
            };

            recognition.onerror = (event) => {
                const errors = {
                    "not-allowed": "Microphone permission denied. Allow microphone access in your browser.",
                    "service-not-allowed": "Speech recognition service is unavailable.",
                    "no-speech": "No speech detected. Please try again.",
                    "audio-capture": "No working microphone was detected.",
                    "network": "Speech recognition network error. Please use text chat."
                };

                showError(errors[event.error] || "Voice input failed. Please try again.");
            };

            recognition.onend = () => {
                isListening = false;
                micButton.classList.remove("is-listening");
                micButton.textContent = "ðŸŽ™ Mic";
                listeningIndicator.hidden = true;
                if (!sending) setOrbState("idle");
                input.focus();
            };

            recognition.start();
        } catch (error) {
            stopListening();
            showError("Unable to start microphone. Please check browser permissions.");
        }
    });

    speechToggle.addEventListener("click", () => {
        voiceRepliesEnabled = !voiceRepliesEnabled;

        speechToggle.setAttribute("aria-pressed", String(voiceRepliesEnabled));
        speechToggle.textContent = voiceRepliesEnabled
            ? "ðŸ”Š Voice replies: On"
            : "ðŸ”Š Voice replies: Off";

        if (!voiceRepliesEnabled && "speechSynthesis" in window) {
            window.speechSynthesis.cancel();
        }

        if (voiceRepliesEnabled && !("speechSynthesis" in window)) {
            voiceRepliesEnabled = false;
            speechToggle.setAttribute("aria-pressed", "false");
            speechToggle.textContent = "ðŸ”Š Voice replies: Off";
            showError("Spoken replies are not supported in this browser. Text chat is available.");
        }
    });

    voiceLanguage.addEventListener("change", () => {
        stopListening();

        if ("speechSynthesis" in window) {
            window.speechSynthesis.cancel();
        }
    });
    function setSending(value) {
        sending = value;
        sendButton.disabled = value;
        input.disabled = value;
        sendButton.textContent = value ? "…" : "âž¤";

        if (value) {
            setOrbState("thinking");
        } else if (launcher.dataset.state === "thinking") {
            setOrbState("idle");
        }
    }

    function getNavigationAction(message) {
        const text = String(message).toLowerCase().trim();

        if (/\b(go back|back to previous page|previous page)\b/.test(text)) {
            return {
                back: true,
                reply: "Going back to the previous page."
            };
        }

        if (/\b(open|show|view|go to|visit)\s+(my\s+)?profile\b/.test(text)) {
            return { path: "/user/profile", reply: "Opening your profile." };
        }

        if (/\b(submit|raise|register|file)\s+(a\s+)?complaint\b/.test(text)) {
            return { path: "/user/complaint", reply: "Opening the complaint submission page." };
        }

        if (/\b(healthcare|hospital|hospitals)\b/.test(text) &&
            /\b(find|search|show|open|nearby|nearest)\b/.test(text)) {
            return {
                path: "/user/dashboard",
                reply: "Open your relevant complaint on the dashboard and select its hospital-finding option to view eligible hospitals."
            };
        }

        if (!/\bCMP-\d+\b/i.test(text) && /\b(track|check status|show status|view status)\b/.test(text) &&
            /\bcomplaint\b/.test(text)) {
            return {
                path: "/user/dashboard",
                reply: "Opening your complaints dashboard. Select the complaint to view its details and status."
            };
        }

        if (/\bwater\b/.test(text) &&
            /\b(complaint|status|issue|problem|service)\b/.test(text)) {
            return {
                path: "/user/dashboard",
                reply: "Opening your dashboard. Select your water complaint to view its subtype and status."
            };
        }

        if (/\b(open|show|view|go to)\s+(my\s+)?(complaints|dashboard)\b/.test(text)) {
            return { path: "/user/dashboard", reply: "Opening your complaints dashboard." };
        }

        if (
            /\b(graph|graphs|chart|charts|analytics|statistics|insights)\b/.test(text) &&
            /\b(show|see|view|open|display|want|wanted|go to|take me)\b/.test(text)
        ) {
            return {
                path: "/user/insights",
                reply: "Opening your insights page, where you can view the graphs and statistics."
            };
        }

        if (/\b(open|show|view|go to)\s+(the\s+)?(complaint\s+)?map\b/.test(text)) {
            return { path: "/user/map", reply: "Opening the complaint map." };
        }

        return null;
    }
    form.addEventListener("submit", async (event) => {
        event.preventDefault();

        const message = input.value.trim();
        if (!message || sending) return;

        errorEl.hidden = true;
        input.value = "";
        addMessage(message, "user");
        setSending(true);

        const thinking = document.createElement("div");
        thinking.className = "civix-message civix-message-thinking";
        thinking.textContent = "CIVIX is thinking...";
        messagesEl.appendChild(thinking);
        messagesEl.scrollTop = messagesEl.scrollHeight;

        try {
            const navigationAction = getNavigationAction(message);

            if (navigationAction) {
                addMessage(navigationAction.reply, "assistant");
                speakResponse(navigationAction.reply);

                if (navigationAction.back) {
                    if (window.history.length > 1) {
                        window.history.back();
                    } else {
                        window.location.href = "/user/dashboard";
                    }
                    return;
                }

                if (navigationAction.path) {
                    if (window.location.pathname !== navigationAction.path) {
                        window.location.href = navigationAction.path;
                    }
                    return;
                }
            }

            const token = await getCsrfToken();

            const response = await fetch(API_URL, {
                method: "POST",
                credentials: "same-origin",
                headers: {
                    "Content-Type": "application/json",
                    "X-CSRF-Token": token
                },
                body: JSON.stringify({
                    message,
                    conversation_id: state.conversationId
                })
            });

            const result = await response.json().catch(() => ({}));

            if (!response.ok) {
                if (response.status === 401 || response.status === 403) {
                    csrfToken = null;
                }

                const detail = result.detail;
                throw new Error(
                    typeof detail === "string"
                        ? detail
                        : detail?.message || "The assistant could not respond. Please try again."
                );
            }

            state.conversationId = result.conversation_id || state.conversationId;
            persist();

            if (typeof result.response !== "string" || !result.response.trim()) {
                throw new Error("The assistant returned an empty response.");
            }

            addMessage(result.response, "assistant");
            speakResponse(result.response);
        } catch (error) {
            showError(error.message || "Something went wrong. Please try again.");
        } finally {
            thinking.remove();
            setSending(false);
            input.focus();
        }
    });

    input.addEventListener("keydown", (event) => {
        if (event.key === "Enter" && !event.shiftKey) {
            event.preventDefault();
            form.requestSubmit();
        }
    });

    // Clear tab-persisted conversation when the citizen logs out.
    document.addEventListener("click", (event) => {
        const target = event.target.closest("button, a");
        if (!target) return;

        const action = target.getAttribute("onclick") || "";
        const href = target.getAttribute("href") || "";

        if (
            /handleLogout|logout/i.test(action) ||
            /\/user\/logout|\/user\/login/.test(href)
        ) {
            try {
                sessionStorage.removeItem(STORAGE_KEY);
            } catch (_) {}
        }
    }, true);

    renderHistory();
})();
