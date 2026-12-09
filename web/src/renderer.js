import { DEFAULT_ACCENT, extractAccentColor } from "./catalog.js";
import { HAND_CONNECTIONS, TRACKER_BASE_EDGES, TRACKER_KEY_NODES } from "./gestures.js";

function _expSmooth(cur, tgt, speed, dt) {
  return cur + (tgt - cur) * (1 - Math.exp(-speed * dt));
}

function _easeOutCubic(x) {
  const c = Math.max(0, Math.min(1, x));
  return 1 - Math.pow(1 - c, 3);
}

function _rgbCss(rgb, alpha = 1) {
  return `rgba(${Math.round(rgb[0])},${Math.round(rgb[1])},${Math.round(rgb[2])},${alpha})`;
}

export function formatTimeSec(seconds) {
  if (!Number.isFinite(seconds) || seconds < 0) return "0:00";
  const total = Math.floor(seconds);
  const mins = Math.floor(total / 60);
  const secs = total % 60;
  return `${mins}:${String(secs).padStart(2, "0")}`;
}

export function _gridLayoutDims(count) {
  if (count <= 4) return [Math.max(1, count), 1];
  if (count <= 8) return [4, 2];
  if (count <= 12) return [4, 3];
  if (count <= 18) return [6, 3];
  if (count <= 24) return [6, 4];
  if (count <= 30) return [6, 5];
  return [7, 5];
}

export function computeGridSlotCenter(idx, total, cols, marginX, marginTop, cellW, cellH) {
  const r = Math.floor(idx / cols);
  const c = idx % cols;
  const rowCount = Math.min(cols, Math.max(1, total - r * cols));
  const rowOffsetX = (cols - rowCount) * cellW * 0.5;
  return [
    Math.round(marginX + rowOffsetX + (c + 0.5) * cellW),
    Math.round(marginTop + (r + 0.5) * cellH)
  ];
}

function _computeMagneticWeight(dist, influenceRadius) {
  if (influenceRadius <= 1e-6 || dist >= influenceRadius) return 0;
  const u = dist / influenceRadius;
  const s = 1 - u * u;
  return Math.exp(-(u * u) * 2.6) * (s * s);
}

export class ARRenderer {
  constructor(canvas) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d", { alpha: false });
    this.w = 1280;
    this.h = 720;

    this.warpCache = new Map();
    this.trail = [];
    this.particles = [];
    this.prevAudioLevel = 0;

    this.parallax = [0, 0];
    this.currentAccent = [...DEFAULT_ACCENT];
    this.targetAccent = [...DEFAULT_ACCENT];
    this._lastAccentId = "";

    this.anim = {
      card: 1,
      wall: 0,
      carousel: 0,
      carouselPos: 0,
      cardScales: new Float32Array(35).fill(1),
      cardAlphas: new Float32Array(35).fill(0.5),
      lastLyric: "",
      lyricFade: 1
    };

    // Hit-test geometry snapshots for optional mouse clicks
    this.lastWallRects = [];
    this.lastCarouselRects = [];
  }

  resize() {
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const rectW = Math.max(320, window.innerWidth);
    const rectH = Math.max(240, window.innerHeight);
    let pw = Math.round(rectW * dpr);
    let ph = Math.round(rectH * dpr);
    if (pw > 1920) {
      const k = 1920 / pw;
      pw = 1920;
      ph = Math.round(ph * k);
    }
    if (ph > 1080) {
      const k = 1080 / ph;
      ph = 1080;
      pw = Math.round(pw * k);
    }
    if (this.canvas.width !== pw || this.canvas.height !== ph) {
      this.canvas.width = pw;
      this.canvas.height = ph;
    }
    this.w = pw;
    this.h = ph;
  }

  updateState(dt, state) {
    const {
      viewMode, carouselIndex, trackCount, activeTrack, hoveredWallIdx,
      lockedWallIdx, tracks, theme, parallaxNorm, audioLevel, isPlaying, audioReactive
    } = state;

    this.anim.card = _expSmooth(this.anim.card, viewMode === "player" ? 1 : 0, 10, dt);
    this.anim.wall = _expSmooth(this.anim.wall, viewMode === "wall" ? 1 : 0, 10.5, dt);
    this.anim.carousel = _expSmooth(this.anim.carousel, viewMode === "carousel" ? 1 : 0, 10, dt);

    if (trackCount > 1) {
      const diff = (((carouselIndex - this.anim.carouselPos) + trackCount * 0.5) % trackCount + trackCount) % trackCount - trackCount * 0.5;
      this.anim.carouselPos = ((this.anim.carouselPos + diff * (1 - Math.exp(-9.5 * dt))) % trackCount + trackCount) % trackCount;
    } else {
      this.anim.carouselPos = _expSmooth(this.anim.carouselPos, carouselIndex, 9.5, dt);
    }

    // Parallax EMA (damped 0.15x in MINIMAL)
    let tx = 0;
    let ty = 0;
    let pRate = 5.5;
    if (parallaxNorm) {
      tx = Math.max(-1, Math.min(1, (parallaxNorm[0] - 0.5) * 2));
      ty = Math.max(-1, Math.min(1, (parallaxNorm[1] - 0.5) * 2));
      if (theme === "MINIMAL") {
        tx *= 0.15;
        ty *= 0.15;
      }
      pRate = 7.5;
    }
    this.parallax[0] = _expSmooth(this.parallax[0], tx, pRate, dt);
    this.parallax[1] = _expSmooth(this.parallax[1], ty, pRate, dt);

    // Context-aware Dynamic Accent resolution
    let srcTrack = activeTrack;
    if (viewMode === "carousel" && tracks.length > 0) {
      srcTrack = tracks[((carouselIndex % tracks.length) + tracks.length) % tracks.length] || activeTrack;
    } else if (viewMode === "wall") {
      const pick = lockedWallIdx !== null && lockedWallIdx >= 0 ? lockedWallIdx : hoveredWallIdx;
      if (pick >= 0 && tracks[pick]) srcTrack = tracks[pick];
    }

    if (srcTrack) {
      const aId = `${srcTrack.id}:${srcTrack.title}`;
      if (aId !== this._lastAccentId) {
        this._lastAccentId = aId;
        if (srcTrack.accent) {
          this.targetAccent = srcTrack.accent;
        } else if (srcTrack.coverImage || srcTrack.coverCanvas) {
          srcTrack.accent = extractAccentColor(srcTrack.coverImage || srcTrack.coverCanvas);
          this.targetAccent = srcTrack.accent;
        } else {
          this.targetAccent = [...DEFAULT_ACCENT];
        }
      }
    }
    for (let i = 0; i < 3; i++) {
      this.currentAccent[i] = _expSmooth(this.currentAccent[i], this.targetAccent[i], 7.5, dt);
    }

    // Beat Micro-Particles
    if (theme === "MINIMAL") {
      this.particles.length = 0;
      this.trail.length = 0;
      this.prevAudioLevel = 0;
    } else {
      for (let i = this.particles.length - 1; i >= 0; i--) {
        const p = this.particles[i];
        p.x += p.vx * dt;
        p.y += p.vy * dt;
        p.life -= dt;
        if (p.life <= 0 || p.y < 0 || p.x < 0 || p.x > this.w) {
          this.particles.splice(i, 1);
        }
      }
      const uiScale = Math.max(0.65, this.h / 720);
      if (audioReactive && isPlaying && (audioLevel - this.prevAudioLevel > 0.055 || (audioLevel > 0.42 && this.particles.length < 8))) {
        const origin = state.palmPx || [this.w * 0.5, this.h - 70 * uiScale];
        const count = 2 + Math.floor(Math.random() * 3);
        for (let k = 0; k < count && this.particles.length < 28; k++) {
          const maxLife = 0.55 + Math.random() * 0.4;
          this.particles.push({
            x: origin[0] + (Math.random() * 90 - 45) * uiScale,
            y: origin[1] + (Math.random() * 32 - 16) * uiScale,
            vx: (Math.random() * 36 - 18) * uiScale,
            vy: -(34 + Math.random() * 44) * uiScale,
            life: maxLife,
            maxLife,
            size: (Math.random() < 0.5 ? 1.5 : 2.2) * uiScale
          });
        }
      }
      this.prevAudioLevel = audioLevel;
    }
  }

  pushTrailPoint(pt, theme) {
    if (theme === "MINIMAL" || !pt) {
      this.trail.length = 0;
      return;
    }
    this.trail.push([pt[0], pt[1]]);
    if (this.trail.length > 14) this.trail.shift();
  }

  render(frame) {
    this.resize();
    const { ctx, w, h } = this;
    const uiScale = Math.max(0.65, h / 720);
    const {
      video, hasCamera, tracks, activeTrack, carouselIndex, timeState, audioLevel,
      audioBands, theme, lyricsEnabled, lyricLines, gestureEnabled,
      smoothedPoints, landmarkSpeeds, cursorPx, gestureHint,
      hoveredWallIdx, lockedWallIdx, toastText, toastAlpha, viewMode, externalMeta
    } = frame;

    const isDynamic = theme === "DYNAMIC ALBUM";
    const isMinimal = theme === "MINIMAL";
    const accent = isDynamic ? this.currentAccent : [255, 255, 255];

    // 1. Background webcam frame (cover-crop mirrored horizontally) or dark editorial studio backdrop
    ctx.fillStyle = "#090a0e";
    ctx.fillRect(0, 0, w, h);

    if (hasCamera && video && video.readyState >= 2 && video.videoWidth > 0) {
      const vw = video.videoWidth;
      const vh = video.videoHeight;
      const scale = Math.max(w / vw, h / vh);
      const dw = vw * scale;
      const dh = vh * scale;
      ctx.save();
      ctx.translate(w, 0);
      ctx.scale(-1, 1);
      ctx.drawImage(video, (w - dw) * 0.5, (h - dh) * 0.5, dw, dh);
      ctx.restore();
    } else {
      // Soft dark studio vignette when without camera
      const g = ctx.createRadialGradient(w * 0.5, h * 0.45, 20, w * 0.5, h * 0.5, Math.max(w, h) * 0.72);
      g.addColorStop(0, "rgba(28, 32, 42, 0.85)");
      g.addColorStop(1, "rgba(8, 9, 13, 1)");
      ctx.fillStyle = g;
      ctx.fillRect(0, 0, w, h);
    }

    // Dimming + Dynamic atmospheric tint
    const wallEase = _easeOutCubic(this.anim.wall);
    const carEase = _easeOutCubic(this.anim.carousel);
    const dimStrength = 1 - (1 - 0.30 * wallEase) * (1 - 0.44 * carEase);
    if (dimStrength > 0.01) {
      ctx.fillStyle = `rgba(6, 7, 10, ${dimStrength.toFixed(3)})`;
      ctx.fillRect(0, 0, w, h);
    }
    if (isDynamic && Math.max(wallEase, carEase) > 0.01) {
      const tintA = 0.065 * Math.max(wallEase, carEase);
      ctx.fillStyle = _rgbCss(accent, tintA);
      ctx.fillRect(0, 0, w, h);
    }

    // 2. Beat Micro-Particles
    if (!isMinimal && this.particles.length > 0) {
      for (const p of this.particles) {
        const r = Math.max(0, Math.min(1, p.life / p.maxLife));
        ctx.fillStyle = _rgbCss(accent, 0.72 * r * r);
        ctx.fillRect(p.x, p.y, p.size, p.size);
      }
    }

    const parX = -this.parallax[0] * 14 * uiScale;
    const parY = -this.parallax[1] * 9 * uiScale;

    // 3. Stage Layers: Player Card, Magnetic Wall, 3D Carousel
    this.lastWallRects = [];
    this.lastCarouselRects = [];

    if (this.anim.card > 0.02 && activeTrack) {
      this._drawPlayerCard(activeTrack, timeState, audioLevel, audioBands, accent, theme, uiScale, parX, parY, lyricsEnabled && (lyricLines.active || lyricLines.next));
    }
    if (this.anim.wall > 0.02) {
      this._drawWall(tracks, cursorPx, hoveredWallIdx, lockedWallIdx, accent, theme, uiScale, parX, parY);
    }
    if (this.anim.carousel > 0.02 && tracks.length > 0) {
      this._drawCarousel(tracks, activeTrack, carouselIndex, timeState, audioLevel, audioBands, accent, theme, uiScale, parX, parY);
    }

    // 4. Synced Lyrics Overlay
    if (lyricsEnabled && (viewMode === "player" || viewMode === "carousel") && (lyricLines.active || lyricLines.next)) {
      if (lyricLines.active !== this.anim.lastLyric) {
        this.anim.lastLyric = lyricLines.active;
        this.anim.lyricFade = lyricLines.active ? 0 : 1;
      } else if (this.anim.lyricFade < 1) {
        this.anim.lyricFade = Math.min(1, this.anim.lyricFade + frame.dt / 0.2);
      }
      const lyrAlpha = viewMode === "player" ? _easeOutCubic(this.anim.card) : carEase;
      this._drawLyrics(lyricLines.active, lyricLines.next, viewMode, accent, theme, uiScale, lyrAlpha);
    }

    // 5. Kinetic Trail & Hand Wireframe
    if (gestureEnabled) {
      this._drawHandTrail(accent, theme, uiScale);
      this._drawHandVisual(smoothedPoints, landmarkSpeeds, cursorPx, viewMode, gestureHint, audioLevel, accent, theme, uiScale);
    }

    // 6. Top-Left Platform HUD & Top-Center Toast (Live canvas layers; Control pill stays outside canvas!)
    const platLabel = externalMeta && externalMeta.platform
      ? `${externalMeta.platform} · BRIDGE`
      : (activeTrack && activeTrack.isLocal ? "LOCAL AUDIO" : "WEB AUDIO · 60 FPS");
    this._drawHud(platLabel, hasCamera, gestureEnabled, accent, theme, uiScale);
    if (toastText && toastAlpha > 0.02) {
      this._drawToast(toastText, toastAlpha, uiScale);
    }
  }

  _drawAmbientGlow(cx, cy, rx, ry, accent, intensity) {
    if (intensity <= 0.01) return;
    const { ctx } = this;
    ctx.save();
    ctx.translate(cx, cy);
    ctx.scale(1, ry / Math.max(1, rx));
    const g = ctx.createRadialGradient(0, 0, 0, 0, 0, rx);
    g.addColorStop(0, _rgbCss(accent, intensity));
    g.addColorStop(0.55, _rgbCss(accent, intensity * 0.35));
    g.addColorStop(1, _rgbCss(accent, 0));
    ctx.globalCompositeOperation = "lighter";
    ctx.fillStyle = g;
    ctx.beginPath();
    ctx.arc(0, 0, rx, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  }

  _drawAudioSpectrum(x1, x2, baseY, bands, uiScale, color, maxHPx = 12, alpha = 0.55) {
    if (!bands || x2 - x1 < 24) return;
    const { ctx } = this;
    const n = bands.length;
    const maxH = Math.max(4, maxHPx * uiScale);
    const span = x2 - x1;
    ctx.save();
    ctx.strokeStyle = _rgbCss(color, alpha);
    ctx.lineWidth = Math.max(1, Math.round(uiScale));
    ctx.beginPath();
    for (let i = 0; i < n; i++) {
      const sym = Math.floor(Math.abs(2 * i - (n - 1)) * 0.5);
      const v = Math.max(0.04, Math.min(1, 0.65 * bands[sym] + 0.35 * bands[i]));
      const bh = v * maxH;
      const bx = Math.round(x1 + ((i + 0.5) / n) * span) + 0.5;
      ctx.moveTo(bx, baseY);
      ctx.lineTo(bx, baseY - bh);
    }
    ctx.stroke();
    ctx.restore();
  }

  _drawRoundedRectPath(x, y, w, h, r) {
    const { ctx } = this;
    const rad = Math.max(0, Math.min(r, w * 0.5, h * 0.5));
    ctx.beginPath();
    ctx.roundRect(x, y, w, h, rad);
  }

  _drawCoverSource(track, x, y, size, radius, alpha, borderColor = null, borderAlpha = 0) {
    const { ctx } = this;
    const src = track ? (track.coverImage || track.coverCanvas) : null;
    ctx.save();
    ctx.globalAlpha = alpha;
    this._drawRoundedRectPath(x, y, size, size, radius);
    ctx.clip();
    if (src) {
      ctx.drawImage(src, x, y, size, size);
    } else {
      ctx.fillStyle = "#22252d";
      ctx.fillRect(x, y, size, size);
    }
    ctx.restore();
    if (borderColor && borderAlpha > 0.02) {
      ctx.save();
      ctx.strokeStyle = _rgbCss(borderColor, borderAlpha * alpha);
      ctx.lineWidth = 1;
      this._drawRoundedRectPath(x + 0.5, y + 0.5, size - 1, size - 1, radius);
      ctx.stroke();
      ctx.restore();
    }
  }

  _getWarpedCoverCanvas(track, size, angleDeg) {
    const sz = Math.max(24, Math.round(size));
    const bin = Math.round(Math.max(-36, Math.min(36, angleDeg)) / 2) * 2;
    const key = `${track.id || track.title}:${sz}:${bin}`;
    if (this.warpCache.has(key)) return this.warpCache.get(key);

    const src = track.coverImage || track.coverCanvas;
    if (!src) return null;

    const c = document.createElement("canvas");
    c.width = sz;
    c.height = sz;
    const wctx = c.getContext("2d");

    const absAng = Math.abs(bin);
    const rad = (absAng * Math.PI) / 180;
    const xInset = Math.min(sz * 0.25, Math.round(sz * (1 - Math.cos(rad)) * 0.44));
    const yInset = Math.min(sz * 0.25, Math.round(sz * Math.sin(rad) * 0.24));
    const slices = 24;
    const sw = src.width || 512;
    const sh = src.height || 512;

    const dstX0 = bin < 0 ? xInset : 0;
    const dstW = Math.max(8, sz - xInset);
    const sliceDstW = dstW / slices;
    const sliceSrcW = sw / slices;

    for (let i = 0; i < slices; i++) {
      const u = (i + 0.5) / slices;
      // Outer edge shrinks vertically toward middle; inner edge stays full height
      const outerFactor = bin < 0 ? 1 - u : u;
      const topY = outerFactor * yInset;
      const sliceH = sz - topY * 2;
      const dx = dstX0 + i * sliceDstW;

      wctx.drawImage(
        src,
        i * sliceSrcW,
        0,
        sliceSrcW + 0.5,
        sh,
        dx,
        topY,
        sliceDstW + 0.6,
        sliceH
      );

      // Subtle directional shading gradient toward outer edge
      const shade = 0.38 * (absAng / 36) * outerFactor;
      if (shade > 0.01) {
        wctx.fillStyle = `rgba(0,0,0,${shade.toFixed(3)})`;
        wctx.fillRect(dx, topY, sliceDstW + 0.6, sliceH);
      }
    }

    if (this.warpCache.size > 96) this.warpCache.clear();
    this.warpCache.set(key, c);
    return c;
  }

  _drawPlayerCard(track, timeState, audioLevel, audioBands, accent, theme, uiScale, parX, parY, hasLyrics) {
    const { ctx, w, h } = this;
    const e = _easeOutCubic(this.anim.card);
    if (e <= 0.02) return;

    const isDynamic = theme === "DYNAMIC ALBUM";
    const isMinimal = theme === "MINIMAL";
    const liftPx = hasLyrics ? 46 * uiScale : 0;
    const cardW = Math.min(460 * uiScale, w - 36 * uiScale);
    const cardH = 98 * uiScale;
    const x1 = Math.max(8, Math.min(w - cardW - 8, (w - cardW) * 0.5 + parX));
    const y1 = Math.max(8, Math.min(h - cardH - 8, h - cardH - 64 * uiScale - liftPx + (1 - e) * 32 * uiScale + parY));

    if (isDynamic) {
      const glowI = (0.28 + 0.12 * audioLevel) * e;
      this._drawAmbientGlow(x1 + cardW * 0.5 - parX * 0.65, y1 + cardH * 0.5 - parY * 0.65, cardW * 0.56, cardH * 1.35, accent, glowI);
    }

    ctx.save();
    ctx.globalAlpha = e;
    ctx.fillStyle = "rgba(14, 15, 19, 0.72)";
    this._drawRoundedRectPath(x1, y1, cardW, cardH, 12 * uiScale);
    ctx.fill();
    if (!isMinimal) {
      ctx.strokeStyle = isDynamic ? _rgbCss(accent, 0.34) : "rgba(255, 255, 255, 0.14)";
      ctx.lineWidth = 1;
      ctx.stroke();
    }
    ctx.restore();

    const pad = 13 * uiScale;
    const covSz = 72 * uiScale;
    const covBorder = isMinimal ? null : (isDynamic ? accent : [255, 255, 255]);
    const covBorderA = isMinimal ? 0 : (isDynamic ? 0.85 : 0.4);
    this._drawCoverSource(track, x1 + pad, y1 + pad, covSz, 6 * uiScale, e * (timeState.isPlaying ? 1 : 0.78), covBorder, covBorderA);

    const tx = x1 + 100 * uiScale;
    const rightX = x1 + cardW - 18 * uiScale;
    const maxW = Math.max(80, rightX - tx);

    ctx.save();
    ctx.globalAlpha = e;
    ctx.textBaseline = "top";
    ctx.fillStyle = timeState.isPlaying ? "#ffffff" : "#cfd3db";
    ctx.font = `600 ${Math.round(16 * uiScale)}px system-ui, -apple-system, sans-serif`;
    ctx.fillText(this._truncateText(track.title, maxW), tx, y1 + 14 * uiScale);

    ctx.fillStyle = "rgba(170, 176, 188, 0.92)";
    ctx.font = `400 ${Math.round(13 * uiScale)}px system-ui, -apple-system, sans-serif`;
    ctx.fillText(this._truncateText(track.artist, maxW), tx, y1 + 38 * uiScale);

    const barY = y1 + 65 * uiScale;
    const barW = rightX - tx;
    const barH = Math.max(2, 2 * uiScale);
    if (!isMinimal && timeState.isPlaying && audioLevel > 0.01) {
      this._drawAudioSpectrum(tx, rightX, barY - 2 * uiScale, audioBands, uiScale, accent, 11, 0.55 * e);
    }
    ctx.fillStyle = "rgba(255,255,255,0.18)";
    ctx.fillRect(tx, barY, barW, barH);
    const fillW = barW * Math.max(0, Math.min(1, timeState.progress));
    if (fillW > 0.5) {
      ctx.fillStyle = timeState.isPlaying ? _rgbCss(accent, 0.95) : "rgba(188,192,198,0.9)";
      ctx.fillRect(tx, barY, fillW, barH);
    }

    if (!timeState.isPlaying) {
      ctx.fillStyle = "rgba(170,175,185,0.86)";
      const pw = Math.max(2, 2 * uiScale);
      const ph = 9 * uiScale;
      ctx.fillRect(tx, y1 + 74 * uiScale, pw, ph);
      ctx.fillRect(tx + 5 * uiScale, y1 + 74 * uiScale, pw, ph);
    }

    ctx.fillStyle = "rgba(160,165,174,0.9)";
    ctx.font = `400 ${Math.round(11 * uiScale)}px ui-monospace, Consolas, monospace`;
    ctx.textAlign = "right";
    ctx.fillText(`${formatTimeSec(timeState.currentSec)} / ${formatTimeSec(timeState.durationSec)}`, rightX, y1 + 72 * uiScale);
    ctx.restore();
  }

  _drawWall(tracks, cursorPx, hoveredWallIdx, lockedWallIdx, accent, theme, uiScale, parX, parY) {
    const { ctx, w, h } = this;
    const e = _easeOutCubic(this.anim.wall);
    if (e <= 0.02 || tracks.length === 0) return;

    const visible = tracks.slice(0, 35);
    const n = visible.length;
    const [cols, rows] = _gridLayoutDims(n);
    const marginX = w * 0.055;
    const marginTop = h * 0.095;
    const marginBottom = h * 0.145;
    const availW = Math.max(120, w - 2 * marginX);
    const availH = Math.max(120, h - marginTop - marginBottom);
    const cellW = availW / Math.max(1, cols);
    const cellH = availH / Math.max(1, rows);
    const baseSize = Math.max(36, Math.min(74 * uiScale, cellW * 0.56, cellH * 0.68));
    const inflRad = Math.max(cellW, cellH) * 2.25;

    const hasLock = lockedWallIdx !== null && lockedWallIdx >= 0 && lockedWallIdx < n;
    const focusIdx = hasLock ? lockedWallIdx : hoveredWallIdx;
    const focusPos = hasLock ? computeGridSlotCenter(lockedWallIdx, n, cols, marginX, marginTop, cellW, cellH) : cursorPx;
    const isDynamic = theme === "DYNAMIC ALBUM";
    const isMinimal = theme === "MINIMAL";

    const drawOrder = [];
    for (let i = 0; i < n; i++) {
      const [cx, cy] = computeGridSlotCenter(i, n, cols, marginX, marginTop, cellW, cellH);
      let mw = 0;
      if (focusPos) {
        const d = Math.hypot(cx - focusPos[0], cy - focusPos[1]);
        mw = _computeMagneticWeight(d, inflRad);
      }
      this.anim.cardScales[i] = _expSmooth(this.anim.cardScales[i], 1 + 1.85 * mw, 14, 0.016);
      this.anim.cardAlphas[i] = _expSmooth(this.anim.cardAlphas[i], 0.48 + 0.52 * mw, 14, 0.016);
      drawOrder.push({ i, item: visible[i], cx, cy, scale: this.anim.cardScales[i], alpha: this.anim.cardAlphas[i] * e });
    }
    drawOrder.sort((a, b) => a.scale - b.scale);

    let focusedRect = null;
    for (const card of drawOrder) {
      const sz = Math.max(18, Math.round(baseSize * card.scale * (0.85 + 0.15 * e)));
      const layerMul = card.i === focusIdx ? 1.0 : 0.65;
      const dcx = card.cx + parX * layerMul;
      const dcy = card.cy + parY * layerMul;
      const dx1 = Math.max(16 * uiScale, Math.min(w - 16 * uiScale - sz, Math.round(dcx - sz * 0.5)));
      const dy1 = Math.max(52 * uiScale, Math.min(h - 68 * uiScale - sz, Math.round(dcy - sz * 0.5)));

      this.lastWallRects.push({ index: card.i, x: dx1, y: dy1, size: sz });
      const bCol = isMinimal ? null : (card.i === focusIdx ? accent : null);
      const bAlpha = isMinimal ? 0 : (card.i === focusIdx ? (isDynamic ? 0.9 : 0.42) : 0);
      this._drawCoverSource(card.item, dx1, dy1, sz, 4 * uiScale, card.alpha, bCol, bAlpha);
      if (card.i === focusIdx) focusedRect = { x: dx1 + sz * 0.5, y: dy1 + sz };
    }

    if (focusIdx >= 0 && visible[focusIdx]) {
      const it = visible[focusIdx];
      const lblY = focusedRect ? Math.min(h - 110 * uiScale, focusedRect.y + 10 * uiScale) : h - 110 * uiScale;
      const lx = focusedRect ? Math.max(140 * uiScale, Math.min(w - 140 * uiScale, focusedRect.x)) : w * 0.5;
      ctx.save();
      ctx.globalAlpha = e;
      ctx.font = `600 ${Math.round(16 * uiScale)}px system-ui, -apple-system, sans-serif`;
      const tw = ctx.measureText(it.title).width;
      const boxW = Math.min(w - 40, Math.max(tw + 28 * uiScale, 160 * uiScale));
      const boxH = 44 * uiScale;
      ctx.fillStyle = "rgba(8, 9, 12, 0.78)";
      this._drawRoundedRectPath(lx - boxW * 0.5, lblY, boxW, boxH, 5 * uiScale);
      ctx.fill();
      ctx.textAlign = "center";
      ctx.textBaseline = "top";
      ctx.fillStyle = "#ffffff";
      ctx.fillText(this._truncateText(it.title, boxW - 20), lx, lblY + 7 * uiScale);
      ctx.fillStyle = "rgba(196,200,208,0.9)";
      ctx.font = `400 ${Math.round(11 * uiScale)}px system-ui, -apple-system, sans-serif`;
      ctx.fillText(this._truncateText(it.artist, boxW - 20), lx, lblY + 26 * uiScale);
      ctx.restore();
    }
  }

  _drawCarousel(tracks, activeTrack, carouselIndex, timeState, audioLevel, audioBands, accent, theme, uiScale, parX, parY) {
    const { ctx, w, h } = this;
    const e = _easeOutCubic(this.anim.carousel);
    if (e <= 0.02) return;

    const n = tracks.length;
    const visualPos = this.anim.carouselPos;
    const baseSlot = Math.round(visualPos);
    const centerSz = Math.round(330 * uiScale);
    const sideRatio = 0.54;
    const slotStep = w * 0.34;
    const cyCenter = Math.round(h * 0.42 + (1 - e) * 24 * uiScale);
    const isDynamic = theme === "DYNAMIC ALBUM";
    const isMinimal = theme === "MINIMAL";

    const slots = [-2, -1, 0, 1, 2].map((d) => baseSlot + d);
    slots.sort((a, b) => Math.abs(b - visualPos) - Math.abs(a - visualPos));

    for (const slot of slots) {
      const offset = slot - visualPos;
      const dist = Math.abs(offset);
      if (dist > 1.85) continue;

      let ratio = 1 - (1 - sideRatio) * _easeOutCubic(Math.min(1, dist));
      if (dist > 1) ratio *= Math.max(0.6, 1 - (dist - 1) * 0.35);
      const sz = Math.max(24, Math.round(centerSz * ratio * (0.9 + 0.1 * e)));
      const isSide = dist > 0.08;
      const parMul = isSide ? 0.65 : 1.0;

      const cx = Math.round(w * 0.5 + offset * slotStep + parX * parMul);
      const cy = Math.round(cyCenter + parY * parMul);
      const dx1 = cx - Math.round(sz * 0.5);
      const dy1 = cy - Math.round(sz * 0.5);
      if (dx1 + sz <= 0 || dx1 >= w) continue;

      const baseA = dist <= 1 ? 1 - 0.5 * dist : Math.max(0, 0.5 * (1 - (dist - 1) / 0.85));
      const cardA = Math.min(1, baseA) * e;
      if (cardA <= 0.02) continue;

      const item = tracks[((slot % n) + n) % n];
      const isCenter = dist < 0.45;
      this.lastCarouselRects.push({
        slotOffset: isCenter ? 0 : (offset < 0 ? -1 : 1),
        x: dx1,
        y: dy1,
        size: sz
      });

      if (isDynamic && isCenter) {
        const glowI = (0.36 + 0.11 * audioLevel) * e;
        this._drawAmbientGlow(
          w * 0.5 + offset * slotStep + parX * 0.35,
          cyCenter + parY * 0.35,
          sz * 1.04,
          sz * 0.94,
          accent,
          glowI
        );
      }

      if (isSide) {
        const angle3D = Math.max(-36, Math.min(36, offset * 34));
        const warped = this._getWarpedCoverCanvas(item, sz, angle3D);
        if (warped) {
          ctx.save();
          ctx.globalAlpha = cardA;
          ctx.drawImage(warped, dx1, dy1, sz, sz);
          ctx.restore();
        }
      } else {
        const bCol = isMinimal ? null : accent;
        const bA = isMinimal ? 0 : (isDynamic ? 0.86 : 0.34);
        this._drawCoverSource(item, dx1, dy1, sz, 4 * uiScale, cardA * (timeState.isPlaying ? 1 : 0.8), bCol, bA);

        if (!timeState.isPlaying) {
          const bSz = 52 * uiScale;
          ctx.save();
          ctx.globalAlpha = cardA;
          ctx.fillStyle = "rgba(10, 11, 14, 0.58)";
          this._drawRoundedRectPath(cx - bSz * 0.5, cy - bSz * 0.5, bSz, bSz, 6 * uiScale);
          ctx.fill();
          ctx.fillStyle = "rgba(255,255,255,0.94)";
          const bw = Math.max(3, 5 * uiScale);
          const bh = 22 * uiScale;
          ctx.fillRect(cx - 4 * uiScale - bw, cy - bh * 0.5, bw, bh);
          ctx.fillRect(cx + 4 * uiScale, cy - bh * 0.5, bw, bh);
          ctx.restore();
        }
      }
    }

    const curItem = tracks[((carouselIndex % n) + n) % n] || activeTrack;
    const metaCx = Math.round(w * 0.5 + parX);
    const metaY = Math.round(cyCenter + parY + centerSz * 0.5 + 22 * uiScale);
    const caption = curItem.artist ? `${curItem.artist} :: "${curItem.title}"` : `"${curItem.title}"`;

    ctx.save();
    ctx.globalAlpha = e;
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    ctx.font = `italic 400 ${Math.round(16 * uiScale)}px system-ui, -apple-system, sans-serif`;
    ctx.fillStyle = "#f8fafc";
    ctx.fillText(this._truncateText(caption, w * 0.72), metaCx, metaY);

    const barW = centerSz;
    const barX1 = metaCx - Math.round(barW * 0.5);
    const barX2 = barX1 + barW;
    const barY = metaY + 32 * uiScale;
    const barH = Math.max(2, 2 * uiScale);
    if (!isMinimal && timeState.isPlaying && audioLevel > 0.01) {
      this._drawAudioSpectrum(barX1, barX2, barY - 3 * uiScale, audioBands, uiScale, accent, 14, 0.55 * e);
    }
    ctx.fillStyle = "rgba(255,255,255,0.2)";
    ctx.fillRect(barX1, barY, barW, barH);
    const fillW = barW * Math.max(0, Math.min(1, timeState.progress));
    if (fillW > 0.5) {
      ctx.fillStyle = timeState.isPlaying ? _rgbCss(accent, 0.95) : "rgba(188,192,198,0.9)";
      ctx.fillRect(barX1, barY, fillW, barH);
    }

    ctx.font = `400 ${Math.round(11 * uiScale)}px ui-monospace, Consolas, monospace`;
    ctx.fillStyle = "rgba(196,200,208,0.88)";
    ctx.textAlign = "left";
    ctx.fillText(formatTimeSec(timeState.currentSec), barX1, barY + 8 * uiScale);
    ctx.textAlign = "right";
    ctx.fillText(formatTimeSec(timeState.durationSec), barX2, barY + 8 * uiScale);
    ctx.restore();
  }

  _drawLyrics(activeText, nextText, viewMode, accent, theme, uiScale, alphaScale) {
    const isMinimal = theme === "MINIMAL";
    const act = String(activeText || "").trim();
    const nxt = isMinimal ? "" : String(nextText || "").trim();
    if ((!act && !nxt) || alphaScale <= 0.02) return;

    const { ctx, w, h } = this;
    const fadeE = _easeOutCubic(this.anim.lyricFade);
    const yAct = viewMode === "carousel" ? h - 110 * uiScale : h - 98 * uiScale;
    const yNxt = yAct + 22 * uiScale;

    ctx.save();
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    ctx.font = `600 ${Math.round((viewMode === "carousel" ? 16 : 15) * uiScale)}px system-ui, -apple-system, sans-serif`;
    const actTrunc = act ? this._truncateText(act, w * 0.76) : "";
    const aw = actTrunc ? ctx.measureText(actTrunc).width : 0;

    ctx.font = `400 ${Math.round((viewMode === "carousel" ? 12 : 11) * uiScale)}px system-ui, -apple-system, sans-serif`;
    const nxtTrunc = nxt ? this._truncateText(nxt, w * 0.68) : "";
    const nw = nxtTrunc ? ctx.measureText(nxtTrunc).width : 0;

    const maxW = Math.max(aw, nw);
    if (maxW > 0) {
      const bx = w * 0.5 - maxW * 0.5 - 14 * uiScale;
      const by = yAct - 6 * uiScale;
      const bh = (nxtTrunc ? 46 : 26) * uiScale;
      ctx.fillStyle = `rgba(8, 9, 13, ${((isMinimal ? 0.22 : 0.36) * alphaScale).toFixed(3)})`;
      this._drawRoundedRectPath(bx, by, maxW + 28 * uiScale, bh, 6 * uiScale);
      ctx.fill();
    }

    if (actTrunc) {
      const yOff = (1 - fadeE) * 5 * uiScale;
      const col = theme === "DYNAMIC ALBUM"
        ? [250 * 0.78 + accent[0] * 0.22, 250 * 0.78 + accent[1] * 0.22, 252 * 0.78 + accent[2] * 0.22]
        : [248, 250, 254];
      ctx.font = `600 ${Math.round((viewMode === "carousel" ? 16 : 15) * uiScale)}px system-ui, -apple-system, sans-serif`;
      ctx.fillStyle = _rgbCss(col, 0.94 * fadeE * alphaScale);
      ctx.fillText(actTrunc, w * 0.5, yAct + yOff);
    }

    if (nxtTrunc) {
      ctx.font = `400 ${Math.round((viewMode === "carousel" ? 12 : 11) * uiScale)}px system-ui, -apple-system, sans-serif`;
      ctx.fillStyle = `rgba(210, 214, 222, ${(0.42 * alphaScale).toFixed(3)})`;
      ctx.fillText(nxtTrunc, w * 0.5, yNxt);
    }
    ctx.restore();
  }

  _drawHandTrail(accent, theme, uiScale) {
    if (theme === "MINIMAL" || this.trail.length < 2) return;
    const { ctx } = this;
    const n = this.trail.length;
    ctx.save();
    ctx.lineCap = "round";
    for (let i = 0; i < n - 1; i++) {
      const t = (i + 1) / (n - 1);
      ctx.strokeStyle = _rgbCss(accent, 0.14 + 0.45 * t);
      ctx.lineWidth = Math.max(1, (1 + 1.1 * t) * uiScale);
      ctx.beginPath();
      ctx.moveTo(this.trail[i][0], this.trail[i][1]);
      ctx.lineTo(this.trail[i + 1][0], this.trail[i + 1][1]);
      ctx.stroke();
    }
    ctx.restore();
  }

  _drawHandVisual(pts, speeds, cursorPx, viewMode, hint, audioLevel, accent, theme, uiScale) {
    const { ctx } = this;
    const isMinimal = theme === "MINIMAL";
    const isGrid = viewMode !== "player";

    if (!pts || pts.length < 21) {
      if (isGrid && cursorPx) {
        ctx.save();
        ctx.strokeStyle = "rgba(255,255,255,0.85)";
        ctx.lineWidth = 1;
        ctx.strokeRect(cursorPx[0] - 10 * uiScale, cursorPx[1] - 10 * uiScale, 20 * uiScale, 20 * uiScale);
        ctx.restore();
      }
      return;
    }

    if (isMinimal) {
      ctx.save();
      ctx.strokeStyle = `rgba(255,255,255,${isGrid ? 0.25 : 0.42})`;
      ctx.lineWidth = 1;
      ctx.beginPath();
      for (const [a, b] of HAND_CONNECTIONS) {
        ctx.moveTo(pts[a][0], pts[a][1]);
        ctx.lineTo(pts[b][0], pts[b][1]);
      }
      ctx.stroke();
      ctx.fillStyle = "rgba(255,255,255,0.65)";
      const r = Math.max(2, 2.2 * uiScale);
      for (const tid of [4, 8, 12, 16, 20]) {
        ctx.beginPath();
        ctx.arc(pts[tid][0], pts[tid][1], r, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.restore();
      return;
    }

    const handSpan = Math.max(75 * uiScale, Math.hypot(pts[9][0] - pts[0][0], pts[9][1] - pts[0][1]));
    const scale = Math.max(0.75 * uiScale, Math.min(1.35 * uiScale, handSpan / 145));
    const wireA = Math.min(0.92, (isGrid ? 0.36 : 0.78) + 0.12 * audioLevel);

    ctx.save();
    ctx.strokeStyle = `rgba(255, 255, 255, ${wireA.toFixed(3)})`;
    ctx.lineWidth = 1;
    ctx.beginPath();
    for (const [a, b] of TRACKER_BASE_EDGES) {
      ctx.moveTo(pts[a][0], pts[a][1]);
      ctx.lineTo(pts[b][0], pts[b][1]);
    }
    ctx.stroke();

    // Dynamic nearest-neighbor cross-web
    const thresh = handSpan * 1.12;
    const pairs = [];
    for (let i = 0; i < TRACKER_KEY_NODES.length; i++) {
      const a = TRACKER_KEY_NODES[i];
      for (let j = i + 1; j < TRACKER_KEY_NODES.length; j++) {
        const b = TRACKER_KEY_NODES[j];
        const d = Math.hypot(pts[b][0] - pts[a][0], pts[b][1] - pts[a][1]);
        if (d < thresh) pairs.push([d, a, b]);
      }
    }
    pairs.sort((p, q) => p[0] - q[0]);
    ctx.strokeStyle = _rgbCss(accent, wireA * 0.85);
    ctx.beginPath();
    for (let k = 0; k < Math.min(8, pairs.length); k++) {
      const [, a, b] = pairs[k];
      ctx.moveTo(pts[a][0], pts[a][1]);
      ctx.lineTo(pts[b][0], pts[b][1]);
    }
    ctx.stroke();

    // Small sharp wireframe fingertip nodes
    const smallNodes = [4, 8, 12, 16, 20, 5, 13, 17, 0];
    const pulse = 1.5 * uiScale * audioLevel;
    ctx.strokeStyle = `rgba(255, 255, 255, ${wireA.toFixed(3)})`;
    for (const idx of smallNodes) {
      const [px, py] = pts[idx];
      const spd = speeds ? speeds[idx] : 0;
      const base = idx === 4 || idx === 8 || idx === 12 || idx === 16 || idx === 20 ? 13 : 10;
      const half = Math.max(4 * uiScale, Math.min(11 * uiScale, (base * scale + Math.min(7 * uiScale, spd * 0.45)) * 0.5)) + pulse;
      ctx.strokeRect(Math.round(px - half) + 0.5, Math.round(py - half) + 0.5, Math.round(half * 2), Math.round(half * 2));
      if (idx === 4 || idx === 8 || idx === 12 || idx === 16 || idx === 20) {
        ctx.fillStyle = _rgbCss(accent, 0.95);
        ctx.fillRect(px - 1.5, py - 1.5, 3, 3);
      }
    }

    // Gesture hint badge near index tip
    if (hint && hint.mode) {
      const label = hint.mode.toUpperCase();
      ctx.font = `400 ${Math.round(10 * uiScale)}px ui-monospace, Consolas, monospace`;
      ctx.fillStyle = _rgbCss(accent, 0.94);
      ctx.textAlign = "center";
      ctx.fillText(label, pts[8][0], Math.max(18, pts[8][1] - 20 * uiScale));
    }

    // Precision reticle in Wall mode
    if (viewMode === "wall" && cursorPx) {
      const [cx, cy] = cursorPx;
      const half = 11 * uiScale;
      ctx.strokeStyle = "rgba(255,255,255,0.92)";
      ctx.strokeRect(Math.round(cx - half) + 0.5, Math.round(cy - half) + 0.5, Math.round(half * 2), Math.round(half * 2));
      if (hint && hint.pinchDist < 0.09) {
        ctx.beginPath();
        ctx.moveTo(pts[4][0], pts[4][1]);
        ctx.lineTo(pts[8][0], pts[8][1]);
        ctx.stroke();
      }
    }
    ctx.restore();
  }

  _drawHud(platLabel, hasCamera, gestureEnabled, accent, theme, uiScale) {
    const { ctx } = this;
    const isMinimal = theme === "MINIMAL";
    const isDynamic = theme === "DYNAMIC ALBUM";
    const status = !gestureEnabled ? `${platLabel} · GESTURE OFF` : (hasCamera ? platLabel : `${platLabel} · NO CAM`);
    const dotCol = isMinimal ? [160, 164, 172] : (!gestureEnabled ? [120, 175, 235] : (isDynamic ? accent : [235, 240, 245]));
    const dotR = isMinimal ? 2.4 * uiScale : (isDynamic ? 3.8 * uiScale : 3.2 * uiScale);

    ctx.save();
    ctx.fillStyle = _rgbCss(dotCol, isMinimal ? 0.55 : 0.95);
    ctx.beginPath();
    ctx.arc(24 * uiScale, 24 * uiScale, dotR, 0, Math.PI * 2);
    ctx.fill();

    ctx.font = `400 ${Math.round(11 * uiScale)}px system-ui, -apple-system, sans-serif`;
    ctx.fillStyle = `rgba(235, 238, 244, ${isMinimal ? 0.42 : 0.85})`;
    ctx.textBaseline = "middle";
    ctx.fillText(status, 35 * uiScale, 24 * uiScale);
    ctx.restore();
  }

  _drawToast(text, alpha, uiScale) {
    const { ctx, w } = this;
    ctx.save();
    ctx.globalAlpha = Math.max(0, Math.min(1, alpha));
    ctx.font = `600 ${Math.round(14 * uiScale)}px system-ui, -apple-system, sans-serif`;
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    ctx.shadowColor = "rgba(0,0,0,0.75)";
    ctx.shadowBlur = 4;
    ctx.fillStyle = "#ffffff";
    ctx.fillText(text, w * 0.5, 20 * uiScale);
    ctx.restore();
  }

  _truncateText(str, maxPx) {
    const s = String(str || "");
    if (!s || this.ctx.measureText(s).width <= maxPx) return s;
    let lo = 0;
    let hi = s.length;
    while (lo < hi) {
      const mid = (lo + hi + 1) >> 1;
      if (this.ctx.measureText(s.slice(0, mid) + "...").width <= maxPx) lo = mid;
      else hi = mid - 1;
    }
    return lo > 0 ? s.slice(0, lo).trimEnd() + "..." : "...";
  }

  hitTestWall(x, y) {
    for (let i = this.lastWallRects.length - 1; i >= 0; i--) {
      const r = this.lastWallRects[i];
      if (x >= r.x && x <= r.x + r.size && y >= r.y && y <= r.y + r.size) return r.index;
    }
    return -1;
  }

  hitTestCarousel(x, y) {
    for (let i = this.lastCarouselRects.length - 1; i >= 0; i--) {
      const r = this.lastCarouselRects[i];
      if (x >= r.x && x <= r.x + r.size && y >= r.y && y <= r.y + r.size) return r.slotOffset;
    }
    return null;
  }
}
