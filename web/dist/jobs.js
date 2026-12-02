import { checkedDuration, checkedRatio, checkedResolution, maxRefs, saveConfig, videoModel } from "./controls.js";
import { api, el, sendJson, setStatus } from "./dom.js";
import { renderGallery } from "./gallery.js";
import { icon } from "./icons.js";
import { loadStats } from "./spend.js";
import { state } from "./state.js";
/** Consecutive poll failures tolerated (e.g. while the server restarts). */
const MAX_POLL_FAILURES = 30;
export async function generate() {
    const prompt = el("prompt").value.trim();
    if (!prompt) {
        setStatus("Enter a prompt first");
        el("prompt").focus();
        return;
    }
    if (state.refs.length > maxRefs()) {
        setStatus(`At most ${maxRefs()} references`);
        return;
    }
    const seedRaw = el("seed").value.trim();
    const seed = seedRaw === "" ? null : Number(seedRaw) || null;
    const payload = {
        prompt,
        references: state.refs,
        out_dir: state.config?.out_dir || "",
        model: state.config?.video_model || "",
        duration: checkedDuration(),
        resolution: checkedResolution() || state.config?.video_resolution || "",
        aspect_ratio: checkedRatio() || state.config?.video_aspect_ratio || "",
        generate_audio: el("video-audio").checked,
        seed: videoModel()?.seed ? seed : null,
    };
    saveConfig();
    try {
        const job = await api("/api/videos/generate", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
        });
        const placeholder = buildPlaceholderCard(prompt, job.id);
        state.pending.push({ jobId: job.id, kind: "video", placeholder, prompt });
        renderGallery();
        updateActiveStatus();
        pollJob(job.id, 0, 2000);
    }
    catch (error) {
        setStatus(`Failed to start generation: ${error.message}`);
    }
}
/** Stop waiting for a video job (OpenRouter has no cancel API). */
async function stopJob(jobId, button) {
    if (!window.confirm("Stop waiting for this video?\n\nOpenRouter has no way to cancel a submitted video, " +
        "so it may still finish and be billed. It will not be downloaded.")) {
        return;
    }
    button.disabled = true;
    try {
        await sendJson(`/api/jobs/${jobId}/stop`, {});
        setStatus("Stopping…");
    }
    catch (error) {
        button.disabled = false;
        setStatus(`Could not stop: ${error.message}`);
    }
}
export function buildPlaceholderCard(prompt, stoppableJobId) {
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
    title.textContent = "Generating video…";
    const meta = document.createElement("div");
    meta.className = "card-meta";
    meta.textContent = prompt.length > 60 ? `${prompt.slice(0, 60)}…` : prompt;
    footer.append(title, meta);
    card.append(imgWrap, footer);
    return card;
}
export function updateActiveStatus() {
    const count = state.pending.length;
    el("spinner").hidden = count === 0;
    if (count === 1) {
        setStatus("Generating…");
    }
    else if (count > 1) {
        setStatus(`${count} generations running…`);
    }
}
export function pollJob(jobId, since, delay = 800, failures = 0) {
    api(`/api/jobs/${jobId}?since=${since}`)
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
            state.pollTimer = window.setTimeout(() => pollJob(jobId, since, nextDelay), delay);
            return;
        }
        completeJob(jobId, poll);
    })
        .catch((error) => {
        // The server may be restarting; video jobs resume under the same id.
        if (error.message !== "unknown job" && failures < MAX_POLL_FAILURES) {
            setStatus("Server unreachable — retrying…");
            const nextDelay = Math.min(10000, Math.round(delay * 1.5));
            state.pollTimer = window.setTimeout(() => pollJob(jobId, since, nextDelay, failures + 1), delay);
            return;
        }
        state.pending = state.pending.filter((pending) => pending.jobId !== jobId);
        setStatus(error.message === "unknown job"
            ? "A running job was lost when the server restarted"
            : "Lost connection to the server");
        renderGallery();
        updateActiveStatus();
    });
}
export function completeJob(jobId, poll) {
    const pending = state.pending.find((item) => item.jobId === jobId);
    state.pending = state.pending.filter((item) => item.jobId !== jobId);
    if (poll.status === "stopped") {
        setStatus("Stopped waiting for the video");
    }
    else if (poll.error) {
        state.failed.push({
            id: Date.now(),
            kind: "video",
            message: poll.error,
            prompt: pending ? pending.prompt : "",
            time: new Date().toLocaleString(),
        });
        setStatus("Failed — see logs");
    }
    else {
        state.entries = [...poll.images.slice().reverse(), ...state.entries];
        const meta = poll.meta;
        const parts = [`Done: ${poll.images.length} video(s)`];
        if (meta) {
            parts.push(`${meta.elapsed.toFixed(1)}s`);
            if (meta.cost)
                parts.push(`$${meta.cost.toFixed(4)}`);
        }
        setStatus(parts.join(" · "));
    }
    void loadStats();
    renderGallery();
    updateActiveStatus();
}
/** Show and poll jobs that are already running (after a reload or restart). */
export async function resumeRunningJobs() {
    let running = [];
    try {
        running = (await api("/api/jobs")).jobs;
    }
    catch {
        return;
    }
    for (const job of running) {
        if (state.pending.some((item) => item.jobId === job.id))
            continue;
        if (job.kind !== "video")
            continue;
        const placeholder = buildPlaceholderCard(job.label, job.can_stop ? job.id : undefined);
        state.pending.push({ jobId: job.id, kind: "video", placeholder, prompt: job.label });
        pollJob(job.id, 0, 2000);
    }
    if (running.length) {
        renderGallery();
        updateActiveStatus();
    }
}
