import { applyMode, checkedDuration, checkedRatio, checkedResolution, imageModel, maxRefs, modelLabel, openSettings, saveConfig, videoModel } from "./controls.js";
import { closeDetail } from "./detail.js";
import { api, el, readFileAsDataUrl, sendJson, setStatus } from "./dom.js";
import { isVideoEntry, renderGallery } from "./gallery.js";
import { icon } from "./icons.js";
import { describeEstimate, estimate, loadStats } from "./spend.js";
import { state } from "./state.js";
import type { JobPoll, RunningJob, UpscaleJob } from "./types.js";

/** Consecutive poll failures tolerated (e.g. while the server restarts). */
const MAX_POLL_FAILURES = 30;

export async function generate(): Promise<void> {
  const prompt = el<HTMLTextAreaElement>("prompt").value.trim();
  if (!prompt) {
    setStatus("Enter a prompt first");
    el<HTMLTextAreaElement>("prompt").focus();
    return;
  }
  if (state.refs.length > maxRefs()) {
    setStatus(`At most ${maxRefs()} references`);
    return;
  }
  const isVideo = state.mode === "video";
  const seedRaw = el<HTMLInputElement>("seed").value.trim();
  const seed = seedRaw === "" ? null : Number(seedRaw) || null;
  const shared = {
    prompt,
    references: state.refs,
    out_dir: state.config?.out_dir || "",
  };
  const payload = isVideo
    ? {
        ...shared,
        model: state.config?.video_model || "",
        duration: checkedDuration(),
        resolution: checkedResolution() || state.config?.video_resolution || "",
        aspect_ratio: checkedRatio() || state.config?.video_aspect_ratio || "",
        generate_audio: el<HTMLInputElement>("video-audio").checked,
        seed: videoModel()?.seed ? seed : null,
      }
    : {
        ...shared,
        n: Math.max(
          1,
          Math.min(
            imageModel()?.max_count || 10,
            Number(el<HTMLInputElement>("count").value) || 1,
          ),
        ),
        seed: imageModel()?.seed === false ? null : seed,
        model: state.config?.model || "",
        resolution: checkedResolution() || state.config?.resolution || "",
        aspect_ratio: checkedRatio() || state.config?.aspect_ratio || "",
      };

  saveConfig();

  try {
    const job = await api<{ id: string }>(
      isVideo ? "/api/videos/generate" : "/api/generate",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      },
    );
    const placeholder = buildPlaceholderCard(
      prompt,
      isVideo,
      undefined,
      isVideo ? job.id : undefined,
    );
    state.pending.push({
      jobId: job.id,
      kind: isVideo ? "video" : "image",
      placeholder,
      prompt,
    });
    renderGallery();
    updateActiveStatus();
    pollJob(job.id, 0, isVideo ? 2000 : 800);
  } catch (error) {
    setStatus(`Failed to start generation: ${(error as Error).message}`);
  }
}

export const MAX_UPSCALE_UPLOAD = 40 * 1024 * 1024;

export async function requestUpscale(
  body: Record<string, unknown>,
  label: string,
): Promise<void> {
  if (!state.config?.api_key_set) {
    setStatus("Add an API key in Settings first");
    openSettings();
    return;
  }
  if (state.mode !== "image") applyMode("image");
  try {
    const job = await api<UpscaleJob>("/api/upscale", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...body, model: state.config?.model || "" }),
    });
    if (state.detailId !== null) closeDetail();
    const placeholder = buildPlaceholderCard(label, false, "Upscaling to 4K…");
    state.pending.push({
      jobId: job.id,
      kind: "image",
      placeholder,
      prompt: label,
    });
    renderGallery();
    updateActiveStatus();
    setStatus(
      `Upscaling to 4K${job.aspect_ratio ? ` (${job.aspect_ratio})` : ""} with ${modelLabel(job.model)}…`,
    );
    pollJob(job.id, 0, 1200);
  } catch (error) {
    setStatus(`Upscale failed: ${(error as Error).message}`);
  }
}

export async function upscaleImage(id: number): Promise<void> {
  const entry = state.entries.find((item) => item.id === id);
  if (!entry || isVideoEntry(entry)) return;
  if (entry.upscale) {
    setStatus("This image was already upscaled");
    return;
  }
  if (
    !window.confirm(
      `Upscale this image to 4K? This starts a new paid generation${upscaleCostHint()} and keeps the original.`,
    )
  ) {
    return;
  }
  await requestUpscale({ id }, `Upscale image #${id} to 4K`);
}

export function openUpscalePicker(): void {
  el<HTMLInputElement>("upscale-file-input").click();
}

export async function upscaleFile(file: File): Promise<void> {
  if (file.type && !file.type.startsWith("image/")) {
    setStatus("Choose an image file");
    return;
  }
  if (file.size > MAX_UPSCALE_UPLOAD) {
    setStatus("Upscale source must be smaller than 40 MB");
    return;
  }
  if (
    !window.confirm(
      `Upscale ${file.name} to 4K? This starts a new paid generation${upscaleCostHint()}.`,
    )
  ) {
    return;
  }
  try {
    setStatus(`Reading ${file.name}…`);
    const source = await readFileAsDataUrl(file);
    await requestUpscale(
      { source, name: file.name },
      `Upscale ${file.name} to 4K`,
    );
  } catch {
    setStatus("Could not read the selected image");
  }
}

function upscaleCostHint(): string {
  const value = estimate("image", state.config?.model || "", "4K", 1, true);
  return value ? ` (${describeEstimate(value)} based on past upscales)` : "";
}

/** Stop waiting for a video job (OpenRouter has no cancel API). */
async function stopJob(jobId: string, button: HTMLButtonElement): Promise<void> {
  if (
    !window.confirm(
      "Stop waiting for this video?\n\nOpenRouter has no way to cancel a submitted video, " +
        "so it may still finish and be billed. It will not be downloaded.",
    )
  ) {
    return;
  }
  button.disabled = true;
  try {
    await sendJson(`/api/jobs/${jobId}/stop`, {});
    setStatus("Stopping…");
  } catch (error) {
    button.disabled = false;
    setStatus(`Could not stop: ${(error as Error).message}`);
  }
}

export function buildPlaceholderCard(
  prompt: string,
  isVideo: boolean,
  titleText?: string,
  stoppableJobId?: string,
): HTMLElement {
  const card = document.createElement("div");
  card.className = "card";
  const imgWrap = document.createElement("div");
  imgWrap.className = "card-image generating";
  const spinner = document.createElement("span");
  spinner.className = "spinner spinner-large";
  imgWrap.appendChild(spinner);
  if (stoppableJobId) {
    const stop = document.createElement("button");
    stop.className = "btn placeholder-stop";
    stop.type = "button";
    stop.title = "Stop waiting for this video";
    stop.innerHTML = icon("stop");
    stop.append(document.createTextNode("Stop"));
    stop.addEventListener("click", (event) => {
      event.stopPropagation();
      void stopJob(stoppableJobId, stop);
    });
    imgWrap.appendChild(stop);
  }
  const footer = document.createElement("div");
  footer.className = "card-footer";
  const title = document.createElement("div");
  title.className = "card-title";
  title.textContent =
    titleText || (isVideo ? "Generating video…" : "Generating…");
  const meta = document.createElement("div");
  meta.className = "card-meta";
  meta.textContent = prompt.length > 60 ? `${prompt.slice(0, 60)}…` : prompt;
  footer.append(title, meta);
  card.append(imgWrap, footer);
  return card;
}

export function updateActiveStatus(): void {
  const count = state.pending.length;
  el<HTMLElement>("spinner").hidden = count === 0;
  if (count === 1) {
    setStatus("Generating…");
  } else if (count > 1) {
    setStatus(`${count} generations running…`);
  }
}

export function pollJob(jobId: string, since: number, delay = 800, failures = 0): void {
  api<JobPoll>(`/api/jobs/${jobId}?since=${since}`)
    .then((poll) => {
      failures = 0;
      since += poll.log.length;
      for (const line of poll.log) {
        state.logs.push(line);
      }
      if (state.logs.length > 1000) {
        state.logs.splice(0, state.logs.length - 1000);
      }
      if (poll.status === "running") {
        const nextDelay = Math.min(6000, Math.round(delay * 1.35));
        state.pollTimer = window.setTimeout(
          () => pollJob(jobId, since, nextDelay),
          delay,
        );
        return;
      }
      completeJob(jobId, poll);
    })
    .catch((error: Error) => {
      // The server may be restarting; video jobs resume under the same id.
      if (error.message !== "unknown job" && failures < MAX_POLL_FAILURES) {
        setStatus("Server unreachable — retrying…");
        const nextDelay = Math.min(10000, Math.round(delay * 1.5));
        state.pollTimer = window.setTimeout(
          () => pollJob(jobId, since, nextDelay, failures + 1),
          delay,
        );
        return;
      }
      state.pending = state.pending.filter((pending) => pending.jobId !== jobId);
      setStatus(
        error.message === "unknown job"
          ? "A running job was lost when the server restarted (image jobs cannot resume)"
          : "Lost connection to the server",
      );
      renderGallery();
      updateActiveStatus();
    });
}

export function completeJob(jobId: string, poll: JobPoll): void {
  const pending = state.pending.find((item) => item.jobId === jobId);
  state.pending = state.pending.filter((item) => item.jobId !== jobId);

  if (poll.status === "stopped") {
    setStatus("Stopped waiting for the video");
  } else if (poll.error) {
    state.failed.push({
      id: Date.now(),
      kind: pending ? pending.kind : state.mode,
      message: poll.error,
      prompt: pending ? pending.prompt : "",
      time: new Date().toLocaleString(),
    });
    setStatus("Failed — see logs");
  } else {
    state.entries = [...poll.images.slice().reverse(), ...state.entries];
    const meta = poll.meta;
    const isVideo = poll.images.length > 0 && isVideoEntry(poll.images[0]);
    const parts = [`Done: ${poll.images.length} ${isVideo ? "video(s)" : "image(s)"}`];
    if (meta) {
      parts.push(`${meta.elapsed.toFixed(1)}s`);
      if (meta.cost) parts.push(`$${meta.cost.toFixed(4)}`);
    }
    setStatus(parts.join(" · "));
  }

  void loadStats();
  renderGallery();
  updateActiveStatus();
}

/** Show and poll jobs that are already running (after a reload or restart). */
export async function resumeRunningJobs(): Promise<void> {
  let running: RunningJob[] = [];
  try {
    running = (await api<{ jobs: RunningJob[] }>("/api/jobs")).jobs;
  } catch {
    return;
  }
  for (const job of running) {
    if (state.pending.some((item) => item.jobId === job.id)) continue;
    const isVideo = job.kind === "video";
    const placeholder = buildPlaceholderCard(
      job.label,
      isVideo,
      job.upscale ? "Upscaling to 4K…" : undefined,
      job.can_stop ? job.id : undefined,
    );
    state.pending.push({ jobId: job.id, kind: job.kind, placeholder, prompt: job.label });
    pollJob(job.id, 0, isVideo ? 2000 : 1000);
  }
  if (running.length) {
    renderGallery();
    updateActiveStatus();
  }
}
