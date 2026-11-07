import { maxRefs } from "./controls.js";
import { el, formatBytes, openDialog, readFileAsDataUrl, setStatus } from "./dom.js";
import { icon } from "./icons.js";
import { state } from "./state.js";
export function renderRefs() {
    const tiles = el("ref-tiles");
    tiles.innerHTML = "";
    state.refs.forEach((ref, index) => {
        const tile = document.createElement("div");
        tile.className = "ref-tile";
        const img = document.createElement("img");
        img.src = ref.url;
        img.alt = ref.name || "";
        img.loading = "lazy";
        img.decoding = "async";
        img.title = "Click to preview and copy";
        img.addEventListener("click", (event) => {
            event.stopPropagation();
            openRefDialog(ref.url);
        });
        const name = document.createElement("span");
        name.className = "tile-name";
        name.textContent = ref.name || "image";
        const remove = document.createElement("button");
        remove.className = "tile-remove";
        remove.title = "Remove";
        remove.innerHTML = icon("close");
        remove.addEventListener("click", (event) => {
            event.stopPropagation();
            state.refs.splice(index, 1);
            renderRefs();
        });
        tile.append(img, name, remove);
        tiles.appendChild(tile);
    });
    el("ref-hint").hidden = state.refs.length > 0;
    el("ref-count").textContent =
        `${state.refs.length} / ${maxRefs()} used`;
}
export function openRefDialog(url) {
    el("ref-dialog-img").src = url;
    openDialog(el("ref-dialog"));
}
export async function copyRefImage() {
    const img = el("ref-dialog-img");
    const url = img.src;
    try {
        if (url.startsWith("data:")) {
            const res = await fetch(url);
            const blob = await res.blob();
            await navigator.clipboard.write([new ClipboardItem({ [blob.type]: blob })]);
        }
        else {
            await navigator.clipboard.writeText(url);
        }
        setStatus("Image copied — paste it as a reference");
    }
    catch {
        setStatus("Copy failed");
    }
}
export const MAX_REF_DIMENSION = 2048;
export const MAX_REF_FILE_BYTES = 1024 * 1024;
export function dataUrlBytes(url) {
    const comma = url.indexOf(",");
    return comma < 0 ? 0 : Math.floor(((url.length - comma - 1) * 3) / 4);
}
/**
 * Downscale/compress a reference before it is uploaded.  A 6 MB phone photo
 * becomes a few hundred KB, which cuts request size and OpenRouter latency.
 */
export async function optimizeReference(blob, name) {
    if (!blob.type.startsWith("image/")) {
        setStatus(`${name} is not an image`);
        return null;
    }
    try {
        const bitmap = await createImageBitmap(blob);
        const largest = Math.max(bitmap.width, bitmap.height);
        const scale = largest > MAX_REF_DIMENSION ? MAX_REF_DIMENSION / largest : 1;
        if (scale === 1 && blob.size <= MAX_REF_FILE_BYTES) {
            bitmap.close();
            return await readFileAsDataUrl(blob);
        }
        const canvas = document.createElement("canvas");
        canvas.width = Math.max(1, Math.round(bitmap.width * scale));
        canvas.height = Math.max(1, Math.round(bitmap.height * scale));
        const ctx = canvas.getContext("2d");
        if (!ctx) {
            bitmap.close();
            return await readFileAsDataUrl(blob);
        }
        ctx.imageSmoothingEnabled = true;
        ctx.imageSmoothingQuality = "high";
        ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
        bitmap.close();
        let url = canvas.toDataURL("image/webp", 0.9);
        if (!url.startsWith("data:image/webp")) {
            ctx.globalCompositeOperation = "destination-over";
            ctx.fillStyle = "#ffffff";
            ctx.fillRect(0, 0, canvas.width, canvas.height);
            url = canvas.toDataURL("image/jpeg", 0.9);
        }
        return url;
    }
    catch {
        try {
            return await readFileAsDataUrl(blob);
        }
        catch {
            setStatus(`Could not read ${name}`);
            return null;
        }
    }
}
export async function addFiles(files) {
    const max = maxRefs();
    let added = 0;
    let sourceBytes = 0;
    let storedBytes = 0;
    for (const file of Array.from(files)) {
        if (!file.type.startsWith("image/"))
            continue;
        if (state.refs.length >= max) {
            setStatus(`At most ${max} references`);
            break;
        }
        const url = await optimizeReference(file, file.name);
        if (!url)
            continue;
        if (state.refs.length >= max) {
            setStatus(`At most ${max} references`);
            break;
        }
        state.refs.push({ url, name: file.name });
        sourceBytes += file.size;
        storedBytes += dataUrlBytes(url);
        added += 1;
        renderRefs();
    }
    if (added) {
        setStatus(storedBytes < sourceBytes
            ? `Added ${added} reference(s) — ${formatBytes(sourceBytes)} → ${formatBytes(storedBytes)}`
            : `Added ${added} reference(s)`);
    }
}
export async function pasteFromClipboard() {
    try {
        const items = await navigator.clipboard.read();
        const files = [];
        for (const item of items) {
            const type = item.types.find((candidate) => candidate.startsWith("image/"));
            if (!type)
                continue;
            const blob = await item.getType(type);
            files.push(new File([blob], `pasted-${Date.now()}.${type.split("/")[1] || "png"}`, {
                type,
            }));
        }
        if (files.length) {
            await addFiles(files);
        }
        else {
            setStatus("No image in the clipboard");
        }
    }
    catch {
        setStatus("Clipboard read failed — click the box and press Ctrl+V");
    }
}
