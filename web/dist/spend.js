import { checkedDuration, checkedResolution, modelLabel, videoModelLabel } from "./controls.js";
import { api, el, money, openDialog } from "./dom.js";
import { state } from "./state.js";
export async function loadStats() {
    try {
        state.stats = await api("/api/stats");
    }
    catch {
        state.stats = null;
    }
    renderSpendButton();
    updateEstimate();
}
export function renderSpendButton() {
    const btn = el("btn-spend");
    const totals = state.stats?.totals;
    btn.textContent = totals
        ? `${money(totals.today.cost)} today · ${money(totals.month.cost)} this month`
        : "Spending";
}
/** Average cost of recent runs with the same model + resolution, scaled. */
export function estimate(kind, model, resolution, amount, upscale = false) {
    const key = kind === "video"
        ? `video|${model}|${resolution}`
        : `image|${model}|${resolution}|${upscale ? "upscale" : ""}`;
    const found = state.stats?.estimates[key];
    if (!found)
        return null;
    return { cost: found.avg * Math.max(1, amount), samples: found.samples };
}
export function describeEstimate(value) {
    return value ? `≈ ${money(value.cost)}` : "";
}
export function updateEstimate() {
    const node = el("estimate");
    if (!state.config) {
        node.textContent = "";
        return;
    }
    const video = state.mode === "video";
    const value = video
        ? estimate("video", state.config.video_model, checkedResolution() || state.config.video_resolution, checkedDuration())
        : estimate("image", state.config.model, checkedResolution() || state.config.resolution, Number(el("count").value) || 1);
    node.textContent = describeEstimate(value);
    node.title = value
        ? `Estimated from ${Math.min(value.samples, 20)} recent run(s) with this model and resolution`
        : "";
}
export function showSpend() {
    const stats = state.stats;
    const totals = el("spend-totals");
    totals.innerHTML = "";
    const rows = el("spend-rows");
    rows.innerHTML = "";
    if (stats) {
        const buckets = [
            ["Today", "today"],
            ["This month", "month"],
            ["All time", "all"],
        ];
        for (const [label, key] of buckets) {
            const box = document.createElement("div");
            box.className = "spend-total";
            const amount = document.createElement("strong");
            amount.textContent = money(stats.totals[key].cost);
            const caption = document.createElement("span");
            caption.className = "muted";
            caption.textContent = `${label} · ${stats.totals[key].count} run(s)`;
            box.append(amount, caption);
            totals.appendChild(box);
        }
        for (const row of stats.by_model) {
            const tr = document.createElement("tr");
            const name = row.kind === "video" ? videoModelLabel(row.model) : modelLabel(row.model);
            for (const text of [name, String(row.count), money(row.cost)]) {
                const td = document.createElement("td");
                td.textContent = text;
                tr.appendChild(td);
            }
            rows.appendChild(tr);
        }
    }
    if (!stats || stats.by_model.length === 0) {
        const tr = document.createElement("tr");
        const td = document.createElement("td");
        td.colSpan = 3;
        td.className = "muted";
        td.textContent = "No paid runs recorded yet.";
        tr.appendChild(td);
        rows.appendChild(tr);
    }
    openDialog(el("spend-dialog"));
}
