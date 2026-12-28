

(() => {
    const form = document.getElementById("chat-form");
    const input = document.getElementById("message");
    const messages = document.getElementById("messages");
    const error = document.getElementById("error");
    const send = document.getElementById("send");
    const label = document.getElementById("send-label");
    const icon = document.getElementById("send-icon");
    let csrfToken = null;
    let conversationId = null;
    let activeDraftCard = null;
    let complaintSubmitting = false;

    let voiceRecognition = null;
    let voiceReplyEnabled = false;
    let voiceListening = false;

    const voiceButton = document.getElementById("voice-toggle");
    const voiceLanguage = document.getElementById("voice-language");
    const voiceStatus = document.getElementById("voice-status");

    function speakAssistantResponse(text) {
        if (!("speechSynthesis" in window) || !text) {
            voiceStatus.textContent = "Speech output is unavailable in this browser.";
            return;
        }

        window.speechSynthesis.cancel();

        const utterance = new SpeechSynthesisUtterance(text);
        utterance.lang = voiceLanguage.value;
        utterance.rate = 1;
        utterance.pitch = 1;

        utterance.onstart = () => {
            voiceStatus.textContent = "Speaking response...";
        };

        utterance.onend = () => {
            voiceStatus.textContent = "Voice response completed.";
        };

        utterance.onerror = () => {
            voiceStatus.textContent = "Could not play the voice response.";
        };

        window.speechSynthesis.speak(utterance);
    }

    function toggleAssistantVoice() {
        const SpeechRecognition =
            window.SpeechRecognition || window.webkitSpeechRecognition;

        if (!SpeechRecognition) {
            voiceStatus.textContent =
                "Speech recognition unavailable. Try Chrome or Edge.";
            return;
        }

        if (voiceListening && voiceRecognition) {
            voiceRecognition.stop();
            return;
        }

        try {
            voiceRecognition = new SpeechRecognition();
            voiceRecognition.lang = voiceLanguage.value;
            voiceRecognition.continuous = false;
            voiceRecognition.interimResults = false;
            voiceRecognition.maxAlternatives = 1;

            voiceRecognition.onstart = () => {
                voiceListening = true;
                voiceButton.disabled = true;
                voiceLanguage.disabled = true;
                voiceButton.innerHTML =
                    '<i class="fa-solid fa-circle-notch fa-spin mr-1"></i> Listening';
                voiceStatus.textContent = "Listening... Speak now.";
            };

            voiceRecognition.onresult = (event) => {
                const transcript =
                    event.results[0][0].transcript.trim();

                if (!transcript) return;

                input.value =
                    (input.value.trim() ? input.value.trim() + " " : "") +
                    transcript;

                voiceReplyEnabled = true;
                input.focus();
                voiceStatus.textContent =
                    "Speech added. Press Send to ask NIVADA.";
            };

            voiceRecognition.onerror = (event) => {
                const errors = {
                    "not-allowed": "Microphone permission denied.",
                    "service-not-allowed": "Speech service is blocked.",
                    "no-speech": "No speech detected. Try again.",
                    "network": "Speech recognition network error.",
                    "audio-capture": "Microphone unavailable.",
                    "language-not-supported": "Language not supported."
                };

                voiceStatus.textContent =
                    errors[event.error] ||
                    "Voice recognition error: " + event.error;
            };

            voiceRecognition.onend = () => {
                voiceListening = false;
                voiceButton.disabled = false;
                voiceLanguage.disabled = false;
                voiceButton.innerHTML =
                    '<i class="fa-solid fa-microphone mr-1"></i> Speak';

                if (voiceStatus.textContent === "Listening... Speak now.") {
                    voiceStatus.textContent = "Voice input stopped.";
                }
            };

            voiceRecognition.start();

        } catch (cause) {
            voiceStatus.textContent =
                cause.message || "Could not start voice recognition.";
            voiceListening = false;
            voiceButton.disabled = false;
            voiceLanguage.disabled = false;
        }
    }

    voiceButton.addEventListener("click", toggleAssistantVoice);

    voiceLanguage.addEventListener("change", () => {
        voiceStatus.textContent =
            "Voice language: " +
            voiceLanguage.options[voiceLanguage.selectedIndex].text;
    });


    function addMessage(text, role) {
        const item = document.createElement("article");
        item.className = role === "user"
            ? "ml-auto max-w-[90%] rounded-2xl rounded-tr-sm bg-cyan-600/20 px-4 py-3 text-sm leading-6 text-white"
            : "max-w-[90%] rounded-2xl rounded-tl-sm border border-cyan-500/20 bg-cyan-950/40 px-4 py-3 text-sm leading-6 text-slate-100";
        item.textContent = text;
        messages.appendChild(item);
        messages.scrollTop = messages.scrollHeight;
    }

    function showDraftStatus(card, message, isError = false) {
        const status = card.querySelector("[data-draft-status]");
        status.textContent = message;
        status.className = isError
            ? "mt-3 text-sm text-rose-300"
            : "mt-3 text-sm text-cyan-300";
    }

    function renderComplaintDraft(draft) {
        if (!draft || typeof draft !== "object") return;

        if (
            typeof draft.description !== "string" ||
            typeof draft.address !== "string"
        ) return;

        if (activeDraftCard && activeDraftCard.isConnected) {
            activeDraftCard.remove();
        }

        const card = document.createElement("section");
        card.className = "ml-auto w-full max-w-2xl rounded-2xl border border-cyan-400/30 bg-slate-900 p-4 sm:p-5";
        card.setAttribute("aria-label", "Review complaint draft");

        const heading = document.createElement("h2");
        heading.className = "text-base font-semibold text-white";
        heading.textContent = "Review your complaint";

        const explanation = document.createElement("p");
        explanation.className = "mt-1 text-sm leading-6 text-slate-400";
        explanation.textContent =
            "Check and edit these details. Nothing will be submitted until you confirm.";

        const descriptionLabel = document.createElement("label");
        descriptionLabel.className = "mt-4 block text-sm font-medium text-slate-200";
        descriptionLabel.textContent = "Complaint description";

        const description = document.createElement("textarea");
        description.rows = 5;
        description.minLength = 10;
        description.maxLength = 2000;
        description.required = true;
        description.value = draft.description;
        description.className = "mt-2 w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-3 text-sm leading-6 text-white outline-none focus:border-cyan-400";

        descriptionLabel.appendChild(description);

        const addressLabel = document.createElement("label");
        addressLabel.className = "mt-4 block text-sm font-medium text-slate-200";
        addressLabel.textContent = "Location / address";

        const address = document.createElement("input");
        address.type = "text";
        address.maxLength = 300;
        address.required = true;
        address.value = draft.address;
        address.className = "mt-2 w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-3 text-sm text-white outline-none focus:border-cyan-400";

        addressLabel.appendChild(address);

        const wasteLabel = document.createElement("label");
        wasteLabel.className = "mt-4 block text-sm font-medium text-slate-200";
        wasteLabel.textContent = "Waste location type (optional)";

        const wasteType = document.createElement("select");
        wasteType.className = "mt-2 w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-3 text-sm text-white outline-none focus:border-cyan-400";

        const options = [
            ["", "Not specified"],
            ["Household", "Household"],
            ["Public Place", "Public Place"]
        ];

        for (const [value, labelText] of options) {
            const option = document.createElement("option");
            option.value = value;
            option.textContent = labelText;
            wasteType.appendChild(option);
        }

        if (draft.waste_location_type === "Household" ||
            draft.waste_location_type === "Public Place") {
            wasteType.value = draft.waste_location_type;
        }

        wasteLabel.appendChild(wasteType);

        const disclaimer = document.createElement("p");
        disclaimer.className = "mt-3 text-xs leading-5 text-slate-500";
        disclaimer.textContent =
            "Your complaint will be submitted to CIVIX only after you select Confirm & Submit.";

        const status = document.createElement("p");
        status.className = "mt-3 text-sm text-cyan-300";
        status.setAttribute("data-draft-status", "");
        status.setAttribute("role", "status");
        status.setAttribute("aria-live", "polite");

        const actions = document.createElement("div");
        actions.className = "mt-4 flex flex-wrap gap-3";

        const confirm = document.createElement("button");
        confirm.type = "button";
        confirm.textContent = "Confirm & Submit";
        confirm.className = "rounded-xl bg-cyan-600 px-4 py-2.5 text-sm font-semibold text-white hover:bg-cyan-500 disabled:cursor-wait disabled:opacity-50";

        const cancel = document.createElement("button");
        cancel.type = "button";
        cancel.textContent = "Cancel";
        cancel.className = "rounded-xl border border-slate-600 px-4 py-2.5 text-sm font-medium text-slate-200 hover:bg-slate-800 disabled:opacity-50";

        actions.append(confirm, cancel);
        card.append(
            heading,
            explanation,
            descriptionLabel,
            addressLabel,
            wasteLabel,
            disclaimer,
            status,
            actions
        );

        messages.appendChild(card);
        messages.scrollTop = messages.scrollHeight;
        activeDraftCard = card;

        cancel.addEventListener("click", () => {
            if (complaintSubmitting) return;
            card.remove();
            if (activeDraftCard === card) activeDraftCard = null;
        });

        confirm.addEventListener("click", async () => {
            if (complaintSubmitting || !card.isConnected) return;

            const cleanDescription = description.value.trim();
            const cleanAddress = address.value.trim();

            if (cleanDescription.length < 10 || cleanDescription.length > 2000) {
                showDraftStatus(card, "Description must contain 10 to 2000 characters.", true);
                description.focus();
                return;
            }

            if (!cleanAddress || cleanAddress.length > 300) {
                showDraftStatus(card, "Enter a valid address of at most 300 characters.", true);
                address.focus();
                return;
            }

            if (!["", "Household", "Public Place"].includes(wasteType.value)) {
                showDraftStatus(card, "Invalid waste location type.", true);
                return;
            }

            complaintSubmitting = true;
            confirm.disabled = true;
            cancel.disabled = true;
            description.disabled = true;
            address.disabled = true;
            wasteType.disabled = true;
            confirm.textContent = "Submitting...";

            try {
                const formData = new FormData();
                formData.append("description", cleanDescription);
                formData.append("address", cleanAddress);

                if (wasteType.value) {
                    formData.append("waste_location_type", wasteType.value);
                }

                const response = await fetch("/api/complaints", {
                    method: "POST",
                    credentials: "same-origin",
                    headers: {
                        "X-CSRF-Token": await token()
                    },
                    body: formData
                });

                const result = await response.json().catch(() => ({}));

                if (!response.ok) {
                    const detail = result.detail;
                    throw new Error(
                        typeof detail === "string"
                            ? detail
                            : (detail?.message || "Complaint submission failed. Please try again.")
                    );
                }

                if (
                    result.success !== true ||
                    !result.complaint_number ||
                    !result.complaint_id
                ) {
                    throw new Error("The server response could not confirm complaint creation. Check your complaint list before retrying.");
                }

                card.remove();
                if (activeDraftCard === card) activeDraftCard = null;

                const confirmation = document.createElement("article");
                confirmation.className = "max-w-[90%] rounded-2xl rounded-tl-sm border border-emerald-500/30 bg-emerald-950/30 px-4 py-3 text-sm leading-6 text-emerald-100";

                const title = document.createElement("p");
                title.className = "font-semibold";
                title.textContent = "Complaint submitted successfully";

                const number = document.createElement("p");
                number.className = "mt-1";
                number.textContent = "Complaint number: " + result.complaint_number;

                const state = document.createElement("p");
                state.className = "mt-1 text-emerald-200";
                state.textContent =
                    "Status: " + String(result.status || "pending") +
                    " ? AI processing: " + String(result.ai_status || "queued");

                const note = document.createElement("p");
                note.className = "mt-2 text-xs text-emerald-200/80";
                note.textContent =
                    "Your complaint has been queued for the existing CIVIX processing workflow.";

                confirmation.append(title, number, state, note);
                messages.appendChild(confirmation);
                messages.scrollTop = messages.scrollHeight;

            } catch (cause) {
                showDraftStatus(
                    card,
                    cause.message || "Could not submit the complaint. Please try again.",
                    true
                );

                confirm.disabled = false;
                cancel.disabled = false;
                description.disabled = false;
                address.disabled = false;
                wasteType.disabled = false;
                confirm.textContent = "Confirm & Submit";
            } finally {
                complaintSubmitting = false;
            }
        });
    }

    async function token() {
        if (csrfToken) return csrfToken;
        const response = await fetch("/api/csrf-token", { credentials: "same-origin" });
        if (!response.ok) throw new Error("Your session has expired. Sign in and try again.");
        csrfToken = (await response.json()).csrf_token;
        if (!csrfToken) throw new Error("Could not start a secure assistant session.");
        return csrfToken;
    }

    form.addEventListener("submit", async (event) => {
        event.preventDefault();
        const message = input.value.trim();
        if (!message || send.disabled) return;
        addMessage(message, "user");
        input.value = "";
        error.textContent = "";
        error.classList.add("hidden");
        send.disabled = true;
        label.textContent = "Thinking";
        icon.className = "fa-solid fa-circle-notch fa-spin ml-2";
        try {
            const response = await fetch("/api/user/assistant/chat", {
                method: "POST",
                credentials: "same-origin",
                headers: { "Content-Type": "application/json", "X-CSRF-Token": await token() },
                body: JSON.stringify({ message, conversation_id: conversationId })
            });
            const result = await response.json().catch(() => ({}));
            if (!response.ok) {
                const detail = result.detail;
                throw new Error(typeof detail === "string" ? detail : (detail?.message || "The assistant could not answer right now."));
            }
            conversationId = result.conversation_id;
            addMessage(result.response, "assistant");

            if (voiceReplyEnabled) {
                voiceReplyEnabled = false;
                speakAssistantResponse(result.response);
            }

            if (result.complaint_draft) {
                renderComplaintDraft(result.complaint_draft);
            }
        } catch (cause) {
            error.textContent = cause.message || "The assistant could not answer right now.";
            error.classList.remove("hidden");
            input.value = message;
        } finally {
            send.disabled = false;
            label.textContent = "Send";
            icon.className = "fa-solid fa-arrow-up ml-2";
            input.focus();
        }
    });
})();
