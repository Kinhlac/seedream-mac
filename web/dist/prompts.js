import { saveConfig } from "./controls.js";
import { api, el, sendJson, setStatus } from "./dom.js";
import { icon } from "./icons.js";
import { updateEstimate } from "./spend.js";
import { state } from "./state.js";
const RECENT_LIMIT = 12;
export async function loadPresets() {
    try {
        state.presets = (await api("/api/presets")).presets;
    }
    catch {
        state.presets = [];
    }
}
/** Unique prompts from the gallery, newest first (upscales excluded). */
export function recentPrompts(limit = RECENT_LIMIT) {
    const seen = new Set();
    const result = [];
    for (const entry of state.entries) {
        const prompt = (entry.prompt || "").trim();
        if (!prompt || entry.upscale || seen.has(prompt))
            continue;
        seen.add(prompt);
        result.push(prompt);
        if (result.length >= limit)
            break;
    }
    return result;
}
function usePrompt(text) {
    const input = el("prompt");
    input.value = text;
    input.focus();
    saveConfig();
    updateEstimate();
}
async function savePreset() {
    const prompt = el("prompt").value.trim();
    if (!prompt) {
        setStatus("Write a prompt before saving it");
        return;
    }
    const suggested = prompt.split(/\s+/).slice(0, 5).join(" ");
    const name = window.prompt("Name this preset", suggested);
    if (name === null)
        return;
    try {
        const { preset } = await sendJson("/api/presets", { name, prompt });
        state.presets = [preset, ...state.presets.filter((item) => item.name !== preset.name)];
        setStatus(`Saved preset “${preset.name}”`);
    }
    catch (error) {
        setStatus(`Preset not saved: ${error.message}`);
    }
}
async function removePreset(id) {
    try {
        await api(`/api/presets/${encodeURIComponent(id)}`, { method: "DELETE" });
        state.presets = state.presets.filter((item) => item.id !== id);
    }
    catch (error) {
        setStatus(`Could not delete preset: ${error.message}`);
    }
}
function promptItem(title, detail, onClick) {
    const item = document.createElement("button");
    item.className = "menu-item";
    item.type = "button";
    const main = document.createElement("span");
    main.className = "menu-item-text";
    main.textContent = title;
    item.appendChild(main);
    if (detail) {
        const sub = document.createElement("span");
        sub.className = "menu-item-sub";
        sub.textContent = detail;
        item.appendChild(sub);
    }
    item.title = detail || title;
    item.addEventListener("click", onClick);
    return item;
}
function heading(text) {
    const node = document.createElement("div");
    node.className = "menu-heading";
    node.textContent = text;
    return node;
}
function empty(text) {
    const node = document.createElement("div");
    node.className = "menu-empty";
    node.textContent = text;
    return node;
}
export function buildPromptsMenu() {
    const menu = document.createElement("div");
    menu.className = "menu-pop prompts-pop";
    menu.hidden = true;
    menu.setAttribute("role", "menu");
    menu.addEventListener("click", (event) => event.stopPropagation());
    const close = () => {
        menu.hidden = true;
    };
    const render = () => {
        menu.innerHTML = "";
        menu.appendChild(heading("Saved presets"));
        if (state.presets.length === 0)
            menu.appendChild(empty("No presets yet."));
        for (const preset of state.presets) {
            const row = document.createElement("div");
            row.className = "preset-row";
            row.appendChild(promptItem(preset.name, preset.prompt, () => {
                close();
                usePrompt(preset.prompt);
            }));
            const remove = document.createElement("button");
            remove.className = "preset-remove";
            remove.type = "button";
            remove.title = `Delete “${preset.name}”`;
            remove.innerHTML = icon("close");
            remove.addEventListener("click", () => {
                void removePreset(preset.id).then(render);
            });
            row.appendChild(remove);
            menu.appendChild(row);
        }
        menu.appendChild(promptItem("+ Save current prompt as preset…", "", () => {
            close();
            void savePreset();
        }));
        menu.appendChild(heading("Recent"));
        const recent = recentPrompts();
        if (recent.length === 0)
            menu.appendChild(empty("Your recent prompts appear here."));
        for (const prompt of recent) {
            menu.appendChild(promptItem(prompt, "", () => {
                close();
                usePrompt(prompt);
            }));
        }
    };
    document.body.appendChild(menu);
    const btn = el("btn-prompts");
    btn.addEventListener("click", (event) => {
        event.stopPropagation();
        render();
        const rect = btn.getBoundingClientRect();
        menu.hidden = !menu.hidden;
        const width = menu.offsetWidth || 420;
        menu.style.top = `${rect.bottom + 6}px`;
        menu.style.left = `${Math.max(16, Math.min(rect.right - width, window.innerWidth - width - 16))}px`;
    });
    document.addEventListener("click", close);
    document.addEventListener("keydown", (event) => {
        if (event.key === "Escape")
            close();
    });
}
