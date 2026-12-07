const PLATFORM = "SOUNDCLOUD";
const MAX_GRID_ITEMS = 35;
let ws;
let lastState = "";
let lastGridSignature = "";
let lastUrl = typeof location !== "undefined" ? location.href : "";
let gridElements = [];

function clickVisibleButton(selectors) {
    for (const selector of selectors) {
        const buttons = document.querySelectorAll(selector);
        for (const btn of buttons) {
            if (btn.offsetParent !== null) {
                btn.click();
                return true;
            }
        }
    }
    return false;
}

function formatTime(seconds) {
    if (!Number.isFinite(seconds) || seconds < 0) return "0:00";
    const total = Math.floor(seconds);
    const hrs = Math.floor(total / 3600);
    const mins = Math.floor((total % 3600) / 60);
    const secs = total % 60;
    if (hrs > 0) {
        return `${hrs}:${mins < 10 ? "0" : ""}${mins}:${secs < 10 ? "0" : ""}${secs}`;
    }
    return `${mins}:${secs < 10 ? "0" : ""}${secs}`;
}

function parseTimeString(str) {
    if (!str) return NaN;
    const clean = String(str).trim().replace(/^[-−]/, '');
    const parts = clean.split(':').map(Number);
    if (parts.some(Number.isNaN)) return NaN;
    if (parts.length === 2) return parts[0] * 60 + parts[1];
    if (parts.length === 3) return parts[0] * 3600 + parts[1] * 60 + parts[2];
    return NaN;
}

function upgradeSoundCloudArt(url) {
    if (!url) return "";
    return String(url).replace(
        /-(t50x50|t120x120|t200x200|large|badge)(?=\.[a-z0-9]+(?:[?#]|$)|[?#]|$)/i,
        "-t500x500"
    );
}

function _parseCssBgUrl(bg) {
    if (!bg || bg === "none") return "";
    const match = String(bg).match(/url\(\s*(['"]?)(.*?)\1\s*\)/i);
    if (!match || !match[2]) return "";
    const url = match[2].trim();
    if (!url || /^data:image\/gif/i.test(url)) return "";
    return url;
}

function extractArtworkUrl(el) {
    if (!el) return "";
    const candidates = [el];
    if (typeof el.querySelectorAll === "function") {
        for (const child of el.querySelectorAll('.sc-artwork, span[role="img"], img')) {
            candidates.push(child);
        }
    }
    for (const node of candidates) {
        if (!node) continue;
        if (node.tagName === "IMG" && node.src && !/^data:image\/gif/i.test(node.src)) {
            return node.src;
        }
        const inlineUrl = node.style ? _parseCssBgUrl(node.style.backgroundImage) : "";
        if (inlineUrl) return inlineUrl;
        if (typeof window !== "undefined" && typeof window.getComputedStyle === "function") {
            const st = window.getComputedStyle(node);
            const compUrl = st ? _parseCssBgUrl(st.backgroundImage) : "";
            if (compUrl) return compUrl;
        }
        if (node.src && !/^data:image\/gif/i.test(node.src)) {
            return node.src;
        }
    }
    return "";
}

function normalizeCoverUrl(url) {
    if (!url) return "";
    return String(url)
        .split('#')[0]
        .split('?')[0]
        .replace(/-(?:t\d{2,4}x\d{2,4}|large|badge|small|tiny|mini|crop|original)(?=\.[a-z0-9]+$|$)/i, '')
        .replace(/=[whs]\d+[^/]*$/i, '')
        .replace(/([/_-])\d{2,4}x\d{2,4}[a-z0-9-]*/gi, '$1')
        .replace(/\/[wh]_\d+[^/]*/gi, '')
        .toLowerCase();
}

function isInvalidTrackText(str) {
    if (!str) return true;
    const s = String(str).trim();
    if (!s) return true;
    if (/^\d{1,3}$/.test(s)) return true;
    if (/^[-−]?\d{1,2}:\d{2}(?::\d{2})?$/.test(s)) return true;
    return false;
}

function makeStableItemId(normUrl, title) {
    const cleanTitle = String(title || "").toLowerCase().replace(/\s+/g, ' ').trim();
    return `${normUrl || ""}::${cleanTitle}`;
}

function pickBestArtwork(artwork) {
    if (!Array.isArray(artwork) || artwork.length === 0) return "";
    let best = artwork[artwork.length - 1];
    let bestArea = -1;
    for (const item of artwork) {
        if (!item || !item.src) continue;
        const match = String(item.sizes || "").match(/(\d+)\s*x\s*(\d+)/i);
        const area = match ? Number(match[1]) * Number(match[2]) : 0;
        if (area >= bestArea) {
            bestArea = area;
            best = item;
        }
    }
    return best && best.src ? best.src : "";
}

function _queryFirst(root, selectors) {
    if (!root || typeof root.querySelector !== "function") return null;
    for (const sel of selectors) {
        const el = root.querySelector(sel);
        if (el) return el;
    }
    return null;
}

function _readText(el) {
    if (!el) return "";
    const txt = (el.innerText !== undefined && el.innerText !== "") ? el.innerText : el.textContent;
    return String(txt || "").trim();
}

function _findPlayControlsBar() {
    for (const sel of ['.playControls', '.playControls__inner']) {
        const nodes = document.querySelectorAll(sel);
        for (const el of nodes) {
            if (el.offsetParent !== null) return el;
        }
        if (nodes.length > 0) return nodes[0];
    }
    return null;
}

function getIsPlaying() {
    for (const sel of ['.playControls .playControls__play', '.playControls__play', 'button.playControl']) {
        const btns = document.querySelectorAll(sel);
        for (const btn of btns) {
            if (btn.offsetParent === null) continue;
            if (btn.classList && typeof btn.classList.contains === "function" && btn.classList.contains('playing')) {
                return true;
            }
            if (/\bplaying\b/i.test(String(btn.className || ""))) {
                return true;
            }
            if (typeof btn.getAttribute === "function" && btn.getAttribute('aria-pressed') === "true") {
                return true;
            }
            const label = [
                typeof btn.getAttribute === "function" ? btn.getAttribute('aria-label') : "",
                typeof btn.getAttribute === "function" ? btn.getAttribute('title') : ""
            ].filter(Boolean).join(' ');
            if (/\bpause\b/i.test(label)) return true;
            if (/\bplay\b/i.test(label)) return false;
        }
    }

    const mediaSession = typeof navigator !== "undefined" ? navigator.mediaSession : null;
    if (mediaSession && mediaSession.playbackState === "playing") return true;
    if (mediaSession && mediaSession.playbackState === "paused") return false;

    const audioEls = document.querySelectorAll('audio');
    for (const el of audioEls) {
        if ((Number.isFinite(el.duration) && el.duration > 0) || (Number.isFinite(el.currentTime) && el.currentTime > 0)) {
            return !el.paused && el.ended !== true;
        }
    }
    return false;
}

const isSoundCloudPlaying = getIsPlaying;

function getPlaybackProgress() {
    const bar = _findPlayControlsBar();
    const scope = bar || document;

    // Prioritas 1: .playbackTimeline__progressWrapper[role="progressbar"] di dalam .playControls
    const pbSelectors = bar
        ? ['.playbackTimeline__progressWrapper[role="progressbar"]', '[role="progressbar"]']
        : ['.playControls .playbackTimeline__progressWrapper[role="progressbar"]', '.playbackTimeline__progressWrapper[role="progressbar"]'];
    const progressEl = _queryFirst(scope, pbSelectors);

    let currentSec = NaN;
    let durationSec = NaN;
    if (progressEl && typeof progressEl.getAttribute === "function") {
        const vNow = parseFloat(progressEl.getAttribute('aria-valuenow'));
        const vMax = parseFloat(progressEl.getAttribute('aria-valuemax'));
        if (Number.isFinite(vNow) && vNow >= 0) currentSec = vNow;
        if (Number.isFinite(vMax) && vMax > 0) durationSec = vMax;
    }

    if (Number.isFinite(durationSec) && durationSec > 0 && Number.isFinite(currentSec) && currentSec >= 0) {
        const clampedCur = Math.max(0, Math.min(durationSec, currentSec));
        const progress = Math.max(0, Math.min(1, clampedCur / durationSec));
        return {
            progress: Number(progress.toFixed(4)),
            currentStr: formatTime(clampedCur),
            durationStr: formatTime(durationSec),
            currentSec: Number(clampedCur.toFixed(3)),
            durationSec: Number(durationSec.toFixed(3))
        };
    }

    // Prioritas 2: teks waktu HANYA di dalam .playControls
    const timeRoot = bar || _queryFirst(document, ['.playControls']);
    if (timeRoot) {
        const passedEl = _queryFirst(timeRoot, ['.playbackTimeline__timePassed span[aria-hidden="true"]', '.playbackTimeline__timePassed']);
        const durEl = _queryFirst(timeRoot, ['.playbackTimeline__duration span[aria-hidden="true"]', '.playbackTimeline__duration']);
        const passedText = _readText(passedEl);
        const durText = _readText(durEl);

        const parsedCur = parseTimeString(passedText);
        if (!Number.isFinite(currentSec) && Number.isFinite(parsedCur) && !/^[-−]/.test(passedText)) {
            currentSec = parsedCur;
        }
        const parsedDur = parseTimeString(durText);
        if ((!Number.isFinite(durationSec) || durationSec <= 0) && Number.isFinite(parsedDur)) {
            if (/^[-−]/.test(durText)) {
                const baseCur = Number.isFinite(currentSec) ? currentSec : 0;
                durationSec = baseCur + parsedDur;
            } else if (parsedDur > 0) {
                durationSec = parsedDur;
            }
        }
    }

    if (!Number.isFinite(currentSec) || currentSec < 0) currentSec = 0;

    let progress = 0;
    let durationStr = "0:00";
    let finalDurationSec = 0;
    if (Number.isFinite(durationSec) && durationSec > 0) {
        if (currentSec > durationSec) currentSec = durationSec;
        progress = Math.max(0, Math.min(1, currentSec / durationSec));
        durationStr = formatTime(durationSec);
        finalDurationSec = durationSec;
    } else {
        durationStr = currentSec > 0 ? "--:--" : "0:00";
    }

    return {
        progress: Number(progress.toFixed(4)),
        currentStr: formatTime(currentSec),
        durationStr,
        currentSec: Number(currentSec.toFixed(3)),
        durationSec: Number(finalDurationSec.toFixed(3))
    };
}

function getNowPlaying() {
    let title = "";
    let artist = "";
    let cover = "";

    // Prioritas 1: .playbackSoundBadge di player bar bawah SoundCloud
    const bar = _findPlayControlsBar();
    const badge = (bar && typeof bar.querySelector === "function" && bar.querySelector('.playbackSoundBadge'))
        || _queryFirst(document, ['.playControls .playbackSoundBadge', '.playbackSoundBadge']);

    if (badge) {
        const titleLink = _queryFirst(badge, ['.playbackSoundBadge__titleLink']);
        if (titleLink) {
            const attrTitle = typeof titleLink.getAttribute === "function" ? titleLink.getAttribute('title') : "";
            const spanEl = typeof titleLink.querySelector === "function" ? titleLink.querySelector('span[aria-hidden="true"]') : null;
            const rawTitle = (attrTitle || _readText(spanEl) || _readText(titleLink))
                .replace(/^current track:\s*/i, '')
                .trim();
            if (!isInvalidTrackText(rawTitle)) title = rawTitle;
        }

        const artistLink = _queryFirst(badge, ['.playbackSoundBadge__lightLink']);
        if (artistLink) {
            const attrArtist = typeof artistLink.getAttribute === "function" ? artistLink.getAttribute('title') : "";
            const rawArtist = (attrArtist || _readText(artistLink)).trim();
            if (!isInvalidTrackText(rawArtist)) artist = rawArtist;
        }

        const coverEl = _queryFirst(badge, [
            '.playbackSoundBadge__avatar .sc-artwork',
            '.playbackSoundBadge__avatar span[role="img"]',
            '.playbackSoundBadge__avatar img',
            '.sc-artwork',
            'img'
        ]);
        const rawCover = extractArtworkUrl(coverEl);
        if (rawCover) cover = upgradeSoundCloudArt(rawCover);
    }

    // Fallback: navigator.mediaSession.metadata bila badge belum terisi
    if (isInvalidTrackText(title)) {
        const mediaSession = typeof navigator !== "undefined" ? navigator.mediaSession : null;
        const meta = mediaSession ? mediaSession.metadata : null;
        const metaTitle = meta ? (meta.title || "").trim() : "";
        const metaArtist = meta ? (meta.artist || "").trim() : "";
        const metaCover = meta ? pickBestArtwork(meta.artwork) : "";
        if (!isInvalidTrackText(metaTitle)) {
            title = metaTitle;
            artist = !isInvalidTrackText(metaArtist) ? metaArtist : "";
            if (!cover && metaCover) cover = upgradeSoundCloudArt(metaCover);
        }
    }

    if (!title || isInvalidTrackText(title)) return null;

    const isPlaying = getIsPlaying();
    const { progress, currentStr, durationStr, currentSec, durationSec } = getPlaybackProgress();
    return {
        type: "now_playing",
        title,
        artist,
        cover,
        isPlaying,
        progress,
        currentStr,
        durationStr,
        currentSec,
        durationSec,
        timestampMs: Date.now(),
        platform: PLATFORM
    };
}

const GENERIC_CARD_WORDS = /^(play|pause|putar|jeda|album|single|ep|playlist|track|song|explicit|e|more|menu|like|love|add|queue|share|radio|artist|mix|repost)$/i;

function isNoiseCardToken(str) {
    if (isInvalidTrackText(str)) return true;
    const s = String(str).trim();
    if (s.startsWith('#')) return true;
    if (GENERIC_CARD_WORDS.test(s)) return true;
    return false;
}

function _isElementVisible(el) {
    if (!el || el.offsetParent === null) return false;
    if (typeof window !== "undefined" && typeof window.getComputedStyle === "function") {
        const st = window.getComputedStyle(el);
        if (st) {
            if (st.display === "none" || st.visibility === "hidden" || st.pointerEvents === "none") return false;
            if (st.opacity !== undefined && parseFloat(st.opacity) < 0.5) return false;
        }
    }
    return true;
}

function _readCardLabel(el) {
    if (!el) return "";
    const raw = (typeof el.getAttribute === "function" && (el.getAttribute('title') || el.getAttribute('aria-label')))
        || _readText(el);
    return String(raw || "").replace(/^play\s+/i, '').trim();
}

function _extractScCardTitleArtist(card) {
    let title = "";
    let artist = "";

    const titleSelectors = [
        '.playableTile__mainHeading',
        '.soundTitle__title span[aria-hidden="true"]',
        '.soundTitle__title span',
        '.soundTitle__title',
        '.trackItem__trackTitle',
        '.compactTrackListItem__trackTitle'
    ];
    for (const sel of titleSelectors) {
        const el = typeof card.querySelector === "function" ? card.querySelector(sel) : null;
        if (!el) continue;
        const cand = _readCardLabel(el);
        if (!isNoiseCardToken(cand)) {
            title = cand;
            break;
        }
    }

    const artistSelectors = [
        '.playableTile__usernameHeading',
        '.soundTitle__usernameText',
        '.soundTitle__username',
        '.trackItem__username',
        '.compactTrackListItem__userTitle'
    ];
    for (const sel of artistSelectors) {
        const el = typeof card.querySelector === "function" ? card.querySelector(sel) : null;
        if (!el) continue;
        const cand = _readCardLabel(el);
        if (!isNoiseCardToken(cand) && cand !== title) {
            artist = cand;
            break;
        }
    }

    // Fallback ke link a[href] utama & link kedua di dalam kartu
    if ((!title || !artist) && typeof card.querySelectorAll === "function") {
        const links = Array.from(card.querySelectorAll('a[href]'));
        for (const lnk of links) {
            const cand = _readCardLabel(lnk);
            if (isNoiseCardToken(cand)) continue;
            if (!title) {
                title = cand;
            } else if (!artist && cand !== title) {
                artist = cand;
                break;
            }
        }
    }

    if (!title && card.innerText) {
        const lines = String(card.innerText).split('\n').map(t => t.trim()).filter(t => !isNoiseCardToken(t));
        if (lines[0]) title = lines[0];
        if (!artist && lines[1] && lines[1] !== title) artist = lines[1];
    }

    return { title, artist };
}

// Ambil maksimal 35 kartu unik dari halaman SoundCloud (Discover, Feed, Likes, Search, Profile, Playlist)
function scanGridItems() {
    const CARD_SELECTOR = '.playableTile, .audibleTile, .soundList__item, .sound, .trackItem, .compactTrackList__item';
    const rawCards = Array.from(document.querySelectorAll(CARD_SELECTOR));
    const seenUrls = new Set();
    const seenTitleArtist = new Set();
    const seenNodes = new Set();
    const items = [];
    gridElements = [];

    for (const card of rawCards) {
        if (items.length >= MAX_GRID_ITEMS) break;
        if (seenNodes.has(card)) continue;
        if (typeof card.closest === "function") {
            if (card.closest('.playControls, header, nav, [aria-hidden="true"]')) continue;
            const parentCard = card.parentElement && typeof card.parentElement.closest === "function"
                ? card.parentElement.closest(CARD_SELECTOR)
                : null;
            if (parentCard && seenNodes.has(parentCard)) continue;
        }
        if (!_isElementVisible(card)) continue;

        const coverEl = _queryFirst(card, ['.sc-artwork', 'span[role="img"]', 'img']);
        const rawCover = extractArtworkUrl(coverEl || card);
        if (!rawCover) continue;

        const cover = upgradeSoundCloudArt(rawCover);
        const normUrl = normalizeCoverUrl(cover);
        if (!normUrl || seenUrls.has(normUrl)) continue;

        const { title: extractedTitle, artist } = _extractScCardTitleArtist(card);
        const title = extractedTitle || `Track ${items.length + 1}`;
        const taKey = `${title.toLowerCase().replace(/\s+/g, ' ')}|${artist.toLowerCase().replace(/\s+/g, ' ')}`;
        if (!title.startsWith('Track ') && seenTitleArtist.has(taKey)) continue;

        seenNodes.add(card);
        seenUrls.add(normUrl);
        if (!title.startsWith('Track ')) seenTitleArtist.add(taKey);

        const idx = items.length;
        const id = makeStableItemId(normUrl, title);
        gridElements.push({ id, cardEl: card, imgEl: coverEl || card, el: card, img: coverEl || card, normUrl, title, artist });
        items.push({ index: idx, id, title, artist, cover });
    }

    return items;
}

function _matchGridEntry(req) {
    const reqId = req.id ? String(req.id) : "";
    const reqNormUrl = req.cover ? normalizeCoverUrl(req.cover) : "";
    const reqTitle = req.title ? String(req.title).trim().toLowerCase() : "";
    const idx = Number.isInteger(req.index) ? req.index : -1;
    const hasIdentity = Boolean(reqId || reqNormUrl || reqTitle);

    const isLive = g => g && g.cardEl && g.cardEl.isConnected !== false;
    if (reqId) {
        const hit = gridElements.find(g => isLive(g) && g.id === reqId);
        if (hit) return hit;
    }
    if (reqNormUrl) {
        const hit = gridElements.find(g => isLive(g) && g.normUrl === reqNormUrl);
        if (hit) return hit;
    }
    if (reqTitle) {
        const hit = gridElements.find(g => isLive(g) && (g.title || "").trim().toLowerCase() === reqTitle);
        if (hit) return hit;
    }
    if (!hasIdentity && idx >= 0 && gridElements[idx] && isLive(gridElements[idx])) {
        return gridElements[idx];
    }
    return null;
}

function findConnectedCardEntry(targetOrIndex) {
    const req = (typeof targetOrIndex === "object" && targetOrIndex !== null)
        ? targetOrIndex
        : { index: targetOrIndex };

    const direct = _matchGridEntry(req);
    if (direct) return direct;

    const hasReqIdentity = Boolean(req.id || req.cover || req.title);
    const saved = (!hasReqIdentity && Number.isInteger(req.index)) ? gridElements[req.index] : null;
    const enriched = {
        index: req.index,
        id: req.id || (saved ? saved.id : ""),
        cover: req.cover || (saved ? saved.normUrl : ""),
        title: req.title || (saved ? saved.title : ""),
    };
    scanGridItems();
    return _matchGridEntry(enriched);
}

function _isNonPlayButton(btn) {
    const meta = [
        typeof btn.getAttribute === "function" ? btn.getAttribute('aria-label') : "",
        typeof btn.getAttribute === "function" ? btn.getAttribute('title') : "",
        typeof btn.getAttribute === "function" ? btn.getAttribute('data-testid') : "",
        btn.className || "",
        btn.innerText || ""
    ].filter(Boolean).join(' ');
    return /\b(more|menu|option|options|ellipsis|dots|like|unlike|heart|fav|favorite|save|bookmark|share|queue|add|close|remove|delete|shuffle|repeat|next|prev|previous|volume|mute|repost)\b/i.test(meta);
}

function _findSoundCloudCardPlayButton(cardEl) {
    if (!cardEl || typeof cardEl.querySelectorAll !== "function") return null;
    const PLAY_SELECTORS = [
        'a.sc-button-play',
        'button.sc-button-play',
        '.sc-button-play',
        '.playableTile__playButton',
        '.playButton',
        '[class*="playButton"]',
        'button[aria-label*="Play" i]',
        'a[title*="Play" i]',
        'button[title*="Play" i]'
    ];
    for (const sel of PLAY_SELECTORS) {
        const candidates = Array.from(cardEl.querySelectorAll(sel))
            .filter(btn => btn !== cardEl && !btn.disabled && btn.offsetParent !== null && !_isNonPlayButton(btn));
        if (candidates.length > 0) {
            return { el: candidates[0], selector: sel };
        }
    }
    const roleBtns = Array.from(cardEl.querySelectorAll('[role="button"]')).filter(btn => {
        if (btn === cardEl || btn.disabled || btn.offsetParent === null || _isNonPlayButton(btn)) return false;
        const label = [
            typeof btn.getAttribute === "function" ? btn.getAttribute('aria-label') : "",
            typeof btn.getAttribute === "function" ? btn.getAttribute('title') : "",
            (btn.innerText || "").trim().length <= 16 ? (btn.innerText || "") : ""
        ].filter(Boolean).join(' ');
        return /\bplay\b/i.test(label);
    });
    if (roleBtns.length > 0) {
        return { el: roleBtns[0], selector: '[role="button"]' };
    }
    return null;
}

function _findDetailPagePlayButton() {
    const DETAIL_SELS = [
        '.listenEngagement__playButton',
        '.listenEngagement .sc-button-play',
        '.soundTitle__playButton .sc-button-play',
        '.soundTitle__playButton button',
        '.soundTitle__playButton a',
        '.soundTitle__playButton',
        '.heroPlayButton',
        'main .sc-button-play',
        'main button[aria-label*="Play" i]'
    ];
    for (const sel of DETAIL_SELS) {
        const btns = Array.from(document.querySelectorAll(sel)).filter(btn => {
            if (btn.disabled || btn.offsetParent === null) return false;
            if (typeof btn.closest === "function" && btn.closest('.playControls, header, nav')) return false;
            return !_isNonPlayButton(btn);
        });
        if (btns.length > 0) return btns[0];
    }
    return null;
}

function _findCardNavLink(cardEl) {
    if (!cardEl) return null;
    return _queryFirst(cardEl, [
        'a.audibleTile__artworkLink',
        'a.playableTile__artworkLink',
        'a.playableTile__mainHeading',
        'a.soundTitle__title',
        'a.trackItem__trackTitle',
        'a[href^="/"]',
        'a[href]'
    ]);
}

function _emitHoverEvents(el) {
    if (!el || typeof el.dispatchEvent !== "function") return;
    if (typeof PointerEvent !== "undefined") {
        try { el.dispatchEvent(new PointerEvent('pointerenter', { bubbles: true })); } catch (_) {}
        try { el.dispatchEvent(new PointerEvent('pointerover', { bubbles: true })); } catch (_) {}
    }
    if (typeof MouseEvent !== "undefined") {
        try { el.dispatchEvent(new MouseEvent('mouseenter', { bubbles: true })); } catch (_) {}
        try { el.dispatchEvent(new MouseEvent('mouseover', { bubbles: true })); } catch (_) {}
    }
}

function _dispatchHover(cardEl, imgEl) {
    _emitHoverEvents(cardEl);
    if (cardEl && typeof cardEl.querySelectorAll === "function") {
        for (const art of cardEl.querySelectorAll('.audibleTile__artwork, .playableTile__artwork, .sound__coverArt, .sc-artwork')) {
            if (art !== cardEl) _emitHoverEvents(art);
        }
    }
    if (imgEl && imgEl !== cardEl) _emitHoverEvents(imgEl);
}

function _clickElementClean(el) {
    if (!el) return;
    const win = typeof window !== "undefined" ? window : undefined;
    const evOpts = { bubbles: true, cancelable: true, view: win };
    if (typeof el.dispatchEvent === "function") {
        if (typeof PointerEvent !== "undefined") {
            try { el.dispatchEvent(new PointerEvent('pointerdown', evOpts)); } catch (_) {}
        }
        if (typeof MouseEvent !== "undefined") {
            try { el.dispatchEvent(new MouseEvent('mousedown', evOpts)); } catch (_) {}
        }
        if (typeof PointerEvent !== "undefined") {
            try { el.dispatchEvent(new PointerEvent('pointerup', evOpts)); } catch (_) {}
        }
        if (typeof MouseEvent !== "undefined") {
            try { el.dispatchEvent(new MouseEvent('mouseup', evOpts)); } catch (_) {}
        }
    }
    if (typeof el.click === "function") {
        el.click();
    } else if (typeof el.dispatchEvent === "function" && typeof MouseEvent !== "undefined") {
        try { el.dispatchEvent(new MouseEvent('click', evOpts)); } catch (_) {}
    }
}

function triggerCardPlayback(entryOrEl) {
    const cardEl = entryOrEl && entryOrEl.cardEl ? entryOrEl.cardEl : entryOrEl;
    const imgEl = entryOrEl && entryOrEl.imgEl ? entryOrEl.imgEl : null;
    if (!cardEl) return { ok: false, method: "none", clickedSelector: null, pendingHoverWait: false };

    // 1. Hover kartu & area artwork agar tombol Play dinamis SoundCloud ter-render
    _dispatchHover(cardEl, imgEl);

    // 2. Cek tombol Play secara sinkron di dalam kartu
    const hit = _findSoundCloudCardPlayButton(cardEl);
    if (hit) {
        _clickElementClean(hit.el);
        return { ok: true, method: "sc_play_button", clickedSelector: hit.selector, pendingHoverWait: false };
    }

    return { ok: true, method: "hover_wait", clickedSelector: null, pendingHoverWait: true };
}

function scheduleNowPlayingResync() {
    for (const delay of [250, 700, 1300]) {
        setTimeout(() => {
            lastState = "";
            sendNowPlaying(true);
        }, delay);
    }
}

function handlePlayGridItem(data) {
    const beforeUrl = typeof location !== "undefined" ? location.href : "";
    const beforeNp = getNowPlaying();
    const beforeTrack = (beforeNp && beforeNp.title ? beforeNp.title : "").trim().toLowerCase();
    const beforePlaying = getIsPlaying();

    const entry = findConnectedCardEntry(data);
    if (!entry) {
        console.log("[SoundCloud AR] play_grid_item:", {
            ok: false,
            cardClass: "",
            title: data.title || "",
            playButtonFound: false,
            clickedSelector: null,
            beforeTrack,
            changed: false
        });
        if (ws && ws.readyState === WebSocket.OPEN) {
            ws.send(JSON.stringify({
                type: "play_result",
                ok: false,
                method: "not_found",
                title: data.title || "",
                id: data.id || ""
            }));
        }
        return { ok: false, method: "not_found", title: data.title || "" };
    }

    const cardEl = entry.cardEl;
    const res = triggerCardPlayback(entry);
    let method = res.method;
    let playFound = !res.pendingHoverWait;
    let clickedSelector = res.clickedSelector;

    const hasPlaybackStarted = () => {
        const curNp = getNowPlaying();
        const curTrack = (curNp && curNp.title ? curNp.title : "").trim().toLowerCase();
        const curPlaying = getIsPlaying();
        return Boolean((curTrack && curTrack !== beforeTrack) || (!beforePlaying && curPlaying));
    };

    let detailClicked = false;
    const scheduleDetailAutoPlay = () => {
        for (const delay of [450, 900]) {
            setTimeout(() => {
                if (detailClicked || hasPlaybackStarted()) return;
                const detailPlay = _findDetailPagePlayButton();
                if (detailPlay) {
                    detailClicked = true;
                    _clickElementClean(detailPlay);
                    console.log("[SoundCloud AR] play_grid_item auto-play detail:", typeof location !== "undefined" ? location.href : "");
                    scheduleNowPlayingResync();
                }
            }, delay);
        }
    };

    // Jika React baru me-render tombol Play setelah hover, tunggu 40ms sebelum klik atau navigasi kartu
    if (res.pendingHoverWait) {
        setTimeout(() => {
            const lateHit = _findSoundCloudCardPlayButton(cardEl);
            if (lateHit) {
                playFound = true;
                clickedSelector = lateHit.selector;
                method = "sc_play_button_hover";
                _clickElementClean(lateHit.el);
            } else {
                const navLink = _findCardNavLink(cardEl);
                clickedSelector = navLink ? "nav_link" : "card_el";
                method = "card_nav_click";
                _clickElementClean(navLink || cardEl);
                const isRow = (typeof cardEl.matches === "function" && cardEl.matches('.trackItem, .compactTrackList__item, [role="row"], tr, li'))
                    || /\b(trackItem|compactTrackList__item|row)\b/i.test(String(cardEl.className || ""));
                if (isRow && navLink && navLink !== cardEl) {
                    _clickElementClean(cardEl);
                }
            }
            scheduleNowPlayingResync();
        }, 40);
    }

    // Verifikasi pada 500ms: jika lagu belum berganti/berputar, buka tautan kartu lalu auto-play detail (450ms & 900ms)
    setTimeout(() => {
        if (hasPlaybackStarted()) return;
        const curUrl = typeof location !== "undefined" ? location.href : "";
        if (!curUrl || curUrl === beforeUrl) {
            const navLink = _findCardNavLink(cardEl);
            if (navLink) {
                clickedSelector = clickedSelector || "fallback_nav_link";
                _clickElementClean(navLink);
            }
        }
        scheduleDetailAutoPlay();
    }, 500);

    // Log diagnostik lengkap pada 600ms untuk verifikasi di Chrome DevTools
    setTimeout(() => {
        const afterNp = getNowPlaying();
        const afterTrack = (afterNp && afterNp.title ? afterNp.title : "").trim().toLowerCase();
        console.log("[SoundCloud AR] play_grid_item:", {
            cardClass: cardEl.className || "",
            title: entry.title,
            playButtonFound: playFound,
            clickedSelector,
            beforeTrack,
            afterTrack,
            changed: Boolean(afterTrack && afterTrack !== beforeTrack)
        });
    }, 600);

    if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({
            type: "play_result",
            ok: true,
            method,
            title: entry.title,
            id: entry.id
        }));
    }

    scheduleNowPlayingResync();
    return { ok: true, method, title: entry.title };
}

function sendGridItems(force = false) {
    if (!ws || ws.readyState !== WebSocket.OPEN) return;
    const items = scanGridItems();
    if (items.length === 0) return;

    const signature = items.map(it => it.id).join(';;');
    if (force || signature !== lastGridSignature) {
        lastGridSignature = signature;
        console.log(`[SoundCloud Bridge] Mengirim ${items.length} kartu ke AR Grid`);
        ws.send(JSON.stringify({ type: "grid_items", items }));
    }
}

function sendNowPlaying(force = false) {
    if (!ws || ws.readyState !== WebSocket.OPEN) return;
    const data = getNowPlaying();
    if (!data) return;

    const stateKey = [
        data.title,
        data.artist,
        data.cover,
        data.isPlaying ? "1" : "0",
        data.currentStr,
        data.durationStr,
        Math.round(data.progress * 1000)
    ].join('|');
    if (force || stateKey !== lastState) {
        lastState = stateKey;
        ws.send(JSON.stringify(data));
    }
}

function connect() {
    ws = new WebSocket("ws://localhost:8765");

    ws.onopen = () => {
        lastState = "";
        lastGridSignature = "";
        console.log("[SoundCloud Bridge] Terhubung ke Python!");
        ws.send(JSON.stringify({ type: "status", message: "SoundCloud Connected", platform: PLATFORM }));
        setTimeout(() => {
            sendNowPlaying(true);
            sendGridItems(true);
        }, 400);
    };

    ws.onmessage = (event) => {
        const data = JSON.parse(event.data);

        if (data.action === "play_pause") {
            clickVisibleButton(['.playControls .playControls__play', '.playControls__play', 'button.playControl']);
            for (const delay of [100, 350]) {
                setTimeout(() => {
                    lastState = "";
                    sendNowPlaying(true);
                }, delay);
            }
            return;
        } else if (data.action === "next") {
            clickVisibleButton(['.playControls .skipControl__next', '.skipControl__next', '.playControls__next']);
        } else if (data.action === "prev") {
            clickVisibleButton(['.playControls .skipControl__previous', '.skipControl__previous', '.playControls__prev']);
        } else if (data.action === "request_sync") {
            lastState = "";
            lastGridSignature = "";
            sendNowPlaying(true);
            sendGridItems(true);
            return;
        } else if (data.action === "request_grid") {
            sendGridItems(true);
            return;
        } else if (data.action === "play_grid_item") {
            handlePlayGridItem(data);
            return;
        }
        setTimeout(() => sendNowPlaying(true), 300);
    };

    ws.onclose = () => {
        setTimeout(connect, 3000);
    };
}

connect();
setInterval(() => sendNowPlaying(false), 300);
setInterval(() => {
    if (!ws || ws.readyState !== WebSocket.OPEN) return;
    if (typeof location !== "undefined" && location.href !== lastUrl) {
        lastUrl = location.href;
        lastGridSignature = "";
        setTimeout(() => {
            sendNowPlaying(true);
            sendGridItems(true);
        }, 400);
    } else if (!lastGridSignature) {
        sendGridItems(false);
    }
}, 1500);
