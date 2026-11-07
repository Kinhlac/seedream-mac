import { applyMode, buildModelMenu, buildThemeMenu, loadConfig, openSettings, saveConfig, updateKeyHint } from "./controls.js";
import { closeDetail } from "./detail.js";
import { closeDialog, el, openDialog, setStatus } from "./dom.js";
import { clearGallery, copyImage, deleteEntry, deleteSelected, download, loadHistory, removeFailed, renderGallery, renderToolbar, toggleFavorite } from "./gallery.js";
import type { IconName } from "./icons.js";
import { icon } from "./icons.js";
import { generate, openUpscalePicker, resumeRunningJobs, upscaleFile, upscaleImage } from "./jobs.js";
import { buildPromptsMenu, loadPresets } from "./prompts.js";
import { addFiles, copyRefImage, pasteFromClipboard, renderRefs } from "./refs.js";
import { reuseEntry } from "./reuse.js";
import { loadStats, showSpend, updateEstimate } from "./spend.js";
import { state } from "./state.js";

export function buildMenu(): void {
  const menu = document.createElement("div");
  menu.className = "menu-pop";
  menu.hidden = true;
  const items: Array<[string, () => void]> = [
    ["Settings…", openSettings],
    ["Upscale image…", openUpscalePicker],
    ["Clear gallery", () => void clearGallery()],
    ["Copy output folder path", copyOutDir],
    ["View logs…", showLogs],
  ];
  for (const [label, action] of items) {
    const item = document.createElement("button");
    item.className = "menu-item";
    item.textContent = label;
    item.addEventListener("click", () => {
      menu.hidden = true;
      action();
    });
    menu.appendChild(item);
  }
  document.body.appendChild(menu);
  const btn = el<HTMLButtonElement>("btn-menu");
  btn.addEventListener("click", (event) => {
    event.stopPropagation();
    const rect = btn.getBoundingClientRect();
    menu.style.top = `${rect.bottom + 6}px`;
    menu.style.left = `${rect.right - 180}px`;
    menu.hidden = !menu.hidden;
  });
  document.addEventListener("click", () => {
    menu.hidden = true;
  });
}

export function showLogs(): void {
  el<HTMLElement>("log-view").textContent =
    state.logs.length ? state.logs.join("\n") : "No logs yet.";
  openDialog(el<HTMLDialogElement>("logs-dialog"));
}

export async function copyOutDir(): Promise<void> {
  const outDir = state.config?.out_dir || "";
  if (!outDir) {
    setStatus("No output directory set");
    return;
  }
  await navigator.clipboard.writeText(outDir);
  setStatus("Output folder path copied");
}

export function wireEvents(): void {
  document.querySelectorAll<HTMLButtonElement>(".mode-btn").forEach((btn) => {
    btn.addEventListener("click", () => applyMode(btn.dataset.mode || "image"));
  });

  el<HTMLInputElement>("video-audio").addEventListener("change", (event) => {
    if (state.config) {
      state.config = {
        ...state.config,
        video_audio: (event.target as HTMLInputElement).checked,
      };
    }
    saveConfig();
  });

  el<HTMLButtonElement>("btn-generate").addEventListener("click", () => void generate());

  el<HTMLTextAreaElement>("prompt").addEventListener("keydown", (event) => {
    if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
      event.preventDefault();
      void generate();
    }
  });

  el<HTMLButtonElement>("btn-add-ref").addEventListener("click", () =>
    el<HTMLInputElement>("ref-file-input").click(),
  );
  el<HTMLButtonElement>("btn-paste-ref").addEventListener("click", () => {
    void pasteFromClipboard();
  });
  el<HTMLInputElement>("ref-file-input").addEventListener("change", (event) => {
    const input = event.target as HTMLInputElement;
    if (input.files) void addFiles(input.files);
    input.value = "";
  });
  el<HTMLInputElement>("upscale-file-input").addEventListener("change", (event) => {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    if (file) void upscaleFile(file);
    input.value = "";
  });
  el<HTMLButtonElement>("btn-clear-refs").addEventListener("click", () => {
    state.refs = [];
    renderRefs();
  });

  const refbox = el<HTMLDivElement>("refbox");
  refbox.addEventListener("dragover", (event) => {
    event.preventDefault();
    refbox.classList.add("drop-active");
  });
  refbox.addEventListener("dragleave", () => refbox.classList.remove("drop-active"));
  refbox.addEventListener("drop", (event) => {
    event.preventDefault();
    refbox.classList.remove("drop-active");
    if (event.dataTransfer?.files.length) void addFiles(event.dataTransfer.files);
  });
  refbox.addEventListener("click", () => el<HTMLInputElement>("ref-file-input").click());

  document.addEventListener("paste", (event) => {
    const target = event.target as HTMLElement | null;
    if (
      target instanceof HTMLInputElement ||
      target instanceof HTMLTextAreaElement
    ) {
      return;
    }
    const items = event.clipboardData?.items;
    if (!items) return;
    const files: File[] = [];
    for (const item of Array.from(items)) {
      if (item.kind === "file" && item.type.startsWith("image/")) {
        const file = item.getAsFile();
        if (file) files.push(file);
      }
    }
    if (files.length) {
      event.preventDefault();
      void addFiles(files);
    }
  });

  let searchTimer = 0;
  el<HTMLInputElement>("filter-query").addEventListener("input", (event) => {
    const value = (event.target as HTMLInputElement).value;
    window.clearTimeout(searchTimer);
    searchTimer = window.setTimeout(() => {
      state.filters = { ...state.filters, query: value };
      renderGallery();
    }, 120);
  });
  el<HTMLSelectElement>("filter-model").addEventListener("change", (event) => {
    state.filters = { ...state.filters, model: (event.target as HTMLSelectElement).value };
    renderGallery();
  });
  el<HTMLButtonElement>("filter-fav").addEventListener("click", () => {
    state.filters = { ...state.filters, favoritesOnly: !state.filters.favoritesOnly };
    renderGallery();
  });
  el<HTMLButtonElement>("btn-spend").addEventListener("click", showSpend);
  el<HTMLButtonElement>("spend-close").addEventListener("click", () =>
    closeDialog(el<HTMLDialogElement>("spend-dialog")),
  );
  el<HTMLInputElement>("count").addEventListener("input", updateEstimate);

  el<HTMLButtonElement>("btn-history").addEventListener("click", showLogs);
  el<HTMLButtonElement>("btn-share").addEventListener("click", () => void copyOutDir());

  el<HTMLButtonElement>("btn-download-selected").addEventListener("click", () => {
    const ids = Array.from(state.selected);
    ids.forEach((id, index) => window.setTimeout(() => download(id), index * 300));
  });
  el<HTMLButtonElement>("btn-copy-prompts").addEventListener("click", () => {
    const prompts = state.entries
      .filter((entry) => state.selected.has(entry.id) && entry.prompt)
      .map((entry) => entry.prompt);
    if (prompts.length) {
      void navigator.clipboard.writeText(prompts.join("\n\n"));
      setStatus("Prompts copied");
    }
  });
  el<HTMLButtonElement>("btn-delete-selected").addEventListener("click", () => {
    void deleteSelected();
  });

  el<HTMLButtonElement>("d-close").addEventListener("click", closeDetail);
  el<HTMLElement>("detail").addEventListener("click", (event) => {
    if (event.target === el<HTMLElement>("detail")) closeDetail();
  });
  el<HTMLButtonElement>("d-download").addEventListener("click", () => {
    if (state.detailId !== null) download(state.detailId);
  });
  el<HTMLButtonElement>("d-copy").addEventListener("click", () => {
    if (state.detailId !== null) void copyImage(state.detailId);
  });
  el<HTMLButtonElement>("d-upscale").addEventListener("click", () => {
    if (state.detailId !== null) void upscaleImage(state.detailId);
  });
  el<HTMLButtonElement>("d-fav").addEventListener("click", () => {
    if (state.detailId !== null) void toggleFavorite(state.detailId);
  });
  el<HTMLButtonElement>("d-reuse").addEventListener("click", () => {
    if (state.detailId !== null) reuseEntry(state.detailId);
  });
  el<HTMLButtonElement>("d-delete").addEventListener("click", () => {
    if (state.detailId !== null) {
      void deleteEntry(state.detailId);
    } else if (state.failedDetail) {
      removeFailed(state.failedDetail.id);
    }
  });
  el<HTMLDivElement>("d-image-wrap").addEventListener("click", () => {
    if (state.detailId !== null) window.open(`/api/files/h/${state.detailId}`, "_blank");
  });

  const settingsForm = el<HTMLFormElement>("settings-form");
  settingsForm.addEventListener("submit", (event) => {
    event.preventDefault();
    const key = el<HTMLInputElement>("set-api-key").value.trim();
    state.config = {
      ...state.config!,
      out_dir: el<HTMLInputElement>("set-out-dir").value.trim(),
      upscale_tone_match: el<HTMLInputElement>("set-tone-match").checked,
      api_key_set: state.config?.api_key_set || !!key,
    };
    saveConfig(key ? { api_key: key } : {});
    updateKeyHint(!!state.config?.api_key_set);
    closeDialog(el<HTMLDialogElement>("settings-dialog"));
    setStatus(key ? "API key saved" : "Settings saved");
  });
  el<HTMLButtonElement>("set-cancel").addEventListener("click", () =>
    closeDialog(el<HTMLDialogElement>("settings-dialog")),
  );
  el<HTMLInputElement>("set-show-key").addEventListener("change", (event) => {
    const input = el<HTMLInputElement>("set-api-key");
    input.type = (event.target as HTMLInputElement).checked ? "text" : "password";
  });
  el<HTMLButtonElement>("logs-close").addEventListener("click", () =>
    closeDialog(el<HTMLDialogElement>("logs-dialog")),
  );

  el<HTMLButtonElement>("ref-dialog-copy").addEventListener("click", () => {
    void copyRefImage();
  });
  el<HTMLButtonElement>("ref-dialog-close").addEventListener("click", () =>
    closeDialog(el<HTMLDialogElement>("ref-dialog")),
  );

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !el<HTMLElement>("detail").hidden) {
      closeDetail();
    }
  });
}

export function setHeaderIcons(): void {
  const targets: Array<[string, IconName]> = [
    ["btn-theme", "palette"],
    ["btn-history", "clock"],
    ["btn-share", "share"],
    ["btn-menu", "menu"],
    ["d-fav", "star"],
    ["d-reuse", "reuse"],
    ["d-copy", "copy"],
    ["d-download", "download"],
    ["d-upscale", "upscale"],
    ["d-delete", "trash"],
    ["d-close", "close"],
    ["generate-icon", "sparkle"],
  ];
  for (const [id, name] of targets) {
    const node = document.getElementById(id);
    if (node) node.innerHTML = icon(name);
  }
}

export async function init(): Promise<void> {
  setHeaderIcons();
  wireEvents();
  buildMenu();
  buildThemeMenu();
  buildModelMenu();
  buildPromptsMenu();
  try {
    await Promise.all([loadConfig(), loadHistory(), loadPresets()]);
  } catch (error) {
    setStatus(`Could not load settings: ${(error as Error).message}`);
  }
  renderGallery();
  renderToolbar();
  await Promise.all([loadStats(), resumeRunningJobs()]);
}

void init();
