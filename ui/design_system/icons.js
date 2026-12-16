/* REYAI Design System — Minimal 1.5px Stroke Icons & Brand SVG Helpers (Safe DOM API, zero innerHTML) */
const SVG_NS = "http://www.w3.org/2000/svg";

const ICON_PATHS = {
  home: ["M3 10.5L12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"],
  chat: ["M4 5h16a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H8l-4 3V6a1 1 0 0 1 1-1z"],
  tasks: ["M9 11l2 2 4-4", "M4 5h16v14H4z"],
  skills: ["M12 3l2.5 5.5L20 11l-5.5 2.5L12 19l-2.5-5.5L4 11l5.5-2.5z"],
  health: ["M3 12h4l3-7 4 14 3-7h4"],
  widgets: ["M4 4h7v7H4z", "M13 4h7v7h-7z", "M4 13h7v7H4z", "M13 13h7v7h-7z"],
  settings: ["M12 8.5a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7z", "M12 3v2M12 19v2M3 12h2M19 12h2M5.6 5.6l1.4 1.4M17 17l1.4 1.4M18.4 5.6L17 7M7 17l-1.4 1.4"],
  shield: ["M12 3l7 3v6c0 4.5-3 7.8-7 9-4-1.2-7-4.5-7-9V6l7-3z"],
  mobile: ["M7 3h10a1 1 0 0 1 1 1v16a1 1 0 0 1-1 1H7a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1z", "M11 18h2"],
  bell: ["M6 9a6 6 0 0 1 12 0c0 4 2 5 2 5H4s2-1 2-5", "M10 18a2 2 0 0 0 4 0"],
  lock: ["M6 11h12v9H6z", "M8 11V7a4 4 0 0 1 8 0v4"],
  plus: ["M12 5v14M5 12h14"],
  arrowRight: ["M5 12h14M13 6l6 6-6 6"],
  check: ["M5 12l5 5L19 7"],
  user: ["M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8z", "M5 20a7 7 0 0 1 14 0"],
  qr: ["M4 4h6v6H4z", "M14 4h6v6h-6z", "M4 14h6v6H4z", "M14 14h3v3h-3zM18 17h2v3h-2z"],
  learn: ["M4 19.5A2.5 2.5 0 0 1 6.5 17H20", "M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"],
  summary: ["M8 6h13", "M8 12h13", "M8 18h13", "M3.5 6h.01", "M3.5 12h.01", "M3.5 18h.01"],
  code: ["M16 18l6-6-6-6", "M8 6l-6 6 6 6", "M14 4l-4 16"],
  coach: ["M22 10l-10-5-10 5 10 5 10-5z", "M6 12v5c0 1.7 2.7 3 6 3s6-1.3 6-3v-5", "M22 10v6"],
  edit: ["M12 20h9", "M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"],
  refresh: ["M3 12a9 9 0 0 1 15-6.7L21 8", "M21 3v5h-5", "M21 12a9 9 0 0 1-15 6.7L3 16", "M3 21v-5h5"],
  close: ["M18 6L6 18", "M6 6l12 12"],
  file: ["M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z", "M14 2v6h6", "M8 13h8", "M8 17h5"],
  upload: ["M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4", "M17 8l-5-5-5 5", "M12 3v12"],
  image: ["M3 5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z", "M8.5 10a1.5 1.5 0 1 0 0-3 1.5 1.5 0 0 0 0 3z", "M21 15l-5-5L5 21"],
  sun: ["M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8z", "M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"],
  moon: ["M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"],
  crop: ["M6 2v14a2 2 0 0 0 2 2h14", "M18 22V8a2 2 0 0 0-2-2H2"],
  download: ["M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4", "M7 10l5 5 5-5", "M12 15V3"],
  folder: ["M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"],
  chevronDown: ["M6 9l6 6 6-6"]
};

export function createIcon(name, size = 18) {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("width", String(size));
  svg.setAttribute("height", String(size));
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "1.65");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  svg.setAttribute("aria-hidden", "true");
  for (const d of (ICON_PATHS[name] || ICON_PATHS.home)) {
    const p = document.createElementNS(SVG_NS, "path");
    p.setAttribute("d", d);
    svg.appendChild(p);
  }
  return svg;
}

export function createReyhanFiliziMark(size = 24) {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 512 512");
  svg.setAttribute("width", String(size));
  svg.setAttribute("height", String(size));
  svg.setAttribute("aria-hidden", "true");

  const p1 = document.createElementNS(SVG_NS, "path");
  p1.setAttribute("d", "M 224 60 C 144 124 104 218 110 314 C 116 382 160 430 218 448 C 220 356 244 260 292 182 C 278 128 254 88 224 60 Z");
  p1.setAttribute("fill", "currentColor");

  const p2 = document.createElementNS(SVG_NS, "path");
  p2.setAttribute("d", "M 378 168 C 312 206 266 280 258 374 C 256 402 256 426 258 448 C 338 432 398 372 406 290 C 412 238 402 196 378 168 Z");
  p2.setAttribute("fill", "var(--leaf-accent)");

  svg.append(p1, p2);
  return svg;
}

export function createReyhanBlossomMotif(size = 36) {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 128 128");
  svg.setAttribute("width", String(size));
  svg.setAttribute("height", String(size));
  svg.setAttribute("aria-hidden", "true");
  const parts = [
    ["M 64 14 C 76 28 80 44 74 58 C 68 62 60 62 54 58 C 48 44 52 28 64 14 Z", "1"],
    ["M 54 64 C 34 52 18 58 14 76 C 28 86 46 84 56 72 Z", "0.82"],
    ["M 74 64 C 94 52 110 58 114 76 C 100 86 82 84 72 72 Z", "0.82"],
    ["M 56 84 C 40 84 28 92 26 106 C 38 110 52 104 58 92 Z", "0.58"],
    ["M 72 84 C 88 84 100 92 102 106 C 90 110 76 104 70 92 Z", "0.58"],
    ["M 61.5 64 H 66.5 V 116 H 61.5 Z", "0.72"],
  ];
  for (const [d, op] of parts) {
    const p = document.createElementNS(SVG_NS, "path");
    p.setAttribute("d", d);
    p.setAttribute("fill", "var(--botanical)");
    p.setAttribute("opacity", op);
    svg.appendChild(p);
  }
  return svg;
}

export function createBrandHeaderLockup(finalist = "finalist_1", height = 22) {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("aria-label", "REYAI");

  const EYAI = [
    ["M 0 0 H 62.0 V 13.0 H 14.0 V 42.6 H 54.5 V 55.4 H 14.0 V 87.0 H 63.5 V 100 H 0 Z", "translate(90.5,0)", false],
    ["M 0 0 H 15.8 L 37.0 37.8 L 58.2 0 H 74.0 L 44.0 53.5 V 100 H 30.0 V 53.5 Z", "translate(166.5,0)", false],
    ["M 31.4 0 H 46.6 L 78.0 100 H 63.5 L 56.0 76.0 H 22.0 L 14.5 100 H 0 Z M 39.0 22.0 L 26.1 63.0 H 51.9 Z", "translate(239.0,0)", true],
    ["M 0 0 H 14.0 V 100 H 0 Z", "translate(333.5,0)", false],
  ];

  if (finalist === "combined_left" || finalist === "combined_right") {
    // Combined [Reyhan Filizi] + [R-Calyx]EYAI (Left or Right placement)
    svg.setAttribute("viewBox", "0 0 460 110");
    svg.setAttribute("height", String(height));
    const filizX = finalist === "combined_left" ? 0 : 362;
    const wordX = finalist === "combined_left" ? 106 : 4;

    const gSym = document.createElementNS(SVG_NS, "g");
    gSym.setAttribute("transform", `translate(${filizX},4) scale(0.20)`);
    const s1 = document.createElementNS(SVG_NS, "path");
    s1.setAttribute("d", "M 224 60 C 144 124 104 218 110 314 C 116 382 160 430 218 448 C 220 356 244 260 292 182 C 278 128 254 88 224 60 Z");
    s1.setAttribute("fill", "var(--leaf-accent)");
    const s2 = document.createElementNS(SVG_NS, "path");
    s2.setAttribute("d", "M 378 168 C 312 206 266 280 258 374 C 256 402 256 426 258 448 C 338 432 398 372 406 290 C 412 238 402 196 378 168 Z");
    s2.setAttribute("fill", "var(--leaf-accent)");
    gSym.append(s1, s2);
    svg.appendChild(gSym);

    const gWm = document.createElementNS(SVG_NS, "g");
    gWm.setAttribute("transform", `translate(${wordX},5)`);
    const rHead = document.createElementNS(SVG_NS, "path");
    rHead.setAttribute("d", "M 0 0 H 14.0 V 100 H 0 Z M 21.5 0 H 41.5 C 58.0 0 69.5 11.4 69.5 27.8 C 69.5 44.2 58.0 55.6 41.5 55.6 H 21.5 V 42.6 H 40.5 C 49.5 42.6 55.0 36.8 55.0 27.8 C 55.0 18.8 49.5 13.0 40.5 13.0 H 21.5 Z");
    rHead.setAttribute("fill", "currentColor");
    const rLeaf = document.createElementNS(SVG_NS, "path");
    rLeaf.setAttribute("d", "M 28.0 62.0 C 50.5 61.5 67.0 75.5 73.5 100 C 50.5 100.5 34.5 87.5 28.0 62.0 Z");
    rLeaf.setAttribute("fill", "var(--leaf-accent)");
    gWm.append(rHead, rLeaf);
    for (const [d, tr, eo] of EYAI) {
      const p = document.createElementNS(SVG_NS, "path");
      p.setAttribute("d", d);
      p.setAttribute("transform", tr);
      p.setAttribute("fill", "currentColor");
      if (eo) p.setAttribute("fill-rule", "evenodd");
      gWm.appendChild(p);
    }
    svg.appendChild(gWm);
    return svg;
  }

  if (finalist === "finalist_2") {
    // Reyhan Filizi + full REYAI wordmark
    svg.setAttribute("viewBox", "0 0 460 110");
    svg.setAttribute("height", String(height));
    const gSym = document.createElementNS(SVG_NS, "g");
    gSym.setAttribute("transform", "translate(0,4) scale(0.20)");
    const s1 = document.createElementNS(SVG_NS, "path");
    s1.setAttribute("d", "M 224 60 C 144 124 104 218 110 314 C 116 382 160 430 218 448 C 220 356 244 260 292 182 C 278 128 254 88 224 60 Z");
    s1.setAttribute("fill", "currentColor");
    const s2 = document.createElementNS(SVG_NS, "path");
    s2.setAttribute("d", "M 378 168 C 312 206 266 280 258 374 C 256 402 256 426 258 448 C 338 432 398 372 406 290 C 412 238 402 196 378 168 Z");
    s2.setAttribute("fill", "var(--leaf-accent)");
    gSym.append(s1, s2);
    svg.appendChild(gSym);

    const gWm = document.createElementNS(SVG_NS, "g");
    gWm.setAttribute("transform", "translate(108,5)");
    const r = document.createElementNS(SVG_NS, "path");
    r.setAttribute("d", "M 0 0 H 40.5 C 56.8 0 68.0 11.4 68.0 27.5 C 68.0 40.8 59.8 50.6 48.0 53.6 L 73.5 100 H 58.0 L 33.2 55.0 H 14.0 V 100 H 0 Z M 14.0 13.0 V 42.0 H 39.8 C 48.8 42.0 54.0 36.2 54.0 27.5 C 54.0 18.8 48.8 13.0 39.8 13.0 Z");
    r.setAttribute("fill", "currentColor");
    r.setAttribute("fill-rule", "evenodd");
    gWm.appendChild(r);
    for (const [d, tr, eo] of EYAI) {
      const p = document.createElementNS(SVG_NS, "path");
      p.setAttribute("d", d);
      p.setAttribute("transform", tr);
      p.setAttribute("fill", "currentColor");
      if (eo) p.setAttribute("fill-rule", "evenodd");
      gWm.appendChild(p);
    }
    svg.appendChild(gWm);
    return svg;
  }

  // Finalist 1 (Split-Stem [R-Calyx]EYAI) or Finalist 3 (Unified-Stem [R-Calyx]EYAI)
  svg.setAttribute("viewBox", "0 0 350 102");
  svg.setAttribute("height", String(height));
  const rHead = document.createElementNS(SVG_NS, "path");
  if (finalist === "finalist_3") {
    rHead.setAttribute("d", "M 0 0 H 41.5 C 58.0 0 69.5 11.4 69.5 27.8 C 69.5 44.2 58.0 55.6 41.5 55.6 H 14.0 V 100 H 0 Z M 14.0 13.0 V 42.6 H 40.5 C 49.5 42.6 55.0 36.8 55.0 27.8 C 55.0 18.8 49.5 13.0 40.5 13.0 Z");
    rHead.setAttribute("fill-rule", "evenodd");
  } else {
    rHead.setAttribute("d", "M 0 0 H 14.0 V 100 H 0 Z M 21.5 0 H 41.5 C 58.0 0 69.5 11.4 69.5 27.8 C 69.5 44.2 58.0 55.6 41.5 55.6 H 21.5 V 42.6 H 40.5 C 49.5 42.6 55.0 36.8 55.0 27.8 C 55.0 18.8 49.5 13.0 40.5 13.0 H 21.5 Z");
  }
  rHead.setAttribute("fill", "currentColor");
  const rLeaf = document.createElementNS(SVG_NS, "path");
  rLeaf.setAttribute("d", "M 28.0 62.0 C 50.5 61.5 67.0 75.5 73.5 100 C 50.5 100.5 34.5 87.5 28.0 62.0 Z");
  rLeaf.setAttribute("fill", "var(--leaf-accent)");
  svg.append(rHead, rLeaf);

  for (const [d, tr, eo] of EYAI) {
    const p = document.createElementNS(SVG_NS, "path");
    p.setAttribute("d", d);
    p.setAttribute("transform", tr);
    p.setAttribute("fill", "currentColor");
    if (eo) p.setAttribute("fill-rule", "evenodd");
    svg.appendChild(p);
  }
  return svg;
}
