export const THEME_PRESETS = ["MONOCHROME", "DYNAMIC ALBUM", "MINIMAL"];
export const DEFAULT_ACCENT = [235, 235, 235];

let _sampleCanvas = null;
let _sampleCtx = null;

function _getSampleCtx() {
  if (!_sampleCanvas && typeof document !== "undefined") {
    _sampleCanvas = document.createElement("canvas");
    _sampleCanvas.width = 32;
    _sampleCanvas.height = 32;
    _sampleCtx = _sampleCanvas.getContext("2d", { willReadFrequently: true });
  }
  return _sampleCtx;
}

function _rgbToHsv(r, g, b) {
  const rf = r / 255;
  const gf = g / 255;
  const bf = b / 255;
  const max = Math.max(rf, gf, bf);
  const min = Math.min(rf, gf, bf);
  const d = max - min;
  let h = 0;
  if (d > 1e-5) {
    if (max === rf) h = ((gf - bf) / d) % 6;
    else if (max === gf) h = (bf - rf) / d + 2;
    else h = (rf - gf) / d + 4;
    h *= 60;
    if (h < 0) h += 360;
  }
  const s = max <= 1e-5 ? 0 : d / max;
  return [h, s, max];
}

function _hsvToRgb(h, s, v) {
  const c = v * s;
  const x = c * (1 - Math.abs(((h / 60) % 2) - 1));
  const m = v - c;
  let rp = 0;
  let gp = 0;
  let bp = 0;
  if (h < 60) [rp, gp, bp] = [c, x, 0];
  else if (h < 120) [rp, gp, bp] = [x, c, 0];
  else if (h < 180) [rp, gp, bp] = [0, c, x];
  else if (h < 240) [rp, gp, bp] = [0, x, c];
  else if (h < 300) [rp, gp, bp] = [x, 0, c];
  else [rp, gp, bp] = [c, 0, x];
  return [
    Math.round((rp + m) * 255),
    Math.round((gp + m) * 255),
    Math.round((bp + m) * 255)
  ];
}

export function extractAccentColor(source) {
  const ctx = _getSampleCtx();
  if (!ctx || !source) return [...DEFAULT_ACCENT];
  try {
    ctx.clearRect(0, 0, 32, 32);
    ctx.drawImage(source, 0, 0, 32, 32);
    const { data } = ctx.getImageData(0, 0, 32, 32);
    const binWeights = new Float32Array(12);
    const pixels = [];
    for (let i = 0; i < data.length; i += 4) {
      if (data[i + 3] < 64) continue;
      const [h, s, v] = _rgbToHsv(data[i], data[i + 1], data[i + 2]);
      if (v >= 0.18 && s >= 0.18) {
        const w = Math.pow(s, 1.4) * v + 0.05;
        const bin = Math.min(11, Math.floor(h / 30));
        binWeights[bin] += w;
        pixels.push({ h, s, v, w, bin });
      }
    }
    if (pixels.length < 10) return [...DEFAULT_ACCENT];

    let bestBin = 0;
    for (let b = 1; b < 12; b++) {
      if (binWeights[b] > binWeights[bestBin]) bestBin = b;
    }
    let wSum = 0;
    let hSum = 0;
    let sSum = 0;
    let vSum = 0;
    for (const p of pixels) {
      if (p.bin === bestBin) {
        wSum += p.w;
        hSum += p.h * p.w;
        sSum += p.s * p.w;
        vSum += p.v * p.w;
      }
    }
    const meanH = hSum / Math.max(1e-6, wSum);
    const meanS = sSum / Math.max(1e-6, wSum);
    const meanV = vSum / Math.max(1e-6, wSum);
    const adjS = Math.max(0.5, Math.min(0.84, meanS * 1.05 + 0.16));
    const adjV = Math.max(0.76, Math.min(0.96, Math.max(meanV, 0.76)));
    return _hsvToRgb(meanH, adjS, adjV);
  } catch (_) {
    return [...DEFAULT_ACCENT];
  }
}

export function parseTrackFilename(filename) {
  const base = String(filename || "Untitled Track")
    .replace(/\.[^/.]+$/, "")
    .replace(/_/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  const dashIdx = base.indexOf(" - ");
  if (dashIdx > 0 && dashIdx < base.length - 3) {
    return {
      artist: base.slice(0, dashIdx).trim(),
      title: base.slice(dashIdx + 3).trim()
    };
  }
  return {
    artist: "Local Audio",
    title: base || "Untitled Track"
  };
}

export function renderEditorialCover(spec, size = 512) {
  if (typeof document === "undefined") return null;
  const c = document.createElement("canvas");
  c.width = size;
  c.height = size;
  const ctx = c.getContext("2d");

  const [bgA, bgB, fg, motif = 0, code = "AR-01"] = spec.palette;
  const grad = ctx.createLinearGradient(0, 0, size, size);
  grad.addColorStop(0, bgA);
  grad.addColorStop(1, bgB);
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, size, size);

  ctx.save();
  ctx.strokeStyle = fg;
  ctx.fillStyle = fg;

  const cx = size * 0.5;
  const cy = size * 0.48;
  const m = motif % 8;

  if (m === 0) {
    // Concentric Swiss rings
    for (let r = 1; r <= 6; r++) {
      ctx.globalAlpha = 0.14 + r * 0.1;
      ctx.lineWidth = r === 4 ? 4 : 1.5;
      ctx.beginPath();
      ctx.arc(cx, cy, size * (0.07 * r), 0, Math.PI * 2);
      ctx.stroke();
    }
    ctx.globalAlpha = 0.92;
    ctx.beginPath();
    ctx.arc(cx, cy, size * 0.055, 0, Math.PI * 2);
    ctx.fill();
  } else if (m === 1) {
    // Bauhaus split arcs
    ctx.globalAlpha = 0.88;
    ctx.beginPath();
    ctx.arc(size * 0.36, cy, size * 0.24, -Math.PI * 0.5, Math.PI * 0.5);
    ctx.fill();
    ctx.globalAlpha = 0.35;
    ctx.beginPath();
    ctx.arc(size * 0.64, cy, size * 0.24, Math.PI * 0.5, Math.PI * 1.5);
    ctx.fill();
  } else if (m === 2) {
    // Diagonal harmonic waves
    ctx.lineWidth = 2;
    for (let i = -5; i <= 5; i++) {
      ctx.globalAlpha = 0.2 + (5 - Math.abs(i)) * 0.11;
      ctx.beginPath();
      for (let x = 0; x <= size; x += 16) {
        const y = cy + i * (size * 0.042) + Math.sin(x * 0.022 + i * 0.5) * (size * 0.06);
        if (x === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.stroke();
    }
  } else if (m === 3) {
    // Brutalist vertical monolith bars
    const bars = 12;
    const bw = size * 0.036;
    const gap = size * 0.064;
    const x0 = cx - ((bars - 1) * gap) * 0.5;
    for (let i = 0; i < bars; i++) {
      const h = size * (0.14 + 0.36 * Math.abs(Math.sin(i * 0.65 + 0.4)));
      ctx.globalAlpha = i % 3 === 0 ? 0.9 : 0.35;
      ctx.fillRect(x0 + i * gap - bw * 0.5, cy - h * 0.5, bw, h);
    }
  } else if (m === 4) {
    // Solar radial horizon
    ctx.globalAlpha = 0.9;
    ctx.beginPath();
    ctx.arc(cx, size * 0.43, size * 0.19, 0, Math.PI * 2);
    ctx.fill();
    ctx.globalAlpha = 0.28;
    for (let r = 0; r < 6; r++) {
      ctx.fillRect(size * 0.14, size * (0.58 + r * 0.042), size * 0.72, 3);
    }
  } else if (m === 5) {
    // TouchDesigner diamond mesh
    ctx.lineWidth = 1.5;
    for (let s = 1; s <= 5; s++) {
      const d = size * 0.075 * s;
      ctx.globalAlpha = 0.18 + s * 0.12;
      ctx.beginPath();
      ctx.moveTo(cx, cy - d);
      ctx.lineTo(cx + d, cy);
      ctx.lineTo(cx, cy + d);
      ctx.lineTo(cx - d, cy);
      ctx.closePath();
      ctx.stroke();
    }
  } else if (m === 6) {
    // Orbiting planets
    ctx.globalAlpha = 0.28;
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.ellipse(cx, cy, size * 0.34, size * 0.14, -0.35, 0, Math.PI * 2);
    ctx.stroke();
    ctx.beginPath();
    ctx.ellipse(cx, cy, size * 0.34, size * 0.14, 0.35, 0, Math.PI * 2);
    ctx.stroke();
    ctx.globalAlpha = 0.95;
    ctx.beginPath();
    ctx.arc(cx, cy, size * 0.08, 0, Math.PI * 2);
    ctx.fill();
  } else {
    // Minimal monochrome frame grid
    ctx.lineWidth = 2;
    ctx.globalAlpha = 0.45;
    ctx.strokeRect(size * 0.16, size * 0.16, size * 0.68, size * 0.58);
    ctx.globalAlpha = 0.88;
    ctx.beginPath();
    ctx.moveTo(size * 0.16, size * 0.74);
    ctx.lineTo(size * 0.84, size * 0.16);
    ctx.stroke();
  }

  // Editorial corner typography
  ctx.globalAlpha = 0.78;
  ctx.font = `600 ${Math.round(size * 0.032)}px ui-monospace, Consolas, monospace`;
  ctx.fillStyle = "#f4f6fa";
  ctx.textBaseline = "top";
  ctx.fillText(code, size * 0.07, size * 0.065);

  ctx.globalAlpha = 0.94;
  ctx.font = `600 ${Math.round(size * 0.056)}px system-ui, -apple-system, sans-serif`;
  ctx.textBaseline = "bottom";
  ctx.fillText(spec.title.slice(0, 20).toUpperCase(), size * 0.07, size * 0.90);

  ctx.globalAlpha = 0.65;
  ctx.font = `400 ${Math.round(size * 0.032)}px ui-monospace, Consolas, monospace`;
  ctx.fillText(spec.artist.slice(0, 26), size * 0.07, size * 0.95);
  ctx.restore();

  return c;
}

export function createLocalTrackCover(title, artist, seed = 0) {
  const hues = [
    ["#1f1014", "#4a1622", "#ff5978"],
    ["#0c182c", "#16396b", "#5aa9ff"],
    ["#0c211a", "#14513d", "#3de0a1"],
    ["#261909", "#5c3910", "#ffb84d"],
    ["#1b112c", "#422170", "#b678ff"],
    ["#141518", "#23262d", "#e4e7ee"]
  ];
  const pal = hues[Math.abs(seed) % hues.length];
  const coverCanvas = renderEditorialCover({
    title,
    artist,
    palette: [pal[0], pal[1], pal[2], Math.abs(seed), `LOC-${String((seed % 99) + 1).padStart(2, "0")}`]
  });
  return {
    coverCanvas,
    accent: coverCanvas ? extractAccentColor(coverCanvas) : [...DEFAULT_ACCENT]
  };
}

const DEMO_SPECS = [
  { title: "Crimson Static", artist: "Kuro & Synth", grooveId: 1, durationSec: 176, palette: ["#1c090e", "#631221", "#ff4d6d", 0, "SC-01"] },
  { title: "Cobalt Drift", artist: "Aerospace Unit", grooveId: 2, durationSec: 194, palette: ["#091326", "#113673", "#4ca3ff", 1, "SC-02"] },
  { title: "Emerald Pulse", artist: "Shibuya Modular", grooveId: 0, durationSec: 168, palette: ["#081e17", "#11543d", "#3be8a4", 2, "SC-03"] },
  { title: "Amber Horizon", artist: "Solaris Tape", grooveId: 5, durationSec: 185, palette: ["#241607", "#6b3d0d", "#ffae42", 4, "SC-04"] },
  { title: "Ultraviolet Glass", artist: "Neon Monolith", grooveId: 4, durationSec: 162, palette: ["#160c29", "#441b7a", "#b874ff", 5, "SC-05"] },
  { title: "Obsidian Silence", artist: "Frame Zero", grooveId: 6, durationSec: 204, palette: ["#0e0f12", "#20232a", "#e5e8ef", 7, "SC-06"] },
  { title: "Cyan Telemetry", artist: "Packet 808", grooveId: 7, durationSec: 172, palette: ["#081e24", "#0e5466", "#42e3ff", 3, "SC-07"] },
  { title: "Terracotta Mirage", artist: "Dune Echo", grooveId: 3, durationSec: 188, palette: ["#26120c", "#732d19", "#ff7a52", 6, "SC-08"] },
  { title: "Kyoto Rain Loop", artist: "Midori Studio", grooveId: 0, durationSec: 164, palette: ["#0d1f1c", "#1d574c", "#5cf0c5", 2, "SC-09"] },
  { title: "Acid Grid 128", artist: "Klangwerk", grooveId: 4, durationSec: 158, palette: ["#1c2108", "#4f5e10", "#c8f23d", 3, "SC-10"] },
  { title: "Velvet Orbit", artist: "Night Bus 04", grooveId: 2, durationSec: 192, palette: ["#240b20", "#69195a", "#ff61d8", 1, "SC-11"] },
  { title: "Copper Resonance", artist: "Anode Brass", grooveId: 5, durationSec: 178, palette: ["#24140c", "#66361c", "#f59258", 0, "SC-12"] },
  { title: "Paper Monochrome", artist: "Studio 09", grooveId: 6, durationSec: 184, palette: ["#111216", "#272a33", "#f0f2f7", 7, "SC-13"] },
  { title: "Deep Pacific", artist: "Tide Control", grooveId: 3, durationSec: 210, palette: ["#071824", "#124263", "#4cb8ff", 4, "SC-14"] },
  { title: "Magenta Cutoff", artist: "Filter Sweep", grooveId: 1, durationSec: 166, palette: ["#260919", "#751448", "#ff47a3", 5, "SC-15"] },
  { title: "Moss Geometry", artist: "Forest Node", grooveId: 0, durationSec: 174, palette: ["#101c11", "#2b522c", "#7be37d", 6, "SC-16"] },
  { title: "Indigo Vector", artist: "Spline Lab", grooveId: 7, durationSec: 169, palette: ["#0d0f29", "#242b78", "#7484ff", 2, "SC-17"] },
  { title: "Golden Ratio", artist: "Saffron Press", grooveId: 5, durationSec: 182, palette: ["#241c07", "#6b520f", "#ffd247", 1, "SC-18"] },
  { title: "Scarlet Sub", artist: "Bassline Dept", grooveId: 4, durationSec: 160, palette: ["#290909", "#7a1414", "#ff4f4f", 3, "SC-19"] },
  { title: "Glacier Phase", artist: "Subzero FM", grooveId: 3, durationSec: 198, palette: ["#0a1c24", "#184f66", "#7ae6ff", 0, "SC-20"] },
  { title: "Noir Wireframe", artist: "Brutalist Club", grooveId: 6, durationSec: 186, palette: ["#0c0d10", "#1f2229", "#dce0e8", 7, "SC-21"] },
  { title: "Orchid Delay", artist: "Tape Loop Co", grooveId: 2, durationSec: 190, palette: ["#1d0e29", "#512375", "#d180ff", 4, "SC-22"] },
  { title: "Mint Sequencer", artist: "Pulse 909", grooveId: 1, durationSec: 171, palette: ["#09211b", "#155e4c", "#4affc9", 5, "SC-23"] },
  { title: "Sunset Modulation", artist: "Analog West", grooveId: 5, durationSec: 180, palette: ["#26100b", "#752b18", "#ff7747", 6, "SC-24"] },
  { title: "Azure Signal", artist: "Carrier Wave", grooveId: 2, durationSec: 188, palette: ["#091829", "#144275", "#4ca6ff", 2, "SC-25"] },
  { title: "Coral Break", artist: "Amen Research", grooveId: 7, durationSec: 163, palette: ["#260f12", "#70212b", "#ff6678", 1, "SC-26"] },
  { title: "Violet Cloud", artist: "Ambient Form", grooveId: 3, durationSec: 206, palette: ["#140c26", "#392070", "#9c70ff", 0, "SC-27"] },
  { title: "Graphite Beat", artist: "Mono Section", grooveId: 6, durationSec: 175, palette: ["#101114", "#282b34", "#ebedf2", 7, "SC-28"] },
  { title: "Citrus Synth", artist: "Zest Audio", grooveId: 4, durationSec: 159, palette: ["#1e2107", "#59610f", "#e1f23d", 3, "SC-29"] },
  { title: "Electric Dusk", artist: "City Grid", grooveId: 1, durationSec: 183, palette: ["#0d1329", "#243578", "#6b8cff", 6, "SC-30"] }
];

const DEMO_LRC_TEMPLATES = [
  `[00:01.00]Signals rising inside the frame
[00:05.50]Light traces every quiet hand gesture
[00:10.00]Moving through spatial frequency lines
[00:14.50]Stay in the pocket until the beat drops
[00:19.00]Reflected color across the dark canvas
[00:24.00]Zero latency between sound and motion`,
  `[00:01.20]Hold the air and let the sub breathe
[00:06.00]Faders glow beneath your fingertips
[00:11.00]Thirty covers floating in shallow depth
[00:16.00]Turn the carousel into tomorrow night
[00:21.50]Ambient light follows the active groove`,
  `[00:01.50]Soft grain falling over midnight glass
[00:06.20]Chords drift slow across an open room
[00:11.40]Tap the air to pause the afternoon
[00:16.80]Warm analog dust inside pure Web Audio`
];

export function createDemoCatalog() {
  return DEMO_SPECS.map((spec, idx) => {
    const coverCanvas = renderEditorialCover(spec, 512);
    const accent = coverCanvas ? extractAccentColor(coverCanvas) : [...DEFAULT_ACCENT];
    return {
      id: `demo-${idx + 1}`,
      index: idx,
      title: spec.title,
      artist: spec.artist,
      platform: "SYNTH DEMO",
      grooveId: spec.grooveId,
      durationSec: spec.durationSec,
      coverCanvas,
      accent,
      lrc: DEMO_LRC_TEMPLATES[idx % DEMO_LRC_TEMPLATES.length],
      isLocal: false,
      audioUrl: null
    };
  });
}
