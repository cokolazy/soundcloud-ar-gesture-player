import assert from "node:assert/strict";
import { cleanTrackQuery, parseLrcLines, lookupSyncedLines } from "./src/lyrics.js";
import { parseTrackFilename } from "./src/catalog.js";
import { computeGridSlotCenter } from "./src/renderer.js";
import {
  createGestureState,
  getPinchDistance,
  isPeaceSign,
  isPointingPose,
  smoothLandmarks,
  stepGestures
} from "./src/gestures.js";

// 1. Lyrics parser + normalization + lookup
assert.deepEqual(cleanTrackQuery("Midnight City (Official Video) feat. M83", "M83"), {
  artist: "M83",
  title: "Midnight City"
});
assert.deepEqual(cleanTrackQuery("Nujabes - Luv(sic) [Remastered 2020]", ""), {
  artist: "Nujabes",
  title: "Luv(sic)"
});

const parsed = parseLrcLines("[ar:Test]\n[00:10.50][00:45.00]Chorus line\n[00:05.00]First line\n[00:20.250]Second line");
assert.deepEqual(
  parsed.map((x) => [Number(x.time.toFixed(2)), x.text]),
  [[5.0, "First line"], [10.5, "Chorus line"], [20.25, "Second line"], [45.0, "Chorus line"]]
);
assert.deepEqual(lookupSyncedLines(parsed, 6.0), { active: "First line", next: "Chorus line" });
assert.deepEqual(lookupSyncedLines(parsed, 21.0), { active: "Second line", next: "Chorus line" });

// 2. Filename metadata extraction
assert.deepEqual(parseTrackFilename("Daft Punk - Voyager.mp3"), { artist: "Daft Punk", title: "Voyager" });
assert.deepEqual(parseTrackFilename("ambient_loop_01.wav"), { artist: "Local Audio", title: "ambient loop 01" });

// 3. Center-aligned last row in Magnetic Wall
const fullSlot = computeGridSlotCenter(0, 13, 6, 100, 100, 100, 100);
const orphanSlot = computeGridSlotCenter(12, 13, 6, 100, 100, 100, 100);
assert.equal(fullSlot[0], 150);
assert.equal(orphanSlot[0], 400);

// 4. Gesture pose recognition & state machine
function makeHand(mode, px = 0.5, py = 0.6) {
  const h = Array.from({ length: 21 }, () => ({ x: px, y: py + 0.3 }));
  h[9] = { x: px, y: py };
  h[5] = { x: px - 0.05, y: py };
  h[13] = { x: px + 0.05, y: py };
  h[17] = { x: px + 0.1, y: py + 0.02 };
  h[6] = { x: px - 0.05, y: py - 0.1 };
  h[10] = { x: px, y: py - 0.1 };
  h[14] = { x: px + 0.05, y: py - 0.1 };
  h[18] = { x: px + 0.1, y: py - 0.1 };
  h[4] = { x: px - 0.15, y: py };
  if (mode === "peace") {
    h[8] = { x: px - 0.04, y: py - 0.3 };
    h[12] = { x: px + 0.02, y: py - 0.3 };
  } else if (mode === "point") {
    h[8] = { x: px, y: py - 0.3 };
  } else if (mode === "pinch") {
    h[8] = { x: px, y: py - 0.15 };
    h[4] = { x: px + 0.015, y: py - 0.15 };
  }
  return h;
}

assert.equal(isPeaceSign(makeHand("peace")), true);
assert.equal(isPeaceSign(makeHand("point")), false);
assert.equal(isPointingPose(makeHand("point")), true);
assert.equal(isPointingPose(makeHand("peace")), false);
assert.ok(getPinchDistance(makeHand("pinch")) < 0.04);

const st = createGestureState();
// Peace hold toggles Wall
let toggled = false;
for (let i = 0; i < 6; i++) {
  const { actions } = stepGestures(st, makeHand("peace"), "player", 1000 + i * 50, {});
  if (actions.some((a) => a.type === "toggle_wall")) toggled = true;
}
assert.equal(toggled, true);

// Release peace, test Pinch Drift Lock in Wall -> open_carousel index 3
for (let i = 0; i < 6; i++) {
  stepGestures(st, makeHand("point"), "wall", 1400 + i * 60, { hoveredWallIdx: 3 });
}
const lockPre = makeHand("pinch", 0.3);
lockPre[4].x = lockPre[8].x + 0.07; // approaching pinch (< 0.085) -> lock index 3
stepGestures(st, lockPre, "wall", 2000, { hoveredWallIdx: 3 });
assert.equal(st.lockedWallIdx, 3);
const pickRes = stepGestures(st, makeHand("pinch", 0.8), "wall", 2100, { hoveredWallIdx: 9 });
assert.deepEqual(pickRes.actions, [{ type: "open_carousel", index: 3 }]);

// Swipe left -> right -> next
const swSt = createGestureState();
let swipeAct = null;
for (let i = 0; i < 6; i++) {
  const { actions } = stepGestures(swSt, makeHand("point", 0.3 + i * 0.06, 0.6), "carousel", 3000 + i * 35, {});
  if (actions.length) swipeAct = actions[0];
}
assert.deepEqual(swipeAct, { type: "next" });

// Landmark smoothing sanity
const sm0 = smoothLandmarks(null, makeHand("point", 0.3), 1280, 720, 0.016);
const sm1 = smoothLandmarks(sm0.points, makeHand("point", 0.6), 1280, 720, 0.016);
assert.ok(sm1.points[9][0] > sm0.points[9][0]);

console.log("WEB_CORE_TESTS_OK");
