import { modelLabel, videoModelLabel } from "./controls.js";
import { el } from "./dom.js";
import { icon } from "./icons.js";
import { entryLabel, isVideoEntry } from "./gallery.js";
import { state } from "./state.js";
import type { FailedCard } from "./types.js";

export function showDetail(id: number): void {
  const entry = state.entries.find((item) => item.id === id);
  if (!entry) return;
  state.detailId = id;
  const panel = el<HTMLElement>("detail");
  panel.hidden = false;
  el<HTMLSpanElement>("d-title").textContent = entryLabel(entry);
  el<HTMLButtonElement>("d-upscale").hidden =
    isVideoEntry(entry) || !!entry.upscale;
  el<HTMLButtonElement>("d-reuse").hidden = !!entry.upscale;
  const fav = el<HTMLButtonElement>("d-fav");
  fav.hidden = false;
  fav.innerHTML = icon(entry.favorite ? "starFilled" : "star");
  fav.classList.toggle("is-on", !!entry.favorite);
  fav.title = entry.favorite ? "Remove from favorites" : "Add to favorites";

  const chips = el<HTMLDivElement>("d-chips");
  chips.innerHTML = "";
  const parts: string[] = [];
  if (entry.duration) parts.push(`${entry.duration}s`);
  if (entry.elapsed != null) parts.push(`${entry.elapsed.toFixed(1)}s`);
  if (entry.cost) parts.push(`$${entry.cost.toFixed(4)}`);
  if (entry.aspect_ratio) parts.push(entry.aspect_ratio);
  if (entry.resolution) parts.push(entry.resolution);
  if (entry.seed) parts.push(`seed ${entry.seed}`);
  if (entry.output_size) {
    parts.push(`${entry.output_size[0]}×${entry.output_size[1]}`);
  }
  if (entry.upscaled_from) parts.push(`from #${entry.upscaled_from}`);
  if (entry.tone_match) {
    parts.push(
      (entry.upscale_prompt_version || 0) >= 3
        ? "tone/detail matched"
        : "tone matched",
    );
  }
  if (entry.upscale_prompt_version) {
    parts.push(`upscale v${entry.upscale_prompt_version}`);
  }
  if (entry.model) {
    parts.push(isVideoEntry(entry) ? videoModelLabel(entry.model) : modelLabel(entry.model));
  }
  if (isVideoEntry(entry) && entry.audio) parts.push("audio");
  for (const text of parts) {
    const chip = document.createElement("span");
    chip.className = "chip";
    chip.textContent = text;
    chips.appendChild(chip);
  }

  const video = el<HTMLVideoElement>("d-video");
  const image = el<HTMLImageElement>("d-image");
  if (isVideoEntry(entry)) {
    image.hidden = true;
    image.removeAttribute("src");
    video.hidden = false;
    video.src = `/api/files/h/${entry.id}`;
    void video.play().catch(() => undefined);
  } else {
    video.pause();
    video.hidden = true;
    video.removeAttribute("src");
    image.hidden = false;
    image.src = `/api/files/h/${entry.id}`;
  }
  el<HTMLDivElement>("d-image-wrap").hidden = false;

  el<HTMLDivElement>("d-prompt").textContent = entry.prompt || "";

  const refs = el<HTMLDivElement>("d-refs");
  refs.innerHTML = "";
  const refItems = entry.refs || [];
  if (refItems.length === 0) {
    const chip = document.createElement("span");
    chip.className = "chip";
    chip.textContent = "No reference images";
    refs.appendChild(chip);
  } else {
    refItems.forEach((ref, index) => {
      const holder = document.createElement("div");
      holder.className = "ref-thumb";
      const thumb = document.createElement("img");
      thumb.src = ref.url;
      thumb.alt = ref.name || "";
      thumb.loading = "lazy";
      thumb.decoding = "async";
      const caption = document.createElement("span");
      if (isVideoEntry(entry)) {
        caption.textContent =
          index === 0 ? "FIRST FRAME" : index === 1 ? "LAST FRAME" : `REF-${index}`;
      } else {
        caption.textContent = index === 0 ? "SOURCE" : `REF-${index}`;
      }
      holder.append(thumb, caption);
      refs.appendChild(holder);
    });
  }

  el<HTMLDivElement>("d-time").textContent = entry.time || "";
}

export function showFailedDetail(failed: FailedCard): void {
  state.detailId = null;
  state.failedDetail = failed;
  const panel = el<HTMLElement>("detail");
  panel.hidden = false;
  el<HTMLDivElement>("d-chips").innerHTML = "";
  el<HTMLDivElement>("d-image-wrap").hidden = true;
  el<HTMLButtonElement>("d-upscale").hidden = true;
  el<HTMLButtonElement>("d-reuse").hidden = true;
  el<HTMLButtonElement>("d-fav").hidden = true;
  const video = el<HTMLVideoElement>("d-video");
  video.pause();
  video.hidden = true;
  video.removeAttribute("src");
  el<HTMLDivElement>("d-prompt").textContent = failed.message;
  const refs = el<HTMLDivElement>("d-refs");
  refs.innerHTML = "";
  const chip = document.createElement("span");
  chip.className = "chip";
  chip.textContent = "Generation failed";
  refs.appendChild(chip);
  el<HTMLDivElement>("d-time").textContent = failed.time || "";
}

export function closeDetail(): void {
  state.detailId = null;
  state.failedDetail = null;
  const video = el<HTMLVideoElement>("d-video");
  video.pause();
  el<HTMLElement>("detail").hidden = true;
}
