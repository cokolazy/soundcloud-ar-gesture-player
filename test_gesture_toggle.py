import argparse
import ast
import json
import math
import os
import queue
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import types
import urllib.parse
import urllib.request
import wave
from collections import deque
from datetime import datetime
import cv2
import numpy as np

with open("soundcloud_ar_player.py", encoding="utf-8") as f:
    tree = ast.parse(f.read())

while_node = next(
    n for stmt in tree.body
    for n in (stmt.body if isinstance(stmt, ast.Try) else [stmt])
    if isinstance(n, ast.While)
)
func_nodes = [
    n for n in tree.body
    if isinstance(n, ast.FunctionDef) and n.name in (
        "_sc", "format_time_sec", "parse_time_str", "_norm_cover_key",
        "make_track_sig", "item_matches_now_playing", "make_play_grid_payload",
        "find_matching_grid_index", "begin_track_switch",
        "apply_now_playing_payload", "apply_grid_items_payload",
        "smooth_hand_landmarks",
        "is_peace_sign", "is_fist", "is_three_finger_pause", "is_open_palm",
        "get_pistol_direction", "is_pointing_pose", "_ray_hits_rect",
        "get_carousel_side_rects", "get_carousel_point_target",
        "clamp_wall_card_rect", "compute_grid_slot_center",
    )
]


def pt(x, y):
    return types.SimpleNamespace(x=x, y=y)


def make_hand(mode, palm_x=0.5, palm_y=0.6):
    h = [pt(palm_x, palm_y + 0.3)] * 21
    h[9] = pt(palm_x, palm_y)
    h[5] = pt(palm_x - 0.05, palm_y)
    h[13] = pt(palm_x + 0.05, palm_y)
    h[17] = pt(palm_x + 0.10, palm_y + 0.02)
    for pip, dx in ((6, -0.05), (10, 0.0), (14, 0.05), (18, 0.10)):
        h[pip] = pt(palm_x + dx, palm_y - 0.1)
    for tip, dx in ((8, -0.05), (12, 0.0), (16, 0.05), (20, 0.10)):
        h[tip] = pt(palm_x + dx, palm_y + 0.1)
    h[4] = pt(palm_x - 0.15, palm_y)
    if mode == "palm":
        for tip, dx in ((8, -0.05), (12, 0.0), (16, 0.05), (20, 0.10)):
            h[tip] = pt(palm_x + dx, palm_y - 0.3)
    elif mode == "palm_thumb_closed":
        for tip, dx in ((8, -0.05), (12, 0.0), (16, 0.05), (20, 0.10)):
            h[tip] = pt(palm_x + dx, palm_y - 0.3)
        h[4] = pt(palm_x - 0.04, palm_y)
    elif mode == "peace":
        h[8] = pt(palm_x - 0.04, palm_y - 0.3)
        h[12] = pt(palm_x + 0.02, palm_y - 0.3)
    elif mode == "wide_peace":
        # V-sign lebar: sudut miring lebar (~50 derajat, abs(dy) < abs(dx) tapi abs(dy) > abs(dx) * 0.65)
        h[6] = pt(palm_x - 0.14, palm_y - 0.10)
        h[8] = pt(palm_x - 0.25, palm_y - 0.17)
        h[10] = pt(palm_x + 0.10, palm_y - 0.10)
        h[12] = pt(palm_x + 0.20, palm_y - 0.17)
        # Jari manis & kelingking ditekuk santai (sedikit di atas/dekat pip)
        h[16] = pt(palm_x + 0.05, palm_y - 0.09)
        h[20] = pt(palm_x + 0.10, palm_y - 0.09)
    elif mode == "three_pause":
        # Telunjuk (8), Tengah (12), Kelingking (20) lurus ke atas; Manis (16) ditekuk; Ibu jari (4) terlipat ke telapak
        h[8] = pt(palm_x - 0.05, palm_y - 0.3)
        h[12] = pt(palm_x, palm_y - 0.3)
        h[20] = pt(palm_x + 0.10, palm_y - 0.28)
        h[16] = pt(palm_x + 0.05, palm_y + 0.08)
        h[4] = pt(palm_x + 0.03, palm_y + 0.02)
    elif mode == "three_thumb_out":
        # Sama seperti 3-jari tapi ibu jari terentang keluar -> bukan three_pause
        h[8] = pt(palm_x - 0.05, palm_y - 0.3)
        h[12] = pt(palm_x, palm_y - 0.3)
        h[20] = pt(palm_x + 0.10, palm_y - 0.28)
        h[16] = pt(palm_x + 0.05, palm_y + 0.08)
        h[4] = pt(palm_x - 0.22, palm_y - 0.02)
    return h


def make_pistol(direction="right", two_finger=True, middle_up=False):
    sign = 1 if direction == "right" else -1
    wx, wy = 0.5 - sign * 0.15, 0.55
    h = [pt(wx, wy)] * 21
    h[3] = pt(0.5 - sign * 0.05, 0.45)
    h[4] = pt(0.5 - sign * 0.05, 0.35)
    h[5] = pt(0.5, 0.48)
    h[6] = pt(0.5 + sign * 0.08, 0.48)
    h[8] = pt(0.5 + sign * 0.20, 0.47)
    h[9] = pt(0.5, 0.54)
    h[10] = pt(0.5 + sign * 0.08, 0.54)
    if middle_up:
        h[12] = pt(0.5, 0.30)
    elif two_finger:
        h[12] = pt(0.5 + sign * 0.20, 0.53)
    else:
        h[12] = pt(wx + sign * 0.04, 0.54)
    h[14], h[16] = pt(0.5 + sign * 0.06, 0.60), pt(wx + sign * 0.03, 0.60)
    h[18], h[20] = pt(0.5 + sign * 0.05, 0.65), pt(wx + sign * 0.03, 0.65)
    return h


def make_point_hand(tip_x, tip_y, base_x=None, base_y=None):
    """Pose 1 jari menunjuk (telunjuk 8 lurus dari base 5 ke tip 8; tengah, manis, kelingking ditekuk)."""
    if base_x is None:
        base_x = tip_x
    if base_y is None:
        base_y = min(0.92, tip_y + 0.14)
    wx, wy = base_x + 0.02, min(0.98, base_y + 0.16)
    h = [pt(wx, wy)] * 21
    h[0] = pt(wx, wy)
    h[5] = pt(base_x, base_y)
    h[6] = pt(base_x + 0.45 * (tip_x - base_x), base_y + 0.45 * (tip_y - base_y))
    h[8] = pt(tip_x, tip_y)
    h[9] = pt(base_x + 0.03, base_y + 0.01)
    h[4] = pt(base_x - 0.04, base_y + 0.04)
    for pip, tip, dx in ((10, 12, 0.03), (14, 16, 0.06), (18, 20, 0.09)):
        h[pip] = pt(base_x + dx, base_y - 0.04)
        h[tip] = pt(wx + dx * 0.4, wy - 0.05)
    return h


def _wrap_hands(hand_entry):
    if hand_entry is None:
        return []
    if isinstance(hand_entry, list) and len(hand_entry) > 0 and isinstance(hand_entry[0], list):
        return hand_entry
    return [hand_entry]


def run_sequence(steps, init_grid=False, init_mode=None, debug_skeleton=False, grid_items=None, grid_hover_fn=None, switch_cam_result=None):
    """Jalankan loop utama dengan frame sintetis (time, hand_or_hands_or_None, key)."""
    idx = [0]
    commands, lines_drawn, ellipses_drawn, card_draws, states = [], [0], [0], [0], []
    start_mode = init_mode if init_mode is not None else ("wall" if init_grid else "player")
    start_grid = (start_mode != "player")
    items_list = grid_items if grid_items is not None else [
        {"index": i, "id": f"https://ex.com/c{i}.jpg::track {i}", "title": f"Track {i}", "artist": f"Art {i}", "cover": f"https://ex.com/c{i}.jpg"}
        for i in range(6)
    ]

    cam_sw_res = switch_cam_result if switch_cam_result is not None else (True, 1, (1280, 720), "MSMF")

    class FakeCam:
        def __init__(self):
            self.switch_calls = 0
            self._cam_index = 0
        def is_open(self):
            if idx[0] > 0:
                states.append((ns["gesture_enabled"], ns["grid_open"], ns["was_palm_toggle"], ns["status_text"], ns["view_mode"], ns["carousel_index"]))
            return idx[0] < len(steps)
        def get_latest(self):
            return (types.SimpleNamespace(shape=(720, 1280, 3)), idx[0] + 1, 60.0)
        def switch_next_camera(self, max_index=4):
            self.switch_calls += 1
            if cam_sw_res[0]:
                self._cam_index = cam_sw_res[1]
            return cam_sw_res

    fake_cam = FakeCam()

    class FakeTracker:
        def submit(self, *a, **k): pass
        def get_latest(self):
            return (_wrap_hands(steps[idx[0]][1]), idx[0] + 1, 10.0)

    class FakeCV2:
        COLOR_BGR2RGB = LINE_AA = FONT_HERSHEY_SIMPLEX = INTER_LINEAR = 0
        WND_PROP_FULLSCREEN = 1
        WND_PROP_VISIBLE = 2
        WINDOW_NORMAL = 0
        WINDOW_FULLSCREEN = 1
        def flip(self, f, _): return f
        def resize(self, f, *a, **k): return f
        def cvtColor(self, f, _): return f
        def line(self, *a, **k): lines_drawn[0] += 1
        def circle(self, *a, **k): pass
        def ellipse(self, *a, **k): ellipses_drawn[0] += 1
        def putText(self, *a, **k): pass
        def imshow(self, *a, **k): pass
        def setWindowProperty(self, *a, **k): pass
        def getWindowProperty(self, *a, **k): return 1
        def waitKey(self, _):
            key = steps[idx[0]][2]
            idx[0] += 1
            return key

    anim = {
        "last_time": None, "last_dt": 0.033,
        "card_anim": 1.0 if start_mode == "player" else 0.0,
        "grid_anim": 1.0 if start_mode == "wall" else 0.0,
        "wall_pop": 0.0,
        "carousel_anim": 1.0 if start_mode == "carousel" else 0.0,
        "carousel_anim_pos": 0.0,
        "point_hover_left": 0.0, "point_hover_right": 0.0,
        "point_target": None, "point_progress": 0.0,
        "card_pulse_x": 0.0, "card_pulse_y": 0.0,
        "display_progress": 0.65, "display_current_sec": 90.0,
        "_last_clock_sync_time": 0.0, "_last_clock_track_key": ("", "", ""),
        "pinch_anim": 0.0,
        "card_scales": [1.0] * 35, "card_alphas": [0.5] * 35,
        "hover_label_anim": 0.0, "last_hovered_item": None,
        "current_accent_bgr": [235.0, 235.0, 235.0],
        "target_accent_bgr": (235, 235, 235),
        "_last_accent_url": "",
        "last_lyric_line": "",
        "lyric_fade": 1.0,
        "player_lyrics_lift": 0.0,
        "gesture_hint": {
            "mode": None, "view_mode": start_mode, "pinch_dist": 1.0,
            "pistol_dir": None, "two_finger_pistol": False,
            "point_target": None, "point_remaining": 1.0, "point_locked": False,
            "three_locked": False, "is_playing": False,
        },
    }

    def fake_update_anim(now, is_grid_open, info, is_pinching, mode=None, carousel_target=0, carousel_count=0, dt_override=None, **k):
        m = mode if mode is not None else ("wall" if is_grid_open else "player")
        anim["card_anim"] = 1.0 if m == "player" else 0.0
        anim["grid_anim"] = 1.0 if m == "wall" else 0.0
        anim["carousel_anim"] = 1.0 if m == "carousel" else 0.0
        anim["carousel_anim_pos"] = float(carousel_target)

    def fake_hold_ring(frame, palm_px, ratio, is_gesture_on):
        ellipses_drawn[0] += 1

    draw_events = []

    class FakeAudioAnalyzer:
        def get_state(self):
            return (0.0, [0.0] * 20)

    class FakeRecorder:
        def __init__(self):
            self.recording = False
            self.started_args = []
            self.submitted = 0
            self.stopped_count = 0
            self._path = None

        def is_recording(self):
            return self.recording

        def is_muxing(self):
            return False

        def poll_status(self):
            return None

        def wait_mux(self, timeout=10.0):
            pass

        def elapsed_sec(self):
            return 1.5 if self.recording else 0.0

        def start(self, output_path, width, height, fps=60.0, audio_analyzer=None, sync_to_clock=True):
            self.recording = True
            self._path = output_path
            self.started_args.append((output_path, width, height, fps))
            return True

        def submit(self, frame, timestamp=None):
            self.submitted += 1
            draw_events.append("submit")
            return True

        def stop(self, wait_mux=False):
            if not self.recording:
                return None
            self.recording = False
            self.stopped_count += 1
            return self._path

    fake_rec = FakeRecorder()
    saved_configs = []

    class FakeLyricsManager:
        def __init__(self):
            self.requested = []
        def request_track(self, artist, title):
            self.requested.append((artist, title))
        def get_synced_lines(self, elapsed_sec, live_fallback=""):
            return ("Sample Active Lyric", "Sample Next Lyric") if ns["now_playing"].get("_test_lyrics") else (str(live_fallback or ""), "")

    ns = {
        "WINDOW_NAME": "AR Music Gesture Player",
        "TARGET_UI_FPS": 60.0,
        "AUDIO_NUM_BANDS": 20,
        "THEME_PRESETS": ("MONOCHROME", "DYNAMIC ALBUM", "MINIMAL"),
        "os": os, "datetime": datetime,
        "math": math, "re": re, "cam": fake_cam, "tracker": FakeTracker(),
        "audio_analyzer": FakeAudioAnalyzer(),
        "lyrics_manager": FakeLyricsManager(),
        "recorder": fake_rec,
        "pace_frame": lambda *a, **k: None,
        "reset_canvas_cache": lambda: None,
        "get_app_dir": lambda: ".",
        "_sc": lambda val, ui_scale: max(1, int(round(val * ui_scale))),
        "get_theme_accent_bgr": lambda t: (255, 255, 255),
        "update_hand_trail": lambda *a, **k: None,
        "draw_hand_trail": lambda *a, **k: None,
        "update_beat_particles": lambda *a, **k: 0.0,
        "draw_beat_particles": lambda *a, **k: None,
        "update_hand_parallax": lambda px, py, nx, ny, dt, t="MONOCHROME": (px, py),
        "save_user_config": lambda cfg, path=None: saved_configs.append(dict(cfg)) or True,
        "time": types.SimpleNamespace(time=lambda: steps[idx[0]][0], perf_counter=lambda: steps[idx[0]][0]),
        "cv2": FakeCV2(),
        "mp": types.SimpleNamespace(Image=lambda **k: None, ImageFormat=types.SimpleNamespace(SRGB=0)),
        "HAND_CONNECTIONS": [(0, 1)],
        "exp_smooth": lambda cur, tgt, spd, dt: cur + (tgt - cur) * (1.0 - math.exp(-spd * dt)),
        "ease_out_cubic": lambda x: 1.0 - (1.0 - max(0.0, min(1.0, x))) ** 3,
        "get_canvas_size": lambda is_fs: (1920, 1080) if is_fs else (1280, 720),
        "prepare_canvas_frame": lambda raw_f, fid, cw, ch, dim_alpha=1.0, **k: types.SimpleNamespace(shape=(ch, cw, 3)),
        "last_action_time": 0, "last_toggle_time": 0, "COOLDOWN": 1.1, "THREE_COOLDOWN": 0.65, "TOGGLE_COOLDOWN": 1.4,
        "view_mode": start_mode, "grid_open": start_grid, "carousel_index": 0,
        "carousel_entry_grace_until": 0.0, "entry_point_lock": False,
        "locked_wall_idx": None, "last_wall_hovered_idx": -1,
        "grid_request_pending": False,
        "POINT_HOLD_DURATION": 1.0, "point_target": None, "point_hold_start": None,
        "was_point_triggered": False, "point_off_frames": 0,
        "now_playing_seq": 0, "last_seen_np_seq": 0,
        "pending_track_switch_until": 0.0, "carousel_manual_lock_until": 0.0,
        "prev_track_sig": ("", "", ""),
        "was_three_pause": False, "three_on_frames": 0, "three_off_frames": 0,
        "was_peace": False, "peace_on_frames": 0, "peace_off_frames": 0,
        "was_pistol": False, "pistol_dir": None, "pistol_on_frames": 0, "pistol_off_frames": 0,
        "gesture_enabled": True, "show_debug_skeleton": debug_skeleton, "show_perf_hud": False,
        "audio_reactive_enabled": True, "lyrics_enabled": True, "show_help_overlay": False,
        "app_start_time": None, "parallax_x": 0.0, "parallax_y": 0.0,
        "theme_index": 0, "current_theme": "MONOCHROME",
        "hand_trail": deque(maxlen=14), "beat_particles": [[100.0, 100.0, 0.0, -20.0, 0.5, 0.8, 1]],
        "prev_audio_level": 0.0,
        "is_fullscreen": False,
        "palm_hold_start": None, "PALM_HOLD_DURATION": 1.0,
        "was_palm_toggle": False, "palm_off_frames": 0, "prev_two_palms": None, "last_two_palms_still": False,
        "last_det_seq": -1, "ui_fps": 60.0, "prev_loop_t": None,
        "last_canvas_size": (1280, 720),
        "cursor_x": None, "cursor_y": None, "status_text": "", "status_timer": 0,
        "grid_items": items_list,
        "now_playing": {
            "title": "Old Track", "artist": "Art", "cover_url": "https://ex.com/old.jpg",
            "progress": 0.65, "current_sec": 90.0, "duration_sec": 138.0,
            "current_str": "1:30", "duration_str": "2:18",
            "last_progress_sync_time": 0.0, "is_playing": True, "live_lyric": "",
        },
        "connected_clients": set(),
        "smoothed_landmarks": None, "landmark_speeds": [0.0] * 21, "tracker_session_id": 3910,
        "ui_anim": anim, "update_ui_anim": fake_update_anim,
        "draw_ar_grid": (
            (lambda f, items, pos, locked_idx=None, dim_applied=False, **k: grid_hover_fn(f, items, pos, locked_idx=locked_idx, dim_applied=dim_applied))
            if grid_hover_fn is not None
            else (lambda f, items, pos, locked_idx=None, dim_applied=False, **k: locked_idx if locked_idx is not None else (2 if pos is not None else -1))
        ),
        "draw_ar_carousel": lambda *a, **k: None,
        "draw_ar_card": lambda f, info, **k: card_draws.__setitem__(0, card_draws[0] + 1),
        "draw_hand_visual": lambda *a, **k: None,
        "draw_hold_ring": fake_hold_ring,
        "draw_hud": lambda *a, **k: draw_events.append("hud"),
        "draw_lyrics_overlay": lambda *a, **k: draw_events.append("lyrics"),
        "draw_perf_hud": lambda *a, **k: draw_events.append("perf_hud"),
        "draw_rec_badge": lambda *a, **k: draw_events.append("rec_badge"),
        "draw_help_overlay": lambda *a, **k: draw_events.append("help_overlay"),
        "draw_startup_hint": lambda *a, **k: draw_events.append("startup_hint"),
        "draw_toast": lambda *a, **k: draw_events.append("toast"),
        "send_command": lambda act, extra=None: commands.append((idx[0], act, extra)),
        "_test_draw_events": draw_events,
        "_test_saved_configs": saved_configs,
    }
    for fn in func_nodes:
        exec(compile(ast.Module(body=[fn], type_ignores=[]), "<test>", "exec"), ns)
    exec(compile(ast.Module(body=[while_node], type_ignores=[]), "<test>", "exec"), ns)
    return ns, states, commands, lines_drawn[0], ellipses_drawn[0], card_draws[0]


# 1. Unit test detektor pose & anti-bentrok (Open Palm, Peace, 3-Jari Pause, Pistol, Pointing)
ns_fn = {"math": math, "re": re}
for fn in func_nodes:
    exec(compile(ast.Module(body=[fn], type_ignores=[]), "<test>", "exec"), ns_fn)

assert ns_fn["is_open_palm"](make_hand("palm")) is True
assert ns_fn["is_open_palm"](make_hand("palm_thumb_closed")) is False
assert ns_fn["is_open_palm"](make_hand("peace")) is False
assert ns_fn["is_open_palm"](make_hand("three_pause")) is False
assert ns_fn["is_open_palm"](make_hand("fist")) is False

assert ns_fn["is_three_finger_pause"](make_hand("three_pause")) is True
assert ns_fn["is_three_finger_pause"](make_hand("three_thumb_out")) is False
assert ns_fn["is_three_finger_pause"](make_hand("peace")) is False
assert ns_fn["is_three_finger_pause"](make_hand("palm")) is False
assert ns_fn["is_three_finger_pause"](make_hand("fist")) is False
assert ns_fn["is_three_finger_pause"](make_pistol("right", two_finger=True)) is False

assert ns_fn["is_peace_sign"](make_hand("peace")) is True
assert ns_fn["is_peace_sign"](make_hand("wide_peace")) is True
assert ns_fn["is_peace_sign"](make_hand("three_pause")) is False
assert ns_fn["is_peace_sign"](make_hand("palm")) is False
assert ns_fn["is_peace_sign"](make_hand("fist")) is False
assert ns_fn["is_peace_sign"](make_pistol("right", two_finger=True)) is False
assert ns_fn["is_peace_sign"](make_pistol("left", two_finger=True)) is False

assert ns_fn["get_pistol_direction"](make_pistol("right", two_finger=True)) == "right"
assert ns_fn["get_pistol_direction"](make_pistol("right", two_finger=False)) == "right"
assert ns_fn["get_pistol_direction"](make_pistol("left", two_finger=True)) == "left"
assert ns_fn["get_pistol_direction"](make_pistol("left", two_finger=False)) == "left"
assert ns_fn["get_pistol_direction"](make_pistol("right", middle_up=True)) is None
assert ns_fn["get_pistol_direction"](make_hand("peace")) is None
assert ns_fn["get_pistol_direction"](make_hand("three_pause")) is None

# 1B. Unit test is_pointing_pose & get_carousel_point_target + find_matching_grid_index
assert ns_fn["is_pointing_pose"](make_point_hand(0.84, 0.43, 0.80, 0.56)) is True
assert ns_fn["is_pointing_pose"](make_point_hand(0.16, 0.43, 0.20, 0.56)) is True
assert ns_fn["is_pointing_pose"](make_point_hand(0.50, 0.35, 0.50, 0.50)) is True
assert ns_fn["is_pointing_pose"](make_hand("peace")) is False
assert ns_fn["is_pointing_pose"](make_hand("three_pause")) is False
assert ns_fn["is_pointing_pose"](make_hand("palm")) is False
assert ns_fn["is_pointing_pose"](make_hand("fist")) is False

l_rect, r_rect = ns_fn["get_carousel_side_rects"](1280, 720)
# Direct hover inside left & right side rects
assert ns_fn["get_carousel_point_target"](make_point_hand(0.16, 0.43, 0.20, 0.56), l_rect, r_rect, 1280, 720) == "left"
assert ns_fn["get_carousel_point_target"](make_point_hand(0.84, 0.43, 0.80, 0.56), l_rect, r_rect, 1280, 720) == "right"
# Tilted ray pointing from bottom of screen toward left & right
assert ns_fn["get_carousel_point_target"](make_point_hand(0.62, 0.72, 0.52, 0.82), l_rect, r_rect, 1280, 720) == "right"
assert ns_fn["get_carousel_point_target"](make_point_hand(0.38, 0.72, 0.48, 0.82), l_rect, r_rect, 1280, 720) == "left"
# Pointing straight up at center album -> None
assert ns_fn["get_carousel_point_target"](make_point_hand(0.50, 0.43, 0.50, 0.58), l_rect, r_rect, 1280, 720) is None
# Peace / 3-Finger positioned on right side -> still None
assert ns_fn["get_carousel_point_target"](make_hand("peace", palm_x=0.84, palm_y=0.50), l_rect, r_rect, 1280, 720) is None
assert ns_fn["get_carousel_point_target"](make_hand("three_pause", palm_x=0.84, palm_y=0.50), l_rect, r_rect, 1280, 720) is None

# Matching grid index via normalized cover URL (ignoring size/query params) or title
sample_grid = [
    {"index": 0, "title": "First", "artist": "A", "cover": "https://cdn.ex/img/ab_300x300.jpg?w=300"},
    {"index": 1, "title": "Second", "artist": "B", "cover": "https://cdn.ex/img/cd_300x300.jpg?w=300"},
]
assert ns_fn["find_matching_grid_index"]({"title": "Other", "cover_url": "https://cdn.ex/img/cd_600x600.jpg?w=600"}, sample_grid) == 1
assert ns_fn["find_matching_grid_index"]({"title": "first", "cover_url": ""}, sample_grid) == 0

# 2. 1 telapak terbuka atau 2 telapak bergerak cepat TIDAK boleh toggle gesture_enabled
single_palm = [(10.0 + i * 0.25, make_hand("palm", palm_x=0.5), 255) for i in range(8)]
ns, states, _, _, ellipses, _ = run_sequence(single_palm)
assert all(s[0] is True for s in states) and ellipses == 0

fast_two = [(12.0 + i * 0.25, [make_hand("palm", palm_x=0.2 + i * 0.04), make_hand("palm", palm_x=0.8)], 255) for i in range(8)]
ns, states, _, _, _, _ = run_sequence(fast_two)
assert all(s[0] is True for s in states) and ns["palm_hold_start"] is None

mixed_two = [(14.0 + i * 0.25, [make_hand("palm", palm_x=0.3), make_hand("fist", palm_x=0.7)], 255) for i in range(8)]
ns, states, _, _, _, _ = run_sequence(mixed_two)
assert all(s[0] is True for s in states)

# 3. 2 telapak terbuka diam >= 1.0s -> OFF (PERTAHANKAN view_mode, kunci was_palm_toggle), 7 off-frame tetap terkunci, 8 off-frame unlock -> ON
two_palms = [make_hand("palm", palm_x=0.3), make_hand("palm", palm_x=0.7)]
steps = []
t = 20.0
for _ in range(8):   # 0.0..1.75s -> toggle OFF di idx 4 (t=21.0s), tetap OFF sampai idx 7
    steps.append((t, two_palms, 255))
    t += 0.25
for _ in range(5):   # Saat OFF: 3-jari pause harus diabaikan
    steps.append((t, make_hand("three_pause"), 255))
    t += 0.25
for _ in range(2):   # Total 7 off-frame (< 8) -> masih terkunci
    steps.append((t, None, 255))
    t += 0.25
for _ in range(6):   # 2 telapak lagi 1.25s -> tidak boleh ON karena masih terkunci
    steps.append((t, two_palms, 255))
    t += 0.25
for _ in range(8):   # 8 off-frame -> reset was_palm_toggle = False
    steps.append((t, None, 255))
    t += 0.25
for _ in range(6):   # Tahan 2 telapak >= 1.0s -> toggle ON
    steps.append((t, two_palms, 255))
    t += 0.25

ns, states, cmds, lines, ellipses, cards = run_sequence(steps, init_grid=True)
assert states[3][0] is True, "Toggled OFF too early (at 0.75s)"
assert states[4][0] is False and states[4][1] is True and states[4][4] == "wall" and states[4][3] == "GESTURE: OFF"
assert states[7][0] is False and states[7][4] == "wall", "Re-toggled or left wall while holding 2 palms"
assert states[20][0] is False, "Unlocked after only 7 off-frames"
assert states[-1][0] is True and states[-1][3] == "GESTURE: ON" and states[-1][4] == "wall"
assert cmds == [], f"Unexpected commands while OFF: {cmds}"
assert ellipses > 0 and cards == 0

# 3B. GESTURE: OFF di mode carousel juga mempertahankan view_mode == "carousel"
car_off = [(25.0 + i * 0.25, two_palms, 255) for i in range(6)]
_, co_states, co_cmds, _, _, _ = run_sequence(car_off, init_mode="carousel")
assert co_states[4][0] is False and co_states[4][4] == "carousel" and co_states[4][1] is True
assert co_cmds == []

# 4. Pose 3 Jari Play/Pause hysteresis cepat (4 on-frame, 3 off-frame tetap lock, 4 off-frame unlock + cooldown 0.65s -> re-trigger!)
tp_steps = []
t = 30.0
for _ in range(8):   # Tahan 3-jari -> picu play_pause SEKALI di idx 3 (t=30.75s)
    tp_steps.append((t, make_hand("three_pause"), 255))
    t += 0.25
for _ in range(3):   # Hanya 3 off-frame (< 4) -> masih terkunci
    tp_steps.append((t, None, 255))
    t += 0.25
for _ in range(4):   # Angkat 3-jari lagi -> tidak boleh re-trigger karena baru 3 off-frame
    tp_steps.append((t, make_hand("three_pause"), 255))
    t += 0.25
for _ in range(4):   # 4 off-frame -> unlock was_three_pause = False (elapsed > THREE_COOLDOWN 0.65s)
    tp_steps.append((t, None, 255))
    t += 0.25
for _ in range(4):   # 4 frame 3-jari -> langsung picu play_pause ke-2 di idx 22
    tp_steps.append((t, make_hand("three_pause"), 255))
    t += 0.25

tp_ns, _, tp_cmds, _, _, _ = run_sequence(tp_steps)
assert [(i, a) for i, a, _ in tp_cmds] == [(3, "play_pause"), (22, "play_pause")], f"Unexpected 3-finger cmds: {tp_cmds}"
assert tp_ns["ui_anim"]["gesture_hint"]["three_locked"] is True

# 5. Debug skeleton hidden by default, enabled via 'd', never drawn while OFF, plus shortcut 'm' mempertahankan view_mode
off_steps = [(40.0, make_hand("palm"), ord("m")), (40.2, make_hand("three_pause"), 255), (40.4, make_hand("peace"), 255)]
ns, states, cmds, lines, _, cards = run_sequence(off_steps, init_grid=True)
assert states[0][0] is False and states[0][1] is True and states[0][4] == "wall" and lines == 0 and cmds == [] and cards == 0

dbg_steps = [(41.0, make_hand("palm"), ord("d")), (41.2, make_hand("palm"), ord("m")), (41.4, make_hand("three_pause"), 255)]
ns, states, cmds, lines, _, _ = run_sequence(dbg_steps, init_grid=False)
assert ns["show_debug_skeleton"] is True and lines == 1 and cmds == []

m_steps = [(42.0, None, ord("m")), (42.2, None, ord("m"))]
_, states, _, _, _, _ = run_sequence(m_steps)
assert states[0][0] is False and states[0][3] == "GESTURE: OFF"
assert states[1][0] is True and states[1][3] == "GESTURE: ON"

# 6. Pistol loop (right -> next, lock 5 off-frames, unlock 6 off-frames, left -> prev) + ignored in grid
p_steps = []
t = 50.0
for _ in range(10):
    p_steps.append((t, make_pistol("right", two_finger=True), 255))
    t += 0.25
for _ in range(5):
    p_steps.append((t, None, 255))
    t += 0.25
for _ in range(4):
    p_steps.append((t, make_pistol("right", two_finger=False), 255))
    t += 0.25
for _ in range(6):
    p_steps.append((t, None, 255))
    t += 0.25
for _ in range(4):
    p_steps.append((t, make_pistol("left", two_finger=False), 255))
    t += 0.25

_, states, cmds, _, _, _ = run_sequence(p_steps)
assert [(i, a) for i, a, _ in cmds] == [(2, "next"), (27, "prev")], f"Unexpected pistol cmds: {cmds}"
assert states[2][3] == "NEXT >>" and states[27][3] == "<< PREV"

g_steps = [(60.0 + i * 0.25, make_pistol("right", two_finger=True), 255) for i in range(5)]
_, _, g_cmds, _, _, _ = run_sequence(g_steps, init_grid=True)
assert g_cmds == []

# 6B. Transisi 3-Mode: player -> Peace -> wall -> Pinch -> carousel -> Peace -> player + shortcut 'g' & '[' / ']'
def make_pinch_hand(palm_x=0.5, palm_y=0.6):
    h = make_hand("fist", palm_x=palm_x, palm_y=palm_y)
    h[8] = pt(palm_x, palm_y - 0.15)
    h[4] = pt(palm_x + 0.01, palm_y - 0.15)
    return h

flow_steps = []
t = 80.0
for _ in range(4):   # Wide Peace 4 frames -> masuk wall (idx 3)
    flow_steps.append((t, make_hand("wide_peace"), 255))
    t += 0.1
for _ in range(10):  # Release peace 10 frames (hysteresis baru >= 10) + lewati COOLDOWN 1.1s
    flow_steps.append((t, make_hand("palm"), 255))
    t += 0.2
flow_steps.append((t, make_pinch_hand(), 255))  # Pinch di wall -> masuk carousel index 2 (idx 14) + grace 0.9s + lock
t += 0.2
for _ in range(4):   # Peace 4 frames -> kembali ke player (idx 18)
    flow_steps.append((t, make_hand("peace"), 255))
    t += 0.2

f_ns, f_states, f_cmds, _, _, _ = run_sequence(flow_steps, init_mode="player")
assert f_states[3][4] == "wall" and f_states[3][1] is True
assert f_states[14][4] == "carousel" and f_states[14][5] == 2 and f_states[14][1] is True
assert f_states[18][4] == "player" and f_states[18][1] is False
assert [a for _, a, _ in f_cmds] == ["request_grid", "play_grid_item"], f"Flow cmds: {f_cmds}"
assert f_cmds[1][2]["index"] == 2 and f_cmds[1][2]["title"] == "Track 2" and f_cmds[1][2]["id"]

# Verifikasi hysteresis Peace: 9 off-frame belum membuka lock, 10 off-frame membuka lock
ph_steps = []
t = 85.0
for _ in range(4):   # Masuk wall di idx 3
    ph_steps.append((t, make_hand("peace"), 255))
    t += 0.2
for _ in range(9):   # Hanya 9 off-frame (< 10) -> was_peace masih True
    ph_steps.append((t, None, 255))
    t += 0.2
for _ in range(4):   # Peace lagi -> tidak boleh keluar wall
    ph_steps.append((t, make_hand("peace"), 255))
    t += 0.2
for _ in range(10):  # 10 off-frame -> unlock
    ph_steps.append((t, None, 255))
    t += 0.2
for _ in range(4):   # Peace -> kembali ke player
    ph_steps.append((t, make_hand("peace"), 255))
    t += 0.2
_, ph_states, _, _, _, _ = run_sequence(ph_steps, init_mode="player")
assert ph_states[3][4] == "wall"
assert ph_states[16][4] == "wall", "Peace unlocked too early (< 10 off-frames)"
assert ph_states[-1][4] == "player", "Peace did not unlock after 10 off-frames"

# Verifikasi grace period 0.9s + sembunyikan LOCKED saat masuk Carousel dari Wall (telunjuk sisa pinch tidak langsung trigger NEXT)
gr_steps = []
t = 88.0
gr_steps.append((t, make_pinch_hand(), 255))  # Pinch di wall -> masuk carousel idx 2, grace until 88.9 + entry_point_lock=True
t += 0.2
pt_right_gr = make_point_hand(0.84, 0.43, 0.80, 0.56)
for _ in range(10):  # Tunjuk kanan terus 2.0s (selama grace & setelah grace tanpa lepas jari) -> TIDAK boleh skip & TIDAK tampil LOCKED!
    gr_steps.append((t, pt_right_gr, 255))
    t += 0.2
# Cek state tepat selama entry_point_lock aktif (belum pernah lepas jari)
gr_mid_ns, gr_mid_states, gr_mid_cmds, _, _, _ = run_sequence(gr_steps, init_mode="wall")
assert gr_mid_states[-1][4] == "carousel" and gr_mid_states[-1][5] == 2
assert gr_mid_ns["entry_point_lock"] is True
assert gr_mid_ns["ui_anim"]["point_target"] is None, "Side highlight must stay hidden during entry grace/lock"
assert gr_mid_ns["ui_anim"]["gesture_hint"]["point_locked"] is False, "LOCKED badge must NOT appear during entry grace/lock"
assert gr_mid_ns["ui_anim"]["gesture_hint"]["mode"] != "carousel_point"

for _ in range(6):   # Lepas jari 6 frame -> unlock entry_point_lock & was_point_triggered
    gr_steps.append((t, None, 255))
    t += 0.2
for _ in range(6):   # Tunjuk kanan 1.0s setelah unlock -> barulah pindah ke idx 3
    gr_steps.append((t, pt_right_gr, 255))
    t += 0.2
gr_ns, gr_states, gr_cmds, _, _, _ = run_sequence(gr_steps, init_mode="wall")
assert gr_states[10][4] == "carousel" and gr_states[10][5] == 2, "Carousel triggered during/after grace without releasing finger!"
assert gr_states[-1][5] == 3, "Carousel did not advance after releasing finger and pointing 1.0s"
assert len([c for c in gr_cmds if c[1] == "play_grid_item"]) == 2
# Setelah trigger tunjuk 1 detik yang disengaja, LOCKED baru boleh muncul
assert gr_ns["entry_point_lock"] is False and gr_ns["ui_anim"]["gesture_hint"]["point_locked"] is True

# 6D. Pinch Drift Lock di Magnetic Wall: hover kartu 1 -> jari merapat (< 0.085) kunci kartu 1 -> geser ke kartu 4 lalu cubit (< 0.045) -> tetap pilih kartu 1!
def make_wall_hand(idx_x, idx_y, pinch_gap):
    h = make_hand("fist", palm_x=idx_x, palm_y=min(0.88, idx_y + 0.16))
    h[8] = pt(idx_x, idx_y)
    h[4] = pt(idx_x + pinch_gap, idx_y)
    return h

def spatial_hover_mock(f, items, pos, locked_idx=None, dim_applied=False):
    if locked_idx is not None:
        return locked_idx
    if pos is None:
        return -1
    # Sisi kiri layar = kartu 1 ("Stardust"), sisi kanan = kartu 4 ("Hong Kong")
    return 1 if pos[0] < 640 else 4

drift_steps = [
    (95.0, make_wall_hand(0.25, 0.45, 0.14), 255),  # Hover kartu 1 (pinch_dist=0.14 > 0.105)
    (95.1, make_wall_hand(0.30, 0.45, 0.07), 255),  # Jari mulai merapat (< 0.085) -> kunci locked_wall_idx=1!
    (95.2, make_wall_hand(0.80, 0.45, 0.06), 255),  # Jari bergeser ke sisi kanan (kartu 4), tapi tetap terkunci di 1
    (95.3, make_wall_hand(0.82, 0.45, 0.02), 255),  # Cubit penuh (< 0.045) -> WAJIB pilih kartu 1, BUKAN 4!
]
d_ns, d_states, d_cmds, _, _, _ = run_sequence(drift_steps, init_mode="wall", grid_hover_fn=spatial_hover_mock)
assert d_states[-1][4] == "carousel" and d_states[-1][5] == 1, f"Pinch drifted to wrong card: idx={d_states[-1][5]}"
assert d_cmds[0][2]["index"] == 1

# Uji pelepasan Pinch Drift Lock saat jari melebar lagi (> 0.105) -> hover bebas kembali ke kartu 4
release_steps = [
    (96.0, make_wall_hand(0.25, 0.45, 0.14), 255),  # Hover kartu 1
    (96.1, make_wall_hand(0.28, 0.45, 0.07), 255),  # Kunci di kartu 1
    (96.2, make_wall_hand(0.82, 0.45, 0.13), 255),  # Buka jari (> 0.105) -> lepas lock
    (96.3, make_wall_hand(0.82, 0.45, 0.13), 255),  # Kursor EMA melewati tengah layar -> hover kartu 4
]
rel_ns, _, _, _, _, _ = run_sequence(release_steps, init_mode="wall", grid_hover_fn=spatial_hover_mock)
assert rel_ns["locked_wall_idx"] is None and rel_ns["last_wall_hovered_idx"] == 4

# Siklus tombol 'g' (player -> wall -> carousel -> player) + '[' dan ']'
key_steps = [(90.0, None, ord("g")), (90.2, None, ord("g")), (90.4, None, ord("]")), (90.6, None, ord("[")), (90.8, None, ord("g"))]
_, k_states, k_cmds, _, _, _ = run_sequence(key_steps, init_mode="player")
assert [s[4] for s in k_states] == ["wall", "carousel", "carousel", "carousel", "player"]
assert k_states[2][5] == 1 and k_states[3][5] == 0

# 6C. Carousel Tunjuk Album Samping 1.0s + State Lock + Reset Progres + 3-Jari Play/Pause di Carousel
pt_right = make_point_hand(0.84, 0.43, 0.80, 0.56)
pt_left = make_point_hand(0.16, 0.43, 0.20, 0.56)
pt_steps = []
t = 100.0
# Tunjuk kanan selama 1.5s (0.0, 0.25, 0.50, 0.75 -> belum picu; 1.00 -> picu SEKALI; 1.25, 1.50 -> tetap terkunci)
for _ in range(7):
    pt_steps.append((t, pt_right, 255))
    t += 0.25
# 5 off-frame (< 6) -> masih terkunci
for _ in range(5):
    pt_steps.append((t, None, 255))
    t += 0.25
# Tunjuk kanan lagi 1.25s -> tidak boleh re-trigger karena masih terkunci
for _ in range(6):
    pt_steps.append((t, pt_right, 255))
    t += 0.25
# 6 off-frame -> unlock was_point_triggered = False
for _ in range(6):
    pt_steps.append((t, None, 255))
    t += 0.25
# Tunjuk kiri selama 1.0s (5 frame: 0.0..1.0s) -> mundur ke index 0
for _ in range(5):
    pt_steps.append((t, pt_left, 255))
    t += 0.25
# 3-jari Play/Pause tetap bekerja di mode carousel setelah cooldown 1.1s
t += 1.25
for _ in range(4):
    pt_steps.append((t, make_hand("three_pause"), 255))
    t += 0.25

pt_ns, pt_states, pt_cmds, _, _, _ = run_sequence(pt_steps, init_mode="carousel")
assert pt_states[3][5] == 0, "Triggered right point too early (at 0.75s)"
assert pt_states[4][5] == 1 and pt_states[4][3] == "NEXT >>", "Did not trigger right point at 1.0s"
assert pt_states[6][5] == 1, "Re-triggered while still holding right point"
assert pt_states[17][5] == 1, "Unlocked after only 5 off-frames (< 6)"
assert pt_states[28][5] == 0 and pt_states[28][3] == "<< PREV", "Left point after unlock did not decrement"
assert [(a, ex["index"] if ex else None) for _, a, ex in pt_cmds] == [
    ("play_grid_item", 1),
    ("play_grid_item", 0),
    ("play_pause", None),
], f"Unexpected carousel point cmds: {pt_cmds}"
assert pt_cmds[0][2]["id"] and pt_cmds[0][2]["cover"] and pt_cmds[0][2]["title"] == "Track 1"
# Pastikan begin_track_switch me-reset progres dan string durasi agar tidak nyangkut waktu lagu lama
assert pt_ns["now_playing"]["progress"] == 0.0
assert pt_ns["now_playing"]["current_sec"] == 0.0
assert pt_ns["now_playing"]["duration_sec"] == 0.0
assert pt_ns["now_playing"]["current_str"] == "0:00"
assert pt_ns["now_playing"]["duration_str"] == "--:--"
assert pt_ns["ui_anim"]["display_progress"] == 0.0
assert pt_ns["ui_anim"]["display_current_sec"] == 0.0
assert pt_ns["carousel_manual_lock_until"] > 100.0

# Pastikan gerakan ayun telapak terbuka di Carousel TIDAK lagi memicu skip
no_swipe_steps = [(130.0 + i * 0.08, make_hand("palm", palm_x=0.75 - i * 0.12), 255) for i in range(4)]
_, nsw_states, nsw_cmds, _, _, _ = run_sequence(no_swipe_steps, init_mode="carousel")
assert nsw_cmds == [] and all(s[5] == 0 for s in nsw_states), f"Open-palm swipe unexpectedly fired: {nsw_cmds}"

# 7. Fullscreen 'f', Perf HUD 'p', Audio-Reactive 'a', Record 'r' (urutan clean frame) + Tracker + UI Namespace
fs_ns, _, _, _, _, _ = run_sequence([(70.0, None, ord("f")), (70.02, None, ord("p"))])
assert fs_ns["is_fullscreen"] is True and fs_ns["show_perf_hud"] is True

ar_ns, _, _, _, _, _ = run_sequence([(70.5, None, ord("a")), (70.55, None, ord("a"))])
assert ar_ns["audio_reactive_enabled"] is True and ar_ns["status_text"] == "AUDIO REACTIVE: ON"
ar_off_ns, _, _, _, _, _ = run_sequence([(70.5, None, ord("a"))])
assert ar_off_ns["audio_reactive_enabled"] is False and ar_off_ns["status_text"] == "AUDIO REACTIVE: OFF"

rec_ns, _, _, _, _, _ = run_sequence([
    (71.0, None, ord("p")),
    (71.02, None, ord("r")),
    (71.04, None, 255),
    (71.06, None, ord("r")),
])
rec_obj = rec_ns["recorder"]
assert len(rec_obj.started_args) == 1
assert rec_obj.started_args[0][1:] == (1280, 720, 60.0)
assert rec_obj.submitted >= 1 and rec_obj.stopped_count == 1
assert rec_ns["status_text"].startswith("SAVED (VIDEO ONLY): soundcloud_ar_")
ev = rec_ns["_test_draw_events"]
sub_i = ev.index("submit")
assert sub_i < ev.index("perf_hud", sub_i) and sub_i < ev.index("rec_badge", sub_i), f"Bad showcase order: {ev}"

# Shortcut 'c' kamera switch: multi-kamera sukses, 1-kamera fallback aman, dan ditolak saat sedang merekam
cam_sw_ns, _, _, _, _, _ = run_sequence([(71.5, None, ord("c"))], switch_cam_result=(True, 1, (1920, 1080), "MSMF"))
assert cam_sw_ns["cam"].switch_calls == 1 and cam_sw_ns["status_text"] == "CAMERA: #1 (1920x1080)"
cam_one_ns, _, _, _, _, _ = run_sequence([(71.5, None, ord("c"))], switch_cam_result=(False, 0, None, "MSMF"))
assert cam_one_ns["status_text"] == "ONLY 1 CAMERA FOUND"
cam_rec_ns, _, _, _, _, _ = run_sequence([(71.5, None, ord("r")), (71.6, None, ord("c")), (71.7, None, ord("r"))])
assert cam_rec_ns["cam"].switch_calls == 0

# Shortcut 't' Theme Preset cycle: MONOCHROME -> DYNAMIC ALBUM -> MINIMAL -> MONOCHROME (MINIMAL bersihkan trail & particles)
t1_ns, _, _, _, _, _ = run_sequence([(71.8, None, ord("t"))])
assert t1_ns["current_theme"] == "DYNAMIC ALBUM" and t1_ns["status_text"] == "THEME: DYNAMIC ALBUM"
t2_ns, _, _, _, _, _ = run_sequence([(71.8, None, ord("t")), (71.82, None, ord("t"))])
assert t2_ns["current_theme"] == "MINIMAL" and t2_ns["status_text"] == "THEME: MINIMAL"
assert len(t2_ns["hand_trail"]) == 0 and len(t2_ns["beat_particles"]) == 0
t3_ns, _, _, _, _, _ = run_sequence([(71.8, None, ord("t")), (71.82, None, ord("t")), (71.84, None, ord("t"))])
assert t3_ns["current_theme"] == "MONOCHROME" and t3_ns["status_text"] == "THEME: MONOCHROME"

# Shortcut 'h' Help Overlay & 'l' Synced Lyrics (tidak boleh skip carousel) + config auto-save
hl_ns, hl_states, hl_cmds, _, _, _ = run_sequence(
    [
        (71.90, None, ord("h")),
        (71.92, None, ord("r")),
        (71.94, None, ord("l")),
        (71.96, None, ord("r")),
        (71.98, None, ord("h")),
        (72.00, None, ord("l")),
    ],
    init_mode="carousel",
)
assert hl_ns["show_help_overlay"] is False
assert hl_ns["lyrics_enabled"] is True
assert hl_cmds == [], f"Shortcut 'l' must NOT skip tracks in carousel: {hl_cmds}"
assert all(s[5] == 0 for s in hl_states), "Shortcut 'l' unexpectedly changed carousel_index"
ev_hl = hl_ns["_test_draw_events"]
sub_hl = ev_hl.index("submit")
assert sub_hl < ev_hl.index("help_overlay", sub_hl), f"Help overlay must render AFTER recorder.submit(): {ev_hl}"
assert len(hl_ns["_test_saved_configs"]) >= 2, "Toggling 'l' did not trigger save_user_config"
assert hl_ns["_test_saved_configs"][0]["lyrics_enabled"] is False
assert hl_ns["_test_saved_configs"][1]["lyrics_enabled"] is True

trk_steps = [
    (72.0, make_hand("palm", palm_x=0.4), 255),
    (72.1, make_hand("palm", palm_x=0.5), 255),
    (72.2, None, 255),
    (72.3, make_hand("palm", palm_x=0.5), 255),
]
trk_ns, _, _, _, _, _ = run_sequence(trk_steps)
assert trk_ns["smoothed_landmarks"] is not None and trk_ns["tracker_session_id"] == 3936
assert run_sequence(trk_steps[:2])[0]["landmark_speeds"][9] > 0.0
assert run_sequence(trk_steps[:3])[0]["smoothed_landmarks"] is None

# Uji smooth_hand_landmarks berbasis dt (dt besar melangkah lebih jauh dari dt kecil, None reset)
h_start = make_hand("palm", palm_x=0.3)
h_dest = make_hand("palm", palm_x=0.6)
pts0, spd0, sid0 = ns_fn["smooth_hand_landmarks"](h_start, 1920, 1080, 0.016, None, [0.0] * 21, 3910)
pts_16, _, _ = ns_fn["smooth_hand_landmarks"](h_dest, 1920, 1080, 0.016, pts0, spd0, sid0)
pts_50, _, _ = ns_fn["smooth_hand_landmarks"](h_dest, 1920, 1080, 0.050, pts0, spd0, sid0)
assert pts_50[9][0] > pts_16[9][0] > pts0[9][0] and sid0 == 3923
pts_rst, spd_rst, _ = ns_fn["smooth_hand_landmarks"](None, 1920, 1080, 0.016, pts0, spd0, sid0)
assert pts_rst is None and all(s == 0.0 for s in spd_rst)

ui_ns = {
    "cv2": cv2, "np": np, "math": math, "os": os, "re": re, "time": time,
    "threading": threading, "queue": queue, "datetime": datetime, "json": json,
    "argparse": argparse, "shutil": shutil, "subprocess": subprocess, "wave": wave,
    "sys": sys, "random": random, "deque": deque,
    "urllib": types.SimpleNamespace(request=urllib.request, parse=urllib.parse),
    "mp": types.SimpleNamespace(Image=lambda **k: k["data"], ImageFormat=types.SimpleNamespace(SRGB=0)),
}
for node in tree.body:
    if isinstance(node, ast.Try) and any(isinstance(b, ast.While) for b in node.body):
        continue
    if isinstance(node, (ast.Try, ast.Assign, ast.FunctionDef, ast.ClassDef)):
        if isinstance(node, ast.Assign):
            targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
            if any(t in ("cli_args", "ws_loop", "detector", "cap", "cam", "tracker", "audio_analyzer", "lyrics_manager", "recorder", "base_options", "options") for t in targets):
                continue
        if isinstance(node, ast.FunctionDef) and node.name in ("ws_handler", "start_ws_server", "send_command", "download_image"):
            continue
        exec(compile(ast.Module(body=[node], type_ignores=[]), "<ui_test>", "exec"), ui_ns)

assert ui_ns["WINDOW_NAME"] == "AR Music Gesture Player"
assert ui_ns["parse_args"]([]).cam == 0
assert ui_ns["parse_args"](["--cam", "2"]).cam == 2

# Uji get_app_dir & get_resource_path di mode script biasa & simulasi PyInstaller frozen
assert os.path.isdir(ui_ns["get_app_dir"]())
assert ui_ns["get_resource_path"]("hand_landmarker.task").endswith("hand_landmarker.task")
_orig_sys_mod = ui_ns["sys"]
try:
    ui_ns["sys"] = types.SimpleNamespace(
        frozen=True,
        _MEIPASS=r"C:\mock_meipass",
        executable=r"C:\mock_dist\ARMusicGesturePlayer.exe",
    )
    assert ui_ns["get_app_dir"]() == r"C:\mock_dist"
    assert ui_ns["get_resource_path"]("hand_landmarker.task") == os.path.join(r"C:\mock_meipass", "hand_landmarker.task")
finally:
    ui_ns["sys"] = _orig_sys_mod

# Uji extract_accent_color: sampul berwarna vs sampul monokrom fallback putih lembut
warm_img = np.full((64, 64, 3), (30, 60, 220), dtype=np.uint8)
acc_warm = ui_ns["extract_accent_color"](warm_img)
assert acc_warm[2] > acc_warm[0] + 40, f"Expected warm red accent, got BGR={acc_warm}"
blue_img = np.full((64, 64, 3), (220, 90, 25), dtype=np.uint8)
acc_blue = ui_ns["extract_accent_color"](blue_img)
assert acc_blue[0] > acc_blue[2] + 40, f"Expected cool blue accent, got BGR={acc_blue}"
gray_img = np.full((64, 64, 3), 120, dtype=np.uint8)
dark_img = np.full((64, 64, 3), 20, dtype=np.uint8)
assert ui_ns["extract_accent_color"](gray_img) == (235, 235, 235)
assert ui_ns["extract_accent_color"](dark_img) == (235, 235, 235)

# Uji worker thread AsyncHandTracker + shutdown bersih tanpa thread menggantung
class FakeDetAsync:
    def detect_for_video(self, img, ts):
        return types.SimpleNamespace(hand_landmarks=[make_hand("palm", palm_x=0.55)])

async_trk = ui_ns["AsyncHandTracker"](FakeDetAsync(), det_h=270).start()
fake_cam_720 = np.full((720, 1280, 3), 80, dtype=np.uint8)
async_trk.submit(fake_cam_720, 1, 1920, 1080)
async_trk.submit(fake_cam_720, 2, 1920, 1080)
deadline = time.perf_counter() + 1.0
det_hands, det_seq_v, det_mp_ms = async_trk.get_latest()
while det_seq_v < 1 and time.perf_counter() < deadline:
    time.sleep(0.005)
    det_hands, det_seq_v, det_mp_ms = async_trk.get_latest()
async_trk.stop()
assert det_seq_v >= 1 and len(det_hands) == 1 and det_mp_ms >= 0.0
assert not async_trk._thread.is_alive(), "AsyncHandTracker thread did not stop cleanly"

# Uji _open_working_camera: tolak kandidat black-frame (zeros), lepas handle, jatuh ke kandidat valid; plus fallback ruang gelap & ThreadedCamera init frame
_orig_cv2_probe = ui_ns["cv2"]
_orig_os_probe = ui_ns["os"]
try:
    black_720 = np.zeros((720, 1280, 3), dtype=np.uint8)
    bright_720 = np.full((720, 1280, 3), 90, dtype=np.uint8)
    bright_720[:, :640] = 30  # Asimetris untuk verifikasi flip awal

    class ProbeCapMock:
        def __init__(self, frame_to_return, idx_seq, release_log):
            self._frame = frame_to_return
            self._idx = idx_seq
            self._release_log = release_log
            self._props = {3: 1280, 4: 720, 5: 30, 6: cv2.VideoWriter_fourcc(*"MJPG")}
        def isOpened(self): return True
        def set(self, k, v):
            self._props[k] = v
            return True
        def get(self, k): return self._props.get(k, 0)
        def read(self): return (True, self._frame)
        def release(self): self._release_log.append(self._idx)

    probe_calls = []
    release_log = []
    def fake_vc_factory(src, backend=None):
        call_i = len(probe_calls)
        probe_calls.append((src, backend))
        # Kandidat 0 (MSMF+MJPG) mengembalikan frame hitam mati; Kandidat 1 (MSMF 720p30) normal
        return ProbeCapMock(black_720 if call_i == 0 else bright_720, call_i, release_log)

    fake_cv2_probe = types.SimpleNamespace(
        CAP_MSMF=1400, CAP_DSHOW=700,
        CAP_PROP_FOURCC=6, CAP_PROP_FRAME_WIDTH=3, CAP_PROP_FRAME_HEIGHT=4,
        CAP_PROP_FPS=5, CAP_PROP_BUFFERSIZE=38,
        VideoWriter_fourcc=cv2.VideoWriter_fourcc,
        VideoCapture=fake_vc_factory,
        flip=cv2.flip,
    )
    ui_ns["cv2"] = fake_cv2_probe
    ui_ns["os"] = types.SimpleNamespace(name="nt")

    p_cap, p_frame, p_label = ui_ns["_open_working_camera"](0, probe_frames=3, probe_timeout=0.5)
    assert p_cap is not None and p_label == "MSMF 720p30", f"Expected MSMF 720p30 fallback, got {p_label}"
    assert float(p_frame.mean()) > 1.5
    assert 0 in release_log, "Black-frame candidate handle was not released!"

    # Uji ThreadedCamera langsung mengisi frame awal (frame_id == 1) sebelum start()
    probe_calls.clear()
    release_log.clear()
    tcam = ui_ns["ThreadedCamera"](0)
    init_f, init_fid, _ = tcam.get_latest()
    assert init_f is not None and init_fid == 1 and int(init_f[0, 100, 0]) == 90, "Initial flipped probe frame missing!"
    assert tcam._backend_label == "MSMF 720p30"
    tcam.stop()

    # Uji fallback ruang gelap: semua kandidat return ret=True & zeros -> tetap terima kandidat pertama setelah probe selesai
    dark_releases = []
    dark_calls = []
    def fake_vc_dark(src, backend=None):
        ci = len(dark_calls)
        dark_calls.append(backend)
        return ProbeCapMock(black_720, ci, dark_releases)
    fake_cv2_probe.VideoCapture = fake_vc_dark
    d_cap, d_frame, d_label = ui_ns["_open_working_camera"](0, probe_frames=2, probe_timeout=0.2)
    assert d_cap is not None and d_frame is not None and d_label == "MSMF+MJPG 720p60"
    assert len(dark_calls) == 6 and len(dark_releases) == 5
finally:
    ui_ns["cv2"] = _orig_cv2_probe
    ui_ns["os"] = _orig_os_probe

# Uji prepare_canvas_frame + draw_perf_hud di 1080p
c1 = ui_ns["prepare_canvas_frame"](fake_cam_720, 101, 1920, 1080, dim_alpha=0.72)
c2 = ui_ns["prepare_canvas_frame"](fake_cam_720, 101, 1920, 1080, dim_alpha=0.72)
assert c1.shape == (1080, 1920, 3) and int(np.mean(c1)) < 65
ui_ns["draw_perf_hud"](c2, 60.0, 30.0, 11.0)

# Verifikasi tidak ada fungsi cutout album dan tidak ada piksel warna sampul merah di wireframe tangan
assert "_crop_cover_to_box" not in ui_ns
red_cover = np.zeros((200, 200, 3), dtype=np.uint8)
red_cover[:, :] = (0, 0, 255)  # Merah terang (BGR)
ui_ns["cover_cache"]["https://example.com/red.jpg"] = red_cover
info = {
    "title": "Midnight City (Remastered)",
    "artist": "M83",
    "cover_url": "https://example.com/red.jpg",
    "cover_img": cv2.resize(red_cover, (144, 144)),
    "is_playing": True,
    "progress": 0.62,
    "current_str": "2:30",
    "duration_str": "4:03",
}
ui_ns["now_playing"].update(info)

# Native 720p vs 1080p scaling & separate cache keys
raw_cam = np.full((480, 640, 3), 80, dtype=np.uint8)
f720 = ui_ns["fit_frame_16_9"](raw_cam, 1280, 720)
f1080 = ui_ns["fit_frame_16_9"](raw_cam, 1920, 1080)
assert f720.shape == (720, 1280, 3) and f1080.shape == (1080, 1920, 3)

ui_ns["update_ui_anim"](100.0, False, info, False)
ui_ns["draw_ar_card"](f720, info)
cache_keys_720 = set(ui_ns["rounded_cover_cache"].keys())
font_keys_720 = set(ui_ns["_font_cache"].keys())

ui_ns["draw_ar_card"](f1080, info)
cache_keys_1080 = set(ui_ns["rounded_cover_cache"].keys()) - cache_keys_720
font_keys_1080 = set(ui_ns["_font_cache"].keys()) - font_keys_720
assert len(cache_keys_1080) >= 1, "1080p cover should cache native 108px size separately from 720p"
assert len(font_keys_1080) >= 1, "1080p fonts should cache native scaled sizes separately from 720p"

# Uji wireframe tangan di 1080p: tanpa piksel sampul merah, plus semua mode highlight aktif
demo_pts_1080 = [
    (960.0, 760.0), (865.0, 700.0), (795.0, 620.0), (745.0, 540.0), (705.0, 460.0),
    (880.0, 520.0), (860.0, 420.0), (850.0, 345.0), (844.0, 280.0),
    (958.0, 498.0), (955.0, 382.0), (955.0, 305.0), (958.0, 240.0),
    (1030.0, 520.0), (1045.0, 415.0), (1055.0, 345.0), (1062.0, 285.0),
    (1095.0, 568.0), (1126.0, 488.0), (1146.0, 430.0), (1165.0, 380.0),
]
ui_ns["smoothed_landmarks"] = demo_pts_1080
ui_ns["landmark_speeds"] = [6.0] * 21

clean_gray = np.full((1080, 1920, 3), 80, dtype=np.uint8)
ui_ns["ui_anim"]["gesture_hint"] = {"mode": "three_pause", "pinch_dist": 0.2, "pistol_dir": None, "two_finger_pistol": False, "is_playing": True}
ui_ns["draw_hand_visual"](clean_gray, (844, 280), (958, 498), False, False, 101.0)
# Pastikan tidak ada warna merah sampul (channel R - B harus mendekati 0 untuk wireframe putih/abu-abu)
max_rb_diff = int(np.max(np.abs(clean_gray[:, :, 2].astype(np.int16) - clean_gray[:, :, 0].astype(np.int16))))
assert max_rb_diff <= 2, f"Album cutout leaked colored pixels into hand wireframe (diff={max_rb_diff})"

# Uji kurva magnetic magnification & layout 35 kartu
assert abs(ui_ns["compute_magnetic_weight"](0.0, 300.0) - 1.0) < 1e-6
w_near = ui_ns["compute_magnetic_weight"](90.0, 300.0)
w_mid = ui_ns["compute_magnetic_weight"](180.0, 300.0)
assert 1.0 > w_near > w_mid > 0.0
assert ui_ns["compute_magnetic_weight"](300.0, 300.0) == 0.0
assert ui_ns["_grid_layout_dims"](35) == (7, 5)
assert ui_ns["_grid_layout_dims"](24) == (6, 4)

# Uji anti-snap-back, freeze snapshot grid_items, atomic metadata, smooth local clock, & clamp kartu tepi Wall
ui_ns["view_mode"] = "player"
ui_ns["grid_request_pending"] = False
ok_g1 = ui_ns["apply_grid_items_payload"]([
    {"index": 0, "id": "id0", "title": "Song A", "artist": "Art A", "cover": "https://example.com/a.jpg"},
    {"index": 1, "id": "id1", "title": "Song B", "artist": "Art B", "cover": "https://example.com/b.jpg"},
])
assert ok_g1 is True and len(ui_ns["grid_items"]) == 2

# Saat di Carousel/Wall tanpa request_grid, push pasif grid_items WAJIB dibekukan
ui_ns["view_mode"] = "carousel"
ok_g2 = ui_ns["apply_grid_items_payload"]([{"index": 0, "id": "reordered", "title": "Song B", "artist": "Art B", "cover": "https://example.com/b.jpg"}])
assert ok_g2 is False and ui_ns["grid_items"][0]["title"] == "Song A"

# Anti-snap-back manual lock 3.5s: tolak payload lagu lama, langsung buka lock begitu lagu baru tiba
ui_ns["apply_now_playing_payload"]({
    "title": "Song A", "artist": "Art A", "cover": "https://example.com/a.jpg",
    "isPlaying": True, "progress": 0.5, "currentSec": 90.0, "durationSec": 180.0,
    "currentStr": "1:30", "durationStr": "3:00",
}, now_ts=500.0)
seq_before = ui_ns["now_playing_seq"]
ui_ns["begin_track_switch"](501.0)
assert ui_ns["carousel_manual_lock_until"] == 504.5
stale_ok, _ = ui_ns["apply_now_playing_payload"]({
    "title": "Song A", "artist": "Art A", "cover": "https://example.com/a.jpg",
    "isPlaying": True, "progress": 0.51, "currentSec": 92.0, "durationSec": 180.0,
    "currentStr": "1:32", "durationStr": "3:00",
}, now_ts=502.0)
assert stale_ok is False and ui_ns["now_playing_seq"] == seq_before and ui_ns["now_playing"]["current_str"] == "0:00"
# Atomic check: kartu Song B tidak cocok dengan now_playing (Song A) -> tidak campur metadata
assert ui_ns["item_matches_now_playing"](ui_ns["grid_items"][1], ui_ns["now_playing"]) is False

fresh_ok, _ = ui_ns["apply_now_playing_payload"]({
    "title": "Song B", "artist": "Art B", "cover": "https://example.com/b.jpg",
    "platform": "SOUNDCLOUD",
    "isPlaying": True, "progress": 0.01, "currentSec": 2.0, "durationSec": 200.0,
    "currentStr": "0:02", "durationStr": "3:20",
}, now_ts=502.5)
assert fresh_ok is True and ui_ns["carousel_manual_lock_until"] == 0.0 and ui_ns["now_playing_seq"] == seq_before + 1
assert ui_ns["now_playing"]["platform"] == "SOUNDCLOUD"
assert ui_ns["item_matches_now_playing"](ui_ns["grid_items"][1], ui_ns["now_playing"]) is True

# Normalisasi thumbnail SoundCloud (-t50x50, -t200x200, -large, -badge, -t500x500) -> key identik
sc_variants = [
    "https://i1.sndcdn.com/artworks-abc123-t50x50.jpg",
    "https://i1.sndcdn.com/artworks-abc123-t120x120.jpg",
    "https://i1.sndcdn.com/artworks-abc123-t200x200.jpg",
    "https://i1.sndcdn.com/artworks-abc123-large.jpg?t=1",
    "https://i1.sndcdn.com/artworks-abc123-badge.jpg",
    "https://i1.sndcdn.com/artworks-abc123-t500x500.jpg",
]
sc_keys = {ui_ns["_norm_cover_key"](u) for u in sc_variants}
assert len(sc_keys) == 1, f"SoundCloud cover keys diverged: {sc_keys}"

# Smooth local clock interpolation: saat is_playing=True detik maju kontinu tanpa tick WS baru, berhenti saat pause
ui_ns["ui_anim"]["last_time"] = 600.0
ui_ns["now_playing"].update({
    "title": "Clock Song", "artist": "Art", "cover_url": "https://example.com/c.jpg",
    "is_playing": True, "current_sec": 45.0, "duration_sec": 180.0,
    "progress": 0.25, "current_str": "0:45", "duration_str": "3:00", "last_progress_sync_time": 600.0,
})
for step_i in range(1, 31):  # 30 * 0.05s = 1.5s tanpa tick WS baru
    ui_ns["update_ui_anim"](600.0 + step_i * 0.05, False, ui_ns["now_playing"], False, mode="carousel", carousel_target=1, carousel_count=2)
assert 46.3 <= ui_ns["ui_anim"]["display_current_sec"] <= 46.7, f"Clock froze: {ui_ns['ui_anim']['display_current_sec']}"
ui_ns["now_playing"]["is_playing"] = False
ui_ns["update_ui_anim"](602.0, False, ui_ns["now_playing"], False, mode="carousel", carousel_target=1, carousel_count=2)
assert ui_ns["ui_anim"]["display_current_sec"] == 45.0

# Clamp kartu tepi Wall di 1080p (ui_scale=1.5 -> safe_top=84, safe_side=27, safe_bottom=27)
for cx_in, cy_in in ((10, 10), (1910, 10), (10, 1070), (1910, 1070)):
    cdx, cdy = ui_ns["clamp_wall_card_rect"](cx_in, cy_in, 240, 1920, 1080, 1.5)
    assert cdx >= 27 and cdx + 240 <= 1920 - 27, f"X not clamped: {cdx}"
    assert cdy >= 84 and cdy + 240 <= 1080 - 27, f"Y not clamped (HUD overlap): {cdy}"

# Uji font fallback CJK / Non-Latin (Mandarin / Jepang / Korea) menggunakan _cjk_font_cache tanpa kotak error
assert ui_ns["_needs_cjk_font"]("Hong Kong (feat. 落日飛車)") is True
assert ui_ns["_needs_cjk_font"]("東京フラッシュ") is True
assert ui_ns["_needs_cjk_font"]("Midnight City") is False
cjk_frame = np.zeros((200, 600, 3), dtype=np.uint8)
cjk_w, cjk_h = ui_ns["draw_text"](cjk_frame, "Hong Kong (feat. 落日飛車) · 東京 · 사랑", 20, 40, size=24, color=(255, 255, 255), semibold=True, italic=True)
assert cjk_w > 60 and cjk_h > 10 and int(np.max(cjk_frame)) > 200
assert len(ui_ns["_cjk_font_cache"]) >= 1, "CJK font cache should be populated for CJK strings"

# Uji render Carousel saat NOT SYNCED & is_playing=False: ikon || tetap tampil di tengah sampul (bukan saat is_playing=True)
ui_ns["carousel_manual_lock_until"] = 500.0
ui_ns["ui_anim"]["carousel_anim"] = 1.0
ui_ns["ui_anim"]["carousel_anim_pos"] = 0.0
gray_cover = np.full((200, 200, 3), 110, dtype=np.uint8)
ui_ns["cover_cache"]["https://example.com/gray_pause.jpg"] = gray_cover
unsync_items = [{"index": 0, "id": "id-u", "title": "Song A", "artist": "Art A", "cover": "https://example.com/gray_pause.jpg"}]
ui_ns["now_playing"]["is_playing"] = True
frame_play = np.full((1080, 1920, 3), 90, dtype=np.uint8)
ui_ns["draw_ar_carousel"](frame_play, unsync_items, ui_ns["now_playing"], 0, now_ts=510.0)

ui_ns["now_playing"]["is_playing"] = False
frame_pause = np.full((1080, 1920, 3), 90, dtype=np.uint8)
ui_ns["draw_ar_carousel"](frame_pause, unsync_items, ui_ns["now_playing"], 0, now_ts=510.0)
# Di tengah sampul (y~464, x~960), saat paused harus ada batang putih terang || (> 230) sedangkan saat playing max < 140
cy_c, cx_c = int(round(1080 * 0.43)), 960
max_play_ctr = int(np.max(frame_play[cy_c - 30:cy_c + 30, cx_c - 30:cx_c + 30]))
max_pause_ctr = int(np.max(frame_pause[cy_c - 30:cy_c + 30, cx_c - 30:cx_c + 30]))
assert max_play_ctr < 160 and max_pause_ctr > 230, f"Pause || overlay missing when NOT SYNCED (play={max_play_ctr}, pause={max_pause_ctr})"

# Uji 3-jari draw_hand_visual: PLAY (paused+unlocked), PAUSE (playing+unlocked), HOLD/RELEASE (locked dimmed)
for flag_play, flag_lock in ((False, False), (True, False), (True, True)):
    ui_ns["ui_anim"]["gesture_hint"] = {
        "mode": "three_pause", "view_mode": "player", "pinch_dist": 0.2,
        "pistol_dir": None, "two_finger_pistol": False,
        "point_target": None, "point_remaining": 0.0, "point_locked": False,
        "three_locked": flag_lock, "is_playing": flag_play,
    }
    h_fr = np.zeros((1080, 1920, 3), dtype=np.uint8)
    ui_ns["draw_hand_visual"](h_fr, (844, 280), (958, 498), False, False, 102.0)
    assert int(np.max(h_fr)) > 150

wall_lock_frame = f1080.copy()
ui_ns["ui_anim"]["grid_anim"] = 1.0
assert ui_ns["draw_ar_grid"](wall_lock_frame, ui_ns["grid_items"], (1800, 900), locked_idx=0) == 0

# Center-align baris sisa Magnetic Wall (misal 13 kartu pada 6 kolom -> kartu ke-13 tepat di tengah kanvas)
cols_13, rows_13 = ui_ns["_grid_layout_dims"](13)
assert (cols_13, rows_13) == (6, 3)
mx_13, mt_13 = int(1920 * 0.055), int(1080 * 0.095)
cw_13 = (1920 - 2 * mx_13) / cols_13
ch_13 = (1080 - mt_13 - int(1080 * 0.135)) / rows_13
cx_row0_0, _ = ui_ns["compute_grid_slot_center"](0, 13, cols_13, mx_13, mt_13, cw_13, ch_13)
cx_last_13, cy_last_13 = ui_ns["compute_grid_slot_center"](12, 13, cols_13, mx_13, mt_13, cw_13, ch_13)
assert abs(cx_last_13 - 960) <= 1, f"13th card not centered: cx={cx_last_13}"
assert cx_row0_0 < cx_last_13
cx_14_a, _ = ui_ns["compute_grid_slot_center"](12, 14, cols_13, mx_13, mt_13, cw_13, ch_13)
cx_14_b, _ = ui_ns["compute_grid_slot_center"](13, 14, cols_13, mx_13, mt_13, cw_13, ch_13)
assert abs(((cx_14_a + cx_14_b) * 0.5) - 960) <= 1, f"14th row pair not centered: {(cx_14_a, cx_14_b)}"
items_13 = [{"index": i, "id": f"c13-{i}", "title": f"Track {i}", "artist": "Art", "cover": ""} for i in range(13)]
grid_13_frame = f1080.copy()
assert ui_ns["draw_ar_grid"](grid_13_frame, items_13, (960, cy_last_13), dim_applied=True) == 12

# AudioReactiveAnalyzer zero-crash fallback + DSP 20-band FFT + UI micro spectrum & hand wireframe pulse
aa_test = ui_ns["AudioReactiveAnalyzer"](num_bands=20).start()
aa_lvl0, aa_b0 = aa_test.get_state()
assert 0.0 <= aa_lvl0 <= 1.0 and len(aa_b0) == 20
t_sig = np.linspace(0, 1024 / 48000.0, 1024, endpoint=False, dtype=np.float32)
sine_wave = 0.35 * np.sin(2.0 * math.pi * 120.0 * t_sig) + 0.25 * np.sin(2.0 * math.pi * 440.0 * t_sig)
for _ in range(4):
    aa_test._process_chunk(sine_wave, 48000)
aa_lvl1, aa_b1 = aa_test.get_state()
aa_test.stop()
assert aa_lvl1 > 0.05 and max(aa_b1) > 0.05 and all(0.0 <= v <= 1.0 for v in aa_b1)
assert not aa_test._thread.is_alive()

ui_ns["now_playing"].update(info)
ui_ns["now_playing"]["is_playing"] = True
ui_ns["ui_anim"]["card_anim"] = 1.0
ui_ns["ui_anim"]["carousel_anim"] = 1.0
ar_card_silent = np.full((1080, 1920, 3), 30, dtype=np.uint8)
ui_ns["draw_ar_card"](ar_card_silent, info, audio_level=0.0, audio_bands=None)
ar_card_fr = np.full((1080, 1920, 3), 30, dtype=np.uint8)
ui_ns["draw_ar_card"](ar_card_fr, info, audio_level=0.75, audio_bands=aa_b1)
assert int(np.max(np.abs(ar_card_fr.astype(np.int16) - ar_card_silent.astype(np.int16)))) > 30
ar_car_silent = np.full((1080, 1920, 3), 30, dtype=np.uint8)
car_demo_items = [{"index": 0, "id": "id0", "title": info["title"], "artist": info["artist"], "cover": info["cover_url"]}]
ui_ns["draw_ar_carousel"](ar_car_silent, car_demo_items, info, 0, now_ts=102.0, audio_level=0.0, audio_bands=None)
ar_car_fr = np.full((1080, 1920, 3), 30, dtype=np.uint8)
ui_ns["draw_ar_carousel"](ar_car_fr, car_demo_items, info, 0, now_ts=102.0, audio_level=0.75, audio_bands=aa_b1)
assert int(np.max(np.abs(ar_car_fr.astype(np.int16) - ar_car_silent.astype(np.int16)))) > 30

# Wireframe hand audio micro-pulse (mode neutral): tetap monokrom (R == G == B) & opacity meningkat mengikuti bass
ui_ns["ui_anim"]["gesture_hint"] = {"mode": None, "view_mode": "player", "pinch_dist": 0.2, "pistol_dir": None, "two_finger_pistol": False}
pulse_quiet_fr = np.full((1080, 1920, 3), 60, dtype=np.uint8)
ui_ns["draw_hand_visual"](pulse_quiet_fr, (844, 280), (958, 498), True, False, 102.0, audio_level=0.0)
pulse_loud_fr = np.full((1080, 1920, 3), 60, dtype=np.uint8)
ui_ns["draw_hand_visual"](pulse_loud_fr, (844, 280), (958, 498), True, False, 102.0, audio_level=1.0)
pulse_diff = int(np.max(np.abs(pulse_loud_fr[:, :, 2].astype(np.int16) - pulse_loud_fr[:, :, 0].astype(np.int16))))
assert pulse_diff <= 2 and int(np.max(pulse_loud_fr)) > int(np.max(pulse_quiet_fr)) >= 100

# AsyncVideoRecorder fallback (video only), anti A/V drift pacing, Audio WAV sink, & mock ffmpeg muxing cleanup
_orig_find_ff = ui_ns["find_ffmpeg_exe"]
_orig_sub_run = ui_ns["subprocess"].run
with tempfile.TemporaryDirectory() as rec_tmp_dir:
    # A. Graceful fallback tanpa ffmpeg -> .mp4 valid + auto-resize
    ui_ns["find_ffmpeg_exe"] = lambda: None
    rec_mp4 = os.path.join(rec_tmp_dir, "test_demo.mp4")
    vid_rec = ui_ns["AsyncVideoRecorder"](max_queue=60)
    assert vid_rec.start(rec_mp4, 320, 180, fps=60.0) is True
    assert vid_rec.is_recording() is True
    t_rec0 = vid_rec._start_t
    rec_f_320 = np.full((180, 320, 3), 64, dtype=np.uint8)
    rec_f_640 = np.full((360, 640, 3), 96, dtype=np.uint8)
    for fi in range(12):
        fr_draw = rec_f_320.copy()
        cv2.putText(fr_draw, str(fi), (20, 90), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (255, 255, 255), 2)
        vid_rec.submit(fr_draw, timestamp=t_rec0 + fi / 60.0)
    for fj in range(12, 15):
        vid_rec.submit(rec_f_640, timestamp=t_rec0 + fj / 60.0)
    saved_mp4 = vid_rec.stop(wait_mux=True)
    assert saved_mp4 == rec_mp4 and vid_rec.is_recording() is False
    assert vid_rec.last_save_mode == "video_only"
    assert os.path.exists(rec_mp4) and os.path.getsize(rec_mp4) > 0
    cap_verify = cv2.VideoCapture(rec_mp4)
    assert cap_verify.isOpened()
    read_count = 0
    while True:
        ok_r, fr_r = cap_verify.read()
        if not ok_r:
            break
        assert fr_r.shape == (180, 320, 3)
        read_count += 1
    cap_verify.release()
    assert read_count >= 13, f"Too few frames decoded from recorded mp4: {read_count}"

    # B. Anti A/V drift: 4 frame sepanjang 0.25s @ 60 FPS -> ~16 frame agar durasi sejajar real-time
    drift_mp4 = os.path.join(rec_tmp_dir, "test_drift.mp4")
    vid_drift = ui_ns["AsyncVideoRecorder"](max_queue=60)
    assert vid_drift.start(drift_mp4, 160, 90, fps=60.0) is True
    td0 = vid_drift._start_t
    for d_off in (0.0, 0.08, 0.16, 0.25):
        vid_drift.submit(np.full((90, 160, 3), 50, dtype=np.uint8), timestamp=td0 + d_off)
    vid_drift.stop(wait_mux=True)
    cap_d = cv2.VideoCapture(drift_mp4)
    drift_cnt = int(cap_d.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    cap_d.release()
    assert 12 <= drift_cnt <= 18, f"Anti-drift frame count mismatch: {drift_cnt}"

    # C. AudioReactiveAnalyzer shared WAV sink + AsyncVideoRecorder background ffmpeg muxing + hapus file _tmp
    pcm_chunk = (np.sin(2.0 * math.pi * 440.0 * np.linspace(0, 1024 / 48000.0, 1024, endpoint=False)) * 12000).astype(np.int16)
    stereo_bytes = np.repeat(pcm_chunk[:, None], 2, axis=1).tobytes()
    aa_wav = ui_ns["AudioReactiveAnalyzer"](num_bands=20)
    standalone_wav = os.path.join(rec_tmp_dir, "sink_check.wav")
    aa_wav.attach_wav_sink(standalone_wav)
    for _ in range(4):
        aa_wav._write_wav_chunk(stereo_bytes, 48000, 2)
    ret_wav = aa_wav.detach_wav_sink()
    assert ret_wav == standalone_wav and os.path.exists(standalone_wav)
    with wave.open(standalone_wav, "rb") as wf_chk:
        assert wf_chk.getnchannels() == 2 and wf_chk.getsampwidth() == 2 and wf_chk.getframerate() == 48000 and wf_chk.getnframes() == 4096

    mux_calls = []
    def fake_ffmpeg_run(cmd, **kw):
        mux_calls.append(list(cmd))
        v_in, w_in, out_f = cmd[3], cmd[5], cmd[-1]
        assert os.path.exists(v_in) and os.path.getsize(v_in) > 0
        assert os.path.exists(w_in) and os.path.getsize(w_in) > 44
        assert "-c:v" in cmd and "-c:a" in cmd and "-shortest" in cmd
        shutil.copyfile(v_in, out_f)
        return types.SimpleNamespace(returncode=0, stderr=b"")

    ui_ns["find_ffmpeg_exe"] = lambda: "mock_ffmpeg.exe"
    ui_ns["subprocess"] = types.SimpleNamespace(DEVNULL=subprocess.DEVNULL, PIPE=subprocess.PIPE, run=fake_ffmpeg_run)
    try:
        mux_final = os.path.join(rec_tmp_dir, "mux_demo.mp4")
        mux_rec = ui_ns["AsyncVideoRecorder"](max_queue=60)
        assert mux_rec.start(mux_final, 160, 90, fps=60.0, audio_analyzer=aa_wav) is True
        tm0 = mux_rec._start_t
        for fi in range(8):
            mux_rec.submit(np.full((90, 160, 3), 70, dtype=np.uint8), timestamp=tm0 + fi / 60.0)
        for _ in range(3):
            aa_wav._write_wav_chunk(stereo_bytes, 48000, 2)
        mux_rec.stop(wait_mux=False)
        mux_rec.wait_mux(timeout=5.0)
        evt = mux_rec.poll_status()
        assert evt == ("SAVED WITH AUDIO", mux_final), f"Unexpected mux status: {evt}"
        assert len(mux_calls) == 1 and os.path.exists(mux_final) and os.path.getsize(mux_final) > 0
        assert not os.path.exists(os.path.join(rec_tmp_dir, "mux_demo_tmp.mp4"))
        assert not os.path.exists(os.path.join(rec_tmp_dir, "mux_demo_tmp.wav"))
    finally:
        ui_ns["find_ffmpeg_exe"] = _orig_find_ff
        ui_ns["subprocess"] = types.SimpleNamespace(DEVNULL=subprocess.DEVNULL, PIPE=subprocess.PIPE, run=_orig_sub_run) if not hasattr(_orig_sub_run, "__self__") else subprocess
        ui_ns["subprocess"] = subprocess

# Uji ThreadedCamera.switch_next_camera() dengan 2 kamera (swap & release lama) dan 1 kamera (bertahan aman)
_orig_owc = ui_ns["_open_working_camera"]
try:
    sw_caps = {}
    class SwitchCapMock:
        def __init__(self, cidx):
            self.cidx = cidx
            self.released = False
        def isOpened(self): return not self.released
        def read(self): return (True, np.full((720 if self.cidx == 0 else 1080, 1280 if self.cidx == 0 else 1920, 3), 90, dtype=np.uint8))
        def release(self): self.released = True

    def fake_owc_multi(cam_index=0, probe_frames=12, probe_timeout=1.2):
        if cam_index in (0, 1):
            c = SwitchCapMock(cam_index)
            sw_caps[cam_index] = c
            fr = np.full((720 if cam_index == 0 else 1080, 1280 if cam_index == 0 else 1920, 3), 90, dtype=np.uint8)
            return c, fr, f"MOCK#{cam_index}"
        return None, None, "NONE"

    ui_ns["_open_working_camera"] = fake_owc_multi
    cam_multi = ui_ns["ThreadedCamera"](0)
    ok_sw, new_cidx, new_res, new_lbl = cam_multi.switch_next_camera(max_index=4)
    assert ok_sw is True and new_cidx == 1 and new_res == (1920, 1080) and new_lbl == "MOCK#1"
    assert sw_caps[0].released is True and sw_caps[1].released is False
    sw_f, sw_fid, _ = cam_multi.get_latest()
    assert sw_f.shape == (1080, 1920, 3) and sw_fid == 2
    cam_multi.stop()

    sw_caps.clear()
    ui_ns["_open_working_camera"] = lambda cam_index=0, probe_frames=12, probe_timeout=1.2: fake_owc_multi(0) if cam_index == 0 else (None, None, "NONE")
    cam_single = ui_ns["ThreadedCamera"](0)
    ok_s1, idx_s1, res_s1, _ = cam_single.switch_next_camera(max_index=4)
    assert ok_s1 is False and idx_s1 == 0 and res_s1 is None
    assert sw_caps[0].released is False
    cam_single.stop()
finally:
    ui_ns["_open_working_camera"] = _orig_owc

badge_fr = np.zeros((1080, 1920, 3), dtype=np.uint8)
ui_ns["draw_rec_badge"](badge_fr, 75.0, below_perf_hud=True)
assert int(np.max(badge_fr[:, :, 2])) > 200
t_pace = time.perf_counter()
ui_ns["pace_frame"](t_pace, target_fps=200.0)
assert (time.perf_counter() - t_pace) < 0.05

# Uji Kinetic Hand Trail + Beat Micro-Particles + tema DYNAMIC ALBUM
test_trail = deque(maxlen=14)
for ti in range(14):
    ui_ns["update_hand_trail"](test_trail, (760.0 + ti * 8.0, 360.0 - ti * 4.0), "DYNAMIC ALBUM")
assert len(test_trail) == 14
trail_fr = np.full((1080, 1920, 3), 50, dtype=np.uint8)
ui_ns["draw_hand_trail"](trail_fr, test_trail, 1.5, accent_bgr=(80, 180, 235), theme_name="DYNAMIC ALBUM")
assert int(np.max(trail_fr)) > 80

test_particles = []
p_prev = 0.0
for _ in range(10):
    p_prev = ui_ns["update_beat_particles"](
        test_particles, 0.016, 0.72, 0.05, (960, 520), 1920, 1080, 1.5, enabled=True, theme_name="DYNAMIC ALBUM"
    )
assert 1 <= len(test_particles) <= 28
part_fr = np.full((1080, 1920, 3), 30, dtype=np.uint8)
ui_ns["draw_beat_particles"](part_fr, test_particles, 1.5, accent_bgr=(80, 180, 235), theme_name="DYNAMIC ALBUM")
assert int(np.max(part_fr)) > 45
# Tema MINIMAL membersihkan trail & partikel
ui_ns["update_hand_trail"](test_trail, (900.0, 400.0), "MINIMAL")
ui_ns["update_beat_particles"](test_particles, 0.016, 0.8, 0.1, (960, 520), 1920, 1080, 1.5, enabled=True, theme_name="MINIMAL")
assert len(test_trail) == 0 and len(test_particles) == 0

# 1. draw_ambient_glow: aman di luar/tepi kanvas & menaikkan aksen belakang sampul pada DYNAMIC ALBUM
edge_gl = np.full((100, 100, 3), 40, dtype=np.uint8)
for ex, ey in ((-500, -500), (2500, 1500), (5, 5)):
    ui_ns["draw_ambient_glow"](edge_gl, ex, ey, 80, 80, (40, 80, 235), 0.38)
assert edge_gl.shape == (100, 100, 3)

warm_accent = (40, 75, 235)
ui_ns["ui_anim"]["carousel_anim"] = 1.0
ui_ns["ui_anim"]["carousel_anim_pos"] = 0.0
ui_ns["ui_anim"]["card_anim"] = 1.0
car_glow_items = [{"index": 0, "id": "cg-0", "title": info["title"], "artist": info["artist"], "cover": info["cover_url"]}]
fr_mono_car = np.full((1080, 1920, 3), 35, dtype=np.uint8)
fr_dyn_car = np.full((1080, 1920, 3), 35, dtype=np.uint8)
ui_ns["draw_ar_carousel"](fr_mono_car, car_glow_items, info, 0, now_ts=102.0, dim_applied=True, audio_level=0.7, audio_bands=aa_b1, accent_bgr=(255, 255, 255), theme_name="MONOCHROME")
ui_ns["draw_ar_carousel"](fr_dyn_car, car_glow_items, info, 0, now_ts=102.0, dim_applied=True, audio_level=0.7, audio_bands=aa_b1, accent_bgr=warm_accent, theme_name="DYNAMIC ALBUM")
# Area halo tepat di luar tepi kiri sampul tengah (y=420..520, x=560..690)
halo_mono_r = float(np.mean(fr_mono_car[420:520, 560:690, 2]))
halo_dyn_r = float(np.mean(fr_dyn_car[420:520, 560:690, 2]))
assert halo_dyn_r > halo_mono_r + 15.0, f"Ambient glow not visible in halo region: mono={halo_mono_r:.1f} dyn={halo_dyn_r:.1f}"

# 2. Smart Carousel color source: geser ke kartu merah / biru langsung mengubah target_accent_bgr tanpa menunggu now_playing
blue_cov = np.full((120, 120, 3), (225, 85, 25), dtype=np.uint8)
red_cov = np.full((120, 120, 3), (25, 70, 225), dtype=np.uint8)
ui_ns["cover_cache"]["https://example.com/c_red.jpg"] = red_cov
ui_ns["cover_cache"]["https://example.com/c_blue.jpg"] = blue_cov
slide_items = [
    {"index": 0, "id": "sr", "title": "Red Slide", "artist": "Art", "cover": "https://example.com/c_red.jpg"},
    {"index": 1, "id": "sb", "title": "Blue Slide", "artist": "Art", "cover": "https://example.com/c_blue.jpg"},
]
ui_ns["ui_anim"]["_last_accent_url"] = ""
ui_ns["update_ui_anim"](200.0, True, info, False, mode="carousel", carousel_target=0, carousel_count=2, items=slide_items)
assert ui_ns["ui_anim"]["target_accent_bgr"][2] > ui_ns["ui_anim"]["target_accent_bgr"][0] + 40
ui_ns["update_ui_anim"](200.05, True, info, False, mode="carousel", carousel_target=1, carousel_count=2, items=slide_items)
assert ui_ns["ui_anim"]["target_accent_bgr"][0] > ui_ns["ui_anim"]["target_accent_bgr"][2] + 40

# 3. Tema MINIMAL Pure Focus: skip spektrum audio + wireframe ultra-minimalis (jauh lebih sedikit piksel dibanding MONOCHROME)
min_silent = np.full((1080, 1920, 3), 35, dtype=np.uint8)
min_loud = np.full((1080, 1920, 3), 35, dtype=np.uint8)
ui_ns["draw_ar_card"](min_silent, info, audio_level=0.0, audio_bands=None, theme_name="MINIMAL")
ui_ns["draw_ar_card"](min_loud, info, audio_level=0.85, audio_bands=aa_b1, theme_name="MINIMAL")
assert np.array_equal(min_silent, min_loud), "MINIMAL theme should not render audio spectrum bars"

hand_mono_fr = np.full((1080, 1920, 3), 50, dtype=np.uint8)
hand_min_fr = np.full((1080, 1920, 3), 50, dtype=np.uint8)
ui_ns["ui_anim"]["gesture_hint"] = {"mode": None, "view_mode": "player", "pinch_dist": 0.2, "pistol_dir": None, "two_finger_pistol": False}
ui_ns["draw_hand_visual"](hand_mono_fr, (844, 280), (958, 498), False, False, 102.0, theme_name="MONOCHROME")
ui_ns["draw_hand_visual"](hand_min_fr, (844, 280), (958, 498), False, False, 102.0, theme_name="MINIMAL")
diff_mono = int(np.count_nonzero(hand_mono_fr != 50))
diff_min = int(np.count_nonzero(hand_min_fr != 50))
assert 200 < diff_min < diff_mono * 0.65, f"MINIMAL hand should be much sparser than MONOCHROME: min={diff_min} mono={diff_mono}"

# 4. Persistent config.json (roundtrip, fallback JSON rusak, & --cam CLI precedence)
with tempfile.TemporaryDirectory() as cfg_tmp:
    cfg_p = os.path.join(cfg_tmp, "config.json")
    assert ui_ns["load_user_config"](cfg_p) == ui_ns["DEFAULT_USER_CONFIG"]
    with open(cfg_p, "w", encoding="utf-8") as cf:
        cf.write("{invalid-json!!!")
    assert ui_ns["load_user_config"](cfg_p) == ui_ns["DEFAULT_USER_CONFIG"]
    custom_cfg = {
        "theme": "DYNAMIC ALBUM",
        "cam_index": 2,
        "audio_reactive_enabled": False,
        "lyrics_enabled": False,
        "show_wireframe": True,
        "show_perf_hud": True,
    }
    assert ui_ns["save_user_config"](custom_cfg, cfg_p) is True
    assert ui_ns["load_user_config"](cfg_p) == custom_cfg
    assert ui_ns["resolve_startup_cam_index"](ui_ns["parse_args"]([]), custom_cfg) == 2
    assert ui_ns["resolve_startup_cam_index"](ui_ns["parse_args"](["--cam", "0"]), custom_cfg) == 0
    assert ui_ns["resolve_startup_cam_index"](ui_ns["parse_args"](["--cam", "3"]), custom_cfg) == 3

# 5. Cached Help Overlay ('h') + Startup Hint fade-out 6 detik
ui_ns["_help_overlay_cache"].clear()
fr_help = np.full((1080, 1920, 3), 40, dtype=np.uint8)
ui_ns["draw_help_overlay"](fr_help, theme_name="DYNAMIC ALBUM", accent_bgr=(80, 175, 240))
assert (1920, 1080, "DYNAMIC ALBUM") in ui_ns["_help_overlay_cache"]
assert int(np.count_nonzero(fr_help != 40)) > 50000, "Help overlay did not render panel"
fr_hint_on = np.full((720, 1280, 3), 30, dtype=np.uint8)
fr_hint_off = np.full((720, 1280, 3), 30, dtype=np.uint8)
ui_ns["draw_startup_hint"](fr_hint_on, 1.0)
ui_ns["draw_startup_hint"](fr_hint_off, 6.2)
assert int(np.count_nonzero(fr_hint_on != 30)) > 50
assert np.array_equal(fr_hint_off, np.full((720, 1280, 3), 30, dtype=np.uint8))

# 6. 3D Cover Flow Perspective Warp (trapesium + cache) & Hand Parallax EMA/MINIMAL
ui_ns["_warp3d_cache"].clear()
w3_src = np.full((160, 160, 3), 210, dtype=np.uint8)
wb_l, wa_l = ui_ns["warp_cover_3d"](w3_src, 180, -34.0, cache_url="https://ex.com/w3.jpg")
wb_r, wa_r = ui_ns["warp_cover_3d"](w3_src, 180, 34.0, cache_url="https://ex.com/w3.jpg")
wb_l2, _ = ui_ns["warp_cover_3d"](w3_src, 180, -34.0, cache_url="https://ex.com/w3.jpg")
assert wb_l.shape == (180, 180, 3) and wa_l.shape == (180, 180)
assert wb_l is wb_l2, "3D perspective warp cache did not hit"
# Kolom sisi luar trapesium wajib lebih pendek secara vertikal dibanding sisi dalam
col_h_l_outer = int(np.count_nonzero(wa_l[:, 28] > 128))
col_h_l_inner = int(np.count_nonzero(wa_l[:, 175] > 128))
col_h_r_inner = int(np.count_nonzero(wa_r[:, 4] > 128))
col_h_r_outer = int(np.count_nonzero(wa_r[:, 151] > 128))
assert 40 < col_h_l_outer < col_h_l_inner, f"Left 3D card not trapezoid: outer={col_h_l_outer} inner={col_h_l_inner}"
assert 40 < col_h_r_outer < col_h_r_inner, f"Right 3D card not trapezoid: outer={col_h_r_outer} inner={col_h_r_inner}"

px_s, py_s = ui_ns["update_hand_parallax"](0.0, 0.0, 1.0, 0.0, 0.05, "MONOCHROME")
assert px_s > 0.25 and py_s < -0.25
px_dec, _ = ui_ns["update_hand_parallax"](px_s, py_s, None, None, 0.05, "MONOCHROME")
assert abs(px_dec) < abs(px_s)
px_min, _ = ui_ns["update_hand_parallax"](0.0, 0.0, 1.0, 0.5, 0.05, "MINIMAL")
assert px_min < px_s * 0.25, f"MINIMAL parallax not damped: min={px_min} mono={px_s}"

# 7. Live Synced Lyrics: parse_lrc_lines, clean_track_query, mocked AsyncLyricsManager (hit + offline fallback), MINIMAL 1-baris
assert ui_ns["clean_track_query"]("Midnight City (Official Video) feat. M83", "M83") == ("M83", "Midnight City")
assert ui_ns["clean_track_query"]("Nujabes - Luv(sic) [Remastered 2020]", "") == ("Nujabes", "Luv(sic)")
parsed_lrc = ui_ns["parse_lrc_lines"]("[ar:Artist]\n[00:10.50][00:45.00]Chorus line\n[00:05.00]First line\n[00:20.250]Second line\n")
assert [(round(s, 2), t) for s, t in parsed_lrc] == [
    (5.0, "First line"), (10.5, "Chorus line"), (20.25, "Second line"), (45.0, "Chorus line")
]
assert ui_ns["lookup_synced_lyric_lines"](parsed_lrc, 6.0) == ("First line", "Chorus line")
assert ui_ns["lookup_synced_lyric_lines"](parsed_lrc, 21.0) == ("Second line", "Chorus line")

mock_http_calls = [0]
class _FakeHTTPResp:
    def __init__(self, data):
        self._data = data
    def read(self):
        return self._data
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False

def _ok_opener(req, timeout=4.0):
    mock_http_calls[0] += 1
    payload = json.dumps({"syncedLyrics": "[00:04.00]Line One\n[00:10.00]Line Two"}).encode("utf-8")
    return _FakeHTTPResp(payload)

lm_ok = ui_ns["AsyncLyricsManager"](opener=_ok_opener).start()
lm_ok.request_track("Artist X", "Song Y (Official Audio)")
dl_lrc = time.perf_counter() + 1.5
while lm_ok.get_synced_lines(5.0)[0] == "" and time.perf_counter() < dl_lrc:
    time.sleep(0.01)
assert lm_ok.get_synced_lines(5.0) == ("Line One", "Line Two")
lm_ok.request_track("Artist X", "Song Y")
assert mock_http_calls[0] == 1, "Normalized cache key should avoid duplicate LRCLIB fetch"
lm_ok.stop()

def _offline_opener(req, timeout=4.0):
    raise OSError("network offline")

lm_off = ui_ns["AsyncLyricsManager"](opener=_offline_opener).start()
lm_off.request_track("Offline Artist", "Offline Song")
time.sleep(0.06)
assert lm_off.get_synced_lines(5.0, live_fallback="Fallback DOM lyric") == ("Fallback DOM lyric", "")
assert lm_off.get_synced_lines(5.0, live_fallback="") == ("", "")
lm_off.stop()

fr_lyr_mono = np.full((1080, 1920, 3), 30, dtype=np.uint8)
fr_lyr_min = np.full((1080, 1920, 3), 30, dtype=np.uint8)
fr_lyr_wall = np.full((1080, 1920, 3), 30, dtype=np.uint8)
ui_ns["draw_lyrics_overlay"](fr_lyr_mono, "Active Lyric Line", "Upcoming Lyric Preview", mode="carousel", theme_name="MONOCHROME")
ui_ns["draw_lyrics_overlay"](fr_lyr_min, "Active Lyric Line", "Upcoming Lyric Preview", mode="carousel", theme_name="MINIMAL")
ui_ns["draw_lyrics_overlay"](fr_lyr_wall, "Active Lyric Line", "Upcoming Lyric Preview", mode="wall", theme_name="MONOCHROME")
assert int(np.count_nonzero(fr_lyr_wall != 30)) == 0, "Lyrics must NOT render in wall mode"
assert int(np.count_nonzero(fr_lyr_mono != 30)) > int(np.count_nonzero(fr_lyr_min != 30)) + 200, "MINIMAL should render only 1 lyric line"

# Kembalikan now_playing ke info untuk smoke test & benchmark 1080p
ui_ns["now_playing"].update(info)
ui_ns["now_playing"]["current_sec"] = 150.0
ui_ns["now_playing"]["duration_sec"] = 243.0
ui_ns["now_playing"]["last_progress_sync_time"] = 102.0

# Smoke test seluruh mode highlight + 35-card Magnetic Wall (scrim + clamp) + Carousel (paused & unsynced & point badges) di 1080p
grid_sample = [{"index": i, "id": f"id-{i}", "title": f"Track {i+1}", "artist": f"Artist {i+1}", "cover": "https://example.com/red.jpg"} for i in range(35)]
for mode, v_mode, pinch_d, p_dir, pt_t, pt_lock, playing_flag in (
    ("peace", "player", 0.2, None, None, False, True),
    ("pistol", "player", 0.2, "right", None, False, True),
    ("carousel_point", "carousel", 0.2, None, "right", False, True),
    ("carousel_point", "carousel", 0.2, None, "left", True, False),
    (None, "wall", 0.03, None, None, False, True),
):
    fr = f1080.copy()
    g_open = (v_mode != "player")
    cur_info = dict(info, is_playing=playing_flag, current_sec=150.0, duration_sec=243.0, last_progress_sync_time=102.0)
    ui_ns["ui_anim"]["point_target"] = pt_t if not pt_lock else None
    ui_ns["ui_anim"]["point_progress"] = 0.6 if (pt_t and not pt_lock) else 0.0
    ui_ns["ui_anim"]["gesture_hint"] = {
        "mode": mode, "view_mode": v_mode, "pinch_dist": pinch_d,
        "pistol_dir": p_dir, "two_finger_pistol": True,
        "point_target": pt_t, "point_remaining": 0.4, "point_locked": pt_lock, "is_playing": playing_flag,
    }
    ui_ns["update_ui_anim"](102.0, g_open, cur_info, pinch_d < 0.045, mode=v_mode, carousel_target=2, carousel_count=len(grid_sample))
    ui_ns["draw_ar_grid"](fr, grid_sample, (844, 280))
    ui_ns["draw_ar_carousel"](fr, grid_sample, cur_info, 2)
    ui_ns["draw_hand_visual"](fr, (844, 280), (958, 498), g_open, pinch_d < 0.045, 102.0)
    ui_ns["draw_hold_ring"](fr, [(600, 540), (1320, 540)], 0.65, True)
    ui_ns["draw_hud"](fr, True, True)
    ui_ns["draw_toast"](fr, "PLAY / PAUSE", 0.3)

# Warm 1080p end-to-end render benchmarks (DYNAMIC ALBUM + 3D Cover Flow + Parallax + Synced Lyrics + Glow + Trail + Particles)
raw_bench_720 = np.full((720, 1280, 3), 80, dtype=np.uint8)
bench_trail = deque([(800.0 + bi * 5.0, 300.0 - bi * 2.0) for bi in range(14)], maxlen=14)
bench_parts = [[900.0 + bi * 4.0, 520.0 - bi * 3.0, 0.0, -40.0, 0.6, 0.8, 2] for bi in range(16)]
bench_accent = (80, 165, 232)
bench_parallax = (0.45, -0.25)

ui_ns["ui_anim"]["card_anim"] = 1.0
ui_ns["ui_anim"]["grid_anim"] = 0.0
ui_ns["ui_anim"]["carousel_anim"] = 0.0
for _ in range(10):
    fr_p = ui_ns["prepare_canvas_frame"](raw_bench_720, 500, 1920, 1080, dim_alpha=1.0)
    ui_ns["draw_beat_particles"](fr_p, bench_parts, 1.5, accent_bgr=bench_accent, theme_name="DYNAMIC ALBUM")
    ui_ns["draw_ar_card"](fr_p, info, audio_level=0.65, audio_bands=aa_b1, accent_bgr=bench_accent, theme_name="DYNAMIC ALBUM", bottom_lift_px=72, parallax=bench_parallax)
    ui_ns["draw_lyrics_overlay"](fr_p, "We are standing on the edge of sound", "Everything slows down tonight", mode="player", accent_bgr=bench_accent, theme_name="DYNAMIC ALBUM")
    ui_ns["draw_hand_trail"](fr_p, bench_trail, 1.5, accent_bgr=bench_accent, theme_name="DYNAMIC ALBUM")
    ui_ns["draw_hand_visual"](fr_p, (844, 280), (958, 498), False, False, 103.0, audio_level=0.65, accent_bgr=bench_accent, theme_name="DYNAMIC ALBUM")
    ui_ns["draw_hud"](fr_p, True, True, accent_bgr=bench_accent, theme_name="DYNAMIC ALBUM")
    ui_ns["draw_perf_hud"](fr_p, 60.0, 30.0, 11.0)
t0 = time.perf_counter()
for _ in range(40):
    fr_p = ui_ns["prepare_canvas_frame"](raw_bench_720, 500, 1920, 1080, dim_alpha=1.0)
    ui_ns["draw_beat_particles"](fr_p, bench_parts, 1.5, accent_bgr=bench_accent, theme_name="DYNAMIC ALBUM")
    ui_ns["draw_ar_card"](fr_p, info, audio_level=0.65, audio_bands=aa_b1, accent_bgr=bench_accent, theme_name="DYNAMIC ALBUM", bottom_lift_px=72, parallax=bench_parallax)
    ui_ns["draw_lyrics_overlay"](fr_p, "We are standing on the edge of sound", "Everything slows down tonight", mode="player", accent_bgr=bench_accent, theme_name="DYNAMIC ALBUM")
    ui_ns["draw_hand_trail"](fr_p, bench_trail, 1.5, accent_bgr=bench_accent, theme_name="DYNAMIC ALBUM")
    ui_ns["draw_hand_visual"](fr_p, (844, 280), (958, 498), False, False, 103.0, audio_level=0.65, accent_bgr=bench_accent, theme_name="DYNAMIC ALBUM")
    ui_ns["draw_hud"](fr_p, True, True, accent_bgr=bench_accent, theme_name="DYNAMIC ALBUM")
    ui_ns["draw_perf_hud"](fr_p, 60.0, 30.0, 11.0)
player_ms = (time.perf_counter() - t0) * 1000.0 / 40.0

for k in range(25):
    ui_ns["update_ui_anim"](110.0 + k * 0.016, True, info, False, mode="wall", carousel_target=2, carousel_count=len(grid_sample))
    fr_w = ui_ns["prepare_canvas_frame"](raw_bench_720, 501, 1920, 1080, dim_alpha=0.72, tint_bgr=bench_accent, tint_strength=0.065)
    ui_ns["draw_ar_grid"](fr_w, grid_sample, (960, 540), dim_applied=True, accent_bgr=bench_accent, theme_name="DYNAMIC ALBUM", parallax=bench_parallax)
t0 = time.perf_counter()
for _ in range(40):
    fr_w = ui_ns["prepare_canvas_frame"](raw_bench_720, 501, 1920, 1080, dim_alpha=0.72, tint_bgr=bench_accent, tint_strength=0.065)
    ui_ns["draw_beat_particles"](fr_w, bench_parts, 1.5, accent_bgr=bench_accent, theme_name="DYNAMIC ALBUM")
    ui_ns["draw_ar_grid"](fr_w, grid_sample, (960, 540), dim_applied=True, accent_bgr=bench_accent, theme_name="DYNAMIC ALBUM", parallax=bench_parallax)
    ui_ns["draw_hand_trail"](fr_w, bench_trail, 1.5, accent_bgr=bench_accent, theme_name="DYNAMIC ALBUM")
    ui_ns["draw_hand_visual"](fr_w, (960, 540), (958, 498), True, False, 111.0, audio_level=0.65, accent_bgr=bench_accent, theme_name="DYNAMIC ALBUM")
    ui_ns["draw_hud"](fr_w, True, True, accent_bgr=bench_accent, theme_name="DYNAMIC ALBUM")
    ui_ns["draw_perf_hud"](fr_w, 60.0, 30.0, 11.0)
wall_ms = (time.perf_counter() - t0) * 1000.0 / 40.0

for k in range(25):
    ui_ns["update_ui_anim"](120.0 + k * 0.016, True, info, False, mode="carousel", carousel_target=2, carousel_count=len(grid_sample))
    fr_c = ui_ns["prepare_canvas_frame"](raw_bench_720, 502, 1920, 1080, dim_alpha=0.60, tint_bgr=bench_accent, tint_strength=0.065)
    ui_ns["draw_ar_carousel"](fr_c, grid_sample, info, 2, now_ts=121.0, dim_applied=True, audio_level=0.65, audio_bands=aa_b1, accent_bgr=bench_accent, theme_name="DYNAMIC ALBUM", parallax=bench_parallax)
t0 = time.perf_counter()
for _ in range(40):
    fr_c = ui_ns["prepare_canvas_frame"](raw_bench_720, 502, 1920, 1080, dim_alpha=0.60, tint_bgr=bench_accent, tint_strength=0.065)
    ui_ns["draw_beat_particles"](fr_c, bench_parts, 1.5, accent_bgr=bench_accent, theme_name="DYNAMIC ALBUM")
    ui_ns["draw_ar_carousel"](fr_c, grid_sample, info, 2, now_ts=121.0, dim_applied=True, audio_level=0.65, audio_bands=aa_b1, accent_bgr=bench_accent, theme_name="DYNAMIC ALBUM", parallax=bench_parallax)
    ui_ns["draw_lyrics_overlay"](fr_c, "We are standing on the edge of sound", "Everything slows down tonight", mode="carousel", accent_bgr=bench_accent, theme_name="DYNAMIC ALBUM")
    ui_ns["draw_hand_trail"](fr_c, bench_trail, 1.5, accent_bgr=bench_accent, theme_name="DYNAMIC ALBUM")
    ui_ns["draw_hand_visual"](fr_c, (844, 280), (958, 498), True, False, 121.0, audio_level=0.65, accent_bgr=bench_accent, theme_name="DYNAMIC ALBUM")
    ui_ns["draw_hud"](fr_c, True, True, accent_bgr=bench_accent, theme_name="DYNAMIC ALBUM")
    ui_ns["draw_perf_hud"](fr_c, 60.0, 30.0, 11.0)
car_ms = (time.perf_counter() - t0) * 1000.0 / 40.0

# Benchmark cached Help Overlay @ 1080p
ui_ns["draw_help_overlay"](fr_p, theme_name="DYNAMIC ALBUM", accent_bgr=bench_accent)
t0 = time.perf_counter()
for _ in range(40):
    ui_ns["draw_help_overlay"](fr_p, theme_name="DYNAMIC ALBUM", accent_bgr=bench_accent)
help_ms = (time.perf_counter() - t0) * 1000.0 / 40.0

assert player_ms < 14.0 and wall_ms < 14.0 and car_ms < 14.0, (
    f"1080p render exceeded 14ms target: player={player_ms:.2f}ms wall35={wall_ms:.2f}ms carousel={car_ms:.2f}ms"
)
assert help_ms < 2.5, f"Cached help overlay too slow @ 1080p: {help_ms:.2f}ms"
print(f"ALL_GESTURE_TOGGLE_TESTS_OK (1080p AFTER player={player_ms:.2f}ms carousel={car_ms:.2f}ms wall35={wall_ms:.2f}ms help={help_ms:.2f}ms)")
