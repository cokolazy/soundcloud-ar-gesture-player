const GROOVES = [
  { name: "Midnight Lofi", bpm: 84, wave: "triangle", cutoff: 1350, chords: [[57, 60, 64, 67], [53, 57, 60, 64], [55, 59, 62, 67], [52, 55, 59, 64]], bass: [45, 45, 41, 41, 43, 43, 40, 40], arp: [69, 72, 76, 74, 72, 69, 67, 71] },
  { name: "Tokyo Synthwave", bpm: 108, wave: "sawtooth", cutoff: 2100, chords: [[57, 60, 64], [53, 57, 60], [48, 52, 55], [55, 59, 62]], bass: [33, 33, 45, 33, 29, 29, 41, 29], arp: [69, 72, 76, 81, 79, 76, 72, 74] },
  { name: "Velvet House", bpm: 120, wave: "sine", cutoff: 1650, chords: [[50, 53, 57, 60], [55, 58, 62, 65], [48, 52, 55, 59], [57, 60, 64, 67]], bass: [38, 38, 43, 43, 36, 36, 45, 45], arp: [74, 77, 81, 79, 77, 74, 72, 76] },
  { name: "Kyoto Ambient", bpm: 76, wave: "sine", cutoff: 1050, chords: [[55, 60, 62, 67], [53, 57, 60, 65], [52, 55, 59, 64], [50, 55, 57, 62]], bass: [43, 43, 41, 41, 40, 40, 38, 38], arp: [79, 76, 74, 72, 74, 79, 81, 74] },
  { name: "Acid Minimal", bpm: 128, wave: "sawtooth", cutoff: 2500, chords: [[45, 52, 57], [48, 55, 60], [43, 50, 55], [46, 53, 58]], bass: [33, 45, 33, 45, 36, 48, 34, 46], arp: [57, 69, 60, 72, 55, 67, 58, 70] },
  { name: "Solar Funk", bpm: 104, wave: "square", cutoff: 1950, chords: [[52, 56, 59, 62], [57, 61, 64, 67], [55, 59, 62, 65], [50, 54, 57, 60]], bass: [40, 40, 45, 45, 43, 43, 38, 40], arp: [76, 79, 83, 81, 79, 76, 74, 76] },
  { name: "Noir Downtempo", bpm: 88, wave: "triangle", cutoff: 1200, chords: [[48, 51, 55, 58], [46, 50, 53, 57], [44, 48, 51, 55], [43, 47, 50, 55]], bass: [36, 36, 34, 34, 32, 32, 31, 31], arp: [72, 75, 79, 75, 70, 74, 77, 74] },
  { name: "Glass Breakbeat", bpm: 132, wave: "sawtooth", cutoff: 2300, chords: [[55, 58, 62, 65], [53, 57, 60, 64], [51, 55, 58, 62], [50, 53, 57, 60]], bass: [43, 43, 41, 41, 39, 39, 38, 43], arp: [79, 82, 86, 84, 82, 79, 77, 74] }
];

function _midiToHz(m) {
  return 440 * Math.pow(2, (m - 69) / 12);
}

export class WebAudioEngine {
  constructor() {
    this.ctx = null;
    this.master = null;
    this.analyser = null;
    this.mediaDest = null;
    this.noiseBuffer = null;

    this.audioEl = null;
    this.mediaSrc = null;
    this.onEnded = null;

    this.track = null;
    this.isPlaying = false;
    this.synthElapsed = 0;
    this.lastClockPerf = 0;
    this._schedTimer = null;
    this._nextStepTime = 0;
    this._stepIdx = 0;

    this._freqData = null;
    this._bands = new Float32Array(20);
    this._level = 0;
  }

  _ensureCtx() {
    if (this.ctx) return;
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    this.ctx = new AudioCtx();
    this.master = this.ctx.createGain();
    this.master.gain.value = 0.72;

    this.analyser = this.ctx.createAnalyser();
    this.analyser.fftSize = 256;
    this.analyser.smoothingTimeConstant = 0.76;

    this.mediaDest = this.ctx.createMediaStreamDestination();
    this.master.connect(this.analyser);
    this.analyser.connect(this.ctx.destination);
    this.analyser.connect(this.mediaDest);

    this._freqData = new Uint8Array(this.analyser.frequencyBinCount);

    // Prebuild 0.25s white noise buffer for snare/hat
    const len = Math.floor(this.ctx.sampleRate * 0.25);
    this.noiseBuffer = this.ctx.createBuffer(1, len, this.ctx.sampleRate);
    const ch = this.noiseBuffer.getChannelData(0);
    for (let i = 0; i < len; i++) {
      ch[i] = Math.random() * 2 - 1;
    }

    // Reusable <audio> element for dropped/local files
    this.audioEl = document.createElement("audio");
    this.audioEl.crossOrigin = "anonymous";
    this.audioEl.preload = "auto";
    this.audioEl.addEventListener("ended", () => {
      if (this.track && this.track.isLocal && typeof this.onEnded === "function") {
        this.onEnded();
      }
    });
    this.mediaSrc = this.ctx.createMediaElementSource(this.audioEl);
    this.mediaSrc.connect(this.master);
  }

  async unlock() {
    this._ensureCtx();
    if (this.ctx.state === "suspended") {
      try {
        await this.ctx.resume();
      } catch (_) {}
    }
  }

  getAudioStream() {
    this._ensureCtx();
    return this.mediaDest.stream;
  }

  async loadTrack(track, autoPlay = true) {
    this._ensureCtx();
    this.pause(true);
    this.track = track;
    this.synthElapsed = 0;
    this._stepIdx = 0;

    if (track && track.isLocal && track.audioUrl) {
      this.audioEl.src = track.audioUrl;
      this.audioEl.currentTime = 0;
    } else if (this.audioEl) {
      this.audioEl.removeAttribute("src");
    }

    if (autoPlay) {
      await this.play();
    }
  }

  async play() {
    await this.unlock();
    if (!this.track) return;
    if (this.isPlaying) return;

    this.isPlaying = true;
    this.lastClockPerf = performance.now();

    if (this.track.isLocal && this.track.audioUrl) {
      try {
        await this.audioEl.play();
      } catch (_) {
        this.isPlaying = false;
      }
      return;
    }

    this._nextStepTime = this.ctx.currentTime + 0.04;
    if (!this._schedTimer) {
      this._schedTimer = setInterval(() => this._scheduleLoop(), 25);
    }
  }

  pause(silent = false) {
    if (this.isPlaying && this.track && !this.track.isLocal) {
      this.synthElapsed += (performance.now() - this.lastClockPerf) / 1000;
    }
    this.isPlaying = false;
    if (this._schedTimer) {
      clearInterval(this._schedTimer);
      this._schedTimer = null;
    }
    if (this.audioEl && !this.audioEl.paused) {
      this.audioEl.pause();
    }
    if (!silent) {
      this._level *= 0.5;
    }
  }

  async togglePlay() {
    if (this.isPlaying) {
      this.pause();
      return false;
    }
    await this.play();
    return this.isPlaying;
  }

  getTimeState() {
    if (!this.track) {
      return { isPlaying: false, currentSec: 0, durationSec: 0, progress: 0 };
    }
    if (this.track.isLocal && this.audioEl) {
      const dur = Number.isFinite(this.audioEl.duration) && this.audioEl.duration > 0
        ? this.audioEl.duration
        : (this.track.durationSec || 0);
      const cur = this.audioEl.currentTime || 0;
      const prog = dur > 0 ? Math.max(0, Math.min(1, cur / dur)) : 0;
      return { isPlaying: !this.audioEl.paused && this.isPlaying, currentSec: cur, durationSec: dur, progress: prog };
    }
    const dur = this.track.durationSec || 180;
    let cur = this.synthElapsed;
    if (this.isPlaying) {
      cur += (performance.now() - this.lastClockPerf) / 1000;
    }
    if (cur >= dur && dur > 0) {
      cur = cur % dur;
      this.synthElapsed = cur;
      this.lastClockPerf = performance.now();
    }
    return {
      isPlaying: this.isPlaying,
      currentSec: cur,
      durationSec: dur,
      progress: dur > 0 ? Math.max(0, Math.min(1, cur / dur)) : 0
    };
  }

  _scheduleLoop() {
    if (!this.isPlaying || !this.track || this.track.isLocal || !this.ctx) return;
    const groove = GROOVES[(this.track.grooveId || 0) % GROOVES.length];
    const stepSec = 60 / groove.bpm / 4; // 16th note

    while (this._nextStepTime < this.ctx.currentTime + 0.11) {
      this._triggerStep(this._nextStepTime, this._stepIdx, groove, stepSec);
      this._nextStepTime += stepSec;
      this._stepIdx = (this._stepIdx + 1) % 64;
    }
  }

  _triggerStep(t, step, groove, stepSec) {
    const barStep = step % 16;
    const barIdx = Math.floor(step / 16) % groove.chords.length;

    // 1. Kick on 0, 6, 8, 14 (or 4-on-floor for house/acid)
    const fourFloor = groove.bpm >= 118;
    const isKick = fourFloor
      ? barStep % 4 === 0
      : (barStep === 0 || barStep === 6 || barStep === 8 || (groove.bpm > 95 && barStep === 14));
    if (isKick) {
      const osc = this.ctx.createOscillator();
      const g = this.ctx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(128, t);
      osc.frequency.exponentialRampToValueAtTime(40, t + 0.09);
      g.gain.setValueAtTime(0.42, t);
      g.gain.exponentialRampToValueAtTime(0.001, t + 0.22);
      osc.connect(g);
      g.connect(this.master);
      osc.start(t);
      osc.stop(t + 0.24);
    }

    // 2. Snare / clap on beats 2 & 4
    if (barStep === 4 || barStep === 12) {
      const src = this.ctx.createBufferSource();
      src.buffer = this.noiseBuffer;
      const flt = this.ctx.createBiquadFilter();
      flt.type = "bandpass";
      flt.frequency.setValueAtTime(1800, t);
      const g = this.ctx.createGain();
      g.gain.setValueAtTime(0.16, t);
      g.gain.exponentialRampToValueAtTime(0.001, t + 0.14);
      src.connect(flt);
      flt.connect(g);
      g.connect(this.master);
      src.start(t);
      src.stop(t + 0.15);
    }

    // 3. Crisp closed hi-hat every 8th note (subtle offbeat accent)
    if (barStep % 2 === 0) {
      const src = this.ctx.createBufferSource();
      src.buffer = this.noiseBuffer;
      const flt = this.ctx.createBiquadFilter();
      flt.type = "highpass";
      flt.frequency.setValueAtTime(6800, t);
      const g = this.ctx.createGain();
      const vel = barStep % 4 === 2 ? 0.08 : 0.035;
      g.gain.setValueAtTime(vel, t);
      g.gain.exponentialRampToValueAtTime(0.001, t + 0.045);
      src.connect(flt);
      flt.connect(g);
      g.connect(this.master);
      src.start(t);
      src.stop(t + 0.05);
    }

    // 4. Warm chord pad on downbeat of each bar
    if (barStep === 0) {
      const notes = groove.chords[barIdx];
      const dur = stepSec * 14.5;
      const flt = this.ctx.createBiquadFilter();
      flt.type = "lowpass";
      flt.frequency.setValueAtTime(groove.cutoff, t);
      const g = this.ctx.createGain();
      g.gain.setValueAtTime(0.001, t);
      g.gain.linearRampToValueAtTime(0.11, t + 0.08);
      g.gain.exponentialRampToValueAtTime(0.001, t + dur);
      flt.connect(g);
      g.connect(this.master);
      for (const midi of notes) {
        const osc = this.ctx.createOscillator();
        osc.type = groove.wave;
        osc.frequency.setValueAtTime(_midiToHz(midi), t);
        osc.connect(flt);
        osc.start(t);
        osc.stop(t + dur + 0.05);
      }
    }

    // 5. Sub-bass & melodic pluck
    if (barStep % 2 === 0) {
      const bassIdx = (barIdx * 2 + Math.floor(barStep / 8)) % groove.bass.length;
      const osc = this.ctx.createOscillator();
      const flt = this.ctx.createBiquadFilter();
      flt.type = "lowpass";
      flt.frequency.setValueAtTime(360, t);
      const g = this.ctx.createGain();
      osc.type = "sawtooth";
      osc.frequency.setValueAtTime(_midiToHz(groove.bass[bassIdx]), t);
      const amp = barStep % 4 === 0 ? 0.2 : 0.12;
      g.gain.setValueAtTime(amp, t);
      g.gain.exponentialRampToValueAtTime(0.001, t + stepSec * 1.7);
      osc.connect(flt);
      flt.connect(g);
      g.connect(this.master);
      osc.start(t);
      osc.stop(t + stepSec * 1.8);
    }

    if (barStep % 2 === 1 || barStep === 0) {
      const note = groove.arp[(step + barIdx) % groove.arp.length];
      const osc = this.ctx.createOscillator();
      const flt = this.ctx.createBiquadFilter();
      flt.type = "lowpass";
      flt.frequency.setValueAtTime(groove.cutoff * 1.35, t);
      const g = this.ctx.createGain();
      osc.type = "triangle";
      osc.frequency.setValueAtTime(_midiToHz(note), t);
      g.gain.setValueAtTime(0.065, t);
      g.gain.exponentialRampToValueAtTime(0.001, t + stepSec * 1.5);
      osc.connect(flt);
      flt.connect(g);
      g.connect(this.master);
      osc.start(t);
      osc.stop(t + stepSec * 1.6);
    }
  }

  getAudioFeatures(enabled = true) {
    if (!enabled || !this.isPlaying || !this.analyser || !this._freqData) {
      this._level *= 0.82;
      for (let i = 0; i < this._bands.length; i++) this._bands[i] *= 0.8;
      return { level: this._level < 0.005 ? 0 : this._level, bands: this._bands };
    }

    this.analyser.getByteFrequencyData(this._freqData);
    const binCount = this._freqData.length;
    const bandCount = this._bands.length;
    let total = 0;
    for (let i = 0; i < bandCount; i++) {
      // Log-skewed bin mapping toward sub/bass/mid
      const b0 = Math.floor(Math.pow(i / bandCount, 1.45) * (binCount * 0.72));
      const b1 = Math.max(b0 + 1, Math.floor(Math.pow((i + 1) / bandCount, 1.45) * (binCount * 0.72)));
      let sum = 0;
      let cnt = 0;
      for (let b = b0; b < b1 && b < binCount; b++) {
        sum += this._freqData[b];
        cnt++;
      }
      const norm = cnt > 0 ? (sum / (cnt * 255)) : 0;
      const clamped = Math.min(1, norm * 1.25);
      this._bands[i] = this._bands[i] * 0.55 + clamped * 0.45;
      total += clamped * (i < 6 ? 1.5 : 0.8);
    }
    const rawLevel = Math.min(1, (total / bandCount) * 1.35);
    this._level = this._level * 0.65 + rawLevel * 0.35;
    return { level: this._level, bands: this._bands };
  }

  dispose() {
    this.pause(true);
    if (this.ctx) {
      try {
        this.ctx.close();
      } catch (_) {}
      this.ctx = null;
    }
  }
}
