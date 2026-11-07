export function el(id) {
    return document.getElementById(id);
}
export function $(selector, root = document) {
    return root.querySelector(selector);
}
export async function api(path, init) {
    const res = await fetch(path, init);
    let data = null;
    try {
        data = await res.json();
    }
    catch {
        data = null;
    }
    if (!res.ok) {
        const message = data && typeof data === "object" && "error" in data
            ? String(data.error)
            : `${res.status} ${res.statusText}`;
        throw new Error(message);
    }
    return data;
}
export function openDialog(dialog) {
    if (typeof dialog.showModal === "function") {
        dialog.showModal();
    }
    else {
        dialog.setAttribute("open", "");
    }
}
export function closeDialog(dialog) {
    if (typeof dialog.close === "function") {
        dialog.close();
    }
    else {
        dialog.removeAttribute("open");
    }
}
export function formatBytes(value) {
    if (value < 1024)
        return `${value} B`;
    if (value < 1024 * 1024)
        return `${(value / 1024).toFixed(0)} KB`;
    return `${(value / (1024 * 1024)).toFixed(1)} MB`;
}
export function readFileAsDataUrl(blob) {
    return new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result));
        reader.onerror = () => reject(reader.error);
        reader.readAsDataURL(blob);
    });
}
export function setStatus(text) {
    el("status").textContent = text;
}
export function sendJson(path, body, method = "POST") {
    return api(path, {
        method,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
    });
}
export function money(value) {
    if (!value)
        return "$0.00";
    return value < 0.01 ? `$${value.toFixed(4)}` : `$${value.toFixed(2)}`;
}
