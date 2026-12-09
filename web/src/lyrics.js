const TAG_RE = /\s*[\(\[](?:official\s*(?:music\s*)?(?:video|audio|lyric\s*video)?|audio|lyrics?|lyric\s*video|remaster(?:ed)?(?:\s*\d{4})?|visualizer|live(?:\s+at\s+[^\)\]]+)?|explicit|clean|hd|hq|4k|slowed[^)\]]*|sped\s*up[^)\]]*)[\)\]]/gi;
const FEAT_RE = /\s*[\(\[]?\b(?:feat\.?|ft\.?|featuring)\b[^\)\]]*[\)\]]?/gi;
const LRC_TS_RE = /\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]/g;

export function cleanTrackQuery(title, artist = "") {
  let t = String(title || "").replace(TAG_RE, "").replace(FEAT_RE, "").replace(/\s+/g, " ").replace(/^[\s\-|·]+|[\s\-|·]+$/g, "");
  let a = String(artist || "").replace(FEAT_RE, "").replace(/\s+/g, " ").replace(/^[\s\-|·]+|[\s\-|·]+$/g, "");
  if (!a && t.includes(" - ")) {
    const idx = t.indexOf(" - ");
    const left = t.slice(0, idx).trim();
    const right = t.slice(idx + 3).trim();
    if (left.length >= 2 && right.length >= 2) {
      a = left;
      t = right;
    }
  }
  return { artist: a, title: t };
}

export function parseLrcLines(lrcText) {
  if (!lrcText) return [];
  const entries = [];
  for (const rawLine of String(lrcText).split(/\r?\n/)) {
    LRC_TS_RE.lastIndex = 0;
    const timestamps = [];
    let m;
    while ((m = LRC_TS_RE.exec(rawLine)) !== null) {
      const mins = parseInt(m[1], 10);
      const secs = parseInt(m[2], 10);
      const fracStr = m[3] || "";
      let frac = 0;
      if (fracStr.length === 3) frac = parseInt(fracStr, 10) / 1000;
      else if (fracStr.length === 2) frac = parseInt(fracStr, 10) / 100;
      else if (fracStr.length === 1) frac = parseInt(fracStr, 10) / 10;
      timestamps.push(mins * 60 + secs + frac);
    }
    if (timestamps.length === 0) continue;
    const text = rawLine.replace(LRC_TS_RE, "").trim();
    if (!text) continue;
    for (const time of timestamps) {
      entries.push({ time, text });
    }
  }
  entries.sort((a, b) => a.time - b.time);
  return entries;
}

export function lookupSyncedLines(lines, elapsedSec) {
  if (!lines || lines.length === 0) return { active: "", next: "" };
  const t = Number(elapsedSec || 0) + 0.12;
  const firstT = lines[0].time;
  if (t < firstT) {
    if (firstT - t <= 4.0) return { active: "", next: lines[0].text };
    return { active: "", next: "" };
  }
  let idx = 0;
  for (let i = 0; i < lines.length; i++) {
    if (lines[i].time <= t) idx = i;
    else break;
  }
  return {
    active: lines[idx].text,
    next: idx + 1 < lines.length ? lines[idx + 1].text : ""
  };
}

export class LyricsManager {
  constructor() {
    this.cache = new Map();
    this.currentKey = "";
    this.inflight = new Set();
  }

  requestTrack(track) {
    if (!track || !track.title) {
      this.currentKey = "";
      return;
    }
    const { artist, title } = cleanTrackQuery(track.title, track.artist || "");
    if (!title) {
      this.currentKey = "";
      return;
    }
    const key = `${artist.toLowerCase()}::${title.toLowerCase()}`;
    this.currentKey = key;

    if (this.cache.has(key)) return;
    if (track.lrc) {
      this.cache.set(key, parseLrcLines(track.lrc));
      return;
    }
    if (this.inflight.has(key) || typeof fetch !== "function") return;
    this.inflight.add(key);
    this._fetchLrclib(artist, title)
      .then((lines) => {
        if (this.cache.size > 120) this.cache.clear();
        this.cache.set(key, lines);
      })
      .catch(() => {
        this.cache.set(key, []);
      })
      .finally(() => {
        this.inflight.delete(key);
      });
  }

  async _fetchJson(url) {
    const ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
    const timer = ctrl ? setTimeout(() => ctrl.abort(), 4000) : null;
    try {
      const resp = await fetch(url, { signal: ctrl ? ctrl.signal : undefined });
      if (!resp.ok) return null;
      return await resp.json();
    } catch (_) {
      return null;
    } finally {
      if (timer) clearTimeout(timer);
    }
  }

  async _fetchLrclib(artist, title) {
    if (artist && title) {
      const qs = new URLSearchParams({ artist_name: artist, track_name: title });
      const data = await this._fetchJson(`https://lrclib.net/api/get?${qs.toString()}`);
      if (data && data.syncedLyrics) {
        const parsed = parseLrcLines(data.syncedLyrics);
        if (parsed.length > 0) return parsed;
      }
    }
    const q = [artist, title].filter(Boolean).join(" ").trim();
    if (q) {
      const qs = new URLSearchParams({ q });
      const results = await this._fetchJson(`https://lrclib.net/api/search?${qs.toString()}`);
      if (Array.isArray(results)) {
        for (const item of results.slice(0, 5)) {
          if (item && item.syncedLyrics) {
            const parsed = parseLrcLines(item.syncedLyrics);
            if (parsed.length > 0) return parsed;
          }
        }
      }
    }
    return [];
  }

  getSyncedLines(elapsedSec, liveFallback = "") {
    const lines = this.cache.get(this.currentKey);
    if (lines && lines.length > 0) {
      return lookupSyncedLines(lines, elapsedSec);
    }
    const fb = String(liveFallback || "").trim();
    if (fb) return { active: fb, next: "" };
    return { active: "", next: "" };
  }
}
