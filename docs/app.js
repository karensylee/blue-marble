(async function () {
  const root = document.getElementById("events-root");
  const lightbox = document.getElementById("lightbox");
  const lbImg = document.getElementById("lightbox-img");
  const lbCap = document.getElementById("lightbox-cap");
  const lbClose = document.getElementById("lightbox-close");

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
  } catch (err) {
    root.innerHTML = `<p class="loading">Could not load events.json (${err.message}).</p>`;
  }

  function renderEvent(ev) {
    const card = document.createElement("article");
    card.className = "event-card";
    card.id = ev.id;

    let activeIdx = ev.frames.findIndex((f) => f.featured);
    if (activeIdx < 0) activeIdx = 0;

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
              <p>Regional crop from the full-resolution Water Hemisphere composite. Click to enlarge.</p>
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
    const cropImg = card.querySelector(".crop-img");
    const cropBtn = card.querySelector(".crop-thumb");
    const tsPrimary = card.querySelector(".timestamp-primary");
    const tsScans = card.querySelector(".timestamp-scans");
    const frameNote = card.querySelector(".frame-note");
    const controls = card.querySelector(".frame-controls");

    let buttons = [];
    let slider = null;

    if (ev.frames.length > 1) {
      const btnRow = document.createElement("div");
      btnRow.className = "frame-buttons";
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

    function selectFrame(idx) {
      activeIdx = idx;
      const fr = ev.frames[idx];
      diskImg.src = fr.full_img;
      diskImg.alt = `${ev.title} — Water Hemisphere Blue Marble (${fr.hst})`;
      cropImg.src = fr.crop_img;
      cropImg.alt = `${ev.crop_label} (${fr.hst})`;
      tsPrimary.textContent = `${fr.hst}  ·  ${fr.utc}`;
      tsScans.textContent = `Himawari-9: ${fr.himawari_scan}   |   GOES-18: ${fr.goes_scan}`;
      frameNote.textContent = fr.note || "";
      buttons.forEach((b, i) => b.classList.toggle("active", i === idx));
      if (slider) slider.value = String(idx);
    }

    diskBtn.addEventListener("click", () => {
      const fr = ev.frames[activeIdx];
      openLightbox(fr.full_img, `${ev.title} (${fr.label}) — ${fr.hst} / ${fr.utc} · Himawari-9 + GOES-18 composite`);
    });
    cropBtn.addEventListener("click", () => {
      const fr = ev.frames[activeIdx];
      openLightbox(fr.crop_img, `${ev.crop_label} (${fr.label}) — ${fr.hst} / ${fr.utc}`);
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
