export const HAND_CONNECTIONS = [
  [0, 1], [1, 2], [2, 3], [3, 4],
  [0, 5], [5, 6], [6, 7], [7, 8],
  [5, 9], [9, 10], [10, 11], [11, 12],
  [9, 13], [13, 14], [14, 15], [15, 16],
  [13, 17], [0, 17], [17, 18], [18, 19], [19, 20]
];

export const TRACKER_KEY_NODES = [0, 2, 4, 5, 8, 9, 12, 13, 16, 17, 20];
export const TRACKER_BASE_EDGES = [
  [0, 2], [2, 4], [4, 8], [8, 12], [12, 16], [16, 20], [20, 17], [17, 0],
  [0, 5], [0, 9], [0, 13], [5, 9], [9, 13], [13, 17], [2, 5],
  [5, 8], [9, 12], [13, 16]
];

function _dist(a, b) {
  return Math.hypot(a.x - b.x, a.y - b.y);
}

export function getPinchDistance(lm) {
  if (!lm || lm.length < 9) return 1.0;
  return _dist(lm[4], lm[8]);
}

export function isPeaceSign(lm) {
  if (!lm || lm.length < 21) return false;
  const wrist = lm[0];
  const idxUp = lm[8].y < lm[6].y && (lm[5].y - lm[8].y) > 0.05 && _dist(lm[8], wrist) > _dist(lm[6], wrist) * 1.05;
  const midUp = lm[12].y < lm[10].y && (lm[9].y - lm[12].y) > 0.05 && _dist(lm[12], wrist) > _dist(lm[10], wrist) * 1.05;
  const ringDown = lm[16].y > lm[14].y || _dist(lm[16], wrist) < _dist(lm[14], wrist) * 1.04;
  const pinkyDown = lm[20].y > lm[18].y || _dist(lm[20], wrist) < _dist(lm[18], wrist) * 1.04;
  return idxUp && midUp && ringDown && pinkyDown;
}

export function isPointingPose(lm) {
  if (!lm || lm.length < 21) return false;
  const wrist = lm[0];
  const idxExt = _dist(lm[8], wrist) > _dist(lm[6], wrist) * 1.12 && _dist(lm[8], lm[5]) > 0.06;
  const midCurled = _dist(lm[12], wrist) < _dist(lm[10], wrist) * 1.08;
  const ringCurled = _dist(lm[16], wrist) < _dist(lm[14], wrist) * 1.08;
  const pinkyCurled = _dist(lm[20], wrist) < _dist(lm[18], wrist) * 1.08;
  return idxExt && midCurled && ringCurled && pinkyCurled;
}

export function smoothLandmarks(curPts, lm, w, h, dt) {
  if (!lm || lm.length < 21) {
    return { points: null, speeds: new Float32Array(21) };
  }
  const clampedDt = Math.max(0.001, Math.min(0.05, dt || 0.016));
  if (!curPts) {
    return {
      points: lm.map((p) => [p.x * w, p.y * h]),
      speeds: new Float32Array(21)
    };
  }
  const alpha = 1 - Math.exp(-clampedDt * 26);
  const speedScale = 0.033 / Math.max(0.004, clampedDt);
  const points = new Array(21);
  const speeds = new Float32Array(21);
  for (let i = 0; i < 21; i++) {
    const tx = lm[i].x * w;
    const ty = lm[i].y * h;
    const ox = curPts[i][0];
    const oy = curPts[i][1];
    const nx = ox + alpha * (tx - ox);
    const ny = oy + alpha * (ty - oy);
    points[i] = [nx, ny];
    speeds[i] = Math.hypot(nx - ox, ny - oy) * speedScale;
  }
  return { points, speeds };
}

export function createGestureState() {
  return {
    peaceHoldMs: 0,
    peaceOffMs: 300,
    wasPeace: false,
    lastPeaceToggleMs: -10000,

    wasPinching: false,
    pinchCooldownUntilMs: 0,
    lockedWallIdx: null,

    swipeHistory: [],
    lastSwipeMs: -10000,

    lastStepMs: null,
    cursorNorm: null,
    hint: { mode: null, pinchDist: 1.0, swipeDir: null, lockedWallIdx: null }
  };
}

export function stepGestures(state, lm, viewMode, nowMs, opts = {}) {
  const { hoveredWallIdx = -1, gestureEnabled = true } = opts;
  const actions = [];
  const dtMs = state.lastStepMs === null ? 16.7 : Math.max(1, Math.min(80, nowMs - state.lastStepMs));
  state.lastStepMs = nowMs;

  if (!gestureEnabled || !lm || lm.length < 21) {
    state.peaceHoldMs = 0;
    state.peaceOffMs = Math.min(400, state.peaceOffMs + dtMs);
    if (state.peaceOffMs >= 220) state.wasPeace = false;
    state.wasPinching = false;
    state.lockedWallIdx = null;
    state.swipeHistory = [];
    state.cursorNorm = null;
    state.hint = { mode: null, pinchDist: 1.0, swipeDir: null, lockedWallIdx: null };
    return { actions, hint: state.hint };
  }

  // Cursor tracks index tip with gentle dt EMA
  const ix = lm[8].x;
  const iy = lm[8].y;
  if (!state.cursorNorm) {
    state.cursorNorm = [ix, iy];
  } else {
    const cAlpha = 1 - Math.exp(-(dtMs / 1000) * 20);
    state.cursorNorm = [
      state.cursorNorm[0] + cAlpha * (ix - state.cursorNorm[0]),
      state.cursorNorm[1] + cAlpha * (iy - state.cursorNorm[1])
    ];
  }

  const pinchDist = getPinchDistance(lm);
  const peaceNow = isPeaceSign(lm);
  let activeMode = null;

  // 1. Peace Sign -> Toggle Wall <-> Player (or exit Carousel to Player)
  if (peaceNow) {
    state.peaceHoldMs += dtMs;
    state.peaceOffMs = 0;
    activeMode = "peace";
    if (!state.wasPeace && state.peaceHoldMs >= 130 && nowMs - state.lastPeaceToggleMs >= 950) {
      actions.push({ type: "toggle_wall" });
      state.wasPeace = true;
      state.lastPeaceToggleMs = nowMs;
      state.pinchCooldownUntilMs = nowMs + 500;
      state.lockedWallIdx = null;
      state.swipeHistory = [];
    }
  } else {
    state.peaceHoldMs = 0;
    state.peaceOffMs += dtMs;
    if (state.peaceOffMs >= 220) state.wasPeace = false;
  }

  // 2. Pinch -> Pick Wall card (with Drift Lock) or Play/Pause in Player/Carousel
  if (!peaceNow && !state.wasPeace) {
    if (viewMode === "wall") {
      if (state.lockedWallIdx === null && pinchDist < 0.085 && hoveredWallIdx >= 0) {
        state.lockedWallIdx = hoveredWallIdx;
      } else if (state.lockedWallIdx !== null && pinchDist > 0.105 && !state.wasPinching) {
        state.lockedWallIdx = null;
      }
    } else {
      state.lockedWallIdx = null;
    }

    if (pinchDist < 0.048) {
      activeMode = "pinch";
      if (!state.wasPinching && nowMs >= state.pinchCooldownUntilMs) {
        if (viewMode === "wall") {
          const targetIdx = state.lockedWallIdx !== null ? state.lockedWallIdx : hoveredWallIdx;
          if (targetIdx >= 0) {
            actions.push({ type: "open_carousel", index: targetIdx });
            state.pinchCooldownUntilMs = nowMs + 750;
            state.lockedWallIdx = null;
          }
        } else {
          actions.push({ type: "play_pause" });
          state.pinchCooldownUntilMs = nowMs + 650;
        }
        state.wasPinching = true;
      }
    } else if (pinchDist > 0.075) {
      state.wasPinching = false;
    }

    // 3. Swipe Left / Right (Player & Carousel) -> Next / Prev track
    if (viewMode !== "wall" && pinchDist > 0.075) {
      const palm = lm[9];
      state.swipeHistory.push({ x: palm.x, y: palm.y, t: nowMs });
      const cutoff = nowMs - 240;
      while (state.swipeHistory.length > 0 && state.swipeHistory[0].t < cutoff) {
        state.swipeHistory.shift();
      }
      if (state.swipeHistory.length >= 3 && nowMs - state.lastSwipeMs >= 750) {
        const first = state.swipeHistory[0];
        const dx = palm.x - first.x;
        const dy = palm.y - first.y;
        if (Math.abs(dx) >= 0.16 && Math.abs(dx) > Math.abs(dy) * 1.55) {
          const dir = dx > 0 ? "next" : "prev";
          actions.push({ type: dir });
          state.lastSwipeMs = nowMs;
          state.swipeHistory = [];
          activeMode = dir;
        }
      }
    } else {
      state.swipeHistory = [];
    }
  }

  state.hint = {
    mode: activeMode,
    pinchDist,
    swipeDir: activeMode === "next" || activeMode === "prev" ? activeMode : null,
    lockedWallIdx: state.lockedWallIdx
  };
  return { actions, hint: state.hint };
}

export class WebHandTracker {
  constructor() {
    this.landmarker = null;
    this.delegate = "NONE";
    this.latestHands = [];
    this.mpMs = 0;
    this._lastVideoTime = -1;
    this._ready = false;
  }

  async init() {
    const { FilesetResolver, HandLandmarker } = await import("@mediapipe/tasks-vision");
    const vision = await FilesetResolver.forVisionTasks(
      "https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@0.10.18/wasm"
    );

    const common = {
      baseOptions: {
        modelAssetPath: "/hand_landmarker.task",
        delegate: "GPU"
      },
      runningMode: "VIDEO",
      numHands: 2,
      minHandDetectionConfidence: 0.65,
      minHandPresenceConfidence: 0.65,
      minTrackingConfidence: 0.65
    };

    try {
      this.landmarker = await HandLandmarker.createFromOptions(vision, common);
      this.delegate = "GPU";
    } catch (_) {
      common.baseOptions.delegate = "CPU";
      this.landmarker = await HandLandmarker.createFromOptions(vision, common);
      this.delegate = "CPU";
    }
    this._ready = true;
    return this.delegate;
  }

  detect(video, nowMs) {
    if (!this._ready || !this.landmarker || !video || video.readyState < 2) {
      return this.latestHands;
    }
    if (video.currentTime === this._lastVideoTime) {
      return this.latestHands;
    }
    this._lastVideoTime = video.currentTime;

    const t0 = performance.now();
    const res = this.landmarker.detectForVideo(video, nowMs);
    this.mpMs = performance.now() - t0;

    // Mirror X coordinates horizontally so landmarks align with mirrored webcam view
    if (res && Array.isArray(res.landmarks)) {
      this.latestHands = res.landmarks.map((hand) =>
        hand.map((p) => ({ x: 1 - p.x, y: p.y, z: p.z || 0 }))
      );
    } else {
      this.latestHands = [];
    }
    return this.latestHands;
  }

  dispose() {
    this._ready = false;
    if (this.landmarker) {
      try {
        this.landmarker.close();
      } catch (_) {}
      this.landmarker = null;
    }
  }
}
