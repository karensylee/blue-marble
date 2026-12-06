(async function () {
  const root = document.getElementById("events-root");
  const timelineRoot = document.getElementById("timeline-root");
  const lightbox = document.getElementById("lightbox");
  const lbImg = document.getElementById("lightbox-img");
  const lbCap = document.getElementById("lightbox-cap");
  const lbClose = document.getElementById("lightbox-close");

  const eventControllers = new Map();

  // Synchronized Hero Teaser Video Controls (Speedy-Splat style autoplay)
  const vFull = document.getElementById("teaser-full");
  const vCrop = document.getElementById("teaser-crop");
  const toggleBtn = document.getElementById("teaser-toggle");
  const restartBtn = document.getElementById("teaser-restart");
  const speedBtns = document.querySelectorAll(".speed-btn");

  if (vFull && vCrop) {
    const videos = [vFull, vCrop];

    function syncPlay() {
      const t = vFull.currentTime;
      vCrop.currentTime = t;
      videos.forEach((v) => v.play().catch(() => {}));
      if (toggleBtn) {
        toggleBtn.textContent = "⏸ Pause";
        toggleBtn.classList.add("active");
      }
    }

    function syncPause() {
      videos.forEach((v) => v.pause());
      if (toggleBtn) {
        toggleBtn.textContent = "▶ Play";
        toggleBtn.classList.remove("active");
      }
    }

    function toggleBoth() {
      if (vFull.paused) syncPlay();
      else syncPause();
    }

    videos.forEach((v) => v.addEventListener("click", toggleBoth));
    if (toggleBtn) toggleBtn.addEventListener("click", toggleBoth);
    if (restartBtn) {
      restartBtn.addEventListener("click", () => {
        videos.forEach((v) => {
          v.currentTime = 0;
        });
        syncPlay();
      });
    }
    speedBtns.forEach((btn) => {
      btn.addEventListener("click", () => {
        const rate = Number(btn.dataset.rate || "1");
        videos.forEach((v) => {
          v.playbackRate = rate;
        });
        speedBtns.forEach((b) => b.classList.toggle("active", b === btn));
      });
    });

    // Keep crop locked to full-disk whenever the loop wraps
    vFull.addEventListener("seeking", () => {
      if (Math.abs(vCrop.currentTime - vFull.currentTime) > 0.15) {
        vCrop.currentTime = vFull.currentTime;
      }
    });
    vFull.addEventListener("timeupdate", () => {
      if (!vFull.paused && Math.abs(vCrop.currentTime - vFull.currentTime) > 0.25) {
        vCrop.currentTime = vFull.currentTime;
      }
    });
  }

  function openLightbox(src, caption) {
    lbImg.src = src;
    lbImg.alt = caption;
    lbCap.textContent = caption;
    lightbox.hidden = false;
    document.body.style.overflow = "hidden";
  }

  function closeLightbox() {
    lightbox.hidden = true;
    lbImg.src = "";
    document.body.style.overflow = "";
  }

  lbClose.addEventListener("click", closeLightbox);
  lightbox.addEventListener("click", (e) => {
    if (e.target === lightbox) closeLightbox();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !lightbox.hidden) closeLightbox();
  });

  try {
    const res = await fetch("events.json");
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();

    root.innerHTML = "";
    for (const ev of data.events) {
      root.appendChild(renderEvent(ev));
    }

    if (timelineRoot && Array.isArray(data.timeline)) {
      timelineRoot.innerHTML = "";
      for (const item of data.timeline) {
        timelineRoot.appendChild(renderTimelineItem(item));
      }
    }
  } catch (err) {
    root.innerHTML = `<p class="loading">Could not load events.json (${err.message}).</p>`;
  }

  function renderTimelineItem(item) {
    const li = document.createElement("li");
    li.className = "timeline-item";
    li.innerHTML = `
      <button type="button" class="timeline-btn">
        <div class="tl-top">
          <span class="tl-tag">${escapeHtml(item.tag || "Event")}</span>
          <span class="tl-dot" aria-hidden="true"></span>
        </div>
        <div class="tl-date">${escapeHtml(item.date)}</div>
        <div class="tl-title">${escapeHtml(item.title)}</div>
        <p class="tl-detail">${escapeHtml(item.detail)}</p>
      </button>
    `;
    li.querySelector("button").addEventListener("click", () => {
      const ctrl = eventControllers.get(item.event_id);
      if (ctrl && item.frame_id) {
        ctrl.selectFrameById(item.frame_id);
      }
      const el = document.getElementById(item.event_id);
      if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
    });
    return li;
  }

  function renderEvent(ev) {
    const card = document.createElement("article");
    card.className = "event-card";
    card.id = ev.id;

    let activeIdx = ev.frames.findIndex((f) => f.featured);
    if (activeIdx < 0) activeIdx = 0;
    let showingGif = false;

    card.innerHTML = `
      <div class="event-grid">
        <div class="disk-pane">
          <button class="disk-btn" type="button" aria-label="View full-resolution Blue Marble">
            <img class="disk-img" loading="lazy" alt="" />
            <span class="zoom-hint">Click for full-res (2048 px)</span>
          </button>
          <div class="frame-controls"></div>
        </div>
        <div class="info-pane">
          <div class="meta-row">
            <span class="badge">${escapeHtml(ev.category)}</span>
            <span class="date-chip">${escapeHtml(ev.date_label)}</span>
          </div>
          <h2>${escapeHtml(ev.title)}</h2>
          <p class="subtitle">${escapeHtml(ev.subtitle)}</p>
          <p class="summary">${escapeHtml(ev.summary)}</p>
          <div class="timestamp-box">
            <div class="timestamp-primary"></div>
            <div class="timestamp-scans"></div>
            <p class="frame-note"></p>
          </div>
          <div class="crop-block">
            <button class="crop-thumb" type="button" aria-label="View regional zoom crop">
              <img class="crop-img" loading="lazy" alt="" />
            </button>
            <div class="crop-meta">
              <h3>${escapeHtml(ev.crop_label)}</h3>
              <p class="crop-desc">Regional crop with thin yellow Hawaiian Islands outline. Click to enlarge.</p>
            </div>
          </div>
          <div class="sources">
            <strong>Sources:</strong>
            ${ev.sources.map((s) => `<a href="${escapeAttr(s.url)}" target="_blank" rel="noopener">${escapeHtml(s.label)}</a>`).join("")}
          </div>
        </div>
      </div>
    `;

    const diskImg = card.querySelector(".disk-img");
    const diskBtn = card.querySelector(".disk-btn");
    const zoomHint = card.querySelector(".zoom-hint");
    const cropImg = card.querySelector(".crop-img");
    const cropBtn = card.querySelector(".crop-thumb");
    const cropDesc = card.querySelector(".crop-desc");
    const tsPrimary = card.querySelector(".timestamp-primary");
    const tsScans = card.querySelector(".timestamp-scans");
    const frameNote = card.querySelector(".frame-note");
    const controls = card.querySelector(".frame-controls");

    const buttons = [];
    let gifBtn = null;
    let slider = null;

    if (ev.frames.length > 1 || ev.gif) {
      const btnRow = document.createElement("div");
      btnRow.className = "frame-buttons";

      if (ev.gif) {
        gifBtn = document.createElement("button");
        gifBtn.type = "button";
        gifBtn.className = "frame-btn gif-btn";
        gifBtn.textContent = "▶ Animated GIF";
        gifBtn.addEventListener("click", () => showGif());
        btnRow.appendChild(gifBtn);
      }

      ev.frames.forEach((fr, idx) => {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "frame-btn";
        b.textContent = fr.label;
        b.addEventListener("click", () => selectFrame(idx));
        btnRow.appendChild(b);
        buttons.push(b);
      });
      controls.appendChild(btnRow);

      if (ev.frames.length > 1) {
        const wrap = document.createElement("div");
        wrap.className = "frame-slider-wrap";
        wrap.innerHTML = `<span>${escapeHtml(ev.frames[0].label)}</span>`;
        slider = document.createElement("input");
        slider.type = "range";
        slider.className = "frame-slider";
        slider.min = "0";
        slider.max = String(ev.frames.length - 1);
        slider.step = "1";
        slider.value = String(activeIdx);
        slider.setAttribute("aria-label", `Scrub frames for ${ev.title}`);
        slider.addEventListener("input", () => selectFrame(Number(slider.value)));
        wrap.appendChild(slider);
        const endLbl = document.createElement("span");
        endLbl.textContent = ev.frames[ev.frames.length - 1].label;
        wrap.appendChild(endLbl);
        controls.appendChild(wrap);
      }
    }

    function selectFrame(idx) {
      showingGif = false;
      activeIdx = idx;
      const fr = ev.frames[idx];
      diskImg.src = fr.full_img;
      diskImg.alt = `${ev.title} — Pacific Blue Marble (${fr.hst})`;
      zoomHint.textContent = "Click for full-res (2048 px)";
      cropImg.src = fr.crop_img;
      cropImg.alt = `${ev.crop_label} (${fr.hst})`;
      cropDesc.textContent = "Regional crop with thin yellow Hawaiian Islands outline. Click to enlarge.";
      tsPrimary.textContent = `${fr.hst}  ·  ${fr.utc}`;
      tsScans.textContent = `Himawari-9: ${fr.himawari_scan}   |   GOES-18: ${fr.goes_scan}`;
      frameNote.textContent = fr.note || "";
      buttons.forEach((b, i) => b.classList.toggle("active", i === idx));
      if (gifBtn) gifBtn.classList.remove("active");
      if (slider) slider.value = String(idx);
    }

    function showGif() {
      if (!ev.gif) return;
      showingGif = true;
      diskImg.src = ev.gif;
      diskImg.alt = `${ev.title} — Animated Pacific Blue Marble GIF`;
      zoomHint.textContent = "Animated GIF · Click to enlarge";
      if (ev.crop_gif) {
        cropImg.src = ev.crop_gif;
        cropImg.alt = `${ev.crop_label} — Animated GIF`;
        cropDesc.textContent = "Animated regional zoom GIF with thin yellow Hawaiian Islands outline. Click to enlarge.";
      }
      const seqIds = ev.gif_frames || ev.frames.map((f) => f.id);
      tsPrimary.textContent = `Animated Sequence (${seqIds.length} geostationary frames)`;
      tsScans.textContent = `Projection: nsper (35,786 km)  ·  Himawari-9 + GOES-18`;
      frameNote.textContent = "Looping the event sequence; click any timestamp button or drag the slider to inspect a 2048 px still.";
      buttons.forEach((b) => b.classList.remove("active"));
      if (gifBtn) gifBtn.classList.add("active");
    }

    diskBtn.addEventListener("click", () => {
      if (showingGif && ev.gif) {
        openLightbox(ev.gif, `${ev.title} — Animated Pacific Blue Marble (Himawari-9 + GOES-18, nsper 35,786 km)`);
        return;
      }
      const fr = ev.frames[activeIdx];
      openLightbox(fr.full_img, `${ev.title} (${fr.label}) — ${fr.hst} / ${fr.utc} · Himawari-9 + GOES-18 composite`);
    });
    cropBtn.addEventListener("click", () => {
      if (showingGif && ev.crop_gif) {
        openLightbox(ev.crop_gif, `${ev.crop_label} — Animated regional zoom GIF`);
        return;
      }
      const fr = ev.frames[activeIdx];
      openLightbox(fr.crop_img, `${ev.crop_label} (${fr.label}) — ${fr.hst} / ${fr.utc}`);
    });

    eventControllers.set(ev.id, {
      selectFrameById(id) {
        const idx = ev.frames.findIndex((f) => f.id === id);
        if (idx >= 0) selectFrame(idx);
      },
    });

    selectFrame(activeIdx);
    return card;
  }

  function escapeHtml(str) {
    return String(str).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }
  function escapeAttr(str) {
    return escapeHtml(str);
  }
})();
