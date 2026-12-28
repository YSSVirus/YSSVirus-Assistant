// Talks to the gateway. Every network call in the app goes through here, so the same UI can run
// from the gateway itself, from another device on the LAN, or later bundled inside an Android app
// (set a server address + token in Settings → Connection).

import { busyStart, busyLabel } from "./busy.js";

export class ApiError extends Error {
  constructor(status, code, message, info = null) {
    super(message || code || `HTTP ${status}`);
    this.status = status;
    this.code = code || `http_${status}`;
    this.info = info;             // the engine's error object, e.g. {type, n_prompt_tokens, n_ctx} when the chat didn't fit
  }
}

export class Api {
  constructor({ base = "", token = "" } = {}) {
    this.base = base.replace(/\/+$/, "");
    this.token = token;
    this.demo = false;
    // this one page, so the server can tell two tabs apart (who holds the model, whose switch waits)
    this.page = [...crypto.getRandomValues(new Uint8Array(12))].map((b) => b.toString(16).padStart(2, "0")).join("");
  }

  headers(json = true) {
    const h = { "X-Page": this.page };
    if (json) h["Content-Type"] = "application/json";
    if (this.token) h.Authorization = `Bearer ${this.token}`;
    return h;
  }

  /** One request; anything slower than a moment is shown to the person (busy.js), whoever asked for it. */
  async req(method, path, body, opts = {}) {
    const end = busyStart(opts.quiet ? "" : busyLabel(method, path));
    try { return await this.request(method, path, body, opts); } finally { end(); }
  }

  async request(method, path, body, { signal, timeout = 30000, text: asText = false, keepalive = false } = {}) {
    const ctrl = new AbortController();
    const timer = timeout ? setTimeout(() => ctrl.abort(new DOMException("timeout", "TimeoutError")), timeout) : 0;
    const onAbort = () => ctrl.abort(signal.reason);
    signal?.addEventListener("abort", onAbort, { once: true });
    let res;
    try {
      res = await fetch(this.base + path, {
        method, headers: this.headers(body !== undefined), credentials: "include", signal: ctrl.signal, keepalive,
        body: body === undefined ? undefined : JSON.stringify(body),
      });
    } catch (e) {
      if (e.name === "AbortError" && signal?.aborted) throw e;
      throw new ApiError(0, e.name === "TimeoutError" || ctrl.signal.reason?.name === "TimeoutError" ? "timeout" : "offline",
        "Can't reach the server");
    } finally {
      clearTimeout(timer);
      signal?.removeEventListener("abort", onAbort);
    }
    if (!res.ok) {
      const err = await toError(res);
      if (TOOL_CUT.test(err.message)) return { timings: null, usage: null, finish: null, toolCalls: [], cut: err.message };
      throw err;
    }
    const text = await res.text();
    if (asText) return text;
    return text ? JSON.parse(text) : null;
  }

  /** A real file from text (makefile.py): {name, text, pictures, paper} → its bytes. */
  async makeFile(body) {
    const end = busyStart("Making the file");
    try {
      const res = await fetch(`${this.base}/api/makefile`, { method: "POST", headers: this.headers(), credentials: "include", body: JSON.stringify(body), signal: AbortSignal.timeout(150000) })
        .catch((e) => { throw new ApiError(0, "offline", e.name === "TimeoutError" ? "Making the file took too long" : "Can't reach the server"); });
      if (!res.ok) throw await toError(res);
      return await res.arrayBuffer();
    } finally { end(); }
  }
  /** What a spreadsheet's text shows, formulas worked out: [{name, count, rows}]. */
  async sheetView(text) { return (await this.req("POST", "/api/makefile", { name: "x.xlsx", text, view: true }, { quiet: true })).sheets; }

  /** `switchId`: also how that queued switch goes or ended (.switch), whoever else is waiting. */
  status({ switchId, ...opts } = {}) {
    return this.req("GET", "/api/status" + (switchId ? `?switch=${encodeURIComponent(switchId)}` : ""), undefined, { timeout: 8000, ...opts });
  }
  profiles() { return this.req("GET", "/api/profiles"); }
  /** {wait: true, step: true, run_id?} → {waiting, id}: queued until nothing else uses the model; follow it with
   *  status({switchId: id}).switch. step: for a step of an answer that beats (answering.js; no reload needed = go on
   *  at once). restore: true at the end of a chain: put this profile back, also when the page is gone by then. */
  switchProfile(name, opts = {}) { return this.req("POST", "/api/profile", { name, ...opts }); }
  /** → {reload, why}: would this switch load a model, and what would it wait for now (null = nothing)? Changes nothing. */
  checkSwitch(name) { return this.req("POST", "/api/profile", { name, check: true }, { timeout: 8000 }); }
  cancelSwitch(id) { return this.req("DELETE", "/api/profile" + (id ? `?id=${encodeURIComponent(id)}` : "")); }
  /** Admins: apply a waiting change (status().switch_queue) now. Without confirm, an error "interrupts" says what it cuts off. */
  applySwitchNow(id, confirm = false) { return this.req("POST", "/api/profile", { now: id, confirm }); }
  /** This page works on an answer (true, again every 20 s) or is done with it (false): see answering.js. */
  answering(on, opts) { return this.req("POST", "/api/answering", { on }, { timeout: 10000, ...opts }); }
  loraList() { return this.req("GET", "/lora-adapters"); }
  setLora(list) { return this.req("POST", "/api/lora", list); }
  /** {username, password} → {ok} or {mfa, ticket}; {ticket, code}; or a sign-in token string. */
  login(x) { return this.req("POST", "/api/login", typeof x === "string" ? { token: x } : x); }
  account(body) { return body ? this.req("POST", "/api/account", body) : this.req("GET", "/api/account"); }
  users(body) { return body ? this.req("POST", "/api/users", body) : this.req("GET", "/api/users"); }
  server() { return this.req("GET", "/api/server"); }
  /** {action: "unload"|"load"|"idle"|"share"|"shortcuts"|"shutdown", ...} */
  serverAction(body) { return this.req("POST", "/api/server", body, { timeout: 60000 }); }
  /** How much of the PC the model may use: {do: "view"|"use"|"save"|"new"|"rename"|"delete"|"reset"|"auto"|"cancel", ...}. */
  resources(body, opts) { return this.req("POST", "/api/server", { action: "resources", ...body }, { timeout: 60000, ...opts }); }
  logout() { return this.req("POST", "/api/logout", {}); }
  listChats(q = "") { return this.req("GET", "/api/chats" + (q ? `?q=${encodeURIComponent(q)}` : "")); }
  getChat(id) { return this.req("GET", `/api/chats/${id}`); }
  putChat(chat) { return this.req("PUT", `/api/chats/${chat.id}`, chat, { timeout: 60000 }); }
  // answers that run on the AI PC (keep going when this device sleeps)
  runStart(body) { return this.req("POST", "/api/runs", body); }
  runsFor(chatId) { return this.req("GET", `/api/runs?chat=${encodeURIComponent(chatId)}`); }
  runGet(id) { return this.req("GET", `/api/runs/${id}`, undefined, { timeout: 15000 }); }
  runStop(id) { return this.req("POST", `/api/runs/${id}/stop`, {}); }
  runAnswer(id, askId, answer) { return this.req("POST", `/api/runs/${id}/answer`, { ask_id: askId, answer }); }
  runSteer(id, text) { return this.req("POST", `/api/runs/${id}/steer`, { text }); }
  runClaim(id, code) { return this.req("POST", `/api/runs/${id}/claim`, { code }); }
  runJob(id) { return this.req("GET", `/api/runs/${id}/job`); }
  runBeat(id, body) { return this.req("POST", `/api/runs/${id}/beat`, body, { timeout: 15000 }); }
  runDone(id, body) { return this.req("POST", `/api/runs/${id}/done`, body); }
  deleteChat(id) { return this.req("DELETE", `/api/chats/${id}`); }
  importChats(list) { return this.req("POST", "/api/chats/import", list, { timeout: 120000 }); }
  exportChats() { return this.req("GET", "/api/chats/export", undefined, { timeout: 120000 }); }
  /** What tools this person may use here (and on the AI PC, when this PC uses another one's AI). */
  tools() { return this.req("GET", "/api/tools", undefined, { timeout: 15000 }); }
  /** {name, args, approved, run_id, target: "here"|"ai_pc"} → {ok, output, truncated, exit_code?, ms, host} */
  runTool(body, { signal, timeout = 0 } = {}) { return this.req("POST", "/api/tools/run", body, { signal, timeout }); }
  viewFiles(what, target = "here") { return this.req("POST", "/api/tools/view", { ...what, target }, { timeout: 20000 }); } // what: {path} or {cad: id} -> {show, files, count, folder}
  checkTool(body) { return this.req("POST", "/api/tools/check", body, { timeout: 15000 }); }
  cancelTool(runId, target) { return this.req("POST", "/api/tools/cancel", { run_id: runId, target }, { timeout: 15000 }); }
  /** The answer is over: the files its sandbox runs shared go. */
  dropBox(chat, answer, target) { return this.req("POST", "/api/tools/cancel", { chat_id: chat, answer, target }, { timeout: 15000 }); }
  toolsAccess(body) { return this.req("POST", "/api/tools/access", body, { timeout: 15000 }); }
  // the live browser (livebrowser.py has the shapes): look, act, settings
  live({ chat, since = 0, target = "here" }, { signal } = {}) {
    const q = new URLSearchParams({ chat, since: String(since), ...(target === "ai_pc" ? { on: target } : {}) });
    return this.req("GET", "/api/tools/live?" + q, undefined, { signal, timeout: 15000 });
  }
  liveAction(body) { return this.req("POST", "/api/tools/live", body, { timeout: 60000 }); }
  liveSettings(on = "here") { return this.req("GET", "/api/tools/live/settings" + (on === "ai_pc" ? "?on=ai_pc" : ""), undefined, { timeout: 15000 }); }
  liveSettingsSave(body) { return this.req("POST", "/api/tools/live/settings", body, { timeout: 15000 }); }
  library() { return this.req("GET", "/api/tools/library", undefined, { timeout: 30000 }); }
  libraryAct(body) { return this.req("POST", "/api/tools/library", body, { timeout: 60000 }); }
  config() { return this.req("GET", "/api/config"); }
  configAction(body) { return this.req("POST", "/api/config", body, { timeout: 60000 }); }
  // chains of AI steps, calling other AIs, the prompt helper (settings/chains.js, steps.js, improve.js)
  chains() { return this.req("GET", "/api/chains"); }
  /** {action: "save"|"delete"|"calls"|"improve"|"restore_ready", version, ...} → the new state; a stale version throws
   *  code "stale" with the current state in .info.current */
  chainsAction(body) { return this.req("POST", "/api/chains", body); }
  toolsCustom() { return this.req("GET", "/api/tools/custom", undefined, { timeout: 15000 }); }
  toolsCustomExport() { return this.req("GET", "/api/tools/custom?export=1", undefined, { timeout: 15000, text: true }); }
  toolsCustomAction(body) { return this.req("POST", "/api/tools/custom", body, { timeout: 15000 }); }
  logsInfo() { return this.req("GET", "/api/logs"); }
  // long-term memory (the signed-in person's own)
  memoryInfo() { return this.req("GET", "/api/memory"); }
  // Gmail (the signed-in person's own connection and access level)
  gmail() { return this.req("GET", "/api/gmail", undefined, { timeout: 15000 }); }
  gmailAction(body) { return this.req("POST", "/api/gmail", body, { timeout: 30000 }); }
  memorySearch(body) { return this.req("POST", "/api/memory/search", body); }
  templates() { return this.req("GET", "/api/templates", undefined, { timeout: 15000 }); }
  templatesAction(body) { return this.req("POST", "/api/templates", body, { timeout: 15000 }); }
  network() { return this.req("GET", "/api/network", undefined, { timeout: 60000 }); }
  words(q = "") { return this.req("GET", `/api/words${q ? `?q=${encodeURIComponent(q)}` : ""}`, undefined, { timeout: 15000 }); }
  /** {action: add | known | import | export | remove, ...}: wordstore.py */
  wordsAction(body) { return this.req("POST", "/api/words", body, { timeout: 60000, quiet: body.action === "known" }); }
  wordsFor(body, signal) { return this.req("POST", "/api/words/for", body, { timeout: 6000, signal }); }
  projects() { return this.req("GET", "/api/projects", undefined, { timeout: 15000 }); }
  projectsAction(body) { return this.req("POST", "/api/projects", body, { timeout: 15000 }); }
  projectFor(body, signal) { return this.req("POST", "/api/projects/for", body, { timeout: 6000, signal }); }
  memoryRecall(body, signal) { return this.req("POST", "/api/memory/recall", body, { timeout: 2500, signal }); }
  memoryForget(body) { return this.req("POST", "/api/memory/forget", body, { timeout: 60000 }); }
  memoryForgetChat(chat) { return this.req("POST", "/api/memory/forget_chat", { chat }); }
  memorySettings(body) { return this.req("POST", "/api/memory/settings", body); }
  memoryRebuild() { return this.req("POST", "/api/memory/rebuild", {}); }
  memoryUnforget() { return this.req("POST", "/api/memory/unforget", {}); }
  // phone notifications (ntfy) when an answer finishes
  notifyInfo() { return this.req("GET", "/api/notify"); }
  voiceInfo() { return this.req("GET", "/api/voice"); }
  voiceSettings(body) { return this.req("POST", "/api/voice", body); }

  /** A recording (16 kHz mono WAV) turned into text on the AI PC: {text, seconds, ms}. */
  /** context: what was said just before (a long talk goes in pieces); sent in a header, never in the address. */
  async transcribe(blob, lang = "auto", context = "") {
    let res;
    const ctx = context ? { "X-Voice-Context": encodeURIComponent(context.slice(-400)) } : {};
    try {
      res = await fetch(`${this.base}/api/voice/transcribe?lang=${encodeURIComponent(lang)}`, {
        method: "POST", headers: { ...this.headers(false), "Content-Type": "audio/wav", ...ctx }, credentials: "include", body: blob,
      });
    } catch { throw new ApiError(0, "offline", "Can't reach the server"); }
    if (!res.ok) throw await toError(res);
    return res.json();
  }
  /** Text read aloud by the natural voice on the AI PC (Piper): a WAV blob. */
  async speak(text, rate = 1) {
    let res;
    try {
      res = await fetch(`${this.base}/api/voice/speak`, {
        method: "POST", headers: { ...this.headers(false), "Content-Type": "application/json" }, credentials: "include",
        body: JSON.stringify({ text, rate }),
      });
    } catch { throw new ApiError(0, "offline", "Can't reach the server"); }
    if (!res.ok) throw await toError(res);
    return res.blob();
  }
  notifySettings(body) { return this.req("POST", "/api/notify", body); }
  notifyTest() { return this.req("POST", "/api/notify/test", {}, { timeout: 15000 }); }
  notifyDone(body) { return this.req("POST", "/api/notify/done", body, { timeout: 5000 }); }
  // tools on a timer (Settings → Schedules)
  schedules() { return this.req("GET", "/api/schedules"); }
  scheduleResults(id) { return this.req("GET", `/api/schedules?results=${encodeURIComponent(id)}`); }
  scheduleAction(body) { return this.req("POST", "/api/schedules", body, { timeout: 700000 }); }
  activity({ kind = "", on = "here" } = {}) {
    const q = new URLSearchParams({ ...(kind ? { kind } : {}), ...(on === "ai_pc" ? { on } : {}), limit: "300" });
    return this.req("GET", "/api/logs/activity?" + q);
  }
  logSettings(body) { return this.req("POST", "/api/logs/settings", body); }
  /** The conversation log as JSON lines (yours; everyone's for an admin with all=true). */
  chatLog(all = false) { return this.req("GET", "/api/logs/chats" + (all ? "?all=1" : ""), undefined, { timeout: 120000, text: true }); }
  toolsLog(on = "here") { return this.req("GET", "/api/tools/log" + (on === "ai_pc" ? "?on=ai_pc" : "")); }

  /** One-shot (non-streaming) chat completion; used for chat titles. */
  complete(body, opts) {
    return this.req("POST", "/v1/chat/completions", { ...body, stream: false }, { timeout: 120000, ...opts });
  }

  /**
   * Streaming chat completion. Calls onDelta({reasoning, content, tool}) per chunk; `tool` is the action being
   * written so far ({name, arguments}, arguments still unfinished JSON), so the page can show its progress.
   * Resolves with {timings, usage, finish, toolCalls, cut}: the model's tool calls, put back together from
   * their streamed pieces ([{id, name, arguments}], arguments as a JSON string). `cut` is the engine's message
   * when it couldn't read a tool call because it was cut off (too long for the room left): the chat then asks
   * the model to split it up instead of failing. Abort with the signal: the gateway then closes the
   * engine connection, which stops generation.
   * onProgress, if given, is called with {reading: {total, cache, processed, ms}} while the engine reads the
   * prompt, and with {timings} (prompt_n, cache_n, predicted_n so far) as the answer streams, so the page can
   * show the model's memory filling live. onWords gets the chances of the words, when the request asks for `logprobs`. Engines without these options simply send neither.
   */
  async chatStream(body, { signal, onDelta, onProgress, onWords }) {
    let res;
    try {
      res = await fetch(this.base + "/v1/chat/completions", {
        method: "POST", headers: this.headers(), credentials: "include", signal,
        body: JSON.stringify({ ...body, stream: true, timings_per_token: true, return_progress: true }),
      });
    } catch (e) {
      if (e.name === "AbortError") throw e;
      throw new ApiError(0, "offline", "Can't reach the server");
    }
    if (!res.ok) {
      const err = await toError(res);
      if (TOOL_CUT.test(err.message)) return { timings: null, usage: null, finish: null, toolCalls: [], cut: err.message };
      throw err;
    }
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = "", timings = null, usage = null, finish = null, cut = null, got = false;
    const calls = [];
    const handle = (line) => {
      if (line.startsWith("error:")) line = `data: {"error": ${line.slice(6).trim() || "{}"}}`; // older engines' error event
      if (!line.startsWith("data:")) return;
      const data = line.slice(5).trim();
      if (!data || data === "[DONE]") return;
      let j;
      try { j = JSON.parse(data); } catch { return; }
      if (j.error) {
        const msg = j.error.message || String(j.error);
        if (TOOL_CUT.test(msg)) { cut = msg; return; }
        // the engine was loaded again under this answer: nothing was written yet, so it is simply asked again
        if (j.error.type === "engine_restarted" && !got) throw new ApiError(503, "engine_loading", msg);
        throw new ApiError(500, "engine_error", msg, typeof j.error === "object" ? j.error : null);
      }
      if (j.prompt_progress) {
        const p = j.prompt_progress;
        onProgress?.({ reading: { total: p.total || 0, cache: p.cache || 0, processed: p.processed || 0, ms: p.time_ms || 0 } });
      }
      if (j.timings) { timings = j.timings; onProgress?.({ timings }); }
      if (j.usage) usage = j.usage;
      const ch = j.choices?.[0];
      if (!ch) return;
      if (ch.finish_reason) finish = ch.finish_reason;
      const d = ch.delta || {};
      got ||= !!(d.reasoning_content || d.content || d.tool_calls?.length);
      if (ch.logprobs?.content?.length) onWords?.(ch.logprobs.content, !!d.reasoning_content);
      if (d.reasoning_content || d.content) onDelta({ reasoning: d.reasoning_content || "", content: d.content || "" });
      for (const t of d.tool_calls || []) {
        const i = t.index ?? calls.length;
        const c = calls[i] ||= { id: "", name: "", arguments: "" };
        if (t.id) c.id = t.id;
        if (t.function?.name) c.name += t.function.name;
        if (t.function?.arguments) c.arguments += t.function.arguments;
        onDelta({ reasoning: "", content: "", tool: c });
      }
    };
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let i;
      while ((i = buf.indexOf("\n")) >= 0) {
        const line = buf.slice(0, i).replace(/\r$/, "");
        buf = buf.slice(i + 1);
        handle(line);
      }
    }
    if (buf) handle(buf.trim());
    const toolCalls = calls.filter((c) => c?.name).map((c, i) => ({ ...c, id: c.id || `call_${Date.now().toString(36)}_${i}` }));
    return { timings, usage, finish, toolCalls, cut };
  }
}

/** llama-server's error when the request is longer than the model's memory (context window). */
export const isOverflow = (e) => e instanceof ApiError
  && (e.info?.type === "exceed_context_size_error" || /exceed|context (size|length|window)|too many tokens|n_ctx/i.test(e.message));

/** llama-server's error for a tool call it couldn't read, e.g. "Failed to parse tool call arguments as JSON". */
export const TOOL_CUT = /parse tool call|tool call arguments/i;

async function toError(res) {
  let code = "", message = "", info = null;
  try {
    const j = await res.json();
    if (j?.error && typeof j.error === "object") info = j.error;
    code = j?.error?.code || j?.error?.type || "";
    message = j?.error?.message || (typeof j?.error === "string" ? j.error : "");
  } catch { /* not JSON */ }
  if (typeof code === "number") code = `http_${code}`;
  return new ApiError(res.status, code, message || res.statusText, info);
}
