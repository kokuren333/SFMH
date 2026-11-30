/**
 * Read-aloud (Web Speech API speechSynthesis) — a portable, dependency-free ES module.
 *
 * Self-contained on purpose: no imports, no knowledge of the host site. Another site can copy the built
 * `tts.js` together with `tts.css` and use it in one of two ways:
 *
 *   1. Data attributes (auto-mount). An empty host element marks where the controls go:
 *        <div class="tts-host" data-tts-root=".article-body" data-tts-blocks="h2,h3,p"
 *             data-tts-exclude=".meta, .badge"></div>
 *        <script type="module" src="tts.js"></script>
 *   2. Script: import { mount } from './tts.js';
 *        mount({ root: '.article-body', blocks: 'h2,h3,p', exclude: '.meta', controls: '#tts-host' });
 *
 * Section labels (e.g. an epistemic category such as 「ハーネスの解釈」): an element inside a read root that carries
 * `data-tts-say="…"` (or matches the `announce` option / `data-tts-announce` selector) is not read in place. Its label
 * (the attribute value; otherwise its own text cut down by `labelUtterance`) is spoken as one short utterance of its
 * own just before the first sentence of its parent element (the section it labels), even when the label element sits
 * at the end of that section. A label itself is never highlighted: while it is spoken, the sentence it introduces is.
 * Elements that the page hides are skipped with the section they label.
 *
 * Without JavaScript the host stays empty (nothing is shown). The module only ever touches the host element
 * (controls) and, while reading, wraps the current sentence in <span class="tts-current"> elements inside the
 * read roots; the spans are removed again (and text nodes re-joined) on pause end / stop / finish.
 *
 * Splitting (`splitSentenceRanges`, `splitSentences`, `chunkText`, `speakable`), labels (`labelUtterance`), voice choice
 * (`pickVoice`), the watchdog time (`expectedMs`) and the highlight clock (`speakMs`, `missedMs`) are pure functions,
 * importable by node tests from this same file.
 *
 * Browser-quirk policy (see harness_contracts/TTS_STATE.md):
 *  - one sentence = one utterance, a rolling queue of at most `1 + lookahead` (<= 5) utterances refilled on `end`;
 *  - long sentences are cut into chunks of <= 60 characters (Chrome's network voices stop an utterance after about
 *    15 s without firing `end`);
 *  - a per-utterance watchdog (`expectedMs`) treats the utterance at the head of the queue as over when neither `end`
 *    nor `error` arrives in time: an utterance that started continues with the next one, one that never started is
 *    spoken once more and then skipped; three watchdog firings in a row without any engine event pause reading;
 *  - highlight: the sentence is highlighted at once on play, then moves on `start` (or, for engines that skip `start`,
 *    the previous `end`). Engines that speak without sending `start` / `end` at all (seen on iOS Safari) are driven by
 *    a highlight clock instead (`speakMs`, a realistic speaking time per utterance): when it runs out the utterance
 *    counts as over, the highlight moves on and the queue is refilled, so reading still reaches the end. After the first
 *    event the clock stays as a fallback (`missedMs`, re-armed by every `start` / `end`): when a started utterance gets
 *    neither its `end` nor the next `start`, the highlight moves one sentence on; when the watchdog gives up on an
 *    utterance, the clock takes the queue over again until the next event. The clock never moves while the tab is
 *    hidden, the engine is paused or its queue is stuck in `pending`, and the highlight never moves back inside a
 *    generation;
 *  - an `interrupted` / `canceled` error that we did not cause (something else cancelled speech) pauses at the current
 *    sentence, so one tap on 再開 continues there;
 *  - pause is implemented as cancel + remember the sentence, resume restarts that sentence (native pause/resume is
 *    unreliable on Android Chrome and some desktop engines);
 *  - every utterance carries a generation number; events of an older generation (after stop/pause/rate change)
 *    are ignored, so a cancel never triggers a refill;
 *  - the first speak() happens synchronously inside the click handler (iOS needs a user gesture);
 *  - utterances are kept referenced until they end (some engines lose `end` events of collected utterances).
 */
/** Opening bracket → its closing bracket. ASCII `"` is handled separately (it opens and closes). */
const PAIRS = {
    '「': '」', '『': '』', '（': '）', '(': ')', '［': '］', '[': ']', '｛': '｝', '{': '}',
    '〈': '〉', '《': '》', '【': '】', '〔': '〕', '“': '”', '«': '»', '｢': '｣',
};
const CLOSING = new Set([...Object.values(PAIRS), '"', '’', "'"]);
/** Sentence terminators. ASCII `.`, `!`, `?` and full-width `．` get extra checks in `isTerminator`. */
const TERMINATORS = new Set(['。', '｡', '！', '？', '‼', '⁇', '⁈', '⁉', '!', '?', '.', '．']);
/** Abbreviations whose period never ends a sentence (compared lower-case, without the final period). */
const ABBR_NEVER = new Set(['mr', 'mrs', 'ms', 'dr', 'prof', 'sr', 'jr', 'st', 'mt', 'vs', 'v', 'e.g', 'i.e', 'cf', 'fig', 'figs', 'no', 'nos', 'vol', 'vols', 'pp', 'p', 'ed', 'eds', 'approx', 'ca', 'ch', 'sec', 'jan', 'feb', 'mar', 'apr', 'jun', 'jul', 'aug', 'sep', 'sept', 'oct', 'nov', 'dec']);
/** Abbreviations that may also end a sentence: they do when followed by space + an upper-case letter or CJK text. */
const ABBR_MAYBE = new Set(['etc', 'inc', 'ltd', 'co', 'corp', 'al', 'a.m', 'p.m']);
/** After 「…。」 (or "….") these continuations keep the quote inside the running sentence (「行く。」と言った / "Go." and left). */
const CONTINUATION = /^[ \t]*(?:と|って|っ|など|という|との|も|や|を|に|が|は|の|で|より|から|[a-z,;:])/;
/** URLs and e-mail-like tokens: no sentence break inside. (Scheme written with escapes on purpose.) */
const URL_LIKE = /(?:\b[a-z][a-z0-9+.-]*:\/\/|\bwww\.)[^\s<>「」『』（）、。！？]*[^\s<>「」『』（）、。！？.,!?:;'"]|[\w.+-]+@[\w-]+(?:\.[\w-]+)+/gi;
const ASCII_ALNUM = /[A-Za-z0-9]/;
const HAS_WORD = /[\p{L}\p{N}]/u;
function protectedMask(text) {
    const mask = new Uint8Array(text.length);
    for (const m of text.matchAll(URL_LIKE))
        mask.fill(1, m.index, m.index + m[0].length);
    return mask;
}
/** Pairs brackets/quotes with a stack; unmatched openers and closers are ignored (they never swallow the rest). */
function matchBrackets(text) {
    const opens = new Set(), closes = new Set();
    const stack = [];
    for (let i = 0; i < text.length; i++) {
        const c = text[i];
        if (c === '"') {
            if (stack.length && stack[stack.length - 1].close === '"') {
                opens.add(stack.pop().at);
                closes.add(i);
            }
            else
                stack.push({ at: i, close: '"' });
            continue;
        }
        if (PAIRS[c]) {
            stack.push({ at: i, close: PAIRS[c] });
            continue;
        }
        if (CLOSING.has(c)) {
            for (let k = stack.length - 1; k >= 0; k--) {
                if (stack[k].close !== c)
                    continue;
                opens.add(stack[k].at);
                closes.add(i);
                stack.length = k;
                break;
            }
        }
    }
    return { opens, closes };
}
function isAsciiDotTerminator(text, i, sentenceStart, mask) {
    const prev = text[i - 1] ?? '', next = text[i + 1] ?? '';
    if (prev === '.' || next === '.')
        return false; // ellipsis "..."
    if (/\d/.test(prev) && /\d/.test(next))
        return false; // decimal 3.5, 1.5倍
    if (ASCII_ALNUM.test(next))
        return false; // e.g / U.S / example.com inside a token
    if (mask[i - 1])
        return true; // the period right after a URL / e-mail ends the sentence
    const token = /[A-Za-z0-9.]+$/.exec(text.slice(sentenceStart, i))?.[0].replace(/^\.+/, '') ?? '';
    if (!token)
        return true;
    if (/^\d+$/.test(token) && !text.slice(sentenceStart, i - token.length).trim())
        return false; // list number "1. "
    const low = token.toLowerCase();
    if (ABBR_NEVER.has(low))
        return false;
    if (/^[A-Z]$/.test(token))
        return false; // initial: J. K. Rowling
    const rest = text.slice(i + 1);
    if (ABBR_MAYBE.has(low))
        return /^\s+(?:[A-Z]|[^\x00-\x7F])/.test(rest) || rest.trim() === '';
    if (/^(?:[A-Za-z]\.)+[A-Za-z]$/.test(token))
        return rest.trim() === ''; // dotted acronym U.S. / U.K.
    return true;
}
function isTerminator(text, i, mask, sentenceStart) {
    const c = text[i];
    if (!TERMINATORS.has(c) || mask[i])
        return false;
    const next = text[i + 1] ?? '';
    if (c === '.')
        return isAsciiDotTerminator(text, i, sentenceStart, mask);
    if (c === '．')
        return !(/[\d０-９]/.test(text[i - 1] ?? '') && /[\d０-９]/.test(next));
    if (c === '!' || c === '?')
        return !ASCII_ALNUM.test(next); // "Yahoo!JAPAN" stays one token
    return true;
}
function trimRange(text, start, end) {
    while (start < end && /\s/.test(text[start]))
        start++;
    while (end > start && /\s/.test(text[end - 1]))
        end--;
    return { start, end };
}
/**
 * Sentence ranges (offsets into `text`, surrounding whitespace excluded).
 * Rules: ends at 。！？ (and ‼⁇⁈⁉, ASCII .!? with checks); a run of terminators (！？, ?!, 。。) stays together;
 * closing brackets right after the terminator stay with the sentence (。」); a terminator inside a matched
 * bracket/quote does not end the sentence unless the closing bracket follows it immediately and is not followed
 * by a continuation (「行く。」と言った); decimals, URLs, e-mail, ellipses, list numbers, initials and common
 * English abbreviations are protected. Pieces without any letter or digit (「」, ……, 。。。) are merged into the previous
 * sentence, or into the next one at the start of the text; a text without any letter or digit has no sentence.
 */
export function splitSentenceRanges(text) {
    const mask = protectedMask(text);
    const { opens, closes } = matchBrackets(text);
    const out = [];
    let lead = -1; // start of leading wordless pieces, merged into the first real sentence
    const push = (s, e) => {
        const r = trimRange(text, s, e);
        if (r.end <= r.start)
            return;
        if (!speakable(text.slice(r.start, r.end))) {
            if (out.length)
                out[out.length - 1].end = r.end;
            else if (lead < 0)
                lead = r.start;
            return;
        }
        if (lead >= 0) {
            r.start = lead;
            lead = -1;
        }
        out.push(r);
    };
    let depth = 0, start = 0;
    for (let i = 0; i < text.length; i++) {
        if (opens.has(i)) {
            depth++;
            continue;
        }
        if (closes.has(i)) {
            depth = Math.max(0, depth - 1);
            continue;
        }
        if (!isTerminator(text, i, mask, start))
            continue;
        let j = i + 1;
        while (j < text.length && TERMINATORS.has(text[j]) && !mask[j] && text[j] !== '.')
            j++;
        let d = depth;
        while (j < text.length && (closes.has(j) || (CLOSING.has(text[j]) && !opens.has(j)))) {
            if (closes.has(j))
                d--;
            j++;
        }
        if (d > 0) {
            depth = d;
            i = j - 1;
            continue;
        } // still inside a quote: 「…。…」
        if (d < depth && CONTINUATION.test(text.slice(j, j + 8))) {
            depth = 0;
            i = j - 1;
            continue;
        }
        depth = 0;
        push(start, j);
        start = j;
        i = j - 1;
    }
    push(start, text.length);
    return out;
}
/** Sentences as strings (whitespace collapsed). */
export function splitSentences(text) {
    return splitSentenceRanges(text).map(r => collapse(text.slice(r.start, r.end)));
}
export function collapse(s) {
    return s.replace(/\s+/g, ' ').trim();
}
/** True when the text has something to pronounce: a letter (kana, kanji, Latin …) or a digit. */
export function speakable(s) {
    return HAS_WORD.test(s);
}
const SOFT_BREAK = new Set(['、', '，', ',', '；', ';', '：', ':', '・', ' ', '　', '）', '」', '』']);
/**
 * Cuts one sentence into utterance-sized chunks of at most `max` characters. Chrome's network voices (Google 日本語)
 * stop a single utterance after about 15 s without an `end` event; Japanese is read at roughly 5–8 characters per
 * second at rate 1.0, so 60 characters take about 8–12 s (100 would take up to 20 s). Prefers to cut after 、，,;:
 * or a space in the later 60 % of the window; otherwise cuts hard (never inside a surrogate pair). A piece with
 * nothing to pronounce (……) is joined to its neighbour instead of becoming an utterance of its own.
 */
export function chunkText(sentence, max = 60) {
    const chars = Array.from(collapse(sentence));
    const raw = [];
    let from = 0;
    while (chars.length - from > max) {
        let cut = -1;
        for (let k = from + max; k > from + Math.floor(max * 0.4); k--)
            if (SOFT_BREAK.has(chars[k - 1])) {
                cut = k;
                break;
            }
        if (cut < 0)
            cut = from + max;
        raw.push(chars.slice(from, cut).join('').trim());
        from = cut;
    }
    raw.push(chars.slice(from).join('').trim());
    const out = [];
    let carry = '';
    for (const c of raw.filter(Boolean)) {
        if (speakable(c)) {
            out.push(carry + c);
            carry = '';
        }
        else if (out.length)
            out[out.length - 1] += c;
        else
            carry += c;
    }
    if (carry)
        out.push(carry); // nothing speakable at all: left to the caller (collect drops it)
    return out;
}
/**
 * Watchdog time for one utterance (ms): if neither `end` nor `error` arrives this long after it started (or after it
 * became the head of the queue), it is treated as over. `max(4 s, chars / (6 × r) × 2.5 + 3 s)` with r = min(rate, 1.5):
 *  - 6 characters per second at rate 1.0 is a typical Japanese reading speed; × 2.5 leaves room for slow voices and
 *    kanji-dense text (≈ 2.4 characters per second, slower than any voice seen in practice);
 *  - + 3 s covers the start latency of network voices and pauses at punctuation;
 *  - the rate is capped at 1.5 because some engines clamp high rates (2.0 may be spoken at about 1.5);
 *  - the 4 s floor keeps it above the 2.5 s first-start check.
 * Examples at rate 1.0: 10 characters 7.2 s, 60 characters (the chunk limit) 28 s; at 2.0, 60 characters 19.7 s;
 * at 0.75, 60 characters 36.3 s.
 */
export function expectedMs(text, rate = 1) {
    const r = Math.min(Number.isFinite(rate) && rate > 0 ? rate : 1, 1.5);
    return Math.round(Math.max(4000, Array.from(text).length / (6 * r) * 2500 + 3000));
}
/**
 * Highlight clock for one utterance (ms): a realistic (not generous) speaking time, used to move the highlight on only
 * while the engine sends neither `start` nor `end` (seen on iOS Safari). `chars / (7 × r) s + 0.3 s`, r = min(rate, 1.5):
 *  - 7 characters per second at rate 1.0 is a brisk Japanese voice (chunkText: roughly 5–8); with the gap below a
 *    30-character sentence takes 4.6 s, about 6.5 characters per second overall;
 *  - + 0.3 s for the gap between two utterances;
 *  - the rate is capped at 1.5 as in `expectedMs` (engines that clamp high rates): at 2.0 the clock runs slow, not fast;
 *  - without events the error cannot be measured. A slow clock is the safer side: the engine runs ahead through its
 *    look-ahead and then waits for the refills (short pauses, highlight back in step); a fast clock runs ahead without
 *    bound. Lower the 7 if real devices show the highlight running ahead of the voice.
 * Always well below `expectedMs`, so the per-utterance watchdog never fires while this clock moves the queue on.
 * Examples at rate 1.0: 10 characters 1.73 s, 60 characters 8.9 s; at 2.0, 60 characters 6.0 s.
 */
export function speakMs(text, rate = 1) {
    const r = Math.min(Number.isFinite(rate) && rate > 0 ? rate : 1, 1.5);
    return Math.round(Array.from(text).length / (7 * r) * 1000 + 300);
}
/**
 * Fallback time of the highlight once the engine has proven it sends events (ms, from the item's `start`, or from when
 * it was shown): `speakMs × 2.5 + 1.5 s`. It only fires when an event was really lost: at rate 1.0 a 60-character
 * chunk gets 23.7 s, so only a voice slower than about 2.5 characters per second would trip it (about as slow as the
 * watchdog allows for). Always at least 0.8 s below `expectedMs`, so it acts before the per-utterance watchdog.
 * Examples at rate 1.0: 2 characters 2.97 s, 10 characters 5.82 s.
 */
export function missedMs(text, rate = 1) {
    return Math.round(speakMs(text, rate) * 2.5 + 1500);
}
/**
 * The spoken form of a section label: whitespace collapsed, leading marks and symbols dropped (「■ 確定設定」→「確定設定」),
 * and everything from the first meta separator on dropped (「著者の主張 · 根拠の信頼度 A」→「著者の主張」). Separators are
 * the middle dot U+00B7, `|`, `｜` and a spaced ` - `; the Japanese 中黒 「・」 is part of words and is kept.
 */
export function labelUtterance(raw) {
    const s = collapse(raw).replace(/^[\p{S}\s*•・\-–—]+/u, '');
    return s.split(/\s*[·|｜]\s*|\s+-\s+/)[0].trim();
}
/**
 * Names known to be good Japanese voices, earlier = preferred. The order only matters inside each group (local voices,
 * then network voices): local Apple Enhanced/Premium, Kyoko, O-Ren …, Windows Haruka/Ayumi …; network Edge Natural
 * (Nanami/Keita), then Google 日本語.
 */
const JA_PREFERRED = [/Nanami.*(?:Natural|Online)/i, /Keita.*(?:Natural|Online)/i, /(?:Natural|Neural|Premium|Enhanced|拡張|プレミアム)/i, /Kyoko/i, /O-?Ren/i, /Otoya/i, /Hattori/i, /Nanami/i, /Haruka/i, /Ayumi/i, /Sayaka/i, /Ichiro/i, /Google\s*日本語/i];
const langOf = (v) => (v.lang || '').replace(/_/g, '-').toLowerCase();
/**
 * Best voice for `lang` (default ja-JP). Voices on the device (`localService: true`) come before network voices:
 * network voices can stop mid-utterance without an `end` event (Chrome's Google voices after about 15 s) and need
 * a connection. Inside each group: known good names, then exact language, then the default flag.
 */
export function pickVoice(voices, lang = 'ja-JP') {
    const want = lang.toLowerCase(), base = want.split('-')[0];
    const cands = voices.filter(v => langOf(v) === want || langOf(v).split('-')[0] === base);
    if (!cands.length)
        return null;
    const score = (v) => {
        const rank = JA_PREFERRED.findIndex(re => re.test(v.name));
        return (v.localService === true ? 1000 : 0) + (rank < 0 ? 0 : (JA_PREFERRED.length - rank) * 10) + (langOf(v) === want ? 4 : 0) + (v.default ? 1 : 0);
    };
    return [...cands].sort((a, b) => score(b) - score(a) || a.name.localeCompare(b.name))[0];
}
const DEFAULT_BLOCKS = 'h1,h2,h3,h4,h5,h6,p,li,dt,dd,blockquote,figcaption';
const ALWAYS_EXCLUDED = 'nav,figure,table,svg,math,script,style,noscript,template,button,input,select,textarea,summary,rt,rp,[hidden],[aria-hidden="true"],[data-tts-skip],.tts-bar,.tts-host';
const TEXT = {
    group: '本文の読み上げ',
    play: '読み上げる', playAria: '本文の読み上げを開始',
    resume: '再開', resumeAria: '読み上げを再開',
    pause: '一時停止', pauseAria: '読み上げを一時停止',
    stop: '停止', stopAria: '読み上げを停止',
    rate: '速度', rateAria: '読み上げの速度',
    follow: '現在位置へ', followAria: '読み上げ中の文へ移動して追従を再開',
    loading: '音声を準備しています。',
    playing: '読み上げています。', paused: '一時停止中です。', stopped: '読み上げを停止しました。', finished: '最後まで読み上げました。',
    unsupported: 'このブラウザは読み上げ（Web Speech API）に対応していないため、読み上げは使えません。',
    noVoice: 'この端末では読み上げ用の音声が見つからないため、読み上げは使えません。',
    noJaVoice: '日本語の音声が見つからないため、端末の既定の音声で読み上げます。発音が不自然な場合があります。',
    nothing: '読み上げる本文がありません。',
    notAllowed: 'ブラウザが音声の再生を止めました。「再開」を押すと続きから読み上げます。',
    interrupted: '読み上げが中断されました。「再開」を押すと続きから読み上げます。',
    stalled: '音声が再生されませんでした。端末の音量や音声の設定を確かめてください。',
    failed: '読み上げ中にエラーが続いたため停止しました。',
};
function resolveEls(doc, v) {
    if (typeof v === 'string')
        return [...doc.querySelectorAll(v)];
    return Array.isArray(v) ? v : [v];
}
const byDocOrder = (a, b) => (a === b ? 0 : a.compareDocumentPosition(b) & 4 ? -1 : 1);
/** Text nodes of `block` that are read (excluded descendants skipped), in order. */
function readableTextNodes(block, exclude) {
    const out = [];
    const walker = block.ownerDocument.createTreeWalker(block, 4 /* NodeFilter.SHOW_TEXT */);
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
        const host = n.parentElement?.closest(exclude);
        if (host && host !== block && block.contains(host))
            continue;
        out.push(n);
    }
    return out;
}
/** True when the element is not rendered for the reader (closed <details>, display:none, hidden). */
function isHidden(el) {
    const closed = el.closest('details:not([open])');
    if (closed && !closed.querySelector(':scope > summary')?.contains(el))
        return true;
    return typeof el.getClientRects === 'function' && el.getClientRects().length === 0;
}
export function mount(options) {
    const doc = document, win = window;
    const host = resolveEls(doc, options.controls)[0];
    if (!host)
        return null;
    if (host.dataset.ttsMounted)
        return null;
    host.dataset.ttsMounted = '1';
    const lang = options.lang || 'ja-JP';
    const rates = options.rates?.length ? options.rates : [1, 1.25, 1.5, 2];
    const lookahead = Math.min(4, Math.max(1, options.lookahead ?? 3));
    const maxChunk = Math.max(20, options.maxChunk ?? 60);
    const followPauseMs = options.followPauseMs ?? 6000;
    const voiceWaitMs = options.voiceWaitMs ?? 3000;
    const blocksSel = options.blocks || DEFAULT_BLOCKS;
    const announceSel = options.announce ? `[data-tts-say],${options.announce}` : '[data-tts-say]';
    const exclude = [ALWAYS_EXCLUDED, announceSel, options.exclude].filter(Boolean).join(',');
    const synth = win.speechSynthesis;
    const Utter = win.SpeechSynthesisUtterance;
    const supported = !!synth && typeof Utter === 'function';
    const reduceMotion = () => !!win.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    // ---- controls (created by JS only: without JS the host stays empty)
    const el = (tag, cls, text) => {
        const e = doc.createElement(tag);
        e.className = cls;
        if (text !== undefined)
            e.textContent = text;
        return e;
    };
    const bar = el('div', 'tts-bar');
    bar.setAttribute('role', 'group');
    bar.setAttribute('aria-label', options.label || TEXT.group);
    const button = (cls, icon, text, aria) => {
        const b = el('button', `tts-btn ${cls}`);
        b.type = 'button';
        const i = el('span', 'tts-btn__icon', icon);
        i.setAttribute('aria-hidden', 'true');
        const t = el('span', 'tts-btn__text', text);
        b.append(i, t);
        b.setAttribute('aria-label', aria);
        return { b, t };
    };
    const play = button('tts-play', '▶︎', TEXT.play, TEXT.playAria);
    const pause = button('tts-pause', '❚❚', TEXT.pause, TEXT.pauseAria);
    const stop = button('tts-stop', '■︎', TEXT.stop, TEXT.stopAria);
    const rateLabel = el('label', 'tts-rate');
    const rateText = el('span', 'tts-rate__text', TEXT.rate);
    const rateSel = el('select', 'tts-rate__select');
    rateSel.setAttribute('aria-label', TEXT.rateAria);
    for (const r of rates) {
        const o = doc.createElement('option');
        o.value = String(r);
        o.textContent = `${r.toFixed(r * 100 % 10 ? 2 : 1)}倍`;
        rateSel.append(o);
    }
    rateLabel.append(rateText, rateSel);
    const follow = button('tts-follow', '↓︎', TEXT.follow, TEXT.followAria);
    follow.b.hidden = true;
    const progress = el('span', 'tts-progress');
    const status = el('p', 'tts-status');
    status.setAttribute('role', 'status');
    status.setAttribute('aria-live', 'polite');
    bar.append(play.b, pause.b, stop.b, rateLabel, follow.b, progress, status);
    host.append(bar);
    // ---- state
    let state = supported ? 'idle' : 'unavailable';
    let rate = rates[0];
    let sentences = [];
    let items = [];
    let pos = 0; // item being spoken (or to resume from)
    let nextEnq = 0;
    /** Utterances handed to the engine and not over yet, in engine order (live[0] = the one being spoken). */
    let live = [];
    let gen = 0;
    let voice = null;
    let voicesKnown = false, everStarted = false, errors = 0, retried = false;
    let stalls = 0; // watchdog firings in a row without any start / end event from the engine
    let retriedItem = -1; // item the watchdog has already spoken once more because it never started
    let hlSpans = [], hlSentence = -1;
    let followPausedUntil = 0, programmaticUntil = 0;
    let heard = false; // the engine sent `start` or `end` (since the watchdog last gave up): events move the highlight
    let quiet = false; // a session got no event although the engine reported speaking: no first-start retry from then on
    let shown = -1; // item highlighted in this generation (the highlight never moves back inside a generation)
    let tick; // highlight clock: speakMs while !heard, then the missedMs fallback
    let watchdog; // first-start check of a play session (2.5 s)
    let guard, guardFor; // per-utterance watchdog of live[0]
    const timers = [];
    const say = (text) => { status.textContent = text; };
    const render = () => {
        const active = doc.activeElement;
        host.setAttribute('data-tts-state', state);
        const off = state === 'unavailable';
        play.b.disabled = off || state === 'playing';
        pause.b.disabled = state !== 'playing';
        stop.b.disabled = state !== 'playing' && state !== 'paused';
        rateSel.disabled = off;
        play.t.textContent = state === 'paused' ? TEXT.resume : TEXT.play;
        play.b.setAttribute('aria-label', state === 'paused' ? TEXT.resumeAria : TEXT.playAria);
        if (state === 'idle' || off) {
            follow.b.hidden = true;
            progress.textContent = '';
        }
        // Keep keyboard focus inside the bar when the focused button becomes disabled. preventScroll: on stop / finish the
        // bar stops sticking and is far above the reader; a plain focus() would jump the page back up to it.
        if (active instanceof HTMLButtonElement && bar.contains(active) && active.disabled) {
            (state === 'playing' ? pause.b : play.b).focus({ preventScroll: true });
        }
    };
    // ---- reading model
    const collect = () => {
        const roots = resolveEls(doc, options.root);
        const blocks = new Set();
        for (const root of roots) {
            const found = root.matches(blocksSel) ? [root] : [...root.querySelectorAll(blocksSel)];
            for (const b of found) {
                if (b.closest(exclude))
                    continue;
                const outer = b.parentElement?.closest(blocksSel);
                if (outer && root.contains(outer) && outer !== b)
                    continue;
                blocks.add(b);
            }
        }
        // Section labels: the scope is the label's parent; outer scopes first so their label is said first.
        const labels = [];
        const seen = new Set();
        for (const root of roots)
            for (const a of [root, ...root.querySelectorAll(announceSel)]) {
                if (seen.has(a) || !a.matches(announceSel) || !a.parentElement || a === root)
                    continue;
                seen.add(a);
                if (a.parentElement.closest(exclude) || isHidden(a))
                    continue;
                const text = labelUtterance(a.getAttribute('data-tts-say') ?? a.textContent ?? '');
                if (speakable(text))
                    labels.push({ scope: a.parentElement, text });
            }
        labels.sort((x, y) => byDocOrder(x.scope, y.scope));
        sentences = [];
        for (const block of [...blocks].sort(byDocOrder)) {
            if (isHidden(block))
                continue;
            const text = readableTextNodes(block, exclude).map(t => t.data).join('');
            // Only ranges with something to pronounce (a block of just 「」 or …… is neither read nor highlighted).
            const ranges = splitSentenceRanges(text).filter(r => speakable(text.slice(r.start, r.end)));
            if (!ranges.length)
                continue;
            for (let k = 0; k < labels.length; k++) {
                if (!labels[k].scope.contains(block))
                    continue;
                sentences.push({ block, start: 0, end: 0, text: labels[k].text, label: true });
                labels.splice(k--, 1); // each label once, before the first read sentence of its section
            }
            for (const r of ranges) {
                const t = collapse(text.slice(r.start, r.end));
                sentences.push({ block, start: r.start, end: r.end, text: t });
            }
        }
        items = [];
        sentences.forEach((s, i) => { for (const c of chunkText(s.text, maxChunk))
            if (speakable(c))
                items.push({ s: i, text: c }); });
    };
    const firstItemOf = (sentence) => Math.max(0, items.findIndex(it => it.s === sentence));
    // ---- highlight
    const unhighlight = () => {
        const parents = new Set();
        for (const span of hlSpans) {
            const parent = span.parentNode;
            if (!parent)
                continue;
            while (span.firstChild)
                parent.insertBefore(span.firstChild, span);
            parent.removeChild(span);
            parents.add(parent);
        }
        // Re-join the text nodes we split (the parser never produces adjacent text nodes, so this restores the DOM).
        for (const p of parents)
            p.normalize();
        hlSpans = [];
        hlSentence = -1;
    };
    const highlight = (si) => {
        // A label is not body prose: while it is spoken, the sentence it introduces (spoken right after it) is shown, so
        // the reader sees where reading starts as soon as play is pressed, even when the section begins with a label.
        while (sentences[si]?.label)
            si++;
        if (si === hlSentence)
            return;
        unhighlight();
        const s = sentences[si];
        if (!s || !s.block.isConnected)
            return;
        const segs = [];
        let off = 0;
        for (const node of readableTextNodes(s.block, exclude)) {
            const len = node.data.length, a = Math.max(s.start, off), b = Math.min(s.end, off + len);
            if (a < b)
                segs.push({ node, a: a - off, b: b - off });
            off += len;
            if (off >= s.end)
                break;
        }
        for (const seg of segs) {
            let t = seg.node;
            if (seg.b < t.data.length)
                t.splitText(seg.b);
            if (seg.a > 0)
                t = t.splitText(seg.a);
            if (!t.data.trim())
                continue;
            const span = doc.createElement('span');
            span.className = 'tts-current';
            t.parentNode.insertBefore(span, t);
            span.append(t);
            hlSpans.push(span);
        }
        hlSentence = si;
        progress.textContent = `${si + 1} / ${sentences.length}`;
        followCurrent(false);
    };
    // ---- scrolling (follow the current sentence unless the reader scrolled by hand)
    const stickyBottom = () => (state === 'playing' || state === 'paused' ? Math.max(0, host.getBoundingClientRect().bottom) : 0);
    const followCurrent = (force) => {
        if (!force && Date.now() < followPausedUntil)
            return;
        follow.b.hidden = true;
        followPausedUntil = 0;
        const target = hlSpans[0] ?? sentences[hlSentence]?.block;
        if (!target)
            return;
        const r = target.getBoundingClientRect(), vh = win.innerHeight || doc.documentElement.clientHeight;
        const top = stickyBottom() + 16, bottom = vh - Math.max(48, vh * 0.15);
        if (!force && r.top >= top && r.bottom <= bottom)
            return;
        const y = Math.max(0, win.scrollY + r.top - Math.max(top, vh * 0.3));
        if (Math.abs(y - win.scrollY) < 1)
            return; // no scroll (and no scrollend) would follow: keep manual scrolls manual
        // Scroll events until `scrollend` (where supported) or at most 1.2 s are ours, not the reader's.
        programmaticUntil = Date.now() + 1200;
        win.scrollTo({ top: y, behavior: reduceMotion() ? 'auto' : 'smooth' });
    };
    const onManualScroll = () => {
        if (state !== 'playing' && state !== 'paused')
            return;
        followPausedUntil = Date.now() + followPauseMs;
        follow.b.hidden = false;
    };
    const onScroll = () => { if (Date.now() > programmaticUntil)
        onManualScroll(); };
    const SCROLL_KEYS = new Set(['PageUp', 'PageDown', 'ArrowUp', 'ArrowDown', 'Home', 'End', ' ']);
    const onKey = (e) => {
        const t = e.target;
        if (!SCROLL_KEYS.has(e.key) || t?.closest?.('input,select,textarea,button,[contenteditable],.tts-bar'))
            return;
        onManualScroll();
    };
    const onScrollEnd = () => { programmaticUntil = 0; };
    // ---- speech queue
    const clearWatchdog = () => { if (watchdog !== undefined)
        clearTimeout(watchdog); watchdog = undefined; };
    const clearGuard = () => { if (guard !== undefined)
        clearTimeout(guard); guard = undefined; guardFor = undefined; };
    /**
     * Ends the current play session: later events of its utterances are ignored (generation check), both watchdogs are
     * cleared and the engine is cancelled. cancel() is called even when the engine reports nothing speaking or pending
     * (harmless when idle; it also clears a queue that iOS keeps `pending` forever). `engine = false` only for paths
     * where we never spoke, so that other speech on the page is left alone.
     */
    const cancelSpeech = (engine = true) => {
        gen++;
        clearWatchdog();
        clearGuard();
        clearTick();
        live = [];
        shown = -1;
        if (engine)
            try {
                synth?.cancel();
            }
            catch { /* ignore */ }
    };
    const finish = (byClock = false) => {
        // Finished by the highlight clock (no event in this session): the engine may still be on the last utterances, so it
        // is left to speak them instead of being cut off.
        cancelSpeech(!byClock);
        unhighlight();
        state = 'idle';
        pos = 0;
        render();
        say(TEXT.finished);
    };
    const pauseAt = (itemIdx, message) => {
        cancelSpeech();
        pos = firstItemOf(items[itemIdx]?.s ?? 0);
        state = 'paused';
        render();
        say(message);
    };
    /**
     * Per-utterance watchdog on live[0], the utterance the engine should be speaking now. Armed when an utterance becomes
     * the head of the queue (after speak() into an empty queue, or when the one before it ended / failed / was given up)
     * and armed afresh when it fires `start`; it runs `expectedMs` (text length, rate). Cleared by every cancelSpeech
     * (pause, stop, rate change, finish), so it never fires while paused or stopped.
     */
    const armGuard = (g, fresh = false) => {
        const h = live[0];
        if (g !== gen || state !== 'playing' || !h) {
            clearGuard();
            return;
        }
        if (guardFor === h && !fresh)
            return;
        clearGuard();
        guardFor = h;
        guard = setTimeout(() => onGuard(g, h), expectedMs(items[h.idx].text, rate));
    };
    const onGuard = (g, h) => {
        guard = undefined;
        guardFor = undefined;
        // Only for the same session and the same head: an `end` that came first moved the guard on to the next head.
        if (g !== gen || state !== 'playing' || live[0] !== h)
            return;
        // A background tab (mobile engines suspend speech there) or an engine paused by someone else: wait. Coming back to
        // the page, onVisibility pauses if the engine went idle; otherwise the guard decides then.
        if (doc.visibilityState === 'hidden' || synth.paused) {
            armGuard(g, true);
            return;
        }
        if (++stalls >= 3) {
            pauseAt(h.idx, TEXT.stalled);
            return;
        } // three in a row without any start / end: give up
        if (!h.started && retriedItem !== h.idx) {
            retriedItem = h.idx;
            continueAt(h.idx);
            return;
        } // never started: once more
        // Started but no `end` (Chrome network voices after ~15 s), or never started twice: skip. Events were lost, so the
        // highlight clock moves the queue on until the next event: an engine that has stopped sending them (iOS) still
        // reads to the end, and one that was only stuck (Chrome) sends them again after the cancel.
        heard = false;
        continueAt(h.idx + 1);
    };
    /** Starts a new generation at `itemIdx` inside the same play session (state and message stay). */
    const continueAt = (itemIdx) => {
        cancelSpeech();
        const g = gen;
        pos = itemIdx;
        nextEnq = itemIdx;
        show(g, itemIdx, true);
        refill(g); // finishes when itemIdx is past the last item
    };
    /**
     * Highlight of item `idx` in generation `g`, and the highlight clock for it. Within a generation the highlight only
     * moves forward, so an event and the clock can never both step past the same item. Every call (each `start` / `end`,
     * also a `start` of the item already shown) re-arms the clock from now, so events re-sync it:
     *  - no event yet in this play session: `speakMs` (`first`: + 0.7 s for the start latency after speak()); when it runs
     *    out the item counts as spoken, the queue moves on and the next one is shown, as an `end` would do;
     *  - events seen: `missedMs`, a fallback that only fires when an event was really lost (see onTick).
     */
    const show = (g, idx, first = false) => {
        if (g !== gen || !items[idx] || idx < shown)
            return;
        if (idx > shown) {
            shown = idx;
            highlight(items[idx].s);
        }
        clearTick();
        const t = items[idx].text;
        tick = setTimeout(() => onTick(g, idx), heard ? missedMs(t, rate) : speakMs(t, rate) + (first ? 700 : 0));
    };
    const clearTick = () => { if (tick !== undefined)
        clearTimeout(tick); tick = undefined; };
    const onTick = (g, idx) => {
        tick = undefined;
        if (g !== gen || state !== 'playing' || shown !== idx)
            return;
        // Speech is suspended (background tab, paused by someone else) or stuck in `pending` (iOS; the first-start check
        // handles it): do not move on, look again after the same time.
        if (doc.visibilityState === 'hidden' || synth.paused || (!synth.speaking && synth.pending)) {
            tick = setTimeout(() => onTick(g, idx), speakMs(items[idx].text, rate));
            return;
        }
        if (heard) {
            // This item sent `start`, but neither its `end` nor the next `start` came in `missedMs` (iOS drops some events):
            // move the highlight one item on. The queue stays with the events and the per-utterance watchdog, which can tell
            // a lost event from a stuck engine only by waiting `expectedMs`; it hands over to this clock when it gives up.
            // An item that never sent `start` is left to the watchdog (lost `start` and Chrome's dropped utterance look alike).
            if (live.find(x => x.idx === idx)?.started) {
                pos = Math.max(pos, idx + 1);
                show(g, idx + 1);
            }
            return;
        }
        live = live.filter(x => x.idx > idx); // over by the clock; the engine keeps its own queue, so nothing is cut
        pos = Math.max(pos, idx + 1);
        refill(g, true); // keeps the look-ahead filled (and finishes after the last item); also re-arms the guard
        if (g === gen && live[0])
            show(g, live[0].idx);
    };
    const enqueue = (idx, g) => {
        const it = items[idx];
        const u = new Utter(it.text);
        u.lang = lang;
        u.rate = rate;
        if (voice)
            u.voice = voice;
        const entry = { u, idx, started: false };
        u.onstart = () => {
            if (g !== gen)
                return;
            everStarted = true;
            errors = 0;
            stalls = 0;
            clearWatchdog();
            heard = true;
            quiet = false; // events drive the highlight (show re-arms the clock as a fallback)
            // The engine speaks in order: once this one starts, every earlier one is over even if its `end` was lost
            // (Safari, collected utterances). Drop them, or dead entries fill the look-ahead window and reading stalls.
            if (live.some(x => x.idx < idx)) {
                live = live.filter(x => x.idx >= idx);
                refill(g);
                if (g !== gen)
                    return;
            }
            entry.started = true;
            if (live[0] === entry)
                armGuard(g, true);
            pos = idx;
            show(g, idx);
        };
        u.onend = () => {
            if (g !== gen)
                return;
            stalls = 0;
            clearWatchdog(); // an `end` proves the engine works, even one that never sends `start`
            heard = true;
            quiet = false;
            live = live.filter(x => x !== entry);
            pos = Math.max(pos, idx + 1);
            refill(g); // also arms the guard for the new head
            if (g === gen && live[0])
                show(g, live[0].idx); // engines that skip `start` still advance
        };
        u.onerror = (e) => {
            if (g !== gen)
                return; // our own cancel (pause, stop, rate change, watchdog) always starts a new generation
            if (e.error === 'interrupted' || e.error === 'canceled') {
                // Not ours: something else cancelled speech (another script, the OS, audio focus loss). If this utterance was
                // being spoken, pause at its sentence so one tap on 再開 continues there (advancing would talk over whatever
                // stopped us; doing nothing would hang). A queued utterance that never started is left to the watchdogs.
                if (entry.started)
                    pauseAt(idx, TEXT.interrupted);
                return;
            }
            if (e.error === 'not-allowed') {
                pauseAt(idx, TEXT.notAllowed);
                return;
            }
            live = live.filter(x => x !== entry);
            if (++errors >= 3) {
                stopReading(TEXT.failed);
                return;
            }
            pos = Math.max(pos, idx + 1);
            refill(g);
        };
        live.push(entry);
        synth.speak(u);
    };
    /** `byClock`: called by the highlight clock (no event in this session), so finishing does not cut the engine off. */
    const refill = (g, byClock = false) => {
        while (g === gen && live.length < 1 + lookahead && nextEnq < items.length) {
            const idx = nextEnq++;
            if (isHidden(sentences[items[idx].s].block))
                continue; // e.g. a spoiler the reader folded again
            enqueue(idx, g);
        }
        if (g === gen && !live.length && nextEnq >= items.length) {
            finish(byClock);
            return;
        }
        armGuard(g);
    };
    const startFrom = (itemIdx) => {
        cancelSpeech();
        const g = gen;
        state = 'playing';
        pos = itemIdx;
        nextEnq = itemIdx;
        errors = 0;
        stalls = 0;
        retriedItem = -1;
        heard = false;
        render();
        say(voicesKnown && !voice ? `${TEXT.playing}${TEXT.noJaVoice}` : TEXT.playing);
        show(g, itemIdx, true); // at once, without waiting for any event
        refill(g); // synchronous: the first speak() stays inside the user gesture (iOS)
        // First-start check: no `start` / `end` within 2.5 s. Chrome sometimes drops the first utterance after cancel(),
        // and iOS can keep utterances `pending` forever: cancel and speak again once, whatever speaking / pending report
        // (the highlight clock has not moved past a `pending` head, so the retry starts at the right item).
        watchdog = setTimeout(() => {
            watchdog = undefined;
            if (g !== gen || state !== 'playing')
                return;
            if (!retried && !quiet) {
                retried = true;
                startFrom(pos);
                return;
            }
            // Still nothing after the retry. An engine that reports speaking but never sends `start` / `end` (iOS Safari) is
            // left to the highlight clock, which moves the queue on; it is not retried again in later sessions (`quiet`), so
            // resume and speed changes do not repeat audio. Otherwise give up with a hint.
            if (!synth.speaking)
                pauseAt(pos, TEXT.stalled);
            else
                quiet = true;
        }, 2500);
    };
    const stopReading = (message = TEXT.stopped) => {
        cancelSpeech();
        unhighlight();
        state = 'idle';
        pos = 0;
        render();
        say(message);
    };
    // ---- voices
    const applyVoices = () => {
        const list = synth.getVoices();
        if (!list.length)
            return false;
        voicesKnown = true;
        voice = pickVoice(list, lang);
        if (state === 'unavailable') {
            state = 'idle';
            render();
            say('');
        } // voices arrived after the wait gave up
        if (!voice && state === 'idle')
            say(TEXT.noJaVoice);
        else if (status.textContent === TEXT.loading || status.textContent === TEXT.noJaVoice)
            say('');
        return true;
    };
    // The voice list can arrive or change later (async loading, remote voices added): listen for the whole page life.
    const onVoices = () => { if (supported)
        applyVoices(); };
    if (supported) {
        if (typeof synth.addEventListener === 'function')
            synth.addEventListener('voiceschanged', onVoices);
        else
            synth.onvoiceschanged = onVoices;
        if (!applyVoices()) {
            say(TEXT.loading);
            const started = Date.now();
            const poll = () => {
                if (voicesKnown)
                    return;
                if (applyVoices())
                    return;
                if (Date.now() - started < voiceWaitMs) {
                    timers.push(setTimeout(poll, 250));
                    return;
                }
                if (!everStarted && state !== 'playing') {
                    cancelSpeech(false);
                    unhighlight();
                    state = 'unavailable';
                    render();
                    say(TEXT.noVoice);
                }
            };
            timers.push(setTimeout(poll, 250));
        }
    }
    else {
        say(TEXT.unsupported);
    }
    // ---- controls
    const doPlay = () => {
        if (state === 'unavailable' || state === 'playing')
            return;
        if (state === 'paused' && items.length) {
            retried = false;
            startFrom(pos);
            return;
        }
        collect();
        if (!items.length) {
            say(TEXT.nothing);
            return;
        }
        retried = false;
        startFrom(0);
    };
    const doPause = () => { if (state === 'playing')
        pauseAt(pos, TEXT.paused); };
    play.b.addEventListener('click', doPlay);
    pause.b.addEventListener('click', doPause);
    stop.b.addEventListener('click', () => stopReading());
    rateSel.addEventListener('change', () => setRate(Number(rateSel.value)));
    follow.b.addEventListener('click', () => followCurrent(true));
    const setRate = (r) => {
        if (!Number.isFinite(r) || r <= 0)
            return;
        rate = r;
        rateSel.value = String(r);
        if (state === 'playing')
            startFrom(firstItemOf(items[pos]?.s ?? 0)); // re-queue from the current sentence
    };
    // ---- page lifecycle
    const onPageHide = () => { if (state === 'playing' || state === 'paused')
        stopReading(); };
    const onVisibility = () => {
        // Desktop browsers keep speaking in background tabs; mobile ones may silently stop. When we come back and the
        // engine is idle although we think we are playing, switch to paused so one tap resumes at the same sentence.
        if (doc.visibilityState === 'visible' && state === 'playing' && synth && !synth.speaking && !synth.pending)
            pauseAt(pos, TEXT.interrupted);
    };
    win.addEventListener('pagehide', onPageHide);
    doc.addEventListener('visibilitychange', onVisibility);
    win.addEventListener('wheel', onManualScroll, { passive: true });
    win.addEventListener('touchmove', onManualScroll, { passive: true });
    win.addEventListener('keydown', onKey);
    win.addEventListener('scroll', onScroll, { passive: true });
    win.addEventListener('scrollend', onScrollEnd);
    render();
    return {
        play: doPlay, pause: doPause, stop: () => stopReading(), setRate,
        get state() { return state; },
        destroy() {
            if (state === 'playing' || state === 'paused')
                stopReading();
            else
                cancelSpeech(false);
            timers.forEach(clearTimeout);
            if (supported && typeof synth.removeEventListener === 'function')
                synth.removeEventListener('voiceschanged', onVoices);
            else if (supported && synth.onvoiceschanged === onVoices)
                synth.onvoiceschanged = null;
            win.removeEventListener('pagehide', onPageHide);
            doc.removeEventListener('visibilitychange', onVisibility);
            win.removeEventListener('wheel', onManualScroll);
            win.removeEventListener('touchmove', onManualScroll);
            win.removeEventListener('keydown', onKey);
            win.removeEventListener('scroll', onScroll);
            win.removeEventListener('scrollend', onScrollEnd);
            bar.remove();
            host.removeAttribute('data-tts-state');
            delete host.dataset.ttsMounted;
        },
    };
}
/** Mounts every `[data-tts-root]` host in the document (data-tts-blocks / -exclude / -announce / -lang / -label optional). */
export function autoMount(doc = document) {
    const out = [];
    for (const host of doc.querySelectorAll('[data-tts-root]')) {
        const d = host.dataset;
        const c = mount({ root: d.ttsRoot, blocks: d.ttsBlocks, exclude: d.ttsExclude, announce: d.ttsAnnounce, lang: d.ttsLang, label: d.ttsLabel, controls: host });
        if (c)
            out.push(c);
    }
    return out;
}
if (typeof document !== 'undefined' && typeof window !== 'undefined') {
    if (document.readyState === 'loading')
        document.addEventListener('DOMContentLoaded', () => autoMount(), { once: true });
    else
        autoMount();
}
