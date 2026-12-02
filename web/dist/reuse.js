import { applyMode, applyModel, saveConfig } from "./controls.js";
import { closeDetail } from "./detail.js";
import { el, setStatus } from "./dom.js";
import { renderRefs } from "./refs.js";
import { state } from "./state.js";
/** Load an entry's prompt, model, ratio, resolution, seed and refs into the form. */
export function reuseEntry(id) {
    const entry = state.entries.find((item) => item.id === id);
    if (!entry || !state.config)
        return;
    const refs = entry.refs || [];
    const reusable = refs.filter((ref) => ref.url.startsWith("/api/refs/") || /^https?:\/\//.test(ref.url));
    state.refs = reusable.map((ref) => ({ url: ref.url, name: ref.name || "reference" }));
    el("prompt").value = entry.prompt || "";
    el("seed").value = entry.seed ? String(entry.seed) : "";
    const cfg = state.config;
    state.config = {
        ...cfg,
        video_aspect_ratio: entry.aspect_ratio || cfg.video_aspect_ratio,
        video_resolution: entry.resolution || cfg.video_resolution,
        video_duration: entry.duration || cfg.video_duration,
        video_audio: !!entry.audio,
    };
    el("video-audio").checked = !!entry.audio;
    closeDetail();
    const known = !!entry.model && state.config.video_models.some((model) => model.id === entry.model);
    if (known && entry.model) {
        applyModel(entry.model);
    }
    else {
        applyMode({ save: false });
    }
    renderRefs();
    saveConfig();
    const dropped = refs.length - reusable.length;
    const parts = [`Loaded settings from #${entry.id}`];
    if (!known && entry.model)
        parts.push("model no longer available");
    if (dropped > 0)
        parts.push(`${dropped} reference(s) unavailable`);
    setStatus(parts.join(" · "));
    el("prompt").focus();
}
