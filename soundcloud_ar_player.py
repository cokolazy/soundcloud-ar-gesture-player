import cv2
import numpy as np
import mediapipe as mp
from mediapipe.tasks import python
from mediapipe.tasks.python import vision
import asyncio
import websockets
import threading
import queue
from datetime import datetime
import urllib.request
import urllib.parse
import json
import time
import math
import os
import re
import ctypes
import argparse
import shutil
import subprocess
import wave
import sys
import random
from collections import deque

# Aktifkan DPI awareness di Windows agar fullscreen/maximize tidak di-stretch buram
if os.name == "nt":
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

try:
    from PIL import Image, ImageDraw, ImageFont
    HAS_PIL = True
except ImportError:
    HAS_PIL = False

WINDOW_NAME = "AR Music Gesture Player"
TARGET_W, TARGET_H = 1280, 720
MAX_GRID_ITEMS = 35
TARGET_UI_FPS = 60.0
AUDIO_NUM_BANDS = 20
THEME_PRESETS = ("MONOCHROME", "DYNAMIC ALBUM", "MINIMAL")
DEFAULT_ACCENT_BGR = (235, 235, 235)
MAX_TRAIL_POINTS = 14
MAX_BEAT_PARTICLES = 28

def get_app_dir():
    """Direktori output aplikasi (.exe dir saat frozen, script dir saat normal)."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    try:
        return os.path.dirname(os.path.abspath(__file__))
    except NameError:
        return os.getcwd()

def get_resource_path(relative_path):
    """Lokasi aset read-only bundel (sys._MEIPASS saat frozen, fallback get_app_dir)."""
    base_dir = getattr(sys, "_MEIPASS", None) if getattr(sys, "frozen", False) else None
    if not base_dir:
        base_dir = get_app_dir()
    return os.path.join(base_dir, relative_path)

DEFAULT_USER_CONFIG = {
    "theme": "MONOCHROME",
    "cam_index": 0,
    "audio_reactive_enabled": True,
    "lyrics_enabled": True,
    "show_wireframe": False,
    "show_perf_hud": False,
}

def get_config_path():
    """Lokasi file preferensi persisten config.json di sebelah script atau .exe."""
    return os.path.join(get_app_dir(), "config.json")

def _sanitize_user_config(raw):
    cfg = dict(DEFAULT_USER_CONFIG)
    if not isinstance(raw, dict):
        return cfg
    theme_val = str(raw.get("theme", cfg["theme"])).strip().upper()
    if theme_val in THEME_PRESETS:
        cfg["theme"] = theme_val
    try:
        cfg["cam_index"] = max(0, int(raw.get("cam_index", cfg["cam_index"])))
    except (TypeError, ValueError):
        cfg["cam_index"] = DEFAULT_USER_CONFIG["cam_index"]
    for key in ("audio_reactive_enabled", "lyrics_enabled", "show_wireframe", "show_perf_hud"):
        if key in raw:
            cfg[key] = bool(raw[key])
    return cfg

def load_user_config(path=None):
    """Muat preferensi pengguna dari config.json; fallback aman ke default bila hilang atau rusak."""
    target = path or get_config_path()
    try:
        with open(target, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return dict(DEFAULT_USER_CONFIG)
        return _sanitize_user_config(data)
    except Exception:
        return dict(DEFAULT_USER_CONFIG)

def save_user_config(cfg, path=None):
    """Simpan preferensi pengguna ke config.json secara atomik tanpa error crash."""
    target = path or get_config_path()
    clean = _sanitize_user_config(cfg)
    tmp_path = f"{target}.tmp"
    try:
        parent = os.path.dirname(os.path.abspath(target))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(clean, f, indent=2)
        os.replace(tmp_path, target)
        return True
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception:
            pass
        return False

# --- 1. STATE APLIKASI & CACHE SAMPUL ---
now_playing = {
    "title": "Menunggu SoundCloud...",
    "artist": "Putar lagu di browser",
    "platform": "SOUNDCLOUD",
    "cover_url": "",
    "cover_img": None,
    "is_playing": False,
    "progress": 0.0,
    "current_sec": 0.0,
    "duration_sec": 0.0,
    "current_str": "0:00",
    "duration_str": "0:00",
    "last_progress_sync_time": 0.0,
    "live_lyric": "",
}

view_mode = "player"  # "player" | "wall" | "carousel"
grid_items = []
grid_request_pending = True
cover_cache = {}  # { url: cv2_image }
rounded_cover_cache = {}  # { (url, size, radius): cv2_bgr }
_mask_cache = {}  # { (w, h, radius): (fill_alpha_f32, border_alpha_f32) }
_corner_mask_cache = {}  # { radius: (tl_f, tr_f, bl_f, br_f, tl_b, tr_b, bl_b, br_b) }
_corner_stack_cache = {}  # { radius: (fill_4, border_4) }
_shadow_cache = {}  # { (w, h, radius, spread, strength_q): inv_u8_3ch }
_measure_cache = {}  # { (text, size, semibold, mono, italic): (tw, th) }
_accent_cache = {}  # { norm_cover_key: (b, g, r) }
_glow_sprite_cache = {}  # { (gw, gh, b_q, g_q, r_q, i_q): uint8_bgr }
_warp3d_cache = {}  # { (norm_key, angle_bin, size, bright_q): (warped_bgr, warped_alpha_u8) }
_help_overlay_cache = {}  # { (w, h, theme_name): (px1, py1, panel_bgr, radius) }
_font_cache = {}  # { (size, semibold, mono, italic): ImageFont }
_cjk_font_cache = {}  # { (size, semibold): ImageFont }
_text_cache = {}  # { (text, size, semibold, mono, italic, color_bgr): (bgr_f32, alpha_f32) }
_canvas_cache = {"frame_id": -1, "size": (0, 0), "dim_q": -1, "src_shape": None, "tint_key": None, "base": None, "out": None}

def _build_glow_mask(size=128):
    """Sprite mask radial Gaussian lembut (0.0 tepat di tepi luar) sekali saat startup."""
    lin = np.linspace(-1.0, 1.0, size, dtype=np.float32)
    gx, gy = np.meshgrid(lin, lin)
    r2 = gx * gx + gy * gy
    we = np.clip(1.0 - r2, 0.0, 1.0)
    return np.exp(-r2 * 1.65) * (we ** 1.35)

_GLOW_MASK_128 = _build_glow_mask(128)

def draw_ambient_glow(canvas, cx, cy, radius_x, radius_y, color_bgr, intensity):
    """Ambient radial glow zero-lag via cached sprite resize + additive blend ROI (< 0.5ms @ 1080p)."""
    if canvas is None or intensity <= 0.01 or radius_x <= 1 or radius_y <= 1:
        return
    h, w = canvas.shape[:2]
    gw = max(2, int(round(radius_x * 2)))
    gh = max(2, int(round(radius_y * 2)))
    sx1 = int(round(cx - gw * 0.5))
    sy1 = int(round(cy - gh * 0.5))
    sx2, sy2 = sx1 + gw, sy1 + gh
    fx1, fy1 = max(0, sx1), max(0, sy1)
    fx2, fy2 = min(w, sx2), min(h, sy2)
    if fx1 >= fx2 or fy1 >= fy2:
        return

    b, g, r = int(color_bgr[0]), int(color_bgr[1]), int(color_bgr[2])
    inten = max(0.0, min(1.0, float(intensity)))
    skey = (gw, gh, b >> 2, g >> 2, r >> 2, int(round(inten * 25)))
    g_big = _glow_sprite_cache.get(skey)
    if g_big is None:
        if len(_glow_sprite_cache) > 16:
            _glow_sprite_cache.clear()
        col_arr = np.array([float(b), float(g), float(r)], dtype=np.float32).reshape(1, 1, 3)
        g128 = np.clip(_GLOW_MASK_128[:, :, None] * (col_arr * inten), 0, 255).astype(np.uint8)
        g_big = cv2.resize(g128, (gw, gh), interpolation=cv2.INTER_LINEAR)
        _glow_sprite_cache[skey] = g_big

    sub = g_big[fy1 - sy1:fy2 - sy1, fx1 - sx1:fx2 - sx1]
    roi = canvas[fy1:fy2, fx1:fx2]
    cv2.add(roi, sub, dst=roi)

class _ExplicitCamAction(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        setattr(namespace, self.dest, values)
        setattr(namespace, "cam_explicit", True)

def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="AR Music Gesture Player")
    parser.set_defaults(cam_explicit=False)
    parser.add_argument("--cam", type=int, default=0, action=_ExplicitCamAction, help="Indeks perangkat kamera (default: config.json / 0)")
    return parser.parse_args(argv)

def resolve_startup_cam_index(cli_args_obj, user_cfg):
    """Prioritaskan flag --cam eksplisit di atas nilai config.json."""
    if getattr(cli_args_obj, "cam_explicit", False):
        try:
            return max(0, int(cli_args_obj.cam))
        except (TypeError, ValueError):
            return 0
    try:
        return max(0, int((user_cfg or {}).get("cam_index", 0)))
    except (TypeError, ValueError):
        return 0

def extract_accent_color(bgr_img):
    """Ekstrak warna aksen dominan kuat namun elegan dari sampul (32x32 HSV, fallback putih jika B&W)."""
    if bgr_img is None or getattr(bgr_img, "size", 0) == 0:
        return DEFAULT_ACCENT_BGR
    small = cv2.resize(bgr_img, (32, 32), interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
    h_ch = hsv[:, :, 0].astype(np.float32)
    s_ch = hsv[:, :, 1].astype(np.float32)
    v_ch = hsv[:, :, 2].astype(np.float32)

    valid = (v_ch >= 45.0) & (s_ch >= 42.0)
    if int(np.count_nonzero(valid)) < 10:
        return DEFAULT_ACCENT_BGR

    vh = h_ch[valid]
    vs = s_ch[valid]
    vv = v_ch[valid]
    weights = ((vs / 255.0) ** 1.4) * (vv / 255.0) + 0.05
    bins = np.clip((vh / 15.0).astype(np.int32), 0, 11)
    best_bin = 0
    best_w = -1.0
    for b_idx in range(12):
        bw = float(np.sum(weights[bins == b_idx]))
        if bw > best_w:
            best_w = bw
            best_bin = b_idx

    sel = (bins == best_bin)
    w_sel = weights[sel]
    w_sum = max(1e-6, float(np.sum(w_sel)))
    mean_h = float(np.sum(vh[sel] * w_sel) / w_sum)
    mean_s = float(np.sum(vs[sel] * w_sel) / w_sum)
    mean_v = float(np.sum(vv[sel] * w_sel) / w_sum)

    # Boost warna jenuh secukupnya agar kontras di UI gelap tanpa menjadi neon menyilaukan
    adj_h = int(round(max(0.0, min(179.0, mean_h))))
    adj_s = int(round(max(125.0, min(215.0, mean_s * 1.05 + 42.0))))
    adj_v = int(round(max(195.0, min(248.0, max(mean_v, 195.0)))))
    hsv_px = np.uint8([[[adj_h, adj_s, adj_v]]])
    bgr_px = cv2.cvtColor(hsv_px, cv2.COLOR_HSV2BGR)[0, 0]
    return (int(bgr_px[0]), int(bgr_px[1]), int(bgr_px[2]))

def get_cached_accent_color(url, bgr_img=None):
    """Ambil/cache warna aksen sekali per sampul unik (zero per-frame overhead)."""
    key = _norm_cover_key(url) or (url or "")
    if key and key in _accent_cache:
        return _accent_cache[key]
    if bgr_img is None and url:
        bgr_img = cover_cache.get(url)
    if bgr_img is None:
        return DEFAULT_ACCENT_BGR
    accent = extract_accent_color(bgr_img)
    if key:
        if len(_accent_cache) > 128:
            _accent_cache.clear()
        _accent_cache[key] = accent
    return accent

pending_track_switch_until = 0.0
carousel_manual_lock_until = 0.0
prev_track_sig = ("", "", "")
now_playing_seq = 0

def format_time_sec(seconds):
    if seconds is None or not math.isfinite(seconds) or seconds < 0:
        return "0:00"
    total = int(seconds)
    hrs = total // 3600
    mins = (total % 3600) // 60
    secs = total % 60
    if hrs > 0:
        return f"{hrs}:{mins:02d}:{secs:02d}"
    return f"{mins}:{secs:02d}"

def parse_time_str(s):
    if not s:
        return 0.0
    clean = str(s).strip().lstrip("-−")
    parts = clean.split(":")
    if len(parts) not in (2, 3):
        return 0.0
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        return 0.0
    if len(nums) == 2:
        return float(nums[0] * 60 + nums[1])
    return float(nums[0] * 3600 + nums[1] * 60 + nums[2])

def _norm_cover_key(url):
    if not url:
        return ""
    s = str(url).split("#")[0].split("?")[0]
    s = re.sub(r"-(?:t\d{2,4}x\d{2,4}|large|badge|small|tiny|mini|crop|original)(?=\.[a-z0-9]+$|$)", "", s, flags=re.IGNORECASE)
    s = re.sub(r"=[whs]\d+[^/]*$", "", s, flags=re.IGNORECASE)
    s = re.sub(r"([/_-])\d{2,4}x\d{2,4}[a-z0-9-]*", r"\1", s, flags=re.IGNORECASE)
    s = re.sub(r"/[wh]_\d+[^/]*", "", s, flags=re.IGNORECASE)
    return s.lower()

def make_track_sig(title="", artist="", cover_url=""):
    return (
        (title or "").strip().lower(),
        (artist or "").strip().lower(),
        _norm_cover_key(cover_url or ""),
    )

def item_matches_now_playing(item, info):
    """Cek apakah item kartu Carousel benar-benar cocok dengan payload now_playing saat ini."""
    if not item or not info:
        return False
    item_url = _norm_cover_key(item.get("cover", ""))
    np_url = _norm_cover_key(info.get("cover_url", ""))
    if item_url and np_url and item_url == np_url:
        return True
    item_t = (item.get("title", "") or "").strip().lower()
    np_t = (info.get("title", "") or "").strip().lower()
    if not item_t or not np_t or item_t != np_t:
        return False
    item_a = (item.get("artist", "") or "").strip().lower()
    np_a = (info.get("artist", "") or "").strip().lower()
    if item_a and np_a:
        return item_a == np_a or item_a in np_a or np_a in item_a
    return True

def make_play_grid_payload(idx, item=None):
    payload = {"index": idx}
    if item:
        if item.get("id"):
            payload["id"] = item["id"]
        if item.get("cover"):
            payload["cover"] = item["cover"]
        if item.get("title"):
            payload["title"] = item["title"]
    return payload

def find_matching_grid_index(info, items):
    """Cocokkan payload now_playing ke index item di grid_items berdasarkan cover URL atau judul."""
    if not items or not info:
        return -1
    np_url = _norm_cover_key(info.get("cover_url", ""))
    np_title = (info.get("title", "") or "").strip().lower()
    if np_url:
        for i, item in enumerate(items):
            if _norm_cover_key(item.get("cover", "")) == np_url:
                return i
    if np_title:
        for i, item in enumerate(items):
            if (item.get("title", "") or "").strip().lower() == np_title:
                return i
    return -1

def begin_track_switch(now_ts):
    """Kunci snap-back 3.5s & reset progres sementara saat ganti lagu agar metadata/waktu lama tidak bocor."""
    global pending_track_switch_until, carousel_manual_lock_until, prev_track_sig
    if now_ts >= carousel_manual_lock_until or prev_track_sig == ("", "", ""):
        prev_track_sig = make_track_sig(
            now_playing.get("title", ""),
            now_playing.get("artist", ""),
            now_playing.get("cover_url", ""),
        )
    carousel_manual_lock_until = now_ts + 3.5
    pending_track_switch_until = carousel_manual_lock_until
    now_playing["progress"] = 0.0
    now_playing["current_sec"] = 0.0
    now_playing["duration_sec"] = 0.0
    now_playing["current_str"] = "0:00"
    now_playing["duration_str"] = "--:--"
    now_playing["last_progress_sync_time"] = now_ts
    now_playing["live_lyric"] = ""
    ui_anim["display_progress"] = 0.0
    ui_anim["display_current_sec"] = 0.0

def apply_now_playing_payload(data, now_ts=None):
    """Terapkan payload now_playing secara atomik; tolak payload lagu lama selama manual lock aktif."""
    global pending_track_switch_until, carousel_manual_lock_until, prev_track_sig, now_playing_seq
    ts = time.time() if now_ts is None else now_ts
    new_title = (data.get("title") or "Unknown").strip()
    new_artist = (data.get("artist") or "").strip()
    new_url = data.get("cover", "") or ""
    try:
        raw_progress = float(data.get("progress", 0.0))
    except (TypeError, ValueError):
        raw_progress = 0.0
    clamped_prog = max(0.0, min(1.0, raw_progress))

    incoming_sig = make_track_sig(new_title, new_artist, new_url)
    if ts < carousel_manual_lock_until and incoming_sig == prev_track_sig:
        return False, ""

    if incoming_sig != prev_track_sig:
        carousel_manual_lock_until = 0.0
        pending_track_switch_until = 0.0
        prev_track_sig = ("", "", "")

    try:
        raw_cur_sec = float(data["currentSec"]) if "currentSec" in data and data["currentSec"] is not None else parse_time_str(data.get("currentStr", ""))
    except (TypeError, ValueError):
        raw_cur_sec = parse_time_str(data.get("currentStr", ""))
    try:
        raw_dur_sec = float(data["durationSec"]) if "durationSec" in data and data["durationSec"] is not None else parse_time_str(data.get("durationStr", ""))
    except (TypeError, ValueError):
        raw_dur_sec = parse_time_str(data.get("durationStr", ""))

    cur_sec = max(0.0, raw_cur_sec) if math.isfinite(raw_cur_sec) else 0.0
    dur_sec = max(0.0, raw_dur_sec) if math.isfinite(raw_dur_sec) else 0.0
    if dur_sec > 0.0 and cur_sec > dur_sec:
        cur_sec = dur_sec

    if data.get("platform"):
        now_playing["platform"] = str(data["platform"]).strip().upper()
    prev_np_sig = make_track_sig(now_playing["title"], now_playing["artist"], now_playing["cover_url"])
    now_playing["title"] = new_title
    now_playing["artist"] = new_artist
    now_playing["is_playing"] = bool(data.get("isPlaying", False))
    now_playing["progress"] = clamped_prog
    now_playing["current_sec"] = cur_sec
    now_playing["duration_sec"] = dur_sec
    now_playing["current_str"] = data.get("currentStr") or format_time_sec(cur_sec)
    now_playing["duration_str"] = data.get("durationStr") or (format_time_sec(dur_sec) if dur_sec > 0 else "--:--")
    now_playing["last_progress_sync_time"] = ts
    now_playing["live_lyric"] = str(data.get("live_lyric") or "").strip()[:160]

    url_to_download = ""
    if new_url and new_url != now_playing["cover_url"]:
        now_playing["cover_url"] = new_url
        url_to_download = new_url
        if new_url in cover_cache:
            ui_anim["target_accent_bgr"] = get_cached_accent_color(new_url, cover_cache[new_url])
            ui_anim["_last_accent_url"] = new_url
        else:
            ui_anim["target_accent_bgr"] = DEFAULT_ACCENT_BGR
            ui_anim["_last_accent_url"] = ""

    if incoming_sig != prev_np_sig:
        now_playing_seq += 1
        ui_anim["display_current_sec"] = cur_sec
        ui_anim["display_progress"] = clamped_prog
    return True, url_to_download

def apply_grid_items_payload(items):
    """Bekukan snapshot grid_items saat user di Wall/Carousel kecuali ada request_grid eksplisit."""
    global grid_items, grid_request_pending
    if view_mode != "player" and not grid_request_pending:
        return False
    grid_items = list(items[:MAX_GRID_ITEMS])
    grid_request_pending = False
    return True

def download_image(url, target_key=None):
    if not url:
        return
    if url in cover_cache:
        if target_key == "now_playing":
            now_playing["cover_img"] = cv2.resize(cover_cache[url], (144, 144), interpolation=cv2.INTER_AREA)
            ui_anim["target_accent_bgr"] = get_cached_accent_color(url, cover_cache[url])
            ui_anim["_last_accent_url"] = url
        return
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            arr = np.asarray(bytearray(resp.read()), dtype=np.uint8)
            img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
            if img is not None:
                cover_cache[url] = img
                if target_key == "now_playing":
                    now_playing["cover_img"] = cv2.resize(img, (144, 144), interpolation=cv2.INTER_AREA)
                    ui_anim["target_accent_bgr"] = get_cached_accent_color(url, img)
                    ui_anim["_last_accent_url"] = url
    except Exception as e:
        print(f"[COVER] Gagal memuat gambar: {e}")

# --- 2. WEBSOCKET SERVER ---
connected_clients = set()
ws_loop = asyncio.new_event_loop()

async def ws_handler(websocket):
    connected_clients.add(websocket)
    print("[WS] Browser terhubung!")
    try:
        await websocket.send(json.dumps({"action": "request_sync"}))
        async for message in websocket:
            data = json.loads(message)
            msg_type = data.get("type")

            if msg_type == "now_playing":
                accepted, dl_url = apply_now_playing_payload(data)
                if accepted:
                    if dl_url:
                        threading.Thread(target=download_image, args=(dl_url, "now_playing"), daemon=True).start()
                    if "lyrics_manager" in globals() and lyrics_manager is not None:
                        lyrics_manager.request_track(now_playing.get("artist", ""), now_playing.get("title", ""))

            elif msg_type == "grid_items":
                if apply_grid_items_payload(data.get("items", [])):
                    print(f"[WS] Menerima {len(grid_items)} kartu album untuk AR Wall.")
                    for item in grid_items:
                        url = item.get("cover", "")
                        if url and url not in cover_cache:
                            threading.Thread(target=download_image, args=(url,), daemon=True).start()

            elif msg_type == "status":
                if data.get("platform"):
                    now_playing["platform"] = str(data["platform"]).strip().upper()

            elif msg_type == "play_result":
                print(f"[WS] play_result: ok={data.get('ok')} method={data.get('method')} title={data.get('title')!r}")
    except websockets.exceptions.ConnectionClosed:
        pass
    finally:
        connected_clients.discard(websocket)
        print("[WS] Browser terputus.")

def start_ws_server():
    asyncio.set_event_loop(ws_loop)
    async def runner():
        async with websockets.serve(ws_handler, "localhost", 8765):
            print("[WS] Server aktif di ws://localhost:8765")
            await asyncio.Future()
    ws_loop.run_until_complete(runner())

def send_command(action, extra=None):
    if not connected_clients:
        return
    payload = {"action": action}
    if extra:
        payload.update(extra)
    msg = json.dumps(payload)
    for client in list(connected_clients):
        asyncio.run_coroutine_threadsafe(client.send(msg), ws_loop)
    print(f"[GESTURE] Kirim: {payload}")

threading.Thread(target=start_ws_server, daemon=True).start()

# --- 3. FUNGSI DETEKSI GESTUR ---
def is_peace_sign(hand):
    """Deteksi pose 2 jari V-sign (longgar untuk V lebar, tetap anti-bentrok dengan Pistol & 3-Jari)."""
    wrist = hand[0]
    idx_tip_d = math.hypot(hand[8].x - wrist.x, hand[8].y - wrist.y)
    idx_pip_d = math.hypot(hand[6].x - wrist.x, hand[6].y - wrist.y)
    index_up = (
        hand[8].y < hand[6].y
        and (hand[5].y - hand[8].y) > 0.05
        and idx_tip_d > idx_pip_d * 1.05
        and abs(hand[8].y - hand[5].y) > abs(hand[8].x - hand[5].x) * 0.65
    )

    mid_tip_d = math.hypot(hand[12].x - wrist.x, hand[12].y - wrist.y)
    mid_pip_d = math.hypot(hand[10].x - wrist.x, hand[10].y - wrist.y)
    middle_up = (
        hand[12].y < hand[10].y
        and (hand[9].y - hand[12].y) > 0.05
        and mid_tip_d > mid_pip_d * 1.05
        and abs(hand[12].y - hand[9].y) > abs(hand[12].x - hand[9].x) * 0.65
    )

    ring_tip_d = math.hypot(hand[16].x - wrist.x, hand[16].y - wrist.y)
    ring_pip_d = math.hypot(hand[14].x - wrist.x, hand[14].y - wrist.y)
    ring_curled = ring_tip_d < ring_pip_d * 1.10 or hand[16].y > hand[14].y - 0.015

    pinky_tip_d = math.hypot(hand[20].x - wrist.x, hand[20].y - wrist.y)
    pinky_pip_d = math.hypot(hand[18].x - wrist.x, hand[18].y - wrist.y)
    pinky_curled = pinky_tip_d < pinky_pip_d * 1.10 or hand[20].y > hand[18].y - 0.015

    pinch_dist = math.hypot(hand[4].x - hand[8].x, hand[4].y - hand[8].y)
    return index_up and middle_up and ring_curled and pinky_curled and pinch_dist > 0.08

def is_fist(hand):
    """Deteksi kepalan tangan: ujung 4 jari lebih dekat ke pergelangan dibanding sendi tengahnya."""
    wrist = hand[0]
    for tip_idx, pip_idx in ((8, 6), (12, 10), (16, 14), (20, 18)):
        tip_dist = math.hypot(hand[tip_idx].x - wrist.x, hand[tip_idx].y - wrist.y)
        pip_dist = math.hypot(hand[pip_idx].x - wrist.x, hand[pip_idx].y - wrist.y)
        if tip_dist >= pip_dist:
            return False
    return True

def is_three_finger_pause(hand):
    """Pose 3 jari (W/Westside): telunjuk, tengah, kelingking lurus ke atas; manis ditekuk; ibu jari terlipat ke telapak."""
    wrist = hand[0]
    for tip_idx, pip_idx in ((8, 6), (12, 10), (20, 18)):
        tip, pip = hand[tip_idx], hand[pip_idx]
        if tip.y >= pip.y:
            return False
        if math.hypot(tip.x - wrist.x, tip.y - wrist.y) <= math.hypot(pip.x - wrist.x, pip.y - wrist.y):
            return False

    ring_tip_d = math.hypot(hand[16].x - wrist.x, hand[16].y - wrist.y)
    ring_pip_d = math.hypot(hand[14].x - wrist.x, hand[14].y - wrist.y)
    if not (ring_tip_d < ring_pip_d or hand[16].y > hand[14].y):
        return False

    palm_len = max(0.05, math.hypot(hand[9].x - wrist.x, hand[9].y - wrist.y))
    thumb_to_palm = min(
        math.hypot(hand[4].x - hand[k].x, hand[4].y - hand[k].y)
        for k in (9, 13, 14, 16)
    )
    return thumb_to_palm < palm_len * 0.58

def get_pistol_direction(hand):
    """Deteksi gestur pistol horizontal (1 atau 2 jari) -> 'right', 'left', atau None."""
    wrist = hand[0]
    for tip_idx, pip_idx in ((16, 14), (20, 18)):
        if math.hypot(hand[tip_idx].x - wrist.x, hand[tip_idx].y - wrist.y) >= math.hypot(hand[pip_idx].x - wrist.x, hand[pip_idx].y - wrist.y):
            return None

    if not (hand[4].y < hand[3].y and hand[4].y < hand[5].y and (hand[5].y - hand[4].y) > 0.04):
        return None

    dx = hand[8].x - hand[5].x
    dy = hand[8].y - hand[5].y
    if abs(dx) <= 0.08 or abs(dx) <= abs(dy) * 1.4:
        return None
    if math.hypot(hand[8].x - wrist.x, hand[8].y - wrist.y) <= math.hypot(hand[6].x - wrist.x, hand[6].y - wrist.y):
        return None

    mid_tip_dist = math.hypot(hand[12].x - wrist.x, hand[12].y - wrist.y)
    mid_pip_dist = math.hypot(hand[10].x - wrist.x, hand[10].y - wrist.y)
    mdx = hand[12].x - hand[9].x
    mdy = hand[12].y - hand[9].y
    middle_curled = mid_tip_dist < mid_pip_dist
    middle_same_horiz = (
        mid_tip_dist > mid_pip_dist
        and (mdx * dx) > 0
        and abs(mdx) > 0.06
        and abs(mdx) > abs(mdy) * 1.2
    )
    if not (middle_curled or middle_same_horiz):
        return None

    return "right" if dx > 0 else "left"

def is_open_palm(hand):
    """Deteksi telapak terbuka (5 jari lurus, ibu jari terentang)."""
    wrist = hand[0]
    for tip_idx, pip_idx in ((8, 6), (12, 10), (16, 14), (20, 18)):
        tip, pip = hand[tip_idx], hand[pip_idx]
        if tip.y >= pip.y:
            return False
        tip_dist = math.hypot(tip.x - wrist.x, tip.y - wrist.y)
        pip_dist = math.hypot(pip.x - wrist.x, pip.y - wrist.y)
        if tip_dist <= pip_dist:
            return False
    return math.hypot(hand[4].x - hand[5].x, hand[4].y - hand[5].y) > 0.06

def is_pointing_pose(hand):
    """Pose 1 jari menunjuk: telunjuk (8) lurus terbuka; tengah (12), manis (16), kelingking (20) ditekuk."""
    wrist = hand[0]
    palm_len = max(0.05, math.hypot(hand[9].x - wrist.x, hand[9].y - wrist.y))
    if math.hypot(hand[8].x - wrist.x, hand[8].y - wrist.y) <= math.hypot(hand[6].x - wrist.x, hand[6].y - wrist.y):
        return False
    if math.hypot(hand[8].x - hand[5].x, hand[8].y - hand[5].y) <= palm_len * 0.42:
        return False
    for tip_idx, pip_idx in ((12, 10), (16, 14), (20, 18)):
        tip_d = math.hypot(hand[tip_idx].x - wrist.x, hand[tip_idx].y - wrist.y)
        pip_d = math.hypot(hand[pip_idx].x - wrist.x, hand[pip_idx].y - wrist.y)
        if tip_d > pip_d * 1.05:
            return False
    return True

def _ray_hits_rect(ox, oy, dx, dy, rect):
    """Cek apakah sinar dari (ox, oy) searah (dx, dy) (t >= 0.5) memotong kotak (x1, y1, x2, y2)."""
    if rect is None:
        return None
    x1, y1, x2, y2 = rect
    tmin, tmax = 0.5, float("inf")
    for o, d, lo, hi in ((ox, dx, x1, x2), (oy, dy, y1, y2)):
        if abs(d) < 1e-6:
            if o < lo or o > hi:
                return None
        else:
            t1 = (lo - o) / d
            t2 = (hi - o) / d
            if t1 > t2:
                t1, t2 = t2, t1
            tmin = max(tmin, t1)
            tmax = min(tmax, t2)
            if tmin > tmax:
                return None
    return tmin

def get_carousel_side_rects(frame_w, frame_h):
    """Hitung kotak sampul kiri dan kanan Carousel agar konsisten antara deteksi tunjuk dan render."""
    ui_scale = max(0.65, frame_h / 720.0)
    center_size = _sc(340, ui_scale)
    side_size = max(24, (int(round(center_size * 0.54)) + 2) & ~3)
    slot_step = int(round(frame_w * 0.34))
    cy = int(round(frame_h * 0.43))
    lx = int(round(frame_w * 0.5 - slot_step)) - side_size // 2
    rx = int(round(frame_w * 0.5 + slot_step)) - side_size // 2
    ty = cy - side_size // 2
    return (lx, ty, lx + side_size, ty + side_size), (rx, ty, rx + side_size, ty + side_size)

def get_carousel_point_target(hand, left_rect, right_rect, frame_w, frame_h):
    """Deteksi apakah telunjuk menunjuk album kiri ('left'), kanan ('right'), atau None."""
    if not is_pointing_pose(hand):
        return None
    ui_scale = max(0.65, frame_h / 720.0)
    pad = max(30, _sc(40, ui_scale))

    def _expand(r):
        return (r[0] - pad, r[1] - pad, r[2] + pad, r[3] + pad) if r is not None else None

    l_exp = _expand(left_rect)
    r_exp = _expand(right_rect)
    tx, ty = hand[8].x * frame_w, hand[8].y * frame_h
    bx, by = hand[5].x * frame_w, hand[5].y * frame_h

    # 1. Ujung telunjuk berada langsung di dalam kotak kiri/kanan (dengan margin padding)
    if l_exp and l_exp[0] <= tx <= l_exp[2] and l_exp[1] <= ty <= l_exp[3]:
        return "left"
    if r_exp and r_exp[0] <= tx <= r_exp[2] and r_exp[1] <= ty <= r_exp[3]:
        return "right"

    # 2. Proyeksi ray vektor jari (hand[5] -> hand[8]) memotong kotak kiri/kanan
    vx, vy = tx - bx, ty - by
    hit_l = _ray_hits_rect(bx, by, vx, vy, l_exp)
    hit_r = _ray_hits_rect(bx, by, vx, vy, r_exp)
    if hit_l is not None and (hit_r is None or hit_l <= hit_r):
        return "left"
    if hit_r is not None:
        return "right"

    # 3. Fallback arah miring jari dari bawah layar
    dx_norm = hand[8].x - hand[5].x
    if hand[8].x > 0.56 and dx_norm > 0.025:
        return "right"
    if hand[8].x < 0.44 and dx_norm < -0.025:
        return "left"
    return None

# --- 3B. HELPER HIGH-DPI, ANIMASI, TIPOGRAFI, & SPATIAL AR UI ---
def get_screen_size():
    if os.name == "nt":
        try:
            sw = int(ctypes.windll.user32.GetSystemMetrics(0))
            sh = int(ctypes.windll.user32.GetSystemMetrics(1))
            if sw >= 640 and sh >= 360:
                return sw, sh
        except Exception:
            pass
    return 1920, 1080

def get_canvas_size(is_fs):
    """Tentukan resolusi kanvas render native sesuai mode fullscreen / maximize / windowed."""
    if is_fs:
        return get_screen_size()
    try:
        _, _, ww, wh = cv2.getWindowImageRect(WINDOW_NAME)
        if ww > TARGET_W + 40 or wh > TARGET_H + 40:
            return max(TARGET_W, int(ww)), max(TARGET_H, int(wh))
    except Exception:
        pass
    return TARGET_W, TARGET_H

def fit_frame_16_9(frame, target_w=TARGET_W, target_h=TARGET_H):
    """Center-crop sesuai rasio kanvas target lalu resize halus (native High-DPI)."""
    fh, fw = frame.shape[:2]
    if fw == target_w and fh == target_h:
        return frame
    target_aspect = target_w / max(1, target_h)
    cur_aspect = fw / max(1, fh)
    if cur_aspect > target_aspect + 1e-3:
        new_w = max(1, int(round(fh * target_aspect)))
        x0 = (fw - new_w) // 2
        cropped = frame[:, x0:x0 + new_w]
    elif cur_aspect < target_aspect - 1e-3:
        new_h = max(1, int(round(fw / target_aspect)))
        y0 = (fh - new_h) // 2
        cropped = frame[y0:y0 + new_h, :]
    else:
        cropped = frame
    interp = cv2.INTER_AREA if cropped.shape[1] > target_w else cv2.INTER_LINEAR
    return cv2.resize(cropped, (target_w, target_h), interpolation=interp)

def prepare_canvas_frame(raw_frame, frame_id, canvas_w, canvas_h, dim_alpha=1.0, tint_bgr=None, tint_strength=0.0):
    """Cache frame kamera 1080p ter-upscale, peredupan, & subtle tint di 720p agar loop 60 FPS ringan."""
    dim_q = max(40, min(100, int(round(dim_alpha * 100))))
    t_s = max(0.0, min(0.12, float(tint_strength))) if tint_bgr is not None else 0.0
    tint_key = (int(tint_bgr[0]) >> 3, int(tint_bgr[1]) >> 3, int(tint_bgr[2]) >> 3, int(round(t_s * 100))) if t_s > 0.005 else None
    src_shape = getattr(raw_frame, "shape", None)
    if (
        frame_id != _canvas_cache["frame_id"]
        or (canvas_w, canvas_h) != _canvas_cache["size"]
        or dim_q != _canvas_cache["dim_q"]
        or src_shape != _canvas_cache.get("src_shape")
        or tint_key != _canvas_cache.get("tint_key")
        or _canvas_cache["base"] is None
    ):
        eff_alpha = (dim_q / 100.0) * (1.0 - t_s if tint_key is not None else 1.0)
        if eff_alpha < 0.999:
            src = cv2.convertScaleAbs(raw_frame, alpha=eff_alpha, beta=0)
        elif tint_key is not None:
            src = raw_frame.copy()
        else:
            src = raw_frame
        if tint_key is not None:
            cv2.add(src, (float(tint_bgr[0]) * t_s, float(tint_bgr[1]) * t_s, float(tint_bgr[2]) * t_s, 0.0), dst=src)
        base = fit_frame_16_9(src, canvas_w, canvas_h)
        _canvas_cache["frame_id"] = frame_id
        _canvas_cache["size"] = (canvas_w, canvas_h)
        _canvas_cache["dim_q"] = dim_q
        _canvas_cache["src_shape"] = src_shape
        _canvas_cache["tint_key"] = tint_key
        _canvas_cache["base"] = base
        if _canvas_cache["out"] is None or _canvas_cache["out"].shape != base.shape:
            _canvas_cache["out"] = np.empty_like(base)
    elif _canvas_cache["out"] is None or _canvas_cache["out"].shape != _canvas_cache["base"].shape:
        _canvas_cache["out"] = np.empty_like(_canvas_cache["base"])
    np.copyto(_canvas_cache["out"], _canvas_cache["base"])
    return _canvas_cache["out"]

def reset_canvas_cache():
    """Reset cache frame kanvas saat perpindahan kamera agar perbedaan resolusi aman."""
    _canvas_cache["frame_id"] = -1
    _canvas_cache["size"] = (0, 0)
    _canvas_cache["dim_q"] = -1
    _canvas_cache["src_shape"] = None
    _canvas_cache["tint_key"] = None
    _canvas_cache["base"] = None
    _canvas_cache["out"] = None

def exp_smooth(current, target, speed, dt):
    t = 1.0 - math.exp(-speed * dt)
    return current + (target - current) * t

def ease_out_cubic(x):
    x = max(0.0, min(1.0, x))
    return 1.0 - (1.0 - x) ** 3

def _sc(val, ui_scale):
    return max(1, int(round(val * ui_scale)))

def _needs_cjk_font(text):
    """Deteksi karakter non-Latin / CJK agar tidak merender kotak □□□□□ di Segoe UI."""
    return bool(text) and any(ord(ch) > 0x024F for ch in text)

def _get_font(size, semibold=False, mono=False, italic=False, text=""):
    if not HAS_PIL:
        return None
    size = max(8, int(round(size)))
    fonts_dir = r"C:\Windows\Fonts"

    if _needs_cjk_font(text):
        cjk_key = (size, bool(semibold))
        if cjk_key in _cjk_font_cache:
            return _cjk_font_cache[cjk_key]
        cjk_candidates = (
            ("msyhbd.ttc", "msyh.ttc", "YuGothB.ttc", "YuGothM.ttc", "malgunbd.ttf", "malgun.ttf", "simsun.ttc", "ARIALUNI.TTF", "arialuni.ttf")
            if semibold else
            ("msyh.ttc", "YuGothM.ttc", "malgun.ttf", "simsun.ttc", "ARIALUNI.TTF", "arialuni.ttf")
        )
        font = None
        for name in cjk_candidates:
            path = os.path.join(fonts_dir, name)
            if os.path.exists(path):
                try:
                    font = ImageFont.truetype(path, size)
                    break
                except Exception:
                    pass
        if font is not None:
            _cjk_font_cache[cjk_key] = font
            return font

    key = (size, semibold, mono, italic)
    if key in _font_cache:
        return _font_cache[key]
    if mono:
        candidates = ("consola.ttf", "lucon.ttf", "cour.ttf", "segoeui.ttf")
    elif italic:
        candidates = ("segoeuii.ttf", "ariali.ttf", "segoeui.ttf")
    elif semibold:
        candidates = ("seguisb.ttf", "segoeuib.ttf", "arialbd.ttf")
    else:
        candidates = ("segoeui.ttf", "seguisb.ttf", "arial.ttf")
    font = None
    for name in candidates:
        path = os.path.join(fonts_dir, name)
        if os.path.exists(path):
            try:
                font = ImageFont.truetype(path, size)
                break
            except Exception:
                pass
    if font is None:
        font = ImageFont.load_default()
    _font_cache[key] = font
    return font

def _render_text_patch(text, size, semibold, color_bgr, mono=False, italic=False):
    size = max(8, int(round(size)))
    key = (text, size, semibold, mono, italic, color_bgr)
    if key in _text_cache:
        return _text_cache[key]
    if len(_text_cache) > 280:
        _text_cache.clear()
    font = _get_font(size, semibold, mono=mono, italic=italic, text=text)
    bbox = font.getbbox(text)
    tw = max(1, int(math.ceil(bbox[2] - bbox[0])) + 4)
    th = max(1, int(math.ceil(bbox[3] - bbox[1])) + 4)
    rgba = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    draw = ImageDraw.Draw(rgba)
    b, g, r = color_bgr
    draw.text((-bbox[0] + 2, -bbox[1] + 2), text, font=font, fill=(r, g, b, 255))
    arr = np.asarray(rgba)
    bgr_f32 = arr[:, :, [2, 1, 0]].astype(np.float32)
    alpha = arr[:, :, 3:4].astype(np.float32) / 255.0
    _text_cache[key] = (bgr_f32, alpha)
    return bgr_f32, alpha

def measure_text(text, size=15, semibold=False, mono=False, italic=False):
    if not text:
        return 0, int(size)
    size = max(8, int(round(size)))
    key = (text, size, semibold, mono, italic)
    cached = _measure_cache.get(key)
    if cached is not None:
        return cached
    if len(_measure_cache) > 512:
        _measure_cache.clear()
    if HAS_PIL:
        font = _get_font(size, semibold, mono=mono, italic=italic, text=text)
        bbox = font.getbbox(text)
        res = (max(1, int(math.ceil(bbox[2] - bbox[0]))), max(1, int(math.ceil(bbox[3] - bbox[1]))))
    else:
        font_face = cv2.FONT_HERSHEY_PLAIN if mono else cv2.FONT_HERSHEY_SIMPLEX
        scale = (0.68 * size / 10.0) if mono else max(0.35, size / 28.0)
        (tw, th), _ = cv2.getTextSize(text, font_face, scale, 1 if mono else (2 if semibold else 1))
        res = (tw, th)
    _measure_cache[key] = res
    return res

def truncate_text(text, max_px, size=15, semibold=False, italic=False):
    if not text:
        return ""
    if measure_text(text, size, semibold, italic=italic)[0] <= max_px:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if measure_text(text[:mid] + "...", size, semibold, italic=italic)[0] <= max_px:
            lo = mid
        else:
            hi = mid - 1
    return (text[:lo].rstrip() + "...") if lo > 0 else "..."

def draw_text(frame, text, x, y, size=15, color=(255, 255, 255), semibold=False, alpha=1.0, align="left", shadow=False, mono=False, italic=False):
    """Gambar teks tajam native High-DPI dengan PIL (Segoe UI / Consolas) + cache, fallback OpenCV."""
    if not text or alpha <= 0.02:
        return 0, 0
    size = max(8, int(round(size)))
    if shadow:
        draw_text(frame, text, x, y + 1, size=size, color=(0, 0, 0), semibold=semibold, alpha=alpha * 0.55, align=align, shadow=False, mono=mono, italic=italic)

    h, w = frame.shape[:2]
    if HAS_PIL:
        patch, p_alpha = _render_text_patch(text, size, semibold, color, mono=mono, italic=italic)
        ph, pw = patch.shape[:2]
        if align == "center":
            x1 = int(x - pw // 2)
        elif align == "right":
            x1 = int(x - pw)
        else:
            x1 = int(x)
        y1 = int(y)
        fx1, fy1 = max(0, x1), max(0, y1)
        fx2, fy2 = min(w, x1 + pw), min(h, y1 + ph)
        if fx1 < fx2 and fy1 < fy2:
            px1, py1 = fx1 - x1, fy1 - y1
            px2, py2 = px1 + (fx2 - fx1), py1 + (fy2 - fy1)
            a = p_alpha[py1:py2, px1:px2] * alpha
            roi = frame[fy1:fy2, fx1:fx2].astype(np.float32)
            blended = roi * (1.0 - a) + patch[py1:py2, px1:px2] * a
            frame[fy1:fy2, fx1:fx2] = blended.astype(np.uint8)
        return pw, ph

    if mono:
        font_face = cv2.FONT_HERSHEY_PLAIN
        scale = 0.68 * size / 10.0
        thick = 1
    else:
        font_face = cv2.FONT_HERSHEY_SIMPLEX
        scale = max(0.35, size / 28.0)
        thick = 2 if semibold else 1
    (tw, th), _ = cv2.getTextSize(text, font_face, scale, thick)
    tx = int(x - tw // 2) if align == "center" else (int(x - tw) if align == "right" else int(x))
    ty = int(y + th)
    if alpha >= 0.95:
        cv2.putText(frame, text, (tx, ty), font_face, scale, color, thick, cv2.LINE_AA)
    else:
        overlay = frame.copy()
        cv2.putText(overlay, text, (tx, ty), font_face, scale, color, thick, cv2.LINE_AA)
        cv2.addWeighted(overlay, alpha, frame, 1.0 - alpha, 0, frame)
    return tw, th

def _get_rounded_mask(pw, ph, radius):
    r = max(0, min(int(radius), pw // 2, ph // 2))
    key = (pw, ph, r)
    if key in _mask_cache:
        return _mask_cache[key]
    if len(_mask_cache) > 160:
        _mask_cache.clear()

    if HAS_PIL:
        ss = 2
        img_fill = Image.new("L", (pw * ss, ph * ss), 0)
        ImageDraw.Draw(img_fill).rounded_rectangle(
            [0, 0, pw * ss - 1, ph * ss - 1], radius=r * ss, fill=255
        )
        fill = np.asarray(img_fill.resize((pw, ph), Image.LANCZOS), dtype=np.float32) / 255.0

        img_border = Image.new("L", (pw * ss, ph * ss), 0)
        ImageDraw.Draw(img_border).rounded_rectangle(
            [0, 0, pw * ss - 1, ph * ss - 1], radius=r * ss, outline=255, width=ss
        )
        border = np.asarray(img_border.resize((pw, ph), Image.LANCZOS), dtype=np.float32) / 255.0
    else:
        fill_u8 = np.zeros((ph, pw), dtype=np.uint8)
        if r > 0:
            cv2.rectangle(fill_u8, (r, 0), (pw - r - 1, ph - 1), 255, -1)
            cv2.rectangle(fill_u8, (0, r), (pw - 1, ph - r - 1), 255, -1)
            for cx, cy in ((r, r), (pw - r - 1, r), (r, ph - r - 1), (pw - r - 1, ph - r - 1)):
                cv2.circle(fill_u8, (cx, cy), r, 255, -1, cv2.LINE_AA)
        else:
            fill_u8[:] = 255
        fill = fill_u8.astype(np.float32) / 255.0
        eroded = cv2.erode(fill_u8, np.ones((3, 3), np.uint8), iterations=1)
        border = np.clip(fill_u8.astype(np.float32) - eroded.astype(np.float32), 0, 255) / 255.0

    pair = (fill[:, :, None], border[:, :, None])
    _mask_cache[key] = pair
    return pair

def _get_corner_masks(radius):
    """Cache 4 sudut (r x r) saja untuk 9-slice rounded blending agar hemat memori & SIMD-friendly."""
    r = max(1, int(radius))
    cached = _corner_mask_cache.get(r)
    if cached is not None:
        return cached
    if len(_corner_mask_cache) > 64:
        _corner_mask_cache.clear()
    fill, border = _get_rounded_mask(2 * r, 2 * r, r)
    corners = (
        fill[:r, :r], fill[:r, r:], fill[r:, :r], fill[r:, r:],
        border[:r, :r], border[:r, r:], border[r:, :r], border[r:, r:],
    )
    _corner_mask_cache[r] = corners
    return corners

def _get_corner_stacks(radius):
    """Cache stack 4 sudut (4, r, r, 1) float32 untuk blend sudut batched."""
    r = max(1, int(radius))
    cached = _corner_stack_cache.get(r)
    if cached is not None:
        return cached
    if len(_corner_stack_cache) > 64:
        _corner_stack_cache.clear()
    tl_f, tr_f, bl_f, br_f, tl_b, tr_b, bl_b, br_b = _get_corner_masks(r)
    fill_4 = np.stack((tl_f, tr_f, bl_f, br_f), axis=0)
    border_4 = np.stack((tl_b, tr_b, bl_b, br_b), axis=0)
    pair = (fill_4, border_4)
    _corner_stack_cache[r] = pair
    return pair

def _blend_rounded_surface(dst_roi, src_img, radius, alpha=1.0, border_alpha=0.0, border_color=(255, 255, 255)):
    """9-slice fast rounded blend: 1x C++ SIMD full-rect blend + 1x vectorized 4-corner batch."""
    ph, pw = dst_roi.shape[:2]
    r = max(0, min(int(radius), pw // 2, ph // 2))
    has_border = border_alpha > 0.005
    b_col = (int(border_color[0]), int(border_color[1]), int(border_color[2]))

    if r <= 0:
        if alpha >= 0.99:
            np.copyto(dst_roi, src_img)
        else:
            cv2.addWeighted(src_img, alpha, dst_roi, 1.0 - alpha, 0, dst_roi)
        if has_border:
            ba = min(1.0, border_alpha * alpha)
            for strip in (dst_roi[0:1, :], dst_roi[ph - 1:ph, :], dst_roi[1:ph - 1, 0:1], dst_roi[1:ph - 1, pw - 1:pw]):
                if strip.size > 0:
                    w_strip = np.full(strip.shape, b_col, dtype=np.uint8)
                    cv2.addWeighted(w_strip, ba, strip, 1.0 - ba, 0, strip)
        return

    # 1. Simpan 4 sudut asli sebelum seluruh kotak di-blend 1 pass lewat C++ SIMD
    orig_4 = np.stack((
        dst_roi[0:r, 0:r],
        dst_roi[0:r, pw - r:pw],
        dst_roi[ph - r:ph, 0:r],
        dst_roi[ph - r:ph, pw - r:pw],
    ), axis=0).astype(np.float32)

    if alpha >= 0.99:
        np.copyto(dst_roi, src_img)
    else:
        cv2.addWeighted(src_img, alpha, dst_roi, 1.0 - alpha, 0, dst_roi)

    # 2. Blend 4 sudut r x r sekaligus dalam 1 operasi numpy vektor
    ba_eff = border_alpha * alpha if alpha < 0.99 else border_alpha
    blended_4 = np.stack((
        dst_roi[0:r, 0:r],
        dst_roi[0:r, pw - r:pw],
        dst_roi[ph - r:ph, 0:r],
        dst_roi[ph - r:ph, pw - r:pw],
    ), axis=0).astype(np.float32)
    fill_4, border_4 = _get_corner_stacks(r)
    out_4 = orig_4 * (1.0 - fill_4) + blended_4 * fill_4
    if has_border:
        bm_4 = border_4 * ba_eff
        bc_arr = np.array(b_col, dtype=np.float32).reshape(1, 1, 1, 3)
        out_4 = out_4 * (1.0 - bm_4) + bc_arr * bm_4
    out_u8 = np.clip(out_4, 0, 255).astype(np.uint8)
    dst_roi[0:r, 0:r] = out_u8[0]
    dst_roi[0:r, pw - r:pw] = out_u8[1]
    dst_roi[ph - r:ph, 0:r] = out_u8[2]
    dst_roi[ph - r:ph, pw - r:pw] = out_u8[3]

    # 3. Garis border lurus 1px di antara sudut
    if has_border and pw > 2 * r and ph > 2 * r:
        ba = min(1.0, ba_eff)
        for strip in (dst_roi[0:1, r:pw - r], dst_roi[ph - 1:ph, r:pw - r], dst_roi[r:ph - r, 0:1], dst_roi[r:ph - r, pw - 1:pw]):
            if strip.size > 0:
                w_strip = np.full(strip.shape, b_col, dtype=np.uint8)
                cv2.addWeighted(w_strip, ba, strip, 1.0 - ba, 0, strip)

def _draw_soft_shadow(frame, x1, y1, x2, y2, radius=6, spread=7, offset_y=5, strength=0.30):
    """Drop shadow lembut ter-cache dengan C++ SIMD cv2.multiply agar ringan di 24 kartu HD/FHD."""
    if strength <= 0.02:
        return
    h, w = frame.shape[:2]
    pad = spread * 2
    pw, ph = max(1, x2 - x1), max(1, y2 - y1)
    sx1, sy1 = x1 - pad, y1 - pad + offset_y
    sx2, sy2 = x2 + pad, y2 + pad + offset_y
    fx1, fy1 = max(0, sx1), max(0, sy1)
    fx2, fy2 = min(w, sx2), min(h, sy2)
    if fx1 >= fx2 or fy1 >= fy2:
        return
    sw, sh = sx2 - sx1, sy2 - sy1
    s_q = int(round(max(0.0, min(1.0, strength)) * 20))
    skey = (pw, ph, radius, spread, s_q)
    inv_u8 = _shadow_cache.get(skey)
    if inv_u8 is None:
        if len(_shadow_cache) > 120:
            _shadow_cache.clear()
        mask_fill, _ = _get_rounded_mask(pw, ph, radius)
        padded = np.zeros((sh, sw), dtype=np.float32)
        padded[pad:pad + ph, pad:pad + pw] = mask_fill[:, :, 0]
        dw, dh = max(1, sw // 3), max(1, sh // 3)
        small_m = cv2.resize(padded, (dw, dh), interpolation=cv2.INTER_AREA)
        k = max(3, ((spread * 2) // 3) | 1)
        small_b = cv2.GaussianBlur(small_m, (k, k), 0)
        blurred = cv2.resize(small_b, (sw, sh), interpolation=cv2.INTER_LINEAR)
        att = np.clip((1.0 - blurred * (s_q / 20.0)) * 255.0, 0, 255).astype(np.uint8)
        inv_u8 = cv2.merge([att, att, att])
        _shadow_cache[skey] = inv_u8
    sub_inv = inv_u8[fy1 - sy1:fy2 - sy1, fx1 - sx1:fx2 - sx1]
    roi = frame[fy1:fy2, fx1:fx2]
    cv2.multiply(roi, sub_inv, dst=roi, scale=1.0 / 255.0)

def draw_glass_panel(
    frame, x1, y1, x2, y2, radius=12, tint=(14, 15, 19), opacity=0.64,
    border_alpha=0.10, alpha=1.0, shadow=False
):
    """Panel gelap semi-transparan buram minimalis tanpa border neon mencolok."""
    if alpha <= 0.02 or x2 <= x1 or y2 <= y1:
        return
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = int(x1), int(y1), int(x2), int(y2)
    pw, ph = x2 - x1, y2 - y1

    if shadow:
        ui_scale = max(0.7, h / 720.0)
        _draw_soft_shadow(frame, x1, y1, x2, y2, radius=radius, spread=_sc(8, ui_scale), offset_y=_sc(6, ui_scale), strength=0.30 * alpha)

    fx1, fy1 = max(0, x1), max(0, y1)
    fx2, fy2 = min(w, x2), min(h, y2)
    if fx1 >= fx2 or fy1 >= fy2:
        return

    rw, rh = fx2 - fx1, fy2 - fy1
    roi = frame[fy1:fy2, fx1:fx2]

    small_w, small_h = max(1, rw // 3), max(1, rh // 3)
    small = cv2.resize(roi, (small_w, small_h), interpolation=cv2.INTER_LINEAR)
    blurred_small = cv2.GaussianBlur(small, (9, 9), 0).astype(np.float32)
    tint_arr = np.array(tint, dtype=np.float32).reshape(1, 1, 3)
    glass_small = blurred_small * (1.0 - opacity) + tint_arr * opacity
    glass = cv2.resize(glass_small.astype(np.uint8), (rw, rh), interpolation=cv2.INTER_LINEAR)

    if fx1 == x1 and fy1 == y1 and fx2 == x2 and fy2 == y2:
        _blend_rounded_surface(roi, glass, radius, alpha=alpha, border_alpha=border_alpha)
        return

    fill_mask, border_mask = _get_rounded_mask(pw, ph, radius)
    mx1, my1 = fx1 - x1, fy1 - y1
    mx2, my2 = mx1 + rw, my1 + rh
    f_sub = fill_mask[my1:my2, mx1:mx2]
    b_sub = border_mask[my1:my2, mx1:mx2]
    rim_arr = np.array((255, 255, 255), dtype=np.float32)

    if alpha >= 0.99:
        f2 = f_sub[:, :, 0]
        b2 = b_sub[:, :, 0]
        interior = (f2 >= 0.999) & (b2 <= 0.001)
        np.copyto(roi, glass, where=interior[:, :, None])
        edge = (f2 > 0.005) & (~interior)
        if np.any(edge):
            fm = f2[edge][:, None]
            out_e = roi[edge].astype(np.float32) * (1.0 - fm) + glass[edge].astype(np.float32) * fm
            if border_alpha > 0.005:
                bm = b2[edge][:, None] * border_alpha
                out_e = out_e * (1.0 - bm) + rim_arr * bm
            roi[edge] = np.clip(out_e, 0, 255).astype(np.uint8)
    else:
        fm = f_sub * alpha
        out = roi.astype(np.float32) * (1.0 - fm) + glass.astype(np.float32) * fm
        if border_alpha > 0.005:
            ba = b_sub * (border_alpha * alpha)
            out = out * (1.0 - ba) + rim_arr.reshape(1, 1, 3) * ba
        frame[fy1:fy2, fx1:fx2] = np.clip(out, 0, 255).astype(np.uint8)

def paste_image_safe(frame, img, x1, y1, size, radius=0, alpha=1.0, cache_url=None, brightness=1.0, border_alpha=0.0, border_color=(255, 255, 255)):
    """Tempel gambar native (rounded corners + optional dim + hairline accent border) aman di tepi layar."""
    if alpha <= 0.02 or size <= 0 or img is None:
        return
    h, w = frame.shape[:2]
    x1, y1, size = int(x1), int(y1), int(size)
    x2, y2 = x1 + size, y1 + size

    fx1, fy1 = max(0, x1), max(0, y1)
    fx2, fy2 = min(w, x2), min(h, y2)
    if fx1 >= fx2 or fy1 >= fy2:
        return

    cache_key = (cache_url, size, radius) if cache_url else None
    if cache_key and cache_key in rounded_cover_cache:
        resized = rounded_cover_cache[cache_key]
    else:
        interp = cv2.INTER_AREA if img.shape[0] > size else cv2.INTER_LINEAR
        resized = cv2.resize(img, (size, size), interpolation=interp)
        if cache_key:
            if len(rounded_cover_cache) > 192:
                rounded_cover_cache.clear()
            rounded_cover_cache[cache_key] = resized

    ix1, iy1 = fx1 - x1, fy1 - y1
    ix2, iy2 = ix1 + (fx2 - fx1), iy1 + (fy2 - fy1)
    src = resized[iy1:iy2, ix1:ix2]
    if brightness < 0.99:
        src = cv2.convertScaleAbs(src, alpha=brightness, beta=0)

    if radius <= 0 and border_alpha <= 0.005:
        if alpha >= 0.99:
            frame[fy1:fy2, fx1:fx2] = src
        else:
            cv2.addWeighted(src, alpha, frame[fy1:fy2, fx1:fx2], 1.0 - alpha, 0, frame[fy1:fy2, fx1:fx2])
        return

    roi = frame[fy1:fy2, fx1:fx2]
    if ix1 == 0 and iy1 == 0 and ix2 == size and iy2 == size:
        _blend_rounded_surface(roi, src, radius, alpha=alpha, border_alpha=border_alpha, border_color=border_color)
        return

    fill_mask, border_mask = _get_rounded_mask(size, size, radius)
    f_sub = fill_mask[iy1:iy2, ix1:ix2]
    b_sub = border_mask[iy1:iy2, ix1:ix2]

    f2 = f_sub[:, :, 0]
    b2 = b_sub[:, :, 0]
    has_border = border_alpha > 0.005
    bc_arr = np.array(border_color, dtype=np.float32)
    interior = (f2 >= 0.999) & ((b2 <= 0.001) if has_border else True)

    if alpha >= 0.99:
        np.copyto(roi, src, where=interior[:, :, None])
        edge = (f2 > 0.005) & (~interior)
        if np.any(edge):
            fm = f2[edge][:, None]
            out_e = roi[edge].astype(np.float32) * (1.0 - fm) + src[edge].astype(np.float32) * fm
            if has_border:
                bm = b2[edge][:, None] * border_alpha
                out_e = out_e * (1.0 - bm) + bc_arr * bm
            roi[edge] = np.clip(out_e, 0, 255).astype(np.uint8)
    else:
        # C++ SIMD fast path untuk interior + float blend hanya pada piksel sudut/border
        blended_int = cv2.addWeighted(src, alpha, roi, 1.0 - alpha, 0)
        np.copyto(roi, blended_int, where=interior[:, :, None])
        edge = (f2 > 0.005) & (~interior)
        if np.any(edge):
            fm = f2[edge][:, None] * alpha
            out_e = roi[edge].astype(np.float32) * (1.0 - fm) + src[edge].astype(np.float32) * fm
            if has_border:
                bm = b2[edge][:, None] * (border_alpha * alpha)
                out_e = out_e * (1.0 - bm) + bc_arr * bm
            roi[edge] = np.clip(out_e, 0, 255).astype(np.uint8)

def warp_cover_3d(src_bgr, size, angle_deg, cache_url=None, brightness=1.0):
    """Proyeksi 3D perspektif sumbu-Y bergaya Cover Flow + directional shading, ter-cache 2° bin."""
    size = max(16, int(size))
    ang_clamped = max(-40.0, min(40.0, float(angle_deg)))
    angle_bin = int(round(ang_clamped / 2.0) * 2)
    bright_q = int(round(max(0.2, min(1.0, float(brightness))) * 20))
    norm_key = (_norm_cover_key(cache_url) or cache_url) if cache_url else None
    ckey = (norm_key, angle_bin, size, bright_q) if norm_key else None
    if ckey and ckey in _warp3d_cache:
        return _warp3d_cache[ckey]

    interp = cv2.INTER_AREA if src_bgr.shape[0] > size else cv2.INTER_LINEAR
    resized = cv2.resize(src_bgr, (size, size), interpolation=interp)
    if bright_q < 20:
        resized = cv2.convertScaleAbs(resized, alpha=bright_q / 20.0, beta=0)

    abs_ang = abs(angle_bin)
    t = min(1.0, abs_ang / 40.0)
    if angle_bin < 0:
        grad = np.linspace(1.0 - 0.36 * t, 1.0, size, dtype=np.float32)
    elif angle_bin > 0:
        grad = np.linspace(1.0, 1.0 - 0.36 * t, size, dtype=np.float32)
    else:
        grad = None

    if grad is not None:
        shaded = np.clip(resized.astype(np.float32) * grad[None, :, None], 0, 255).astype(np.uint8)
    else:
        shaded = resized

    if abs_ang < 2:
        res = (shaded, np.full((size, size), 255, dtype=np.uint8))
    else:
        rad = math.radians(abs_ang)
        x_inset = min(size // 4, max(2, int(round(size * (1.0 - math.cos(rad)) * 0.44))))
        y_inset = min(size // 4, max(2, int(round(size * math.sin(rad) * 0.24))))
        src_pts = np.array([[0, 0], [size - 1, 0], [size - 1, size - 1], [0, size - 1]], dtype=np.float32)
        if angle_bin < 0:
            dst_pts = np.array(
                [[x_inset, y_inset], [size - 1, 0], [size - 1, size - 1], [x_inset, size - 1 - y_inset]],
                dtype=np.float32,
            )
        else:
            dst_pts = np.array(
                [[0, 0], [size - 1 - x_inset, y_inset], [size - 1 - x_inset, size - 1 - y_inset], [0, size - 1]],
                dtype=np.float32,
            )
        M = cv2.getPerspectiveTransform(src_pts, dst_pts)
        warped_bgr = cv2.warpPerspective(
            shaded, M, (size, size), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0)
        )
        src_mask = np.full((size, size), 255, dtype=np.uint8)
        warped_alpha = cv2.warpPerspective(
            src_mask, M, (size, size), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0
        )
        res = (warped_bgr, warped_alpha)

    if ckey:
        if len(_warp3d_cache) > 96:
            _warp3d_cache.clear()
        _warp3d_cache[ckey] = res
    return res

def paste_warped_cover_3d(frame, src_bgr, x1, y1, size, angle_deg, alpha=1.0, cache_url=None, brightness=1.0, border_alpha=0.0, border_color=(255, 255, 255)):
    """Tempel sampul 3D ter-warp beserta alpha mask trapesium secara cepat via ROI blend."""
    if alpha <= 0.02 or size <= 0 or src_bgr is None:
        return
    h, w = frame.shape[:2]
    x1, y1, size = int(x1), int(y1), int(size)
    fx1, fy1 = max(0, x1), max(0, y1)
    fx2, fy2 = min(w, x1 + size), min(h, y1 + size)
    if fx1 >= fx2 or fy1 >= fy2:
        return

    w_bgr, w_alpha = warp_cover_3d(src_bgr, size, angle_deg, cache_url=cache_url, brightness=brightness)
    ix1, iy1 = fx1 - x1, fy1 - y1
    ix2, iy2 = ix1 + (fx2 - fx1), iy1 + (fy2 - fy1)
    s_bgr = w_bgr[iy1:iy2, ix1:ix2]
    s_alpha = w_alpha[iy1:iy2, ix1:ix2]
    eff_a = max(0.0, min(1.0, float(alpha))) / 255.0
    w_src = s_alpha.astype(np.float32) * eff_a
    w_dst = 1.0 - w_src
    roi = frame[fy1:fy2, fx1:fx2]
    blended = cv2.blendLinear(s_bgr, roi, w_src, w_dst)
    np.copyto(roi, blended)

    if border_alpha > 0.08:
        abs_ang = min(40, int(abs(round(angle_deg / 2.0) * 2)))
        if abs_ang >= 2:
            rad = math.radians(abs_ang)
            x_inset = min(size // 4, max(2, int(round(size * (1.0 - math.cos(rad)) * 0.44))))
            y_inset = min(size // 4, max(2, int(round(size * math.sin(rad) * 0.24))))
            if angle_deg < 0:
                pts = np.array([[x1 + x_inset, y1 + y_inset], [x1 + size - 1, y1], [x1 + size - 1, y1 + size - 1], [x1 + x_inset, y1 + size - 1 - y_inset]], dtype=np.int32)
            else:
                pts = np.array([[x1, y1], [x1 + size - 1 - x_inset, y1 + y_inset], [x1 + size - 1 - x_inset, y1 + size - 1 - y_inset], [x1, y1 + size - 1]], dtype=np.int32)
            b_eff = max(0.0, min(1.0, float(border_alpha) * float(alpha)))
            b_col = (int(border_color[0] * b_eff), int(border_color[1] * b_eff), int(border_color[2] * b_eff))
            cv2.polylines(frame, [pts], True, b_col, 1, cv2.LINE_AA)

def _blend_rect(frame, x1, y1, x2, y2, color, alpha):
    if alpha <= 0.01 or x2 <= x1 or y2 <= y1:
        return
    h, w = frame.shape[:2]
    fx1, fy1 = max(0, int(x1)), max(0, int(y1))
    fx2, fy2 = min(w, int(x2)), min(h, int(y2))
    if fx1 >= fx2 or fy1 >= fy2:
        return
    roi = frame[fy1:fy2, fx1:fx2]
    if alpha >= 0.99:
        roi[:] = color
    else:
        patch = np.empty_like(roi)
        patch[:] = color
        cv2.addWeighted(patch, alpha, roi, 1.0 - alpha, 0, roi)

def _blend_rounded_rect(frame, x1, y1, x2, y2, color, alpha, radius=4):
    """Gambar scrim persegi bersudut melengkung bersih untuk keterbacaan teks editorial."""
    if alpha <= 0.01 or x2 <= x1 or y2 <= y1:
        return
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = int(x1), int(y1), int(x2), int(y2)
    pw, ph = x2 - x1, y2 - y1
    fx1, fy1 = max(0, x1), max(0, y1)
    fx2, fy2 = min(w, x2), min(h, y2)
    if fx1 >= fx2 or fy1 >= fy2:
        return
    if fx1 == x1 and fy1 == y1 and fx2 == x2 and fy2 == y2:
        r = max(0, min(int(radius), pw // 2, ph // 2))
        if r <= 0:
            _blend_rect(frame, x1, y1, x2, y2, color, alpha)
            return
        _blend_rect(frame, x1, y1 + r, x2, y2 - r, color, alpha)
        _blend_rect(frame, x1 + r, y1, x2 - r, y1 + r, color, alpha)
        _blend_rect(frame, x1 + r, y2 - r, x2 - r, y2, color, alpha)
        tl_f, tr_f, bl_f, br_f, _, _, _, _ = _get_corner_masks(r)
        col_arr = np.array(color, dtype=np.float32).reshape(1, 1, 3)
        for ys, ye, xs, xe, mf in (
            (y1, y1 + r, x1, x1 + r, tl_f),
            (y1, y1 + r, x2 - r, x2, tr_f),
            (y2 - r, y2, x1, x1 + r, bl_f),
            (y2 - r, y2, x2 - r, x2, br_f),
        ):
            d_c = frame[ys:ye, xs:xe]
            fm = mf * alpha
            out_c = d_c.astype(np.float32) * (1.0 - fm) + col_arr * fm
            np.copyto(d_c, np.clip(out_c, 0, 255).astype(np.uint8))
        return
    fill_mask, _ = _get_rounded_mask(pw, ph, radius)
    mx1, my1 = fx1 - x1, fy1 - y1
    f_sub = fill_mask[my1:my1 + (fy2 - fy1), mx1:mx1 + (fx2 - fx1)] * alpha
    roi = frame[fy1:fy2, fx1:fx2].astype(np.float32)
    col_arr = np.array(color, dtype=np.float32).reshape(1, 1, 3)
    out = roi * (1.0 - f_sub) + col_arr * f_sub
    frame[fy1:fy2, fx1:fx2] = np.clip(out, 0, 255).astype(np.uint8)

ui_anim = {
    "last_time": None,
    "last_dt": 0.033,
    "card_anim": 1.0,
    "grid_anim": 0.0,
    "wall_pop": 0.0,
    "carousel_anim": 0.0,
    "carousel_anim_pos": 0.0,
    "point_hover_left": 0.0,
    "point_hover_right": 0.0,
    "point_target": None,
    "point_progress": 0.0,
    "card_pulse_x": 0.0,
    "card_pulse_y": 0.0,
    "display_progress": 0.0,
    "display_current_sec": 0.0,
    "_last_clock_sync_time": 0.0,
    "_last_clock_track_key": ("", "", ""),
    "pinch_anim": 0.0,
    "card_scales": [1.0] * MAX_GRID_ITEMS,
    "card_alphas": [0.5] * MAX_GRID_ITEMS,
    "hover_label_anim": 0.0,
    "last_hovered_item": None,
    "current_accent_bgr": [float(c) for c in DEFAULT_ACCENT_BGR],
    "target_accent_bgr": DEFAULT_ACCENT_BGR,
    "_last_accent_url": "",
    "last_lyric_line": "",
    "lyric_fade": 1.0,
    "player_lyrics_lift": 0.0,
    "gesture_hint": {
        "mode": None, "view_mode": "player", "pinch_dist": 1.0,
        "pistol_dir": None, "two_finger_pistol": False,
        "point_target": None, "point_remaining": 0.0, "point_locked": False,
        "is_playing": False,
    },
}

def resolve_theme_cover_source(mode, items, carousel_idx, hovered_idx, locked_idx, info):
    """Pilih sampul sumber aksen sesuai mode aktif: Carousel tengah -> Wall hover/lock -> now_playing."""
    if mode == "carousel" and items:
        c_item = items[int(carousel_idx) % len(items)]
        c_url = c_item.get("cover") or ""
        c_img = cover_cache.get(c_url) if c_url else None
        if c_img is not None:
            return c_url, c_img
    elif mode == "wall" and items:
        pick_i = locked_idx if (locked_idx is not None and 0 <= locked_idx < len(items)) else hovered_idx
        if pick_i is not None and 0 <= pick_i < len(items):
            w_url = items[pick_i].get("cover") or ""
            w_img = cover_cache.get(w_url) if w_url else None
            if w_img is not None:
                return w_url, w_img
    np_url = info.get("cover_url") or ""
    np_img = cover_cache.get(np_url) if np_url else None
    if np_img is None:
        np_img = info.get("cover_img")
    return np_url, np_img

def update_ui_anim(now, is_grid_open, info, is_pinching, mode=None, carousel_target=0, carousel_count=0, dt_override=None, items=None, hovered_idx=-1, locked_idx=None):
    """Perbarui state interpolasi/easing UI & smooth local clock berbasis delta-time (dt)."""
    prev_t = ui_anim["last_time"]
    if dt_override is not None:
        dt = max(0.001, min(0.05, float(dt_override)))
    else:
        dt = 0.033 if prev_t is None else max(0.001, min(0.05, now - prev_t))
    ui_anim["last_time"] = now
    ui_anim["last_dt"] = dt

    if mode is None:
        mode = "wall" if is_grid_open else "player"

    ui_anim["card_anim"] = exp_smooth(ui_anim["card_anim"], 1.0 if mode == "player" else 0.0, 10.0, dt)
    ui_anim["grid_anim"] = exp_smooth(ui_anim["grid_anim"], 1.0 if mode == "wall" else 0.0, 10.5, dt)
    ui_anim["wall_pop"] = exp_smooth(ui_anim["wall_pop"], 0.0, 7.5, dt)
    ui_anim["carousel_anim"] = exp_smooth(ui_anim["carousel_anim"], 1.0 if mode == "carousel" else 0.0, 10.0, dt)

    if carousel_count > 1:
        diff = ((float(carousel_target) - ui_anim["carousel_anim_pos"]) + carousel_count * 0.5) % carousel_count - carousel_count * 0.5
        ui_anim["carousel_anim_pos"] = (ui_anim["carousel_anim_pos"] + diff * (1.0 - math.exp(-9.5 * dt))) % carousel_count
    else:
        ui_anim["carousel_anim_pos"] = exp_smooth(ui_anim["carousel_anim_pos"], float(carousel_target), 9.5, dt)

    pt_t = ui_anim.get("point_target")
    ui_anim["point_hover_left"] = exp_smooth(ui_anim["point_hover_left"], 1.0 if (mode == "carousel" and pt_t == "left") else 0.0, 12.0, dt)
    ui_anim["point_hover_right"] = exp_smooth(ui_anim["point_hover_right"], 1.0 if (mode == "carousel" and pt_t == "right") else 0.0, 12.0, dt)

    ui_anim["card_pulse_x"] = exp_smooth(ui_anim["card_pulse_x"], 0.0, 10.0, dt)
    ui_anim["card_pulse_y"] = exp_smooth(ui_anim["card_pulse_y"], 0.0, 12.0, dt)
    ui_anim["pinch_anim"] = exp_smooth(ui_anim["pinch_anim"], 1.0 if is_pinching else 0.0, 18.0, dt)

    # Smooth local clock interpolation: maju kontinu dengan dt saat playing, re-anchor halus pada tick WS baru
    cur_track_key = make_track_sig(info.get("title", ""), info.get("artist", ""), info.get("cover_url", ""))
    dur_sec = float(info.get("duration_sec", 0.0) or 0.0)
    raw_cur_sec = float(info.get("current_sec", 0.0) or 0.0)
    sync_ts = float(info.get("last_progress_sync_time", 0.0) or 0.0)
    is_playing = bool(info.get("is_playing", False))

    if cur_track_key != ui_anim["_last_clock_track_key"]:
        ui_anim["_last_clock_track_key"] = cur_track_key
        ui_anim["display_current_sec"] = raw_cur_sec
        ui_anim["_last_clock_sync_time"] = sync_ts
    elif sync_ts > ui_anim["_last_clock_sync_time"]:
        drift = raw_cur_sec - ui_anim["display_current_sec"]
        if abs(drift) > 1.5:
            ui_anim["display_current_sec"] = raw_cur_sec
        else:
            ui_anim["display_current_sec"] = max(0.0, ui_anim["display_current_sec"] + drift * 0.55)
        ui_anim["_last_clock_sync_time"] = sync_ts

    if is_playing:
        ui_anim["display_current_sec"] = ui_anim["display_current_sec"] + dt
        if dur_sec > 0.0:
            ui_anim["display_current_sec"] = min(dur_sec, ui_anim["display_current_sec"])
            target_prog = max(0.0, min(1.0, ui_anim["display_current_sec"] / dur_sec))
        else:
            target_prog = max(0.0, min(1.0, float(info.get("progress", 0.0))))
    else:
        ui_anim["display_current_sec"] = raw_cur_sec
        target_prog = max(0.0, min(1.0, float(info.get("progress", 0.0))))

    if target_prog < ui_anim["display_progress"] - 0.15:
        ui_anim["display_progress"] = target_prog
    else:
        ui_anim["display_progress"] = exp_smooth(ui_anim["display_progress"], target_prog, 8.0, dt)

    c_url, c_img = resolve_theme_cover_source(mode, items, carousel_target, hovered_idx, locked_idx, info)
    if c_url != ui_anim.get("_last_accent_url", ""):
        if c_img is not None:
            ui_anim["target_accent_bgr"] = get_cached_accent_color(c_url or "_inline_", c_img)
            ui_anim["_last_accent_url"] = c_url
        elif not c_url:
            ui_anim["target_accent_bgr"] = DEFAULT_ACCENT_BGR
            ui_anim["_last_accent_url"] = ""
    tgt_acc = ui_anim.get("target_accent_bgr", DEFAULT_ACCENT_BGR)
    cur_acc = ui_anim.get("current_accent_bgr")
    if not isinstance(cur_acc, list) or len(cur_acc) != 3:
        cur_acc = [float(c) for c in DEFAULT_ACCENT_BGR]
        ui_anim["current_accent_bgr"] = cur_acc
    for ci in range(3):
        cur_acc[ci] = exp_smooth(cur_acc[ci], float(tgt_acc[ci]), 7.5, dt)
    return dt

def get_theme_accent_bgr(theme_name):
    """Kembalikan warna aksen aktif sesuai preset tema (DYNAMIC ALBUM -> accent sampul, lainnya putih)."""
    if theme_name == "DYNAMIC ALBUM":
        cur_acc = ui_anim.get("current_accent_bgr") or DEFAULT_ACCENT_BGR
        return tuple(max(0, min(255, int(round(c)))) for c in cur_acc)
    return (255, 255, 255)

def update_hand_parallax(px_cur, py_cur, norm_x, norm_y, dt, theme_name="MONOCHROME"):
    """Haluskan offset parallax (-1..+1) mengikuti posisi tangan; kembali ke 0 saat tangan hilang."""
    clamped_dt = max(0.001, min(0.05, float(dt)))
    if norm_x is None or norm_y is None:
        tx, ty = 0.0, 0.0
        rate = 5.5
    else:
        tx = max(-1.0, min(1.0, (float(norm_x) - 0.5) * 2.0))
        ty = max(-1.0, min(1.0, (float(norm_y) - 0.5) * 2.0))
        if theme_name == "MINIMAL":
            tx *= 0.15
            ty *= 0.15
        rate = 7.5
    nx = exp_smooth(float(px_cur), tx, rate, clamped_dt)
    ny = exp_smooth(float(py_cur), ty, rate, clamped_dt)
    if tx == 0.0 and abs(nx) < 1e-4:
        nx = 0.0
    if ty == 0.0 and abs(ny) < 1e-4:
        ny = 0.0
    return (max(-1.0, min(1.0, nx)), max(-1.0, min(1.0, ny)))

_LYRIC_TAG_RE = re.compile(
    r"\s*[\(\[](?:official\s*(?:music\s*)?(?:video|audio|lyric\s*video)?|audio|lyrics?|lyric\s*video|remaster(?:ed)?(?:\s*\d{4})?|visualizer|live(?:\s+at\s+[^\)\]]+)?|explicit|clean|hd|hq|4k|slowed[^)\]]*|sped\s*up[^)\]]*)[\)\]]",
    re.IGNORECASE,
)
_LYRIC_FEAT_RE = re.compile(r"\s*[\(\[]?\b(?:feat\.?|ft\.?|featuring)\b[^\)\]]*[\)\]]?", re.IGNORECASE)
_LRC_TS_RE = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]")

def clean_track_query(title, artist=""):
    """Bersihkan tag YouTube/SoundCloud sebelum query lirik LRCLIB."""
    t = _LYRIC_TAG_RE.sub("", str(title or ""))
    t = _LYRIC_FEAT_RE.sub("", t)
    t = re.sub(r"\s+", " ", t).strip(" -|·")
    a = _LYRIC_FEAT_RE.sub("", str(artist or ""))
    a = re.sub(r"\s+", " ", a).strip(" -|·")
    if not a and " - " in t:
        parts = t.split(" - ", 1)
        if len(parts[0].strip()) >= 2 and len(parts[1].strip()) >= 2:
            a = parts[0].strip()
            t = parts[1].strip()
    return a, t

def parse_lrc_lines(lrc_text):
    """Parse teks .lrc [mm:ss.xx] (termasuk multi-timestamp) menjadi [(seconds, text), ...] terurut."""
    if not lrc_text:
        return []
    entries = []
    for raw_line in str(lrc_text).splitlines():
        matches = list(_LRC_TS_RE.finditer(raw_line))
        if not matches:
            continue
        lyric_txt = _LRC_TS_RE.sub("", raw_line).strip()
        if not lyric_txt:
            continue
        for m in matches:
            mins = int(m.group(1))
            secs = int(m.group(2))
            frac_s = m.group(3)
            if not frac_s:
                frac = 0.0
            elif len(frac_s) == 3:
                frac = int(frac_s) / 1000.0
            elif len(frac_s) == 2:
                frac = int(frac_s) / 100.0
            else:
                frac = int(frac_s) / 10.0
            total_sec = mins * 60.0 + secs + frac
            entries.append((total_sec, lyric_txt))
    entries.sort(key=lambda item: item[0])
    return entries

def lookup_synced_lyric_lines(lines, elapsed_sec):
    """Cari (active_line, next_line) dari daftar LRC terurut pada timestamp tertentu."""
    if not lines:
        return "", ""
    t = float(elapsed_sec or 0.0) + 0.12
    first_t = lines[0][0]
    if t < first_t:
        if (first_t - t) <= 4.0:
            return "", lines[0][1]
        return "", ""
    active_idx = 0
    for i, (ts, _) in enumerate(lines):
        if ts <= t:
            active_idx = i
        else:
            break
    active_line = lines[active_idx][1]
    next_line = lines[active_idx + 1][1] if (active_idx + 1) < len(lines) else ""
    return active_line, next_line

class AsyncLyricsManager:
    """Fetcher lirik sinkron LRCLIB asinkron di background thread dengan cache per lagu."""
    def __init__(self, timeout=4.0, opener=None):
        self._timeout = float(timeout)
        self._opener = opener if opener is not None else urllib.request.urlopen
        self._lock = threading.Lock()
        self._event = threading.Event()
        self._cache = {}
        self._current_key = ("", "")
        self._pending = None
        self._running = False
        self._thread = None

    def start(self):
        if self._running:
            return self
        self._running = True
        self._thread = threading.Thread(target=self._worker, daemon=True)
        self._thread.start()
        return self

    def stop(self):
        self._running = False
        self._event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.5)

    def request_track(self, artist, title):
        ca, ct = clean_track_query(title, artist)
        low_t = ct.lower()
        if not ct or low_t == "unknown" or low_t.startswith("menunggu"):
            with self._lock:
                self._current_key = ("", "")
                self._pending = None
            return
        key = (ca.lower(), low_t)
        with self._lock:
            self._current_key = key
            if key in self._cache:
                self._pending = None
                return
            self._pending = (key, ca, ct)
        self._event.set()

    def _fetch_json(self, url):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "ARMusicGesturePlayer/1.0 (https://github.com)"})
            with self._opener(req, timeout=self._timeout) as resp:
                raw = resp.read()
            if isinstance(raw, bytes):
                raw = raw.decode("utf-8", errors="ignore")
            return json.loads(raw)
        except Exception:
            return None

    def _fetch_lrclib(self, artist, title):
        if artist and title:
            q_get = urllib.parse.urlencode({"artist_name": artist, "track_name": title})
            data = self._fetch_json(f"https://lrclib.net/api/get?{q_get}")
            if isinstance(data, dict):
                synced = data.get("syncedLyrics") or ""
                parsed = parse_lrc_lines(synced)
                if parsed:
                    return parsed
        query_str = f"{artist} {title}".strip() if artist else title
        if query_str:
            q_search = urllib.parse.urlencode({"q": query_str})
            results = self._fetch_json(f"https://lrclib.net/api/search?{q_search}")
            if isinstance(results, list):
                for item in results[:5]:
                    if not isinstance(item, dict):
                        continue
                    synced = item.get("syncedLyrics") or ""
                    parsed = parse_lrc_lines(synced)
                    if parsed:
                        return parsed
        return []

    def _worker(self):
        while self._running:
            self._event.wait(timeout=0.5)
            self._event.clear()
            while self._running:
                with self._lock:
                    task = self._pending
                    self._pending = None
                if task is None:
                    break
                key, ca, ct = task
                with self._lock:
                    if key in self._cache:
                        continue
                lines = self._fetch_lrclib(ca, ct)
                with self._lock:
                    if len(self._cache) > 120:
                        self._cache.clear()
                    self._cache[key] = lines

    def get_synced_lines(self, elapsed_sec, live_fallback=""):
        with self._lock:
            key = self._current_key
            lines = self._cache.get(key)
        if lines:
            return lookup_synced_lyric_lines(lines, elapsed_sec)
        fb = str(live_fallback or "").strip()
        if fb:
            return fb, ""
        return "", ""

def draw_lyrics_overlay(frame, active_line, next_line, line_fade=1.0, mode="player", accent_bgr=None, theme_name="MONOCHROME", alpha_scale=1.0):
    """Render overlay lirik sinkron 1-2 baris di bawah progress bar tanpa menumpuk teks atau sampul."""
    if mode not in ("player", "carousel") or alpha_scale <= 0.02:
        return
    act_raw = str(active_line or "").strip()
    nxt_raw = str(next_line or "").strip()
    is_minimal = (theme_name == "MINIMAL")
    if is_minimal:
        nxt_raw = ""
    if not act_raw and not nxt_raw:
        return

    h, w = frame.shape[:2]
    ui_scale = max(0.65, h / 720.0)
    fade_e = ease_out_cubic(max(0.0, min(1.0, float(line_fade))))
    act_sz = _sc(15 if mode == "player" else 16, ui_scale)
    nxt_sz = _sc(11 if mode == "player" else 12, ui_scale)

    act_s = truncate_text(act_raw, int(w * 0.78), size=act_sz, semibold=True) if act_raw else ""
    nxt_s = truncate_text(nxt_raw, int(w * 0.68), size=nxt_sz, semibold=False) if nxt_raw else ""

    if mode == "carousel":
        y_act = h - _sc(68, ui_scale)
        y_nxt = y_act + _sc(24, ui_scale)
    else:
        y_act = h - _sc(54, ui_scale)
        y_nxt = y_act + _sc(21, ui_scale)

    aw, ah = measure_text(act_s, size=act_sz, semibold=True) if act_s else (0, 0)
    nw, nh = measure_text(nxt_s, size=nxt_sz, semibold=False) if nxt_s else (0, 0)
    max_tw = max(aw, nw)
    if max_tw <= 0:
        return

    pad_x = _sc(14, ui_scale)
    pad_y = _sc(5, ui_scale)
    bx1 = max(_sc(16, ui_scale), (w - max_tw) // 2 - pad_x)
    bx2 = min(w - _sc(16, ui_scale), (w + max_tw) // 2 + pad_x)
    by1 = (y_act if act_s else y_nxt) - pad_y
    by2 = ((y_nxt + nh) if nxt_s else (y_act + ah)) + pad_y
    scrim_alpha = (0.20 if is_minimal else 0.34) * float(alpha_scale)
    _blend_rounded_rect(frame, bx1, by1, bx2, by2, (8, 9, 13), scrim_alpha, radius=max(4, _sc(6, ui_scale)))

    if act_s:
        if theme_name == "DYNAMIC ALBUM" and accent_bgr is not None:
            ab, ag, ar = int(accent_bgr[0]), int(accent_bgr[1]), int(accent_bgr[2])
            act_col = (
                int(round(250 * 0.78 + ab * 0.22)),
                int(round(250 * 0.78 + ag * 0.22)),
                int(round(252 * 0.78 + ar * 0.22)),
            )
        else:
            act_col = (248, 250, 254)
        y_off = int(round((1.0 - fade_e) * 5.0 * ui_scale))
        draw_text(
            frame, act_s, w // 2, y_act + y_off, size=act_sz, color=act_col,
            semibold=True, alpha=0.94 * fade_e * float(alpha_scale), align="center", shadow=False
        )
    if nxt_s:
        draw_text(
            frame, nxt_s, w // 2, y_nxt, size=nxt_sz, color=(210, 214, 222),
            semibold=False, alpha=0.42 * float(alpha_scale), align="center", shadow=False
        )

def _build_help_overlay_surface(w, h, theme_name):
    """Pre-render panel Help Overlay 2-kolom ke cache BGR agar toggle 'h' ringan (< 0.5ms @ 1080p)."""
    ui_scale = max(0.65, h / 720.0)
    pw = min(_sc(780, ui_scale), w - _sc(48, ui_scale))
    ph = min(_sc(420, ui_scale), h - _sc(64, ui_scale))
    px1 = max(0, (w - pw) // 2)
    py1 = max(0, (h - ph) // 2)
    radius = max(6, _sc(10, ui_scale))

    panel = np.full((ph, pw, 3), (12, 13, 18), dtype=np.uint8)
    pad_x = _sc(26, ui_scale)
    pad_y = _sc(20, ui_scale)

    title_sz = _sc(14, ui_scale)
    sub_sz = max(9, _sc(10, ui_scale))
    hdr_sz = max(9, _sc(10, ui_scale))
    key_sz = max(10, _sc(11, ui_scale))
    desc_sz = _sc(12, ui_scale)

    draw_text(panel, "AR MUSIC GESTURE PLAYER  ·  CONTROLS", pad_x, pad_y, size=title_sz, color=(248, 250, 254), semibold=True)
    draw_text(panel, f"THEME: {theme_name}", pw - pad_x, pad_y + _sc(3, ui_scale), size=sub_sz, color=(168, 174, 186), align="right", mono=True)

    div_y = pad_y + _sc(32, ui_scale)
    cv2.line(panel, (pad_x, div_y), (pw - pad_x, div_y), (46, 50, 60), 1, cv2.LINE_4)
    mid_x = pw // 2
    foot_y = ph - _sc(34, ui_scale)
    cv2.line(panel, (mid_x, div_y + _sc(12, ui_scale)), (mid_x, foot_y - _sc(10, ui_scale)), (38, 42, 50), 1, cv2.LINE_4)

    col_y0 = div_y + _sc(16, ui_scale)
    draw_text(panel, "HAND GESTURES", pad_x, col_y0, size=hdr_sz, color=(155, 162, 176), mono=True)
    draw_text(panel, "KEYBOARD SHORTCUTS", mid_x + _sc(22, ui_scale), col_y0, size=hdr_sz, color=(155, 162, 176), mono=True)

    gestures = (
        ("PEACE (2)", "Wall Grid / Back to Player"),
        ("PINCH (WALL)", "Open 3D Carousel"),
        ("POINT 1.0s", "Next / Prev Side Cover"),
        ("3 FINGERS", "Play / Pause Track"),
        ("PISTOL", "Skip Next / Prev (Player)"),
        ("2 PALMS 1.0s", "Gesture Control ON / OFF"),
    )
    row_step_g = _sc(42, ui_scale)
    for idx, (g_key, g_desc) in enumerate(gestures):
        ry = col_y0 + _sc(26, ui_scale) + idx * row_step_g
        draw_text(panel, g_key, pad_x, ry, size=key_sz, color=(242, 245, 250), mono=True)
        draw_text(panel, g_desc, pad_x + _sc(118, ui_scale), ry - _sc(1, ui_scale), size=desc_sz, color=(190, 195, 205))

    shortcuts = (
        ("[H]", "Toggle Help Overlay"),
        ("[L]", "Toggle Synced Lyrics"),
        ("[T]", "Cycle Theme Preset"),
        ("[F]", "Fullscreen 1080p"),
        ("[R]", "Clean MP4 + Audio Rec"),
        ("[C]", "Switch Camera"),
        ("[A]", "Audio-Reactive ON / OFF"),
        ("[G] / [ ]", "View / Carousel Prev-Next"),
        ("[M] [P] [D]", "Gesture / Perf / Debug"),
        ("[Q]", "Quit Application"),
    )
    row_step_k = _sc(28, ui_scale)
    rx0 = mid_x + _sc(22, ui_scale)
    for idx, (k_lbl, k_desc) in enumerate(shortcuts):
        ry = col_y0 + _sc(24, ui_scale) + idx * row_step_k
        draw_text(panel, k_lbl, rx0, ry, size=key_sz, color=(242, 245, 250), mono=True)
        draw_text(panel, k_desc, rx0 + _sc(98, ui_scale), ry - _sc(1, ui_scale), size=desc_sz, color=(190, 195, 205))

    cv2.line(panel, (pad_x, foot_y - _sc(8, ui_scale)), (pw - pad_x, foot_y - _sc(8, ui_scale)), (38, 42, 50), 1, cv2.LINE_4)
    draw_text(panel, "[H] CLOSE", pw // 2, foot_y, size=sub_sz, color=(168, 174, 186), align="center", mono=True)
    return (px1, py1, panel, radius)

def draw_help_overlay(frame, theme_name="MONOCHROME", accent_bgr=None):
    """Tampilkan panel Cheat Sheet 'h' dari surface cache ter-pre-render (~0.4ms @ 1080p)."""
    h, w = frame.shape[:2]
    ckey = (w, h, theme_name)
    cached = _help_overlay_cache.get(ckey)
    if cached is None:
        if len(_help_overlay_cache) > 6:
            _help_overlay_cache.clear()
        cached = _build_help_overlay_surface(w, h, theme_name)
        _help_overlay_cache[ckey] = cached

    px1, py1, panel_bgr, r = cached
    ph, pw = panel_bgr.shape[:2]
    px2, py2 = min(w, px1 + pw), min(h, py1 + ph)
    roi = frame[py1:py2, px1:px2]
    if roi.shape[0] != ph or roi.shape[1] != pw:
        return
    r = max(0, min(int(r), pw // 2, ph // 2))
    if r > 0:
        orig_4 = np.stack((roi[0:r, 0:r], roi[0:r, pw - r:pw], roi[ph - r:ph, 0:r], roi[ph - r:ph, pw - r:pw]), axis=0).astype(np.float32)
    cv2.addWeighted(panel_bgr, 0.88, roi, 0.12, 0, roi)
    if r > 0:
        blended_4 = np.stack((roi[0:r, 0:r], roi[0:r, pw - r:pw], roi[ph - r:ph, 0:r], roi[ph - r:ph, pw - r:pw]), axis=0).astype(np.float32)
        fill_4, border_4 = _get_corner_stacks(r)
        out_4 = orig_4 * (1.0 - fill_4) + blended_4 * fill_4 + border_4 * (255.0 * 0.14)
        out_u8 = np.clip(out_4, 0, 255).astype(np.uint8)
        roi[0:r, 0:r] = out_u8[0]
        roi[0:r, pw - r:pw] = out_u8[1]
        roi[ph - r:ph, 0:r] = out_u8[2]
        roi[ph - r:ph, pw - r:pw] = out_u8[3]

    top_col = (int(accent_bgr[0]), int(accent_bgr[1]), int(accent_bgr[2])) if (theme_name == "DYNAMIC ALBUM" and accent_bgr is not None) else (195, 200, 210)
    cv2.line(roi, (r, 0), (max(r, pw - r - 1), 0), top_col, 1, cv2.LINE_4)

def draw_startup_hint(frame, elapsed_since_start):
    """Petunjuk tipis 'PRESS [H] FOR CONTROLS' selama 6 detik pertama lalu memudar hilang."""
    if elapsed_since_start < 0.0 or elapsed_since_start >= 6.0:
        return
    if elapsed_since_start < 0.4:
        alpha = 0.62 * (elapsed_since_start / 0.4)
    elif elapsed_since_start > 4.5:
        alpha = 0.62 * max(0.0, (6.0 - elapsed_since_start) / 1.5)
    else:
        alpha = 0.62
    if alpha <= 0.02:
        return
    h, w = frame.shape[:2]
    ui_scale = max(0.65, h / 720.0)
    draw_text(
        frame, "PRESS [H] FOR CONTROLS", w - _sc(20, ui_scale), h - _sc(24, ui_scale),
        size=max(9, _sc(10, ui_scale)), color=(228, 232, 240), alpha=alpha, align="right", shadow=True, mono=True
    )

def update_hand_trail(trail, tip_pos, theme_name):
    """Perbarui riwayat posisi telunjuk; kosongkan saat tangan hilang atau tema MINIMAL."""
    if theme_name == "MINIMAL" or tip_pos is None:
        trail.clear()
        return
    trail.append((float(tip_pos[0]), float(tip_pos[1])))

def draw_hand_trail(frame, trail, ui_scale, accent_bgr=(255, 255, 255), theme_name="MONOCHROME"):
    """Gambar kinetic hand trail tipis meruncing dalam 1 ROI blend (< 0.1ms @ 1080p)."""
    if theme_name == "MINIMAL" or len(trail) < 2:
        return
    h, w = frame.shape[:2]
    pts_list = list(trail)
    xs = [p[0] for p in pts_list]
    ys = [p[1] for p in pts_list]
    pad = _sc(6, ui_scale)
    rx1 = max(0, int(min(xs)) - pad)
    ry1 = max(0, int(min(ys)) - pad)
    rx2 = min(w, int(max(xs)) + pad + 1)
    ry2 = min(h, int(max(ys)) + pad + 1)
    if rx1 >= rx2 or ry1 >= ry2:
        return

    sub = frame[ry1:ry2, rx1:rx2].copy()
    n = len(pts_list)
    ab, ag, ar = int(accent_bgr[0]), int(accent_bgr[1]), int(accent_bgr[2])
    bg = frame[ry1, rx1]
    bb, bg_g, br = int(bg[0]), int(bg[1]), int(bg[2])
    for i in range(n - 1):
        t = (i + 1) / float(n - 1)
        f_col = (
            int(round(bb + (ab - bb) * (0.25 + 0.75 * t))),
            int(round(bg_g + (ag - bg_g) * (0.25 + 0.75 * t))),
            int(round(br + (ar - br) * (0.25 + 0.75 * t))),
        )
        p1 = (int(round(pts_list[i][0])) - rx1, int(round(pts_list[i][1])) - ry1)
        p2 = (int(round(pts_list[i + 1][0])) - rx1, int(round(pts_list[i + 1][1])) - ry1)
        thick = max(1, _sc(1.0 + 0.9 * t, ui_scale))
        cv2.line(sub, p1, p2, f_col, thick, cv2.LINE_AA)
    cv2.addWeighted(sub, 0.56, frame[ry1:ry2, rx1:rx2], 0.44, 0, frame[ry1:ry2, rx1:rx2])

def update_beat_particles(particles, dt, audio_level, prev_level, origin_px, w, h, ui_scale, enabled=True, theme_name="MONOCHROME"):
    """Update partikel mikro beat (pool maks 28, zero blur) yang melayang naik dan memudar."""
    if theme_name == "MINIMAL":
        particles.clear()
        return 0.0
    dt_c = max(0.001, min(0.05, float(dt)))
    for i in range(len(particles) - 1, -1, -1):
        p = particles[i]
        p[0] += p[2] * dt_c
        p[1] += p[3] * dt_c
        p[4] -= dt_c
        if p[4] <= 0.0 or p[1] < 0 or p[0] < 0 or p[0] >= w:
            particles.pop(i)

    lvl = max(0.0, min(1.0, float(audio_level)))
    if enabled and (lvl - float(prev_level) > 0.06 or (lvl > 0.45 and len(particles) < 8)):
        ox, oy = origin_px if origin_px is not None else (w * 0.5, h - _sc(64, ui_scale))
        spawn_n = random.randint(2, 4)
        for _ in range(spawn_n):
            if len(particles) >= MAX_BEAT_PARTICLES:
                break
            px = float(ox) + random.uniform(-46.0, 46.0) * ui_scale
            py = float(oy) + random.uniform(-16.0, 18.0) * ui_scale
            vx = random.uniform(-18.0, 18.0) * ui_scale
            vy = -random.uniform(34.0, 76.0) * ui_scale
            max_l = random.uniform(0.55, 0.95)
            sz = 1 if random.random() < 0.5 else 2
            particles.append([px, py, vx, vy, max_l, max_l, sz])
    return lvl

def draw_beat_particles(frame, particles, ui_scale, accent_bgr=(255, 255, 255), theme_name="MONOCHROME"):
    """Gambar partikel mikro beat ringan (<= 28 patch 1-2px) tanpa blur."""
    if theme_name == "MINIMAL" or not particles:
        return
    h, w = frame.shape[:2]
    ab, ag, ar = float(accent_bgr[0]), float(accent_bgr[1]), float(accent_bgr[2])
    for p in particles:
        ratio = max(0.0, min(1.0, p[4] / max(1e-4, p[5])))
        a = 0.72 * (ratio * ratio)
        if a <= 0.03:
            continue
        rad = max(1, int(round(p[6] * ui_scale)))
        cx, cy = int(round(p[0])), int(round(p[1]))
        x1, y1 = max(0, cx), max(0, cy)
        x2, y2 = min(w, cx + rad), min(h, cy + rad)
        if x1 >= x2 or y1 >= y2:
            continue
        roi = frame[y1:y2, x1:x2]
        frame[y1:y2, x1:x2] = np.clip(roi.astype(np.float32) * (1.0 - a) + np.array([ab, ag, ar], dtype=np.float32) * a, 0, 255).astype(np.uint8)

def draw_audio_spectrum(frame, x1, x2, base_y, bands, ui_scale, max_h_px=14, alpha=0.55, color=(255, 255, 255)):
    """Micro spectrum 1px tipis di atas progress bar saat audio-reactive aktif."""
    if not bands or alpha <= 0.01 or (x2 - x1) < 20:
        return
    h, w = frame.shape[:2]
    max_h = max(4, _sc(max_h_px, ui_scale))
    rx1 = max(0, int(x1))
    rx2 = min(w, int(x2))
    y_bot = min(h, int(base_y) + 1)
    y_top = max(0, y_bot - max_h - 1)
    if rx1 >= rx2 or y_top >= y_bot:
        return

    n = len(bands)
    roi_h = y_bot - y_top
    sub = frame[y_top:y_bot, rx1:rx2].copy()
    span_w = max(1, rx2 - rx1 - 1)
    line_col = (int(color[0]), int(color[1]), int(color[2]))
    for i in range(n):
        d = abs(2 * i - (n - 1)) // 2
        v = max(0.0, min(1.0, 0.65 * float(bands[d]) + 0.35 * float(bands[i])))
        bar_h = max(1, int(round(v * max_h)))
        bx = int(round((i + 0.5) * span_w / n))
        by_s = max(0, roi_h - bar_h)
        cv2.line(sub, (bx, roi_h - 1), (bx, by_s), line_col, 1, cv2.LINE_4)

    eff_a = max(0.0, min(1.0, float(alpha)))
    cv2.addWeighted(sub, eff_a, frame[y_top:y_bot, rx1:rx2], 1.0 - eff_a, 0, frame[y_top:y_bot, rx1:rx2])

def draw_ar_card(frame, info, audio_level=0.0, audio_bands=None, accent_bgr=None, theme_name="MONOCHROME", bottom_lift_px=0, parallax=(0.0, 0.0)):
    """Now Playing card ramping native High-DPI dengan perbedaan jelas MONOCHROME / DYNAMIC ALBUM / MINIMAL."""
    h, w = frame.shape[:2]
    e = ease_out_cubic(ui_anim["card_anim"])
    if e <= 0.02:
        return

    ui_scale = max(0.65, h / 720.0)
    card_w = min(_sc(460, ui_scale), w - _sc(36, ui_scale))
    card_h = _sc(98, ui_scale)
    px_n, py_n = parallax if parallax is not None else (0.0, 0.0)
    shift_x = -float(px_n) * 14.0 * ui_scale
    shift_y = -float(py_n) * 9.0 * ui_scale
    x1 = (w - card_w) // 2 + int(round(ui_anim["card_pulse_x"] * ui_scale + shift_x))
    y1 = h - card_h - _sc(26, ui_scale) - int(round(bottom_lift_px)) + int(round((1.0 - e) * 36 * ui_scale + ui_anim["card_pulse_y"] * ui_scale + shift_y))
    x1 = max(_sc(8, ui_scale), min(w - card_w - _sc(8, ui_scale), x1))
    y1 = max(_sc(8, ui_scale), min(h - card_h - _sc(8, ui_scale), y1))
    x2, y2 = x1 + card_w, y1 + card_h

    is_playing = bool(info.get("is_playing", False))
    dim = 1.0 if is_playing else 0.78
    is_dynamic = (theme_name == "DYNAMIC ALBUM")
    is_minimal = (theme_name == "MINIMAL")
    bar_accent = accent_bgr if (is_dynamic and accent_bgr is not None) else (255, 255, 255)

    if is_dynamic:
        glow_i = (0.30 + 0.12 * max(0.0, min(1.0, float(audio_level)))) * e
        glow_cx = x1 + card_w // 2 - int(round(shift_x * 0.65))
        glow_cy = y1 + card_h // 2 - int(round(shift_y * 0.65))
        draw_ambient_glow(frame, glow_cx, glow_cy, int(card_w * 0.58), int(card_h * 1.35), bar_accent, glow_i)

    draw_glass_panel(
        frame, x1, y1, x2, y2, radius=_sc(12, ui_scale), tint=(14, 15, 19), opacity=0.64,
        border_alpha=0.0 if is_minimal else (0.24 if is_dynamic else 0.12), alpha=e, shadow=True
    )

    pad = _sc(13, ui_scale)
    cover_size = _sc(72, ui_scale)
    cx, cy = x1 + pad, y1 + pad
    cover_url = info.get("cover_url") or ""
    cover_src = cover_cache.get(cover_url) if cover_url else None
    if cover_src is None:
        cover_src = info.get("cover_img")
    if cover_src is not None:
        cov_b_alpha = 0.0 if is_minimal else (0.85 if is_dynamic else 0.42)
        cov_b_col = bar_accent if is_dynamic else (255, 255, 255)
        paste_image_safe(
            frame, cover_src, cx, cy, cover_size, radius=max(4, _sc(6, ui_scale)), alpha=e,
            cache_url=cover_url or None, brightness=dim, border_alpha=cov_b_alpha, border_color=cov_b_col
        )
    else:
        _blend_rect(frame, cx, cy, cx + cover_size, cy + cover_size, (36, 38, 44), 0.75 * e)

    tx = x1 + _sc(100, ui_scale)
    right_x = x2 - _sc(18, ui_scale)
    max_text_w = max(_sc(80, ui_scale), right_x - tx)

    title_sz = _sc(16, ui_scale)
    artist_sz = _sc(13, ui_scale)
    time_sz = _sc(11, ui_scale)

    title = truncate_text(info.get("title", ""), max_text_w, size=title_sz, semibold=True)
    artist = truncate_text(info.get("artist", ""), max_text_w, size=artist_sz, semibold=False)

    title_col = (255, 255, 255) if is_playing else (206, 209, 215)
    draw_text(frame, title, tx, y1 + _sc(14, ui_scale), size=title_sz, color=title_col, semibold=True, alpha=e)
    draw_text(frame, artist, tx, y1 + _sc(38, ui_scale), size=artist_sz, color=(168, 172, 180), semibold=False, alpha=0.92 * e)

    # Progress bar garis tipis warna aksen/putih bersih (proporsional High-DPI)
    progress = max(0.0, min(1.0, ui_anim["display_progress"]))
    bar_y = y1 + _sc(65, ui_scale)
    bar_h = max(2, _sc(2, ui_scale))
    if (not is_minimal) and is_playing and audio_level > 0.01 and audio_bands:
        draw_audio_spectrum(frame, tx, right_x, bar_y - _sc(2, ui_scale), audio_bands, ui_scale, max_h_px=11, alpha=0.55 * e, color=bar_accent)
    fill_x = tx + int(round((right_x - tx) * progress))
    _blend_rect(frame, tx, bar_y, right_x, bar_y + bar_h, (255, 255, 255), 0.16 * e)
    if fill_x > tx:
        fill_col = bar_accent if is_playing else (188, 192, 198)
        _blend_rect(frame, tx, bar_y, fill_x, bar_y + bar_h, fill_col, 0.94 * e)

    if not is_playing:
        pw_bar = max(2, _sc(2, ui_scale))
        ph_bar = _sc(9, ui_scale)
        py_bar = y1 + _sc(74, ui_scale)
        _blend_rect(frame, tx, py_bar, tx + pw_bar, py_bar + ph_bar, (165, 170, 178), 0.85 * e)
        _blend_rect(frame, tx + _sc(5, ui_scale), py_bar, tx + _sc(5, ui_scale) + pw_bar, py_bar + ph_bar, (165, 170, 178), 0.85 * e)

    dur_sec = float(info.get("duration_sec", 0.0) or 0.0)
    cur_lbl = format_time_sec(ui_anim["display_current_sec"]) if dur_sec > 0.0 else info.get("current_str", "0:00")
    dur_lbl = format_time_sec(dur_sec) if dur_sec > 0.0 else info.get("duration_str", "0:00")
    time_label = f"{cur_lbl} / {dur_lbl}"
    draw_text(frame, time_label, right_x, y1 + _sc(72, ui_scale), size=time_sz, color=(154, 158, 166), semibold=False, alpha=0.9 * e, align="right")

def _grid_layout_dims(count):
    if count <= 4:
        return max(1, count), 1
    if count <= 8:
        return 4, 2
    if count <= 12:
        return 4, 3
    if count <= 18:
        return 6, 3
    if count <= 24:
        return 6, 4
    if count <= 30:
        return 6, 5
    return 7, 5

def compute_magnetic_weight(dist, influence_radius):
    """Kurva Gaussian halus (0.0..1.0) untuk efek fisheye proximity berdasarkan jarak ke tangan."""
    if influence_radius <= 1e-6 or dist >= influence_radius:
        return 0.0
    u = dist / influence_radius
    s = 1.0 - u * u
    return math.exp(-(u * u) * 2.6) * (s * s)

def clamp_wall_card_rect(cx, cy, draw_size, w, h, ui_scale):
    """Clamp posisi kartu Wall yang membesar ke safe-area agar tidak terpotong atau menimpa HUD."""
    safe_top = _sc(56, ui_scale)
    safe_side = _sc(18, ui_scale)
    safe_bottom = _sc(18, ui_scale)
    dx1 = max(safe_side, min(w - safe_side - draw_size, cx - draw_size // 2))
    dy1 = max(safe_top, min(h - safe_bottom - draw_size, cy - draw_size // 2))
    return dx1, dy1

def compute_grid_slot_center(idx, total, cols, margin_x, margin_top, cell_w, cell_h):
    """Hitung pusat (cx, cy) slot Magnetic Wall; baris sisa (< cols) otomatis center-aligned."""
    r, c = divmod(idx, cols)
    row_count = min(cols, max(1, total - r * cols))
    row_offset_x = (cols - row_count) * cell_w * 0.5
    cx = int(round(margin_x + row_offset_x + (c + 0.5) * cell_w))
    cy = int(round(margin_top + (r + 0.5) * cell_h))
    return cx, cy

def draw_ar_grid(frame, items, cursor_pos, locked_idx=None, dim_applied=False, accent_bgr=None, theme_name="MONOCHROME", parallax=(0.0, 0.0)):
    """Stage 1 — Spatial Magnetic / Fisheye Album Wall (hingga 35 kartu) dengan Pinch Drift Lock."""
    is_dynamic = (theme_name == "DYNAMIC ALBUM")
    is_minimal = (theme_name == "MINIMAL")
    hov_b_col = accent_bgr if (is_dynamic and accent_bgr is not None) else (255, 255, 255)
    h, w = frame.shape[:2]
    g_anim = ui_anim["grid_anim"]
    e = ease_out_cubic(g_anim)
    if e <= 0.02:
        return -1

    ui_scale = max(0.65, h / 720.0)
    if not dim_applied:
        cv2.convertScaleAbs(frame, dst=frame, alpha=1.0 - 0.28 * e, beta=0)

    visible_items = items[:MAX_GRID_ITEMS]
    if not visible_items:
        plat = (now_playing.get("platform") or "SOUNDCLOUD").strip().upper()
        plat_disp = "SoundCloud" if plat == "SOUNDCLOUD" else plat.title()
        draw_text(
            frame, f"Memuat album dari {plat_disp}...", w // 2, h // 2 - _sc(10, ui_scale),
            size=_sc(16, ui_scale), color=(225, 228, 235), semibold=False, alpha=e, align="center", shadow=True
        )
        return -1

    n = len(visible_items)
    cols, rows = _grid_layout_dims(n)

    margin_x = int(w * 0.055)
    margin_top = int(h * 0.095)
    margin_bottom = int(h * 0.135)
    avail_w = max(120, w - 2 * margin_x)
    avail_h = max(120, h - margin_top - margin_bottom)
    cell_w = avail_w / max(1, cols)
    cell_h = avail_h / max(1, rows)

    # Ukuran dasar mikro (~72px di 720p, diskalakan ui_scale) agar wajah & tangan tetap terlihat jelas
    base_size = max(36, min(_sc(74, ui_scale), int(cell_w * 0.56), int(cell_h * 0.68)))
    influence_radius = max(cell_w, cell_h) * 2.25
    focus_radius = max(cell_w, cell_h) * 0.85

    dt = ui_anim["last_dt"]
    scales = ui_anim["card_scales"]
    alphas = ui_anim["card_alphas"]
    if len(scales) < MAX_GRID_ITEMS:
        scales.extend([1.0] * (MAX_GRID_ITEMS - len(scales)))
    if len(alphas) < MAX_GRID_ITEMS:
        alphas.extend([0.5] * (MAX_GRID_ITEMS - len(alphas)))

    has_lock = locked_idx is not None and 0 <= locked_idx < n
    if has_lock:
        focus_pos = compute_grid_slot_center(locked_idx, n, cols, margin_x, margin_top, cell_w, cell_h)
    else:
        focus_pos = cursor_pos

    hovered_idx = locked_idx if has_lock else -1
    best_dist = float("inf")
    slots = []
    for i, item in enumerate(visible_items):
        cx, cy = compute_grid_slot_center(i, n, cols, margin_x, margin_top, cell_w, cell_h)
        if focus_pos is not None:
            dist = math.hypot(cx - focus_pos[0], cy - focus_pos[1])
            if not has_lock and dist < best_dist and dist <= focus_radius:
                best_dist = dist
                hovered_idx = i
            mw = compute_magnetic_weight(dist, influence_radius)
        else:
            mw = 0.0
        target_s = 1.0 + 1.85 * mw  # Puncak ~2.85x di titik fokus
        target_a = 0.48 + 0.52 * mw  # 48% jauh -> 100% di titik fokus
        scales[i] = exp_smooth(scales[i], target_s, 14.0, dt)
        alphas[i] = exp_smooth(alphas[i], target_a, 14.0, dt)
        slots.append((i, item, cx, cy))

    # Pop-in -> Float: muncul cepat sedikit besar lalu menyusut halus ke ukuran dasar mikro
    pop_factor = 1.0 + 0.36 * ui_anim["wall_pop"]
    card_radius = max(3, _sc(4, ui_scale))
    draw_order = sorted(slots, key=lambda s: scales[s[0]])
    focused_rect = None
    px_n, py_n = parallax if parallax is not None else (0.0, 0.0)
    par_sx = -float(px_n) * 14.0 * ui_scale
    par_sy = -float(py_n) * 9.0 * ui_scale

    for i, item, cx, cy in draw_order:
        sc_val = scales[i]
        card_a = alphas[i] * e
        if card_a <= 0.02:
            continue
        mag_t = max(0.0, min(1.0, (sc_val - 1.0) / 1.85))
        raw_size = int(round(base_size * sc_val * pop_factor * (0.85 + 0.15 * e)))
        # Kuantisasi 4px bucket untuk menjaga cache tetap kecil & FPS 1080p tinggi
        draw_size = max(16, (raw_size + 2) & ~3)
        layer_mul = 1.0 if i == hovered_idx else 0.65
        draw_cx = cx + int(round(par_sx * layer_mul))
        draw_cy = cy + int(round(par_sy * layer_mul))
        dx1, dy1 = clamp_wall_card_rect(draw_cx, draw_cy, draw_size, w, h, ui_scale)

        if dx1 + draw_size <= 0 or dy1 + draw_size <= 0 or dx1 >= w or dy1 >= h:
            continue

        if mag_t >= 0.16:
            _draw_soft_shadow(
                frame, dx1, dy1, dx1 + draw_size, dy1 + draw_size,
                radius=card_radius, spread=_sc(5 + 5 * mag_t, ui_scale),
                offset_y=_sc(4 + 5 * mag_t, ui_scale),
                strength=(0.18 + 0.24 * mag_t) * card_a
            )

        url = item.get("cover", "")
        use_radius = card_radius if mag_t >= 0.16 else 0
        if url in cover_cache:
            w_b_alpha = 0.0 if (is_minimal or i != hovered_idx) else ((0.88 * mag_t) if is_dynamic else (0.36 * mag_t))
            paste_image_safe(
                frame, cover_cache[url], dx1, dy1, draw_size, radius=use_radius,
                alpha=card_a, cache_url=url,
                border_alpha=w_b_alpha, border_color=hov_b_col
            )
            if is_dynamic and i == hovered_idx and mag_t > 0.2:
                cv2.rectangle(frame, (dx1, dy1), (dx1 + draw_size - 1, dy1 + draw_size - 1), hov_b_col, 1, cv2.LINE_AA)
        else:
            _blend_rect(frame, dx1, dy1, dx1 + draw_size, dy1 + draw_size, (34, 36, 42), 0.65 * card_a)

        if i == hovered_idx:
            focused_rect = (dx1 + draw_size // 2, dy1 + draw_size)

    # Judul & artis paling akhir di atas semua kartu dengan scrim gelap 72% (radius 4px)
    if hovered_idx != -1:
        ui_anim["last_hovered_item"] = visible_items[hovered_idx]
    ui_anim["hover_label_anim"] = exp_smooth(ui_anim["hover_label_anim"], 1.0 if hovered_idx != -1 else 0.0, 14.0, dt)
    lbl_a = ui_anim["hover_label_anim"] * e
    hov_item = ui_anim["last_hovered_item"]
    if hov_item is not None and lbl_a > 0.04:
        t_sz = _sc(17, ui_scale)
        a_sz = _sc(12, ui_scale)
        max_lbl_w = max(_sc(160, ui_scale), w - _sc(120, ui_scale))
        title_s = truncate_text(hov_item.get("title", ""), max_lbl_w, size=t_sz, semibold=True)
        artist_s = truncate_text(hov_item.get("artist", ""), max_lbl_w, size=a_sz, semibold=False)
        tw, th = measure_text(title_s, size=t_sz, semibold=True)
        aw, ah = measure_text(artist_s, size=a_sz, semibold=False) if artist_s else (0, 0)
        pad_x = _sc(14, ui_scale)
        pad_y = _sc(8, ui_scale)
        gap_y = _sc(4, ui_scale) if artist_s else 0
        box_w = max(tw, aw) + pad_x * 2
        box_h = th + (gap_y + ah if artist_s else 0) + pad_y * 2
        safe_side = _sc(18, ui_scale)
        safe_top = _sc(56, ui_scale)
        safe_bottom = _sc(18, ui_scale)
        if focused_rect is not None and focused_rect[1] + _sc(10, ui_scale) + box_h <= h - safe_bottom:
            lx = max(safe_side + box_w // 2, min(w - safe_side - box_w // 2, focused_rect[0]))
            by1 = focused_rect[1] + _sc(10, ui_scale)
        else:
            lx = w // 2
            by1 = max(safe_top, h - safe_bottom - box_h)
        bx1 = max(safe_side, lx - box_w // 2)
        bx2 = min(w - safe_side, bx1 + box_w)
        by2 = min(h - safe_bottom, by1 + box_h)
        _blend_rounded_rect(frame, bx1, by1, bx2, by2, (8, 9, 12), 0.72 * lbl_a, radius=max(3, _sc(4, ui_scale)))
        text_cx = (bx1 + bx2) // 2
        draw_text(frame, title_s, text_cx, by1 + pad_y, size=t_sz, color=(255, 255, 255), semibold=True, alpha=lbl_a, align="center", shadow=False)
        if artist_s:
            draw_text(frame, artist_s, text_cx, by1 + pad_y + th + gap_y, size=a_sz, color=(196, 200, 208), semibold=False, alpha=0.92 * lbl_a, align="center", shadow=False)

    return hovered_idx

def draw_ar_carousel(frame, items, info, active_idx, now_ts=None, dim_applied=False, audio_level=0.0, audio_bands=None, accent_bgr=None, theme_name="MONOCHROME", parallax=(0.0, 0.0)):
    """Stage 2 — 3-Card Cover Flow Carousel editorial native High-DPI dengan 3D perspektif & hand parallax."""
    h, w = frame.shape[:2]
    e = ease_out_cubic(ui_anim["carousel_anim"])
    if e <= 0.02:
        return
    cur_t = time.time() if now_ts is None else now_ts

    ui_scale = max(0.65, h / 720.0)
    is_dynamic = (theme_name == "DYNAMIC ALBUM")
    is_minimal = (theme_name == "MINIMAL")
    bar_accent = accent_bgr if (is_dynamic and accent_bgr is not None) else (255, 255, 255)
    px_n, py_n = parallax if parallax is not None else (0.0, 0.0)
    par_sx = -float(px_n) * 14.0 * ui_scale
    par_sy = -float(py_n) * 9.0 * ui_scale
    if not dim_applied:
        cv2.convertScaleAbs(frame, dst=frame, alpha=1.0 - 0.40 * e, beta=0)

    visible_items = items[:MAX_GRID_ITEMS]
    if not visible_items:
        visible_items = [{
            "index": 0,
            "title": info.get("title", ""),
            "artist": info.get("artist", ""),
            "cover": info.get("cover_url", ""),
        }]

    n = len(visible_items)
    visual_pos = ui_anim["carousel_anim_pos"]
    base_slot = int(round(visual_pos))

    center_size = _sc(340, ui_scale)
    side_ratio = 0.54
    slot_step = int(round(w * 0.34))
    cy_center = int(round(h * 0.43 + (1.0 - e) * 26 * ui_scale))
    radius = max(2, _sc(3, ui_scale))

    pt_target = ui_anim.get("point_target")
    pt_prog = max(0.0, min(1.0, float(ui_anim.get("point_progress", 0.0))))
    hov_l = ui_anim.get("point_hover_left", 0.0)
    hov_r = ui_anim.get("point_hover_right", 0.0)
    hint = ui_anim.get("gesture_hint", {})
    hint_is_point = hint.get("mode") == "carousel_point"
    hint_pt_target = hint.get("point_target")
    hint_pt_locked = bool(hint.get("point_locked", False))
    hint_pt_rem = max(0.0, float(hint.get("point_remaining", 0.0)))

    # Aturan tegas atomic metadata: jangan pernah campur field antara grid_items & now_playing
    cur_item = visible_items[active_idx % n]
    np_title = (info.get("title", "") or "").strip()
    np_artist = (info.get("artist", "") or "").strip()
    np_url = info.get("cover_url", "") or ""
    is_playing = bool(info.get("is_playing", False))
    center_synced = item_matches_now_playing(cur_item, info) or (len(items) == 0)

    slots = [base_slot + delta for delta in (-2, -1, 0, 1, 2)]
    slots.sort(key=lambda s: abs(s - visual_pos), reverse=True)

    for slot in slots:
        offset = slot - visual_pos
        dist = abs(offset)
        if dist > 1.85:
            continue

        is_left_slot = (-1.35 <= offset <= -0.65)
        is_right_slot = (0.65 <= offset <= 1.35)
        side_hov = hov_l if is_left_slot else (hov_r if is_right_slot else 0.0)
        is_pointed_card = (is_left_slot and pt_target == "left") or (is_right_slot and pt_target == "right")
        is_locked_badge_card = hint_is_point and hint_pt_locked and (
            (is_left_slot and hint_pt_target == "left") or (is_right_slot and hint_pt_target == "right")
        )

        d_clamped = min(1.0, dist)
        size_ratio = 1.0 - (1.0 - side_ratio) * ease_out_cubic(d_clamped)
        if dist > 1.0:
            size_ratio *= max(0.6, 1.0 - (dist - 1.0) * 0.35)
        size_ratio *= (1.0 + 0.06 * side_hov)
        raw_sz = int(round(center_size * size_ratio * (0.90 + 0.10 * e)))
        draw_size = max(24, (raw_sz + 2) & ~3)

        is_side_card = abs(offset) > 0.08
        par_mul = 0.65 if is_side_card else 1.0
        cx = int(round(w * 0.5 + offset * slot_step + par_sx * par_mul))
        cy_card = cy_center + int(round(par_sy * par_mul))
        dx1 = cx - draw_size // 2
        dy1 = cy_card - draw_size // 2
        if dx1 + draw_size <= 0 or dx1 >= w:
            continue

        if dist <= 1.0:
            base_a = 1.0 - 0.50 * dist
        else:
            base_a = max(0.0, 0.50 * (1.0 - (dist - 1.0) / 0.85))
        card_a = min(1.0, base_a + 0.35 * side_hov) * e
        if card_a <= 0.02:
            continue

        center_focus = max(0.0, 1.0 - dist)
        if not is_side_card and (center_focus > 0.15 or side_hov > 0.2):
            sh_str = max(0.36 * center_focus, 0.26 * side_hov) * e
            _draw_soft_shadow(
                frame, dx1, dy1, dx1 + draw_size, dy1 + draw_size,
                radius=radius, spread=_sc(10, ui_scale), offset_y=_sc(8, ui_scale),
                strength=sh_str
            )

        item = visible_items[slot % n]
        is_center_card = center_focus > 0.5
        if is_dynamic and is_center_card:
            glow_i = (0.38 + 0.10 * max(0.0, min(1.0, float(audio_level)))) * e
            cx_glow = int(round(w * 0.5 + offset * slot_step + par_sx * 0.35))
            cy_glow = cy_center + int(round(par_sy * 0.35))
            draw_ambient_glow(frame, cx_glow, cy_glow, int(draw_size * 1.05), int(draw_size * 0.96), bar_accent, glow_i)
        use_np_source = is_center_card and center_synced
        url = (np_url or item.get("cover", "")) if use_np_source else item.get("cover", "")
        src = cover_cache.get(url) if url else None
        if src is None and use_np_source:
            src = info.get("cover_img")
        is_syncing = (not center_synced) and (cur_t < carousel_manual_lock_until)
        show_paused_overlay = is_center_card and (not is_playing) and (not is_syncing)
        card_dim = 0.78 if show_paused_overlay else 1.0
        if src is not None:
            if is_minimal:
                c_b_alpha = 0.0
                c_b_col = (255, 255, 255)
            elif is_dynamic and is_center_card:
                c_b_alpha = 0.86 * center_focus
                c_b_col = bar_accent
            elif is_dynamic:
                c_b_alpha = 0.24 * side_hov
                c_b_col = bar_accent
            else:
                c_b_alpha = max(0.32 * center_focus, 0.22 * side_hov)
                c_b_col = (255, 255, 255)
            if is_side_card:
                angle_3d = max(-36.0, min(36.0, offset * 34.0))
                paste_warped_cover_3d(
                    frame, src, dx1, dy1, draw_size, angle_3d,
                    alpha=card_a, cache_url=url or None, brightness=card_dim,
                    border_alpha=c_b_alpha, border_color=c_b_col
                )
            else:
                paste_image_safe(
                    frame, src, dx1, dy1, draw_size, radius=radius if center_focus > 0.25 else 0,
                    alpha=card_a, cache_url=url or None, brightness=card_dim,
                    border_alpha=c_b_alpha, border_color=c_b_col
                )
                if is_dynamic and is_center_card:
                    cv2.rectangle(frame, (dx1, dy1), (dx1 + draw_size - 1, dy1 + draw_size - 1), bar_accent, 1, cv2.LINE_AA)
        else:
            _blend_rect(frame, dx1, dy1, dx1 + draw_size, dy1 + draw_size, (34, 36, 42), 0.72 * card_a)

        # Indikator PAUSED minimalis di sampul tengah saat dijeda (tampil baik saat synced maupun NOT SYNCED)
        if show_paused_overlay:
            badge_sz = _sc(54, ui_scale)
            bcx, bcy = dx1 + draw_size // 2, dy1 + draw_size // 2
            _blend_rounded_rect(
                frame, bcx - badge_sz // 2, bcy - badge_sz // 2,
                bcx + badge_sz // 2, bcy + badge_sz // 2,
                (10, 11, 14), 0.54 * card_a, radius=max(4, _sc(6, ui_scale))
            )
            bar_w_p = max(3, _sc(5, ui_scale))
            bar_h_p = _sc(24, ui_scale)
            bar_gap = _sc(8, ui_scale)
            lx_p = bcx - bar_gap // 2 - bar_w_p
            rx_p = bcx + bar_gap // 2
            ty_p = bcy - bar_h_p // 2
            _blend_rect(frame, lx_p, ty_p, lx_p + bar_w_p, ty_p + bar_h_p, (255, 255, 255), 0.94 * card_a)
            _blend_rect(frame, rx_p, ty_p, rx_p + bar_w_p, ty_p + bar_h_p, (255, 255, 255), 0.94 * card_a)

        # Progress bar 1 detik kontras tinggi (backing hitam 60% 3px + isi putih 3px) di tepi bawah kartu samping
        if is_pointed_card and pt_prog > 0.01:
            pb_h = max(3, _sc(3, ui_scale))
            pb_y = dy1 + draw_size - pb_h
            _blend_rect(frame, dx1, pb_y, dx1 + draw_size, pb_y + pb_h, (0, 0, 0), 0.60 * e)
            pb_fill = dx1 + int(round(draw_size * pt_prog))
            if pb_fill > dx1:
                _blend_rect(frame, dx1, pb_y, pb_fill, pb_y + pb_h, (255, 255, 255), 0.98 * e)

        # Label countdown NEXT/PREV/LOCKED menempel di tepi atas kartu samping (tidak menabrak caption tengah)
        if is_pointed_card or is_locked_badge_card:
            mono_sz = max(10, _sc(11, ui_scale))
            badge_lbl = "LOCKED" if is_locked_badge_card else f"{'NEXT' if is_right_slot else 'PREV'} {hint_pt_rem:.1f}s"
            bw_t, bh_t = measure_text(badge_lbl, size=mono_sz, mono=True)
            bpx = _sc(8, ui_scale)
            bpy = _sc(4, ui_scale)
            pill_w = bw_t + bpx * 2
            pill_h = bh_t + bpy * 2
            px1 = max(_sc(12, ui_scale), min(w - _sc(12, ui_scale) - pill_w, cx - pill_w // 2))
            py1 = max(_sc(56, ui_scale), dy1 - pill_h - _sc(8, ui_scale))
            _blend_rounded_rect(frame, px1, py1, px1 + pill_w, py1 + pill_h, (8, 9, 12), 0.72 * e, radius=max(3, _sc(3, ui_scale)))
            draw_text(frame, badge_lbl, px1 + pill_w // 2, py1 + bpy, size=mono_sz, color=(255, 255, 255), alpha=0.96 * e, align="center", mono=True)

    # Editorial metadata: strictly atomic (now_playing jika cocok, atau --:-- / --:-- saat NOT SYNCED)
    dur_sec = float(info.get("duration_sec", 0.0) or 0.0)
    sync_note = ""
    playing_note = ""
    if center_synced:
        title_s = np_title
        artist_s = np_artist
        progress = max(0.0, min(1.0, ui_anim["display_progress"]))
        cur_lbl = format_time_sec(ui_anim["display_current_sec"]) if dur_sec > 0.0 else info.get("current_str", "0:00")
        dur_lbl = format_time_sec(dur_sec) if dur_sec > 0.0 else info.get("duration_str", "--:--")
    else:
        title_s = (cur_item.get("title") or "").strip()
        artist_s = (cur_item.get("artist") or "").strip()
        progress = 0.0
        dur_lbl = "--:--"
        if cur_t < carousel_manual_lock_until:
            cur_lbl = "0:00"
            sync_note = "SYNCING..."
        else:
            cur_lbl = "--:--"
            sync_note = "NOT SYNCED"
            if np_title and not np_title.startswith("Menunggu"):
                playing_note = f"PLAYING: {np_title}"

    caption = f'{artist_s} :: "{title_s}"' if artist_s else f'"{title_s}"'
    cap_sz = _sc(16, ui_scale)
    caption = truncate_text(caption, int(w * 0.72), size=cap_sz, italic=True)

    meta_cx = w // 2 + int(round(par_sx))
    meta_y = cy_center + int(round(par_sy)) + center_size // 2 + _sc(22, ui_scale)
    draw_text(frame, caption, meta_cx, meta_y, size=cap_sz, color=(248, 250, 252), alpha=e, align="center", shadow=True, italic=True)

    bar_w = center_size
    bar_x1 = meta_cx - bar_w // 2
    bar_x2 = bar_x1 + bar_w
    bar_y = meta_y + _sc(34, ui_scale)
    bar_h = max(2, _sc(2, ui_scale))
    if (not is_minimal) and is_playing and audio_level > 0.01 and audio_bands:
        draw_audio_spectrum(frame, bar_x1, bar_x2, bar_y - _sc(3, ui_scale), audio_bands, ui_scale, max_h_px=14, alpha=0.55 * e, color=bar_accent)
    fill_x = bar_x1 + int(round(bar_w * progress))

    _blend_rect(frame, bar_x1, bar_y, bar_x2, bar_y + bar_h, (255, 255, 255), 0.20 * e)
    if fill_x > bar_x1:
        fill_col = bar_accent if (center_synced and is_playing) else (188, 192, 198)
        _blend_rect(frame, bar_x1, bar_y, fill_x, bar_y + bar_h, fill_col, 0.95 * e)

    t_sz = _sc(11, ui_scale)
    time_y = bar_y + _sc(9, ui_scale)
    draw_text(frame, cur_lbl, bar_x1, time_y, size=t_sz, color=(196, 200, 208), alpha=0.88 * e, align="left", shadow=True, mono=True)
    draw_text(frame, dur_lbl, bar_x2, time_y, size=t_sz, color=(196, 200, 208), alpha=0.88 * e, align="right", shadow=True, mono=True)
    if sync_note:
        note_sz = max(9, _sc(10, ui_scale))
        draw_text(frame, sync_note, meta_cx, time_y, size=note_sz, color=(178, 184, 196), alpha=0.78 * e, align="center", shadow=True, mono=True)
        if playing_note:
            p_note = truncate_text(playing_note, int(w * 0.52), size=note_sz, italic=False)
            draw_text(frame, p_note, meta_cx, time_y + _sc(15, ui_scale), size=note_sz, color=(166, 172, 184), alpha=0.72 * e, align="center", shadow=True, mono=True)

def draw_hud(frame, is_connected, is_gesture_on, accent_bgr=None, theme_name="MONOCHROME"):
    """HUD pojok kiri atas native High-DPI menyesuaikan tema aktif (aksen / putih / fokus redup)."""
    ui_scale = max(0.65, frame.shape[0] / 720.0)
    plat = (now_playing.get("platform") or "SOUNDCLOUD").strip().upper()
    is_dynamic = (theme_name == "DYNAMIC ALBUM")
    is_minimal = (theme_name == "MINIMAL")

    if not is_connected:
        label = f"{plat}  ·  OFFLINE"
        dot_col = (120, 124, 132) if is_minimal else (145, 150, 158)
    elif not is_gesture_on:
        label = f"{plat}  ·  GESTURE OFF"
        dot_col = (110, 145, 190) if is_minimal else (120, 175, 235)
    else:
        label = plat
        if is_minimal:
            dot_col = (160, 164, 172)
        elif is_dynamic and accent_bgr is not None:
            dot_col = (int(accent_bgr[0]), int(accent_bgr[1]), int(accent_bgr[2]))
        else:
            dot_col = (235, 240, 245)

    dot_r = max(2, _sc(2.2 if is_minimal else (3.6 if is_dynamic else 3.0), ui_scale))
    txt_alpha = 0.38 if is_minimal else (0.86 if is_dynamic else 0.80)
    cv2.circle(frame, (_sc(24, ui_scale), _sc(24, ui_scale)), dot_r, dot_col, -1, cv2.LINE_AA)
    draw_text(frame, label, _sc(35, ui_scale), _sc(17, ui_scale), size=_sc(11, ui_scale), color=(235, 238, 244), semibold=False, alpha=txt_alpha, shadow=(not is_minimal))

def draw_perf_hud(frame, ui_fps, cam_fps, mp_ms):
    """Mini telemetry FPS 1-baris monospace di pojok kanan atas (toggle tombol 'p')."""
    h, w = frame.shape[:2]
    ui_scale = max(0.65, h / 720.0)
    lbl = f"UI {ui_fps:.0f} FPS | CAM {cam_fps:.0f} FPS | MP {mp_ms:.0f}ms"
    sz = max(9, _sc(10, ui_scale))
    tw, th = measure_text(lbl, size=sz, mono=True)
    px, py = _sc(8, ui_scale), _sc(4, ui_scale)
    x2 = w - _sc(18, ui_scale)
    x1 = x2 - tw - px * 2
    y1 = _sc(14, ui_scale)
    y2 = y1 + th + py * 2
    _blend_rounded_rect(frame, x1, y1, x2, y2, (8, 9, 12), 0.56, radius=max(3, _sc(4, ui_scale)))
    draw_text(frame, lbl, x2 - px, y1 + py, size=sz, color=(232, 236, 242), alpha=0.90, align="right", mono=True)

def draw_rec_badge(frame, elapsed_sec, below_perf_hud=False):
    """Indikator editorial super tipis di pojok kanan atas (titik merah + REC MM:SS), khusus layar live."""
    h, w = frame.shape[:2]
    ui_scale = max(0.65, h / 720.0)
    mm, ss = divmod(max(0, int(elapsed_sec)), 60)
    lbl = f"REC {mm:02d}:{ss:02d}"
    sz = max(9, _sc(10, ui_scale))
    tw, th = measure_text(lbl, size=sz, mono=True)
    px, py = _sc(8, ui_scale), _sc(4, ui_scale)
    dot_r = max(3, _sc(3, ui_scale))
    dot_gap = _sc(7, ui_scale)
    pill_w = px * 2 + dot_r * 2 + dot_gap + tw
    pill_h = th + py * 2
    x2 = w - _sc(18, ui_scale)
    x1 = x2 - pill_w
    y1 = _sc(44, ui_scale) if below_perf_hud else _sc(14, ui_scale)
    y2 = y1 + pill_h
    _blend_rounded_rect(frame, x1, y1, x2, y2, (8, 9, 12), 0.58, radius=max(3, _sc(4, ui_scale)))
    cv2.circle(frame, (x1 + px + dot_r, (y1 + y2) // 2), dot_r, (42, 48, 232), -1, cv2.LINE_AA)
    draw_text(frame, lbl, x2 - px, y1 + py, size=sz, color=(240, 242, 246), alpha=0.92, align="right", mono=True)

def draw_toast(frame, text, elapsed, duration=1.35):
    """Toast aksi minimalis: teks putih bersih melayang di atas-tengah tanpa kotak border."""
    if not text or elapsed < 0 or elapsed >= duration:
        return
    h, w = frame.shape[:2]
    ui_scale = max(0.65, h / 720.0)
    if elapsed < 0.16:
        t = ease_out_cubic(elapsed / 0.16)
        alpha = t
        y_off = int(round((1.0 - t) * -6 * ui_scale))
    elif elapsed > duration - 0.32:
        t = max(0.0, (duration - elapsed) / 0.32)
        alpha = t * t
        y_off = int(round((1.0 - t) * -6 * ui_scale))
    else:
        alpha = 1.0
        y_off = 0

    draw_text(frame, text, w // 2, _sc(20, ui_scale) + y_off, size=_sc(14, ui_scale), color=(255, 255, 255), semibold=True, alpha=alpha, align="center", shadow=True)

TRACKER_KEY_NODES = (0, 2, 4, 5, 8, 9, 12, 13, 16, 17, 20)
TRACKER_BASE_EDGES = (
    (0, 2), (2, 4), (4, 8), (8, 12), (12, 16), (16, 20), (20, 17), (17, 0),
    (0, 5), (0, 9), (0, 13), (5, 9), (9, 13), (13, 17), (2, 5),
    (5, 8), (9, 12), (13, 16),
)
TRACKER_BASE_EDGE_SET = frozenset(tuple(sorted(e)) for e in TRACKER_BASE_EDGES)

smoothed_landmarks = None
landmark_speeds = [0.0] * 21
tracker_session_id = 3910

def _draw_finger_crosshair(frame, px, py, ui_scale, box_half=7, color=(255, 255, 255)):
    """Crosshair tajam + kotak kontras + titik solid pada ujung jari aktif."""
    cx, cy = int(round(px)), int(round(py))
    bh = _sc(box_half, ui_scale)
    arm = _sc(box_half + 4, ui_scale)
    cv2.rectangle(frame, (cx - bh, cy - bh), (cx + bh, cy + bh), color, 1, cv2.LINE_4)
    cv2.line(frame, (cx - arm, cy), (cx - bh - 1, cy), color, 1, cv2.LINE_4)
    cv2.line(frame, (cx + bh + 1, cy), (cx + arm, cy), color, 1, cv2.LINE_4)
    cv2.line(frame, (cx, cy - arm), (cx, cy - bh - 1), color, 1, cv2.LINE_4)
    cv2.line(frame, (cx, cy + bh + 1), (cx, cy + arm), color, 1, cv2.LINE_4)
    cv2.circle(frame, (cx, cy), max(2, _sc(2, ui_scale)), color, -1, cv2.LINE_4)

def draw_hand_visual(frame, cursor_pos, palm_px, is_grid_open, is_pinching, now, audio_level=0.0, accent_bgr=None, theme_name="MONOCHROME"):
    """Wireframe Tracker: Kinetic penuh (MONOCHROME / DYNAMIC ALBUM) atau skeleton tipis ultra-bersih (MINIMAL)."""
    pts = smoothed_landmarks
    h, w = frame.shape[:2]
    ui_scale = max(0.65, h / 720.0)
    mono_sz = max(9, _sc(10, ui_scale))
    a_lvl = max(0.0, min(1.0, float(audio_level)))
    is_minimal = (theme_name == "MINIMAL")

    if pts is None or len(pts) < 21:
        if is_grid_open and cursor_pos is not None:
            cx, cy = cursor_pos
            p = ui_anim["pinch_anim"]
            half = _sc(13 - 6 * p, ui_scale)
            cv2.rectangle(frame, (cx - half, cy - half), (cx + half, cy + half), (255, 255, 255), 1, cv2.LINE_4)
            cv2.circle(frame, (cx, cy), max(2, _sc(2, ui_scale)), (255, 255, 255), -1, cv2.LINE_4)
        return

    if is_minimal:
        # Mode MINIMAL Pure Focus: garis skeleton tipis + titik ujung jari kecil tanpa kotak/telemetry/pulse
        m_alpha = 0.24 if is_grid_open else 0.42
        xs_m = [pts[i][0] for i in range(21)]
        ys_m = [pts[i][1] for i in range(21)]
        pad_m = _sc(10, ui_scale)
        rx1 = max(0, int(min(xs_m)) - pad_m)
        ry1 = max(0, int(min(ys_m)) - pad_m)
        rx2 = min(w, int(max(xs_m)) + pad_m)
        ry2 = min(h, int(max(ys_m)) + pad_m)
        if rx1 < rx2 and ry1 < ry2:
            sub = frame[ry1:ry2, rx1:rx2].copy()
            for a, b in HAND_CONNECTIONS:
                p1 = (int(round(pts[a][0])) - rx1, int(round(pts[a][1])) - ry1)
                p2 = (int(round(pts[b][0])) - rx1, int(round(pts[b][1])) - ry1)
                cv2.line(sub, p1, p2, (255, 255, 255), 1, cv2.LINE_AA)
            tip_r = max(2, _sc(2, ui_scale))
            for tidx in (4, 8, 12, 16, 20):
                tp = (int(round(pts[tidx][0])) - rx1, int(round(pts[tidx][1])) - ry1)
                cv2.circle(sub, tp, tip_r, (255, 255, 255), -1, cv2.LINE_AA)
            cv2.addWeighted(sub, m_alpha, frame[ry1:ry2, rx1:rx2], 1.0 - m_alpha, 0, frame[ry1:ry2, rx1:rx2])
        if is_grid_open and cursor_pos is not None:
            cv2.circle(frame, (int(cursor_pos[0]), int(cursor_pos[1])), max(3, _sc(3, ui_scale)), (255, 255, 255), 1, cv2.LINE_AA)
        return

    hand_span = max(75.0 * ui_scale, math.hypot(pts[9][0] - pts[0][0], pts[9][1] - pts[0][1]))
    scale = max(0.75 * ui_scale, min(1.35 * ui_scale, hand_span / 145.0))
    wire_alpha = min(0.92, (0.36 if is_grid_open else 0.78) + 0.12 * a_lvl)
    small_pulse = 1.5 * ui_scale * a_lvl
    box_pulse = 5.0 * ui_scale * a_lvl

    # 1. Susun kotak wireframe tajam kosong (90 derajat, 1px putih, tanpa cutout foto)
    small_nodes = (4, 8, 12, 16, 20, 5, 13, 17, 0)
    small_boxes = []
    for idx in small_nodes:
        if is_grid_open and idx == 8:
            continue
        px, py = pts[idx]
        spd = landmark_speeds[idx] if idx < len(landmark_speeds) else 0.0
        base = 13.0 if idx in (4, 8, 12, 16, 20) else 10.0
        half = int(round(max(4.0 * ui_scale, min(11.0 * ui_scale, (base * scale + min(7.0 * ui_scale, spd * 0.45)) * 0.5)) + small_pulse))
        small_boxes.append((idx, int(round(px)) - half, int(round(py)) - half, int(round(px)) + half, int(round(py)) + half))

    # 3 kotak vertikal wireframe tajam kosong di area telapak, sisi kelingking, dan sisi ibu jari
    palm_cx = int(round(0.60 * pts[9][0] + 0.40 * pts[0][0]))
    palm_cy = int(round(0.60 * pts[9][1] + 0.40 * pts[0][1]))
    palm_spd = min(14.0 * ui_scale, landmark_speeds[9] * 0.55)
    pw1 = int(round(max(32 * ui_scale, min(56 * ui_scale, 40 * scale + palm_spd * 0.6)) + box_pulse))
    ph1 = int(round(max(68 * ui_scale, min(96 * ui_scale, 76 * scale + palm_spd * 0.9)) + box_pulse))

    side_cx = int(round(0.55 * pts[13][0] + 0.45 * pts[17][0]))
    side_cy = int(round(0.55 * pts[13][1] + 0.45 * pts[17][1]))
    side_spd = min(12.0 * ui_scale, landmark_speeds[17] * 0.5)
    pw2 = int(round(max(32 * ui_scale, min(48 * ui_scale, 34 * scale + side_spd * 0.5)) + box_pulse))
    ph2 = int(round(max(68 * ui_scale, min(88 * ui_scale, 68 * scale + side_spd * 0.7)) + box_pulse))

    thumb_cx = int(round(0.50 * pts[2][0] + 0.30 * pts[5][0] + 0.20 * pts[0][0]))
    thumb_cy = int(round(0.50 * pts[2][1] + 0.30 * pts[5][1] + 0.20 * pts[0][1]))
    thumb_spd = min(14.0 * ui_scale, max(landmark_speeds[2], landmark_speeds[4], landmark_speeds[5]) * 0.55)
    pw3 = int(round(max(36 * ui_scale, min(58 * ui_scale, 44 * scale + thumb_spd * 0.6)) + box_pulse))
    ph3 = int(round(max(68 * ui_scale, min(96 * ui_scale, 78 * scale + thumb_spd * 0.9)) + box_pulse))

    tall_boxes = [
        (9, palm_cx - pw1 // 2, palm_cy - ph1 // 2, palm_cx + pw1 // 2, palm_cy + ph1 // 2),
        (17, side_cx - pw2 // 2, side_cy - ph2 // 2, side_cx + pw2 // 2, side_cy + ph2 // 2),
        (2, thumb_cx - pw3 // 2, thumb_cy - ph3 // 2, thumb_cx + pw3 // 2, thumb_cy + ph3 // 2),
    ]

    # ROI tunggal yang melingkupi seluruh jaring & kotak agar hanya 1 overlay blend kecil
    xs = [pts[i][0] for i in TRACKER_KEY_NODES]
    ys = [pts[i][1] for i in TRACKER_KEY_NODES]
    for _, bx1, by1, bx2, by2 in tall_boxes:
        xs.extend((bx1, bx2))
        ys.extend((by1, by2))
    margin = _sc(26, ui_scale)
    rx1 = max(0, int(min(xs)) - margin)
    ry1 = max(0, int(min(ys)) - margin)
    rx2 = min(w, int(max(xs)) + margin)
    ry2 = min(h, int(max(ys)) + margin)
    if rx1 >= rx2 or ry1 >= ry2:
        return

    sub = frame[ry1:ry2, rx1:rx2].copy()

    # Jaring wireframe geometris (base constellation + dynamic nearest-neighbor cross-web)
    for a, b in TRACKER_BASE_EDGES:
        p1 = (int(round(pts[a][0])) - rx1, int(round(pts[a][1])) - ry1)
        p2 = (int(round(pts[b][0])) - rx1, int(round(pts[b][1])) - ry1)
        cv2.line(sub, p1, p2, (255, 255, 255), 1, cv2.LINE_AA)

    cross_thresh = hand_span * 1.12
    cross_pairs = []
    for idx_i in range(len(TRACKER_KEY_NODES)):
        a = TRACKER_KEY_NODES[idx_i]
        ax, ay = pts[a]
        for idx_j in range(idx_i + 1, len(TRACKER_KEY_NODES)):
            b = TRACKER_KEY_NODES[idx_j]
            if (a, b) in TRACKER_BASE_EDGE_SET:
                continue
            d = math.hypot(pts[b][0] - ax, pts[b][1] - ay)
            if d < cross_thresh:
                cross_pairs.append((d, a, b))
    cross_pairs.sort(key=lambda item: item[0])
    cross_col = accent_bgr if (accent_bgr is not None) else (255, 255, 255)
    for _, a, b in cross_pairs[:8]:
        p1 = (int(round(pts[a][0])) - rx1, int(round(pts[a][1])) - ry1)
        p2 = (int(round(pts[b][0])) - rx1, int(round(pts[b][1])) - ry1)
        cv2.line(sub, p1, p2, cross_col, 1, cv2.LINE_AA)

    for idx, bx1, by1, bx2, by2 in small_boxes:
        cv2.rectangle(sub, (bx1 - rx1, by1 - ry1), (bx2 - rx1, by2 - ry1), (255, 255, 255), 1, cv2.LINE_4)
        if idx in (4, 8, 12, 16, 20):
            cx_s, cy_s = int(round(pts[idx][0])) - rx1, int(round(pts[idx][1])) - ry1
            sub[max(0, cy_s - 1):cy_s + 2, max(0, cx_s - 1):cx_s + 2] = cross_col

    for _, bx1, by1, bx2, by2 in tall_boxes:
        cv2.rectangle(sub, (bx1 - rx1, by1 - ry1), (bx2 - rx1, by2 - ry1), (255, 255, 255), 1, cv2.LINE_4)

    cv2.addWeighted(sub, wire_alpha, frame[ry1:ry2, rx1:rx2], 1.0 - wire_alpha, 0, frame[ry1:ry2, rx1:rx2])

    hint = ui_anim.get("gesture_hint") or {}
    g_mode = hint.get("mode")

    # 2. Micro Telemetry IDs (4-digit monospace unik)
    id_alpha = 0.42 if is_grid_open else 0.88
    pad_lbl = _sc(4, ui_scale)
    telemetry_labels = [
        (tracker_session_id + 26, tall_boxes[0][1] + pad_lbl, tall_boxes[0][2] + _sc(3, ui_scale)),
        (tracker_session_id + 15, tall_boxes[1][1] + pad_lbl, tall_boxes[1][2] + _sc(3, ui_scale)),
        (tracker_session_id + 48, tall_boxes[2][1] + pad_lbl, tall_boxes[2][2] + _sc(3, ui_scale)),
    ]
    tip_offsets = {4: 14, 8: 31, 20: 62}
    for idx, bx1, by1, bx2, by2 in small_boxes:
        if idx in tip_offsets and not (g_mode == "pistol" and idx == 8):
            telemetry_labels.append((tracker_session_id + tip_offsets[idx], bx2 + _sc(3, ui_scale), by1 - _sc(2, ui_scale)))
    for tid, lx, ly in telemetry_labels:
        draw_text(frame, f"{tid:04d}", lx, ly, size=mono_sz, color=(255, 255, 255), alpha=id_alpha, shadow=True, mono=True)

    # 3. Highlight Pointer Jari Aktif sesuai gestur yang sedang terdeteksi

    if g_mode == "three_pause":
        p8 = (int(round(pts[8][0])), int(round(pts[8][1])))
        p12 = (int(round(pts[12][0])), int(round(pts[12][1])))
        p20 = (int(round(pts[20][0])), int(round(pts[20][1])))
        three_locked = bool(hint.get("three_locked", False))
        line_col = (160, 166, 176) if three_locked else (255, 255, 255)
        cv2.line(frame, p8, p12, line_col, 1, cv2.LINE_AA)
        cv2.line(frame, p12, p20, line_col, 1, cv2.LINE_AA)
        for tip_idx in (8, 12, 20):
            _draw_finger_crosshair(frame, pts[tip_idx][0], pts[tip_idx][1], ui_scale, box_half=7, color=line_col)
        lbl = "HOLD/RELEASE" if three_locked else ("PAUSE" if hint.get("is_playing") else "PLAY")
        lbl_alpha = 0.78 if three_locked else 0.96
        top_y = min(p8[1], p12[1], p20[1]) - _sc(22, ui_scale)
        draw_text(frame, lbl, p12[0], max(8, top_y), size=mono_sz, color=line_col, alpha=lbl_alpha, align="center", shadow=True, mono=True)

    elif g_mode == "peace":
        p8 = (int(round(pts[8][0])), int(round(pts[8][1])))
        p12 = (int(round(pts[12][0])), int(round(pts[12][1])))
        cv2.line(frame, p8, p12, (255, 255, 255), 1, cv2.LINE_AA)
        _draw_finger_crosshair(frame, pts[8][0], pts[8][1], ui_scale, box_half=7)
        _draw_finger_crosshair(frame, pts[12][0], pts[12][1], ui_scale, box_half=7)
        mid_x = (p8[0] + p12[0]) // 2
        top_y = min(p8[1], p12[1]) - _sc(22, ui_scale)
        draw_text(frame, "GRID", mid_x, max(8, top_y), size=mono_sz, color=(255, 255, 255), alpha=0.96, align="center", shadow=True, mono=True)

    elif g_mode == "pistol":
        p_dir = hint.get("pistol_dir") or "right"
        sign = 1 if p_dir == "right" else -1
        p5 = (int(round(pts[5][0])), int(round(pts[5][1])))
        p8 = (int(round(pts[8][0])), int(round(pts[8][1])))
        cv2.line(frame, p5, p8, (255, 255, 255), 1, cv2.LINE_AA)
        _draw_finger_crosshair(frame, pts[4][0], pts[4][1], ui_scale, box_half=6)
        _draw_finger_crosshair(frame, pts[8][0], pts[8][1], ui_scale, box_half=7)
        if hint.get("two_finger_pistol"):
            _draw_finger_crosshair(frame, pts[12][0], pts[12][1], ui_scale, box_half=6)
        # Chevron arah tipis di ujung telunjuk
        chev_x = p8[0] + sign * _sc(20, ui_scale)
        chev_y = p8[1]
        csz = _sc(6, ui_scale)
        cv2.line(frame, (chev_x - sign * csz, chev_y - csz), (chev_x, chev_y), (255, 255, 255), 1, cv2.LINE_AA)
        cv2.line(frame, (chev_x - sign * csz, chev_y + csz), (chev_x, chev_y), (255, 255, 255), 1, cv2.LINE_AA)
        lbl = "NEXT >>" if p_dir == "right" else "<< PREV"
        lbl_x = chev_x + sign * _sc(8, ui_scale)
        draw_text(frame, lbl, lbl_x, chev_y - _sc(6, ui_scale), size=mono_sz, color=(255, 255, 255), alpha=0.96, align="left" if sign > 0 else "right", shadow=True, mono=True)

    elif g_mode == "carousel_point":
        # Di ujung jari hanya crosshair presisi + garis vektor arah singkat (label countdown ada di kartu samping)
        p5 = (pts[5][0], pts[5][1])
        p8 = (pts[8][0], pts[8][1])
        _draw_finger_crosshair(frame, p8[0], p8[1], ui_scale, box_half=7)
        vx, vy = p8[0] - p5[0], p8[1] - p5[1]
        vlen = max(1.0, math.hypot(vx, vy))
        ray_len = _sc(30, ui_scale)
        end_x = int(round(p8[0] + (vx / vlen) * ray_len))
        end_y = int(round(p8[1] + (vy / vlen) * ray_len))
        cv2.line(frame, (int(round(p8[0])), int(round(p8[1]))), (end_x, end_y), (255, 255, 255), 1, cv2.LINE_AA)

    # 4. Mode Wall Terbuka: Precision Reticle di ujung telunjuk + garis ukur cubit (4 <-> 8)
    v_mode = hint.get("view_mode") or ("wall" if is_grid_open else "player")
    if is_grid_open and v_mode == "wall" and cursor_pos is not None:
        cx, cy = cursor_pos
        p = ui_anim["pinch_anim"]
        half = _sc(13 - 6 * p, ui_scale)
        arm = _sc(4, ui_scale)
        tx1, ty1, tx2, ty2 = cx - half, cy - half, cx + half, cy + half
        cv2.rectangle(frame, (tx1, ty1), (tx2, ty2), (255, 255, 255), 1, cv2.LINE_4)
        cv2.line(frame, (cx - arm, cy), (cx + arm, cy), (255, 255, 255), 1, cv2.LINE_4)
        cv2.line(frame, (cx, cy - arm), (cx, cy + arm), (255, 255, 255), 1, cv2.LINE_4)
        draw_text(frame, f"{tracker_session_id + 8:04d}", tx2 + _sc(4, ui_scale), ty1 - _sc(2, ui_scale), size=mono_sz, color=(255, 255, 255), alpha=0.92, shadow=True, mono=True)

        p_dist = float(hint.get("pinch_dist", 1.0))
        if p_dist < 0.09:
            p4 = (int(round(pts[4][0])), int(round(pts[4][1])))
            p8 = (int(round(pts[8][0])), int(round(pts[8][1])))
            cv2.line(frame, p4, p8, (255, 255, 255), 1, cv2.LINE_AA)
            cv2.circle(frame, p4, max(2, _sc(2, ui_scale)), (255, 255, 255), -1, cv2.LINE_4)
            if is_pinching:
                mid_x = (p4[0] + p8[0]) // 2
                mid_y = min(p4[1], p8[1]) - _sc(16, ui_scale)
                draw_text(frame, "PINCH", mid_x, max(8, mid_y), size=mono_sz, color=(255, 255, 255), alpha=0.96, align="center", shadow=True, mono=True)

def draw_hold_ring(frame, palm_px, ratio, is_gesture_on):
    """Cincin progres tipis bersih di kedua telapak tangan untuk hold toggle ON/OFF."""
    if not palm_px:
        return
    h = frame.shape[0]
    ui_scale = max(0.65, h / 720.0)
    if isinstance(palm_px, (list, tuple)) and len(palm_px) > 0 and isinstance(palm_px[0], (list, tuple)):
        points = palm_px
    else:
        points = [palm_px]
    r = _sc(24, ui_scale)
    stroke = max(2, _sc(2, ui_scale))
    mono_sz = max(9, _sc(10, ui_scale))
    for px, py in points:
        px, py = int(px), int(py)
        cv2.circle(frame, (px, py), r, (90, 94, 102), 1, cv2.LINE_AA)
        cv2.ellipse(frame, (px, py), (r, r), 0, -90, -90 + int(360 * ratio), (245, 248, 252), stroke, cv2.LINE_AA)
    mid_x = int(sum(p[0] for p in points) / len(points))
    mid_y = int(min(p[1] for p in points)) - r - _sc(16, ui_scale)
    label = "HOLD -> OFF" if is_gesture_on else "HOLD -> ON"
    draw_text(frame, label, mid_x, max(10, mid_y), size=mono_sz, color=(245, 248, 252), alpha=0.94, align="center", shadow=True, mono=True)

def smooth_hand_landmarks(hand, w, h, dt, cur_landmarks, cur_speeds, session_id):
    """Interpolasi 21 landmark berbasis dt agar jaring wireframe mengalir 60 FPS di antara inferensi 30 Hz."""
    if hand is None:
        return None, [0.0] * 21, session_id
    if cur_landmarks is None:
        sid = 3900 + ((session_id - 3900 + 13) % 880)
        return [(lm.x * w, lm.y * h) for lm in hand], [0.0] * 21, sid
    clamped_dt = max(0.001, min(0.05, float(dt)))
    alpha = 1.0 - math.exp(-clamped_dt * 26.0)
    speed_scale = 0.033 / max(0.004, clamped_dt)
    new_landmarks = list(cur_landmarks)
    new_speeds = list(cur_speeds) if cur_speeds and len(cur_speeds) == 21 else [0.0] * 21
    for i, lm in enumerate(hand):
        tx, ty = lm.x * w, lm.y * h
        ox, oy = new_landmarks[i]
        nx = ox + alpha * (tx - ox)
        ny = oy + alpha * (ty - oy)
        spd = math.hypot(nx - ox, ny - oy) * speed_scale
        new_speeds[i] = 0.55 * new_speeds[i] + 0.45 * spd
        new_landmarks[i] = (nx, ny)
    return new_landmarks, new_speeds, session_id

def _decode_fourcc(fourcc_val):
    try:
        iv = int(fourcc_val)
    except (TypeError, ValueError):
        return "AUTO"
    if iv <= 0:
        return "AUTO"
    chars = [chr((iv >> (8 * i)) & 0xFF) for i in range(4)]
    if all(32 <= ord(c) < 127 for c in chars):
        return "".join(chars)
    return "AUTO"

def _configure_capture(cam_index, backend, fourcc, width, height, fps):
    cap_obj = cv2.VideoCapture(cam_index, backend) if backend is not None else cv2.VideoCapture(cam_index)
    if not cap_obj or not cap_obj.isOpened():
        if cap_obj:
            cap_obj.release()
        return None
    if fourcc:
        cap_obj.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*fourcc))
    if width:
        cap_obj.set(cv2.CAP_PROP_FRAME_WIDTH, width)
    if height:
        cap_obj.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
    if fps:
        cap_obj.set(cv2.CAP_PROP_FPS, fps)
    try:
        cap_obj.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    except Exception:
        pass
    return cap_obj

def _open_working_camera(cam_index=0, probe_frames=12, probe_timeout=1.2):
    """Probe kandidat backend kamera Windows dan tolak backend yang hanya menghasilkan layar hitam."""
    if os.name == "nt":
        candidates = [
            ("MSMF+MJPG 720p60", getattr(cv2, "CAP_MSMF", None), "MJPG", 1280, 720, 60),
            ("MSMF 720p30", getattr(cv2, "CAP_MSMF", None), None, 1280, 720, 30),
            ("DSHOW+MJPG 720p30", getattr(cv2, "CAP_DSHOW", None), "MJPG", 1280, 720, 30),
            ("DSHOW 480p", getattr(cv2, "CAP_DSHOW", None), None, 640, 480, None),
            ("DEFAULT", None, None, 1280, 720, None),
        ]
    else:
        candidates = [("DEFAULT", None, None, 1280, 720, None)]

    first_dark_spec = None
    first_dark_frame = None

    for label, backend, fourcc, w, h, fps in candidates:
        cap_obj = _configure_capture(cam_index, backend, fourcc, w, h, fps)
        if cap_obj is None:
            continue

        cand_dark_frame = None
        deadline = time.perf_counter() + probe_timeout
        for _ in range(probe_frames):
            if time.perf_counter() >= deadline:
                break
            ret, frame = cap_obj.read()
            if ret and frame is not None and getattr(frame, "size", 0) > 0:
                if cand_dark_frame is None:
                    cand_dark_frame = frame
                if float(frame.mean()) > 1.5:
                    aw = int(cap_obj.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
                    ah = int(cap_obj.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
                    afps = float(cap_obj.get(cv2.CAP_PROP_FPS) or 0.0)
                    fc = _decode_fourcc(cap_obj.get(cv2.CAP_PROP_FOURCC))
                    print(f"[CAM] {label} | {aw}x{ah} @ {afps:.0f}fps | FOURCC={fc}")
                    return cap_obj, frame, label
            else:
                time.sleep(0.01)

        if cand_dark_frame is not None and first_dark_spec is None:
            first_dark_spec = (label, backend, fourcc, w, h, fps)
            first_dark_frame = cand_dark_frame

        try:
            cap_obj.release()
        except Exception:
            pass

    if first_dark_spec is not None:
        label, backend, fourcc, w, h, fps = first_dark_spec
        cap_obj = _configure_capture(cam_index, backend, fourcc, w, h, fps)
        if cap_obj is not None:
            aw = int(cap_obj.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
            ah = int(cap_obj.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
            afps = float(cap_obj.get(cv2.CAP_PROP_FPS) or 0.0)
            fc = _decode_fourcc(cap_obj.get(cv2.CAP_PROP_FOURCC))
            print(f"[CAM] {label} (dark fallback) | {aw}x{ah} @ {afps:.0f}fps | FOURCC={fc}")
            return cap_obj, first_dark_frame, label

    print("[CAM] Gagal membuka kamera pada semua backend.")
    return None, None, "NONE"

class ThreadedCamera:
    """Thread background capture kamera zero-blocking dengan probe multi-backend anti layar hitam."""
    def __init__(self, src=0, width=TARGET_W, height=TARGET_H, fps=60):
        self._cam_index = int(src)
        cap_obj, init_frame, backend_label = _open_working_camera(self._cam_index)
        self._cap = cap_obj
        self._backend_label = backend_label
        self._lock = threading.Lock()
        self._read_lock = threading.Lock()
        if init_frame is not None:
            self._frame = cv2.flip(init_frame, 1)
            self._frame_id = 1
        else:
            self._frame = None
            self._frame_id = 0
        self._cam_fps = 0.0
        self._running = False
        self._thread = None

    def start(self):
        if self._running:
            return self
        self._running = True
        self._thread = threading.Thread(target=self._reader, daemon=True)
        self._thread.start()
        return self

    def _reader(self):
        prev_t = None
        fail_count = 0
        while self._running:
            with self._read_lock:
                cap_cur = self._cap
                if cap_cur is None or not cap_cur.isOpened():
                    break
                ok, raw = cap_cur.read()
            if not ok or raw is None:
                fail_count += 1
                if fail_count >= 30:
                    break
                time.sleep(0.005)
                continue
            fail_count = 0
            flipped = cv2.flip(raw, 1)
            now_p = time.perf_counter()
            inst_fps = (1.0 / max(1e-4, now_p - prev_t)) if prev_t is not None else 0.0
            prev_t = now_p
            with self._lock:
                self._frame = flipped
                self._frame_id += 1
                if inst_fps > 0.0:
                    self._cam_fps = inst_fps if self._cam_fps <= 0.0 else (0.85 * self._cam_fps + 0.15 * inst_fps)

    def switch_next_camera(self, max_index=4):
        """Probe kamera lain secara melingkar tanpa memutus kamera aktif; swap atomik bila ditemukan."""
        if max_index <= 1:
            return False, self._cam_index, None, self._backend_label
        for step in range(1, max_index):
            cand_idx = (self._cam_index + step) % max_index
            new_cap, new_frame, new_label = _open_working_camera(cand_idx, probe_frames=8, probe_timeout=0.8)
            if new_cap is not None and new_frame is not None:
                flipped = cv2.flip(new_frame, 1)
                nh, nw = flipped.shape[:2]
                with self._read_lock:
                    with self._lock:
                        old_cap = self._cap
                        self._cap = new_cap
                        self._cam_index = cand_idx
                        self._backend_label = new_label
                        self._frame = flipped
                        self._frame_id += 1
                        self._cam_fps = 0.0
                if old_cap is not None:
                    try:
                        old_cap.release()
                    except Exception:
                        pass
                reset_canvas_cache()
                return True, cand_idx, (nw, nh), new_label
        return False, self._cam_index, None, self._backend_label

    def is_open(self):
        return bool(self._running and self._cap is not None and self._cap.isOpened())

    def get_latest(self):
        with self._lock:
            return self._frame, self._frame_id, self._cam_fps

    def stop(self):
        self._running = False
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.0)
        with self._read_lock:
            if self._cap is not None:
                try:
                    self._cap.release()
                except Exception:
                    pass
                self._cap = None

class AsyncHandTracker:
    """Worker thread terpisah untuk inferensi MediaPipe (latest-frame-only, zero-queue latency)."""
    def __init__(self, detector_obj, det_h=270):
        self._detector = detector_obj
        self._det_h = det_h
        self._lock = threading.Lock()
        self._event = threading.Event()
        self._pending = None
        self._submitted_frame_id = -1
        self._latest_hands = []
        self._det_seq = 0
        self._mp_ms = 0.0
        self._last_ts_ms = 0
        self._running = False
        self._thread = None

    def start(self):
        if self._running:
            return self
        self._running = True
        self._thread = threading.Thread(target=self._worker, daemon=True)
        self._thread.start()
        return self

    def submit(self, frame_bgr, frame_id, aspect_w=16, aspect_h=9):
        if frame_bgr is None or frame_id == self._submitted_frame_id:
            return
        with self._lock:
            self._pending = (frame_bgr, frame_id, aspect_w, aspect_h)
            self._submitted_frame_id = frame_id
        self._event.set()

    def _worker(self):
        while self._running:
            self._event.wait(0.1)
            self._event.clear()
            if not self._running:
                break
            with self._lock:
                job = self._pending
                self._pending = None
            if job is None:
                continue
            src, _, aw, ah = job
            t0 = time.perf_counter()
            det_w = max(320, int(round(self._det_h * aw / max(1, ah))))
            detect_src = fit_frame_16_9(src, det_w, self._det_h)
            rgb_frame = cv2.cvtColor(detect_src, cv2.COLOR_BGR2RGB)
            mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb_frame)
            ts_ms = max(self._last_ts_ms + 1, int(time.perf_counter() * 1000))
            self._last_ts_ms = ts_ms
            results = self._detector.detect_for_video(mp_image, ts_ms)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            hands_list = (results.hand_landmarks or []) if results is not None else []
            with self._lock:
                self._latest_hands = hands_list
                self._det_seq += 1
                self._mp_ms = elapsed_ms if self._mp_ms <= 0.0 else (0.80 * self._mp_ms + 0.20 * elapsed_ms)

    def get_latest(self):
        with self._lock:
            return self._latest_hands, self._det_seq, self._mp_ms

    def stop(self):
        self._running = False
        self._event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.0)

def pace_frame(frame_start_perf, target_fps=TARGET_UI_FPS):
    """Frame pacer presisi (hybrid sleep + spin-wait < 2ms) agar UI terkunci halus di 60 FPS."""
    if target_fps <= 0:
        return
    deadline = frame_start_perf + 1.0 / float(target_fps)
    rem = deadline - time.perf_counter()
    if rem > 0.0025:
        time.sleep(rem - 0.002)
    while time.perf_counter() < deadline:
        pass

class AudioReactiveAnalyzer:
    """Optional WASAPI loopback audio analyzer (zero-crash fallback + shared WAV sink saat rekaman)."""
    def __init__(self, num_bands=AUDIO_NUM_BANDS):
        self._num_bands = num_bands
        self._lock = threading.Lock()
        self._wav_lock = threading.Lock()
        self._wav_writer = None
        self._wav_path = None
        self._wav_frames = 0
        self._wav_sr = 0
        self._wav_ch = 0
        self._level = 0.0
        self._bands = [0.0] * num_bands
        self._running = False
        self._thread = None
        self.available = False
        self.backend_name = "none"
        self._bin_cache = {}

    def attach_wav_sink(self, wav_path):
        """Pasang file .wav sementara untuk merekam chunk PCM langsung dari stream loopback."""
        self.detach_wav_sink()
        with self._wav_lock:
            self._wav_path = wav_path
            self._wav_writer = None
            self._wav_frames = 0
            self._wav_sr = 0
            self._wav_ch = 0
        return True

    def detach_wav_sink(self):
        """Tutup WAV sink dan kembalikan path jika berisi frame audio valid (> 44 byte header)."""
        with self._wav_lock:
            path = self._wav_path
            frames = self._wav_frames
            writer = self._wav_writer
            self._wav_path = None
            self._wav_writer = None
            self._wav_frames = 0
            self._wav_sr = 0
            self._wav_ch = 0
        if writer is not None:
            try:
                writer.close()
            except Exception:
                pass
        if path and frames > 0 and os.path.exists(path) and os.path.getsize(path) > 44:
            return path
        if path and os.path.exists(path):
            try:
                os.remove(path)
            except Exception:
                pass
        return None

    def _write_wav_chunk(self, raw_int16_bytes, sample_rate, channels):
        if not raw_int16_bytes:
            return
        with self._wav_lock:
            if self._wav_path is None:
                return
            try:
                ch = max(1, int(channels))
                sr = max(8000, int(sample_rate))
                if self._wav_writer is None:
                    parent = os.path.dirname(self._wav_path)
                    if parent:
                        os.makedirs(parent, exist_ok=True)
                    wf = wave.open(self._wav_path, "wb")
                    wf.setnchannels(ch)
                    wf.setsampwidth(2)
                    wf.setframerate(sr)
                    self._wav_writer = wf
                    self._wav_sr = sr
                    self._wav_ch = ch
                self._wav_writer.writeframes(raw_int16_bytes)
                self._wav_frames += len(raw_int16_bytes) // (2 * max(1, self._wav_ch))
            except Exception:
                pass

    def start(self):
        if self._running:
            return self
        self._running = True
        self._thread = threading.Thread(target=self._worker, daemon=True)
        self._thread.start()
        return self

    def _get_band_slices(self, n_fft, sample_rate):
        key = (n_fft, sample_rate)
        cached = self._bin_cache.get(key)
        if cached is not None:
            return cached
        freqs = np.fft.rfftfreq(n_fft, d=1.0 / max(8000, sample_rate))
        f_hi = min(8000.0, sample_rate * 0.45)
        edges = np.geomspace(45.0, max(120.0, f_hi), self._num_bands + 1)
        slices = []
        for i in range(self._num_bands):
            mask = (freqs >= edges[i]) & (freqs < edges[i + 1])
            idx = np.flatnonzero(mask)
            if idx.size == 0:
                nearest = int(np.argmin(np.abs(freqs - 0.5 * (edges[i] + edges[i + 1]))))
                idx = np.array([nearest], dtype=np.intp)
            slices.append(idx)
        self._bin_cache[key] = slices
        return slices

    def _process_chunk(self, mono_f32, sample_rate=48000):
        """Hitung RMS energy + spektrum log 20-band yang di-smooth EMA."""
        arr = np.asarray(mono_f32, dtype=np.float32).ravel()
        if arr.size < 32:
            return
        rms = float(np.sqrt(np.mean(arr * arr)))
        target_lvl = min(1.0, math.log1p(rms * 18.0) / 1.85)
        if target_lvl < 0.008:
            target_lvl = 0.0

        n_fft = min(1024, arr.size)
        win = np.hanning(n_fft).astype(np.float32)
        spec = np.abs(np.fft.rfft(arr[-n_fft:] * win)) / max(1.0, n_fft * 0.5)
        slices = self._get_band_slices(n_fft, int(sample_rate))
        raw_bands = []
        for idx in slices:
            mag = float(np.mean(spec[idx]))
            val = min(1.0, math.log1p(mag * 42.0) / 1.85)
            raw_bands.append(val)

        with self._lock:
            a_lvl = 0.42 if target_lvl > self._level else 0.20
            self._level = self._level + a_lvl * (target_lvl - self._level)
            if self._level < 0.004:
                self._level = 0.0
            for i, tv in enumerate(raw_bands):
                ab = 0.45 if tv > self._bands[i] else 0.24
                self._bands[i] = self._bands[i] + ab * (tv - self._bands[i])

    def _run_pyaudiowpatch(self):
        try:
            import pyaudiowpatch as pyaudio
        except Exception:
            return False
        pa = None
        stream = None
        try:
            pa = pyaudio.PyAudio()
            try:
                dev = pa.get_default_wasapi_loopback()
            except Exception:
                dev = next(pa.get_loopback_device_info_generator(), None)
            if not dev:
                return False
            ch = max(1, int(dev.get("maxInputChannels", 2)))
            sr = int(dev.get("defaultSampleRate", 48000))
            chunk = 1024
            stream = pa.open(
                format=pyaudio.paInt16,
                channels=ch,
                rate=sr,
                frames_per_buffer=chunk,
                input=True,
                input_device_index=dev["index"],
            )
            self.available = True
            self.backend_name = "pyaudiowpatch"
            while self._running:
                raw = stream.read(chunk, exception_on_overflow=False)
                self._write_wav_chunk(raw, sr, ch)
                pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
                mono = pcm.reshape(-1, ch).mean(axis=1) if ch > 1 else pcm
                self._process_chunk(mono, sr)
            return True
        except Exception:
            return False
        finally:
            if stream is not None:
                try:
                    stream.stop_stream()
                    stream.close()
                except Exception:
                    pass
            if pa is not None:
                try:
                    pa.terminate()
                except Exception:
                    pass

    def _run_soundcard(self):
        try:
            import soundcard as sc
        except Exception:
            return False
        try:
            spk = sc.default_speaker()
            mic = sc.get_microphone(id=str(spk.id), include_loopback=True)
            sr = 48000
            self.available = True
            self.backend_name = "soundcard"
            with mic.recorder(samplerate=sr, blocksize=1024) as rec:
                while self._running:
                    data = rec.record(numframes=1024)
                    ch = data.shape[1] if data.ndim > 1 else 1
                    pcm_i16 = (np.clip(data, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes()
                    self._write_wav_chunk(pcm_i16, sr, ch)
                    mono = np.mean(data, axis=1) if data.ndim > 1 else data
                    self._process_chunk(mono.astype(np.float32), sr)
            return True
        except Exception:
            return False

    def _worker(self):
        if self._run_pyaudiowpatch():
            return
        if self._run_soundcard():
            return
        self.available = False
        self.backend_name = "none"

    def get_state(self):
        with self._lock:
            return self._level, list(self._bands)

    def stop(self):
        self._running = False
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.0)
        self.detach_wav_sink()

def find_ffmpeg_exe():
    """Cari binary ffmpeg dari PATH sistem atau package opsional imageio-ffmpeg."""
    ff = shutil.which("ffmpeg")
    if ff:
        return ff
    try:
        import imageio_ffmpeg
        ff = imageio_ffmpeg.get_ffmpeg_exe()
        if ff:
            return ff
    except Exception:
        pass
    return None

class AsyncVideoRecorder:
    """Async MP4 recorder + anti-drift pacing + non-blocking background ffmpeg audio muxing."""
    def __init__(self, max_queue=120):
        self._max_queue = max_queue
        self._queue = queue.Queue(maxsize=max_queue)
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._recording = False
        self._writer = None
        self._thread = None
        self._mux_thread = None
        self._size = (0, 0)
        self._fps = float(TARGET_UI_FPS)
        self._sync_to_clock = True
        self._submitted_frames = 0
        self._start_t = 0.0
        self._final_path = None
        self._video_path = None
        self._wav_tmp_path = None
        self._ffmpeg_exe = None
        self._audio_analyzer = None
        self.last_save_mode = None
        self._status_events = queue.Queue()

    def is_recording(self):
        return self._recording

    def is_muxing(self):
        return bool(self._mux_thread is not None and self._mux_thread.is_alive())

    def poll_status(self):
        try:
            return self._status_events.get_nowait()
        except queue.Empty:
            return None

    def wait_mux(self, timeout=10.0):
        if self._mux_thread is not None and self._mux_thread.is_alive():
            self._mux_thread.join(timeout=timeout)
        if self._mux_thread is not None and not self._mux_thread.is_alive():
            self._mux_thread = None

    def elapsed_sec(self):
        if not self._recording:
            return 0.0
        return max(0.0, time.perf_counter() - self._start_t)

    def start(self, output_path, width, height, fps=TARGET_UI_FPS, audio_analyzer=None, sync_to_clock=True):
        if self.is_muxing():
            return False
        if self._recording:
            self.stop(wait_mux=True)
        parent = os.path.dirname(output_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        w_int, h_int = max(16, int(width)), max(16, int(height))

        ffmpeg_exe = find_ffmpeg_exe()
        want_mux = bool(audio_analyzer is not None and ffmpeg_exe)
        if want_mux:
            base, ext = os.path.splitext(output_path)
            ext = ext or ".mp4"
            video_path = f"{base}_tmp{ext}"
            wav_tmp = f"{base}_tmp.wav"
        else:
            video_path = output_path
            wav_tmp = None

        fourcc = cv2.VideoWriter_fourcc(*"mp4v")
        writer = cv2.VideoWriter(video_path, fourcc, float(fps), (w_int, h_int))
        if not writer or not writer.isOpened():
            if writer:
                writer.release()
            return False

        self._queue = queue.Queue(maxsize=self._max_queue)
        self._stop_event.clear()
        with self._lock:
            self._writer = writer
            self._size = (w_int, h_int)
            self._fps = max(1.0, float(fps))
            self._sync_to_clock = bool(sync_to_clock)
            self._submitted_frames = 0
            self._start_t = time.perf_counter()
            self._final_path = output_path
            self._video_path = video_path
            self._wav_tmp_path = wav_tmp
            self._ffmpeg_exe = ffmpeg_exe if want_mux else None
            self._audio_analyzer = audio_analyzer if want_mux else None
            self.last_save_mode = None
            self._recording = True
        if want_mux:
            audio_analyzer.attach_wav_sink(wav_tmp)
        self._thread = threading.Thread(target=self._worker, daemon=True)
        self._thread.start()
        return True

    def submit(self, frame_bgr, timestamp=None):
        if not self._recording or frame_bgr is None:
            return False
        if self._sync_to_clock:
            now_p = time.perf_counter() if timestamp is None else float(timestamp)
            elapsed = max(0.0, now_p - self._start_t)
            target_frames = max(1, int(round(elapsed * self._fps)) + 1)
            delta = target_frames - self._submitted_frames
            if delta <= 0:
                return False
            repeat = min(delta, 6)
        else:
            repeat = 1

        tw, th = self._size
        fh, fw = frame_bgr.shape[:2]
        if (fw, fh) != (tw, th):
            item = cv2.resize(frame_bgr, (tw, th), interpolation=cv2.INTER_LINEAR)
        else:
            item = frame_bgr.copy()
        try:
            self._queue.put_nowait((item, repeat))
            self._submitted_frames += repeat
            return True
        except queue.Full:
            return False

    def _worker(self):
        try:
            while not (self._stop_event.is_set() and self._queue.empty()):
                try:
                    entry = self._queue.get(timeout=0.05)
                except queue.Empty:
                    continue
                if entry is None:
                    continue
                frame, repeat = entry
                if frame is not None and self._writer is not None:
                    for _ in range(max(1, int(repeat))):
                        self._writer.write(frame)
        finally:
            with self._lock:
                if self._writer is not None:
                    try:
                        self._writer.release()
                    except Exception:
                        pass
                    self._writer = None

    def _safe_remove(self, path):
        if path and os.path.exists(path):
            try:
                os.remove(path)
            except Exception:
                pass

    def _finalize_recording(self, writer_thread, video_path, wav_path, final_path, ffmpeg_exe):
        if writer_thread is not None and writer_thread.is_alive():
            writer_thread.join(timeout=8.0)
        with self._lock:
            if self._writer is not None:
                try:
                    self._writer.release()
                except Exception:
                    pass
                self._writer = None

        if wav_path and ffmpeg_exe and os.path.exists(wav_path) and os.path.exists(video_path):
            cmd = [
                ffmpeg_exe, "-y",
                "-i", video_path,
                "-i", wav_path,
                "-c:v", "copy",
                "-c:a", "aac",
                "-b:a", "192k",
                "-shortest",
                final_path,
            ]
            try:
                res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=60)
                if res.returncode == 0 and os.path.exists(final_path) and os.path.getsize(final_path) > 0:
                    self._safe_remove(video_path)
                    self._safe_remove(wav_path)
                    self.last_save_mode = "with_audio"
                    self._status_events.put(("SAVED WITH AUDIO", final_path))
                    return
            except Exception:
                pass

        if video_path and final_path and video_path != final_path and os.path.exists(video_path):
            try:
                os.replace(video_path, final_path)
            except Exception:
                pass
        if wav_path:
            self._safe_remove(wav_path)
        self.last_save_mode = "video_only"
        if final_path:
            self._status_events.put(("SAVED (VIDEO ONLY)", final_path))

    def stop(self, wait_mux=False):
        if not self._recording and self._thread is None:
            if wait_mux:
                self.wait_mux(timeout=10.0)
            return None
        self._recording = False
        self._stop_event.set()
        valid_wav = self._audio_analyzer.detach_wav_sink() if self._audio_analyzer is not None else None
        if self._wav_tmp_path and valid_wav is None:
            self._safe_remove(self._wav_tmp_path)

        w_thr = self._thread
        v_path = self._video_path
        f_path = self._final_path
        ff_exe = self._ffmpeg_exe
        self._thread = None
        self._audio_analyzer = None
        self._video_path = None
        self._wav_tmp_path = None
        self._ffmpeg_exe = None

        if valid_wav and ff_exe:
            self.last_save_mode = "muxing"
            self._mux_thread = threading.Thread(
                target=self._finalize_recording,
                args=(w_thr, v_path, valid_wav, f_path, ff_exe),
                daemon=True,
            )
            self._mux_thread.start()
            if wait_mux:
                self.wait_mux(timeout=10.0)
        else:
            self._finalize_recording(w_thr, v_path, None, f_path, None)
        return f_path

# --- 4. SETUP MEDIAPIPE & MAIN LOOP ---
base_options = python.BaseOptions(model_asset_path=get_resource_path("hand_landmarker.task"))
options = vision.HandLandmarkerOptions(
    base_options=base_options,
    running_mode=vision.RunningMode.VIDEO,
    num_hands=2,
    min_hand_detection_confidence=0.7,
    min_tracking_confidence=0.7
)
detector = vision.HandLandmarker.create_from_options(options)

HAND_CONNECTIONS = [
    (0, 1), (1, 2), (2, 3), (3, 4),
    (0, 5), (5, 6), (6, 7), (7, 8),
    (5, 9), (9, 10), (10, 11), (11, 12),
    (9, 13), (13, 14), (14, 15), (15, 16),
    (13, 17), (0, 17), (17, 18), (18, 19), (19, 20)
]

last_action_time = 0
last_toggle_time = 0
COOLDOWN = 1.1
THREE_COOLDOWN = 0.65
TOGGLE_COOLDOWN = 1.4

view_mode = "player"  # "player" | "wall" | "carousel"
grid_open = False
carousel_index = 0
carousel_entry_grace_until = 0.0
entry_point_lock = False
locked_wall_idx = None
last_wall_hovered_idx = -1
POINT_HOLD_DURATION = 1.0
point_target = None
point_hold_start = None
was_point_triggered = False
point_off_frames = 0
last_seen_np_seq = 0
was_three_pause = False
three_on_frames = 0
three_off_frames = 0
was_peace = False
peace_on_frames = 0
peace_off_frames = 0
was_pistol = False
pistol_dir = None
pistol_on_frames = 0
pistol_off_frames = 0
gesture_enabled = True
show_debug_skeleton = False
show_perf_hud = False
audio_reactive_enabled = True
lyrics_enabled = True
show_help_overlay = False
app_start_time = None
parallax_x = 0.0
parallax_y = 0.0
theme_index = 0
current_theme = THEME_PRESETS[theme_index]
hand_trail = deque(maxlen=MAX_TRAIL_POINTS)
beat_particles = []
prev_audio_level = 0.0
is_fullscreen = False
palm_hold_start = None
PALM_HOLD_DURATION = 1.0
was_palm_toggle = False
palm_off_frames = 0
prev_two_palms = None
last_two_palms_still = False
last_det_seq = -1
ui_fps = 60.0
prev_loop_t = None
last_canvas_size = (TARGET_W, TARGET_H)
cursor_x, cursor_y = None, None
status_text = ""
status_timer = 0

cam = None
tracker = None
audio_analyzer = None
lyrics_manager = None
recorder = None

try:
    user_config = load_user_config()
    if user_config["theme"] in THEME_PRESETS:
        theme_index = THEME_PRESETS.index(user_config["theme"])
        current_theme = THEME_PRESETS[theme_index]
    audio_reactive_enabled = bool(user_config["audio_reactive_enabled"])
    lyrics_enabled = bool(user_config["lyrics_enabled"])
    show_debug_skeleton = bool(user_config["show_wireframe"])
    show_perf_hud = bool(user_config["show_perf_hud"])

    cli_args = parse_args()
    active_cam_index = resolve_startup_cam_index(cli_args, user_config)
    cam = ThreadedCamera(active_cam_index, TARGET_W, TARGET_H, 60).start()
    tracker = AsyncHandTracker(detector, det_h=270).start()
    audio_analyzer = AudioReactiveAnalyzer(num_bands=AUDIO_NUM_BANDS).start()
    lyrics_manager = AsyncLyricsManager().start()
    recorder = AsyncVideoRecorder(max_queue=120)

    cv2.namedWindow(WINDOW_NAME, cv2.WINDOW_NORMAL)
    cv2.resizeWindow(WINDOW_NAME, TARGET_W, TARGET_H)
    print(f"AR Music Gesture Player (60 FPS | Cam #{active_cam_index} | Theme {current_theme}). Peace = Wall/Player | Cubit = Carousel | Tunjuk 1s = Next/Prev | 3 Jari = Play/Pause | 2 Telapak/'m' = ON/OFF | 'h'/'l'/'c'/'t'/'g'/'['/']'/'f'/'d'/'p'/'a'/'r'/'q'.")

    while cam.is_open():
        loop_t = time.perf_counter()
        loop_dt = 0.0167 if prev_loop_t is None else max(0.001, min(0.05, loop_t - prev_loop_t))
        prev_loop_t = loop_t
        ui_fps = 0.90 * ui_fps + 0.10 * (1.0 / loop_dt)

        raw_frame, frame_id, cam_fps = cam.get_latest()
        if raw_frame is None:
            if (cv2.waitKey(1) & 0xFF) == ord('q'):
                break
            continue

        canvas_w, canvas_h = get_canvas_size(is_fullscreen)
        if (canvas_w, canvas_h) != last_canvas_size:
            last_canvas_size = (canvas_w, canvas_h)
            smoothed_landmarks = None
            cursor_x, cursor_y = None, None

        w, h = canvas_w, canvas_h
        tracker.submit(raw_frame, frame_id, canvas_w, canvas_h)
        hands, det_seq, mp_ms = tracker.get_latest()
        has_new_det = (det_seq != last_det_seq)
        if has_new_det:
            last_det_seq = det_seq

        now = time.time()
        if app_start_time is None:
            app_start_time = now
        rec_evt = recorder.poll_status()
        if rec_evt is not None:
            rec_tag, rec_saved = rec_evt
            status_text = f"{rec_tag}: {os.path.basename(rec_saved)}"
            status_timer = now

        # Auto-sinkronkan carousel_index ketika now_playing berubah dari browser (di luar manual lock)
        if now_playing_seq != last_seen_np_seq:
            last_seen_np_seq = now_playing_seq
            if lyrics_manager is not None:
                lyrics_manager.request_track(now_playing.get("artist", ""), now_playing.get("title", ""))
            if now >= carousel_manual_lock_until and point_hold_start is None and grid_items:
                matched_idx = find_matching_grid_index(now_playing, grid_items)
                if matched_idx != -1:
                    carousel_index = matched_idx

        cursor_pos = None
        palm_px = None
        two_palm_pxs = []
        pinching = False
        pinch_dist = 1.0
        three_now = False
        current_pistol_dir = None
        detected_point_target = None
        active_hint_mode = None
        two_finger_pistol = False

        # 1. Cek Hold-to-Toggle ON/OFF: WAJIB 2 telapak tangan terbuka dan diam sekaligus
        two_palms_still = False
        if len(hands) >= 2 and is_open_palm(hands[0]) and is_open_palm(hands[1]):
            cur_palms = sorted([(hands[0][9].x, hands[0][9].y), (hands[1][9].x, hands[1][9].y)], key=lambda p: p[0])
            if has_new_det:
                if prev_two_palms is None:
                    m0 = m1 = 0.0
                else:
                    m0 = math.hypot(cur_palms[0][0] - prev_two_palms[0][0], cur_palms[0][1] - prev_two_palms[0][1])
                    m1 = math.hypot(cur_palms[1][0] - prev_two_palms[1][0], cur_palms[1][1] - prev_two_palms[1][1])
                prev_two_palms = cur_palms
                last_two_palms_still = (m0 < 0.025 and m1 < 0.025)
            two_palms_still = last_two_palms_still
            if two_palms_still:
                two_palm_pxs = [(int(p[0] * w), int(p[1] * h)) for p in cur_palms]
        else:
            prev_two_palms = None
            last_two_palms_still = False

        if two_palms_still:
            palm_off_frames = 0
            if not was_palm_toggle:
                if palm_hold_start is None:
                    palm_hold_start = now
                elif now - palm_hold_start >= PALM_HOLD_DURATION:
                    gesture_enabled = not gesture_enabled
                    was_palm_toggle = True
                    palm_hold_start = None
                    status_timer = now
                    if not gesture_enabled:
                        # Pertahankan view_mode saat ini (player / wall / carousel), hanya hentikan deteksi & reset lock
                        point_target = None
                        point_hold_start = None
                        was_point_triggered = False
                        entry_point_lock = False
                        point_off_frames = 0
                        locked_wall_idx = None
                        last_wall_hovered_idx = -1
                        was_three_pause = False
                        three_on_frames = 0
                        three_off_frames = 0
                        was_peace = False
                        peace_on_frames = 0
                        peace_off_frames = 0
                        was_pistol = False
                        pistol_on_frames = 0
                        pistol_off_frames = 0
                        pistol_dir = None
                        cursor_x, cursor_y = None, None
                        status_text = "GESTURE: OFF"
                    else:
                        last_action_time = now
                        last_toggle_time = now
                        status_text = "GESTURE: ON"
        else:
            palm_hold_start = None
            if has_new_det:
                palm_off_frames += 1
                if palm_off_frames >= 8:
                    was_palm_toggle = False

        # 2. Kontrol musik & interpolasi 60 FPS menggunakan tangan utama (hands[0])
        if hands:
            hand = hands[0]
            thumb, index, palm = hand[4], hand[8], hand[9]
            palm_px = (int(palm.x * w), int(palm.y * h))

            smoothed_landmarks, landmark_speeds, tracker_session_id = smooth_hand_landmarks(
                hand, w, h, loop_dt, smoothed_landmarks, landmark_speeds, tracker_session_id
            )

            if gesture_enabled and not two_palms_still:
                raw_x, raw_y = int(index.x * w), int(index.y * h)

                # Smoothing kursor telunjuk berbasis dt agar tidak gemetar di 60 FPS
                if cursor_x is None:
                    cursor_x, cursor_y = raw_x, raw_y
                else:
                    c_alpha = 1.0 - math.exp(-loop_dt * 20.0)
                    cursor_x = int(round(cursor_x + c_alpha * (raw_x - cursor_x)))
                    cursor_y = int(round(cursor_y + c_alpha * (raw_y - cursor_y)))
                cursor_pos = (cursor_x, cursor_y)

                pinch_dist = math.hypot(thumb.x - index.x, thumb.y - index.y)
                pinching = pinch_dist < 0.045

                # Cek Toggle Mode dengan Pose Peace (2 jari) + hysteresis (counter dihitung per deteksi baru)
                peace_now = is_peace_sign(hand)
                if peace_now:
                    if has_new_det:
                        peace_on_frames += 1
                        peace_off_frames = 0
                    active_hint_mode = "peace"
                else:
                    if has_new_det:
                        peace_off_frames += 1
                        peace_on_frames = 0
                        if peace_off_frames >= 10:
                            was_peace = False

                if peace_now or was_peace:
                    pinching = False
                    if not was_peace and peace_on_frames >= 4 and (now - last_toggle_time > TOGGLE_COOLDOWN):
                        if view_mode == "player":
                            view_mode = "wall"
                            ui_anim["wall_pop"] = 1.0
                            grid_request_pending = True
                            send_command("request_grid")
                            status_text = "ALBUM WALL"
                        else:
                            view_mode = "player"
                            status_text = "PLAYER"
                        grid_open = (view_mode != "player")
                        was_peace = True
                        last_toggle_time = now
                        last_action_time = now
                        was_three_pause = False
                        three_on_frames = 0
                        point_target = None
                        point_hold_start = None
                        was_point_triggered = False
                        entry_point_lock = False
                        point_off_frames = 0
                        locked_wall_idx = None
                        last_wall_hovered_idx = -1
                        status_timer = now

                # Mode Wall: Pinch Drift Lock — bekukan target kartu saat jari mulai merapat (< 0.085), lepas di > 0.105
                elif view_mode == "wall":
                    if pinch_dist < 0.085:
                        if locked_wall_idx is None and 0 <= last_wall_hovered_idx < len(grid_items):
                            locked_wall_idx = last_wall_hovered_idx
                    elif pinch_dist > 0.105:
                        locked_wall_idx = None

                # Mode Player: 3-Jari Play/Pause & Pistol Next/Prev
                elif view_mode == "player":
                    three_now = is_three_finger_pause(hand)
                    if three_now:
                        active_hint_mode = "three_pause"
                    elif not was_three_pause:
                        current_pistol_dir = get_pistol_direction(hand)
                        if current_pistol_dir is not None:
                            active_hint_mode = "pistol"
                            wrist = hand[0]
                            two_finger_pistol = math.hypot(hand[12].x - wrist.x, hand[12].y - wrist.y) > math.hypot(hand[10].x - wrist.x, hand[10].y - wrist.y)

                # Mode Carousel: 3-Jari Play/Pause + Tunjuk Album Samping 1 Detik (patuhi grace period masuk)
                elif view_mode == "carousel":
                    three_now = is_three_finger_pause(hand)
                    if three_now or was_three_pause:
                        if three_now:
                            active_hint_mode = "three_pause"
                    elif now >= carousel_entry_grace_until:
                        left_rect, right_rect = get_carousel_side_rects(w, h)
                        detected_point_target = get_carousel_point_target(hand, left_rect, right_rect, w, h)
        else:
            smoothed_landmarks, landmark_speeds, tracker_session_id = smooth_hand_landmarks(
                None, w, h, loop_dt, smoothed_landmarks, landmark_speeds, tracker_session_id
            )
            if has_new_det:
                peace_off_frames += 1
                peace_on_frames = 0
                if peace_off_frames >= 10:
                    was_peace = False
            locked_wall_idx = None
            last_wall_hovered_idx = -1
            cursor_x, cursor_y = None, None

        if view_mode != "wall" or not gesture_enabled or two_palms_still:
            locked_wall_idx = None
            if view_mode != "wall":
                last_wall_hovered_idx = -1

        # Hysteresis + Hold 1.0s + State Lock untuk Menunjuk Album Samping di Carousel
        point_progress = 0.0
        point_remaining = POINT_HOLD_DURATION
        if detected_point_target is not None:
            point_off_frames = 0
            if detected_point_target != point_target:
                point_target = detected_point_target
                point_hold_start = now if not was_point_triggered else None
            if not entry_point_lock:
                active_hint_mode = "carousel_point"
            if not was_point_triggered:
                if point_hold_start is None:
                    point_hold_start = now
                elapsed_pt = now - point_hold_start
                point_progress = min(1.0, max(0.0, elapsed_pt / POINT_HOLD_DURATION))
                point_remaining = max(0.0, POINT_HOLD_DURATION - elapsed_pt)
                if elapsed_pt >= POINT_HOLD_DURATION:
                    n_items = len(grid_items)
                    if detected_point_target == "right":
                        carousel_index = (carousel_index + 1) % n_items if n_items > 0 else carousel_index + 1
                        if n_items > 0:
                            send_command("play_grid_item", make_play_grid_payload(carousel_index, grid_items[carousel_index]))
                        else:
                            send_command("next")
                        status_text = "NEXT >>"
                    else:
                        carousel_index = (carousel_index - 1) % n_items if n_items > 0 else carousel_index - 1
                        if n_items > 0:
                            send_command("play_grid_item", make_play_grid_payload(carousel_index, grid_items[carousel_index]))
                        else:
                            send_command("prev")
                        status_text = "<< PREV"
                    begin_track_switch(now)
                    was_point_triggered = True
                    entry_point_lock = False
                    point_hold_start = None
                    point_progress = 1.0
                    point_remaining = 0.0
                    last_action_time = now
                    status_timer = now
        else:
            point_hold_start = None
            point_target = None
            if has_new_det and now >= carousel_entry_grace_until:
                point_off_frames += 1
                if point_off_frames >= 6:
                    was_point_triggered = False
                    entry_point_lock = False

        # Hysteresis + state lock untuk Pose 3 Jari (Play / Pause) — aktif di Player & Carousel
        if three_now:
            if has_new_det:
                three_on_frames += 1
                three_off_frames = 0
            if not was_three_pause and three_on_frames >= 4 and (now - last_action_time > THREE_COOLDOWN):
                send_command("play_pause")
                status_text = "PLAY / PAUSE"
                status_timer = now
                last_action_time = now
                was_three_pause = True
                ui_anim["card_pulse_y"] = -4.0
        else:
            if has_new_det:
                three_off_frames += 1
                three_on_frames = 0
                if three_off_frames >= 4:
                    was_three_pause = False

        # Hysteresis + state lock untuk gestur Pistol (Skip Next / Prev) — khusus mode Player
        if current_pistol_dir is not None:
            if current_pistol_dir != pistol_dir:
                pistol_dir = current_pistol_dir
                pistol_on_frames = 1
            elif has_new_det:
                pistol_on_frames += 1
            pistol_off_frames = 0
            if not was_pistol and pistol_on_frames >= 3 and (now - last_action_time > COOLDOWN):
                if current_pistol_dir == "right":
                    send_command("next")
                    status_text = "NEXT >>"
                    ui_anim["card_pulse_x"] = 22.0
                else:
                    send_command("prev")
                    status_text = "<< PREV"
                    ui_anim["card_pulse_x"] = -22.0
                was_pistol = True
                last_action_time = now
                status_timer = now
        else:
            if has_new_det:
                pistol_off_frames += 1
                pistol_on_frames = 0
                pistol_dir = None
                if pistol_off_frames >= 6:
                    was_pistol = False

        # Sinkronkan grid_open dengan view_mode
        grid_open = (view_mode != "player")

        # --- UPDATE ANIMASI & RENDER UI NATIVE HIGH-DPI 60 FPS ---
        in_entry_grace = (view_mode == "carousel" and (now < carousel_entry_grace_until or entry_point_lock))
        ui_anim["point_target"] = point_target if (view_mode == "carousel" and not was_point_triggered and not in_entry_grace) else None
        ui_anim["point_progress"] = point_progress if (view_mode == "carousel" and not was_point_triggered and not in_entry_grace) else 0.0
        ui_anim["gesture_hint"] = {
            "mode": active_hint_mode if not (in_entry_grace and active_hint_mode == "carousel_point") else None,
            "view_mode": view_mode,
            "pinch_dist": pinch_dist,
            "pistol_dir": current_pistol_dir,
            "two_finger_pistol": two_finger_pistol,
            "point_target": None if in_entry_grace else point_target,
            "point_remaining": point_remaining,
            "point_locked": bool(was_point_triggered and not in_entry_grace),
            "three_locked": bool(was_three_pause or (now - last_action_time <= THREE_COOLDOWN)),
            "is_playing": bool(now_playing.get("is_playing", False)),
        }
        update_ui_anim(
            now, grid_open, now_playing, pinching, mode=view_mode,
            carousel_target=carousel_index, carousel_count=len(grid_items), dt_override=loop_dt,
            items=grid_items, hovered_idx=last_wall_hovered_idx, locked_idx=locked_wall_idx
        )

        active_accent = get_theme_accent_bgr(current_theme)
        bg_alpha = (1.0 - 0.28 * ease_out_cubic(ui_anim["grid_anim"])) * (1.0 - 0.40 * ease_out_cubic(ui_anim["carousel_anim"]))
        atm_tint = 0.065 * max(ease_out_cubic(ui_anim["grid_anim"]), ease_out_cubic(ui_anim["carousel_anim"])) if current_theme == "DYNAMIC ALBUM" else 0.0
        frame = prepare_canvas_frame(raw_frame, frame_id, canvas_w, canvas_h, dim_alpha=bg_alpha, tint_bgr=active_accent, tint_strength=atm_tint)

        if hands and gesture_enabled and not two_palms_still and show_debug_skeleton:
            dbg_hand = hands[0]
            for start_idx, end_idx in HAND_CONNECTIONS:
                x1, y1 = int(dbg_hand[start_idx].x * w), int(dbg_hand[start_idx].y * h)
                x2, y2 = int(dbg_hand[end_idx].x * w), int(dbg_hand[end_idx].y * h)
                cv2.line(frame, (x1, y1), (x2, y2), (0, 255, 0), 1)

        if audio_reactive_enabled and now_playing.get("is_playing"):
            a_level, a_bands = audio_analyzer.get_state()
        else:
            a_level, a_bands = 0.0, None

        ui_scale_cur = max(0.65, h / 720.0)
        p_nx, p_ny = (hands[0][9].x, hands[0][9].y) if (hands and gesture_enabled and not two_palms_still) else (None, None)
        parallax_x, parallax_y = update_hand_parallax(parallax_x, parallax_y, p_nx, p_ny, loop_dt, current_theme)
        par_tuple = (parallax_x, parallax_y)

        lyric_active, lyric_next = "", ""
        if lyrics_enabled and view_mode in ("player", "carousel") and lyrics_manager is not None:
            can_show_lyrics = True
            if view_mode == "carousel" and grid_items:
                cur_c_item = grid_items[carousel_index % len(grid_items)]
                can_show_lyrics = item_matches_now_playing(cur_c_item, now_playing)
            if can_show_lyrics:
                lyric_active, lyric_next = lyrics_manager.get_synced_lines(
                    ui_anim["display_current_sec"], live_fallback=now_playing.get("live_lyric", "")
                )

        if lyric_active != ui_anim.get("last_lyric_line", ""):
            ui_anim["last_lyric_line"] = lyric_active
            ui_anim["lyric_fade"] = 0.0 if lyric_active else 1.0
        elif ui_anim.get("lyric_fade", 1.0) < 1.0:
            ui_anim["lyric_fade"] = min(1.0, ui_anim["lyric_fade"] + loop_dt / 0.20)

        want_player_lift = 1.0 if (view_mode == "player" and lyrics_enabled and bool(lyric_active or lyric_next)) else 0.0
        ui_anim["player_lyrics_lift"] = exp_smooth(ui_anim.get("player_lyrics_lift", 0.0), want_player_lift, 12.0, loop_dt)

        tip_for_trail = (
            smoothed_landmarks[8]
            if (gesture_enabled and not two_palms_still and smoothed_landmarks is not None and len(smoothed_landmarks) > 8)
            else None
        )
        update_hand_trail(hand_trail, tip_for_trail, current_theme)
        particle_origin = palm_px if palm_px is not None else (w * 0.5, h - _sc(64, ui_scale_cur))
        prev_audio_level = update_beat_particles(
            beat_particles, loop_dt, a_level, prev_audio_level, particle_origin, w, h, ui_scale_cur,
            enabled=bool(audio_reactive_enabled and now_playing.get("is_playing")),
            theme_name=current_theme,
        )
        draw_beat_particles(frame, beat_particles, ui_scale_cur, accent_bgr=active_accent, theme_name=current_theme)

        if ui_anim["card_anim"] > 0.02:
            lift_px = int(round(ui_anim["player_lyrics_lift"] * _sc(48, ui_scale_cur)))
            draw_ar_card(
                frame, now_playing, audio_level=a_level, audio_bands=a_bands,
                accent_bgr=active_accent, theme_name=current_theme,
                bottom_lift_px=lift_px, parallax=par_tuple,
            )

        hovered_idx = -1
        if ui_anim["grid_anim"] > 0.02:
            wall_ptr = cursor_pos if view_mode == "wall" else None
            hovered_idx = draw_ar_grid(
                frame, grid_items, wall_ptr, locked_idx=locked_wall_idx, dim_applied=True,
                accent_bgr=active_accent, theme_name=current_theme, parallax=par_tuple,
            )
            if view_mode == "wall" and locked_wall_idx is None:
                last_wall_hovered_idx = hovered_idx

        if ui_anim["carousel_anim"] > 0.02:
            draw_ar_carousel(
                frame, grid_items, now_playing, carousel_index, now_ts=now, dim_applied=True,
                audio_level=a_level, audio_bands=a_bands, accent_bgr=active_accent,
                theme_name=current_theme, parallax=par_tuple,
            )

        if lyrics_enabled and view_mode in ("player", "carousel") and (lyric_active or lyric_next):
            lyr_alpha = ease_out_cubic(ui_anim["card_anim"] if view_mode == "player" else ui_anim["carousel_anim"])
            draw_lyrics_overlay(
                frame, lyric_active, lyric_next, line_fade=ui_anim.get("lyric_fade", 1.0),
                mode=view_mode, accent_bgr=active_accent, theme_name=current_theme, alpha_scale=lyr_alpha,
            )

        if gesture_enabled and not two_palms_still:
            draw_hand_trail(frame, hand_trail, ui_scale_cur, accent_bgr=active_accent, theme_name=current_theme)
            draw_hand_visual(frame, cursor_pos, palm_px, grid_open, pinching, now, audio_level=a_level, accent_bgr=active_accent, theme_name=current_theme)

        # Stage 1 -> Stage 2: Cubit (Pinch) pada album yang terkunci/fokus di Wall -> masuk Carousel + grace 0.9s
        pick_wall_idx = locked_wall_idx if (locked_wall_idx is not None and 0 <= locked_wall_idx < len(grid_items)) else hovered_idx
        if view_mode == "wall" and pick_wall_idx != -1 and pinching and (now - last_action_time > COOLDOWN):
            chosen = grid_items[pick_wall_idx]
            carousel_index = pick_wall_idx
            ui_anim["carousel_anim_pos"] = float(carousel_index)
            send_command("play_grid_item", make_play_grid_payload(pick_wall_idx, chosen))
            begin_track_switch(now)
            status_text = chosen.get("title", "")[:22] or "CAROUSEL"
            status_timer = now
            last_action_time = now
            view_mode = "carousel"
            grid_open = True
            carousel_entry_grace_until = now + 0.9
            was_three_pause = False
            point_target = None
            point_hold_start = None
            was_point_triggered = True
            entry_point_lock = True
            point_off_frames = 0
            locked_wall_idx = None
            last_wall_hovered_idx = -1

        # Cincin progres hold 2 telapak tangan (tampil saat kedua telapak mulai ditahan, termasuk saat OFF)
        if palm_hold_start is not None and two_palm_pxs:
            hold_ratio = min(1.0, max(0.0, (now - palm_hold_start) / PALM_HOLD_DURATION))
            draw_hold_ring(frame, two_palm_pxs, hold_ratio, gesture_enabled)

        # HUD Minimalis + Toast -> kirim frame bersih ke MP4 recorder SEBELUM overlay Perf HUD, REC badge, & Help
        draw_hud(frame, bool(connected_clients), gesture_enabled, accent_bgr=active_accent, theme_name=current_theme)
        draw_toast(frame, status_text, now - status_timer)
        if recorder.is_recording():
            recorder.submit(frame)
        if show_perf_hud:
            draw_perf_hud(frame, ui_fps, cam_fps, mp_ms)
        if recorder.is_recording():
            draw_rec_badge(frame, recorder.elapsed_sec(), below_perf_hud=show_perf_hud)
        if show_help_overlay:
            draw_help_overlay(frame, theme_name=current_theme, accent_bgr=active_accent)
        else:
            draw_startup_hint(frame, now - app_start_time)

        cv2.imshow(WINDOW_NAME, frame)
        key = cv2.waitKey(1) & 0xFF
        if key == ord('q'):
            break
        elif key == ord('h'):
            show_help_overlay = not show_help_overlay
        elif key == ord('l'):
            lyrics_enabled = not lyrics_enabled
            status_text = "LYRICS: ON" if lyrics_enabled else "LYRICS: OFF"
            status_timer = now
            save_user_config({
                "theme": current_theme,
                "cam_index": getattr(cam, "_cam_index", 0),
                "audio_reactive_enabled": audio_reactive_enabled,
                "lyrics_enabled": lyrics_enabled,
                "show_wireframe": show_debug_skeleton,
                "show_perf_hud": show_perf_hud,
            })
        elif key == ord('f'):
            is_fullscreen = not is_fullscreen
            cv2.setWindowProperty(
                WINDOW_NAME,
                cv2.WND_PROP_FULLSCREEN,
                cv2.WINDOW_FULLSCREEN if is_fullscreen else cv2.WINDOW_NORMAL
            )
        elif key == ord('d'):
            show_debug_skeleton = not show_debug_skeleton
            status_text = "DEBUG: ON" if show_debug_skeleton else "DEBUG: OFF"
            status_timer = now
            save_user_config({
                "theme": current_theme,
                "cam_index": getattr(cam, "_cam_index", 0),
                "audio_reactive_enabled": audio_reactive_enabled,
                "lyrics_enabled": lyrics_enabled,
                "show_wireframe": show_debug_skeleton,
                "show_perf_hud": show_perf_hud,
            })
        elif key == ord('p'):
            show_perf_hud = not show_perf_hud
            status_text = "PERF HUD: ON" if show_perf_hud else "PERF HUD: OFF"
            status_timer = now
            save_user_config({
                "theme": current_theme,
                "cam_index": getattr(cam, "_cam_index", 0),
                "audio_reactive_enabled": audio_reactive_enabled,
                "lyrics_enabled": lyrics_enabled,
                "show_wireframe": show_debug_skeleton,
                "show_perf_hud": show_perf_hud,
            })
        elif key == ord('a'):
            audio_reactive_enabled = not audio_reactive_enabled
            status_text = "AUDIO REACTIVE: ON" if audio_reactive_enabled else "AUDIO REACTIVE: OFF"
            status_timer = now
            save_user_config({
                "theme": current_theme,
                "cam_index": getattr(cam, "_cam_index", 0),
                "audio_reactive_enabled": audio_reactive_enabled,
                "lyrics_enabled": lyrics_enabled,
                "show_wireframe": show_debug_skeleton,
                "show_perf_hud": show_perf_hud,
            })
        elif key == ord('r'):
            if not recorder.is_recording():
                if recorder.is_muxing():
                    status_text = "MUXING AUDIO..."
                else:
                    rec_name = f"soundcloud_ar_{datetime.now().strftime('%Y%m%d_%H%M%S')}.mp4"
                    rec_path = os.path.join(get_app_dir(), "recordings", rec_name)
                    if recorder.start(rec_path, w, h, fps=TARGET_UI_FPS, audio_analyzer=audio_analyzer):
                        status_text = f"REC {w}x{h} 60FPS"
                    else:
                        status_text = "REC FAILED"
            else:
                saved = recorder.stop(wait_mux=False)
                if recorder.is_muxing():
                    status_text = "MUXING AUDIO..."
                else:
                    recorder.poll_status()
                    status_text = f"SAVED (VIDEO ONLY): {os.path.basename(saved)}" if saved else "REC STOPPED"
            status_timer = now
        elif key == ord('t'):
            theme_index = (theme_index + 1) % len(THEME_PRESETS)
            current_theme = THEME_PRESETS[theme_index]
            if current_theme == "MINIMAL":
                hand_trail.clear()
                beat_particles.clear()
            status_text = f"THEME: {current_theme}"
            status_timer = now
            save_user_config({
                "theme": current_theme,
                "cam_index": getattr(cam, "_cam_index", 0),
                "audio_reactive_enabled": audio_reactive_enabled,
                "lyrics_enabled": lyrics_enabled,
                "show_wireframe": show_debug_skeleton,
                "show_perf_hud": show_perf_hud,
            })
        elif key == ord('c'):
            if recorder.is_recording():
                status_text = "STOP REC TO SWITCH CAM"
            else:
                ok_sw, new_idx, new_res, _ = cam.switch_next_camera(max_index=4)
                if ok_sw and new_res is not None:
                    reset_canvas_cache()
                    smoothed_landmarks = None
                    cursor_x, cursor_y = None, None
                    status_text = f"CAMERA: #{new_idx} ({new_res[0]}x{new_res[1]})"
                    save_user_config({
                        "theme": current_theme,
                        "cam_index": int(new_idx),
                        "audio_reactive_enabled": audio_reactive_enabled,
                        "lyrics_enabled": lyrics_enabled,
                        "show_wireframe": show_debug_skeleton,
                        "show_perf_hud": show_perf_hud,
                    })
                else:
                    status_text = "ONLY 1 CAMERA FOUND"
            status_timer = now
        elif key == ord('g') and gesture_enabled:
            if view_mode == "player":
                view_mode = "wall"
                ui_anim["wall_pop"] = 1.0
                grid_request_pending = True
                send_command("request_grid")
            elif view_mode == "wall":
                view_mode = "carousel"
                if grid_items:
                    carousel_index = carousel_index % len(grid_items)
                ui_anim["carousel_anim_pos"] = float(carousel_index)
                carousel_entry_grace_until = now + 0.9
                was_point_triggered = True
                entry_point_lock = True
                locked_wall_idx = None
                last_wall_hovered_idx = -1
            else:
                view_mode = "player"
                was_point_triggered = False
                entry_point_lock = False
                locked_wall_idx = None
                last_wall_hovered_idx = -1
            grid_open = (view_mode != "player")
            was_three_pause = False
            point_target = None
            point_hold_start = None
            point_off_frames = 0
        elif key in (ord('['), ord('j')) and view_mode == "carousel":
            n_items = len(grid_items)
            carousel_index = (carousel_index - 1) % n_items if n_items > 0 else carousel_index - 1
            if n_items > 0:
                send_command("play_grid_item", make_play_grid_payload(carousel_index, grid_items[carousel_index]))
            else:
                send_command("prev")
            begin_track_switch(now)
            status_text = "<< PREV"
            status_timer = now
        elif key == ord(']') and view_mode == "carousel":
            n_items = len(grid_items)
            carousel_index = (carousel_index + 1) % n_items if n_items > 0 else carousel_index + 1
            if n_items > 0:
                send_command("play_grid_item", make_play_grid_payload(carousel_index, grid_items[carousel_index]))
            else:
                send_command("next")
            begin_track_switch(now)
            status_text = "NEXT >>"
            status_timer = now
        elif key == ord('m'):
            gesture_enabled = not gesture_enabled
            palm_hold_start = None
            status_timer = now
            if not gesture_enabled:
                # Pertahankan view_mode saat ini (player / wall / carousel), hanya hentikan deteksi & reset lock
                point_target = None
                point_hold_start = None
                was_point_triggered = False
                entry_point_lock = False
                point_off_frames = 0
                locked_wall_idx = None
                last_wall_hovered_idx = -1
                was_three_pause = False
                three_on_frames = 0
                three_off_frames = 0
                was_peace = False
                peace_on_frames = 0
                peace_off_frames = 0
                was_pistol = False
                pistol_on_frames = 0
                pistol_off_frames = 0
                pistol_dir = None
                cursor_x, cursor_y = None, None
                status_text = "GESTURE: OFF"
            else:
                last_action_time = now
                last_toggle_time = now
                status_text = "GESTURE: ON"

        try:
            if cv2.getWindowProperty(WINDOW_NAME, cv2.WND_PROP_VISIBLE) < 1:
                break
        except Exception:
            pass
        pace_frame(loop_t, TARGET_UI_FPS)
finally:
    save_user_config({
        "theme": current_theme,
        "cam_index": getattr(cam, "_cam_index", 0) if cam is not None else 0,
        "audio_reactive_enabled": audio_reactive_enabled,
        "lyrics_enabled": lyrics_enabled,
        "show_wireframe": show_debug_skeleton,
        "show_perf_hud": show_perf_hud,
    })
    if recorder is not None:
        recorder.stop(wait_mux=True)
        recorder.wait_mux(timeout=10.0)
    if lyrics_manager is not None:
        lyrics_manager.stop()
    if audio_analyzer is not None:
        audio_analyzer.stop()
    if tracker is not None:
        tracker.stop()
    if cam is not None:
        cam.stop()
    cv2.destroyAllWindows()
