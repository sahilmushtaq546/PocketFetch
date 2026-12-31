"use strict";

const byId = (id) => document.getElementById(id);
const token = document.querySelector('meta[name="session"]').content;
const form = byId("form");
const formats = {
  mp4: {
    best: "Best available",
    2160: "Up to 2160p · 4K",
    1080: "Up to 1080p · Full HD",
    720: "Up to 720p · HD",
    480: "Up to 480p · SD",
  },
  mp3: { 320: "320 kbps · High", 192: "192 kbps · Balanced", 128: "128 kbps · Smaller file" },
  m4a: { 256: "256 kbps · High", 192: "192 kbps · Balanced", 128: "128 kbps · Smaller file" },
};
const choices = { mp4: "1080", mp3: "192", m4a: "192" };
const stateText = {
  queued: "Queued",
  importing: "Reading file",
  connecting: "Checking link",
  downloading: "Downloading",
  converting: "Converting",
  cancelled: "Cancelled",
  failed: "Failed",
  done: "Ready",
};
const finished = (job) => ["done", "failed", "cancelled"].includes(job.stage);
const format = () => form.elements.fmt.value;
let local = false;
let busy = false;
let lastJobs = [];
let timer;
let requestNumber = 0;

function el(tag, cls, label) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (label) node.textContent = label;
  return node;
}

function icon(symbol) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  const use = document.createElementNS(ns, "use");
  use.setAttribute("href", "#" + symbol);
  svg.setAttribute("aria-hidden", "true");
  svg.append(use);
  return svg;
}

function report(message = "") {
  byId("error").hidden = !message;
  byId("error").textContent = message;
}

async function api(path, data, file) {
  const headers = { "X-PocketFetch": token };
  const settings = { headers, cache: "no-store" };
  if (data) {
    settings.method = "POST";
    if (file) {
      headers["X-Filename"] = encodeURIComponent(file.name.slice(0, 180));
      headers["X-Format"] = data.fmt;
      headers["X-Quality"] = data.quality;
      settings.body = file;
    } else {
      headers["Content-Type"] = "application/json";
      settings.body = JSON.stringify(data);
    }
  }
  let response;
  try {
    response = await fetch("/api/" + path, settings);
  } catch {
    throw new Error("Connection lost. Start PocketFetch on this device and refresh.");
  }
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "Please try again.");
  return result;
}

function selectMode(useFile) {
  local = useFile;
  byId("linkTab").setAttribute("aria-pressed", String(!local));
  byId("fileTab").setAttribute("aria-pressed", String(local));
  byId("links").hidden = local;
  byId("files").hidden = !local;
  report();
  updateFormat();
}

function updateFormat() {
  const fmt = format();
  const video = fmt === "mp4";
  byId("qualityLabel").textContent = video ? "Video quality" : "Audio bitrate";
  const keys = video ? ["best", "2160", "1080", "720", "480"] : Object.keys(formats[fmt]).reverse();
  byId("quality").replaceChildren(...keys.map((key) => new Option(formats[fmt][key], key)));
  byId("quality").value = choices[fmt];
  byId("action").textContent = busy
    ? "Adding…"
    : local
      ? "Convert to " + fmt.toUpperCase()
      : video
        ? "Get video"
        : "Get audio";
}

function sizeLabel(bytes) {
  return bytes >= 1048576
    ? (bytes / 1048576).toFixed(1) + " MiB"
    : Math.max(1, Math.round(bytes / 1024)) + " KiB";
}

function draw(jobs) {
  byId("count").textContent = jobs.length;
  byId("empty").hidden = jobs.length > 0;
  byId("list").hidden = !jobs.length;
  byId("clear").hidden = !jobs.some(finished);
  const list = byId("list");
  const existing = new Map([...list.children].map((row) => [row.id, row]));
  for (const [pos, job] of jobs.entries()) {
    const prev = lastJobs.find((old) => old.id === job.id);
    const key = "job-" + job.id;
    let row = existing.get(key);
    existing.delete(key);
    if (row && JSON.stringify(job) === JSON.stringify(prev)) continue;
    if (!row) {
      row = el("article", "job");
      row.id = key;
      list.insertBefore(row, list.children[pos] || null);
    }
    const video = job.fmt === "mp4";
    const badge = el("div", video ? "badge" : "badge sound");
    badge.append(icon(video ? "movie" : "audio"));
    const info = el("div", "desc");
    const title = el("strong", "", job.title);
    title.title = job.title;
    const detail = job.site + " · " + job.fmt.toUpperCase();
    const status =
      job.stage === "done"
        ? sizeLabel(job.size)
        : stateText[job.stage] + (job.progress > 0 && !finished(job) ? " " + job.progress + "%" : "");
    info.append(title, el("small", "", detail + " · " + status));
    if (job.error) info.append(el("small", "fail", job.error));
    if (!finished(job)) {
      const progress = el("progress");
      progress.max = 100;
      if (job.progress) progress.value = job.progress;
      progress.setAttribute("aria-label", stateText[job.stage] + " " + job.title);
      info.append(progress);
    }
    row.replaceChildren(badge, info);
    if (job.stage === "done") {
      const anchor = el("a", "save", "Save");
      anchor.href = "/file/" + job.id;
      anchor.setAttribute("download", "");
      anchor.setAttribute("aria-label", "Save " + job.title + " as " + job.fmt);
      row.append(anchor);
    }
    const remove = el("button", "remove");
    remove.type = "button";
    remove.title = finished(job) ? "Remove" : "Cancel";
    remove.setAttribute("aria-label", remove.title + " " + job.title);
    remove.append(icon("close"));
    remove.addEventListener("click", () => change(finished(job) ? "remove" : "cancel", job.id));
    row.append(remove);
    if (!prev || job.stage !== prev.stage)
      byId("announcement").textContent = job.title + " · " + stateText[job.stage];
  }
  existing.forEach((row) => row.remove());
  lastJobs = jobs;
}

async function refresh() {
  const current = ++requestNumber;
  clearTimeout(timer);
  let next = 8000;
  try {
    const { jobs, sites } = await api("jobs");
    if (current !== requestNumber) return;
    byId("connection").textContent = "On this device";
    byId("status").classList.add("online");
    byId("platforms").textContent = sites.join(" · ");
    draw(jobs);
    if (jobs.some((job) => !finished(job))) next = 700;
  } catch (error) {
    if (current !== requestNumber) return;
    byId("connection").textContent = "Disconnected";
    byId("status").classList.remove("online");
    report(error.message);
    next = 3500;
  }
  timer = setTimeout(refresh, next);
}

async function change(action, id) {
  try {
    await api(action, { id });
  } catch (error) {
    report(error.message);
  }
  await refresh();
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (busy) return;
  const file = byId("source").files[0];
  const url = byId("url").value.trim();
  const mode = local;
  if (mode && !file) return report("Choose a video or audio file first.");
  if (mode && (!file.size || file.size > 512 * 1048576))
    return report("Choose a nonempty file up to 512 MiB.");
  if (!mode && !url) {
    byId("url").focus();
    return report("Paste a public post link first.");
  }
  const data = { fmt: format(), quality: byId("quality").value };
  if (!mode) data.url = url;
  busy = true;
  byId("go").disabled = true;
  report();
  updateFormat();
  try {
    await api(mode ? "file" : "link", data, mode ? file : null);
    if (mode && byId("source").files[0] === file) {
      byId("source").value = "";
      byId("filename").textContent = "Choose or drop a media file";
    } else if (!mode && byId("url").value.trim() === url) byId("url").value = "";
    await refresh();
    byId("list").scrollTop = 0;
    if (matchMedia("(max-width:760px)").matches)
      byId("queue").scrollIntoView({
        behavior: matchMedia("(prefers-reduced-motion:reduce)").matches ? "auto" : "smooth",
        block: "nearest",
      });
  } catch (error) {
    report(error.message);
  } finally {
    busy = false;
    byId("go").disabled = false;
    updateFormat();
  }
});

byId("linkTab").onclick = () => selectMode(false);
byId("fileTab").onclick = () => selectMode(true);
byId("source").onchange = () => {
  byId("filename").textContent = byId("source").files[0]?.name || "Choose or drop a media file";
  report();
};
byId("url").oninput = () => report();
byId("quality").onchange = (event) => {
  choices[format()] = event.target.value;
};
for (const input of form.elements.fmt) input.addEventListener("change", updateFormat);
byId("paste").onclick = async () => {
  try {
    byId("url").value = (await navigator.clipboard.readText()).trim();
    report();
  } catch {
    byId("url").focus();
    report("Clipboard unavailable. Paste directly into the link field.");
  }
};
byId("clear").onclick = async () => {
  if (
    !confirm("Remove all finished items from this queue? Files already saved to your device are kept.")
  )
    return;
  try {
    for (const job of lastJobs.filter(finished)) await api("remove", { id: job.id });
  } catch (error) {
    report(error.message);
  }
  await refresh();
};
byId("sites").onclick = byId("help").onclick = () => byId("guide").showModal();
byId("close").onclick = () => byId("guide").close();
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) refresh();
});
selectMode(false);
refresh();
