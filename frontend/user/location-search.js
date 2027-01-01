(function () {
    "use strict";

    function init(options) {
        const input = document.getElementById(options.inputId);
        const results = document.getElementById(options.resultsId);
        const clearButton = document.getElementById(options.clearButtonId);

        if (!input || !results || !clearButton) {
            throw new Error("Location search UI elements are missing.");
        }

        let timer = null;
        let requestNumber = 0;
        let activeIndex = -1;
        let currentResults = [];

        function closeResults() {
            results.replaceChildren();
            results.classList.add("hidden");
            activeIndex = -1;
            currentResults = [];
        }

        function choose(item) {
            input.value = item.full_path || item.name || "";
            closeResults();
            if (typeof options.onSelect === "function") options.onSelect(item);
        }

        function setActive(index) {
            const buttons = results.querySelectorAll("button[data-result-index]");
            if (!buttons.length) return;
            activeIndex = Math.max(0, Math.min(index, buttons.length - 1));
            buttons.forEach((button, i) => {
                button.classList.toggle("bg-cyan-500/20", i === activeIndex);
                button.setAttribute("aria-selected", i === activeIndex ? "true" : "false");
            });
            buttons[activeIndex].scrollIntoView({ block: "nearest" });
        }

        function render(items) {
            closeResults();
            currentResults = items;
            if (!items.length) {
                const empty = document.createElement("div");
                empty.className = "px-3 py-3 text-xs text-slate-400";
                empty.textContent = "No matching locations found.";
                results.appendChild(empty);
                results.classList.remove("hidden");
                return;
            }

            items.forEach((item, index) => {
                const button = document.createElement("button");
                button.type = "button";
                button.dataset.resultIndex = String(index);
                button.className = "block w-full text-left px-3 py-2.5 border-b border-white/5 hover:bg-cyan-500/10 focus:bg-cyan-500/10 text-slate-100";
                button.setAttribute("role", "option");
                button.setAttribute("aria-selected", "false");

                const name = document.createElement("span");
                name.className = "block text-xs font-semibold";
                name.textContent = item.name || "Unnamed location";

                const path = document.createElement("span");
                path.className = "block text-[10px] text-slate-400 mt-1";
                path.textContent = `${item.level || "location"} · ${item.full_path || item.name || ""}`;

                button.append(name, path);
                button.addEventListener("click", () => choose(item));
                results.appendChild(button);
            });
            results.classList.remove("hidden");
        }

        async function search(query) {
            const request = ++requestNumber;
            try {
                const response = await fetch(
                    `/api/user/geography/search?q=${encodeURIComponent(query)}`,
                    { method: "GET", credentials: "include", headers: { "Accept": "application/json" } }
                );
                if (!response.ok) {
                    if (request === requestNumber) {
                        render([]);
                        console.error("Location search failed:", response.status);
                    }
                    return;
                }
                const data = await response.json();
                if (request !== requestNumber) return;
                render(Array.isArray(data.results) ? data.results : []);
            } catch (error) {
                if (request === requestNumber) {
                    closeResults();
                    console.error("Location search error:", error);
                }
            }
        }

        input.addEventListener("input", () => {
            clearTimeout(timer);
            const query = input.value.trim();
            requestNumber++;
            if (query.length < 2) {
                closeResults();
                return;
            }
            timer = setTimeout(() => search(query), 250);
        });

        input.addEventListener("keydown", event => {
            if (event.key === "ArrowDown" && !results.classList.contains("hidden")) {
                event.preventDefault();
                setActive(activeIndex + 1);
            } else if (event.key === "ArrowUp" && !results.classList.contains("hidden")) {
                event.preventDefault();
                setActive(activeIndex < 0 ? 0 : activeIndex - 1);
            } else if (event.key === "Enter" && activeIndex >= 0 && currentResults[activeIndex]) {
                event.preventDefault();
                choose(currentResults[activeIndex]);
            } else if (event.key === "Escape") {
                closeResults();
            }
        });

        clearButton.addEventListener("click", () => {
            clear();
        });

        document.addEventListener("click", event => {
            if (!results.parentElement.contains(event.target) &&
                event.target !== input && !results.contains(event.target)) {
                closeResults();
            }
        });

        function clear() {
            clearTimeout(timer);
            requestNumber++;
            input.value = "";
            closeResults();
            if (typeof options.onClear === "function") options.onClear();
        }

        return { clear, close: closeResults };
    }

    window.LocationSearch = { init };
})();