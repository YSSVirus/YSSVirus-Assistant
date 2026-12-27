// Voice: talk to the assistant and hear its answers.
// - The mic button in the message bar records you. The recording becomes a small WAV file (16 kHz mono) and goes
//   to the AI PC, which turns it into text with whisper.cpp (voice.py): nothing leaves your network.
// - Answers are read aloud by this device's own voice (speechSynthesis, or the phone app's), never by the server.
// - Conversation mode: you talk, it answers out loud, then it listens again, until you stop or stay quiet.
// Browsers only allow the microphone on https or on the PC itself (localhost). Elsewhere (a phone on
// http://192.168…) the mic button opens the phone's own recorder instead, and the phone app records natively.
import { h, icon, toast, $, showMenu } from "./ui.js";

let app, refresh, hooks;
const st = { info: null, at: 0, error: "", rec: null, working: false, convo: false, speaking: false, utter: [] };
const LANG_NAMES = { auto: "Detect automatically", en: "English", de: "German", es: "Spanish", fr: "French", it: "Italian",
  nl: "Dutch", pt: "Portuguese", pl: "Polish", ru: "Russian", uk: "Ukrainian", tr: "Turkish", ar: "Arabic", hi: "Hindi",
  ja: "Japanese", ko: "Korean", zh: "Chinese" };
const bridge = () => window.YSSAndroid || null;
const nativeRec = () => typeof bridge()?.recordStart === "function";
const nativeTts = () => typeof bridge()?.speak === "function";

/** Voice preferences on this device: language, send at once, read answers aloud, voice, speed. */
// mode: what a tap on the mic does. "conversation" (the default, owner's choice 2026-12-15): hands-free, it answers
// out loud and listens again; "once": record one message. Only an explicit choice is saved, so the default reaches
// everyone who never picked one.
export const vp = () => ({ lang: "auto", autoSend: true, speak: false, voice: "", rate: 1, mode: "conversation", wait: "normal", ...(app?.prefs.voice || {}) });
/** Conversation needs a live microphone (the phone app, or a browser on https / this PC); else the phone's recorder. */
const liveMic = () => nativeRec() || !!navigator.mediaDevices?.getUserMedia;
const tapStarts = () => (vp().mode === "conversation" && liveMic() ? "conversation" : "once");
// saves only what the person changed, so defaults (like the conversation mode) still reach them later
const setVp = (patch) => { app.setPref("voice", { ...(app.prefs.voice || {}), ...patch }); refresh?.(); draw(); };

export const canTalk = () => !!(navigator.mediaDevices?.getUserMedia) || nativeRec();
/** The AI PC reads with its natural voice (Piper) unless the person chose this device's own voice. */
const pcVoice = () => !!st.info?.tts?.ready && vp().pcVoice !== false && typeof Audio !== "undefined";
export const canSpeak = () => !!window.speechSynthesis || nativeTts() || pcVoice();

/**
 * hooks: {text(t, send)} puts the recognised text in the message box (and sends it when `send`);
 * {busy()} says whether an answer is being written.
 */
export function initVoice(ctx, rerender, h_) {
  app = ctx; refresh = rerender; hooks = h_;
  window.__yssVoice = { onNativeAudio, onNativePcm, onNativeEnd, onNativeError, onSpeakDone }; // the phone app calls these
  setTimeout(() => load(), 1500); // whether the AI PC has the natural voice (read before the first answer is spoken)
  const btn = $("#mic-btn");
  if (!btn) return;
  btn.hidden = false;
  btn.addEventListener("click", () => (st.rec ? stopRec(true) : st.speaking ? stopSpeaking()
    : st.convo ? startRec({ handsFree: true }) : tapStarts() === "conversation" ? startConversation() : startRec()));
  btn.addEventListener("contextmenu", (e) => { e.preventDefault(); voiceMenu(btn); });
  let press = 0;
  btn.addEventListener("pointerdown", () => { press = setTimeout(() => { press = -1; voiceMenu(btn); }, 550); });
  const cancelPress = (e) => { if (press === -1) { e?.preventDefault?.(); e?.stopImmediatePropagation?.(); } clearTimeout(press); press = 0; };
  btn.addEventListener("pointerup", () => { if (press !== -1) clearTimeout(press); });
  btn.addEventListener("pointerleave", () => { if (press !== -1) clearTimeout(press); });
  btn.addEventListener("click", (e) => { if (press === -1) cancelPress(e); }, true);
  addEventListener("keydown", (e) => {
    if (e.key === "Escape" && (st.rec || st.convo || st.speaking)) { endConversation(); stopRec(false); stopSpeaking(); }
  });
  const file = $("#file-audio");
  file?.addEventListener("change", async (e) => {
    const f = e.target.files?.[0];
    e.target.value = "";
    if (f) await fromFile(f);
  });
  draw();
}

// ---------------------------------------------------------------- the bar above the message box

function draw() {
  const btn = $("#mic-btn");
  if (!btn) return;
  btn.classList.toggle("rec", !!st.rec);
  btn.classList.toggle("busy", st.working);
  btn.classList.toggle("speaking", st.speaking);
  const label = st.rec ? "Stop and send what you said" : st.speaking ? "Stop reading aloud" : st.working ? "Turning your voice into text…"
    : st.convo ? "Talk (conversation is on)" : tapStarts() === "conversation" ? "Start a conversation (hold or right-click for more)"
    : "Talk (hold or right-click for conversation mode)";
  btn.title = label;
  btn.setAttribute("aria-label", label);
  btn.setAttribute("aria-pressed", String(!!st.rec));
  let bar = $("#voice-bar");
  const show = st.rec || st.working || st.convo || st.speaking;
  if (!show) { bar?.remove(); return; }
  if (!bar) {
    bar = h("div.voice-bar", { id: "voice-bar", role: "status", "aria-live": "polite" });
    $("#composer").before(bar);
  }
  const secs = st.rec ? Math.floor((performance.now() - st.rec.t0) / 1000) : 0;
  const what = st.rec ? (st.rec.heard ? "Listening…" : st.convo ? "Listening, start talking" : "Recording")
    : st.working ? "Turning your voice into text on the AI PC…" : st.speaking ? "Reading the answer aloud" : "Conversation on: it listens again after each answer";
  // what it has understood so far (a long talk is turned into text while you speak), the end of it
  const so = (st.rec || st.talk)?.text?.() || "";
  bar.replaceChildren(...[
    h("span.dot", { "aria-hidden": "true" }),
    h("span.what", {}, what),
    st.rec ? h("span.time", {}, `${Math.floor(secs / 60)}:${String(secs % 60).padStart(2, "0")}`) : null,
    so ? h("span.heard", { title: so }, so.length > 90 ? `…${so.slice(-90)}` : so) : null,
    st.rec && !st.rec.whole ? h("span.level", { "aria-hidden": "true" }, h("i", { style: `width:${Math.round(Math.min(1, st.rec.level * 8) * 100)}%` })) : null,
    st.rec ? h("button.btn.small", { type: "button", onclick: () => stopRec(false) }, "Cancel") : null,
    st.rec ? h("button.btn.small.primary", { type: "button", onclick: () => stopRec(true) }, icon("i-send"), "Send") : null,
    st.speaking ? h("button.btn.small", { type: "button", onclick: () => stopSpeaking() }, "Stop reading") : null,
    st.convo ? h("button.btn.small", { type: "button", onclick: () => { endConversation(); stopRec(false); stopSpeaking(); } }, "End conversation") : null,
  ].filter(Boolean));
}

function voiceMenu(anchor) {
  const v = vp();
  showMenu(anchor, [
    { label: "Talk once", sub: "Tap the mic, talk, tap again", icon: "i-mic", onClick: () => startRec() },
    { label: st.convo ? "End conversation" : "Conversation (hands-free)", sub: "It answers out loud, then listens again", icon: "i-mic",
      onClick: () => (st.convo ? endConversation() : startConversation()) },
    "hr",
    canSpeak() ? { label: "Read answers aloud", icon: "i-speaker", checked: v.speak, onClick: () => setVp({ speak: !v.speak }) } : null,
    { label: "Send as soon as I stop talking", icon: "i-send", checked: v.autoSend, onClick: () => setVp({ autoSend: !v.autoSend }) },
    { label: "Voice settings", icon: "i-sliders", onClick: () => hooks.settings?.() },
  ].filter(Boolean), { align: "end" });
}

// ---------------------------------------------------------------- recording: a talk of any length
// You can talk for as long as you like. While you talk, what you've said so far is cut into pieces at natural pauses
// (12-28 s each, never inside a word: at the quietest moment when there's no pause) and each piece is turned into text
// on the AI PC at once, with the text before it as context, so names and sentences carry across. Nothing is dropped:
// every piece with speech in it is transcribed, in order, retried if the PC is busy, and joined at the end.
// Conversation mode decides you've finished by listening AND reading: after a short pause it looks at the text so far;
// if it sounds unfinished ("…and", no full stop, a trailing comma) it keeps listening for a few more seconds.

const SR = 16000, FRAME = 320;            // 20 ms frames at 16 kHz
const PIECE_MIN = 12, PIECE_MAX = 28;     // seconds: cut at a pause once a piece is this long; never longer
const CUT_PAUSE_MS = 600;                 // a pause this long is a good place to cut a long piece
const WAITS = { quick: 1000, normal: 1600, patient: 3000 }; // pause that ends your turn when it sounds finished
const MORE_MS = 3500;                     // extra wait when it sounds unfinished
const NO_SPEECH_MS = 8000;                // conversation: nothing said at all for this long ends it
const TRIES = 4;                          // per piece, when the AI PC is busy or the network hiccups
const CONTINUES = new Set(("and or but so because cause since if then than that which who whom whose where when while "
  + "although though unless until like as the a an to of for with from in on at by about into onto my your our their his "
  + "her its is are was were be been being i i'm we you they it's um uh er erm hmm also plus just really very not no "
  + "can could would should will shall might must do does did have has had going gonna want wanna").split(" "));

/** Does this sound like the end of what someone wanted to say? (Not a trailing "and…", comma or half sentence.) */
export function soundsFinished(text) {
  const t = (text || "").trim();
  if (!t) return false;
  if (/(\.\.\.|…|[,;:\-–—])["')\]]*$/.test(t)) return false;
  if (!/[.!?]["')\]]*$/.test(t)) return false;
  const last = t.replace(/[.!?"')\]]+$/, "").split(/\s+/).pop().toLowerCase().replace(/[^a-z']/g, "");
  return !CONTINUES.has(last);
}

const nativeStream = () => typeof bridge()?.recordStream === "function";

export class Talk {
  constructor({ handsFree = false, native = false, live = true } = {}) {
    Object.assign(this, { handsFree, native, live, t0: performance.now(), level: 0, heard: false, floor: 0, fed: 0,
      quietMs: 0, frames: [], pendLen: 0, pendSpeech: 0, rest: new Float32Array(0), parts: [], chain: Promise.resolve(),
      failed: null, verdict: null, considering: false, done: false, spec: null, lang: vp().lang || "auto" });
  }

  /** The words so far (pieces still being transcribed are left out until they're back). */
  text() { return this.parts.filter(Boolean).join(" ").replace(/\s+/g, " ").trim(); }

  wait() { return WAITS[vp().wait] || WAITS.normal; }

  /** New sound, 16 kHz mono floats. */
  feed(x) {
    if (this.done) return;
    let d = x;
    if (this.rest.length) { d = new Float32Array(this.rest.length + x.length); d.set(this.rest); d.set(x, this.rest.length); }
    let o = 0;
    for (; o + FRAME <= d.length; o += FRAME) {
      const f = d.slice(o, o + FRAME);
      let s = 0;
      for (let i = 0; i < FRAME; i += 2) s += f[i] * f[i];
      const rms = Math.sqrt(s / (FRAME / 2));
      this.level = rms;
      this.fed += FRAME;
      let speech = false;
      if (this.fed <= SR / 2) this.floor = Math.min(0.03, Math.max(this.floor, rms));
      else speech = rms > Math.max(0.01, this.floor * 2.5);
      this.frames.push({ f, rms, speech });
      this.pendLen += FRAME;
      if (speech) { this.heard = true; this.pendSpeech++; this.quietMs = 0; this.verdict = null; }
      else this.quietMs += 20;
      if (this.live) this.check();
      if (this.done) return;
    }
    this.rest = d.slice(o);
  }

  check() {
    const secs = this.pendLen / SR;
    if (secs >= PIECE_MAX) this.cutQuietest();
    else if (secs >= PIECE_MIN && this.quietMs >= CUT_PAUSE_MS) this.cut();
    if (!this.handsFree) return;
    if (!this.heard) {
      if (this.fed > (NO_SPEECH_MS / 1000) * SR) {
        this.done = true;
        setTimeout(() => { if (st.rec === this) { endConversation(); stopRec(false); toast("Didn't hear anything, so the conversation ended."); } });
      }
      return;
    }
    const wait = this.wait();
    if (this.quietMs < wait) return;
    this.consider();
    if (this.verdict === true || (this.verdict === false && this.quietMs >= wait + MORE_MS) || this.quietMs >= wait + MORE_MS + 4000) {
      this.done = true;
      setTimeout(() => { if (st.rec === this) stopRec(true); });
    }
  }

  /**
   * At a pause: does what's been said sound finished? The sound since the last piece is read as a COPY (it isn't
   * cut off): if the person goes on talking it stays one longer piece, which whisper hears much better than short
   * bits; if they've finished, that reading is the last piece, so nothing is transcribed twice.
   */
  consider() {
    if (this.considering || this.verdict !== null) return;
    this.considering = true;
    const speech = this.pendSpeech, n = this.frames.length;
    const pcm = speech ? this.pcmOf(this.frames) : null;
    this.chain.then(async () => {
      let tail = "";
      if (pcm) {
        try { tail = await this.transcribe(pcm, this.text()); this.spec = { speech, n, text: tail }; }
        catch { this.spec = null; }
      }
      this.considering = false;
      if (this.quietMs >= this.wait()) this.verdict = soundsFinished(`${this.text()} ${tail}`);
      if (this.live && !this.done) this.check();
    });
  }

  pcmOf(frames) {
    const pcm = new Float32Array(frames.length * FRAME);
    frames.forEach((fr, i) => pcm.set(fr.f, i * FRAME));
    return pcm;
  }

  /** The pending sound up to frame `n` becomes a piece; the rest stays pending. Only true silence is left out. */
  cut(n = this.frames.length) {
    const take = this.frames.splice(0, n);
    const speech = take.reduce((a, fr) => a + (fr.speech ? 1 : 0), 0);
    const peak = take.reduce((a, fr) => Math.max(a, fr.rms), 0);
    this.pendLen = this.frames.length * FRAME;
    this.pendSpeech = this.frames.reduce((a, fr) => a + (fr.speech ? 1 : 0), 0);
    this.spec = null;
    // quiet speech under the "talking" mark still goes: only a piece with nothing above the room's own noise is dropped
    if (!speech && peak < Math.max(0.004, this.floor * 1.5)) return;
    const pcm = this.pcmOf(take);
    const idx = this.parts.push(null) - 1;
    this.chain = this.chain.then(() => this.send(pcm, idx));
  }

  /** No pause in 28 s: cut at the quietest moment of the last 4 seconds, so no word is split. */
  cutQuietest() {
    const from = Math.max(1, this.frames.length - 200);
    let best = this.frames.length - 1;
    for (let i = from; i < this.frames.length; i++) if (this.frames[i].rms < this.frames[best].rms) best = i;
    this.cut(best + 1);
  }

  /** One piece into text on the AI PC, retried when it's busy; the first language heard is kept for the rest. */
  async transcribe(pcm, context) {
    for (let i = 0; ; i++) {
      try {
        const r = await app.api.transcribe(wavBlob(pcm, SR), this.lang, context);
        if (this.lang === "auto" && r.language && r.language !== "auto" && (r.text || "").trim()) this.lang = r.language;
        return (r.text || "").trim();
      } catch (e) {
        const again = i + 1 < TRIES && (e.status === 429 || e.status === 0 || e.status === 503 && e.code !== "voice_off" || e.status === 504);
        if (!again) throw e;
        await new Promise((r) => setTimeout(r, 1500 * (i + 1)));
      }
    }
  }

  async send(pcm, idx) {
    if (this.cancelled) return;
    try { this.parts[idx] = await this.transcribe(pcm, this.parts.slice(0, idx).filter(Boolean).join(" ")); }
    catch (e) { this.failed = this.failed || e; this.parts[idx] = ""; }
    draw();
  }

  /** Recording stopped: the last bit becomes a piece; resolves with all the text once every piece is back. */
  async finish() {
    this.done = true;
    await this.chain;
    if (this.spec && this.spec.speech === this.pendSpeech && this.spec.n <= this.frames.length) {
      // read at the pause and nothing said since: that reading is the last piece
      this.parts.push(this.spec.text);
      this.frames = [];
      this.pendLen = this.pendSpeech = 0;
    } else {
      if (this.rest.length) { const f = new Float32Array(FRAME); f.set(this.rest); this.frames.push({ f, rms: 0, speech: false }); this.rest = new Float32Array(0); }
      this.cut();
    }
    await this.chain;
    return this.text();
  }
}

async function startRec({ handsFree = false } = {}) {
  if (st.rec || st.working) return;
  stopSpeaking();
  if (hooks?.busy?.()) { toast("Wait for the answer to finish, or stop it first."); return; }
  if (nativeStream()) {
    st.rec = new Talk({ handsFree, native: true });
    try { bridge().recordStream(); } catch (e) { st.rec = null; toast(`The phone couldn't record: ${e.message || e}`, { error: true }); }
    tickStart();
    return draw();
  }
  if (nativeRec()) {
    // phone app 0.2.1 or older: it records the whole thing itself (at most 2 minutes, and it stops at the first pause)
    st.rec = { native: true, whole: true, t0: performance.now(), level: 0, heard: true, handsFree };
    try { bridge().recordStart(handsFree ? "1" : ""); } catch (e) { st.rec = null; toast(`The phone couldn't record: ${e.message || e}`, { error: true }); }
    if (!st.oldAppTold) { st.oldAppTold = true; toast("Install the new phone app (0.2.2) to talk for as long as you like without being cut off.", { ms: 8000 }); }
    tickStart();
    return draw();
  }
  if (!navigator.mediaDevices?.getUserMedia) {
    // a phone browser on http://192.168…: the microphone is only allowed on https, so use the phone's recorder
    if (handsFree) { endConversation(); toast("Conversation mode needs the phone app, https, or this PC itself. Recording once instead."); }
    $("#file-audio")?.click();
    return;
  }
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 } });
  } catch (e) {
    endConversation();
    const why = e.name === "NotAllowedError" ? "The microphone is blocked for this page. Allow it in the browser's site settings (the icon left of the address)."
      : e.name === "NotFoundError" ? "No microphone was found." : `The microphone didn't start: ${e.message}`;
    toast(why, { error: true });
    return;
  }
  const AC = window.AudioContext || window.webkitAudioContext;
  let ctx;
  try { ctx = new AC({ sampleRate: SR }); } catch { ctx = new AC(); }
  const src = ctx.createMediaStreamSource(stream);
  const proc = ctx.createScriptProcessor(4096, 1, 1);
  const talk = st.rec = new Talk({ handsFree });
  Object.assign(talk, { stream, ctx, src, proc });
  proc.onaudioprocess = (e) => { if (st.rec === talk) talk.feed(resample(new Float32Array(e.inputBuffer.getChannelData(0)), ctx.sampleRate, SR)); };
  src.connect(proc);
  proc.connect(ctx.destination); // needed for the processor to run; it outputs silence
  tickStart();
  draw();
}

function tickStart() {
  clearInterval(st.tick);
  st.tick = setInterval(() => { if (st.rec) draw(); else clearInterval(st.tick); }, 200);
}

function stopCapture(t) {
  try { t.proc.disconnect(); t.src.disconnect(); } catch { /* already gone */ }
  t.stream.getTracks().forEach((x) => x.stop());
  t.ctx.close().catch(() => {});
}

async function stopRec(send) {
  const t = st.rec;
  if (!t) return;
  st.rec = null;
  clearInterval(st.tick);
  if (t.whole) {
    // old phone app: it sends the WAV itself (onNativeAudio)
    try { send ? bridge().recordStop() : bridge().recordCancel?.(); } catch { /* the phone app went away */ }
    if (send) st.working = true;
    return draw();
  }
  if (t.native) { try { send ? bridge().recordStop() : bridge().recordCancel?.(); } catch { /* gone */ } }
  else stopCapture(t);
  if (!send) { t.cancelled = true; t.done = true; return draw(); }
  if (!t.heard && performance.now() - t.t0 < 1200 && !t.parts.length) { draw(); toast("That was too short: tap the mic, talk, then tap again."); return; }
  await deliver(t);
}

/** Wait for every piece, then put the words in the message box (and send them when that's wanted). */
async function deliver(t) {
  st.working = true;
  st.talk = t;
  draw();
  const text = await t.finish();
  st.working = false;
  st.talk = null;
  draw();
  if (t.failed && t.failed.code === "voice_off") return voiceError(t.failed);
  if (!text) {
    if (t.failed) return voiceError(t.failed);
    toast("Didn't catch any words. Try again, a little closer to the mic.");
    if (st.convo) startRec({ handsFree: true });
    return;
  }
  if (t.failed) {
    // never send a message with a hole in it: what came through goes in the box to check, the person decides
    endConversation();
    hooks.text(text, false);
    toast(`Part of what you said couldn't be turned into text (${t.failed.message}). The rest is in the message box: check it, then send.`, { error: true, ms: 12000 });
    return;
  }
  hooks.text(text, st.convo || vp().autoSend);
}

function voiceError(e) {
  endConversation();
  draw();
  const msg = e.code === "voice_off" || e.status === 404
    ? (app.status?.auth?.user?.role === "admin" ? "Voice isn't set up on the AI PC yet: Settings → Voice → Set up voice." : "Voice isn't set up on the AI PC yet. Ask its owner to set it up (Settings → Voice).")
    : `Couldn't turn the recording into text: ${e.message}`;
  toast(msg, { error: true });
}

/** A recording from the phone's own recorder app (or any audio file): decoded here, then sent in pieces. */
async function fromFile(f) {
  st.working = true;
  draw();
  let mono, rate;
  try {
    const buf = await f.arrayBuffer();
    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    const audio = await ctx.decodeAudioData(buf);
    ctx.close().catch(() => {});
    mono = new Float32Array(audio.length);
    rate = audio.sampleRate;
    for (let ch = 0; ch < audio.numberOfChannels; ch++) {
      const d = audio.getChannelData(ch);
      for (let i = 0; i < d.length; i++) mono[i] += d[i] / audio.numberOfChannels;
    }
  } catch (e) {
    st.working = false;
    draw();
    toast(`Couldn't read that recording (${e.message || e}). Try again, or type instead.`, { error: true });
    return;
  }
  st.working = false;
  await sendSamples(resample(mono, rate, SR));
}

/** A finished recording (a file, or the old phone app's WAV): the same pieces as a live talk, then delivered. */
async function sendSamples(samples) {
  const t = new Talk({ live: false });
  for (let o = 0; o < samples.length; o += SR) { t.feed(samples.subarray(o, o + SR)); t.check(); }
  t.heard = true;
  await deliver(t);
}

/** The old phone app (0.2.1 and earlier) finished recording: base64 WAV. */
async function onNativeAudio(b64) {
  st.rec = null;
  st.working = false;
  try { await sendSamples(pcm16(atob(b64), 44)); } catch (e) { st.working = false; draw(); toast(`Couldn't use the recording: ${e.message || e}`, { error: true }); }
}

/** The phone app (0.2.2+) streams the sound as it records: base64 16-bit samples. */
function onNativePcm(b64) {
  const t = st.rec;
  if (t && t.native && !t.whole) t.feed(pcm16(atob(b64), 0));
}

/** The phone's recording stopped by itself (microphone taken by a call, …): use what was said. */
function onNativeEnd() {
  const t = st.rec;
  if (t && t.native && !t.whole && !t.done) stopRec(true);
}

function pcm16(bin, skip) {
  const n = Math.floor((bin.length - skip) / 2), out = new Float32Array(n);
  for (let i = 0; i < n; i++) {
    let v = bin.charCodeAt(skip + 2 * i) | (bin.charCodeAt(skip + 2 * i + 1) << 8);
    if (v >= 0x8000) v -= 0x10000;
    out[i] = v / 32768;
  }
  return out;
}

function onNativeError(msg) {
  st.rec = null; st.working = false;
  endConversation();
  draw();
  if (msg) toast(msg, { error: true });
}

export function resample(input, from, to) {
  if (from === to) return input;
  const ratio = from / to;
  const out = new Float32Array(Math.floor(input.length / ratio));
  for (let i = 0; i < out.length; i++) {
    // average the source samples this output sample covers (a simple low-pass), linear at the edges
    const a = i * ratio, b = a + ratio;
    let s = 0, n = 0;
    for (let j = Math.floor(a); j < Math.min(input.length, Math.ceil(b)); j++) { s += input[j]; n++; }
    out[i] = n ? s / n : 0;
  }
  return out;
}

export function wavBlob(samples, rate = 16000) {
  const buf = new ArrayBuffer(44 + samples.length * 2);
  const v = new DataView(buf);
  const w = (o, s) => { for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)); };
  w(0, "RIFF"); v.setUint32(4, 36 + samples.length * 2, true); w(8, "WAVE");
  w(12, "fmt "); v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
  v.setUint32(24, rate, true); v.setUint32(28, rate * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true);
  w(36, "data"); v.setUint32(40, samples.length * 2, true);
  for (let i = 0; i < samples.length; i++) {
    const x = Math.max(-1, Math.min(1, samples[i]));
    v.setInt16(44 + i * 2, x < 0 ? x * 0x8000 : x * 0x7fff, true);
  }
  return new Blob([buf], { type: "audio/wav" });
}

// ---------------------------------------------------------------- conversation mode

function startConversation() {
  st.convo = true;
  draw();
  startRec({ handsFree: true });
}

function endConversation() {
  if (!st.convo) return;
  st.convo = false;
  draw();
}

/** Called by the chat when an answer finished: read the rest aloud when asked to (or in conversation mode). */
export function voiceAnswerDone(chat, m) {
  if (!app || chat !== app.chat) return;
  if (m.error || m.stopped || !m.content) {
    if (rd.m === m) { rd.final = true; rd.queue.length = 0; nextPiece(); }
    if (st.convo && (m.error || m.stopped)) endConversation();
    return;
  }
  if (!(st.convo || vp().speak) || rd.stoppedFor === m) return;
  if (rd.m !== m) startReader(m);
  feedReader(true);
}

/** Called by the chat while an answer is written: read each finished sentence aloud at once, not at the end. */
export function voiceAnswerProgress(chat, m) {
  if (!app || chat !== app.chat || !(st.convo || vp().speak) || rd.stoppedFor === m) return;
  if (rd.m !== m) startReader(m);
  const now = performance.now();
  if (now - rd.at < 200) return;
  rd.at = now;
  feedReader(false);
}

// ---------------------------------------------------------------- reading aloud

// One reader: what was already said, what's queued, and whether the answer is complete.
const rd = { m: null, said: 0, queue: [], busy: false, final: false, at: 0, done: null, stoppedFor: null };

function startReader(m) {
  if (!st.info) load();
  stopSpeaking(true);
  Object.assign(rd, { m, said: 0, queue: [], busy: false, final: false, at: 0, done: null, stoppedFor: null });
}

/** Up to where the text can be read now: the last finished sentence, never into an unfinished code block. */
export function readableEnd(t) {
  const fences = t.match(/```/g) || [];
  if (fences.length % 2) t = t.slice(0, t.lastIndexOf("```"));
  const re = /[.!?…:](["')\]]*)(\s+)|\n\s*\n/g;
  let end = 0, x;
  while ((x = re.exec(t))) end = x.index + x[0].length;
  return end;
}

function feedReader(final) {
  if (!rd.m) return;
  const text = rd.m.content || "";
  if (text.length < rd.said) {
    // a new round started (the model used a tool): finish the last bit of the round before, then start afresh
    const before = speakable((rd.m.rounds?.at(-1)?.content || "").slice(rd.said));
    if (before) rd.queue.push(...pieces(before));
    rd.said = 0;
  }
  const end = final ? text.length : readableEnd(text);
  if (end > rd.said) {
    const chunk = speakable(text.slice(rd.said, end));
    rd.said = end;
    if (chunk) rd.queue.push(...pieces(chunk));
  }
  if (final) rd.final = true;
  nextPiece();
}

function nextPiece() {
  if (rd.busy) return;
  const p = rd.queue.shift();
  if (!p) {
    if (rd.final && rd.m) { rd.m = null; speakDone(); }
    return;
  }
  rd.busy = true;
  if (!st.speaking) { st.speaking = true; draw(); }
  sayOne(p, () => { rd.busy = false; if (st.speaking) nextPiece(); });
  if (pcVoice() && rd.queue[0]) pcAudio(rd.queue[0]);
}

/** Audio for a piece from the AI PC, fetched once (the reader asks ahead for the next piece). */
const pcCache = new Map();
function pcAudio(text) {
  if (!pcCache.has(text)) {
    if (pcCache.size > 8) pcCache.delete(pcCache.keys().next().value);
    const p = app.api.speak(text, Number(vp().rate) || 1);
    p.catch(() => pcCache.delete(text));
    pcCache.set(text, p);
  }
  return pcCache.get(text);
}

/** Read by the AI PC's natural voice; if that fails, this device's voice says it instead. */
function sayOnPc(text, end, fallback) {
  const gen = rd.gen;
  pcAudio(text).then((blob) => {
    pcCache.delete(text);
    if (rd.done !== end || rd.gen !== gen) return; // stopped meanwhile
    const url = URL.createObjectURL(blob);
    const a = new Audio(url);
    const over = () => { URL.revokeObjectURL(url); if (st.audio === a) st.audio = null; end(); };
    a.onended = over;
    a.onerror = over;
    st.audio = a;
    a.play().catch(() => { URL.revokeObjectURL(url); st.audio = null; fallback(); });
  }, (e) => {
    if (rd.done !== end) return;
    if (e?.code === "tts_off") load(true);
    fallback();
  });
}

/** Say one piece; `then` runs when it's over (finished, failed or cut off). */
function sayOne(text, then) {
  let over = false;
  const end = () => { if (!over) { over = true; rd.done = null; then(); } };
  rd.done = end;
  if (pcVoice()) return sayOnPc(text, end, () => sayOnDevice(text, end));
  sayOnDevice(text, end);
}

function sayOnDevice(text, end) {
  if (nativeTts()) {
    try { bridge().speak(text, String(vp().rate || 1)); } catch { end(); }
    return;
  }
  const synth = window.speechSynthesis;
  if (!synth) return end();
  const u = new SpeechSynthesisUtterance(text);
  const voice = pickVoice();
  if (voice) { u.voice = voice; u.lang = voice.lang; } else if (vp().lang !== "auto") u.lang = vp().lang;
  u.rate = Math.max(0.5, Math.min(2, Number(vp().rate) || 1));
  u.onend = end;
  u.onerror = end;
  st.utter = [u]; // keeps it from being garbage-collected mid-sentence (a Chrome quirk)
  synth.speak(u);
}

/** The phone app finished saying a piece. */
function onSpeakDone() { rd.done ? rd.done() : speakDone(); }

/** Markdown turned into something worth hearing: no code, no symbols, links read by their text. */
export function speakable(md) {
  return String(md || "")
    .replace(/```[\s\S]*?```/g, " (code shown on screen) ")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/!\[[^\]]*\]\([^)]*\)/g, "")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/https?:\/\/\S+/g, "a link")
    .replace(/^\s{0,3}#{1,6}\s*/gm, "")
    .replace(/^\s*[-*+]\s+/gm, "")
    .replace(/^\s*\|?[-:\s|]+\|?\s*$/gm, "")
    .replace(/\|/g, ", ")
    .replace(/[*_~>#]+/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

/** Pieces of up to ~220 characters, cut at sentence ends (some voices stop on long texts). */
export function pieces(text, max = 220) {
  const out = [];
  let cur = "";
  for (const s of text.match(/[^.!?;:]+[.!?;:]*\s*/g) || [text]) {
    if ((cur + s).length > max && cur) { out.push(cur.trim()); cur = ""; }
    if (s.length > max) { for (let i = 0; i < s.length; i += max) out.push(s.slice(i, i + max).trim()); continue; }
    cur += s;
  }
  if (cur.trim()) out.push(cur.trim());
  return out.filter(Boolean);
}

/**
 * The voice: the person's choice, else the most natural one this device has ON the device. Voices that need the
 * internet (Chrome's "Google …", Edge's "… Online (Natural)") would send every answer to Google or Microsoft, so
 * they're only used when the person picks one themselves.
 */
export function voiceScore(v, lang) {
  if (!v.localService) return -1;
  const n = v.name.toLowerCase();
  let s = 0;
  if (/natural|neural|enhanced|premium|siri|wavenet|studio/.test(n)) s += 50;
  if (/compact|espeak|robot|zira|david|mark|hazel/.test(n)) s -= 20;
  const want = (lang && lang !== "auto" ? lang : navigator.language || "en").toLowerCase();
  const vl = (v.lang || "").toLowerCase().replace("_", "-");
  if (vl === want) s += 20; else if (vl.split("-")[0] === want.split("-")[0]) s += 10; else s -= 100;
  if (v.default) s += 5;
  return s;
}

function pickVoice() {
  const all = window.speechSynthesis?.getVoices() || [];
  const want = vp().voice;
  const chosen = all.find((v) => v.voiceURI === want);
  if (chosen) return chosen;
  let best = null, bestScore = 0;
  for (const v of all) { const s = voiceScore(v, vp().lang); if (s > bestScore) { best = v; bestScore = s; } }
  return best;
}

/** Read one text aloud now (the speaker button under an answer). */
export function speak(md) {
  startReader({ content: md });
  feedReader(true);
}

function speakDone() {
  if (!st.speaking) return;
  st.speaking = false;
  st.utter = [];
  draw();
  if (st.convo) setTimeout(() => { if (st.convo && !st.rec) startRec({ handsFree: true }); }, 300);
}

export function stopSpeaking(quiet = false) {
  const was = st.speaking;
  if (rd.m) rd.stoppedFor = rd.m; // the rest of this answer stays quiet
  Object.assign(rd, { m: null, queue: [], busy: false, final: false, done: null, gen: (rd.gen || 0) + 1 });
  st.speaking = false;
  st.utter = [];
  if (st.audio) { try { st.audio.pause(); } catch { /* gone */ } st.audio = null; }
  pcCache.clear();
  try { window.speechSynthesis?.cancel(); } catch { /* nothing playing */ }
  try { if (nativeTts()) bridge().stopSpeaking?.(); } catch { /* old app */ }
  if (was && !quiet) draw();
}

export const isSpeaking = () => st.speaking;

// ---------------------------------------------------------------- Settings → Voice

async function load(force = false) {
  if (!force && Date.now() - st.at < 4000) return;
  st.at = Date.now();
  try { st.info = await app.api.voiceInfo(); st.error = ""; } catch (e) {
    st.info = null;
    st.error = e.status === 404 ? "The AI PC's app is too old for voice: update it there first." : e.message;
  }
  refresh?.();
}

export function voiceSummary() {
  const v = vp();
  const bits = [st.info ? (st.info.ready ? "Ready" : "Not set up yet") : "Talk with your voice"];
  if (v.speak) bits.push("reads answers aloud");
  return bits.join(" · ");
}

export function voiceSect(sect, hint) {
  load();
  const i = st.info;
  const v = vp();
  const job = i?.setup;
  if (job?.state === "running") setTimeout(() => load(true), 1000);
  const kids = [hint("Tap the mic in the message bar to talk with the assistant: you talk, it answers out loud, then it listens "
    + "again. Hold the mic (or right-click) to record just one message instead. Your voice is turned into text on the AI PC with whisper.cpp, so it never "
    + "leaves your network, and the recording isn't kept. Answers are read by the AI PC's natural voice when it's set up, otherwise by this device's own voice.")];
  if (!i) kids.push(hint(st.error || "Loading…"));
  else {
    const fmtMB = (b) => `${Math.round(b / 1e6)} MB`;
    kids.push(h("dl.kv", {},
      h("dt", {}, "On the AI PC"), h("dd", {}, i.ready ? `Ready · ${i.models.find((m) => m.name === i.model)?.label || i.model} · ${i.threads} CPU threads`
        : i.engine ? "The speech model isn't downloaded yet" : "Not set up yet"),
      h("dt", {}, "This device"), h("dd", {}, [canTalk() ? "microphone ✓" : "records with the phone's recorder app (no mic on http)",
        canSpeak() ? "can read aloud ✓" : "can't read aloud"].join(" · "))));
    if (job?.state === "running") {
      const pct = job.total ? Math.round((job.done / job.total) * 100) : 0;
      kids.push(h("div.field", {}, h("div.lab", {}, job.step === "engine" ? "Downloading whisper.cpp…" : `Downloading the speech model… ${pct}%`),
        h("progress", { max: 100, value: pct }),
        i.can_edit ? h("div.row", {}, h("button.btn.small", { type: "button", onclick: () => act({ action: "cancel" }) }, "Stop")) : null));
    } else if (job?.state === "error") kids.push(h("p.hint.err", {}, `Setup failed: ${job.error}`));
    if (i.can_edit) {
      kids.push(h("div.field", {}, h("div.lab", {}, i.ready ? "Speech model" : "Set up voice"),
        h("div.voice-models", {}, i.models.map((m) => h("div.voice-model", {},
          h("div", {}, h("b", {}, m.label), h("small", {}, m.note)),
          m.have ? (m.name === i.model ? h("span.chip", {}, "in use") : h("button.btn.small", { type: "button", onclick: () => act({ model: m.name }) }, "Use"))
            : h("button.btn.small.primary", { type: "button", disabled: job?.state === "running",
              onclick: () => act({ action: "setup", model: m.name }) }, icon("i-download"), i.engine ? "Download" : "Set up")))),
        h("p.hint", {}, "Downloads whisper.cpp from its GitHub release and the model from Hugging Face, both checked against their published SHA-256. "
          + "It runs on the CPU, so it doesn't take graphics memory from the chat model.")));
    } else if (!i.ready) kids.push(hint("The owner can set it up in Settings → Voice on the AI PC itself."));
  }
  const langs = (i?.languages || Object.keys(LANG_NAMES));
  kids.push(
    h("div.field", {}, h("div.lab", {}, "Language you speak"), h("select", { "aria-label": "Language you speak", onchange: (e) => setVp({ lang: e.target.value }) },
      langs.map((l) => h("option", { value: l, selected: v.lang === l }, LANG_NAMES[l] || l)))),
    h("div.field", {}, h("div.lab", {}, "Tapping the mic"), h("select", { "aria-label": "Tapping the mic", onchange: (e) => setVp({ mode: e.target.value }) },
      h("option", { value: "conversation", selected: v.mode === "conversation" }, "Starts a conversation (hands-free)"),
      h("option", { value: "once", selected: v.mode === "once" }, "Records one message")),
      h("p.hint", {}, v.mode === "conversation"
        ? (liveMic() ? "You talk, it answers out loud, then it listens again. It ends when you stay quiet for a few seconds, tap End conversation, or press Esc."
          : "This browser can't keep the microphone open on this address (http), so here a tap records one message with your phone's recorder. The phone app and the AI PC itself do conversations.")
        : "Tap, talk, tap again to send. Hold the mic (or right-click) for a conversation.")),
    h("div.field", {}, h("div.lab", {}, "When it answers"), h("select", { "aria-label": "When it answers", onchange: (e) => setVp({ wait: e.target.value }) },
      h("option", { value: "quick", selected: v.wait === "quick" }, "Quickly, after a short pause"),
      h("option", { value: "normal", selected: v.wait === "normal" }, "After a normal pause"),
      h("option", { value: "patient", selected: v.wait === "patient" }, "Patiently: I pause to think a lot")),
      h("p.hint", {}, "Talk as long as you like: there's no time limit. In a conversation it answers once you pause and what you said "
        + "sounds finished; if you stop mid-sentence (\u201cand\u2026\u201d) it waits a few seconds longer. Tap Send to make it answer at once.")),
    h("label.check", {}, h("input", { type: "checkbox", checked: v.autoSend, onchange: (e) => setVp({ autoSend: e.target.checked }) }),
      h("span", {}, "Send as soon as I stop recording", h("small", {}, "Off: the text goes into the message box, so you can fix it before sending. Conversations always send."))),
    canSpeak() ? h("label.check", {}, h("input", { type: "checkbox", checked: v.speak, onchange: (e) => setVp({ speak: e.target.checked }) }),
      h("span", {}, "Read answers aloud", h("small", {}, "Always, not only in conversation mode. Code is skipped."))) : null);
  if (i?.tts) {
    const t = i.tts;
    const job2 = job?.model === "tts" ? job : null;
    kids.push(h("div.field", {}, h("div.lab", {}, "Natural voice on the AI PC"),
      t.ready
        ? h("label.check", {}, h("input", { type: "checkbox", checked: v.pcVoice !== false, onchange: (e) => setVp({ pcVoice: e.target.checked }) }),
          h("span", {}, `Read answers with the AI PC's natural voice (${t.voices.find((x) => x.name === t.voice)?.label || t.voice})`,
            h("small", {}, "Made on the AI PC with Piper, so the text stays on your network. Off: this device's own voice reads.")))
        : job2?.state === "running" ? h("p.hint", {}, `Downloading the natural voice… ${job2.total ? Math.round(job2.done / job2.total * 100) : 0}%`)
          : i.can_edit && t.available ? h("div.row", {}, h("button.btn.small.primary", { type: "button", disabled: job?.state === "running",
            onclick: () => act({ action: "setup", model: "tts" }) }, icon("i-download"), `Set up (${Math.round(t.voices[0].size / 1e6)} MB)`),
            h("small", {}, "Piper from its GitHub release and a voice from Hugging Face, both checked against pinned SHA-256."))
            : hint("Not set up. The owner can add it in Settings → Voice on the AI PC.")));
  }
  if (window.speechSynthesis && !nativeTts()) {
    const voices = window.speechSynthesis.getVoices();
    if (!voices.length) window.speechSynthesis.onvoiceschanged = () => refresh?.();
    kids.push(h("div.field", {}, h("div.lab", {}, "Voice"),
      h("select", { "aria-label": "Voice", onchange: (e) => setVp({ voice: e.target.value }) },
        h("option", { value: "", selected: !v.voice }, "This device's default"),
        voices.map((x) => h("option", { value: x.voiceURI, selected: v.voice === x.voiceURI }, `${x.name} (${x.lang})${x.localService ? "" : " · online"}`))),
      voices.some((x) => !x.localService) ? h("p.hint", {}, "Voices marked \"online\" are your browser maker's: the answer text goes to them to be spoken. The others stay on this device.") : null));
  }
  if (canSpeak()) {
    kids.push(h("div.field", {}, h("div.lab", {}, `Speed ${Number(v.rate || 1).toFixed(1)}×`),
      h("div.row", {}, h("input", { type: "range", min: 0.6, max: 1.8, step: 0.1, value: v.rate, "aria-label": "Reading speed",
        onchange: (e) => setVp({ rate: +e.target.value }) }),
      h("button.btn.small", { type: "button", onclick: () => speak("Hi! This is how I sound when I read an answer aloud.") }, icon("i-speaker"), "Try it"))));
  }
  return sect("Voice", ...kids.filter(Boolean));
}

async function act(body) {
  try { st.info = await app.api.voiceSettings(body); } catch (e) { toast(e.message, { error: true }); }
  st.at = Date.now();
  refresh?.();
}
