import { checkedDuration, checkedResolution, videoModelLabel } from "./controls.js";
import { api, el, money, openDialog } from "./dom.js";
import { state } from "./state.js";
import type { Stats } from "./types.js";

export async function loadStats(): Promise<void> {
  try {
    state.stats = await api<Stats>("/api/stats");
  } catch {
    state.stats = null;
  }
  renderSpendButton();
  updateEstimate();
}

export function renderSpendButton(): void {
  const btn = el<HTMLButtonElement>("btn-spend");
  const totals = state.stats?.totals;
  btn.textContent = totals
    ? `${money(totals.today.cost)} today · ${money(totals.month.cost)} this month`
    : "Spending";
}

interface Estimate {
  cost: number;
  samples: number;
}

/** Average cost of recent runs with the same model + resolution, scaled. */
export function estimate(model: string, resolution: string, amount: number): Estimate | null {
  const found = state.stats?.estimates[`video|${model}|${resolution}`];
  if (!found) return null;
  return { cost: found.avg * Math.max(1, amount), samples: found.samples };
}

export function describeEstimate(value: Estimate | null): string {
  return value ? `≈ ${money(value.cost)}` : "";
}

export function updateEstimate(): void {
  const node = el<HTMLSpanElement>("estimate");
  if (!state.config) {
    node.textContent = "";
    return;
  }
  const value = estimate(
    state.config.video_model,
    checkedResolution() || state.config.video_resolution,
    checkedDuration(),
  );
  node.textContent = describeEstimate(value);
  node.title = value
    ? `Estimated from ${Math.min(value.samples, 20)} recent run(s) with this model and resolution`
    : "";
}

export function showSpend(): void {
  const stats = state.stats;
  const totals = el<HTMLDivElement>("spend-totals");
  totals.innerHTML = "";
  const rows = el<HTMLTableSectionElement>("spend-rows");
  rows.innerHTML = "";
  if (stats) {
    const buckets: Array<[string, keyof Stats["totals"]]> = [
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
      if (row.kind !== "video") continue;
      const tr = document.createElement("tr");
      const name = videoModelLabel(row.model);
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
  openDialog(el<HTMLDialogElement>("spend-dialog"));
}
