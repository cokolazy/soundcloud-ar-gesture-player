# SoundCloud AR Gesture Player

Kontroler musik **Augmented Reality** bergaya editorial TouchDesigner berbasis webcam **60 FPS** (`OpenCV` + `MediaPipe`) yang terhubung real-time ke **SoundCloud Web Player** via ekstensi Chrome WebSocket.

<!-- Preview Showcase Placeholder
![SoundCloud AR Demo Preview](docs/preview.gif)
-->

## Fitur Unggulan

- **60 FPS Decoupled Pipeline**: `ThreadedCamera` (probe backend MSMF/DSHOW anti layar hitam) + `AsyncHandTracker` (MediaPipe VIDEO mode) + hybrid 60 FPS frame pacer.
- **Native High-DPI 1080p**: UI crisp di `1280x720` (windowed) maupun `1920x1080` (fullscreen/maximized).
- **Kinetic Wireframe Hand Tracker**: Jaring geometris real-time + reticle presisi per gestur tanpa blocking FPS.
- **2-Stage Spatial Browser**: **Magnetic Fisheye Wall** (hingga 35 kartu album, baris sisa rata tengah) ke **3-Card Cover Flow Carousel**.
- **Audio-Reactive Minimalis**: Micro spectrum `1px` 20-band + subtle pulse wireframe tangan lewat Windows WASAPI loopback (`pyaudiowpatch`).
- **Clean 60 FPS MP4 + Auto-Audio Muxing**: Rekam video demo bersih (tanpa telemetry FPS / badge `REC`) dengan anti A/V drift pacing dan muxing audio otomatis di background saat `ffmpeg` tersedia.
- **Fast Camera Switch**: Pindah webcam secara instan lewat tombol `c` atau pilih langsung via `--cam <index>`.

## Struktur Folder

```text
.
├── soundcloud_ar_player.py   # Aplikasi utama AR 60 FPS + WebSocket server
├── soundcloud_extension/     # Chrome Extension (Manifest V3) untuk soundcloud.com
│   ├── manifest.json
│   └── content.js
├── start_soundcloud_ar.bat   # Launcher Windows satu-klik (mendukung argumen CLI)
├── test_gesture_toggle.py    # Unit test gestur, kamera, audio, muxer, & benchmark 1080p
├── requirements.txt          # Dependensi Python inti + opsional audio/muxing
├── hand_landmarker.task      # Model MediaPipe HandLandmarker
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
3. Buka [SoundCloud](https://soundcloud.com) di Chrome.
4. Jalankan aplikasi:
   - Klik ganda `start_soundcloud_ar.bat` (kamera default `#0`), atau
   - Lewat terminal untuk memilih kamera tertentu:
     ```bat
     start_soundcloud_ar.bat --cam 1
     ```

## Hand Gestures

| Gestur | Mode Aktif | Aksi |
| :--- | :--- | :--- |
| ✌️ **Peace** (Telunjuk + Tengah terbuka) | Player ↔ Wall / Carousel | Buka Magnetic Album Wall, atau kembali ke Player Card |
| 🤏 **Pinch** (Cubit Ibu Jari + Telunjuk) | Album Wall | Kunci & buka album terpilih di 3-Card Carousel lalu putar track |
| ☝️ **Tunjuk 1 Detik** (1 Telunjuk ke kartu kiri/kanan) | Carousel | Tahan 1.0 detik pada kartu samping untuk `<< PREV` / `NEXT >>` otomatis |
| 🤟 **3 Jari** (Telunjuk + Tengah + Kelingking, jempol terlipat) | Semua Mode | Toggle **Play / Pause** track SoundCloud aktif |
| 👉 / 👈 **Pistol** (Telunjuk ke kanan/kiri) | Player | Lompat ke lagu **Next** / **Previous** |
| ✋✋ **2 Telapak Tangan Diam (1 Detik)** | Semua Mode | Toggle **Gesture Control ON / OFF** |

## Keyboard Shortcuts

| Tombol | Fungsi |
| :---: | :--- |
| `f` | Toggle **Fullscreen Native High-DPI** (1080p) / Windowed |
| `c` | **Switch Camera** melingkar (`#0` -> `#1` -> ...) tanpa layar hitam |
| `r` | Start / Stop **Clean MP4 Recording** (`recordings/soundcloud_ar_YYYYMMDD_HHMMSS.mp4` + auto audio mux) |
| `a` | Toggle **Audio-Reactive** micro-spectrum & hand wireframe pulse ON / OFF |
| `p` | Toggle **Perf HUD** (`UI FPS \| CAM FPS \| MP ms`) di pojok kanan atas |
| `g` | Cycle view mode manual (`Player` -> `Wall` -> `Carousel`) |
| `m` | Toggle **Gesture Control ON / OFF** |
| `d` | Toggle debug green MediaPipe skeleton |
| `[` / `]` | Navigasi manual **Prev / Next** saat berada di mode Carousel |
| `q` | Keluar aplikasi (menunggu muxing selesai & menutup semua thread secara bersih) |
