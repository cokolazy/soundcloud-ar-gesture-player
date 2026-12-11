# AR Music Gesture Player

Kontroler musik **Augmented Reality** bergaya editorial TouchDesigner berbasis webcam **60 FPS** (`OpenCV` + `MediaPipe`) yang terhubung real-time ke **SoundCloud**, **YouTube Music**, **Spotify Web**, dan **Octave Streaming** via ekstensi Chrome WebSocket.

<!-- Preview Showcase Placeholder
![AR Music Gesture Player Demo Preview](docs/preview.gif)
-->

## Fitur Unggulan

- **Multi-Platform Browser Adapter**: Mendukung **SoundCloud** (`soundcloud.com`), **YouTube Music** (`music.youtube.com`), **Spotify Web** (`open.spotify.com`), dan **Octave Streaming** (`octavestreaming.com`) dengan format WebSocket seragam (`ws://localhost:8765`).
- **60 FPS Decoupled Pipeline**: `ThreadedCamera` (probe backend MSMF/DSHOW anti layar hitam) + `AsyncHandTracker` (MediaPipe VIDEO mode) + hybrid 60 FPS frame pacer.
- **Native High-DPI 1080p**: UI crisp di `1280x720` (windowed) maupun `1920x1080` (fullscreen/maximized).
- **Dynamic Visual AR Engine (`t`)**: 3 tema instan — `MONOCHROME`, `DYNAMIC ALBUM` (warna aksen elegan diekstrak 1x per sampul + transisi EMA halus), dan `MINIMAL` — lengkap dengan **Kinetic Hand Trail** serta **Beat Micro-Particles**.
- **2-Stage Spatial Browser (3D Cover Flow + Parallax)**: **Magnetic Fisheye Wall** (hingga 35 kartu album, baris sisa rata tengah) ke **3-Card 3D Perspective Cover Flow Carousel** (`cv2.warpPerspective` + directional shading + hand-driven multi-layer depth parallax).
- **Live Synced Lyrics (`l`)**: Background **LRCLIB API** fetcher (zero dependensi eksternal) + fallback lirik DOM Spotify/YouTube Music, tampilan 2-baris editorial dengan fade-in 200ms (atau 1 baris fokus di tema `MINIMAL`).
- **Audio-Reactive + Clean MP4 Muxing**: Micro spectrum `1px` 20-band lewat WASAPI loopback (`pyaudiowpatch`) serta rekam demo `1080p @ 60 FPS` bersih (`ffmpeg` muxing otomatis di background).
- **Persistent Config, Help Overlay (`h`), & Standalone Build**: Menyimpan preferensi otomatis ke `config.json` di sebelah aplikasi/`.exe`, panel cheat sheet cepat (`h`), pindah webcam dengan `c` (atau `--cam <index>`), atau build `.exe` mandiri lewat `build_exe.bat`.

## Struktur Folder

```text
.
├── soundcloud_ar_player.py       # Aplikasi utama AR 60 FPS + WebSocket server + Dynamic AR Engine
├── soundcloud_extension/         # Chrome Extension (SoundCloud, YouTube Music, Spotify Web, Octave)
│   ├── manifest.json
│   └── content.js
├── web/                          # Versi Web App 100% client-side (Vite + MediaPipe + Web Audio, siap Vercel)
│   ├── public/hand_landmarker.task
│   ├── src/
│   ├── vercel.json
│   └── package.json
├── ar_music_gesture_player.spec  # Konfigurasi PyInstaller --onedir
├── build_exe.bat                 # Script build standalone dist/ARMusicGesturePlayer/
├── start_soundcloud_ar.bat       # Launcher Windows satu-klik (mendukung --cam)
├── test_gesture_toggle.py        # Unit test gestur, tema, kamera, muxer, & benchmark 1080p
├── requirements.txt              # Dependensi Python inti + opsional audio/muxing
├── hand_landmarker.task          # Model MediaPipe HandLandmarker
└── .gitignore
```

## Instalasi & Cara Jalankan

1. Pasang dependensi Python inti:
   ```bat
   pip install -r requirements.txt
   ```
   *(Opsional untuk Audio-Reactive + MP4 dengan audio sistem Windows otomatis:)*
   ```bat
   pip install pyaudiowpatch imageio-ffmpeg
   ```
2. Pasang ekstensi Chrome:
   - Buka `chrome://extensions` dan aktifkan **Developer mode**.
   - Klik **Load unpacked** lalu pilih folder `soundcloud_extension/`.
3. Buka **SoundCloud**, **YouTube Music**, **Spotify Web**, atau **Octave Streaming** (`octavestreaming.com`) di Chrome.
4. Jalankan aplikasi:
   - Klik ganda `start_soundcloud_ar.bat` (kamera default `#0`), atau
   - Lewat terminal untuk memilih kamera tertentu:
     ```bat
     start_soundcloud_ar.bat --cam 1
     ```

## Build Standalone `.exe` (Windows)

Untuk membagikan aplikasi sebagai file `.exe` mandiri tanpa mewajibkan pengguna menginstal Python:

1. Pasang PyInstaller di environment Python Anda:
   ```bat
   pip install pyinstaller
   ```
2. Jalankan `build_exe.bat` (membaca `ar_music_gesture_player.spec` mode `--onedir`).
3. Hasil build siap pakai berada di `dist\ARMusicGesturePlayer\ARMusicGesturePlayer.exe` (folder tersebut dapat di-zip lalu diunggah ke **GitHub Releases**; rekaman `recordings/` tetap tersimpan rapi di sebelah `.exe`).

## Web Version (Vercel)

Versi browser 100% client-side tersedia di folder `web/` (Vite + `@mediapipe/tasks-vision` + Web Audio API 8 *synth loops* prosedural + drag-and-drop MP3 lokal + LRCLIB synced lyrics + clean WebM video/audio recorder):

- **Jalankan lokal:**
  ```bash
  cd web
  npm install
  npm run dev
  ```
- **Build produksi:**
  ```bash
  cd web
  npm run build
  ```
- **Deploy ke Vercel:**
  1. Import repository ini di Vercel.
  2. Set **Root Directory** ke `web` (Framework Preset: `Vite`, Build Command: `npm run build`, Output Directory: `dist`).
  3. Deploy — `web/public/hand_landmarker.task` langsung disajikan statis dan webcam diproses penuh secara lokal di browser.

## Hand Gestures

| Gestur | Mode Aktif | Aksi |
| :--- | :--- | :--- |
| ✌️ **Peace** (Telunjuk + Tengah terbuka) | Player ↔ Wall / Carousel | Buka Magnetic Album Wall, atau kembali ke Player Card |
| 🤏 **Pinch** (Cubit Ibu Jari + Telunjuk) | Album Wall | Kunci & buka album terpilih di 3-Card Carousel lalu putar track |
| ☝️ **Tunjuk 1 Detik** (1 Telunjuk ke kartu kiri/kanan) | Carousel | Tahan 1.0 detik pada kartu samping untuk `<< PREV` / `NEXT >>` otomatis |
| 🤟 **3 Jari** (Telunjuk + Tengah + Kelingking, jempol terlipat) | Semua Mode | Toggle **Play / Pause** track aktif |
| 👉 / 👈 **Pistol** (Telunjuk ke kanan/kiri) | Player | Lompat ke lagu **Next** / **Previous** |
| ✋✋ **2 Telapak Tangan Diam (1 Detik)** | Semua Mode | Toggle **Gesture Control ON / OFF** |

## Keyboard Shortcuts

| Tombol | Fungsi |
| :---: | :--- |
| `h` | Toggle **Help Overlay Cheat Sheet** (gestur tangan & shortcut keyboard) |
| `l` | Toggle **Live Synced Lyrics Overlay** ON / OFF |
| `f` | Toggle **Fullscreen Native High-DPI** (1080p) / Windowed |
| `t` | Cycle preset tema visual (`MONOCHROME` -> `DYNAMIC ALBUM` -> `MINIMAL`) |
| `c` | **Switch Camera** melingkar (`#0` -> `#1` -> ...) tanpa layar hitam |
| `r` | Start / Stop **Clean MP4 Recording** (`recordings/soundcloud_ar_YYYYMMDD_HHMMSS.mp4` + auto audio mux) |
| `a` | Toggle **Audio-Reactive** micro-spectrum, wireframe pulse, & beat particles ON / OFF |
| `p` | Toggle **Perf HUD** (`UI FPS \| CAM FPS \| MP ms`) di pojok kanan atas |
| `g` | Cycle view mode manual (`Player` -> `Wall` -> `Carousel`) |
| `m` | Toggle **Gesture Control ON / OFF** |
| `d` | Toggle debug green MediaPipe skeleton |
| `[` / `]` | Navigasi manual **Prev / Next** saat berada di mode Carousel |
| `q` | Keluar aplikasi (menunggu muxing selesai & menutup semua thread secara bersih) |
