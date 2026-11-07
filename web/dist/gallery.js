import { modelLabel, videoModelLabel } from "./controls.js";
import { closeDetail, showDetail, showFailedDetail } from "./detail.js";
import { $, api, el, sendJson, setStatus } from "./dom.js";
import { icon } from "./icons.js";
import { upscaleImage } from "./jobs.js";
import { reuseEntry } from "./reuse.js";
import { state } from "./state.js";
export function fmtMeta(entry) {
    const parts = [];
    if ("duration" in entry && entry.duration) {
        parts.push(`${entry.duration}s`);
    }
    if ("elapsed" in entry && entry.elapsed != null) {
        parts.push(`${entry.elapsed.toFixed(1)}s`);
    }
    if ("cost" in entry && entry.cost) {
        parts.push(`$${entry.cost.toFixed(4)}`);
    }
    return parts.join(" · ");
}
export async function loadHistory() {
    const history = await api("/api/history");
    state.entries = history.slice().reverse();
}
function modeEntries() {
    const video = state.mode === "video";
    return state.entries.filter((entry) => isVideoEntry(entry) === video);
}
export function filtersActive() {
    const { query, model, favoritesOnly } = state.filters;
    return !!query.trim() || !!model || favoritesOnly;
}
export function visibleEntries() {
    const { model, favoritesOnly } = state.filters;
    const terms = state.filters.query.toLowerCase().split(/\s+/).filter(Boolean);
    return modeEntries().filter((entry) => {
        if (favoritesOnly && !entry.favorite)
            return false;
        if (model && entry.model !== model)
            return false;
        if (terms.length) {
            const haystack = `${entry.prompt || ""} ${entryLabel(entry)}`.toLowerCase();
            if (!terms.every((term) => haystack.includes(term)))
                return false;
        }
        return true;
    });
}
/** Keep the model filter's options in sync with the models in this mode. */
export function renderFilters() {
    const select = el("filter-model");
    const models = Array.from(new Set(modeEntries().map((entry) => entry.model).filter((id) => !!id)));
    const key = `${state.mode}|${models.join(",")}`;
    if (select.dataset.key !== key) {
        select.dataset.key = key;
        select.innerHTML = "";
        const all = document.createElement("option");
        all.value = "";
        all.textContent = "All models";
        select.appendChild(all);
        for (const id of models) {
            const option = document.createElement("option");
            option.value = id;
            option.textContent = state.mode === "video" ? videoModelLabel(id) : modelLabel(id);
            select.appendChild(option);
        }
    }
    if (state.filters.model && !models.includes(state.filters.model)) {
        state.filters.model = "";
    }
    select.value = state.filters.model;
    const fav = el("filter-fav");
    fav.setAttribute("aria-pressed", String(state.filters.favoritesOnly));
    fav.innerHTML = icon(state.filters.favoritesOnly ? "starFilled" : "star");
    fav.append(document.createTextNode("Favorites"));
}
export function clearFilters() {
    state.filters = { query: "", model: "", favoritesOnly: false };
    el("filter-query").value = "";
    renderGallery();
}
export async function toggleFavorite(id) {
    const entry = state.entries.find((item) => item.id === id);
    if (!entry)
        return;
    try {
        const { entry: updated } = await sendJson(`/api/history/${id}`, { favorite: !entry.favorite });
        state.entries = state.entries.map((item) => (item.id === id ? updated : item));
        renderGallery();
        if (state.detailId === id)
            showDetail(id);
    }
    catch (error) {
        setStatus(`Could not update favorite: ${error.message}`);
    }
}
export function renderGallery() {
    const grid = el("gallery");
    grid.innerHTML = "";
    const pending = state.pending.filter((item) => item.kind === state.mode);
    const failed = state.failed.filter((item) => item.kind === state.mode);
    const entries = visibleEntries();
    for (const item of pending) {
        grid.appendChild(item.placeholder);
    }
    for (const item of failed) {
        grid.appendChild(buildFailedCard(item));
    }
    for (const entry of entries) {
        grid.appendChild(buildCard(entry));
    }
    renderFilters();
    const isEmpty = pending.length === 0 && failed.length === 0 && entries.length === 0;
    el("empty-state").hidden = !isEmpty;
    const filtered = filtersActive() && modeEntries().length > 0;
    const emptyTitle = $("#empty-state p");
    if (emptyTitle) {
        emptyTitle.textContent = filtered
            ? `No ${state.mode} generations match these filters.`
            : `No ${state.mode} generations yet.`;
    }
    el("empty-hint").textContent = filtered
        ? "Clear the search, model or favorites filter to see everything."
        : "Write a prompt and press Generate.";
}
export function parseAspect(value) {
    if (!value)
        return null;
    const match = value.match(/^(\d+(?:\.\d+)?)\s*[:/]\s*(\d+(?:\.\d+)?)$/);
    if (!match)
        return null;
    const w = parseFloat(match[1]);
    const h = parseFloat(match[2]);
    if (!w || !h)
        return null;
    return { w, h };
}
export function isVideoEntry(entry) {
    if ("kind" in entry && entry.kind)
        return entry.kind === "video";
    if ("media" in entry)
        return (entry.media || "").startsWith("video/");
    return false;
}
export function entryLabel(entry) {
    if (entry.upscale)
        return "Upscaled 4K";
    if (isVideoEntry(entry))
        return entry.model ? videoModelLabel(entry.model) : "Video";
    return entry.model ? modelLabel(entry.model) : "Seedream v4.5";
}
export function buildCard(entry) {
    const card = document.createElement("div");
    card.className = "card" + (state.selected.has(entry.id) ? " selected" : "");
    card.dataset.id = String(entry.id);
    const imgWrap = document.createElement("div");
    imgWrap.className = "card-image";
    const aspect = parseAspect(entry.aspect_ratio);
    if (aspect) {
        imgWrap.style.aspectRatio = `${aspect.w} / ${aspect.h}`;
    }
    if (isVideoEntry(entry)) {
        const video = document.createElement("video");
        video.src = `/api/files/h/${entry.id}`;
        video.poster = `/api/thumbs/h/${entry.id}`;
        video.muted = true;
        video.loop = true;
        video.playsInline = true;
        video.preload = "none";
        video.draggable = false;
        const badge = document.createElement("span");
        badge.className = "video-badge";
        badge.innerHTML = icon("play");
        badge.append(document.createTextNode(entry.duration ? ` ${entry.duration}s` : " video"));
        imgWrap.append(video, badge);
        card.addEventListener("mouseenter", () => void video.play().catch(() => undefined));
        card.addEventListener("mouseleave", () => {
            video.pause();
            video.currentTime = 0;
        });
    }
    else {
        const img = document.createElement("img");
        img.alt = "";
        img.draggable = false;
        img.loading = "lazy";
        img.decoding = "async";
        img.addEventListener("error", () => {
            if (img.dataset.fallback === "1")
                return;
            img.dataset.fallback = "1";
            img.src = `/api/files/h/${entry.id}`;
        });
        if (!aspect) {
            img.addEventListener("load", () => {
                if (img.naturalWidth && img.naturalHeight) {
                    imgWrap.style.aspectRatio = `${img.naturalWidth} / ${img.naturalHeight}`;
                }
            });
        }
        img.src = `/api/thumbs/h/${entry.id}`;
        imgWrap.appendChild(img);
    }
    const check = document.createElement("button");
    check.className = "overlay-check card-overlay sel-check";
    check.title = "Select";
    check.innerHTML = icon("check");
    check.addEventListener("click", (event) => {
        event.stopPropagation();
        toggleSelect(entry.id);
    });
    imgWrap.appendChild(check);
    const pill = document.createElement("div");
    pill.className = "overlay-pill card-overlay";
    const pillButtons = [
        pillBtn("copy", "Copy image", () => void copyImage(entry.id)),
        pillBtn("download", "Download", () => download(entry.id)),
        pillBtn("prompt", "Copy prompt", () => void copyPrompt(entry)),
    ];
    if (!isVideoEntry(entry) && !entry.upscale) {
        pillButtons.push(pillBtn("upscale", "Upscale to 4K", () => void upscaleImage(entry.id)));
    }
    if (!entry.upscale) {
        pillButtons.push(pillBtn("reuse", "Reuse settings", () => reuseEntry(entry.id)));
    }
    const star = pillBtn(entry.favorite ? "starFilled" : "star", entry.favorite ? "Remove from favorites" : "Add to favorites", () => void toggleFavorite(entry.id));
    star.classList.toggle("is-on", !!entry.favorite);
    pillButtons.unshift(star);
    pillButtons.push(pillBtn("trash", "Delete", () => void deleteEntry(entry.id)));
    if (entry.favorite) {
        const badge = document.createElement("span");
        badge.className = "fav-badge";
        badge.innerHTML = icon("starFilled");
        imgWrap.appendChild(badge);
    }
    pill.append(...pillButtons);
    imgWrap.appendChild(pill);
    const footer = document.createElement("div");
    footer.className = "card-footer";
    const title = document.createElement("div");
    title.className = "card-title";
    title.textContent = entryLabel(entry);
    const meta = document.createElement("div");
    meta.className = "card-meta";
    meta.textContent = fmtMeta(entry);
    footer.append(title, meta);
    card.append(imgWrap, footer);
    card.addEventListener("click", () => {
        if (state.selected.size > 0) {
            toggleSelect(entry.id);
        }
        else {
            showDetail(entry.id);
        }
    });
    return card;
}
export function buildFailedCard(failed) {
    const card = document.createElement("div");
    card.className = "card";
    const imgWrap = document.createElement("div");
    imgWrap.className = "card-image failed";
    const pill = document.createElement("div");
    pill.className = "overlay-pill card-overlay";
    pill.append(pillBtn("trash", "Delete", () => removeFailed(failed.id)));
    imgWrap.appendChild(pill);
    const footer = document.createElement("div");
    footer.className = "card-footer";
    const title = document.createElement("div");
    title.className = "card-title";
    title.textContent = "Failed";
    const meta = document.createElement("div");
    meta.className = "card-meta";
    meta.textContent = failed.message
        ? failed.message.length > 100
            ? `${failed.message.slice(0, 100)}…`
            : failed.message
        : "Generation failed";
    footer.append(title, meta);
    card.append(imgWrap, footer);
    card.addEventListener("click", () => showFailedDetail(failed));
    return card;
}
export function removeFailed(id) {
    state.failed = state.failed.filter((failed) => failed.id !== id);
    if (state.failedDetail?.id === id) {
        closeDetail();
    }
    renderGallery();
}
export function pillBtn(name, tooltip, onClick) {
    const btn = document.createElement("button");
    btn.className = "pill-btn";
    btn.title = tooltip;
    btn.innerHTML = icon(name);
    btn.addEventListener("click", (event) => {
        event.stopPropagation();
        onClick();
    });
    return btn;
}
export function toggleSelect(id) {
    if (state.selected.has(id)) {
        state.selected.delete(id);
    }
    else {
        state.selected.add(id);
    }
    const card = $(`#gallery .card[data-id="${id}"]`);
    if (card) {
        card.classList.toggle("selected", state.selected.has(id));
    }
    renderToolbar();
}
export function renderToolbar() {
    const toolbar = el("select-toolbar");
    const hasSelection = state.selected.size > 0;
    toolbar.hidden = !hasSelection;
    el("select-count").textContent = `${state.selected.size} selected`;
}
export async function copyImage(id) {
    try {
        const res = await fetch(`/api/files/h/${id}`);
        const blob = await res.blob();
        await navigator.clipboard.write([new ClipboardItem({ [blob.type]: blob })]);
        setStatus("Image copied");
    }
    catch {
        download(id);
    }
}
export function download(id) {
    const anchor = document.createElement("a");
    anchor.href = `/api/files/h/${id}?dl`;
    anchor.download = "";
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
}
export async function copyPrompt(entry) {
    if (!entry.prompt)
        return;
    await navigator.clipboard.writeText(entry.prompt);
    setStatus("Prompt copied");
}
export async function deleteEntry(id) {
    await api(`/api/history/${id}`, { method: "DELETE" });
    state.entries = state.entries.filter((entry) => entry.id !== id);
    state.selected.delete(id);
    if (state.detailId === id)
        closeDetail();
    renderGallery();
    renderToolbar();
}
export async function deleteSelected() {
    const ids = Array.from(state.selected);
    if (ids.length === 0)
        return;
    await api(`/api/history?ids=${ids.join(",")}`, {
        method: "DELETE",
    });
    state.entries = state.entries.filter((entry) => !state.selected.has(entry.id));
    state.selected.clear();
    if (state.detailId !== null && !state.entries.some((e) => e.id === state.detailId)) {
        closeDetail();
    }
    renderGallery();
    renderToolbar();
}
export async function clearGallery() {
    if (!window.confirm("Clear the whole gallery?\n\nThis removes every entry, its prompt and its settings " +
        "from the gallery and cannot be undone. The image and video files stay in the output folder.")) {
        return;
    }
    await api("/api/history", { method: "DELETE" });
    state.entries = [];
    state.selected.clear();
    state.failed = [];
    closeDetail();
    renderGallery();
    renderToolbar();
}
