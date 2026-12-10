(async function () {
  const section = document.getElementById("distortion");
  if (!section) return;

  const lightbox = document.getElementById("lightbox");
  const lbImg = document.getElementById("lightbox-img");
  const lbCap = document.getElementById("lightbox-cap");

  function openLightbox(src, caption) {
    lbImg.src = src;
    lbImg.alt = caption;
    lbCap.textContent = caption;
    lightbox.hidden = false;
    document.body.style.overflow = "hidden";
  }

  section.querySelectorAll(".dist-zoom").forEach((btn) => {
    btn.addEventListener("click", () => openLightbox(btn.dataset.src, btn.dataset.caption));
  });

  const esc = (s) =>
    String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  const fmt = (v, d = 1) => (v === null || v === undefined || Number.isNaN(v) ? "–" : Number(v).toFixed(d));
  const pct = (v) => `${Math.round(v * 100)}%`;

  let data;
  try {
    const res = await fetch("distortion.json");
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    data = await res.json();
  } catch (err) {
    section.querySelectorAll("tbody .loading").forEach((td) => {
      td.textContent = `Could not load distortion.json (${err.message}).`;
    });
    return;
  }

  // Instrument specs
  const instBody = section.querySelector("#instrument-table tbody");
  instBody.innerHTML = "";
  for (const key of ["himawari", "goes"]) {
    const inst = data.instruments[key];
    const lon = `${Math.abs(inst.sublon).toFixed(1)}°${inst.sublon > 0 ? "E" : "W"}`;
    const nav =
      inst.navigation_typical_km != null
        ? `&lt; ${fmt(inst.navigation_km)} km (≈${fmt(inst.navigation_typical_km)} km typical)`
        : `${fmt(inst.navigation_km)} km (3σ requirement)`;
    inst.bands.forEach((b, i) => {
      const tr = document.createElement("tr");
      if (i === 0) tr.className = "group-start";
      tr.innerHTML = `
        ${i === 0 ? `<th scope="rowgroup" rowspan="${inst.bands.length}"><span class="sat-dot sat-${key}"></span>${esc(inst.satellite)} ${esc(inst.instrument)}<br><span class="muted">${lon}, 35,786 km</span></th>` : ""}
        <td>${esc(b.band)}</td>
        <td class="num">${fmt(b.nadir_km)} km</td>
        <td class="num">${fmt(b.ifov_urad)} µrad</td>
        ${i === 0 ? `<td rowspan="${inst.bands.length}">${nav}</td><td rowspan="${inst.bands.length}">${esc(inst.used_note)}</td>` : ""}
      `;
      instBody.appendChild(tr);
    });
  }

  // Error growth by zenith angle
  const vzaBody = section.querySelector("#vza-table tbody");
  vzaBody.innerHTML = "";
  for (const r of data.vza_table) {
    const tr = document.createElement("tr");
    const heat = Math.min(1, Math.log2(r.area) / 3);
    tr.innerHTML = `
      <th scope="row">${r.vza}°${r.vza === 0 ? " (nadir)" : ""}</th>
      <td class="num">${r.distance_km.toLocaleString()} km</td>
      <td class="num">${fmt(r.tangential, 2)}×</td>
      <td class="num">${fmt(r.radial, 2)}×</td>
      <td class="num"><span class="heat" style="--heat:${heat.toFixed(3)}">${fmt(r.area, 2)}×</span></td>
      <td class="num">${fmt(0.5 * r.radial, 2)} / ${fmt(r.radial, 2)} / ${fmt(2 * r.radial, 2)} km</td>
      <td class="num">${fmt(r.radial, 2)} km</td>
      <td class="num">${fmt(r.parallax_10km)} km</td>
    `;
    vzaBody.appendChild(tr);
  }

  // Location error budget
  const locBody = section.querySelector("#location-table tbody");
  locBody.innerHTML = "";
  const satCells = (s) =>
    s && s.visible && s.vza_deg <= 85
      ? `<td class="num">${fmt(s.vza_deg)}°</td>
         <td class="num"><span class="heat" style="--heat:${Math.min(1, Math.log2(s.area_factor) / 3).toFixed(3)}">${fmt(s.area_factor, 2)}×</span></td>
         <td class="num">${fmt(s.navigation_km, 2)} km</td>
         <td class="num">${fmt(s.parallax_km)} km</td>`
      : `<td class="muted span-note" colspan="4">${s && s.visible ? `VZA ${fmt(s.vza_deg)}°, too oblique` : "beyond horizon"}</td>`;
  for (const loc of data.locations) {
    const w = loc.weight_himawari;
    let uses = "–";
    if (w !== null) {
      if (w >= 0.995) uses = '<span class="sat-dot sat-himawari"></span>Himawari-9';
      else if (w <= 0.005) uses = '<span class="sat-dot sat-goes"></span>GOES-18';
      else uses = `${Math.round(w * 100)}% Himawari-9 · ${Math.round((1 - w) * 100)}% GOES-18`;
    }
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <th scope="row">${esc(loc.name)}<br><span class="muted">${fmt(Math.abs(loc.lat), 2)}°${loc.lat >= 0 ? "N" : "S"}, ${fmt(Math.abs(loc.lon), 2)}°${loc.lon >= 0 ? "E" : "W"}</span></th>
      ${satCells(loc.himawari)}
      ${satCells(loc.goes)}
      <td>${uses}</td>
    `;
    locBody.appendChild(tr);
  }

  // Coverage numbers in the prose
  const cov = data.coverage;
  const setText = (id, text) => {
    const el = document.getElementById(id);
    if (el) el.textContent = text;
  };
  setText("cov-single", pct(Math.max(cov.himawari.lt2, cov.goes.lt2)));
  setText("cov-blend", pct(cov.blend.lt2));
  setText("cov-maxvza", `${Math.round(cov.max_vza_within_60lat)}°`);
  setText("gap-eq", `${Math.round(cov.seam_gap_km)} km`);
  setText("gap-60", `${Math.round(cov.seam_gap_60_km)} km`);
  setText("out-px", fmt(data.composite_pixel_km, 2));

  // Overlay viewer
  const hnl = data.locations.find((l) => l.name.startsWith("Honolulu"));
  const scanH = data.frame.himawari_scan.replace("T", " ").replace("Z", " UTC");
  const scanG = data.frame.goes_scan.replace("T", " ").replace("Z", " UTC");
  const views = {
    himawari: {
      base: "img/distortion/himawari.jpg",
      overlay: "img/distortion/himawari_overlay.webp",
      annotated: "img/distortion/himawari_annotated.png",
      alt: `Himawari-9 native full disk, scan ${scanH}`,
      html: `
        <h4>Himawari-9 AHI · nadir 140.7°E</h4>
        <p>Scan ${esc(scanH)}. Sharpest over New Guinea and northern Australia. Red closes in on the east, where the
        disk curves away. That is where Hawaiʻi sits.</p>
        <dl>
          <dt>Honolulu</dt><dd>VZA ${fmt(hnl.himawari.vza_deg)}° · ${fmt(hnl.himawari.radial_factor, 1)}× longer pixels · ${fmt(hnl.himawari.area_factor, 1)}× area</dd>
          <dt>1 km bands there</dt><dd>${fmt(hnl.himawari.radial_factor * 1.0, 2)} km toward nadir</dd>
          <dt>Navigation error</dt><dd>up to ${fmt(hnl.himawari.navigation_km, 2)} km</dd>
          <dt>10 km cloud top</dt><dd>shifted ${fmt(hnl.himawari.parallax_km)} km east (bearing 79°) of its true position</dd>
        </dl>`,
    },
    goes: {
      base: "img/distortion/goes.jpg",
      overlay: "img/distortion/goes_overlay.webp",
      annotated: "img/distortion/goes_annotated.png",
      alt: `GOES-18 native full disk, scan ${scanG}`,
      html: `
        <h4>GOES-18 ABI · nadir 137.2°W</h4>
        <p>Scan ${esc(scanG)}. Hawaiʻi and all three hurricanes sit in the clear, low-distortion zone. Asia and
        Australia are beyond its western horizon.</p>
        <dl>
          <dt>Honolulu</dt><dd>VZA ${fmt(hnl.goes.vza_deg)}° · ${fmt(hnl.goes.radial_factor, 2)}× longer pixels · ${fmt(hnl.goes.area_factor, 2)}× area</dd>
          <dt>2 km MCMIP pixels there</dt><dd>${fmt(hnl.goes.radial_factor * 2.0, 2)} km toward nadir</dd>
          <dt>Navigation error</dt><dd>up to ${fmt(hnl.goes.navigation_km, 2)} km</dd>
          <dt>10 km cloud top</dt><dd>shifted ${fmt(hnl.goes.parallax_km)} km northwest (bearing 314°) of its true position</dd>
        </dl>`,
    },
    composite: {
      base: "img/distortion/composite.jpg",
      overlay: "img/distortion/composite_overlay.webp",
      annotated: "img/distortion/composite_annotated.png",
      alt: "bluemarble Himawari-9 and GOES-18 composite of the Water Hemisphere",
      html: `
        <h4>Combined · virtual view over 178.25°W</h4>
        <p>Red shows the <em>source</em> pixel area actually blended into each output pixel. The two clear lobes are
        the satellites' nadirs. The cyan dashed line is the seam where they hand over at equal zenith angles.</p>
        <dl>
          <dt>Disk under 2× area</dt><dd>${pct(cov.blend.lt2)} (vs ${pct(cov.himawari.lt2)} from either satellite alone)</dd>
          <dt>Worst on the equator</dt><dd>1.63× area on the seam, VZA 47° from both</dd>
          <dt>Honolulu</dt><dd>100% GOES-18 · ${fmt(hnl.goes.area_factor, 2)}× area instead of ${fmt(hnl.himawari.area_factor, 1)}×</dd>
          <dt>Seam parallax</dt><dd>${Math.round(cov.seam_gap_km)} km between the two views of a 10 km cloud top</dd>
        </dl>`,
    },
  };

  const base = document.getElementById("dist-base");
  const overlay = document.getElementById("dist-overlay");
  const text = document.getElementById("dist-view-text");
  const slider = document.getElementById("dist-opacity");
  const sliderVal = document.getElementById("dist-opacity-val");
  const annotatedBtn = document.getElementById("dist-annotated");
  const tabs = section.querySelectorAll(".dist-tabs [data-view]");
  let current = "himawari";

  function show(key) {
    const v = views[key];
    current = key;
    base.src = v.base;
    base.alt = v.alt;
    overlay.src = v.overlay;
    text.innerHTML = v.html;
    tabs.forEach((t) => {
      const on = t.dataset.view === key;
      t.classList.toggle("active", on);
      t.setAttribute("aria-selected", on ? "true" : "false");
    });
  }

  tabs.forEach((t) => t.addEventListener("click", () => show(t.dataset.view)));
  slider.addEventListener("input", () => {
    overlay.style.opacity = String(slider.value / 100);
    sliderVal.textContent = `${slider.value}%`;
  });
  annotatedBtn.addEventListener("click", () => {
    const v = views[current];
    openLightbox(v.annotated, `${v.alt} · annotated distortion figure`);
  });

  Object.values(views).forEach((v) => {
    const i = new Image();
    i.src = v.overlay;
  });
  show("himawari");
})();
