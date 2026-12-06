"use strict";
// Shared helpers + simple tools. Everything talks only to this local server.

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

function toast(msg, isError = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast show" + (isError ? " error" : "");
  clearTimeout(toast._timer);
  toast._timer = setTimeout(() => (t.className = "toast"), isError ? 6000 : 3000);
}

function busy(on, text = "Working…") {
  $("#busyText").textContent = text;
  $("#busy").classList.toggle("hidden", !on);
}

async function errorFrom(resp) {
  try {
    const j = await resp.json();
    return j.error || resp.statusText;
  } catch {
    return resp.statusText || "Request failed";
  }
}

async function api(url, options = {}) {
  const resp = await fetch(url, options);
  if (!resp.ok) throw new Error(await errorFrom(resp));
  return resp;
}

async function apiJSON(url, body, method = "POST") {
  const resp = await api(url, {
    method,
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  return resp.json();
}

function filenameFrom(resp, fallback) {
  const cd = resp.headers.get("Content-Disposition") || "";
  const star = cd.match(/filename\*=UTF-8''([^;]+)/i);
  if (star) return decodeURIComponent(star[1]);
  const plain = cd.match(/filename="?([^";]+)"?/i);
  return plain ? plain[1] : fallback;
}

async function saveResponse(resp, fallback = "download") {
  const blob = await resp.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filenameFrom(resp, fallback);
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
  return blob;
}

function fmtSize(n) {
  if (n < 1024) return n + " B";
  if (n < 1048576) return (n / 1024).toFixed(1) + " KB";
  return (n / 1048576).toFixed(1) + " MB";
}

// ---------------------------------------------------------------- navigation
function showView(name) {
  $$("#nav button").forEach((b) => b.classList.toggle("active", b.dataset.view === name));
  $$("main .view").forEach((v) => v.classList.toggle("active", v.dataset.view === name));
}
$$("#nav button").forEach((b) => b.addEventListener("click", () => showView(b.dataset.view)));

// ---------------------------------------------------------------- file inputs
function labelFor(input) {
  const files = input._files || Array.from(input.files);
  const span = input.parentElement.querySelector("span");
  if (!span._orig) span._orig = span.textContent;
  input.parentElement.classList.toggle("has-file", files.length > 0);
  span.textContent = files.length === 0 ? span._orig
    : files.length === 1 ? files[0].name : `${files.length} files selected`;
}

function renderSortable(input) {
  const list = input.closest("form").querySelector(".filelist");
  if (!list) return;
  list.innerHTML = "";
  input._files.forEach((f, i) => {
    const li = document.createElement("li");
    li.draggable = true;
    li.textContent = `${f.name}  (${fmtSize(f.size)})`;
    li.addEventListener("dragstart", (e) => {
      li.classList.add("dragging");
      e.dataTransfer.setData("text/plain", String(i));
    });
    li.addEventListener("dragend", () => li.classList.remove("dragging"));
    li.addEventListener("dragover", (e) => e.preventDefault());
    li.addEventListener("drop", (e) => {
      e.preventDefault();
      const from = Number(e.dataTransfer.getData("text/plain"));
      const [moved] = input._files.splice(from, 1);
      input._files.splice(i, 0, moved);
      renderSortable(input);
    });
    const rm = document.createElement("button");
    rm.type = "button";
    rm.textContent = "×";
    rm.className = "btn ghost";
    rm.title = "Remove";
    rm.addEventListener("click", () => {
      input._files.splice(i, 1);
      renderSortable(input);
      labelFor(input);
    });
    li.appendChild(rm);
    list.appendChild(li);
  });
}

$$('input[type=file]').forEach((input) => {
  const drop = input.closest(".drop");
  if (drop) {
    input.addEventListener("dragenter", () => drop.classList.add("over"));
    input.addEventListener("dragleave", () => drop.classList.remove("over"));
    input.addEventListener("drop", () => drop.classList.remove("over"));
  }
  input.addEventListener("change", () => {
    if (input.hasAttribute("data-sortable")) {
      // accumulate files across several picks so users can add more
      input._files = (input._files || []).concat(Array.from(input.files));
      input.required = input._files.length === 0;
      renderSortable(input);
    }
    if (drop) labelFor(input);
  });
});

// ---------------------------------------------------------------- simple tools
$$("form.tool[data-endpoint]").forEach((form) => {
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const endpoint = form.dataset.endpoint;
    const eachField = form.dataset.multiEach; // send one request per selected file
    const fileInput = $('input[type=file]', form);
    const files = fileInput._files || Array.from(fileInput.files);
    if (!files.length) return toast("Please choose a file first.", true);

    const base = new FormData();
    for (const el of form.elements) {
      if (!el.name || el.type === "file") continue;
      if (el.type === "checkbox" && !el.checked) continue;
      base.append(el.name, el.value);
    }
    const batches = eachField ? files.map((f) => [f]) : [files];
    try {
      for (let i = 0; i < batches.length; i++) {
        busy(true, batches.length > 1 ? `Processing ${i + 1} of ${batches.length}…` : "Processing…");
        const fd = new FormData();
        for (const [k, v] of base.entries()) fd.append(k, v);
        batches[i].forEach((f) => fd.append(fileInput.name, f));
        const resp = await api(endpoint, { method: "POST", body: fd });
        const before = resp.headers.get("X-Original-Size");
        const after = resp.headers.get("X-New-Size");
        await saveResponse(resp);
        if (before && after) {
          const pct = Math.round((1 - after / before) * 100);
          toast(pct > 0 ? `Done: ${fmtSize(+before)} → ${fmtSize(+after)} (${pct}% smaller)`
                        : "This PDF is already well compressed; the original was kept.");
        } else {
          toast("Done. Check your downloads.");
        }
      }
    } catch (err) {
      toast(err.message, true);
    } finally {
      busy(false);
    }
  });
});

// ---------------------------------------------------------------- status / quit
(async function loadStatus() {
  try {
    const s = await (await api("/api/status")).json();
    const hint = $("#engineHint");
    const sel = $("#engineSelect");
    for (const opt of sel.options) {
      if (opt.value !== "auto") opt.disabled = !s.word_engines.includes(opt.value);
    }
    hint.textContent = s.word_engines.length
      ? "Available on this computer: " + s.word_engines.map((e) => (e === "msword" ? "Microsoft Word" : "LibreOffice")).join(", ")
      : "No Word engine found. Install LibreOffice (free) or Microsoft Word to enable this.";
  } catch { /* ignore */ }
})();

$("#quitBtn").addEventListener("click", async () => {
  if (!confirm("Close the app and wipe all open documents from memory?")) return;
  try { await fetch("/api/quit", { method: "POST" }); } catch { /* server is gone */ }
  document.body.innerHTML = '<div class="view active"><h1>Local PDF Studio has stopped.</h1><p class="lead">All documents were wiped from memory. You can close this tab.</p></div>';
});
