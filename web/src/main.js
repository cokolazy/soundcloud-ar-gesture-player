import "./styles.css";
import {
  THEME_PRESETS,
  createDemoCatalog,
  createLocalTrackCover,
  extractAccentColor,
  parseTrackFilename
} from "./catalog.js";
import { WebAudioEngine } from "./audioEngine.js";
import { LyricsManager } from "./lyrics.js";
import { CleanCanvasRecorder } from "./recorder.js";
import {
  WebHandTracker,
  createGestureState,
  smoothLandmarks,
  stepGestures
} from "./gestures.js";
import {
  ARRenderer,
  _gridLayoutDims,
  computeGridSlotCenter,
  formatTimeSec
} from "./renderer.js";

const PREFS_KEY = "ar_music_gesture_prefs_v1";

function loadPrefs() {
  const defaults = {
    theme: "MONOCHROME",
    lyricsEnabled: true,
    audioReactive: true,
    showControls: true
  };
  try {
    const raw = localStorage.getItem(PREFS_KEY);
    if (!raw) return defaults;
    const parsed = JSON.parse(raw);
    return {
      theme: THEME_PRESETS.includes(parsed.theme) ? parsed.theme : defaults.theme,
      lyricsEnabled: parsed.lyricsEnabled !== undefined ? Boolean(parsed.lyricsEnabled) : defaults.lyricsEnabled,
      audioReactive: parsed.audioReactive !== undefined ? Boolean(parsed.audioReactive) : defaults.audioReactive,
      showControls: parsed.showControls !== undefined ? Boolean(parsed.showControls) : defaults.showControls
    };
  } catch (_) {
    return defaults;
  }
}

function savePrefs(prefs) {
  try {
    localStorage.setItem(PREFS_KEY, JSON.stringify(prefs));
  } catch (_) {}
}

// DOM refs
const video = document.getElementById("webcam");
const canvas = document.getElementById("ar-canvas");
const startScreen = document.getElementById("start-screen");
const camStatus = document.getElementById("cam-status");
const dropOverlay = document.getElementById("drop-overlay");
const recIndicator = document.getElementById("rec-indicator");
const recTimer = document.getElementById("rec-timer");
const controlBar = document.getElementById("control-bar");
const helpOverlay = document.getElementById("help-overlay");
const helpThemeTag = document.getElementById("help-theme-tag");
const fileInput = document.getElementById("audio-file-input");

const btnStartCam = document.getElementById("btn-start-cam");
const btnDemoNoCam = document.getElementById("btn-demo-nocam");
const btnPlay = document.getElementById("btn-play");
const btnMode = document.getElementById("btn-mode");
const btnRec = document.getElementById("btn-rec");
const btnTheme = document.getElementById("btn-theme");
const btnLyrics = document.getElementById("btn-lyrics");
const btnAudio = document.getElementById("btn-audio");
const btnCam = document.getElementById("btn-cam");
const btnUpload = document.getElementById("btn-upload");
const btnHelp = document.getElementById("btn-help");
const btnHideUi = document.getElementById("btn-hide-ui");
const btnShowUi = document.getElementById("btn-show-ui");
const btnCloseHelp = document.getElementById("btn-close-help");

// App state
const prefs = loadPrefs();
const tracks = createDemoCatalog();
const audio = new WebAudioEngine();
const lyrics = new LyricsManager();
const recorder = new CleanCanvasRecorder();
const tracker = new WebHandTracker();
const renderer = new ARRenderer(canvas);
const gestureState = createGestureState();

let viewMode = "player"; // "player" | "wall" | "carousel"
let activeIdx = 0;
let carouselIndex = 0;
let gestureEnabled = true;
let showHelp = false;

let camStream = null;
let hasCamera = false;
let trackerInitStarted = false;
let videoDevices = [];
let camDeviceIdx = 0;

let smoothedPoints = null;
let landmarkSpeeds = null;
let mouseWallPx = null;

let toastText = "";
let toastUntilMs = 0;

let bridgeTrack = null;
let bridgeLastUrl = "";
let bridgeCoverImg = null;
let bridgeLastTrackKey = "";
let bridgeTimeout = null;

function showToast(msg, durationMs = 1500) {
  toastText = msg;
  toastUntilMs = performance.now() + durationMs;
}

function getToastAlpha(nowMs) {
  const rem = toastUntilMs - nowMs;
  if (rem <= 0) return 0;
  return rem < 320 ? rem / 320 : 1;
}

function findHoveredWallIndex(ptrPx, count, w, h) {
  if (!ptrPx || count <= 0) return -1;
  const visibleCount = Math.min(35, count);
  const [cols, rows] = _gridLayoutDims(visibleCount);
  const marginX = w * 0.055;
  const marginTop = h * 0.095;
  const marginBottom = h * 0.145;
  const availW = Math.max(120, w - 2 * marginX);
  const availH = Math.max(120, h - marginTop - marginBottom);
  const cellW = availW / Math.max(1, cols);
  const cellH = availH / Math.max(1, rows);
  const focusRadius = Math.max(cellW, cellH) * 0.85;

  let bestIdx = -1;
  let bestDist = Infinity;
  for (let i = 0; i < visibleCount; i++) {
    const [cx, cy] = computeGridSlotCenter(i, visibleCount, cols, marginX, marginTop, cellW, cellH);
    const d = Math.hypot(cx - ptrPx[0], cy - ptrPx[1]);
    if (d < bestDist && d <= focusRadius) {
      bestDist = d;
      bestIdx = i;
    }
  }
  return bestIdx;
}

async function selectTrack(idx, autoPlay = true) {
  if (tracks.length === 0) return;
  activeIdx = ((idx % tracks.length) + tracks.length) % tracks.length;
  carouselIndex = activeIdx;
  const track = tracks[activeIdx];
  lyrics.requestTrack(track);
  await audio.loadTrack(track, autoPlay);
  syncControlUI();
}

async function togglePlayPause() {
  const playing = await audio.togglePlay();
  showToast(playing ? "PLAY" : "PAUSE");
  syncControlUI();
}

function cycleViewMode() {
  if (viewMode === "player") viewMode = "wall";
  else if (viewMode === "wall") viewMode = "carousel";
  else viewMode = "player";
  showToast(`MODE: ${viewMode.toUpperCase()}`);
  syncControlUI();
}

function cycleTheme() {
  const next = (THEME_PRESETS.indexOf(prefs.theme) + 1) % THEME_PRESETS.length;
  prefs.theme = THEME_PRESETS[next];
  savePrefs(prefs);
  showToast(`THEME: ${prefs.theme}`);
  syncControlUI();
}

function toggleLyrics() {
  prefs.lyricsEnabled = !prefs.lyricsEnabled;
  savePrefs(prefs);
  showToast(prefs.lyricsEnabled ? "LYRICS: ON" : "LYRICS: OFF");
  syncControlUI();
}

function toggleAudioReactive() {
  prefs.audioReactive = !prefs.audioReactive;
  savePrefs(prefs);
  showToast(prefs.audioReactive ? "AUDIO REACTIVE: ON" : "AUDIO REACTIVE: OFF");
  syncControlUI();
}

function toggleControlsVisible() {
  prefs.showControls = !prefs.showControls;
  savePrefs(prefs);
  syncControlUI();
}

function toggleHelp(force) {
  showHelp = typeof force === "boolean" ? force : !showHelp;
  helpOverlay.classList.toggle("hidden", !showHelp);
  helpThemeTag.textContent = `THEME: ${prefs.theme}`;
}

async function toggleRecording() {
  if (recorder.isRecording()) {
    const file = await recorder.stop();
    recIndicator.classList.add("hidden");
    showToast(file ? `SAVED: ${file}` : "REC STOPPED", 2200);
    syncControlUI();
    return;
  }
  await audio.unlock();
  const ok = recorder.start(canvas, audio.getAudioStream());
  if (ok) {
    recIndicator.classList.remove("hidden");
    showToast("RECORDING 60 FPS");
  } else {
    showToast("RECORD NOT SUPPORTED");
  }
  syncControlUI();
}

async function refreshVideoDevices() {
  if (!navigator.mediaDevices || !navigator.mediaDevices.enumerateDevices) return [];
  const all = await navigator.mediaDevices.enumerateDevices();
  videoDevices = all.filter((d) => d.kind === "videoinput");
  return videoDevices;
}

async function startCamera(deviceId = null) {
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    camStatus.textContent = "Camera API not available in this browser context.";
    return false;
  }
  try {
    camStatus.textContent = "Requesting camera access...";
    const constraints = {
      video: {
        width: { ideal: 1280 },
        height: { ideal: 720 },
        frameRate: { ideal: 60 },
        ...(deviceId ? { deviceId: { exact: deviceId } } : {})
      },
      audio: false
    };
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia(constraints);
    } catch (_) {
      stream = await navigator.mediaDevices.getUserMedia({ video: true, audio: false });
    }

    if (camStream) {
      for (const t of camStream.getTracks()) t.stop();
    }
    camStream = stream;
    video.srcObject = stream;
    await video.play();
    hasCamera = true;

    const list = await refreshVideoDevices();
    const activeTrackSettings = stream.getVideoTracks()[0]?.getSettings?.();
    if (activeTrackSettings?.deviceId && list.length > 0) {
      const idx = list.findIndex((d) => d.deviceId === activeTrackSettings.deviceId);
      if (idx >= 0) camDeviceIdx = idx;
    }

    if (!trackerInitStarted) {
      trackerInitStarted = true;
      camStatus.textContent = "Loading MediaPipe HandLandmarker...";
      tracker
        .init()
        .then((del) => {
          showToast(`TRACKER READY (${del})`);
        })
        .catch(() => {
          showToast("HAND TRACKER FAILED");
        });
    }
    startScreen.classList.add("hidden");
    syncControlUI();
    return true;
  } catch (err) {
    camStatus.textContent = `Camera error: ${err?.message || "Permission denied"}. You can still try Demo Mode.`;
    return false;
  }
}

async function switchCamera() {
  if (!hasCamera) {
    await startCamera();
    return;
  }
  const list = await refreshVideoDevices();
  if (list.length <= 1) {
    showToast("ONLY 1 CAMERA FOUND");
    return;
  }
  const nextIdx = (camDeviceIdx + 1) % list.length;
  const ok = await startCamera(list[nextIdx].deviceId);
  if (ok) {
    camDeviceIdx = nextIdx;
    showToast(`CAMERA #${nextIdx + 1}`);
  }
}

async function ingestAudioFiles(fileList) {
  const valid = [...fileList].filter(
    (f) => f.type.startsWith("audio/") || /\.(mp3|wav|ogg|m4a|flac|aac|webm)$/i.test(f.name)
  );
  if (valid.length === 0) {
    showToast("UNSUPPORTED AUDIO FILE");
    return;
  }

  let firstNewTrack = null;
  for (let i = valid.length - 1; i >= 0; i--) {
    const file = valid[i];
    const { artist, title } = parseTrackFilename(file.name);
    const { coverCanvas, accent } = createLocalTrackCover(title, artist, tracks.length + i + 7);
    const track = {
      id: `local-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
      index: 0,
      title,
      artist,
      platform: "LOCAL AUDIO",
      grooveId: 0,
      durationSec: 0,
      coverCanvas,
      accent,
      lrc: null,
      isLocal: true,
      audioUrl: URL.createObjectURL(file)
    };
    tracks.unshift(track);
    firstNewTrack = track;
  }

  for (let i = 0; i < tracks.length; i++) tracks[i].index = i;
  await selectTrack(0, true);
  if (firstNewTrack) showToast(`LOADED: ${firstNewTrack.title.slice(0, 24)}`);
}

function syncControlUI() {
  const tShort = prefs.theme === "DYNAMIC ALBUM" ? "Dynamic" : (prefs.theme === "MINIMAL" ? "Minimal" : "Mono");
  btnPlay.textContent = audio.isPlaying ? "Pause" : "Play";
  btnPlay.classList.toggle("active", audio.isPlaying);
  btnMode.textContent = viewMode.charAt(0).toUpperCase() + viewMode.slice(1);
  btnTheme.textContent = `Theme: ${tShort}`;
  btnLyrics.textContent = prefs.lyricsEnabled ? "Lyrics: ON" : "Lyrics: OFF";
  btnLyrics.classList.toggle("active", prefs.lyricsEnabled);
  btnAudio.textContent = prefs.audioReactive ? "Audio: ON" : "Audio: OFF";
  btnAudio.classList.toggle("active", prefs.audioReactive);

  const isRec = recorder.isRecording();
  btnRec.textContent = isRec ? "Stop [R]" : "Rec [R]";
  btnRec.classList.toggle("rec-active", isRec);

  controlBar.classList.toggle("hidden", !prefs.showControls);
  btnShowUi.classList.toggle("hidden", prefs.showControls);
  if (showHelp) helpThemeTag.textContent = `THEME: ${prefs.theme}`;
}

// Button listeners
btnStartCam.addEventListener("click", async () => {
  await audio.unlock();
  await selectTrack(0, true);
  await startCamera();
});

btnDemoNoCam.addEventListener("click", async () => {
  await audio.unlock();
  startScreen.classList.add("hidden");
  await selectTrack(0, true);
  showToast("DEMO MODE · CLICK CARDS OR PRESS [H]");
});

btnPlay.addEventListener("click", () => togglePlayPause());
btnMode.addEventListener("click", () => cycleViewMode());
btnRec.addEventListener("click", () => toggleRecording());
btnTheme.addEventListener("click", () => cycleTheme());
btnLyrics.addEventListener("click", () => toggleLyrics());
btnAudio.addEventListener("click", () => toggleAudioReactive());
btnCam.addEventListener("click", () => switchCamera());
btnUpload.addEventListener("click", () => fileInput.click());
btnHelp.addEventListener("click", () => toggleHelp());
btnCloseHelp.addEventListener("click", () => toggleHelp(false));
btnHideUi.addEventListener("click", () => toggleControlsVisible());
btnShowUi.addEventListener("click", () => toggleControlsVisible());

fileInput.addEventListener("change", (ev) => {
  if (ev.target.files && ev.target.files.length > 0) {
    ingestAudioFiles(ev.target.files);
    fileInput.value = "";
  }
});

// Canvas mouse click & hover support
canvas.addEventListener("mousemove", (ev) => {
  const rect = canvas.getBoundingClientRect();
  const scaleX = renderer.w / Math.max(1, rect.width);
  const scaleY = renderer.h / Math.max(1, rect.height);
  mouseWallPx = [(ev.clientX - rect.left) * scaleX, (ev.clientY - rect.top) * scaleY];
});
canvas.addEventListener("mouseleave", () => {
  mouseWallPx = null;
});
canvas.addEventListener("click", async (ev) => {
  await audio.unlock();
  const rect = canvas.getBoundingClientRect();
  const cx = (ev.clientX - rect.left) * (renderer.w / Math.max(1, rect.width));
  const cy = (ev.clientY - rect.top) * (renderer.h / Math.max(1, rect.height));
  if (viewMode === "wall") {
    const hitIdx = renderer.hitTestWall(cx, cy);
    if (hitIdx >= 0) {
      viewMode = "carousel";
      await selectTrack(hitIdx, true);
    }
  } else if (viewMode === "carousel") {
    const slotOff = renderer.hitTestCarousel(cx, cy);
    if (slotOff === 0) await togglePlayPause();
    else if (slotOff === -1) await selectTrack(carouselIndex - 1, true);
    else if (slotOff === 1) await selectTrack(carouselIndex + 1, true);
  } else {
    await togglePlayPause();
  }
});

// Drag & Drop audio files
let dragDepth = 0;
window.addEventListener("dragenter", (ev) => {
  ev.preventDefault();
  dragDepth++;
  dropOverlay.classList.remove("hidden");
});
window.addEventListener("dragover", (ev) => ev.preventDefault());
window.addEventListener("dragleave", () => {
  dragDepth = Math.max(0, dragDepth - 1);
  if (dragDepth === 0) dropOverlay.classList.add("hidden");
});
window.addEventListener("drop", (ev) => {
  ev.preventDefault();
  dragDepth = 0;
  dropOverlay.classList.add("hidden");
  if (ev.dataTransfer?.files?.length) {
    ingestAudioFiles(ev.dataTransfer.files);
  }
});

// Keyboard shortcuts
window.addEventListener("keydown", async (ev) => {
  if (ev.target && /INPUT|TEXTAREA/.test(ev.target.tagName)) return;
  const k = ev.key.toLowerCase();
  if (k === "h") {
    toggleHelp();
  } else if (k === "t") {
    cycleTheme();
  } else if (k === "l") {
    toggleLyrics();
  } else if (k === "a") {
    toggleAudioReactive();
  } else if (k === "r") {
    toggleRecording();
  } else if (k === "c") {
    switchCamera();
  } else if (k === "u") {
    toggleControlsVisible();
  } else if (k === "g") {
    cycleViewMode();
  } else if (k === "m") {
    gestureEnabled = !gestureEnabled;
    showToast(gestureEnabled ? "GESTURE: ON" : "GESTURE: OFF");
  } else if (k === "f") {
    if (!document.fullscreenElement) document.documentElement.requestFullscreen?.().catch(() => {});
    else document.exitFullscreen?.().catch(() => {});
  } else if (ev.code === "Space") {
    ev.preventDefault();
    await togglePlayPause();
  } else if (ev.key === "ArrowRight" || ev.key === "]") {
    await selectTrack(activeIdx + 1, true);
    showToast("NEXT >>");
  } else if (ev.key === "ArrowLeft" || ev.key === "[") {
    await selectTrack(activeIdx - 1, true);
    showToast("<< PREV");
  }
});

// Optional Chrome Extension bridge listener
window.addEventListener("message", (ev) => {
  const msg = ev?.data;
  if (!msg || msg.type !== "AR_MUSIC_BRIDGE_STATE" || !msg.payload) return;
  const p = msg.payload;
  bridgeTrack = {
    id: `bridge-${p.platform || "EXT"}`,
    platform: String(p.platform || "EXTENSION").toUpperCase(),
    title: String(p.title || "Unknown"),
    artist: String(p.artist || ""),
    isPlaying: Boolean(p.isPlaying),
    progress: Number(p.progress || 0),
    currentSec: Number(p.currentSec || 0),
    durationSec: Number(p.durationSec || 0),
    liveLyric: String(p.live_lyric || ""),
    coverImage: bridgeCoverImg
  };
  const key = `${bridgeTrack.artist}::${bridgeTrack.title}`;
  if (key !== bridgeLastTrackKey) {
    bridgeLastTrackKey = key;
    lyrics.requestTrack(bridgeTrack);
  }
  if (p.cover && p.cover !== bridgeLastUrl) {
    bridgeLastUrl = p.cover;
    const img = new Image();
    img.crossOrigin = "anonymous";
    img.onload = () => {
      bridgeCoverImg = img;
      if (bridgeTrack) {
        bridgeTrack.coverImage = img;
        bridgeTrack.accent = extractAccentColor(img);
      }
    };
    img.onerror = () => {
      bridgeCoverImg = null;
    };
    img.src = p.cover;
  }
  clearTimeout(bridgeTimeout);
  bridgeTimeout = setTimeout(() => {
    bridgeTrack = null;
  }, 15000);
});

audio.onEnded = () => {
  selectTrack(activeIdx + 1, true);
};

// Initialize lyrics & initial track state without forcing sound until user interaction
audio.track = tracks[0];
lyrics.requestTrack(tracks[0]);
syncControlUI();

// Main 60 FPS loop
let prevPerfMs = performance.now();
function loop(nowMs) {
  const dt = Math.max(0.001, Math.min(0.05, (nowMs - prevPerfMs) / 1000));
  prevPerfMs = nowMs;

  if (recorder.isRecording()) {
    const el = Math.floor(recorder.elapsedSec());
    const mm = String(Math.floor(el / 60)).padStart(2, "0");
    const ss = String(el % 60).padStart(2, "0");
    recTimer.textContent = `REC ${mm}:${ss}`;
  }

  // Hand tracking detect (runs once per unique webcam frame)
  const hands = hasCamera ? tracker.detect(video, nowMs) : [];
  const primaryHand = hands && hands.length > 0 ? hands[0] : null;
  if (primaryHand) {
    const sm = smoothLandmarks(smoothedPoints, primaryHand, renderer.w, renderer.h, dt);
    smoothedPoints = sm.points;
    landmarkSpeeds = sm.speeds;
  } else {
    smoothedPoints = null;
    landmarkSpeeds = null;
  }

  // Hover computation for Magnetic Wall
  const handCursorPx = gestureEnabled && gestureState.cursorNorm
    ? [gestureState.cursorNorm[0] * renderer.w, gestureState.cursorNorm[1] * renderer.h]
    : null;
  const activeWallPtr = handCursorPx || (hasCamera ? null : mouseWallPx);
  const hoveredWallIdx = viewMode === "wall"
    ? findHoveredWallIndex(activeWallPtr, tracks.length, renderer.w, renderer.h)
    : -1;

  // Step gesture state machine
  const { actions, hint } = stepGestures(gestureState, primaryHand, viewMode, nowMs, {
    hoveredWallIdx,
    gestureEnabled
  });

  for (const act of actions) {
    if (act.type === "toggle_wall") {
      if (viewMode === "player") {
        viewMode = "wall";
        showToast("ALBUM WALL");
      } else {
        viewMode = "player";
        showToast("PLAYER");
      }
      syncControlUI();
    } else if (act.type === "open_carousel") {
      viewMode = "carousel";
      selectTrack(act.index, true);
      showToast(tracks[act.index]?.title?.slice(0, 22) || "CAROUSEL");
    } else if (act.type === "play_pause") {
      togglePlayPause();
    } else if (act.type === "next") {
      selectTrack(activeIdx + 1, true);
      showToast("NEXT >>");
    } else if (act.type === "prev") {
      selectTrack(activeIdx - 1, true);
      showToast("<< PREV");
    }
  }

  // Decide active display track (local/demo vs optional Chrome bridge when local demo is paused)
  const useBridge = Boolean(bridgeTrack && !audio.isPlaying);
  const displayTrack = useBridge ? bridgeTrack : tracks[activeIdx];
  const timeState = useBridge
    ? {
        isPlaying: bridgeTrack.isPlaying,
        currentSec: bridgeTrack.currentSec,
        durationSec: bridgeTrack.durationSec,
        progress: bridgeTrack.progress
      }
    : audio.getTimeState();

  const { level: audioLevel, bands: audioBands } = audio.getAudioFeatures(prefs.audioReactive);
  const lyricLines = prefs.lyricsEnabled
    ? lyrics.getSyncedLines(timeState.currentSec, useBridge ? bridgeTrack.liveLyric : "")
    : { active: "", next: "" };

  const palmPx = primaryHand && smoothedPoints ? smoothedPoints[9] : null;
  const parallaxNorm = gestureEnabled && primaryHand ? [primaryHand[9].x, primaryHand[9].y] : null;
  const trailTip = gestureEnabled && smoothedPoints ? smoothedPoints[8] : null;

  renderer.pushTrailPoint(trailTip, prefs.theme);
  renderer.updateState(dt, {
    viewMode,
    carouselIndex,
    trackCount: tracks.length,
    activeTrack: displayTrack,
    hoveredWallIdx,
    lockedWallIdx: hint.lockedWallIdx,
    tracks,
    theme: prefs.theme,
    parallaxNorm,
    palmPx,
    audioLevel,
    isPlaying: timeState.isPlaying,
    audioReactive: prefs.audioReactive
  });

  renderer.render({
    dt,
    video,
    hasCamera,
    tracks,
    activeTrack: displayTrack,
    carouselIndex,
    timeState,
    audioLevel,
    audioBands,
    theme: prefs.theme,
    lyricsEnabled: prefs.lyricsEnabled,
    lyricLines,
    gestureEnabled,
    smoothedPoints,
    landmarkSpeeds,
    cursorPx: activeWallPtr,
    gestureHint: hint,
    hoveredWallIdx,
    lockedWallIdx: hint.lockedWallIdx,
    toastText,
    toastAlpha: getToastAlpha(nowMs),
    viewMode,
    externalMeta: useBridge ? bridgeTrack : null
  });

  requestAnimationFrame(loop);
}

requestAnimationFrame(loop);
