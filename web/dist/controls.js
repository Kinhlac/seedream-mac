import { updateEstimate } from "./spend.js";
import { closeDetail } from "./detail.js";
import { $, api, el, openDialog, setStatus } from "./dom.js";
import { isVideoEntry, renderGallery, renderToolbar } from "./gallery.js";
import { icon } from "./icons.js";
import { renderRefs } from "./refs.js";
import { state } from "./state.js";
export const THEMES = [
    { id: "light", label: "Light", swatches: ["#f5f6fa", "#dfe3ee", "#e8503f"] },
    { id: "dark", label: "Dark", swatches: ["#0c0c0d", "#2a2a2e", "#e8503f"] },
    { id: "gruvbox", label: "Gruvbox", swatches: ["#282828", "#ebdbb2", "#fe8019"] },
    { id: "nord", label: "Nord", swatches: ["#2e3440", "#eceff4", "#88c0d0"] },
    { id: "catppuccin", label: "Catppuccin", swatches: ["#1e1e2e", "#cdd6f4", "#fab387"] },
];
export async function loadConfig() {
    const cfg = await api("/api/config");
    state.config = cfg;
    document.documentElement.dataset.theme = cfg.theme || "dark";
    if (state.themeMenu)
        updateThemeMenuMarks(state.themeMenu);
    const prompt = el("prompt");
    prompt.value = cfg.prompt || "";
    el("count").value = String(cfg.count || 1);
    el("seed").value = cfg.seed ? String(cfg.seed) : "";
    el("video-audio").checked = cfg.video_audio !== false;
    el("set-tone-match").checked = cfg.upscale_tone_match !== false;
    updateKeyHint(cfg.api_key_set);
    applyMode(cfg.mode, { save: false });
    if (!cfg.api_key_set)
        setStatus("Add an API key in Settings to generate");
}
export function updateKeyHint(hasKey) {
    const input = el("set-api-key");
    input.value = "";
    input.placeholder = hasKey
        ? "Key saved — leave blank to keep it"
        : "sk-or-v1-… (required)";
    const hint = document.getElementById("set-key-hint");
    if (hint) {
        hint.textContent = hasKey
            ? "The key is stored on this machine and is never sent to the page again."
            : "No key configured. Paste an OpenRouter key to enable generation.";
    }
}
export function videoModel() {
    const models = state.config?.video_models || [];
    return models.find((model) => model.id === state.config?.video_model) || models[0] || null;
}
export function imageModel() {
    const models = state.config?.models || [];
    return models.find((model) => model.id === state.config?.model) || models[0] || null;
}
export const EXTRA_RATIOS = ["2:3", "4:5", "auto"];
export function imageRatioOrder(supported) {
    const order = [...(state.config?.aspect_ratios || []), ...EXTRA_RATIOS];
    const seen = new Set();
    const result = [];
    for (const ratio of order) {
        if (seen.has(ratio) || !supported.includes(ratio))
            continue;
        seen.add(ratio);
        result.push(ratio);
    }
    return result;
}
export function applyMode(mode, options = {}) {
    state.mode = mode === "video" ? "video" : "image";
    document.querySelectorAll(".mode-btn").forEach((btn) => {
        btn.classList.toggle("checked", btn.dataset.mode === state.mode);
    });
    const isVideo = state.mode === "video";
    state.selected = new Set(Array.from(state.selected).filter((id) => {
        const entry = state.entries.find((item) => item.id === id);
        return entry ? isVideoEntry(entry) === isVideo : false;
    }));
    if (state.detailId !== null) {
        const entry = state.entries.find((item) => item.id === state.detailId);
        if (entry && isVideoEntry(entry) !== isVideo)
            closeDetail();
    }
    const model = videoModel();
    const image = imageModel();
    const max = maxRefs();
    if (state.refs.length > max) {
        state.refs = state.refs.slice(0, max);
        setStatus(`Kept the first ${max} references`);
    }
    el("video-options").hidden = !isVideo;
    el("count-box").hidden = isVideo;
    const seedSupported = isVideo ? !!model?.seed : image?.seed !== false;
    el("seed-box").hidden = !seedSupported;
    const countInput = el("count");
    const maxCount = isVideo ? 10 : image?.max_count || 10;
    countInput.max = String(maxCount);
    if ((Number(countInput.value) || 1) > maxCount)
        countInput.value = String(maxCount);
    el("model-label").textContent = isVideo
        ? videoModelLabel(state.config?.video_model)
        : modelLabel(state.config?.model);
    el("ref-label").textContent = isVideo
        ? "Frames / references"
        : "References";
    el("ref-hint-text").textContent = isVideo
        ? "Ref 1 = first frame, ref 2 = last frame, extra refs = style"
        : "Drop images here, or press Ctrl+V to paste";
    buildRatioButtons();
    buildResButtons();
    if (isVideo)
        buildDurationButtons();
    renderRefs();
    renderGallery();
    renderToolbar();
    updateEstimate();
    if (options.save !== false)
        saveConfig({ mode: state.mode });
}
export function buildRatioButtons() {
    const grid = el("ratio-grid");
    const label = document.getElementById("ratio-label");
    grid.innerHTML = "";
    const isVideo = state.mode === "video";
    const ratios = isVideo
        ? videoModel()?.aspect_ratios || []
        : imageRatioOrder(imageModel()?.aspect_ratios || []);
    if (label)
        label.hidden = ratios.length === 0;
    grid.hidden = ratios.length === 0;
    const configured = isVideo
        ? state.config?.video_aspect_ratio
        : state.config?.aspect_ratio;
    const current = ratios.includes(configured || "") ? configured : ratios[0] || "";
    for (const ratio of ratios) {
        const btn = document.createElement("button");
        btn.className = "ratio-btn" + (ratio === current ? " checked" : "");
        btn.textContent = ratio;
        btn.addEventListener("click", () => {
            grid.querySelectorAll(".ratio-btn").forEach((b) => b.classList.remove("checked"));
            btn.classList.add("checked");
            if (!state.config)
                return;
            state.config = isVideo
                ? { ...state.config, video_aspect_ratio: ratio }
                : { ...state.config, aspect_ratio: ratio };
            saveConfig();
        });
        grid.appendChild(btn);
    }
}
export function buildResButtons() {
    const box = el("res-options");
    const label = el("res-label");
    box.innerHTML = "";
    const isVideo = state.mode === "video";
    let options;
    if (isVideo) {
        options = (videoModel()?.resolutions || []).map((value) => ({ title: value, value }));
    }
    else {
        const known = state.config?.res_options || [];
        options = (imageModel()?.resolutions || []).map((value) => ({
            title: known.find((opt) => opt.value === value)?.title || value,
            value,
        }));
    }
    label.hidden = options.length === 0;
    box.hidden = options.length === 0;
    const configured = isVideo ? state.config?.video_resolution : state.config?.resolution;
    const current = options.some((opt) => opt.value === configured)
        ? configured
        : options[0]?.value;
    for (const opt of options) {
        const btn = document.createElement("button");
        btn.className = "res-btn" + (opt.value === current ? " checked" : "");
        btn.textContent = isVideo
            ? `${opt.title} video`
            : opt.title === opt.value
                ? opt.value
                : `${opt.title}\n${opt.value} resolution`;
        btn.dataset.value = opt.value;
        btn.addEventListener("click", () => {
            box.querySelectorAll(".res-btn").forEach((b) => b.classList.remove("checked"));
            btn.classList.add("checked");
            if (!state.config)
                return;
            state.config = isVideo
                ? { ...state.config, video_resolution: opt.value }
                : { ...state.config, resolution: opt.value };
            saveConfig();
        });
        box.appendChild(btn);
    }
}
export function buildDurationButtons() {
    const grid = el("duration-grid");
    grid.innerHTML = "";
    const durations = (videoModel()?.durations || []).slice().sort((a, b) => a - b);
    const configured = state.config?.video_duration;
    const current = durations.includes(configured || 0) ? configured : durations[0];
    for (const seconds of durations) {
        const btn = document.createElement("button");
        btn.className = "ratio-btn" + (seconds === current ? " checked" : "");
        btn.textContent = `${seconds}s`;
        btn.addEventListener("click", () => {
            grid.querySelectorAll(".ratio-btn").forEach((b) => b.classList.remove("checked"));
            btn.classList.add("checked");
            if (state.config)
                state.config = { ...state.config, video_duration: seconds };
            saveConfig();
        });
        grid.appendChild(btn);
    }
}
export function checkedRatio() {
    const btn = $("#ratio-grid .ratio-btn.checked");
    return btn ? btn.textContent || "" : "";
}
export function checkedResolution() {
    const btn = $(".res-btn.checked");
    return btn ? btn.dataset.value || "" : "";
}
export function checkedDuration() {
    const btn = $("#duration-grid .ratio-btn.checked");
    const value = btn ? parseInt(btn.textContent || "", 10) : NaN;
    return Number.isFinite(value) ? value : state.config?.video_duration || 5;
}
export function maxRefs() {
    if (state.mode === "video")
        return state.config?.max_video_references ?? 4;
    const model = imageModel();
    return model ? model.max_references : state.config?.max_references ?? 14;
}
export function currentTheme() {
    return document.documentElement.dataset.theme || "dark";
}
export function applyTheme(id) {
    document.documentElement.dataset.theme = id;
    saveConfig();
    if (state.themeMenu)
        updateThemeMenuMarks(state.themeMenu);
}
export function updateThemeMenuMarks(menu) {
    const active = currentTheme();
    menu.querySelectorAll(".theme-item").forEach((item) => {
        const mark = item.querySelector(".theme-mark");
        if (mark) {
            mark.style.visibility =
                item.dataset.themeId === active ? "visible" : "hidden";
        }
    });
}
export function buildThemeMenu() {
    const menu = document.createElement("div");
    menu.className = "menu-pop theme-pop";
    menu.hidden = true;
    for (const theme of THEMES) {
        const item = document.createElement("button");
        item.className = "menu-item theme-item";
        item.dataset.themeId = theme.id;
        const dots = document.createElement("span");
        dots.className = "theme-swatches";
        for (const color of theme.swatches) {
            const dot = document.createElement("span");
            dot.className = "theme-swatch";
            dot.style.background = color;
            dots.appendChild(dot);
        }
        const label = document.createElement("span");
        label.textContent = theme.label;
        const mark = document.createElement("span");
        mark.className = "theme-mark";
        mark.innerHTML = icon("check");
        item.append(dots, label, mark);
        item.addEventListener("click", () => {
            menu.hidden = true;
            applyTheme(theme.id);
        });
        menu.appendChild(item);
    }
    document.body.appendChild(menu);
    state.themeMenu = menu;
    updateThemeMenuMarks(menu);
    const btn = el("btn-theme");
    btn.addEventListener("click", (event) => {
        event.stopPropagation();
        const rect = btn.getBoundingClientRect();
        menu.style.top = `${rect.bottom + 6}px`;
        menu.style.left = `${rect.right - 210}px`;
        menu.hidden = !menu.hidden;
        if (!menu.hidden)
            updateThemeMenuMarks(menu);
    });
    document.addEventListener("click", () => {
        menu.hidden = true;
    });
}
export function modelLabel(slug) {
    if (!slug)
        return "Seedream 4.5";
    const known = state.config?.models.find((model) => model.id === slug);
    if (known)
        return known.label;
    const tail = slug.split("/").pop();
    if (!tail)
        return slug;
    return tail.replace(/^seedream-/, "Seedream ").replace(/^seed-/, "Seed ").replace(/-/g, " ");
}
export function videoModelLabel(slug) {
    if (!slug)
        return "Seedance 2.0 Fast";
    const known = state.config?.video_models.find((model) => model.id === slug);
    if (known)
        return known.label;
    const tail = slug.split("/").pop();
    if (!tail)
        return slug;
    return tail.replace(/[-_]/g, " ");
}
export function applyModel(id) {
    if (!state.config)
        return;
    const video = state.mode === "video";
    const extra = video
        ? { video_model: id, ...videoDefaults(id) }
        : { model: id, ...imageDefaults(id) };
    if (video) {
        state.config = { ...state.config, video_model: id };
    }
    else {
        state.config = { ...state.config, model: id };
    }
    el("model-label").textContent = video
        ? videoModelLabel(id)
        : modelLabel(id);
    saveConfig(extra);
    applyMode(state.mode, { save: false });
}
export function videoDefaults(id) {
    if (!state.config)
        return {};
    const model = state.config.video_models.find((entry) => entry.id === id);
    if (!model)
        return {};
    const duration = model.durations.includes(state.config.video_duration)
        ? state.config.video_duration
        : model.durations[0] || 5;
    const resolution = model.resolutions.includes(state.config.video_resolution)
        ? state.config.video_resolution
        : model.resolutions[0] || "";
    const ratio = model.aspect_ratios.includes(state.config.video_aspect_ratio)
        ? state.config.video_aspect_ratio
        : model.aspect_ratios[0] || "";
    state.config = {
        ...state.config,
        video_duration: duration,
        video_resolution: resolution,
        video_aspect_ratio: ratio,
    };
    return {
        video_duration: duration,
        video_resolution: resolution,
        video_aspect_ratio: ratio,
    };
}
export function imageDefaults(id) {
    if (!state.config)
        return {};
    const model = state.config.models.find((entry) => entry.id === id);
    if (!model)
        return {};
    const resolutions = model.resolutions || [];
    const preferred = ["2K", "1K", "1.5K", "4K", "768", "512"];
    const resolution = resolutions.includes(state.config.resolution)
        ? state.config.resolution
        : preferred.find((value) => resolutions.includes(value)) || resolutions[0] || "";
    const ratios = imageRatioOrder(model.aspect_ratios || []);
    const ratio = ratios.includes(state.config.aspect_ratio)
        ? state.config.aspect_ratio
        : ratios[0] || "";
    const count = Math.min(Math.max(1, Number(el("count").value) || 1), model.max_count || 1);
    el("count").value = String(count);
    state.config = { ...state.config, resolution, aspect_ratio: ratio, count };
    return { resolution, aspect_ratio: ratio, count };
}
export function buildModelMenu() {
    const menu = document.createElement("div");
    menu.className = "menu-pop model-pop";
    menu.hidden = true;
    const render = () => {
        menu.innerHTML = "";
        if (state.mode === "video") {
            const current = state.config?.video_model;
            for (const model of state.config?.video_models || []) {
                menu.appendChild(buildModelItem(model.label, model.id, model.id === current));
            }
            return;
        }
        const current = state.config?.model || "bytedance-seed/seedream-4.5";
        for (const model of state.config?.models || []) {
            menu.appendChild(buildModelItem(model.label, model.id, model.id === current));
        }
    };
    document.body.appendChild(menu);
    state.modelMenu = menu;
    const btn = el("btn-model");
    btn.addEventListener("click", (event) => {
        event.stopPropagation();
        render();
        const rect = btn.getBoundingClientRect();
        menu.style.top = `${rect.bottom + 6}px`;
        menu.style.left = `${rect.left}px`;
        menu.hidden = !menu.hidden;
    });
    document.addEventListener("click", () => {
        menu.hidden = true;
    });
}
export function buildModelItem(label, id, active) {
    const item = document.createElement("button");
    item.className = "menu-item model-item";
    const name = document.createElement("span");
    name.textContent = label;
    const idLabel = document.createElement("span");
    idLabel.className = "model-id";
    idLabel.textContent = id.split("/").pop() || "";
    const mark = document.createElement("span");
    mark.className = "theme-mark";
    mark.innerHTML = icon("check");
    mark.style.visibility = active ? "visible" : "hidden";
    item.append(name, idLabel, mark);
    item.addEventListener("click", () => {
        if (state.modelMenu)
            state.modelMenu.hidden = true;
        applyModel(id);
    });
    return item;
}
export function saveConfig(extra = {}) {
    if (!state.config)
        return;
    const seedRaw = el("seed").value.trim();
    const body = {
        out_dir: state.config?.out_dir || "",
        model: state.config?.model || "",
        resolution: state.config?.resolution || checkedResolution(),
        aspect_ratio: state.config?.aspect_ratio || checkedRatio(),
        count: Number(el("count").value) || 1,
        seed: seedRaw === "" ? 0 : Number(seedRaw) || 0,
        prompt: el("prompt").value,
        theme: currentTheme(),
        mode: state.mode,
        video_model: state.config?.video_model || "",
        video_duration: state.config?.video_duration ?? 5,
        video_resolution: state.config?.video_resolution || "",
        video_aspect_ratio: state.config?.video_aspect_ratio || "",
        video_audio: el("video-audio").checked,
        upscale_tone_match: el("set-tone-match").checked,
        ...extra,
    };
    void api("/api/config", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
    }).catch((error) => {
        setStatus(`Settings not saved: ${error.message}`);
    });
}
export function openSettings() {
    el("set-out-dir").value = state.config?.out_dir || "";
    el("set-tone-match").checked =
        state.config?.upscale_tone_match !== false;
    updateKeyHint(!!state.config?.api_key_set);
    openDialog(el("settings-dialog"));
}
