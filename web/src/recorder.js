function _pickMimeType() {
  if (typeof MediaRecorder === "undefined" || typeof MediaRecorder.isTypeSupported !== "function") {
    return "";
  }
  const candidates = [
    "video/webm;codecs=vp9,opus",
    "video/webm;codecs=vp8,opus",
    "video/webm;codecs=vp9",
    "video/webm"
  ];
  return candidates.find((m) => MediaRecorder.isTypeSupported(m)) || "";
}

function _timestampName() {
  const d = new Date();
  const pad = (v) => String(v).padStart(2, "0");
  return `ar-music-gesture-${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}-${pad(d.getHours())}${pad(d.getMinutes())}${pad(d.getSeconds())}.webm`;
}

export class CleanCanvasRecorder {
  constructor() {
    this.recorder = null;
    this.stream = null;
    this.chunks = [];
    this.startedAtMs = 0;
  }

  isRecording() {
    return Boolean(this.recorder && this.recorder.state === "recording");
  }

  elapsedSec() {
    if (!this.isRecording()) return 0;
    return Math.max(0, (performance.now() - this.startedAtMs) / 1000);
  }

  start(canvas, audioStream = null) {
    if (this.isRecording() || typeof MediaRecorder === "undefined" || !canvas || typeof canvas.captureStream !== "function") {
      return false;
    }
    const videoStream = canvas.captureStream(60);
    const tracks = [...videoStream.getVideoTracks()];
    if (audioStream) {
      for (const at of audioStream.getAudioTracks()) {
        tracks.push(at);
      }
    }
    this.stream = new MediaStream(tracks);
    this.chunks = [];

    const mimeType = _pickMimeType();
    try {
      this.recorder = mimeType
        ? new MediaRecorder(this.stream, { mimeType, videoBitsPerSecond: 6000000 })
        : new MediaRecorder(this.stream);
    } catch (_) {
      this._cleanupStream();
      return false;
    }

    this.recorder.ondataavailable = (ev) => {
      if (ev.data && ev.data.size > 0) this.chunks.push(ev.data);
    };
    this.startedAtMs = performance.now();
    this.recorder.start(250);
    return true;
  }

  stop() {
    if (!this.isRecording()) return Promise.resolve(null);
    const rec = this.recorder;
    return new Promise((resolve) => {
      rec.onstop = () => {
        const mime = rec.mimeType || "video/webm";
        const blob = new Blob(this.chunks, { type: mime });
        const filename = _timestampName();
        if (blob.size > 0) {
          const url = URL.createObjectURL(blob);
          const a = document.createElement("a");
          a.href = url;
          a.download = filename;
          document.body.appendChild(a);
          a.click();
          a.remove();
          setTimeout(() => URL.revokeObjectURL(url), 4000);
        }
        this.chunks = [];
        this.recorder = null;
        this._cleanupStream();
        resolve(filename);
      };
      rec.stop();
    });
  }

  _cleanupStream() {
    if (this.stream) {
      for (const tr of this.stream.getVideoTracks()) {
        try {
          tr.stop();
        } catch (_) {}
      }
      this.stream = null;
    }
  }
}
