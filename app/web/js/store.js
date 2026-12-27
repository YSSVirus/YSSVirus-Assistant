// Chat history. Two places it can live:
//   server  the gateway's data folder: every device sees the same chats (default when available)
//   device  this browser's IndexedDB only
// When a server save fails (offline), the chat waits in a device "outbox" and is retried.

const DB_NAME = "yssvirus-assistant";

function openDb() {
  return new Promise((resolve, reject) => {
    if (!("indexedDB" in self)) return reject(new Error("no IndexedDB"));
    const r = indexedDB.open(DB_NAME, 1);
    r.onupgradeneeded = () => {
      const db = r.result;
      if (!db.objectStoreNames.contains("chats")) db.createObjectStore("chats", { keyPath: "id" });
      if (!db.objectStoreNames.contains("outbox")) db.createObjectStore("outbox", { keyPath: "id" });
    };
    r.onsuccess = () => resolve(r.result);
    r.onerror = () => reject(r.error);
    r.onblocked = () => reject(new Error("IndexedDB blocked"));
  });
}

function tx(db, store, mode, fn) {
  return new Promise((resolve, reject) => {
    const t = db.transaction(store, mode);
    const s = t.objectStore(store);
    let out;
    Promise.resolve(fn(s)).then((v) => { out = v; });
    t.oncomplete = () => resolve(out);
    t.onerror = () => reject(t.error);
    t.onabort = () => reject(t.error);
  });
}

const reqP = (r) => new Promise((res, rej) => { r.onsuccess = () => res(r.result); r.onerror = () => rej(r.error); });

export function summarize(c) {
  return { id: c.id, title: c.title || "New chat", updated: c.updated || 0, created: c.created || 0,
    profile: c.profile, pinned: !!c.pinned, count: (c.messages || []).length };
}

export function matches(c, q) {
  if (!q) return true;
  q = q.toLowerCase();
  if ((c.title || "").toLowerCase().includes(q)) return true;
  return (c.messages || []).some((m) => (typeof m.content === "string" && m.content.toLowerCase().includes(q))
    || (m.attachments || []).some((a) => (a.name || "").toLowerCase().includes(q)));
}

class MemoryBackend {
  constructor() { this.map = new Map(); this.out = new Map(); }
  async all(name = "chats") { return [...(name === "chats" ? this.map : this.out).values()]; }
  async get(id) { return structuredClone(this.map.get(id) || null); }
  async put(c, name = "chats") { (name === "chats" ? this.map : this.out).set(c.id, structuredClone(c)); }
  async del(id, name = "chats") { (name === "chats" ? this.map : this.out).delete(id); }
}

class IdbBackend {
  constructor(db) { this.db = db; }
  all(name = "chats") { return tx(this.db, name, "readonly", (s) => reqP(s.getAll())); }
  get(id) { return tx(this.db, "chats", "readonly", (s) => reqP(s.get(id))).then((v) => v || null); }
  put(c, name = "chats") { return tx(this.db, name, "readwrite", (s) => reqP(s.put(c))); }
  del(id, name = "chats") { return tx(this.db, name, "readwrite", (s) => reqP(s.delete(id))); }
}

/** This browser's own storage (IndexedDB, or memory if the browser refuses). */
export async function openDevice() {
  try {
    return { backend: new IdbBackend(await openDb()), persistent: true };
  } catch {
    return { backend: new MemoryBackend(), persistent: false };
  }
}

export class DeviceStore {
  constructor(backend, persistent) { this.b = backend; this.mode = "device"; this.persistent = persistent; }
  async list(q = "") {
    const all = await this.b.all();
    return all.filter((c) => matches(c, q)).map(summarize).sort((a, b) => b.updated - a.updated);
  }
  get(id) { return this.b.get(id); }
  async put(chat) { await this.b.put(structuredClone(chat)); return { synced: true }; }
  del(id) { return this.b.del(id); }
  all() { return this.b.all(); }
  async clear() { for (const c of await this.b.all()) await this.b.del(c.id); }
  unsynced() { return new Set(); }
  async flush() { return 0; }
}

export class ServerStore {
  constructor(api, backend) {
    this.api = api; this.b = backend; this.mode = "server"; this.pending = new Set();
  }
  async init() {
    for (const c of await this.b.all("outbox")) this.pending.add(c.id);
  }
  async list(q = "") {
    const server = await this.api.listChats(q);
    // chats still waiting to upload are shown from the outbox
    if (this.pending.size) {
      const seen = new Set(server.map((s) => s.id));
      for (const c of await this.b.all("outbox")) {
        if (!seen.has(c.id) && matches(c, q)) server.push(summarize(c));
      }
      server.sort((a, b) => b.updated - a.updated);
    }
    return server;
  }
  async get(id) {
    if (this.pending.has(id)) {
      const local = (await this.b.all("outbox")).find((c) => c.id === id);
      if (local) return local;
    }
    return this.api.getChat(id);
  }
  async put(chat) {
    try {
      await this.api.putChat(chat);
      if (this.pending.delete(chat.id)) await this.b.del(chat.id, "outbox");
      return { synced: true };
    } catch (e) {
      if (e.status && e.status !== 0 && e.status !== 503) throw e;
      await this.b.put(structuredClone(chat), "outbox");
      this.pending.add(chat.id);
      return { synced: false };
    }
  }
  async del(id) {
    if (this.pending.delete(id)) await this.b.del(id, "outbox");
    try { await this.api.deleteChat(id); } catch (e) { if (e.status !== 404) throw e; }
  }
  async all() { return this.api.exportChats(); }
  unsynced() { return this.pending; }
  /** Retry uploads that failed while offline. Returns how many went through. */
  async flush() {
    let n = 0;
    for (const c of await this.b.all("outbox")) {
      try {
        await this.api.putChat(c);
        await this.b.del(c.id, "outbox");
        this.pending.delete(c.id);
        n++;
      } catch { break; }
    }
    return n;
  }
}
