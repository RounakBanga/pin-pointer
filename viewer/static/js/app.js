let currentDesignId = null;
let scale = 1;
let panX = 0;
let panY = 0;
let isDragging = false;
let dragStartX = 0;
let dragStartY = 0;
let pinnedPin = null; // { chipRef, pinKey } when clicked to lock card
let hoverTimer = null;

const designSelect = document.getElementById("designSelect");
const fileInput = document.getElementById("fileInput");
const canvasViewport = document.getElementById("canvasViewport");
const canvasStage = document.getElementById("canvasStage");
const svgLayer = document.getElementById("svgLayer");
const pinOverlay = document.getElementById("pinOverlay");
const hoverCard = document.getElementById("hoverCard");
const hoverCardContent = document.getElementById("hoverCardContent");
const flagsPill = document.getElementById("flagsPill");
const flagsDrawer = document.getElementById("flagsDrawer");
const latencyBadge = document.getElementById("latencyBadge");
const liveBadge = document.getElementById("liveBadge");

function applyTransform() {
  canvasStage.style.transform = `translate(${panX}px, ${panY}px) scale(${scale})`;
}

document.getElementById("zoomIn").onclick = () => { scale = Math.min(6, scale * 1.25); applyTransform(); };
document.getElementById("zoomOut").onclick = () => { scale = Math.max(0.3, scale / 1.25); applyTransform(); };
document.getElementById("zoomReset").onclick = () => { scale = 1; panX = 0; panY = 0; applyTransform(); };

canvasViewport.addEventListener("wheel", (e) => {
  e.preventDefault();
  const rect = canvasViewport.getBoundingClientRect();
  const mx = e.clientX - rect.left;
  const my = e.clientY - rect.top;
  const factor = e.deltaY < 0 ? 1.12 : 0.89;
  const nextScale = Math.max(0.3, Math.min(8, scale * factor));
  panX = mx - (mx - panX) * (nextScale / scale);
  panY = my - (my - panY) * (nextScale / scale);
  scale = nextScale;
  applyTransform();
});

canvasViewport.addEventListener("mousedown", (e) => {
  if (e.target.closest(".hover-card") || e.target.classList.contains("pin-hotspot")) return;
  isDragging = true;
  dragStartX = e.clientX - panX;
  dragStartY = e.clientY - panY;
  if (pinnedPin) {
    pinnedPin = null;
    hideHoverCard();
  }
});

window.addEventListener("mousemove", (e) => {
  if (!isDragging) return;
  panX = e.clientX - dragStartX;
  panY = e.clientY - dragStartY;
  applyTransform();
});

window.addEventListener("mouseup", () => { isDragging = false; });

flagsPill.onclick = () => flagsDrawer.classList.toggle("hidden");

async function refreshDesignsList(selectId = null) {
  const res = await fetch("/designs");
  const list = await res.json();
  designSelect.innerHTML = `<option value="">Select schematic…</option>`;
  for (const d of list) {
    const opt = document.createElement("option");
    opt.value = d.design_id;
    opt.textContent = `${d.file_name} (v${d.version})`;
    designSelect.appendChild(opt);
  }
  if (selectId) {
    designSelect.value = selectId;
    await loadDesign(selectId);
  } else if (list.length > 0 && !currentDesignId) {
    // Prefer sample_esp32_audio if present
    const sample = list.find(d => d.file_name.includes("sample_esp32_audio")) || list[0];
    designSelect.value = sample.design_id;
    await loadDesign(sample.design_id);
  }
}

async function loadDesign(designId) {
  if (!designId) return;
  currentDesignId = designId;
  pinnedPin = null;
  hideHoverCard();

  const svgRes = await fetch(`/designs/${designId}/svg`);
  if (svgRes.ok) {
    svgLayer.innerHTML = await svgRes.text();
    const kicadSvg = svgLayer.querySelector("svg");
    if (kicadSvg) {
      const vb = kicadSvg.getAttribute("viewBox");
      if (vb) {
        pinOverlay.setAttribute("viewBox", vb);
        pinOverlay.setAttribute("preserveAspectRatio", kicadSvg.getAttribute("preserveAspectRatio") || "xMidYMid meet");
      }
    }
  } else {
    svgLayer.innerHTML = `<div class="empty-state"><p>SVG preview unavailable.</p></div>`;
  }

  const [pinsRes, flagsRes] = await Promise.all([
    fetch(`/designs/${designId}/pins`),
    fetch(`/designs/${designId}/flags`),
  ]);
  const pinsData = await pinsRes.json();
  const flagsData = await flagsRes.json();

  renderPinHotspots(pinsData.chips || []);
  renderFlags(flagsData.flags || []);
}

function renderPinHotspots(chips) {
  pinOverlay.innerHTML = "";
  const ns = "http://www.w3.org/2000/svg";

  for (const chip of chips) {
    for (const pin of chip.pins) {
      if (pin.x === undefined || pin.y === undefined) continue;
      const circle = document.createElementNS(ns, "circle");
      circle.setAttribute("cx", pin.x);
      circle.setAttribute("cy", pin.y);
      circle.setAttribute("r", "2.4");
      circle.setAttribute("class", "pin-hotspot");
      circle.dataset.chipRef = chip.chip_ref;
      circle.dataset.pinKey = pin.pin_key;

      circle.addEventListener("mouseenter", (e) => {
        if (pinnedPin) return;
        clearTimeout(hoverTimer);
        hoverTimer = setTimeout(() => showSuggestionsForPin(chip.chip_ref, pin.pin_key, e), 45);
      });

      circle.addEventListener("mouseleave", () => {
        clearTimeout(hoverTimer);
        if (!pinnedPin) {
          setTimeout(() => {
            if (!hoverCard.matches(":hover") && !pinnedPin) hideHoverCard();
          }, 120);
        }
      });

      circle.addEventListener("click", (e) => {
        e.stopPropagation();
        pinnedPin = { chipRef: chip.chip_ref, pinKey: pin.pin_key };
        showSuggestionsForPin(chip.chip_ref, pin.pin_key, e);
      });

      pinOverlay.appendChild(circle);
    }
  }
}

function positionHoverCard(clientX, clientY) {
  const rect = canvasViewport.getBoundingClientRect();
  let left = clientX - rect.left + 16;
  let top = clientY - rect.top + 12;

  if (left + 350 > rect.width) left = clientX - rect.left - 356;
  if (top + 260 > rect.height) top = rect.height - 270;
  if (left < 8) left = 8;
  if (top < 8) top = 8;

  hoverCard.style.left = `${left}px`;
  hoverCard.style.top = `${top}px`;
}

function hideHoverCard() {
  hoverCard.classList.add("hidden");
  document.querySelectorAll(".pin-hotspot.active").forEach(el => el.classList.remove("active"));
}

async function showSuggestionsForPin(chipRef, pinKey, mouseEvent) {
  positionHoverCard(mouseEvent.clientX, mouseEvent.clientY);
  document.querySelectorAll(".pin-hotspot.active").forEach(el => el.classList.remove("active"));
  const activeEl = [...pinOverlay.querySelectorAll(".pin-hotspot")].find(
    el => el.dataset.chipRef === chipRef && el.dataset.pinKey === pinKey
  );
  if (activeEl) activeEl.classList.add("active");

  const res = await fetch("/suggest", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ design_id: currentDesignId, chip_ref: chipRef, pin: pinKey }),
  });
  if (!res.ok) return;
  const data = await res.json();
  latencyBadge.textContent = `${data.meta.latency_ms} ms`;
  renderHoverCard(data);
  hoverCard.classList.remove("hidden");
}

function iconForLabel(label) {
  const fam = label.split(":")[0];
  if (fam === "resistor") {
    return `<svg class="hc-icon" viewBox="0 0 36 20" fill="none" stroke="currentColor" stroke-width="1.8">
      <line x1="0" y1="10" x2="7" y2="10"/><rect x="7" y="5" width="22" height="10" rx="1"/><line x1="29" y1="10" x2="36" y2="10"/>
    </svg>`;
  }
  if (fam === "capacitor") {
    return `<svg class="hc-icon" viewBox="0 0 36 20" fill="none" stroke="currentColor" stroke-width="1.8">
      <line x1="0" y1="10" x2="15" y2="10"/><line x1="15" y1="3" x2="15" y2="17"/><line x1="21" y1="3" x2="21" y2="17"/><line x1="21" y1="10" x2="36" y2="10"/>
    </svg>`;
  }
  if (fam === "diode" || fam === "led" || fam === "tvs_esd") {
    return `<svg class="hc-icon" viewBox="0 0 36 20" fill="none" stroke="currentColor" stroke-width="1.8">
      <line x1="0" y1="10" x2="12" y2="10"/><polygon points="12,4 24,10 12,16"/><line x1="24" y1="4" x2="24" y2="16"/><line x1="24" y1="10" x2="36" y2="10"/>
    </svg>`;
  }
  if (fam === "switch") {
    return `<svg class="hc-icon" viewBox="0 0 36 20" fill="none" stroke="currentColor" stroke-width="1.8">
      <line x1="0" y1="13" x2="11" y2="13"/><circle cx="12" cy="13" r="2"/><line x1="13" y1="12" x2="24" y2="5"/><circle cx="24" cy="13" r="2"/><line x1="25" y1="13" x2="36" y2="13"/>
    </svg>`;
  }
  // IC / connector / crystal default
  return `<svg class="hc-icon" viewBox="0 0 36 20" fill="none" stroke="currentColor" stroke-width="1.6">
    <rect x="9" y="3" width="18" height="14" rx="1.5"/>
    <line x1="3" y1="7" x2="9" y2="7"/><line x1="3" y1="13" x2="9" y2="13"/>
    <line x1="27" y1="7" x2="33" y2="7"/><line x1="27" y1="13" x2="33" y2="13"/>
  </svg>`;
}

function renderHoverCard(data) {
  const tgt = data.target;
  let html = `
    <div class="hc-header">
      <span class="hc-title">${tgt.chip_ref}.${tgt.pin}</span>
      <span class="hc-funcs">${tgt.functions.slice(0, 3).join(" · ")}</span>
    </div>
  `;

  if (data.abstain) {
    html += `<div class="hc-abstain">Not enough examples for this pin.</div>`;
  } else {
    for (const item of data.top3) {
      const pct = Math.round(item.seen_in.fraction * 100);
      const ruleNote = item.reasons.find(r => r.type === "rule");
      html += `
        <div class="hc-row">
          ${iconForLabel(item.label.raw)}
          <div class="hc-body">
            <div class="hc-top">
              <span class="hc-label">${item.label.raw}</span>
              <span class="hc-pct">${pct}% (n=${item.seen_in.n})</span>
            </div>
            <div class="hc-sub">${item.wiring}</div>
            ${ruleNote ? `<div class="hc-rule">${ruleNote.text}</div>` : ""}
          </div>
        </div>
      `;
    }
  }
  hoverCardContent.innerHTML = html;
}

function renderFlags(flags) {
  if (!flags.length) {
    flagsPill.classList.add("hidden");
    flagsDrawer.classList.add("hidden");
    return;
  }
  flagsPill.classList.remove("hidden");
  flagsPill.textContent = `${flags.length} Omission${flags.length > 1 ? "s" : ""}`;
  flagsDrawer.innerHTML = `<strong>Omission Flags:</strong>` +
    flags.map(f => `<div>• <span class="mono">${f.chip_ref}.${f.pin}</span>: ${f.description}</div>`).join("");
}

designSelect.onchange = () => loadDesign(designSelect.value);

fileInput.onchange = async () => {
  if (!fileInput.files.length) return;
  const formData = new FormData();
  formData.append("file", fileInput.files[0]);
  const res = await fetch("/designs", { method: "POST", body: formData });
  const data = await res.json();
  await refreshDesignsList(data.design_id);
};

function connectSSE() {
  const evtSource = new EventSource("/events");
  evtSource.onopen = () => {
    liveBadge.textContent = "LIVE";
    liveBadge.className = "badge badge-live";
  };
  evtSource.addEventListener("design_updated", async (e) => {
    const payload = JSON.parse(e.data);
    await refreshDesignsList(payload.design_id);
  });
  evtSource.onerror = () => {
    liveBadge.textContent = "RECONNECTING";
    liveBadge.className = "badge badge-idle";
  };
}

refreshDesignsList();
connectSSE();
