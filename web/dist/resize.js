import { el } from "./dom.js";
/**
 * Mouse (and touch/pen) resizing for the prompt box and the side panel.
 * Sizes are remembered in this browser; double-click a handle to reset it.
 * Arrow keys move a focused handle, so it also works without a mouse.
 */
const PROMPT_KEY = "seedream.promptHeight";
const SIDEBAR_KEY = "seedream.sidebarWidth";
const PROMPT_DEFAULT = 120;
const PROMPT_MIN = 80;
const SIDEBAR_MIN = 280;
const KEY_STEP = 20;
function clamp(value, min, max) {
    return Math.round(Math.min(Math.max(value, min), Math.max(min, max)));
}
function readSize(key) {
    try {
        const value = Number(localStorage.getItem(key));
        return Number.isFinite(value) && value > 0 ? value : null;
    }
    catch {
        return null;
    }
}
function writeSize(key, value) {
    try {
        if (value === null)
            localStorage.removeItem(key);
        else
            localStorage.setItem(key, String(value));
    }
    catch {
        // Private mode or storage disabled: the size just isn't remembered.
    }
}
/** Wire pointer dragging, double-click reset and arrow keys onto a handle. */
function makeHandle(options) {
    const { handle, axis, start, apply, reset, keys } = options;
    const bodyClass = axis === "x" ? "resizing-x" : "resizing-y";
    handle.addEventListener("pointerdown", (event) => {
        if (event.button !== 0)
            return;
        event.preventDefault();
        const origin = axis === "x" ? event.clientX : event.clientY;
        const initial = start();
        handle.setPointerCapture(event.pointerId);
        handle.classList.add("dragging");
        document.body.classList.add(bodyClass);
        const move = (moveEvent) => {
            const now = axis === "x" ? moveEvent.clientX : moveEvent.clientY;
            apply(initial + now - origin);
        };
        const end = () => {
            handle.classList.remove("dragging");
            document.body.classList.remove(bodyClass);
            handle.removeEventListener("pointermove", move);
            handle.removeEventListener("pointerup", end);
            handle.removeEventListener("pointercancel", end);
        };
        handle.addEventListener("pointermove", move);
        handle.addEventListener("pointerup", end);
        handle.addEventListener("pointercancel", end);
    });
    handle.addEventListener("dblclick", reset);
    handle.addEventListener("keydown", (event) => {
        const [smaller, larger] = keys;
        if (event.key !== smaller && event.key !== larger)
            return;
        event.preventDefault();
        apply(start() + (event.key === larger ? KEY_STEP : -KEY_STEP));
    });
}
function initPromptResize() {
    const prompt = el("prompt");
    const grip = el("prompt-grip");
    const maxHeight = () => Math.max(PROMPT_MIN, window.innerHeight * 0.75);
    const apply = (height) => {
        const value = clamp(height, PROMPT_MIN, maxHeight());
        prompt.style.height = `${value}px`;
        writeSize(PROMPT_KEY, value);
    };
    const saved = readSize(PROMPT_KEY);
    if (saved)
        prompt.style.height = `${clamp(saved, PROMPT_MIN, maxHeight())}px`;
    makeHandle({
        handle: grip,
        axis: "y",
        start: () => prompt.getBoundingClientRect().height,
        apply,
        reset: () => {
            prompt.style.height = `${PROMPT_DEFAULT}px`;
            writeSize(PROMPT_KEY, null);
        },
        keys: ["ArrowUp", "ArrowDown"],
    });
    // The browser's own corner grip still works; remember what it sets too.
    prompt.addEventListener("mouseup", () => {
        const height = Math.round(prompt.getBoundingClientRect().height);
        if (prompt.style.height && height !== readSize(PROMPT_KEY))
            writeSize(PROMPT_KEY, height);
    });
}
function initSidebarResize() {
    const layout = document.querySelector(".layout");
    const sidebar = document.querySelector(".sidebar");
    const handle = document.getElementById("sidebar-resizer");
    if (!layout || !sidebar || !handle)
        return;
    const maxWidth = () => Math.min(760, window.innerWidth * 0.6);
    const set = (width) => {
        const value = clamp(width, SIDEBAR_MIN, maxWidth());
        layout.style.setProperty("--sidebar-w", `${value}px`);
        return value;
    };
    const saved = readSize(SIDEBAR_KEY);
    if (saved)
        set(saved);
    makeHandle({
        handle,
        axis: "x",
        start: () => sidebar.getBoundingClientRect().width,
        apply: (width) => writeSize(SIDEBAR_KEY, set(width)),
        reset: () => {
            layout.style.removeProperty("--sidebar-w");
            writeSize(SIDEBAR_KEY, null);
        },
        keys: ["ArrowLeft", "ArrowRight"],
    });
    // Keep a saved width valid when the window gets smaller.
    window.addEventListener("resize", () => {
        const current = readSize(SIDEBAR_KEY);
        if (current)
            set(current);
    });
}
export function initResizing() {
    initPromptResize();
    initSidebarResize();
}
