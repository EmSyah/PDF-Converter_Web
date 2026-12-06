"use strict";
// PDF editor UI. Pending edits are kept in the browser as a preview and sent to
// the local server ("Apply changes") which writes them into the PDF with PyMuPDF.
// All coordinates in `ed.objs` are PDF points of the page as displayed.

const ed = {
  doc: null,          // server description: {id, name, version, can_undo, pages:[{w,h}]}
  zoom: 1.25,
  tool: "select",
  objs: [],           // pending edits
  selected: null,
  lines: {},          // page -> text lines (for "Edit text")
  pendingImage: null, // {data, w, h} waiting to be placed
  current: 0,
  nextId: 1,
};

// Fonts: PDF built-ins plus fonts installed on this computer (filled from /api/fonts).
const FONT_CSS = {
  helv: 'Helvetica, Arial, "Liberation Sans", sans-serif',
  tiro: '"Times New Roman", Times, "Liberation Serif", serif',
  cour: '"Courier New", Courier, "Liberation Mono", monospace',
};
let defaultFont = localStorage.getItem("pdfstudio.font") || "";

(async function loadFonts() {
  const sel = $("#propFont");
  let list = [];
  try {
    list = (await (await api("/api/fonts")).json()).fonts;
  } catch { /* keep built-ins */ }
  if (!list.length) list = Object.keys(FONT_CSS).map((id) => ({ id, name: id, css: FONT_CSS[id], system: false }));
  const groups = { true: document.createElement("optgroup"), false: document.createElement("optgroup") };
  groups.true.label = "Installed on this computer";
  groups.false.label = "PDF standard fonts";
  list.forEach((f) => {
    FONT_CSS[f.id] = f.css;
    const o = document.createElement("option");
    o.value = f.id;
    o.textContent = f.name;
    o.style.fontFamily = f.css;
    groups[f.system].appendChild(o);
  });
  [groups.true, groups.false].forEach((g) => g.children.length && sel.appendChild(g));
  if (!FONT_CSS[defaultFont]) defaultFont = FONT_CSS.calibri ? "calibri" : "helv";
})();

// ---------------------------------------------------------------- open / close
$("#editorOpenForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const fd = new FormData(e.target);
  if (!fd.get("file") || !fd.get("file").name) return toast("Choose a PDF first.", true);
  busy(true, "Opening…");
  try {
    const doc = await (await api("/api/editor/open", { method: "POST", body: fd })).json();
    ed.objs = [];
    ed.selected = null;
    ed.current = 0;
    setDoc(doc);
    $("#editorOpen").classList.add("hidden");
    $("#editorUI").classList.remove("hidden");
    e.target.reset();
    labelFor($('input[type=file]', e.target));
  } catch (err) {
    toast(err.message, true);
  } finally {
    busy(false);
  }
});

$("#closeDocBtn").addEventListener("click", async () => {
  if (ed.objs.length && !confirm("You have changes that were not applied. Close anyway?")) return;
  if (ed.doc) fetch(`/api/editor/${ed.doc.id}`, { method: "DELETE" });
  ed.doc = null;
  ed.objs = [];
  $("#pages").innerHTML = "";
  $("#thumbs").innerHTML = "";
  $("#editorUI").classList.add("hidden");
  $("#editorOpen").classList.remove("hidden");
});

window.addEventListener("beforeunload", (e) => {
  if (ed.doc && ed.objs.length) { e.preventDefault(); e.returnValue = ""; }
});

function setDoc(doc) {
  ed.doc = doc;
  ed.lines = {};
  ed.current = Math.min(ed.current, doc.pages.length - 1);
  renderThumbs();
  renderPages();
  updateStatus();
}

function pageUrl(n, scale) {
  return `/api/editor/${ed.doc.id}/page/${n}.png?scale=${scale.toFixed(2)}&v=${ed.doc.version}`;
}

// ---------------------------------------------------------------- thumbnails
function renderThumbs() {
  const box = $("#thumbs");
  box.innerHTML = "";
  ed.doc.pages.forEach((p, i) => {
    const t = document.createElement("div");
    t.className = "thumb" + (i === ed.current ? " current" : "");
    t.draggable = true;
    t.dataset.page = i;
    const img = document.createElement("img");
    img.loading = "lazy";
    img.src = pageUrl(i, 0.25);
    img.alt = `Page ${i + 1}`;
    t.appendChild(img);
    t.appendChild(document.createTextNode(String(i + 1)));

    const acts = document.createElement("div");
    acts.className = "tactions";
    [["⟳", "rotate_cw", "Rotate right"], ["⟲", "rotate_ccw", "Rotate left"],
     ["⧉", "duplicate", "Duplicate"], ["+", "insert_blank", "Insert blank page after"],
     ["✕", "delete", "Delete page"]].forEach(([label, op, title]) => {
      const b = document.createElement("button");
      b.textContent = label;
      b.title = title;
      b.addEventListener("click", (ev) => { ev.stopPropagation(); pageOp(op, i); });
      acts.appendChild(b);
    });
    t.appendChild(acts);

    t.addEventListener("click", () => scrollToPage(i));
    t.addEventListener("dragstart", (ev) => ev.dataTransfer.setData("text/x-page", String(i)));
    t.addEventListener("dragover", (ev) => { ev.preventDefault(); t.classList.add("drop-before"); });
    t.addEventListener("dragleave", () => t.classList.remove("drop-before"));
    t.addEventListener("drop", (ev) => {
      ev.preventDefault();
      t.classList.remove("drop-before");
      const from = Number(ev.dataTransfer.getData("text/x-page"));
      if (Number.isNaN(from) || from === i) return;
      const order = ed.doc.pages.map((_, k) => k);
      order.splice(from, 1);
      order.splice(from < i ? i - 1 : i, 0, from);
      pageOp("reorder", null, order);
    });
    box.appendChild(t);
  });
}

function setCurrent(i) {
  ed.current = i;
  $$("#thumbs .thumb").forEach((t) => t.classList.toggle("current", Number(t.dataset.page) === i));
  $("#insertAfter").value = i + 1;
}

function scrollToPage(i) {
  const el = $(`#pages .page[data-page="${i}"]`);
  if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
  setCurrent(i);
}

// ---------------------------------------------------------------- pages
function renderPages() {
  const box = $("#pages");
  const scrollRatio = box.scrollHeight ? box.scrollTop / box.scrollHeight : 0;
  box.innerHTML = "";
  const renderScale = Math.min(4, ed.zoom * (window.devicePixelRatio || 1));
  ed.doc.pages.forEach((p, i) => {
    const page = document.createElement("div");
    page.className = "page";
    page.dataset.page = i;
    page.style.width = p.w * ed.zoom + "px";
    page.style.height = p.h * ed.zoom + "px";
    const img = document.createElement("img");
    img.loading = i < 3 ? "eager" : "lazy";
    img.src = pageUrl(i, renderScale);
    img.alt = "";
    img.draggable = false;
    page.appendChild(img);

    const ov = document.createElement("div");
    ov.className = "overlay tool-" + ed.tool;
    ov.dataset.page = i;
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.classList.add("ink-layer");
    ov.appendChild(svg);
    ov.addEventListener("pointerdown", onPointerDown);
    page.appendChild(ov);
    box.appendChild(page);
  });
  box.scrollTop = scrollRatio * box.scrollHeight;
  renderObjects();
  if (ed.tool === "edittext") showLineTargets();
}

function overlayOf(page) {
  return $(`#pages .overlay[data-page="${page}"]`);
}

function ptFromEvent(ev, ov) {
  const r = ov.getBoundingClientRect();
  return [(ev.clientX - r.left) / ed.zoom, (ev.clientY - r.top) / ed.zoom];
}

// ---------------------------------------------------------------- objects
function renderObjects() {
  $$("#pages .obj").forEach((el) => el.remove());
  $$("#pages svg.ink-layer").forEach((s) => (s.innerHTML = ""));
  ed.objs.forEach(drawObj);
  updateStatus();
}

function drawObj(o) {
  const ov = overlayOf(o.page);
  if (!ov) return;
  if (o.type === "ink") {
    const svg = $("svg.ink-layer", ov);
    const pl = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
    pl.setAttribute("points", o.points.map(([x, y]) => `${x * ed.zoom},${y * ed.zoom}`).join(" "));
    pl.setAttribute("fill", "none");
    pl.setAttribute("stroke", o.color);
    pl.setAttribute("stroke-width", o.width * ed.zoom);
    pl.setAttribute("stroke-linecap", "round");
    pl.setAttribute("stroke-linejoin", "round");
    svg.appendChild(pl);
  }
  const el = document.createElement("div");
  el.className = `obj obj-${o.type}` + (ed.selected === o ? " selected" : "");
  el.dataset.id = o.id;
  positionEl(el, o);

  if (o.type === "text" || o.type === "edittext") {
    const txt = document.createElement("div");
    txt.className = "txt";
    txt.contentEditable = "true";
    txt.spellcheck = false;
    txt.textContent = o.text;
    el.appendChild(txt);
    styleText(el, o);
    txt.addEventListener("input", () => {
      o.text = txt.innerText.replace(/\n$/, "");
      if (ed.selected === o) $("#propText").value = o.text;
    });
    txt.addEventListener("focus", () => select(o, false));
  } else if (o.type === "image") {
    const img = document.createElement("img");
    img.src = o.data;
    img.alt = "";
    el.appendChild(img);
  } else if (o.type === "rect") {
    el.style.borderColor = o.color;
    el.style.borderWidth = o.width * ed.zoom + "px";
  } else if (o.type === "highlight") {
    el.style.background = hexToRgba(o.color, 0.4);
  }
  if (["text", "image", "whiteout", "rect", "highlight", "redact"].includes(o.type)) {
    const h = document.createElement("div");
    h.className = "handle";
    el.appendChild(h);
  }
  ov.appendChild(el);
  return el;
}

function positionEl(el, o) {
  const [x0, y0, x1, y1] = o.rect;
  el.style.left = x0 * ed.zoom + "px";
  el.style.top = y0 * ed.zoom + "px";
  if (o.type === "edittext") {
    el.style.minWidth = (x1 - x0) * ed.zoom + "px";
    el.style.height = (y1 - y0) * ed.zoom + "px";
  } else if (o.type === "text") {
    // the box grows with its text, as it will in the PDF
    el.style.width = (x1 - x0) * ed.zoom + "px";
    el.style.height = "auto";
    el.style.minHeight = (y1 - y0) * ed.zoom + "px";
  } else {
    el.style.width = (x1 - x0) * ed.zoom + "px";
    el.style.height = (y1 - y0) * ed.zoom + "px";
  }
}

function styleText(el, o) {
  el.style.fontFamily = FONT_CSS[o.font] || FONT_CSS.helv;
  el.style.fontSize = o.size * ed.zoom + "px";
  el.style.color = o.color;
  el.style.fontWeight = o.bold ? "bold" : "normal";
  el.style.fontStyle = o.italic ? "italic" : "normal";
  el.style.textAlign = o.align || "left";
  if (o.type === "edittext") el.style.lineHeight = (o.rect[3] - o.rect[1]) * ed.zoom + "px";
}

function elOf(o) {
  return $(`#pages .obj[data-id="${o.id}"]`);
}

function addObj(o) {
  o.id = ed.nextId++;
  ed.objs.push(o);
  const el = drawObj(o);
  updateStatus();
  return el;
}

function removeObj(o) {
  ed.objs = ed.objs.filter((x) => x !== o);
  if (ed.selected === o) select(null);
  renderObjects();
  if (ed.tool === "edittext") showLineTargets();
}

function select(o, rerender = true) {
  ed.selected = o;
  $$("#pages .obj.selected").forEach((el) => el.classList.remove("selected"));
  if (o) {
    const el = elOf(o);
    if (el) el.classList.add("selected");
    setCurrent(o.page);
  }
  const panel = $("#objProps");
  panel.classList.toggle("hidden", !o);
  if (!o) return;
  const isText = o.type === "text" || o.type === "edittext";
  $("#textProps").classList.toggle("hidden", !isText);
  if (isText) {
    $("#propText").value = o.text;
    $("#propFont").value = o.font;
    $("#propSize").value = o.size;
    $("#propBold").checked = !!o.bold;
    $("#propItalic").checked = !!o.italic;
    $("#propColor").value = o.color;
    $("#propAlign").value = o.align || "left";
    $("#alignRow").classList.toggle("hidden", o.type !== "text");
  }
}

function updateStatus() {
  const n = ed.objs.length;
  $("#pendingInfo").textContent = n ? `${n} change${n > 1 ? "s" : ""} not applied yet` : "";
  $("#applyBtn").disabled = !n;
  $("#undoBtn").disabled = !n && !(ed.doc && ed.doc.can_undo);
}

// property panel
function bindProp(id, key, conv = (v) => v, evt = "input") {
  $(id).addEventListener(evt, (e) => {
    const o = ed.selected;
    if (!o) return;
    o[key] = conv(e.target.type === "checkbox" ? e.target.checked : e.target.value);
    const el = elOf(o);
    if (!el) return;
    if (key === "text") $(".txt", el).textContent = o.text;
    styleText(el, o);
  });
}
bindProp("#propText", "text");
bindProp("#propFont", "font", String, "change");
$("#propFont").addEventListener("change", (e) => {
  // remember the choice for the next text box
  defaultFont = e.target.value;
  localStorage.setItem("pdfstudio.font", defaultFont);
});
bindProp("#propSize", "size", (v) => Math.max(4, Number(v) || 12));
bindProp("#propBold", "bold", Boolean, "change");
bindProp("#propItalic", "italic", Boolean, "change");
bindProp("#propColor", "color");
bindProp("#propAlign", "align", String, "change");
$("#deleteObjBtn").addEventListener("click", () => ed.selected && removeObj(ed.selected));

// ---------------------------------------------------------------- tools
$$("#toolButtons button").forEach((b) => b.addEventListener("click", () => setTool(b.dataset.tool)));

function setTool(tool) {
  ed.tool = tool;
  $$("#toolButtons button").forEach((b) => b.classList.toggle("active", b.dataset.tool === tool));
  $$("#pages .overlay").forEach((ov) => (ov.className = "overlay tool-" + tool));
  $$("#pages .line-target").forEach((el) => el.remove());
  if (tool === "edittext") showLineTargets();
  if (tool === "image") $("#imagePicker").click();
  if (tool === "signature") openSignature();
  if (tool === "highlight") $("#toolColor").value = "#ffeb00";
  else if (tool === "whiteout") $("#toolColor").value = "#ffffff";
  else if ($("#toolColor").value === "#ffeb00" || $("#toolColor").value === "#ffffff") $("#toolColor").value = "#000000";
}

async function showLineTargets() {
  if (!ed.doc) return;
  const docId = ed.doc.id;
  for (let i = 0; i < ed.doc.pages.length; i++) {
    if (!ed.lines[i]) {
      try {
        ed.lines[i] = (await apiJSON(`/api/editor/${docId}/page/${i}/text`, undefined, "GET")).lines;
      } catch (err) {
        return toast(err.message, true);
      }
    }
    if (ed.tool !== "edittext" || !ed.doc || ed.doc.id !== docId) return;
    const ov = overlayOf(i);
    if (!ov) continue;
    $$(".line-target", ov).forEach((el) => el.remove());
    ed.lines[i].forEach((line, k) => {
      if (ed.objs.some((o) => o.type === "edittext" && o.page === i && o.lineIdx === k)) return;
      const t = document.createElement("div");
      t.className = "line-target";
      const [x0, y0, x1, y1] = line.rect;
      t.style.left = x0 * ed.zoom + "px";
      t.style.top = y0 * ed.zoom + "px";
      t.style.width = (x1 - x0) * ed.zoom + "px";
      t.style.height = (y1 - y0) * ed.zoom + "px";
      t.title = line.text;
      t.addEventListener("pointerdown", (ev) => {
        ev.stopPropagation();
        ev.preventDefault();
        t.remove();
        const o = {
          type: "edittext", page: i, lineIdx: k, rect: line.rect.slice(), raw_rect: line.raw_rect,
          origin: line.origin, dir: line.dir, text: line.text, size: line.size, color: line.color,
          font: line.font, bold: line.bold, italic: line.italic,
        };
        const el = addObj(o);
        select(o);
        placeCaretAtEnd($(".txt", el));
      });
      ov.appendChild(t);
    });
  }
}

function placeCaretAtEnd(el) {
  el.focus();
  const range = document.createRange();
  range.selectNodeContents(el);
  range.collapse(false);
  const s = window.getSelection();
  s.removeAllRanges();
  s.addRange(range);
}

// ---------------------------------------------------------------- pointer handling
function onPointerDown(ev) {
  if (ev.button !== 0) return;
  const ov = ev.currentTarget;
  const page = Number(ov.dataset.page);
  setCurrent(page);
  const [x, y] = ptFromEvent(ev, ov);
  const color = $("#toolColor").value;
  const objEl = ev.target.closest(".obj");
  const obj = objEl && ed.objs.find((o) => o.id === Number(objEl.dataset.id));

  // interacting with an existing item
  if (obj && (ed.tool === "select" || ev.target.classList.contains("handle") || obj.type === "text" || obj.type === "edittext")) {
    select(obj);
    if (ev.target.classList.contains("handle")) return startResize(ev, obj, ov);
    return startMove(ev, obj, objEl, ov);
  }

  switch (ed.tool) {
    case "select":
      select(null);
      if (document.activeElement && document.activeElement.isContentEditable) document.activeElement.blur();
      return;
    case "text": {
      ev.preventDefault();
      const size = 12;
      const o = { type: "text", page, rect: [x, y - size * 0.7, x + 220, y + size * 0.9], text: "",
                  size, color, font: defaultFont, bold: false, italic: false, align: "left" };
      const el = addObj(o);
      select(o);
      $(".txt", el).focus();
      setTool("select");
      return;
    }
    case "image":
    case "signature": {
      if (!ed.pendingImage) {
        return ed.tool === "image" ? $("#imagePicker").click() : openSignature();
      }
      const { data, w, h } = ed.pendingImage;
      const pw = ed.doc.pages[page].w;
      const width = Math.min(ed.tool === "signature" ? 170 : 240, pw * 0.6);
      const height = (width * h) / w;
      const o = { type: "image", page, rect: [x - width / 2, y - height / 2, x + width / 2, y + height / 2], data };
      addObj(o);
      select(o);
      ed.pendingImage = null;
      setTool("select");
      return;
    }
    case "ink":
      return startInk(ev, ov, page, color);
    case "whiteout":
    case "highlight":
    case "rect":
    case "redact":
      return startBox(ev, ov, page, color);
    default:
      return;
  }
}

function drag(ev, onMove, onUp) {
  const target = ev.currentTarget || ev.target;
  const move = (e) => onMove(e);
  const up = (e) => {
    window.removeEventListener("pointermove", move);
    window.removeEventListener("pointerup", up);
    onUp && onUp(e);
  };
  window.addEventListener("pointermove", move);
  window.addEventListener("pointerup", up);
  return target;
}

function startMove(ev, o, el, ov) {
  const isText = o.type === "text" || o.type === "edittext";
  if (!isText) ev.preventDefault();
  const [sx, sy] = ptFromEvent(ev, ov);
  const start = o.rect.slice();
  const startPts = o.points ? o.points.map((p) => p.slice()) : null;
  let moved = false;
  drag(ev, (e) => {
    const [x, y] = ptFromEvent(e, ov);
    const dx = x - sx, dy = y - sy;
    if (!moved && Math.hypot(dx, dy) * ed.zoom < 4) return;
    if (o.type === "edittext") return; // edited lines stay where the original text was
    if (!moved && isText) { $(".txt", el).blur(); window.getSelection().removeAllRanges(); }
    moved = true;
    o.rect = [start[0] + dx, start[1] + dy, start[2] + dx, start[3] + dy];
    if (startPts) o.points = startPts.map(([px, py]) => [px + dx, py + dy]);
    positionEl(el, o);
  });
}

function startResize(ev, o, ov) {
  ev.preventDefault();
  ev.stopPropagation();
  const el = elOf(o);
  const ratio = (o.rect[2] - o.rect[0]) / Math.max(1, o.rect[3] - o.rect[1]);
  drag(ev, (e) => {
    const [x, y] = ptFromEvent(e, ov);
    o.rect[2] = Math.max(o.rect[0] + 8, x);
    o.rect[3] = Math.max(o.rect[1] + 6, y);
    if (o.type === "image" && !e.shiftKey) o.rect[3] = o.rect[1] + (o.rect[2] - o.rect[0]) / ratio;
    positionEl(el, o);
  });
}

function startBox(ev, ov, page, color) {
  ev.preventDefault();
  const [sx, sy] = ptFromEvent(ev, ov);
  const draft = document.createElement("div");
  draft.className = "draft";
  ov.appendChild(draft);
  let rect = [sx, sy, sx, sy];
  drag(ev, (e) => {
    const [x, y] = ptFromEvent(e, ov);
    rect = [Math.min(sx, x), Math.min(sy, y), Math.max(sx, x), Math.max(sy, y)];
    draft.style.left = rect[0] * ed.zoom + "px";
    draft.style.top = rect[1] * ed.zoom + "px";
    draft.style.width = (rect[2] - rect[0]) * ed.zoom + "px";
    draft.style.height = (rect[3] - rect[1]) * ed.zoom + "px";
  }, () => {
    draft.remove();
    if (rect[2] - rect[0] < 3 || rect[3] - rect[1] < 3) return;
    const o = { type: ed.tool, page, rect, color };
    if (o.type === "rect") o.width = 1.5;
    addObj(o);
  });
}

function startInk(ev, ov, page, color) {
  ev.preventDefault();
  const pts = [ptFromEvent(ev, ov)];
  const svg = $("svg.ink-layer", ov);
  const pl = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
  pl.setAttribute("fill", "none");
  pl.setAttribute("stroke", color);
  pl.setAttribute("stroke-width", 2 * ed.zoom);
  pl.setAttribute("stroke-linecap", "round");
  svg.appendChild(pl);
  drag(ev, (e) => {
    pts.push(ptFromEvent(e, ov));
    pl.setAttribute("points", pts.map(([x, y]) => `${x * ed.zoom},${y * ed.zoom}`).join(" "));
  }, () => {
    pl.remove();
    if (pts.length < 2) return;
    const xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]);
    addObj({ type: "ink", page, points: pts, color, width: 2,
             rect: [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)] });
  });
}

// ---------------------------------------------------------------- images & signatures
function readImage(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error("Could not read the image."));
    reader.onload = () => {
      const img = new Image();
      img.onerror = () => reject(new Error("Unsupported image."));
      img.onload = () => {
        let data = reader.result;
        // PNG/JPEG go in as-is; other formats are converted to PNG for the PDF
        if (!/^data:image\/(png|jpe?g);/i.test(data)) {
          const c = document.createElement("canvas");
          c.width = img.naturalWidth;
          c.height = img.naturalHeight;
          c.getContext("2d").drawImage(img, 0, 0);
          data = c.toDataURL("image/png");
        }
        resolve({ data, w: img.naturalWidth, h: img.naturalHeight });
      };
      img.src = reader.result;
    };
    reader.readAsDataURL(file);
  });
}

$("#imagePicker").addEventListener("change", async (e) => {
  const f = e.target.files[0];
  e.target.value = "";
  if (!f) return setTool("select");
  try {
    ed.pendingImage = await readImage(f);
    toast("Now click on a page to place the image.");
  } catch (err) {
    toast(err.message, true);
    setTool("select");
  }
});

const sig = { strokes: [], drawing: false };
function openSignature() {
  sig.strokes = [];
  redrawSig();
  $("#sigDialog").showModal();
}
function redrawSig() {
  const c = $("#sigCanvas");
  const ctx = c.getContext("2d");
  ctx.clearRect(0, 0, c.width, c.height);
  ctx.strokeStyle = $("#sigColor").value;
  ctx.lineWidth = 3;
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  sig.strokes.forEach((s) => {
    ctx.beginPath();
    s.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
    if (s.length === 1) ctx.lineTo(s[0][0] + 0.1, s[0][1]);
    ctx.stroke();
  });
}
function sigPt(e) {
  const c = $("#sigCanvas");
  const r = c.getBoundingClientRect();
  return [((e.clientX - r.left) * c.width) / r.width, ((e.clientY - r.top) * c.height) / r.height];
}
$("#sigCanvas").addEventListener("pointerdown", (e) => {
  sig.drawing = true;
  sig.strokes.push([sigPt(e)]);
  e.target.setPointerCapture(e.pointerId);
  redrawSig();
});
$("#sigCanvas").addEventListener("pointermove", (e) => {
  if (!sig.drawing) return;
  sig.strokes[sig.strokes.length - 1].push(sigPt(e));
  redrawSig();
});
$("#sigCanvas").addEventListener("pointerup", () => (sig.drawing = false));
$("#sigColor").addEventListener("input", redrawSig);
$("#sigClear").addEventListener("click", () => { sig.strokes = []; redrawSig(); });
$("#sigCancel").addEventListener("click", () => { $("#sigDialog").close(); setTool("select"); });
$("#sigUpload").addEventListener("change", async (e) => {
  const f = e.target.files[0];
  e.target.value = "";
  if (!f) return;
  try {
    ed.pendingImage = await readImage(f);
    $("#sigDialog").close();
    toast("Now click on a page to place your signature.");
  } catch (err) {
    toast(err.message, true);
  }
});
$("#sigOk").addEventListener("click", () => {
  if (!sig.strokes.length) return toast("Draw your signature first.", true);
  // crop to the drawn area
  const pts = sig.strokes.flat();
  const pad = 6;
  const x0 = Math.max(0, Math.min(...pts.map((p) => p[0])) - pad);
  const y0 = Math.max(0, Math.min(...pts.map((p) => p[1])) - pad);
  const x1 = Math.min(600, Math.max(...pts.map((p) => p[0])) + pad);
  const y1 = Math.min(220, Math.max(...pts.map((p) => p[1])) + pad);
  const out = document.createElement("canvas");
  const k = 2; // export at 2x for a crisp signature
  out.width = (x1 - x0) * k;
  out.height = (y1 - y0) * k;
  out.getContext("2d").drawImage($("#sigCanvas"), x0, y0, x1 - x0, y1 - y0, 0, 0, out.width, out.height);
  ed.pendingImage = { data: out.toDataURL("image/png"), w: out.width, h: out.height };
  $("#sigDialog").close();
  toast("Now click on a page to place your signature.");
});

// ---------------------------------------------------------------- server actions
function payload() {
  return ed.objs
    .filter((o) => !(o.type === "text" && !o.text.trim()))
    .map(({ id, lineIdx, ...rest }) => rest);
}

async function applyPending(quiet = false) {
  if (!ed.objs.length) return;
  const edits = payload();
  if (!edits.length) { ed.objs = []; renderObjects(); return; }
  busy(true, "Applying changes…");
  try {
    const doc = await apiJSON(`/api/editor/${ed.doc.id}/apply`, { edits });
    ed.objs = [];
    select(null);
    setDoc(doc);
    if (!quiet) toast("Changes applied.");
  } finally {
    busy(false);
  }
}

async function pageOp(op, page, order) {
  try {
    await applyPending(true);
    busy(true);
    const doc = await apiJSON(`/api/editor/${ed.doc.id}/pages`, { op, page, order });
    if (op === "delete" && ed.current >= doc.pages.length) ed.current = doc.pages.length - 1;
    setDoc(doc);
  } catch (err) {
    toast(err.message, true);
  } finally {
    busy(false);
  }
}

$("#applyBtn").addEventListener("click", () => applyPending().catch((err) => toast(err.message, true)));

async function undo() {
  if (ed.objs.length) {
    removeObj(ed.objs[ed.objs.length - 1]);
    return;
  }
  if (!ed.doc || !ed.doc.can_undo) return;
  try {
    busy(true);
    setDoc(await apiJSON(`/api/editor/${ed.doc.id}/undo`, {}));
  } catch (err) {
    toast(err.message, true);
  } finally {
    busy(false);
  }
}
$("#undoBtn").addEventListener("click", undo);

$("#downloadBtn").addEventListener("click", async () => {
  try {
    await applyPending(true);
    busy(true, "Preparing download…");
    await saveResponse(await api(`/api/editor/${ed.doc.id}/download`), "edited.pdf");
    toast("Saved to your downloads.");
  } catch (err) {
    toast(err.message, true);
  } finally {
    busy(false);
  }
});

$("#replaceBtn").addEventListener("click", async () => {
  const find = $("#findText").value;
  if (!find) return toast("Enter the text to find.", true);
  try {
    await applyPending(true);
    busy(true, "Replacing…");
    const doc = await apiJSON(`/api/editor/${ed.doc.id}/replace`, {
      find, replace: $("#replaceText").value, match_case: $("#matchCase").checked,
    });
    setDoc(doc);
    toast(doc.replaced ? `Replaced ${doc.replaced} occurrence${doc.replaced > 1 ? "s" : ""}.` : "Text not found.", !doc.replaced);
  } catch (err) {
    toast(err.message, true);
  } finally {
    busy(false);
  }
});

$("#insertPdfFile").addEventListener("change", async (e) => {
  const f = e.target.files[0];
  e.target.value = "";
  if (!f) return;
  try {
    await applyPending(true);
    busy(true, "Inserting…");
    const fd = new FormData();
    fd.append("file", f);
    fd.append("after", String(Number($("#insertAfter").value) - 1));
    setDoc(await (await api(`/api/editor/${ed.doc.id}/insert-pdf`, { method: "POST", body: fd })).json());
    toast("Pages inserted.");
  } catch (err) {
    toast(err.message, true);
  } finally {
    busy(false);
  }
});

$("#zoomSelect").addEventListener("change", (e) => {
  ed.zoom = Number(e.target.value);
  if (ed.doc) renderPages();
});

// ---------------------------------------------------------------- keyboard
document.addEventListener("keydown", (e) => {
  if (!ed.doc || $("#editorUI").classList.contains("hidden")) return;
  const a = document.activeElement;
  const typing = a && (a.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(a.tagName));
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z" && !typing) {
    e.preventDefault();
    undo();
  } else if ((e.key === "Delete" || e.key === "Backspace") && ed.selected && !typing) {
    e.preventDefault();
    removeObj(ed.selected);
  } else if (e.key === "Escape") {
    if (typing && a.isContentEditable) a.blur();
    select(null);
    ed.pendingImage = null;
    setTool("select");
  } else if (!typing && !e.ctrlKey && !e.metaKey) {
    if (e.key === "v") setTool("select");
    if (e.key === "t") setTool("text");
  }
});

function hexToRgba(hex, a) {
  const n = parseInt(hex.slice(1), 16);
  return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`;
}
