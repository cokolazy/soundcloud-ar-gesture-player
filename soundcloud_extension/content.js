const MAX_GRID_ITEMS = 35;
let ws;
let lastState = "";
let lastGridSignature = "";
let lastGridCount = -1;
let lastUrl = typeof location !== "undefined" ? location.href : "";
let gridElements = [];

function detectPlatform(hostnameOverride) {
    const rawHost = hostnameOverride !== undefined
        ? hostnameOverride
        : (typeof location !== "undefined" && location.hostname ? location.hostname : "");
    const host = String(rawHost || "").toLowerCase();
    if (host.includes("music.youtube.com")) return "YOUTUBE MUSIC";
    if (host.includes("spotify.com")) return "SPOTIFY";
    if (host.includes("octavestreaming.com")) return "OCTAVE";
    return "SOUNDCLOUD";
}

function clickVisibleButton(selectors) {
    for (const selector of selectors) {
        const buttons = document.querySelectorAll(selector);
        for (const btn of buttons) {
            const hasVisibleRect = typeof btn.getBoundingClientRect === "function"
                ? (() => { const r = btn.getBoundingClientRect(); return !r || (r.width > 0 && r.height > 0); })()
                : true;
            if (btn.offsetParent !== null && hasVisibleRect) {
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

function upgradeYouTubeMusicArt(url) {
    if (!url) return "";
    return String(url)
        .replace(/=w\d+-h\d+[^/?#&\s]*/i, "=w544-h544")
        .replace(/=s\d+[^/?#&\s]*/i, "=s544");
}

function _parseCssBgUrl(bg) {
    if (!bg || bg === "none") return "";
    const match = String(bg).match(/url\(\s*(['"]?)(.*?)\1\s*\)/i);
    if (!match || !match[2]) return "";
    const url = match[2].trim();
    if (!url || /^data:image\/gif/i.test(url)) return "";
    return url;
}

function _getImgUrl(node) {
    if (!node) return "";
    const raw = (node.currentSrc || node.src || (typeof node.getAttribute === "function" ? node.getAttribute("src") : "") || "").trim();
    if (!raw || /^data:image\/gif/i.test(raw)) return "";
    return raw;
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
        if (node.tagName === "IMG") {
            const imgUrl = _getImgUrl(node);
            if (imgUrl) return imgUrl;
        }
        const inlineUrl = node.style ? _parseCssBgUrl(node.style.backgroundImage) : "";
        if (inlineUrl) return inlineUrl;
        if (typeof window !== "undefined" && typeof window.getComputedStyle === "function") {
            const st = window.getComputedStyle(node);
            const compUrl = st ? _parseCssBgUrl(st.backgroundImage) : "";
            if (compUrl) return compUrl;
        }
        const fbUrl = _getImgUrl(node);
        if (fbUrl) return fbUrl;
    }
    return "";
}

function _isReasonableImageSize(img) {
    if (!img) return false;
    if (typeof img.getBoundingClientRect === "function") {
        const rect = img.getBoundingClientRect();
        if (rect && (rect.width > 0 || rect.height > 0)) {
            return rect.width >= 36 && rect.height >= 36;
        }
    }
    const iw = Math.max(Number(img.width) || 0, Number(img.naturalWidth) || 0);
    const ih = Math.max(Number(img.height) || 0, Number(img.naturalHeight) || 0);
    if (iw > 0 || ih > 0) {
        return iw >= 36 && ih >= 36;
    }
    if (img.complete === false) {
        return Boolean(_getImgUrl(img));
    }
    return Boolean(_getImgUrl(img));
}

function _climbToCardContainer(img, preferredSelector, stopContainer) {
    if (!img) return null;
    if (preferredSelector && typeof img.closest === "function") {
        const matched = img.closest(preferredSelector);
        if (matched && matched !== stopContainer) return matched;
    }
    let cur = img.parentElement;
    let best = cur;
    for (let depth = 0; depth < 3 && cur; depth++) {
        if (cur === stopContainer) break;
        const tag = String(cur.tagName || "").toUpperCase();
        if (tag === "MAIN" || tag === "BODY" || tag === "SECTION" || tag === "DOCUMENT") break;
        best = cur;
        const hasLink = typeof cur.querySelector === "function" && cur.querySelector('a[href]');
        const hasText = Boolean(_readText(cur));
        if (hasLink && hasText) return cur;
        cur = cur.parentElement;
    }
    return best || img.parentElement || img;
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

function _readMediaSessionFallback(upgrader) {
    const mediaSession = typeof navigator !== "undefined" ? navigator.mediaSession : null;
    const meta = mediaSession ? mediaSession.metadata : null;
    if (!meta) return { title: "", artist: "", cover: "" };
    const metaTitle = (meta.title || "").trim();
    const metaArtist = (meta.artist || "").trim();
    const metaCover = pickBestArtwork(meta.artwork);
    return {
        title: !isInvalidTrackText(metaTitle) ? metaTitle : "",
        artist: !isInvalidTrackText(metaArtist) ? metaArtist : "",
        cover: metaCover ? (upgrader ? upgrader(metaCover) : metaCover) : ""
    };
}

function _buildProgressResult(currentSec, durationSec) {
    let cur = Number.isFinite(currentSec) && currentSec >= 0 ? currentSec : 0;
    let progress = 0;
    let durationStr = "0:00";
    let finalDurationSec = 0;
    if (Number.isFinite(durationSec) && durationSec > 0) {
        if (cur > durationSec) cur = durationSec;
        progress = Math.max(0, Math.min(1, cur / durationSec));
        durationStr = formatTime(durationSec);
        finalDurationSec = durationSec;
    } else {
        durationStr = cur > 0 ? "--:--" : "0:00";
    }
    return {
        progress: Number(progress.toFixed(4)),
        currentStr: formatTime(cur),
        durationStr,
        currentSec: Number(cur.toFixed(3)),
        durationSec: Number(finalDurationSec.toFixed(3))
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
    return String(raw || "").replace(/^(play|putar)\s+/i, '').trim();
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
        for (const art of cardEl.querySelectorAll('.audibleTile__artwork, .playableTile__artwork, .sound__coverArt, .sc-artwork, img')) {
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

function _dblClickElementClean(el) {
    if (!el) return;
    const win = typeof window !== "undefined" ? window : undefined;
    const evOpts = { bubbles: true, cancelable: true, detail: 2, view: win };
    if (typeof el.dispatchEvent === "function" && typeof MouseEvent !== "undefined") {
        try { el.dispatchEvent(new MouseEvent('dblclick', evOpts)); } catch (_) {}
    }
}

// =========================================================================
// ADAPTER 1: SOUNDCLOUD (Logika stabil dipertahankan 100%)
// =========================================================================
function _scFindPlayControlsBar() {
    for (const sel of ['.playControls', '.playControls__inner']) {
        const nodes = document.querySelectorAll(sel);
        for (const el of nodes) {
            if (el.offsetParent !== null) return el;
        }
        if (nodes.length > 0) return nodes[0];
    }
    return null;
}

function _scGetIsPlaying() {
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

function _scGetPlaybackProgress() {
    const bar = _scFindPlayControlsBar();
    const scope = bar || document;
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

    return _buildProgressResult(currentSec, durationSec);
}

function _scGetNowPlayingMeta() {
    let title = "";
    let artist = "";
    let cover = "";

    const bar = _scFindPlayControlsBar();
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

    if (isInvalidTrackText(title)) {
        const ms = _readMediaSessionFallback(upgradeSoundCloudArt);
        if (ms.title) {
            title = ms.title;
            artist = ms.artist;
            if (!cover && ms.cover) cover = ms.cover;
        }
    }
    return { title, artist, cover };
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

function _scScanGridItems() {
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

function triggerCardPlayback(entryOrEl) {
    const cardEl = entryOrEl && entryOrEl.cardEl ? entryOrEl.cardEl : entryOrEl;
    const imgEl = entryOrEl && entryOrEl.imgEl ? entryOrEl.imgEl : null;
    if (!cardEl) return { ok: false, method: "none", clickedSelector: null, pendingHoverWait: false };

    _dispatchHover(cardEl, imgEl);
    const hit = _findSoundCloudCardPlayButton(cardEl);
    if (hit) {
        _clickElementClean(hit.el);
        return { ok: true, method: "sc_play_button", clickedSelector: hit.selector, pendingHoverWait: false };
    }
    return { ok: true, method: "hover_wait", clickedSelector: null, pendingHoverWait: true };
}

function _scHandlePlayGridItem(data) {
    const beforeUrl = typeof location !== "undefined" ? location.href : "";
    const beforeNp = getNowPlaying();
    const beforeTrack = (beforeNp && beforeNp.title ? beforeNp.title : "").trim().toLowerCase();
    const beforePlaying = getIsPlaying();

    const entry = findConnectedCardEntry(data);
    if (!entry) {
        return _emitPlayNotFound(data, beforeTrack);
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
                    console.log("[AR Bridge] play_grid_item auto-play detail:", typeof location !== "undefined" ? location.href : "");
                    scheduleNowPlayingResync();
                }
            }, delay);
        }
    };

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

    _emitPlayResult(true, method, entry);
    scheduleNowPlayingResync();
    return { ok: true, method, title: entry.title };
}

// =========================================================================
// ADAPTER 2: YOUTUBE MUSIC (music.youtube.com)
// =========================================================================
function _ytmGetIsPlaying() {
    const btns = document.querySelectorAll('#play-pause-button, ytmusic-player-bar #play-pause-button');
    for (const btn of btns) {
        if (btn.offsetParent === null) continue;
        const label = [
            typeof btn.getAttribute === "function" ? btn.getAttribute('aria-label') : "",
            typeof btn.getAttribute === "function" ? btn.getAttribute('title') : ""
        ].filter(Boolean).join(' ');
        if (/\b(pause|jeda)\b/i.test(label)) return true;
        if (/\b(play|putar)\b/i.test(label)) return false;
    }
    const videoEls = document.querySelectorAll('video');
    for (const vid of videoEls) {
        if ((Number.isFinite(vid.duration) && vid.duration > 0) || (Number.isFinite(vid.currentTime) && vid.currentTime > 0)) {
            return !vid.paused && vid.ended !== true;
        }
    }
    const mediaSession = typeof navigator !== "undefined" ? navigator.mediaSession : null;
    if (mediaSession && mediaSession.playbackState === "playing") return true;
    return false;
}

function _ytmGetPlaybackProgress() {
    let currentSec = NaN;
    let durationSec = NaN;
    const progEl = _queryFirst(document, ['ytmusic-player-bar #progress-bar', '#progress-bar']);
    if (progEl && typeof progEl.getAttribute === "function") {
        const vNow = parseFloat(progEl.getAttribute('aria-valuenow'));
        const vMax = parseFloat(progEl.getAttribute('aria-valuemax'));
        if (Number.isFinite(vNow) && vNow >= 0) currentSec = vNow;
        if (Number.isFinite(vMax) && vMax > 0) durationSec = vMax;
    }

    if (!Number.isFinite(durationSec) || durationSec <= 0) {
        const videoEls = document.querySelectorAll('video');
        for (const vid of videoEls) {
            if (Number.isFinite(vid.duration) && vid.duration > 0) {
                if (!Number.isFinite(currentSec) && Number.isFinite(vid.currentTime)) currentSec = vid.currentTime;
                durationSec = vid.duration;
                break;
            }
        }
    }

    if (!Number.isFinite(durationSec) || durationSec <= 0 || !Number.isFinite(currentSec)) {
        const timeEl = _queryFirst(document, ['.time-info.ytmusic-player-bar', 'ytmusic-player-bar .time-info']);
        const rawTime = _readText(timeEl);
        if (rawTime && rawTime.includes('/')) {
            const [leftStr, rightStr] = rawTime.split('/');
            const pCur = parseTimeString(leftStr);
            const pDur = parseTimeString(rightStr);
            if (!Number.isFinite(currentSec) && Number.isFinite(pCur)) currentSec = pCur;
            if ((!Number.isFinite(durationSec) || durationSec <= 0) && Number.isFinite(pDur) && pDur > 0) durationSec = pDur;
        }
    }

    return _buildProgressResult(currentSec, durationSec);
}

function _ytmGetNowPlayingMeta() {
    let title = "";
    let artist = "";
    let cover = "";

    const bar = _queryFirst(document, ['ytmusic-player-bar']);
    if (bar) {
        const titleEl = _queryFirst(bar, ['.title.ytmusic-player-bar', '.content-info-wrapper .title', '.title']);
        const rawTitle = _readText(titleEl);
        if (!isInvalidTrackText(rawTitle)) title = rawTitle;

        const bylineEl = _queryFirst(bar, ['.byline.ytmusic-player-bar', '.content-info-wrapper .byline', '.byline']);
        if (bylineEl) {
            const firstLink = typeof bylineEl.querySelector === "function" ? bylineEl.querySelector('a') : null;
            const linkText = _readText(firstLink);
            if (!isNoiseCardToken(linkText)) {
                artist = linkText;
            } else {
                const parts = _readText(bylineEl).split(/\s*[•·]\s*/).map(s => s.trim()).filter(s => !isNoiseCardToken(s));
                if (parts[0]) artist = parts[0];
            }
        }

        const imgEl = _queryFirst(bar, ['img.image.ytmusic-player-bar', '.thumbnail-image-wrapper img', 'img']);
        const rawCover = extractArtworkUrl(imgEl);
        if (rawCover) cover = upgradeYouTubeMusicArt(rawCover);
    }

    if (isInvalidTrackText(title)) {
        const ms = _readMediaSessionFallback(upgradeYouTubeMusicArt);
        if (ms.title) {
            title = ms.title;
            artist = ms.artist;
            if (!cover && ms.cover) cover = ms.cover;
        }
    }
    return { title, artist, cover };
}

function _ytmExtractCardTitleArtist(card) {
    let title = _readCardLabel(_queryFirst(card, ['.title a', '.title yt-formatted-string', '.title', 'yt-formatted-string.title', 'a[href*="/watch"]', 'a[href*="/browse"]', '[dir="auto"]']));
    let artist = "";
    const subEl = _queryFirst(card, ['.subtitle a', '.secondary-flex-columns a', '.subtitle', '.secondary-flex-columns']);
    if (subEl) {
        const parts = _readText(subEl).split(/\s*[•·]\s*/).map(s => s.trim()).filter(s => !isNoiseCardToken(s));
        if (parts[0] && parts[0] !== title) artist = parts[0];
    }
    if ((!title || isNoiseCardToken(title)) && card.innerText) {
        const lines = String(card.innerText).split('\n').map(t => t.trim()).filter(t => !isNoiseCardToken(t));
        if (lines[0]) title = lines[0];
        if (!artist && lines[1] && lines[1] !== title) artist = lines[1];
    }
    return { title, artist };
}

function _ytmScanGridItems() {
    const CARD_SEL = 'ytmusic-two-row-item-renderer, ytmusic-responsive-list-item-renderer, ytmusic-carousel-shelf-renderer ytmusic-two-row-item-renderer, ytmusic-carousel-shelf-renderer ytmusic-responsive-list-item-renderer';
    const rawCards = Array.from(document.querySelectorAll(CARD_SEL));
    const seenIds = new Set();
    const seenTitleArtist = new Set();
    const seenNodes = new Set();
    const items = [];
    gridElements = [];

    const pushYtmItem = (card, coverEl, rawCover) => {
        if (!rawCover) return;
        const cover = upgradeYouTubeMusicArt(rawCover);
        const normUrl = normalizeCoverUrl(cover);
        if (!normUrl) return;

        let { title, artist } = _ytmExtractCardTitleArtist(card);
        if ((!title || isNoiseCardToken(title)) && coverEl && typeof coverEl.getAttribute === "function") {
            const altTxt = (coverEl.getAttribute('alt') || coverEl.alt || "").trim();
            if (!isNoiseCardToken(altTxt)) title = altTxt;
        }
        if (!title || isNoiseCardToken(title)) title = `Track ${items.length + 1}`;

        const id = makeStableItemId(normUrl, title);
        if (seenIds.has(id)) return;
        const taKey = `${title.toLowerCase().replace(/\s+/g, ' ')}|${artist.toLowerCase().replace(/\s+/g, ' ')}`;
        if (!title.startsWith('Track ') && seenTitleArtist.has(taKey)) return;

        seenNodes.add(card);
        seenIds.add(id);
        if (!title.startsWith('Track ')) seenTitleArtist.add(taKey);

        const idx = items.length;
        gridElements.push({ id, cardEl: card, imgEl: coverEl || card, el: card, img: coverEl || card, normUrl, title, artist });
        items.push({ index: idx, id, title, artist, cover });
    };

    for (const card of rawCards) {
        if (items.length >= MAX_GRID_ITEMS) break;
        if (seenNodes.has(card)) continue;
        if (typeof card.closest === "function" && card.closest('ytmusic-player-bar, header, nav, [aria-hidden="true"]')) continue;
        if (!_isElementVisible(card)) continue;

        const coverEl = _queryFirst(card, ['img.yt-img-shadow', 'img.image', 'img']);
        const rawCover = extractArtworkUrl(coverEl || card);
        pushYtmItem(card, coverEl, rawCover);
    }

    if (items.length < 3) {
        const browseScope = _queryFirst(document, ['ytmusic-browse-response', 'ytmusic-search-page']) || document.body || document;
        const imgs = Array.from(browseScope.querySelectorAll('img'));
        for (const img of imgs) {
            if (items.length >= MAX_GRID_ITEMS) break;
            if (typeof img.closest === "function" && img.closest('ytmusic-player-bar, header, nav, [aria-hidden="true"]')) continue;
            if (!_isElementVisible(img)) continue;
            const rawCover = _getImgUrl(img);
            if (!/^https?:\/\/.*(?:googleusercontent\.com|ytimg\.com)/i.test(rawCover)) continue;
            if (!_isReasonableImageSize(img)) continue;
            const card = _climbToCardContainer(
                img,
                'ytmusic-two-row-item-renderer, ytmusic-responsive-list-item-renderer, [role="listitem"], [role="button"], a, li',
                browseScope
            );
            if (!card || seenNodes.has(card)) continue;
            pushYtmItem(card, img, rawCover);
        }
    }
    return items;
}

function _ytmFindCardPlayButton(cardEl) {
    if (!cardEl || typeof cardEl.querySelectorAll !== "function") return null;
    for (const sel of [
        'ytmusic-play-button-renderer button',
        'ytmusic-play-button-renderer[aria-label*="Play" i]',
        'ytmusic-play-button-renderer[aria-label*="Putar" i]',
        'ytmusic-play-button-renderer',
        'button[aria-label*="Play" i]',
        'button[aria-label*="Putar" i]',
        'button[title*="Play" i]',
        'button[title*="Putar" i]'
    ]) {
        const cands = Array.from(cardEl.querySelectorAll(sel))
            .filter(btn => btn !== cardEl && !btn.disabled && btn.offsetParent !== null && !_isNonPlayButton(btn));
        if (cands.length > 0) return { el: cands[0], selector: sel };
    }
    return null;
}

function _ytmHandlePlayGridItem(data) {
    const beforeNp = getNowPlaying();
    const beforeTrack = (beforeNp && beforeNp.title ? beforeNp.title : "").trim().toLowerCase();
    const entry = findConnectedCardEntry(data);
    if (!entry) return _emitPlayNotFound(data, beforeTrack);

    const cardEl = entry.cardEl;
    _dispatchHover(cardEl, entry.imgEl);
    const hit = _ytmFindCardPlayButton(cardEl);
    let method = "ytm_card_click";
    if (hit) {
        method = "ytm_play_button";
        _clickElementClean(hit.el);
    } else {
        const link = _queryFirst(cardEl, ['a.yt-simple-endpoint', 'a[href]', '.title a', 'img']) || cardEl;
        _clickElementClean(link);
    }

    _emitPlayResult(true, method, entry);
    scheduleNowPlayingResync();
    return { ok: true, method, title: entry.title };
}

// =========================================================================
// ADAPTER 3: SPOTIFY WEB (open.spotify.com)
// =========================================================================
function _spGetIsPlaying() {
    const btns = document.querySelectorAll('[data-testid="control-button-playpause"]');
    for (const btn of btns) {
        if (btn.offsetParent === null) continue;
        const label = [
            typeof btn.getAttribute === "function" ? btn.getAttribute('aria-label') : "",
            typeof btn.getAttribute === "function" ? btn.getAttribute('title') : ""
        ].filter(Boolean).join(' ');
        if (/\b(pause|jeda)\b/i.test(label)) return true;
        if (/\b(play|putar)\b/i.test(label)) return false;
    }
    const mediaSession = typeof navigator !== "undefined" ? navigator.mediaSession : null;
    if (mediaSession && mediaSession.playbackState === "playing") return true;
    return false;
}

function _spGetPlaybackProgress() {
    let currentSec = NaN;
    let durationSec = NaN;

    const posText = _readText(_queryFirst(document, ['[data-testid="playback-position"]']));
    const durText = _readText(_queryFirst(document, ['[data-testid="playback-duration"]']));
    const pCur = parseTimeString(posText);
    const pDur = parseTimeString(durText);
    if (Number.isFinite(pCur) && pCur >= 0) currentSec = pCur;
    if (Number.isFinite(pDur) && pDur > 0) durationSec = pDur;

    const rangeEl = _queryFirst(document, ['[data-testid="playback-progressbar"] input[type="range"]', 'input[type="range"][aria-label*="playback" i]']);
    if (rangeEl) {
        let rVal = parseFloat(rangeEl.value !== undefined ? rangeEl.value : (typeof rangeEl.getAttribute === "function" ? rangeEl.getAttribute('value') : NaN));
        let rMax = parseFloat(rangeEl.max !== undefined ? rangeEl.max : (typeof rangeEl.getAttribute === "function" ? rangeEl.getAttribute('max') : NaN));
        if (Number.isFinite(rMax) && rMax > 36000) {
            rVal = rVal / 1000.0;
            rMax = rMax / 1000.0;
        }
        if (!Number.isFinite(currentSec) && Number.isFinite(rVal) && rVal >= 0) currentSec = rVal;
        if ((!Number.isFinite(durationSec) || durationSec <= 0) && Number.isFinite(rMax) && rMax > 0) durationSec = rMax;
    }

    return _buildProgressResult(currentSec, durationSec);
}

function _spGetNowPlayingMeta() {
    let title = "";
    let artist = "";
    let cover = "";

    const widget = _queryFirst(document, ['[data-testid="now-playing-widget"]']);
    if (widget) {
        const titleEl = _queryFirst(widget, ['[data-testid="context-item-info-title"] a', '[data-testid="context-item-info-title"]']);
        const rawTitle = _readText(titleEl);
        if (!isInvalidTrackText(rawTitle)) title = rawTitle;

        const artistEl = _queryFirst(widget, ['[data-testid="context-item-info-artist"]', '[data-testid="context-item-info-subtitles"] a']);
        const rawArtist = _readText(artistEl);
        if (!isInvalidTrackText(rawArtist)) artist = rawArtist;

        const coverEl = _queryFirst(widget, ['[data-testid="cover-art-image"]', 'img']);
        const rawCover = extractArtworkUrl(coverEl);
        if (rawCover) cover = rawCover;
    }

    if (isInvalidTrackText(title)) {
        const ms = _readMediaSessionFallback(null);
        if (ms.title) {
            title = ms.title;
            artist = ms.artist;
            if (!cover && ms.cover) cover = ms.cover;
        }
    }
    return { title, artist, cover };
}

function _spIsTrackRow(cardEl) {
    if (!cardEl) return false;
    const tid = typeof cardEl.getAttribute === "function" ? cardEl.getAttribute('data-testid') : "";
    if (tid === 'tracklist-row') return true;
    const role = typeof cardEl.getAttribute === "function" ? cardEl.getAttribute('role') : "";
    const rowIdx = typeof cardEl.getAttribute === "function" ? cardEl.getAttribute('aria-rowindex') : null;
    if (role === 'row' && rowIdx !== null && rowIdx !== "") return true;
    return typeof cardEl.matches === "function" && cardEl.matches('[data-testid="tracklist-row"], [role="row"][aria-rowindex]');
}

function _spFindNavLink(cardEl) {
    if (!cardEl) return null;
    if (cardEl.tagName === "A" && typeof cardEl.getAttribute === "function" && cardEl.getAttribute('href')) {
        return cardEl;
    }
    return _queryFirst(cardEl, [
        'a[href*="/album/"]',
        'a[href*="/playlist/"]',
        'a[href*="/track/"]',
        'a[href*="/artist/"]',
        'a[href*="/show/"]',
        'a[href]'
    ]);
}

function _spExtractCardTitleArtist(card, coverEl) {
    let title = _readCardLabel(_queryFirst(card, [
        '[data-testid="internal-track-link"]',
        '[data-encore-id="cardTitle"]',
        '[data-testid="card-title"]',
        'p[data-encore-id="cardTitle"]',
        'a[href*="/track/"]',
        'a[href*="/album/"]',
        'a[href*="/playlist/"]',
        '[dir="auto"]'
    ]));
    let artist = _readCardLabel(_queryFirst(card, [
        'a[href*="/artist/"]',
        '[data-encore-id="cardSubtitle"]',
        '[data-testid="card-subtitle"]',
        'p[data-encore-id="cardSubtitle"]'
    ]));
    if ((!title || !artist) && card.innerText) {
        const lines = String(card.innerText).split('\n').map(t => t.trim()).filter(t => !isNoiseCardToken(t));
        if (!title && lines[0]) title = lines[0];
        if (!artist && lines[1] && lines[1] !== title) artist = lines[1];
    }
    if ((!title || isNoiseCardToken(title)) && coverEl) {
        const alt = typeof coverEl.getAttribute === "function" ? (coverEl.getAttribute('alt') || coverEl.alt || "") : (coverEl.alt || "");
        if (!isNoiseCardToken(alt)) title = String(alt).trim();
    }
    if (artist === title) artist = "";
    return { title, artist };
}

function _spScanGridItems() {
    const scope = _queryFirst(document, ['main', '[role="main"]', '.main-view-container', '[data-testid="main-view"]']) || document.body || document;
    const EXCLUDE_SEL = '[data-testid="now-playing-bar"], [data-testid="now-playing-widget"], footer, nav, [aria-hidden="true"]';
    const CARD_SEL = [
        '[data-encore-id="card"]',
        '[data-testid="card"]',
        '[data-testid="shortcuts-item"]',
        '[data-testid="shortcut-card"]',
        '[data-testid="herocard-click-handler"]',
        'section[data-testid="component-shelf"] [role="group"]',
        '[data-encore-id="listRow"]',
        '[data-testid="tracklist-row"]',
        '[role="row"][aria-rowindex]'
    ].join(', ');

    const headerCoverEl = _queryFirst(scope, [
        '[data-testid="entity-image"] img',
        '[data-testid="playlist-image"] img',
        'section img[src*="scdn.co"]',
        'img[data-testid="cover-art-image"]'
    ]) || _queryFirst(document, ['[data-testid="entity-image"] img', '[data-testid="playlist-image"] img']);
    const pageHeaderCover = extractArtworkUrl(headerCoverEl);

    const seenIds = new Set();
    const seenHrefs = new Set();
    const seenTitleArtist = new Set();
    const seenNodes = new Set();
    const items = [];
    gridElements = [];

    const pushSpItem = (card, coverEl, rawCover) => {
        const isRow = _spIsTrackRow(card);
        const cover = rawCover || (isRow ? pageHeaderCover : "");
        if (!cover) return;

        const normUrl = normalizeCoverUrl(cover);
        if (!normUrl) return;

        const { title: rawTitle, artist } = _spExtractCardTitleArtist(card, coverEl);
        const title = (!rawTitle || isNoiseCardToken(rawTitle)) ? `Track ${items.length + 1}` : rawTitle;

        const navLink = _spFindNavLink(card);
        const hrefRaw = navLink && typeof navLink.getAttribute === "function" ? (navLink.getAttribute('href') || "").split('?')[0].split('#')[0] : "";
        if (hrefRaw && !isRow && seenHrefs.has(hrefRaw)) return;

        const id = makeStableItemId(normUrl, title);
        if (seenIds.has(id)) return;
        const taKey = `${title.toLowerCase().replace(/\s+/g, ' ')}|${artist.toLowerCase().replace(/\s+/g, ' ')}`;
        if (!title.startsWith('Track ') && seenTitleArtist.has(taKey)) return;

        seenNodes.add(card);
        seenIds.add(id);
        if (hrefRaw && !isRow) seenHrefs.add(hrefRaw);
        if (!title.startsWith('Track ')) seenTitleArtist.add(taKey);

        const idx = items.length;
        gridElements.push({ id, cardEl: card, imgEl: coverEl || card, el: card, img: coverEl || card, normUrl, title, artist, isRow });
        items.push({ index: idx, id, title, artist, cover });
    };

    const rawCards = Array.from(scope.querySelectorAll(CARD_SEL));
    for (const card of rawCards) {
        if (items.length >= MAX_GRID_ITEMS) break;
        if (seenNodes.has(card)) continue;
        if (typeof card.closest === "function" && card.closest(EXCLUDE_SEL)) continue;
        if (!_isElementVisible(card)) continue;

        const coverEl = _queryFirst(card, ['img[data-testid="card-image"]', 'img[data-testid="cover-art-image"]', 'img']);
        const rawCover = extractArtworkUrl(coverEl || card);
        pushSpItem(card, coverEl, rawCover);
    }

    // Smart Image Fallback: anti-0-items bila Spotify merender card modern tanpa atribut lama
    if (items.length < 3) {
        const imgs = Array.from(scope.querySelectorAll('img'));
        for (const img of imgs) {
            if (items.length >= MAX_GRID_ITEMS) break;
            if (typeof img.closest === "function" && img.closest(EXCLUDE_SEL)) continue;
            if (!_isElementVisible(img)) continue;
            const rawCover = _getImgUrl(img);
            if (!/^https?:\/\/.*(?:scdn\.co|spotifycdn\.com)/i.test(rawCover)) continue;
            if (!_isReasonableImageSize(img)) continue;
            if (typeof img.closest === "function" && img.closest('[data-testid="entity-image"], [data-testid="playlist-image"]')) continue;

            const card = _climbToCardContainer(
                img,
                '[data-encore-id="card"], [data-testid="card"], [data-testid="tracklist-row"], [role="row"], [role="listitem"], [role="button"], a, li',
                scope
            );
            if (!card || seenNodes.has(card)) continue;
            pushSpItem(card, img, rawCover);
        }
    }

    return items;
}

function _spFindCardPlayButton(cardEl, isTrackRow) {
    if (!cardEl || typeof cardEl.querySelectorAll !== "function") return null;
    const sels = [
        '[data-testid="play-button"]',
        'button[aria-label*="Play" i]',
        'button[aria-label*="Putar" i]',
        '[data-encore-id="buttonPrimary"]',
        'button[data-testid*="play" i]'
    ];
    if (isTrackRow) sels.push('button');
    for (const sel of sels) {
        const cands = Array.from(cardEl.querySelectorAll(sel))
            .filter(btn => btn !== cardEl && !btn.disabled && btn.offsetParent !== null && !_isNonPlayButton(btn));
        if (cands.length > 0) return { el: cands[0], selector: sel };
    }
    return null;
}

function _spHandlePlayGridItem(data) {
    const beforeUrl = typeof location !== "undefined" ? location.href : "";
    const beforeNp = getNowPlaying();
    const beforeTrack = (beforeNp && beforeNp.title ? beforeNp.title : "").trim().toLowerCase();
    const beforePlaying = getIsPlaying();

    const entry = findConnectedCardEntry(data);
    if (!entry) return _emitPlayNotFound(data, beforeTrack);

    const cardEl = entry.cardEl;
    const isTrackRow = Boolean(entry.isRow || _spIsTrackRow(cardEl));
    _dispatchHover(cardEl, entry.imgEl);

    const immediateHit = _spFindCardPlayButton(cardEl, isTrackRow);
    let method = immediateHit ? "spotify_play_button" : "spotify_hover_wait";
    let clickedSelector = immediateHit ? immediateHit.selector : null;

    if (immediateHit) {
        _clickElementClean(immediateHit.el);
        console.log("[SoundCloud AR] SPOTIFY play_grid_item:", {
            title: entry.title, method, clickedSelector, isTrackRow
        });
    } else {
        setTimeout(() => {
            const lateHit = _spFindCardPlayButton(cardEl, isTrackRow);
            if (lateHit) {
                method = "spotify_play_button_hover";
                clickedSelector = lateHit.selector;
                _clickElementClean(lateHit.el);
            } else if (isTrackRow) {
                method = "spotify_row_dblclick";
                clickedSelector = "tracklist_row";
                _dblClickElementClean(cardEl);
            } else {
                const navLink = _spFindNavLink(cardEl) || _queryFirst(cardEl, ['[data-encore-id="cardTitle"]', '[data-testid="card-title"]']) || cardEl;
                method = "spotify_card_nav_click";
                clickedSelector = navLink === cardEl ? "card_el" : "nav_link";
                _clickElementClean(navLink);

                // Jika membuka halaman album/playlist dari kartu link, klik Play utama setelah 700ms
                setTimeout(() => {
                    const curNp = getNowPlaying();
                    const curTrack = (curNp && curNp.title ? curNp.title : "").trim().toLowerCase();
                    const curPlaying = getIsPlaying();
                    const curUrl = typeof location !== "undefined" ? location.href : "";
                    if ((curTrack && curTrack !== beforeTrack) || (!beforePlaying && curPlaying)) return;
                    if (!curUrl || curUrl !== beforeUrl || navLink !== cardEl) {
                        const actionPlay = _queryFirst(document, [
                            '[data-testid="action-bar-row"] [data-testid="play-button"]',
                            '[data-testid="action-bar-row"] button[aria-label*="Play" i]',
                            '[data-testid="action-bar-row"] button[aria-label*="Putar" i]'
                        ]);
                        if (actionPlay && !actionPlay.disabled && actionPlay.offsetParent !== null) {
                            _clickElementClean(actionPlay);
                            scheduleNowPlayingResync();
                        }
                    }
                }, 700);
            }
            console.log("[SoundCloud AR] SPOTIFY play_grid_item:", {
                title: entry.title, method, clickedSelector, isTrackRow
            });
            scheduleNowPlayingResync();
        }, 50);
    }

    _emitPlayResult(true, method, entry);
    scheduleNowPlayingResync();
    return { ok: true, method, title: entry.title };
}

// =========================================================================
// ADAPTER: OCTAVE STREAMING (octavestreaming.com)
// =========================================================================
function _octIsVisibleAllowFixed(el, minOpacity = 0.05) {
    if (!el) return false;
    const st = (typeof window !== "undefined" && typeof window.getComputedStyle === "function")
        ? window.getComputedStyle(el)
        : null;
    if (st) {
        if (st.display === "none" || st.visibility === "hidden") return false;
        if (st.opacity !== undefined && parseFloat(st.opacity) < minOpacity) return false;
    }
    const isFixed = st && st.position === "fixed";
    if (!isFixed && el.offsetParent === null) return false;
    if (typeof el.getBoundingClientRect === "function") {
        const rect = el.getBoundingClientRect();
        if (rect && (rect.width <= 0 || rect.height <= 0)) return false;
    }
    return true;
}

function _octIsBtnVisible(el) {
    if (!_octIsVisibleAllowFixed(el, 0.05)) return false;
    const st = (typeof window !== "undefined" && typeof window.getComputedStyle === "function")
        ? window.getComputedStyle(el)
        : null;
    if (st && st.pointerEvents === "none") return false;
    return true;
}

function _octFindActiveAudio() {
    if (typeof document === "undefined" || typeof document.querySelectorAll !== "function") return null;
    const audios = document.querySelectorAll("audio");
    let firstAudio = null;
    for (const a of audios) {
        if (!firstAudio) firstAudio = a;
        if (a && (a.currentSrc || a.src || (Number.isFinite(a.duration) && a.duration > 0) || !a.paused)) {
            return a;
        }
    }
    return firstAudio;
}

function _octFallbackPlayPause() {
    const audio = _octFindActiveAudio();
    if (!audio) return false;
    try {
        if (audio.paused) {
            if (typeof audio.play === "function") audio.play();
        } else if (typeof audio.pause === "function") {
            audio.pause();
        }
        return true;
    } catch (_) {
        return false;
    }
}

function _octHasVisibleButton(selectors) {
    if (typeof document === "undefined" || typeof document.querySelectorAll !== "function") return false;
    for (const sel of selectors) {
        for (const btn of document.querySelectorAll(sel)) {
            if (_octIsBtnVisible(btn)) return true;
        }
    }
    return false;
}

function _octGetIsPlaying() {
    if (_octHasVisibleButton([
        '.glass-bar button[aria-label="Pause"]',
        'button[aria-label="Pause"]',
        '.glass-bar button[aria-label*="Pause" i]',
        'button[aria-label*="Pause" i]'
    ])) {
        return true;
    }
    const audio = _octFindActiveAudio();
    if (audio && audio.paused === false) return true;

    if (_octHasVisibleButton([
        '.glass-bar button[aria-label="Play"]',
        'button[aria-label="Play"]',
        '.glass-bar button[aria-label*="Play" i]',
        'button[aria-label*="Play" i]'
    ])) {
        return false;
    }
    if (audio && typeof audio.paused === "boolean") return !audio.paused;

    const mediaSession = typeof navigator !== "undefined" ? navigator.mediaSession : null;
    if (mediaSession && mediaSession.playbackState === "playing") return true;
    return false;
}

function _octFindPlayerHost() {
    if (typeof document === "undefined") return null;
    if (typeof document.querySelectorAll === "function") {
        for (const el of document.querySelectorAll('[data-np-zoom-host="true"]')) {
            if (_octIsVisibleAllowFixed(el, 0.5)) return el;
        }
        for (const el of document.querySelectorAll('.glass-bar')) {
            if (_octIsVisibleAllowFixed(el, 0.5)) return el;
        }
        for (const btn of document.querySelectorAll('button[aria-label*="Play" i], button[aria-label*="Pause" i]')) {
            if (!_octIsBtnVisible(btn)) continue;
            const ancestor = typeof btn.closest === "function"
                ? btn.closest('.glass-bar, footer, [role="contentinfo"], [class*="player" i], [class*="bar" i]')
                : null;
            if (ancestor) return ancestor;
            if (btn.parentElement) return btn.parentElement;
        }
    }
    return typeof document.querySelector === "function"
        ? _queryFirst(document, ['[data-np-zoom-host="true"]', '.glass-bar'])
        : null;
}

const _OCT_TIME_ONLY_RE = /^[-−]?\d{1,2}:\d{2}(?::\d{2})?(?:\s*(?:\/|\||-|·|\s)\s*[-−]?\d{1,2}:\d{2}(?::\d{2})?)*$/;

function _octCollectCleanLines(root) {
    const out = [];
    const seen = new Set();
    const pushLine = (raw) => {
        for (const part of String(raw || "").split(/\r?\n/)) {
            const txt = part.replace(/\s+/g, " ").trim();
            if (!txt || isNoiseCardToken(txt) || _OCT_TIME_ONLY_RE.test(txt)) continue;
            const low = txt.toLowerCase();
            if (seen.has(low)) continue;
            seen.add(low);
            out.push(txt);
        }
    };
    if (!root) return out;

    const titleEl = _queryFirst(root, [
        '[data-testid*="title" i]',
        '[class*="track-title" i]',
        '[class*="song-title" i]',
        '[class*="title" i] a',
        '[class*="title" i]',
        'h1', 'h2', 'h3', 'strong'
    ]);
    const artistEl = _queryFirst(root, [
        '[data-testid*="artist" i]',
        '[class*="artist" i] a',
        '[class*="artist" i]',
        '[class*="author" i]',
        '[class*="subtitle" i]',
        'a[href*="/artist"]'
    ]);
    if (titleEl) pushLine(_readText(titleEl));
    if (artistEl) pushLine(_readText(artistEl));

    if (out.length < 2 && typeof root.querySelectorAll === "function") {
        for (const el of root.querySelectorAll('a, p, span, div, h1, h2, h3, strong')) {
            if (!el || el.tagName === "BUTTON") continue;
            if (typeof el.closest === "function" && el.closest('button, [role="button"]')) continue;
            if (el.children && el.children.length > 0) continue;
            pushLine(_readText(el));
            if (out.length >= 3) break;
        }
    }
    if (out.length === 0) pushLine(_readText(root));
    return out;
}

function _octParseDocTitle() {
    if (typeof document === "undefined" || !document.title) return { title: "", artist: "" };
    const cleanDoc = String(document.title)
        .replace(/\s*[-|·—–]\s*Octave(?:\s+Streaming)?\s*$/i, "")
        .trim();
    if (!cleanDoc) return { title: "", artist: "" };
    for (const sep of [' · ', ' — ', ' – ', ' - ']) {
        const idx = cleanDoc.indexOf(sep);
        if (idx > 0 && idx < cleanDoc.length - sep.length) {
            const left = cleanDoc.slice(0, idx).trim();
            const right = cleanDoc.slice(idx + sep.length).trim();
            return {
                title: !isInvalidTrackText(left) ? left : "",
                artist: !isInvalidTrackText(right) ? right : ""
            };
        }
    }
    return { title: !isInvalidTrackText(cleanDoc) ? cleanDoc : "", artist: "" };
}

function _octGetNowPlayingMeta() {
    const host = _octFindPlayerHost();
    const glassBar = typeof document !== "undefined" && typeof document.querySelector === "function"
        ? document.querySelector('.glass-bar')
        : null;

    let cover = "";
    for (const container of [host, glassBar]) {
        if (!container) continue;
        cover = extractArtworkUrl(container);
        if (cover) break;
    }

    let title = "";
    let artist = "";
    for (const container of [host, glassBar]) {
        if (!container) continue;
        const lines = _octCollectCleanLines(container);
        if (!title && lines[0]) title = lines[0];
        if (!artist && lines[1]) artist = lines[1];
        if (title && artist) break;
    }

    const ms = _readMediaSessionFallback(null);
    if (!title && ms.title) title = ms.title;
    if (!artist && ms.artist) artist = ms.artist;
    if (!cover && ms.cover) cover = ms.cover;

    if (!title || !artist) {
        const docMeta = _octParseDocTitle();
        if (!title && docMeta.title) title = docMeta.title;
        if (!artist && docMeta.artist) artist = docMeta.artist;
    }

    return { title, artist, cover };
}

function _octGetPlaybackProgress() {
    const audio = _octFindActiveAudio();
    if (audio && Number.isFinite(audio.duration) && audio.duration > 0) {
        return _buildProgressResult(Number(audio.currentTime) || 0, Number(audio.duration));
    }

    const host = _octFindPlayerHost() || (typeof document !== "undefined" ? document : null);
    let curSec = NaN;
    let durSec = NaN;
    if (host) {
        const txt = _readText(host);
        const timeMatches = txt.match(/\b\d{1,2}:\d{2}(?::\d{2})?\b/g) || [];
        if (timeMatches.length >= 1) curSec = parseTimeString(timeMatches[0]);
        if (timeMatches.length >= 2) durSec = parseTimeString(timeMatches[timeMatches.length - 1]);

        const slider = typeof host.querySelector === "function"
            ? _queryFirst(host, ['[role="slider"]', 'input[type="range"]'])
            : null;
        if (slider) {
            const rawVal = Number(typeof slider.getAttribute === "function"
                ? (slider.getAttribute('aria-valuenow') ?? slider.value)
                : slider.value);
            const rawMax = Number(typeof slider.getAttribute === "function"
                ? (slider.getAttribute('aria-valuemax') ?? slider.max)
                : slider.max);
            if (Number.isFinite(rawVal) && Number.isFinite(rawMax) && rawMax > 0) {
                if (rawMax > 1 && rawMax !== 100 && (!Number.isFinite(durSec) || durSec <= 0)) {
                    return _buildProgressResult(rawVal, rawMax);
                }
                if (Number.isFinite(durSec) && durSec > 0) {
                    const useCur = Number.isFinite(curSec) ? curSec : (rawVal / rawMax) * durSec;
                    return _buildProgressResult(useCur, durSec);
                }
                const pct = Math.max(0, Math.min(1, rawVal / rawMax));
                return {
                    progress: Number(pct.toFixed(4)),
                    currentStr: formatTime(Number.isFinite(curSec) ? curSec : 0),
                    durationStr: "--:--",
                    currentSec: Number.isFinite(curSec) ? Number(curSec.toFixed(3)) : 0,
                    durationSec: 0
                };
            }
        }
    }

    if (Number.isFinite(curSec) && Number.isFinite(durSec) && durSec > 0) {
        return _buildProgressResult(curSec, durSec);
    }
    return _buildProgressResult(0, 0);
}

function _octIsImgAtLeast50(img) {
    if (!img) return false;
    if (typeof img.getBoundingClientRect === "function") {
        const rect = img.getBoundingClientRect();
        if (rect && (rect.width > 0 || rect.height > 0)) {
            return rect.width >= 50 && rect.height >= 50;
        }
    }
    const iw = Math.max(Number(img.width) || 0, Number(img.naturalWidth) || 0);
    const ih = Math.max(Number(img.height) || 0, Number(img.naturalHeight) || 0);
    if (iw > 0 || ih > 0) return iw >= 50 && ih >= 50;
    return img.complete === false && Boolean(_getImgUrl(img));
}

function _octScanGridItems() {
    if (typeof document === "undefined") return [];
    const root = _queryFirst(document, ['main', '[role="main"]', '#root', '#app']) || document.body;
    if (!root || typeof root.querySelectorAll !== "function") return [];

    const items = [];
    const newGridElements = [];
    const seenBaseUrls = new Set();
    const seenNormUrls = new Set();
    const seenTitleArtist = new Set();

    for (const img of root.querySelectorAll('img')) {
        if (items.length >= MAX_GRID_ITEMS) break;
        if (typeof img.closest === "function" && img.closest('.glass-bar, [data-np-zoom-host="true"], aside, nav, header, footer, [aria-hidden="true"]')) {
            continue;
        }
        if (!_isElementVisible(img) || !_octIsImgAtLeast50(img)) continue;

        const cover = _getImgUrl(img);
        if (!cover) continue;

        const baseUrl = cover.split('#')[0].split('?')[0].toLowerCase();
        const normUrl = normalizeCoverUrl(cover) || baseUrl;
        if (seenBaseUrls.has(baseUrl) || seenNormUrls.has(normUrl)) continue;

        const cardEl = _climbToCardContainer(
            img,
            'a[href], button, [role="button"], [role="listitem"], [role="row"], article, li, [class*="card" i], [class*="tile" i], [class*="item" i], [class*="album" i], [class*="track" i]',
            root
        );
        if (!cardEl || cardEl === root || cardEl === document.body) continue;
        if (typeof cardEl.closest === "function" && cardEl.closest('.glass-bar, [data-np-zoom-host="true"], aside, nav, header, footer, [aria-hidden="true"]')) {
            continue;
        }
        if (!_isElementVisible(cardEl)) continue;

        const lines = _octCollectCleanLines(cardEl);
        let title = lines[0] || "";
        let artist = lines[1] || "";
        if (!title) {
            const alt = String(img.alt || (typeof img.getAttribute === "function" ? img.getAttribute('alt') : "") || "").trim();
            if (!isNoiseCardToken(alt)) title = alt;
        }
        if (!title) {
            const lbl = _readCardLabel(cardEl);
            if (!isNoiseCardToken(lbl)) title = lbl;
        }
        if (isInvalidTrackText(title)) continue;

        const taKey = `${title.toLowerCase()}::${artist.toLowerCase()}`;
        if (seenTitleArtist.has(taKey)) continue;

        seenBaseUrls.add(baseUrl);
        seenNormUrls.add(normUrl);
        seenTitleArtist.add(taKey);

        const index = items.length;
        const id = makeStableItemId(normUrl, title);
        items.push({ index, id, title, artist, cover });
        newGridElements.push({ index, id, title, artist, normUrl, cardEl, imgEl: img });
    }

    gridElements = newGridElements;
    return items;
}

function _octFindPageMainPlayButton() {
    if (typeof document === "undefined" || typeof document.querySelectorAll !== "function") return null;
    for (const sel of [
        'button[aria-label="Play All" i]',
        'main [class*="hero" i] button[aria-label*="Play" i]',
        'main [class*="action" i] button[aria-label*="Play" i]',
        'button[aria-label="Play"]',
        'main button[aria-label*="Play" i]',
        'main button[aria-label*="Putar" i]'
    ]) {
        for (const btn of document.querySelectorAll(sel)) {
            if (typeof btn.closest === "function" && btn.closest('.glass-bar, [data-np-zoom-host="true"], nav, header, footer')) continue;
            if (!btn.disabled && _octIsBtnVisible(btn) && !_isNonPlayButton(btn)) return btn;
        }
    }
    return null;
}

function _octHandlePlayGridItem(data) {
    const beforeNp = getNowPlaying("OCTAVE");
    const beforeTrack = (beforeNp && beforeNp.title ? beforeNp.title : "").trim().toLowerCase();
    const beforePlaying = _octGetIsPlaying();
    const beforeUrl = typeof location !== "undefined" ? location.href : "";

    const entry = findConnectedCardEntry(data);
    if (!entry || !entry.cardEl) {
        return _emitPlayNotFound(data, beforeTrack);
    }

    const cardEl = entry.cardEl;
    _dispatchHover(cardEl, entry.imgEl);

    let method = "octave_card_hover_pending";
    setTimeout(() => {
        let clickedSelector = null;
        let playBtn = null;
        if (typeof cardEl.querySelectorAll === "function") {
            for (const sel of [
                'button[aria-label*="Play" i]',
                'button[aria-label*="Putar" i]',
                '[role="button"][aria-label*="Play" i]',
                'button[title*="Play" i]'
            ]) {
                for (const cand of cardEl.querySelectorAll(sel)) {
                    if (!cand.disabled && !_isNonPlayButton(cand)) {
                        playBtn = cand;
                        clickedSelector = sel;
                        break;
                    }
                }
                if (playBtn) break;
            }
        }

        if (playBtn) {
            method = "octave_card_play_btn";
            _clickElementClean(playBtn);
        } else {
            const navTarget = (typeof cardEl.querySelector === "function" ? cardEl.querySelector('a[href]') : null) || cardEl;
            method = "octave_card_click";
            clickedSelector = navTarget === cardEl ? "card_el" : "a[href]";
            _clickElementClean(navTarget);

            setTimeout(() => {
                const curNp = getNowPlaying("OCTAVE");
                const curTrack = (curNp && curNp.title ? curNp.title : "").trim().toLowerCase();
                const curPlaying = _octGetIsPlaying();
                const curUrl = typeof location !== "undefined" ? location.href : "";
                if ((curTrack && curTrack !== beforeTrack) || (!beforePlaying && curPlaying)) return;
                if (!curUrl || curUrl !== beforeUrl || navTarget !== cardEl) {
                    const pagePlay = _octFindPageMainPlayButton();
                    if (pagePlay) {
                        _clickElementClean(pagePlay);
                        scheduleNowPlayingResync();
                    }
                }
            }, 650);
        }

        console.log("[AR Music] OCTAVE play_grid_item:", {
            title: entry.title, method, clickedSelector, beforeTrack
        });
        scheduleNowPlayingResync();
    }, 40);

    _emitPlayResult(true, method, entry);
    scheduleNowPlayingResync();
    return { ok: true, method, title: entry.title };
}

function _getLiveDomLyric(platformOverride) {
    try {
        const plat = platformOverride || detectPlatform();
        let el = null;
        if (plat === "SPOTIFY") {
            el = _queryFirst(document, [
                '[data-testid="lyrics-line"][aria-current="true"]',
                '[data-testid="lyrics-line"][data-active="true"]',
                '[data-testid="lyrics-line"][class*="active" i]',
                '[data-testid="fullscreen-lyric"][class*="active" i]'
            ]);
            if (!el && typeof document.querySelectorAll === "function") {
                const lines = document.querySelectorAll('[data-testid="lyrics-line"]');
                for (const node of lines) {
                    const cls = typeof node.className === "string" ? node.className : "";
                    if (/active|current/i.test(cls) || node.getAttribute("aria-current") === "true" || node.getAttribute("data-active") === "true") {
                        el = node;
                        break;
                    }
                }
            }
        } else if (plat === "YOUTUBE MUSIC") {
            el = _queryFirst(document, [
                'ytmusic-synced-lyrics-line-renderer[active]',
                'ytmusic-synced-lyrics-line-renderer[aria-current="true"]',
                '[class*="lyrics" i] [aria-current="true"]',
                '.lyrics-line[active], yt-formatted-string.active-lyric'
            ]);
        } else if (plat === "OCTAVE") {
            el = _queryFirst(document, [
                '[class*="lyric" i][class*="active" i]',
                '[data-active-lyric="true"]'
            ]);
        }
        if (!el) return "";
        const txt = String(el.textContent || "").replace(/\s+/g, " ").trim();
        return txt.slice(0, 160);
    } catch (_) {
        return "";
    }
}

// =========================================================================
// UNIFIED PLATFORM ROUTER & WEBSOCKET BRIDGE
// =========================================================================
const ADAPTERS = {
    "SOUNDCLOUD": {
        name: "SOUNDCLOUD",
        playPauseSelectors: ['.playControls .playControls__play', '.playControls__play', 'button.playControl'],
        nextSelectors: ['.playControls .skipControl__next', '.skipControl__next', '.playControls__next'],
        prevSelectors: ['.playControls .skipControl__previous', '.skipControl__previous', '.playControls__prev'],
        getIsPlaying: _scGetIsPlaying,
        getPlaybackProgress: _scGetPlaybackProgress,
        getNowPlayingMeta: _scGetNowPlayingMeta,
        scanGridItems: _scScanGridItems,
        handlePlayGridItem: _scHandlePlayGridItem
    },
    "YOUTUBE MUSIC": {
        name: "YOUTUBE MUSIC",
        playPauseSelectors: ['#play-pause-button', 'ytmusic-player-bar #play-pause-button'],
        nextSelectors: ['.next-button', 'ytmusic-player-bar .next-button'],
        prevSelectors: ['.previous-button', 'ytmusic-player-bar .previous-button'],
        getIsPlaying: _ytmGetIsPlaying,
        getPlaybackProgress: _ytmGetPlaybackProgress,
        getNowPlayingMeta: _ytmGetNowPlayingMeta,
        scanGridItems: _ytmScanGridItems,
        handlePlayGridItem: _ytmHandlePlayGridItem
    },
    "SPOTIFY": {
        name: "SPOTIFY",
        playPauseSelectors: ['[data-testid="control-button-playpause"]'],
        nextSelectors: ['[data-testid="control-button-skip-forward"]'],
        prevSelectors: ['[data-testid="control-button-skip-back"]'],
        getIsPlaying: _spGetIsPlaying,
        getPlaybackProgress: _spGetPlaybackProgress,
        getNowPlayingMeta: _spGetNowPlayingMeta,
        scanGridItems: _spScanGridItems,
        handlePlayGridItem: _spHandlePlayGridItem
    },
    "OCTAVE": {
        name: "OCTAVE",
        playPauseSelectors: [
            '.glass-bar button[aria-label="Play"]',
            '.glass-bar button[aria-label="Pause"]',
            'button[aria-label="Play"]',
            'button[aria-label="Pause"]',
            'button[aria-label*="Play" i]',
            'button[aria-label*="Pause" i]'
        ],
        nextSelectors: [
            '.glass-bar button[aria-label="Next"]',
            'button[aria-label="Next"]',
            'button[aria-label*="Next" i]',
            'button[aria-label*="Skip" i]'
        ],
        prevSelectors: [
            '.glass-bar button[aria-label="Previous"]',
            'button[aria-label="Previous"]',
            'button[aria-label*="Prev" i]',
            'button[aria-label*="Back" i]'
        ],
        fallbackPlayPause: _octFallbackPlayPause,
        getIsPlaying: _octGetIsPlaying,
        getPlaybackProgress: _octGetPlaybackProgress,
        getNowPlayingMeta: _octGetNowPlayingMeta,
        scanGridItems: _octScanGridItems,
        handlePlayGridItem: _octHandlePlayGridItem
    }
};

function getActiveAdapter(platformOverride) {
    const name = platformOverride || detectPlatform();
    return ADAPTERS[name] || ADAPTERS["SOUNDCLOUD"];
}

function getIsPlaying(platformOverride) {
    return getActiveAdapter(platformOverride).getIsPlaying();
}

const isSoundCloudPlaying = () => _scGetIsPlaying();

function getPlaybackProgress(platformOverride) {
    return getActiveAdapter(platformOverride).getPlaybackProgress();
}

function getNowPlaying(platformOverride) {
    const adapter = getActiveAdapter(platformOverride);
    const { title, artist, cover } = adapter.getNowPlayingMeta();
    if (!title || isInvalidTrackText(title)) return null;

    const isPlaying = adapter.getIsPlaying();
    const { progress, currentStr, durationStr, currentSec, durationSec } = adapter.getPlaybackProgress();
    const live_lyric = _getLiveDomLyric(adapter.name);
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
        live_lyric,
        timestampMs: Date.now(),
        platform: adapter.name
    };
}

function scanGridItems(platformOverride) {
    return getActiveAdapter(platformOverride).scanGridItems();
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

function _emitPlayNotFound(data, beforeTrack) {
    console.log(`[${detectPlatform()} AR] play_grid_item:`, {
        ok: false,
        cardClass: "",
        title: data && data.title ? data.title : "",
        playButtonFound: false,
        clickedSelector: null,
        beforeTrack,
        changed: false
    });
    if (ws && typeof WebSocket !== "undefined" && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({
            type: "play_result",
            ok: false,
            method: "not_found",
            title: data && data.title ? data.title : "",
            id: data && data.id ? data.id : ""
        }));
    }
    return { ok: false, method: "not_found", title: data && data.title ? data.title : "" };
}

function _emitPlayResult(ok, method, entry) {
    if (ws && typeof WebSocket !== "undefined" && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({
            type: "play_result",
            ok: Boolean(ok),
            method,
            title: entry.title,
            id: entry.id
        }));
    }
}

function scheduleNowPlayingResync() {
    for (const delay of [250, 700, 1300]) {
        setTimeout(() => {
            lastState = "";
            sendNowPlaying(true);
        }, delay);
    }
}

function handlePlayGridItem(data, platformOverride) {
    return getActiveAdapter(platformOverride).handlePlayGridItem(data);
}

function sendGridItems(force = false) {
    if (!ws || typeof WebSocket === "undefined" || ws.readyState !== WebSocket.OPEN) return 0;
    const plat = detectPlatform();
    const items = scanGridItems(plat);
    if (items.length === 0) {
        lastGridSignature = "";
        if (lastGridCount !== 0) {
            lastGridCount = 0;
            console.log(`[AR Music] ${plat} grid_items synced: 0 items`);
        }
        return 0;
    }

    const signature = items.map(it => it.id).join(';;');
    if (force || signature !== lastGridSignature) {
        lastGridSignature = signature;
        if (force || items.length !== lastGridCount) {
            lastGridCount = items.length;
            console.log(`[AR Music] ${plat} grid_items synced: ${items.length} items`);
        }
        ws.send(JSON.stringify({ type: "grid_items", items }));
    }
    return items.length;
}

function sendNowPlaying(force = false) {
    if (!ws || typeof WebSocket === "undefined" || ws.readyState !== WebSocket.OPEN) return;
    const data = getNowPlaying();
    if (!data) return;

    const stateKey = [
        data.platform,
        data.title,
        data.artist,
        data.cover,
        data.isPlaying ? "1" : "0",
        data.currentStr,
        data.durationStr,
        Math.round(data.progress * 1000),
        data.live_lyric || ""
    ].join('|');
    if (force || stateKey !== lastState) {
        lastState = stateKey;
        ws.send(JSON.stringify(data));
    }
}

function connect() {
    ws = new WebSocket("ws://localhost:8765");

    ws.onopen = () => {
        const plat = detectPlatform();
        lastState = "";
        lastGridSignature = "";
        lastGridCount = -1;
        console.log(`[${plat} Bridge] Terhubung ke Python!`);
        ws.send(JSON.stringify({ type: "status", message: `${plat} Connected`, platform: plat }));
        setTimeout(() => {
            sendNowPlaying(true);
            sendGridItems(true);
        }, 400);
    };

    ws.onmessage = (event) => {
        const data = JSON.parse(event.data);
        const adapter = getActiveAdapter();

        if (data.action === "play_pause") {
            const clicked = clickVisibleButton(adapter.playPauseSelectors);
            if (!clicked && typeof adapter.fallbackPlayPause === "function") {
                adapter.fallbackPlayPause();
            }
            for (const delay of [100, 350]) {
                setTimeout(() => {
                    lastState = "";
                    sendNowPlaying(true);
                }, delay);
            }
            return;
        } else if (data.action === "next") {
            clickVisibleButton(adapter.nextSelectors);
        } else if (data.action === "prev") {
            clickVisibleButton(adapter.prevSelectors);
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

if (typeof window !== "undefined" && typeof WebSocket !== "undefined" && !globalThis.__AR_BRIDGE_NO_AUTOSTART__) {
    connect();
    setInterval(() => sendNowPlaying(false), 300);
    setInterval(() => {
        if (!ws || ws.readyState !== WebSocket.OPEN) return;
        if (typeof location !== "undefined" && location.href !== lastUrl) {
            lastUrl = location.href;
            lastGridSignature = "";
            lastGridCount = -1;
            setTimeout(() => {
                sendNowPlaying(true);
                sendGridItems(true);
            }, 400);
        } else if (!lastGridSignature || lastGridCount <= 0) {
            sendGridItems(false);
        }
    }, 1500);
}

if (typeof module !== "undefined" && module.exports) {
    module.exports = {
        detectPlatform,
        getActiveAdapter,
        getIsPlaying,
        isSoundCloudPlaying,
        getPlaybackProgress,
        getNowPlaying,
        scanGridItems,
        handlePlayGridItem,
        upgradeSoundCloudArt,
        upgradeYouTubeMusicArt,
        extractArtworkUrl,
        normalizeCoverUrl,
        clickVisibleButton,
        _getLiveDomLyric,
        ADAPTERS,
    };
}
