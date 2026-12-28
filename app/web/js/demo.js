// Demo mode: a stand-in for the gateway, so the app can be previewed with no model.
// Turned on by ?demo in the address, or window.DEMO = true (the preview build sets it).
import { ApiError } from "./api.js";

const sleep = (ms, signal) => new Promise((res, rej) => {
  const t = setTimeout(res, ms);
  signal?.addEventListener("abort", () => { clearTimeout(t); rej(new DOMException("stopped", "AbortError")); }, { once: true });
});

const MODELS = {
  "qwen36-35b": { note: "Default. 35B mixture-of-experts, ~3B active per token: strong and still quick on CPU.", quant: "UD-Q4_K_M", context: 16384, downloaded: true, vision: true },
  "qwen36-35b-q6": { note: "The same model at 6-bit: closer to full quality, needs more RAM.", quant: "UD-Q6_K", context: 16384, downloaded: true, vision: true },
  "gpt-oss-20b": { note: "Faster alternative (smaller MoE). Good at tool calls and structured output.", quant: "mxfp4", context: 16384, downloaded: true, vision: false },
  "qwen35-4b": { note: "Small and fast. The base for your own fine-tunes (LoRA) later.", quant: "Q4_K_M", context: 8192, downloaded: true, vision: false },
};
const PROFILES = {
  chat: { model: "qwen36-35b", temperature: 0.7, top_p: 0.8, loras: [], description: "Everyday questions, writing and explanations.",
    system: "You are a helpful, direct assistant running privately on the user's own computer. Be concise; say when you are unsure." },
  code: { model: "qwen36-35b", temperature: 0.2, top_p: 0.9, loras: [], description: "Writing, reviewing and debugging code.",
    system: "You are a senior software engineer. Give working code first, then a short explanation." },
  security: { model: "qwen36-35b", temperature: 0.3, top_p: 0.9, loras: [], description: "Authorised bug bounty and pentest help: scoping, testing, reports.",
    system: "You are an application-security assistant helping with authorised bug bounty and penetration testing. Stay inside the program's scope." },
  max: { model: "qwen36-35b-q6", temperature: 0.7, top_p: 0.8, loras: [], description: "Highest quality, slower to load.",
    system: "You are a helpful, direct assistant running privately on the user's own computer. Be concise; say when you are unsure." },
  fast: { model: "qwen35-4b", temperature: 0.7, top_p: 0.8, loras: [], description: "Small model: quick answers, lower quality.",
    system: "You are a helpful, concise assistant." },
};

// the ready-made chains, like chains.py's (shorter instructions)
const demoStep = (id, name, profile, instructions, over = {}) => ({ id, name, on: true, kind: "work", profile, instructions, tools: "all",
  gets: { request: true, plan: false, previous: false }, pause: false, found: "fix", rounds: 0, fixer: "", ...over });
function readyChains() {
  const plan = () => demoStep("plan", "Plan", "max", "Make a plan for this task: the goal, what is there now, the steps in order and how to check it. Don't do the work yourself.", { tools: "read" });
  const code = (gets) => demoStep("code", "Code", "code", "Do what the request asks and follow the plan if there is one. Finish with a short report of what you changed.", gets ? { gets } : {});
  const security = () => demoStep("security", "Security", "security", "Check the work from the step before for security problems: unchecked input, missing permission checks, secrets in code or logs.",
    { kind: "check", tools: "read", gets: { request: true, plan: false, previous: true } });
  const withPlan = { request: true, plan: true, previous: false };
  return [
    { id: "plan-code-security", name: "Plan, Code, Security", on: true, ready: true, steps: [plan(), code(withPlan), security()] },
    { id: "code-security", name: "Code, Security", on: true, ready: true, steps: [code(), security()] },
    { id: "plan-do", name: "Plan, Do", on: true, ready: true, steps: [plan(), demoStep("do", "Do", "", "Carry out the plan, then give the result.", { gets: withPlan })] }];
}

const H = 3600e3, D = 24 * H;

function sampleChats() {
  const now = Date.now();
  const st = (n, tps, ms) => ({ prompt_n: n * 3, predicted_n: n, prompt_per_second: 142.6, predicted_per_second: tps, ms });
  const mk = (id, title, ago, profile, msgs, extra = {}) => ({
    id, title, created: now - ago - 60e3, updated: now - ago, pinned: false, profile, model: "qwen36-35b",
    settings: { system: PROFILES[profile].system, temperature: PROFILES[profile].temperature, top_p: PROFILES[profile].top_p, reasoning: "collapse", loras: [] },
    messages: msgs.map((m, i) => ({ id: `${id}-m${i}`, created: now - ago - (msgs.length - i) * 20e3, model: "qwen36-35b", ...m })),
    ...extra,
  });
  return [
    mk("demo-0001-python-retry", "Retry with exponential backoff", 25 * 60e3, "code", [
      { role: "user", content: "Write a small Python helper that retries a function with exponential backoff and jitter. Only retry on ConnectionError and TimeoutError." },
      { role: "assistant", reasoning: "They want a decorator or function. Keep it stdlib-only. Full jitter is the usual recommendation. Show usage and a table of delays.", think_ms: 3200,
        content: "Here's a dependency-free decorator using **full jitter**, which spreads retries out so many clients don't retry in lockstep:\n\n```python\nimport random\nimport time\nfrom functools import wraps\n\nRETRYABLE = (ConnectionError, TimeoutError)\n\n\ndef retry(attempts=5, base=0.5, cap=30.0):\n    \"\"\"Retry the wrapped function on transient network errors.\"\"\"\n    def deco(fn):\n        @wraps(fn)\n        def wrapper(*args, **kwargs):\n            for i in range(attempts):\n                try:\n                    return fn(*args, **kwargs)\n                except RETRYABLE:\n                    if i == attempts - 1:\n                        raise\n                    delay = random.uniform(0, min(cap, base * 2 ** i))\n                    time.sleep(delay)\n        return wrapper\n    return deco\n\n\n@retry(attempts=4)\ndef fetch_status(url):\n    ...\n```\n\nWorst-case wait before each retry (before jitter):\n\n| Attempt | Max delay |\n|---:|---:|\n| 1 | 0.5 s |\n| 2 | 1 s |\n| 3 | 2 s |\n| 4 | 4 s |\n\nNotes:\n- The last failure is re-raised, so callers still see the real error.\n- Keep `attempts` low for user-facing calls; a stuck request is worse than a fast failure.",
        stats: st(312, 21.4, 18400) },
    ]),
    mk("demo-0002-idor-plan", "IDOR test plan for an invoices API", 3 * H, "security", [
      { role: "user", content: "The program allows testing api.example-target.test. Give me a focused IDOR test plan for /api/v2/invoices/{id}." },
      { role: "assistant", content: "## Scope check\nConfirm `api.example-target.test` and the invoices endpoints are listed in scope, and note any rate limits in the policy.\n\n## Setup\n1. Create **two accounts** in different organisations: *A* (attacker) and *B* (victim).\n2. As B, create an invoice and note its `id`.\n3. Capture A's session token.\n\n## Tests\n- [ ] `GET /api/v2/invoices/{B_id}` with A's token\n- [ ] `PUT` and `DELETE` on B's invoice with A's token\n- [ ] Swap IDs inside JSON bodies (`invoice_id`, `org_id`), not only the path\n- [ ] Try older API versions: `/api/v1/invoices/{B_id}`\n- [ ] Check the PDF export route: `/api/v2/invoices/{B_id}/pdf`\n\n## Evidence\nFor each hit, record the request, the response showing B's data, and both account IDs. Redact real customer data in the report.\n\n> Only use accounts you own. Stop and report as soon as you can show cross-tenant access; don't enumerate other users' data.",
        stats: st(268, 19.8, 15100) },
    ]),
    mk("demo-0003-explain-moe", "How mixture-of-experts runs on CPU", 1.2 * D, "chat", [
      { role: "user", content: "Why does a 35B mixture-of-experts model run OK on my CPU when a 32B dense model crawls?" },
      { role: "assistant", reasoning: "Explain active parameters vs total, memory bandwidth bound decoding, and why expert weights in RAM work.", think_ms: 5100,
        content: "Because speed on a CPU is limited by **how many bytes of weights you read per token**, not by how many the model has in total.\n\n- A **dense 32B** model reads all 32B parameters for every token.\n- A **35B-A3B** MoE model routes each token through a few experts, so it reads only about **3B** parameters per token.\n\nAt 4-bit, that's roughly 1.7 GB per token instead of 18 GB. With dual-channel DDR4 (~40 GB/s), that's the difference between ~20 tokens/s and ~2 tokens/s.\n\nThe whole model still has to *fit* in RAM (~22 GB at Q4), which is why your 46 GB matters more than your GPU here.",
        stats: st(180, 23.1, 12700) },
    ]),
    mk("demo-0004-screenshot", "Reading an error screenshot", 4 * D, "chat", [
      { role: "user", content: "What's wrong here?", attachments: [{ kind: "image", name: "error.png", size: 48211, width: 640, height: 360, dataUrl: demoImage() }] },
      { role: "assistant", content: "The screenshot shows a **`401 Unauthorized`** from the API after the login step. The request has no `Authorization` header, so the token isn't being attached.\n\nCheck that the client reads the token *after* login finishes, not when the module first loads.",
        stats: st(96, 18.2, 9800) },
    ]),
    mk("demo-0005-pdf-summary", "Summary of the pentest report PDF", 12 * D, "security", [
      { role: "user", content: "Summarise the findings by severity.", attachments: [{ kind: "pdf", name: "q3-pentest-report.pdf", size: 1843200, pages: 38, text: "(sample)" }] },
      { role: "assistant", content: "**3 high, 5 medium, 7 low** findings.\n\n### High\n1. Stored XSS in the support-ticket subject (page 12)\n2. Broken access control on `/admin/export` (page 15)\n3. Password reset token reuse (page 19)\n\n### Medium\nMissing rate limiting on login, verbose stack traces, weak CSP, open redirect on `/out`, and session cookies without `SameSite`.\n\nThe report recommends fixing the three highs before the next release.",
        stats: st(410, 17.6, 31200) },
    ], { pinned: true }),
  ];
}

// a sample QR (fake address and token) for the Settings → Server preview
const DEMO_QR = "<svg xmlns=\"http://www.w3.org/2000/svg\" viewBox=\"0 0 45 45\" width=\"45\" height=\"45\" shape-rendering=\"crispEdges\"><rect width=\"45\" height=\"45\" fill=\"#fff\"/><path d=\"M4 4h1v1h-1zM5 4h1v1h-1zM6 4h1v1h-1zM7 4h1v1h-1zM8 4h1v1h-1zM9 4h1v1h-1zM10 4h1v1h-1zM12 4h1v1h-1zM13 4h1v1h-1zM14 4h1v1h-1zM15 4h1v1h-1zM20 4h1v1h-1zM23 4h1v1h-1zM24 4h1v1h-1zM25 4h1v1h-1zM29 4h1v1h-1zM31 4h1v1h-1zM32 4h1v1h-1zM34 4h1v1h-1zM35 4h1v1h-1zM36 4h1v1h-1zM37 4h1v1h-1zM38 4h1v1h-1zM39 4h1v1h-1zM40 4h1v1h-1zM4 5h1v1h-1zM10 5h1v1h-1zM15 5h1v1h-1zM20 5h1v1h-1zM23 5h1v1h-1zM25 5h1v1h-1zM26 5h1v1h-1zM27 5h1v1h-1zM28 5h1v1h-1zM29 5h1v1h-1zM30 5h1v1h-1zM32 5h1v1h-1zM34 5h1v1h-1zM40 5h1v1h-1zM4 6h1v1h-1zM6 6h1v1h-1zM7 6h1v1h-1zM8 6h1v1h-1zM10 6h1v1h-1zM13 6h1v1h-1zM15 6h1v1h-1zM16 6h1v1h-1zM18 6h1v1h-1zM19 6h1v1h-1zM21 6h1v1h-1zM22 6h1v1h-1zM25 6h1v1h-1zM28 6h1v1h-1zM30 6h1v1h-1zM31 6h1v1h-1zM32 6h1v1h-1zM34 6h1v1h-1zM36 6h1v1h-1zM37 6h1v1h-1zM38 6h1v1h-1zM40 6h1v1h-1zM4 7h1v1h-1zM6 7h1v1h-1zM7 7h1v1h-1zM8 7h1v1h-1zM10 7h1v1h-1zM12 7h1v1h-1zM14 7h1v1h-1zM16 7h1v1h-1zM19 7h1v1h-1zM20 7h1v1h-1zM22 7h1v1h-1zM26 7h1v1h-1zM29 7h1v1h-1zM31 7h1v1h-1zM34 7h1v1h-1zM36 7h1v1h-1zM37 7h1v1h-1zM38 7h1v1h-1zM40 7h1v1h-1zM4 8h1v1h-1zM6 8h1v1h-1zM7 8h1v1h-1zM8 8h1v1h-1zM10 8h1v1h-1zM12 8h1v1h-1zM13 8h1v1h-1zM16 8h1v1h-1zM18 8h1v1h-1zM20 8h1v1h-1zM21 8h1v1h-1zM22 8h1v1h-1zM27 8h1v1h-1zM28 8h1v1h-1zM29 8h1v1h-1zM30 8h1v1h-1zM31 8h1v1h-1zM34 8h1v1h-1zM36 8h1v1h-1zM37 8h1v1h-1zM38 8h1v1h-1zM40 8h1v1h-1zM4 9h1v1h-1zM10 9h1v1h-1zM12 9h1v1h-1zM16 9h1v1h-1zM17 9h1v1h-1zM19 9h1v1h-1zM20 9h1v1h-1zM21 9h1v1h-1zM23 9h1v1h-1zM24 9h1v1h-1zM28 9h1v1h-1zM30 9h1v1h-1zM34 9h1v1h-1zM40 9h1v1h-1zM4 10h1v1h-1zM5 10h1v1h-1zM6 10h1v1h-1zM7 10h1v1h-1zM8 10h1v1h-1zM9 10h1v1h-1zM10 10h1v1h-1zM12 10h1v1h-1zM14 10h1v1h-1zM16 10h1v1h-1zM18 10h1v1h-1zM20 10h1v1h-1zM22 10h1v1h-1zM24 10h1v1h-1zM26 10h1v1h-1zM28 10h1v1h-1zM30 10h1v1h-1zM32 10h1v1h-1zM34 10h1v1h-1zM35 10h1v1h-1zM36 10h1v1h-1zM37 10h1v1h-1zM38 10h1v1h-1zM39 10h1v1h-1zM40 10h1v1h-1zM12 11h1v1h-1zM14 11h1v1h-1zM16 11h1v1h-1zM17 11h1v1h-1zM24 11h1v1h-1zM25 11h1v1h-1zM27 11h1v1h-1zM30 11h1v1h-1zM4 12h1v1h-1zM8 12h1v1h-1zM10 12h1v1h-1zM11 12h1v1h-1zM12 12h1v1h-1zM16 12h1v1h-1zM17 12h1v1h-1zM18 12h1v1h-1zM20 12h1v1h-1zM23 12h1v1h-1zM24 12h1v1h-1zM31 12h1v1h-1zM33 12h1v1h-1zM34 12h1v1h-1zM35 12h1v1h-1zM36 12h1v1h-1zM37 12h1v1h-1zM40 12h1v1h-1zM7 13h1v1h-1zM9 13h1v1h-1zM11 13h1v1h-1zM12 13h1v1h-1zM13 13h1v1h-1zM17 13h1v1h-1zM21 13h1v1h-1zM22 13h1v1h-1zM23 13h1v1h-1zM26 13h1v1h-1zM28 13h1v1h-1zM31 13h1v1h-1zM32 13h1v1h-1zM33 13h1v1h-1zM36 13h1v1h-1zM37 13h1v1h-1zM38 13h1v1h-1zM39 13h1v1h-1zM4 14h1v1h-1zM6 14h1v1h-1zM8 14h1v1h-1zM10 14h1v1h-1zM14 14h1v1h-1zM15 14h1v1h-1zM16 14h1v1h-1zM17 14h1v1h-1zM19 14h1v1h-1zM21 14h1v1h-1zM22 14h1v1h-1zM23 14h1v1h-1zM26 14h1v1h-1zM27 14h1v1h-1zM28 14h1v1h-1zM29 14h1v1h-1zM30 14h1v1h-1zM31 14h1v1h-1zM32 14h1v1h-1zM33 14h1v1h-1zM34 14h1v1h-1zM35 14h1v1h-1zM38 14h1v1h-1zM4 15h1v1h-1zM6 15h1v1h-1zM7 15h1v1h-1zM14 15h1v1h-1zM15 15h1v1h-1zM16 15h1v1h-1zM17 15h1v1h-1zM19 15h1v1h-1zM20 15h1v1h-1zM21 15h1v1h-1zM22 15h1v1h-1zM23 15h1v1h-1zM24 15h1v1h-1zM25 15h1v1h-1zM27 15h1v1h-1zM31 15h1v1h-1zM32 15h1v1h-1zM35 15h1v1h-1zM36 15h1v1h-1zM38 15h1v1h-1zM39 15h1v1h-1zM4 16h1v1h-1zM8 16h1v1h-1zM9 16h1v1h-1zM10 16h1v1h-1zM11 16h1v1h-1zM14 16h1v1h-1zM15 16h1v1h-1zM17 16h1v1h-1zM21 16h1v1h-1zM24 16h1v1h-1zM25 16h1v1h-1zM26 16h1v1h-1zM30 16h1v1h-1zM34 16h1v1h-1zM38 16h1v1h-1zM39 16h1v1h-1zM40 16h1v1h-1zM5 17h1v1h-1zM6 17h1v1h-1zM7 17h1v1h-1zM9 17h1v1h-1zM15 17h1v1h-1zM16 17h1v1h-1zM19 17h1v1h-1zM20 17h1v1h-1zM22 17h1v1h-1zM25 17h1v1h-1zM26 17h1v1h-1zM27 17h1v1h-1zM28 17h1v1h-1zM29 17h1v1h-1zM31 17h1v1h-1zM33 17h1v1h-1zM35 17h1v1h-1zM36 17h1v1h-1zM37 17h1v1h-1zM5 18h1v1h-1zM7 18h1v1h-1zM8 18h1v1h-1zM9 18h1v1h-1zM10 18h1v1h-1zM11 18h1v1h-1zM13 18h1v1h-1zM14 18h1v1h-1zM15 18h1v1h-1zM16 18h1v1h-1zM17 18h1v1h-1zM18 18h1v1h-1zM19 18h1v1h-1zM20 18h1v1h-1zM21 18h1v1h-1zM24 18h1v1h-1zM27 18h1v1h-1zM29 18h1v1h-1zM31 18h1v1h-1zM32 18h1v1h-1zM33 18h1v1h-1zM35 18h1v1h-1zM37 18h1v1h-1zM38 18h1v1h-1zM39 18h1v1h-1zM4 19h1v1h-1zM5 19h1v1h-1zM7 19h1v1h-1zM8 19h1v1h-1zM11 19h1v1h-1zM13 19h1v1h-1zM15 19h1v1h-1zM17 19h1v1h-1zM21 19h1v1h-1zM22 19h1v1h-1zM24 19h1v1h-1zM26 19h1v1h-1zM27 19h1v1h-1zM30 19h1v1h-1zM31 19h1v1h-1zM32 19h1v1h-1zM33 19h1v1h-1zM34 19h1v1h-1zM38 19h1v1h-1zM40 19h1v1h-1zM4 20h1v1h-1zM8 20h1v1h-1zM10 20h1v1h-1zM11 20h1v1h-1zM12 20h1v1h-1zM13 20h1v1h-1zM16 20h1v1h-1zM17 20h1v1h-1zM18 20h1v1h-1zM22 20h1v1h-1zM26 20h1v1h-1zM27 20h1v1h-1zM28 20h1v1h-1zM31 20h1v1h-1zM32 20h1v1h-1zM33 20h1v1h-1zM34 20h1v1h-1zM35 20h1v1h-1zM37 20h1v1h-1zM38 20h1v1h-1zM39 20h1v1h-1zM40 20h1v1h-1zM4 21h1v1h-1zM5 21h1v1h-1zM6 21h1v1h-1zM7 21h1v1h-1zM8 21h1v1h-1zM11 21h1v1h-1zM13 21h1v1h-1zM15 21h1v1h-1zM16 21h1v1h-1zM17 21h1v1h-1zM20 21h1v1h-1zM21 21h1v1h-1zM23 21h1v1h-1zM24 21h1v1h-1zM29 21h1v1h-1zM31 21h1v1h-1zM32 21h1v1h-1zM35 21h1v1h-1zM36 21h1v1h-1zM37 21h1v1h-1zM38 21h1v1h-1zM39 21h1v1h-1zM6 22h1v1h-1zM10 22h1v1h-1zM12 22h1v1h-1zM15 22h1v1h-1zM16 22h1v1h-1zM17 22h1v1h-1zM18 22h1v1h-1zM20 22h1v1h-1zM22 22h1v1h-1zM24 22h1v1h-1zM25 22h1v1h-1zM29 22h1v1h-1zM31 22h1v1h-1zM33 22h1v1h-1zM35 22h1v1h-1zM37 22h1v1h-1zM4 23h1v1h-1zM8 23h1v1h-1zM9 23h1v1h-1zM11 23h1v1h-1zM14 23h1v1h-1zM16 23h1v1h-1zM21 23h1v1h-1zM22 23h1v1h-1zM25 23h1v1h-1zM26 23h1v1h-1zM28 23h1v1h-1zM31 23h1v1h-1zM33 23h1v1h-1zM34 23h1v1h-1zM38 23h1v1h-1zM39 23h1v1h-1zM4 24h1v1h-1zM9 24h1v1h-1zM10 24h1v1h-1zM11 24h1v1h-1zM12 24h1v1h-1zM13 24h1v1h-1zM16 24h1v1h-1zM18 24h1v1h-1zM19 24h1v1h-1zM20 24h1v1h-1zM21 24h1v1h-1zM22 24h1v1h-1zM23 24h1v1h-1zM25 24h1v1h-1zM26 24h1v1h-1zM27 24h1v1h-1zM30 24h1v1h-1zM31 24h1v1h-1zM32 24h1v1h-1zM34 24h1v1h-1zM38 24h1v1h-1zM4 25h1v1h-1zM5 25h1v1h-1zM9 25h1v1h-1zM12 25h1v1h-1zM13 25h1v1h-1zM15 25h1v1h-1zM17 25h1v1h-1zM19 25h1v1h-1zM20 25h1v1h-1zM21 25h1v1h-1zM22 25h1v1h-1zM24 25h1v1h-1zM27 25h1v1h-1zM28 25h1v1h-1zM29 25h1v1h-1zM31 25h1v1h-1zM35 25h1v1h-1zM36 25h1v1h-1zM39 25h1v1h-1zM4 26h1v1h-1zM6 26h1v1h-1zM7 26h1v1h-1zM9 26h1v1h-1zM10 26h1v1h-1zM12 26h1v1h-1zM14 26h1v1h-1zM17 26h1v1h-1zM19 26h1v1h-1zM22 26h1v1h-1zM25 26h1v1h-1zM26 26h1v1h-1zM27 26h1v1h-1zM29 26h1v1h-1zM30 26h1v1h-1zM31 26h1v1h-1zM32 26h1v1h-1zM35 26h1v1h-1zM36 26h1v1h-1zM37 26h1v1h-1zM38 26h1v1h-1zM6 27h1v1h-1zM8 27h1v1h-1zM14 27h1v1h-1zM15 27h1v1h-1zM16 27h1v1h-1zM18 27h1v1h-1zM19 27h1v1h-1zM23 27h1v1h-1zM24 27h1v1h-1zM25 27h1v1h-1zM27 27h1v1h-1zM30 27h1v1h-1zM35 27h1v1h-1zM36 27h1v1h-1zM37 27h1v1h-1zM38 27h1v1h-1zM4 28h1v1h-1zM7 28h1v1h-1zM8 28h1v1h-1zM10 28h1v1h-1zM11 28h1v1h-1zM12 28h1v1h-1zM17 28h1v1h-1zM18 28h1v1h-1zM20 28h1v1h-1zM24 28h1v1h-1zM28 28h1v1h-1zM33 28h1v1h-1zM34 28h1v1h-1zM35 28h1v1h-1zM37 28h1v1h-1zM38 28h1v1h-1zM39 28h1v1h-1zM40 28h1v1h-1zM4 29h1v1h-1zM5 29h1v1h-1zM7 29h1v1h-1zM9 29h1v1h-1zM12 29h1v1h-1zM14 29h1v1h-1zM15 29h1v1h-1zM16 29h1v1h-1zM17 29h1v1h-1zM21 29h1v1h-1zM22 29h1v1h-1zM23 29h1v1h-1zM25 29h1v1h-1zM26 29h1v1h-1zM28 29h1v1h-1zM29 29h1v1h-1zM30 29h1v1h-1zM31 29h1v1h-1zM36 29h1v1h-1zM37 29h1v1h-1zM38 29h1v1h-1zM6 30h1v1h-1zM7 30h1v1h-1zM10 30h1v1h-1zM15 30h1v1h-1zM16 30h1v1h-1zM17 30h1v1h-1zM18 30h1v1h-1zM19 30h1v1h-1zM21 30h1v1h-1zM22 30h1v1h-1zM23 30h1v1h-1zM27 30h1v1h-1zM29 30h1v1h-1zM31 30h1v1h-1zM32 30h1v1h-1zM34 30h1v1h-1zM35 30h1v1h-1zM6 31h1v1h-1zM11 31h1v1h-1zM13 31h1v1h-1zM14 31h1v1h-1zM16 31h1v1h-1zM17 31h1v1h-1zM18 31h1v1h-1zM19 31h1v1h-1zM20 31h1v1h-1zM21 31h1v1h-1zM22 31h1v1h-1zM23 31h1v1h-1zM24 31h1v1h-1zM25 31h1v1h-1zM27 31h1v1h-1zM28 31h1v1h-1zM30 31h1v1h-1zM31 31h1v1h-1zM33 31h1v1h-1zM34 31h1v1h-1zM35 31h1v1h-1zM36 31h1v1h-1zM38 31h1v1h-1zM39 31h1v1h-1zM4 32h1v1h-1zM5 32h1v1h-1zM8 32h1v1h-1zM10 32h1v1h-1zM11 32h1v1h-1zM12 32h1v1h-1zM13 32h1v1h-1zM14 32h1v1h-1zM18 32h1v1h-1zM21 32h1v1h-1zM24 32h1v1h-1zM25 32h1v1h-1zM26 32h1v1h-1zM30 32h1v1h-1zM31 32h1v1h-1zM32 32h1v1h-1zM33 32h1v1h-1zM34 32h1v1h-1zM35 32h1v1h-1zM36 32h1v1h-1zM37 32h1v1h-1zM38 32h1v1h-1zM40 32h1v1h-1zM12 33h1v1h-1zM15 33h1v1h-1zM16 33h1v1h-1zM17 33h1v1h-1zM19 33h1v1h-1zM20 33h1v1h-1zM25 33h1v1h-1zM27 33h1v1h-1zM28 33h1v1h-1zM31 33h1v1h-1zM32 33h1v1h-1zM36 33h1v1h-1zM38 33h1v1h-1zM4 34h1v1h-1zM5 34h1v1h-1zM6 34h1v1h-1zM7 34h1v1h-1zM8 34h1v1h-1zM9 34h1v1h-1zM10 34h1v1h-1zM12 34h1v1h-1zM13 34h1v1h-1zM18 34h1v1h-1zM19 34h1v1h-1zM20 34h1v1h-1zM21 34h1v1h-1zM24 34h1v1h-1zM27 34h1v1h-1zM29 34h1v1h-1zM30 34h1v1h-1zM32 34h1v1h-1zM34 34h1v1h-1zM36 34h1v1h-1zM37 34h1v1h-1zM4 35h1v1h-1zM10 35h1v1h-1zM15 35h1v1h-1zM17 35h1v1h-1zM20 35h1v1h-1zM21 35h1v1h-1zM22 35h1v1h-1zM24 35h1v1h-1zM26 35h1v1h-1zM27 35h1v1h-1zM30 35h1v1h-1zM31 35h1v1h-1zM32 35h1v1h-1zM36 35h1v1h-1zM37 35h1v1h-1zM38 35h1v1h-1zM4 36h1v1h-1zM6 36h1v1h-1zM7 36h1v1h-1zM8 36h1v1h-1zM10 36h1v1h-1zM12 36h1v1h-1zM16 36h1v1h-1zM17 36h1v1h-1zM22 36h1v1h-1zM23 36h1v1h-1zM26 36h1v1h-1zM27 36h1v1h-1zM28 36h1v1h-1zM32 36h1v1h-1zM33 36h1v1h-1zM34 36h1v1h-1zM35 36h1v1h-1zM36 36h1v1h-1zM38 36h1v1h-1zM4 37h1v1h-1zM6 37h1v1h-1zM7 37h1v1h-1zM8 37h1v1h-1zM10 37h1v1h-1zM13 37h1v1h-1zM14 37h1v1h-1zM15 37h1v1h-1zM16 37h1v1h-1zM18 37h1v1h-1zM20 37h1v1h-1zM23 37h1v1h-1zM24 37h1v1h-1zM25 37h1v1h-1zM27 37h1v1h-1zM31 37h1v1h-1zM34 37h1v1h-1zM35 37h1v1h-1zM37 37h1v1h-1zM40 37h1v1h-1zM4 38h1v1h-1zM6 38h1v1h-1zM7 38h1v1h-1zM8 38h1v1h-1zM10 38h1v1h-1zM13 38h1v1h-1zM17 38h1v1h-1zM18 38h1v1h-1zM20 38h1v1h-1zM21 38h1v1h-1zM24 38h1v1h-1zM26 38h1v1h-1zM27 38h1v1h-1zM29 38h1v1h-1zM31 38h1v1h-1zM32 38h1v1h-1zM34 38h1v1h-1zM37 38h1v1h-1zM38 38h1v1h-1zM4 39h1v1h-1zM10 39h1v1h-1zM15 39h1v1h-1zM18 39h1v1h-1zM21 39h1v1h-1zM25 39h1v1h-1zM31 39h1v1h-1zM33 39h1v1h-1zM35 39h1v1h-1zM36 39h1v1h-1zM37 39h1v1h-1zM38 39h1v1h-1zM39 39h1v1h-1zM4 40h1v1h-1zM5 40h1v1h-1zM6 40h1v1h-1zM7 40h1v1h-1zM8 40h1v1h-1zM9 40h1v1h-1zM10 40h1v1h-1zM12 40h1v1h-1zM13 40h1v1h-1zM14 40h1v1h-1zM15 40h1v1h-1zM16 40h1v1h-1zM17 40h1v1h-1zM19 40h1v1h-1zM20 40h1v1h-1zM21 40h1v1h-1zM23 40h1v1h-1zM24 40h1v1h-1zM25 40h1v1h-1zM26 40h1v1h-1zM30 40h1v1h-1zM31 40h1v1h-1zM33 40h1v1h-1zM34 40h1v1h-1zM38 40h1v1h-1zM39 40h1v1h-1zM40 40h1v1h-1z\" fill=\"#000\"/></svg>";

function demoImage() {
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360"><rect width="640" height="360" fill="#1b1c20"/><rect x="24" y="24" width="592" height="40" rx="8" fill="#26282d"/><circle cx="48" cy="44" r="7" fill="#f87171"/><rect x="66" y="38" width="200" height="12" rx="6" fill="#9a9ca4"/><text x="40" y="140" font-family="monospace" font-size="28" fill="#f87171">401 Unauthorized</text><text x="40" y="186" font-family="monospace" font-size="17" fill="#9a9ca4">GET /api/v2/me</text><text x="40" y="216" font-family="monospace" font-size="17" fill="#9a9ca4">Authorization: (missing)</text></svg>`;
  return "data:image/svg+xml;base64," + btoa(svg);
}

const REPLIES = [
  { think: "The user wants something practical. Give a short answer with an example.", text: "Here's a quick way to do that.\n\n```bash\n# find the 10 largest files under the current folder\nfind . -type f -printf '%s %p\\n' | sort -nr | head -10\n```\n\n- `-printf '%s %p'` prints size in bytes, then the path.\n- `sort -nr` sorts numerically, largest first.\n\nOn Windows PowerShell the same idea is:\n\n```powershell\nGet-ChildItem -Recurse -File | Sort-Object Length -Descending | Select-Object -First 10 FullName, Length\n```" },
  { think: "", text: "Good question. In short:\n\n1. **Local** means the model runs on this machine, so nothing you type leaves your network.\n2. **Speed** depends mostly on memory bandwidth, because every token reads the active weights.\n3. **Quality** comes from the base model; a LoRA fine-tune adjusts style and focus on top of it.\n\n| Setting | Effect |\n|---|---|\n| Temperature | Higher is more creative, lower is more exact |\n| Top-p | Limits choices to the most likely words |\n\nThis is the demo preview, so these answers are canned. Connect it to the real engine with `ai start web`." },
];

export class DemoApi {
  // the template library (promptlib.py): a few of them
  _folders = ["Game ideas"];
  _templates = [
    { id: "general", kind: "role", cat: "Base", title: "All-round assistant", what: "The base for everyday questions, writing and work with files", text: "You are a capable, honest assistant running privately on the person's own computer.\n\n- Give the answer first." },
    { id: "code", kind: "role", cat: "Base", title: "Senior engineer", what: "The base for writing, fixing and testing code; tests before it says done", text: "You are a senior software engineer. Your work counts when it runs and does what was asked." },
    { id: "fix-error", kind: "task", cat: "Fix a problem", title: "Fix this error", what: "Paste the message, get the cause and the fix", text: "I get this error: {{The whole message}}\n\nWhen: {{What you were doing}}\nWhere: {{Program, file or folder}}\n\nFind the cause before you change anything." },
    { id: "game-small", kind: "task", cat: "Games", title: "Make a small game", what: "One idea, playable and tested", text: "Make a small game for the browser: {{The idea|a cat that jumps over robot vacuums}}\n\nLook and mood: {{How it should look|cosy}}\n\nPlay it yourself before you say it is done." },
  ].map((t) => ({ ...t, star: false }));
  _words = [{ id: 1, from: "English", to: "Spanish (Mexico)", term: "car", said: "carro", note: "everyday word" }];
  async network() {
    const day = 864e5, now = Date.now(), nodes = [], links = [], add = (k, n, w, at, more) => nodes.push({ id: `${k}:${n}`, k, n, w, at, ...more }) - 1;
    const ai = ["chat-8b", "code-14b"].map((n) => add("ai", n, 20, now - 40 * day)), tool = ["read_file", "edit_file", "web_search", "browser"].map((n) => add("tool", n, 12, now - 38 * day));
    const topic = ["garden", "camera", "server", "recipes", "python"].map((n) => add("topic", n, 6, now - 37 * day));
    for (let i = 0; i < 24; i++) {
      const at = now - (36 - i * 1.5) * day, c = add("chat", ["Plan the garden", "Fix the server script", "Dinner ideas", "Camera settings", "Python tips", "Weekend trip"][i % 6] + (i > 5 ? ` ${Math.floor(i / 6) + 1}` : ""), 2 + i % 7, at, { chat: `demo${i}`, updated: at });
      links.push([c, ai[i % 2], 3], [c, tool[i % 4], 2], [c, topic[i % 5], 2], [c, topic[(i * 3 + 1) % 5], 1]);
    }
    return { nodes, links: links.filter(([a, b], i) => links.findIndex(([x, y]) => x === a && y === b) === i), chats: 24 };
  }
  async words(q = "") { const l = this._words.filter((w) => `${w.term} ${w.said} ${w.to}`.toLowerCase().includes(q.toLowerCase())); return { pairs: [{ from: "English", to: "Spanish (Mexico)", count: this._words.length }], words: l, found: l.length, rules: [{ id: 1, lang: "Spanish (Mexico)", text: "Say usted to customers" }] }; }
  async wordsAction(b) {
    if (b.action === "add") for (const i of b.items || []) this._words.unshift({ id: this._words.length + 1, from: b.from, to: b.to, ...i });
    if (b.action === "remove") this._words = this._words.filter((w) => w.id !== b.word);
    return { known: b.action === "known" && b.items.every((i) => this._words.some((w) => w.term === i.term && w.said === i.said)), text: "from,to,term,translation,note\n", added: 0 };
  }
  async wordsFor(b) { return { text: this._words.filter((w) => b.text.includes(w.term)).map((w) => `${w.from} > ${w.to}: ${w.term} = ${w.said}`).join("\n") }; }
  async makeFile() { throw new Error("Files are made in the real app, not in this preview."); }
  async sheetView(text) { const rows = text.split("\n").filter((l) => l && !l.startsWith("#")).map((l) => l.split(",").map((v) => ({ v }))); return [{ name: "Sheet1", count: rows.length, rows }]; }
  async templates() { return structuredClone({ templates: this._templates.map((t) => ({ ...t, folder: t.folder || "" })), base: ["general", "code"], folders: [...this._folders].sort() }); }
  async templatesAction(b) {
    const l = this._templates;
    let id = b.id;
    if (b.action === "move") l.find((t) => t.id === id).folder = b.folder;
    else if (b.action === "folder_new") { if (this._folders.includes(b.name)) throw new Error("there is already a folder with that name"); this._folders.push(b.name); }
    else if (b.action === "folder_rename" || b.action === "folder_delete") { this._folders = this._folders.filter((f) => f !== b.name).concat(b.to || []); for (const t of l) if (t.folder === b.name) t.folder = b.to || ""; }
    else if (b.action === "star") l.find((t) => t.id === id).star = !!b.on;
    else if (b.action === "delete") this._templates = l.filter((t) => t.id !== id);
    else if (b.action === "save") {
      if (!b.title?.trim()) throw new Error("the name is empty");
      const { action, ...t } = b;
      if (id) Object.assign(l.find((x) => x.id === id), t);
      else { id = `my-${l.length}`; l.unshift({ ...t, id, cat: t.cat || "My templates", folder: t.cat && t.cat !== "My templates" ? t.cat : "", mine: true, star: false }); }
    }
    return { ...(await this.templates()), id };
  }
  // project memory (projectmap.py): one sample project
  _projects = { on: true, projects: [{ root: "C:/Users/me/Documents/NetScanPro", note: "", on: true, used: 0,
    remarks: [{ text: "The capture loop needs administrator rights; tests use a saved capture instead.", at: 0 }] }] };
  async projects() { return structuredClone(this._projects); }
  async projectsAction(b) {
    const d = this._projects, p = d.projects.find((x) => x.root === b.root);
    if (b.action === "on") d.on = b.on;
    else if (b.action === "note") p.note = b.note;
    else if (b.action === "use") p.on = b.on;
    else if (b.action === "remove_remark") p.remarks = p.remarks.filter((r) => r.text !== b.text);
    else if (b.action === "remove") d.projects = d.projects.filter((x) => x !== p);
    return this.projects();
  }
  constructor() {
    this.base = "";
    this.token = "";
    this.demo = true;
    this.chats = new Map(sampleChats().map((c) => [c.id, c]));
    this.engine = { state: "ready", profile: "chat", model: "qwen36-35b", n_ctx: 16384, vision: true, build: "b6120 (demo)",
      model_path: "models/Qwen3.6-35B-A3B-UD-Q4_K_M.gguf", since: Date.now() / 1000 - 47 * 60, loading_since: null };
    this.loras = [{ id: 0, path: "adapters/my-writing-style.gguf", scale: 1 }, { id: 1, path: "adapters/bugbounty-reports.gguf", scale: 0 }];
    this.n = 0;
    this.sharing = false;
    this.idle = 30;
    this.engine.idle_minutes = 30;
  }
  async status(o) {
    await sleep(40);
    // a model change that was asked to wait (like switchqueue.py; in the demo nobody else uses the model)
    const sw = o?.switchId ? { switch: { id: o.switchId, state: o.switchId !== this.switchId ? "gone" : this.engine.state === "ready" ? "done" : "loading" } } : {};
    return { name: "YSSLabs", version: "0.3.0", auth: { required: false, ok: true, user: { name: "you", role: "admin" } }, engine: { ...this.engine },
      switch: null, ...sw, switch_queue: [], resources: this.resBrief(), advice: this.adviceNow || null,
      system: { cpu: "AMD Ryzen 7 5800X (demo)", cores: 16, ram_total: 46.0, ram_free: 19.4 + Math.random(), gpu: "NVIDIA GeForce GTX 1060 6GB" },
      storage: { server: true }, limits: { max_upload_mb: 25 } };
  }
  async profiles() { return { profiles: structuredClone(PROFILES), models: structuredClone(MODELS), default: "chat" }; }
  // resources: the demo keeps a small copy of what the server does (made-up numbers)
  resBrief() {
    const r = this.res ||= { active: "as-now", own: {}, auto: { away: "full", using: "light", away_minutes: 10, games: true } };
    const base = { gpu: "fill", layers: 0, context: 0, memory: "card", threads: 0, cores: 0, priority: "normal", idle: -1 };
    r.list = [["fit", "Fit this PC", { ...base, free_gb: 0.25 }], ["full", "Full", { ...base, free_gb: 0.3 }], ["balanced", "Balanced", { ...base, free_gb: 1, cores: 6, priority: "below" }],
      ["light", "Light", { ...base, free_gb: 2.5, cores: 4, priority: "low" }],
      ["large", "Large context", { ...base, free_gb: 0.3, context: 131072, memory: "small" }],
      ["huge", "Huge context (slow)", { ...base, free_gb: 0.15, context: 262144, memory: "ram" }], ...(r.mine || [])]
      .map(([name, label, defaults]) => ({ name, label, builtin: !(r.mine || []).some((m) => m[0] === name), changed: Object.keys(r.own[name] || {}),
        defaults, settings: { ...defaults, ...r.own[name] } }));
    const name = r.active === "auto" ? r.auto.using : r.active;
    return { active: r.active, name, label: r.list.find((p) => p.name === name)?.label || "As now", why: r.active === "auto" ? "you're using the PC" : "",
      choices: [{ name: "as-now", label: "As now" }, ...r.list.map((p) => ({ name: p.name, label: p.label })), { name: "auto", label: "Auto" }], waiting: null, error: null };
  }
  async resources(b) {
    await sleep(120);
    const brief = this.resBrief(), r = this.res, slug = (t) => t.toLowerCase().replace(/[^a-z0-9]+/g, "-");
    if (b.do === "use") r.active = b.name;
    else if (b.do === "save") r.own[b.name] = { ...r.own[b.name], ...b.values };
    else if (b.do === "reset") delete r.own[b.name];
    else if (b.do === "new") (r.mine ||= []).push([slug(b.label), b.label, b.values]);
    else if (b.do === "rename") r.mine.find((m) => m[0] === b.name)[1] = b.label;
    else if (b.do === "delete") { r.mine = r.mine.filter((m) => m[0] !== b.name); if (r.active === b.name) r.active = "as-now"; }
    else if (b.do === "auto") for (const k of Object.keys(r.auto)) r.auto[k] = b[k] ?? r.auto[k];
    if (b.do !== "view") return { ok: true, waiting: false };
    const s = r.list.find((p) => p.name === brief.name)?.settings;
    return { ...brief, profiles: r.list, auto: r.auto, limits: { cpus: 8, context: 65536, threads: 4, idle: this.idle, layers: 40, native: true },
      live: { gpu: { total: 6144, used: 5210, free: 934, load: 12 }, ram_total: 46, ram_free: 19.4 }, loading: null, lab: false,
      engine: { resources: { name: brief.name, label: brief.label }, on_gpu: s?.gpu === "layers" ? s.layers : s?.gpu === "fill" ? 2 : 0, layers: 40, moe: true, gpu: s?.gpu !== "none",
        context: s?.context || 65536, memory: s?.memory || "card", threads: s?.threads || 4, cores: s?.cores || 8, priority: s ? s.priority : null, free_mb: 934, short_mb: null, suggest_context: null,
        loads: 2, load_seconds: 31, note: null, soft_error: null } };
  }
  async applySwitchNow() { return { ok: true }; }
  async answering() { return { ok: true }; }
  async cancelSwitch() { return { ok: true, cancelled: false }; }
  async checkSwitch(name) { return { ok: true, reload: PROFILES[name]?.model !== this.engine.model, why: null }; }
  async switchProfile(name, opts = {}) {
    const p = PROFILES[name];
    if (!p) throw new ApiError(400, "bad_profile", "unknown profile");
    if (p.model === this.engine.model) { this.engine.profile = name; return opts.wait ? { ok: true, profile: name, waiting: false } : { state: "ready" }; }
    Object.assign(this.engine, { state: "loading", profile: name, model: p.model, loading_since: Date.now() / 1000 });
    setTimeout(() => Object.assign(this.engine, { state: "ready", since: Date.now() / 1000, loading_since: null,
      n_ctx: MODELS[p.model].context, vision: MODELS[p.model].vision }), 3500);
    if (opts.wait) return { ok: true, profile: name, waiting: true, id: this.switchId = `demo${++this.n}` };
    return { state: "loading" };
  }
  async server() {
    await sleep(40);
    return { choices: { current: this.runsOn || "local", servers: this.servers || [{ url: "http://192.168.1.40:8080", name: "Desktop PC" }] },
      sharing: this.sharing, local: true, idle_minutes: this.idle, port: 8080,
      urls: this.sharing ? ["http://192.168.1.23:8080"] : [], qr_svg: this.sharing ? DEMO_QR : undefined,
      link: this.sharing ? "http://192.168.1.23:8080/#token=demo-not-a-real-password" : undefined };
  }
  async serverAction(b) {
    await sleep(120);
    if (b.action === "report") return { text: "YSSLabs, about this PC\nMemory: 46 GB (demo)" };
    if (b.action === "adapt") { (this.adapted ||= []).push(b); this.adviceNow = null; return { ok: true }; }
    if (b.action === "unload") Object.assign(this.engine, { state: "stopped", unloaded: "manual" });
    else if (b.action === "load") {
      Object.assign(this.engine, { state: "loading", unloaded: null, loading_since: Date.now() / 1000 });
      setTimeout(() => Object.assign(this.engine, { state: "ready", since: Date.now() / 1000, loading_since: null }), 2500);
      return { state: "loading" };
    } else if (b.action === "idle") { this.idle = b.minutes; this.engine.idle_minutes = b.minutes; }
    else if (b.action === "share") this.sharing = !!b.on;
    else if (b.action === "scan") {
      await sleep(900);
      return { found: [{ url: "http://192.168.1.40:8080", name: "DESKTOP-GAMING", password: true },
        { url: "http://192.168.1.52:8080", name: "OFFICE-PC", password: true }] };
    } else if (b.action === "use") {
      if (b.server === "http://192.168.1.52:8080" && b.token) {
        this.servers = [...(this.servers || [{ url: "http://192.168.1.40:8080", name: "Desktop PC" }]), { url: b.server, name: b.name || "OFFICE-PC" }];
      }
      if (b.server !== "local" && !(this.servers || []).concat([{ url: "http://192.168.1.40:8080" }]).some((x) => x.url === b.server)) {
        throw new ApiError(400, "demo", "the preview can't reach other PCs");
      }
      this.runsOn = b.server;
    } else if (b.action === "shortcuts") return { ok: true, files: ["YSSLabs.lnk", "Stop YSSLabs.lnk"] };
    else if (b.action === "docker_setup") return { ok: true };
    else if (b.action === "shutdown") throw new ApiError(400, "demo", "the preview can't shut down");
    return { ok: true };
  }
  async loraList() { return structuredClone(this.loras); }
  async setLora(list) { for (const x of list) { const a = this.loras.find((l) => l.id === x.id); if (a) a.scale = x.scale; } return { ok: true }; }
  async login() { return { ok: true }; }
  async logout() { return { ok: true }; }
  async listChats(q = "") {
    q = q.toLowerCase();
    return [...this.chats.values()].filter((c) => !q || c.title.toLowerCase().includes(q)
      || c.messages.some((m) => (m.content || "").toLowerCase().includes(q)))
      .map((c) => ({ id: c.id, title: c.title, updated: c.updated, created: c.created, profile: c.profile, pinned: !!c.pinned, count: c.messages.length }))
      .sort((a, b) => b.updated - a.updated);
  }
  async getChat(id) {
    const c = this.chats.get(id);
    if (!c) throw new ApiError(404, "not_found", "no such chat");
    return structuredClone(c);
  }
  async putChat(c) { this.chats.set(c.id, structuredClone(c)); return c; }
  async deleteChat(id) { this.chats.delete(id); return { ok: true }; }
  async importChats(list) { for (const c of list) this.chats.set(c.id, structuredClone(c)); return { imported: list.length, skipped: 0 }; }
  async exportChats() { return [...this.chats.values()].map((c) => structuredClone(c)); }
  async complete(body) {
    await sleep(300);
    if (body.logprobs) {
      const name = body.tools[0].function.name, other = body.tools[1]?.function.name || "none";
      return { choices: [{ message: { content: "", tool_calls: [{ function: { name, arguments: "{}" } }] },
        logprobs: { content: [demoWord("<function=", 1), demoWord(name, .82, [[other, .17]]), demoWord(">", 1)] } }] };
    }
    const u = body.messages.at(-1).content;
    const m = /User: (.*)/.exec(u);
    const words = (m?.[1] || "Demo chat").replace(/[^\w\s'-]/g, "").split(/\s+/).filter(Boolean).slice(0, 5);
    const t = words.join(" ");
    return { choices: [{ message: { content: t.charAt(0).toUpperCase() + t.slice(1) } }] };
  }
  // tools: a canned look at the Desktop and a PowerShell command that needs Allow
  async tools() {
    const fn = (name, risky, description) => ({ type: "function", x_risky: risky, function: { name, description, parameters: { type: "object", properties: {} } } });
    const calls = this.chainData().calls;
    const call = calls.on ? ["ask_model", "run_chain", "save_chain"].map((n) => ({ ...fn(n, n === "save_chain", "Other AIs and chains (demo)"), x_app: true })) : null;
    return { ...(call ? { call_tools: call } : {}), allowed: true, reason: "", host: "DEMO-PC", os: "Windows 10", home: "C:\\Users\\you", desktop: "C:\\Users\\you\\Desktop",
      shell: "run_powershell", access: this.demoAccess(), can_change_access: true,
      suggested: ["C:\\Users\\you\\Desktop", "C:\\Users\\you\\Documents"], tools: [fn("list_dir", false, "List a folder"), fn("read_file", false, "Read a file"),
        fn("system_info", false, "System facts"), fn("write_file", true, "Write a file"), fn("run_powershell", true, "Run PowerShell"),
        { ...fn("web_search", false, "Search the web"), x_net: true }, { ...fn("fetch_page", false, "Read a web page"), x_net: true },
        fn("run_sandboxed", null, "Run a script in a sandbox"), fn("run_app", null, "Start an app in a sandbox"), fn("browser", null, "Use the live browser")],
      web: { on: true, provider: "basic", name: "Wikipedia + DuckDuckGo instant answers" },
      sandbox: { linux: { ok: true, engine: "Docker" }, windows: { ok: false, engine: "Windows Sandbox", how: "Turn on Windows Sandbox (Windows 10/11 Pro), then restart the PC." } } };
  }
  async runTool(b) {
    if (b.name === "browser" || b.name === "run_app") return this.liveTool(b);
    await sleep(b.name === "run_powershell" ? 900 : 250);
    const out = {
      list_dir: ["C:\\Users\\you\\Desktop (4 items)", "Projects/", "YSSLabs.lnk  (1.2 KB, 2026-12-11 09:12)",
        "notes.txt  (3.4 KB, 2026-12-10 22:40)", "receipt.pdf  (88.1 KB, 2026-12-09 15:03)"].join("\n"),
      web_search: ["Web search (demo): llama.cpp latest release", "1. Releases · ggml-org/llama.cpp", "   https://github.com/ggml-org/llama.cpp/releases",
        "   The newest numbered builds with Windows CUDA 12.4 zips."].join("\n"),
      run_sandboxed: ["Python 3.12.8", "3 tests passed", "[sandbox: wiped]"].join("\n"),
      run_powershell: ["Name      Used (GB)     Free (GB)", "----      ---------     ---------",
        "C             277.6         188.1", "D              71.0         394.1"].join("\n"),
    }[b.name] || "Done (demo).";
    if (b.remember) {
      this.demoAccess();
      const rule = { tool: b.name, args: b.remember === "tool" ? null : JSON.stringify(b.args || {}), added: Date.now() / 1000 };
      if (b.remember === "chat") this.perm.chat_rules.push({ ...rule, chat: b.chat_id, title: b.chat_title });
      else this.perm.always.push(rule);
    }
    return { ok: true, output: out, truncated: false, exit_code: b.name === "run_powershell" ? 0 : undefined, ms: 240, host: "DEMO-PC" };
  }
  // the live browser (demo only): a small page drawn here, with a button that counts and a text field
  async liveTool(b) {
    const a = b.args || {};
    if (b.name === "browser" && a.action === "close" && this.lb) { this.lb = null; this.lbClosed = "The assistant closed the browser."; }
    if (a.action !== "close" && a.action !== "stop") {
      const now = Date.now() / 1000, fresh = !this.lb || this.lb.chat !== b.chat_id;
      if (fresh) {
        this.lb = { id: `demo${this.n++}`, chat: b.chat_id, state: "starting", step: "Starting the browser", step_since: now, control: "ai", paused: false,
          waiting: false, browser: false, url: "", title: "", where: "", size: { w: 1280, h: 800 }, click: null,
          app: { folder: "C:\\Users\\you\\Desktop\\Projects\\counter", port: 8000, state: "running" }, held: [], can_control: true, frame: 0, used: now, n: 0, len: 0 };
        await sleep(1800);
        if (!this.lb) return { ok: false, output: "The live browser was closed.", ms: 1800, host: "DEMO-PC" };
      }
      Object.assign(this.lb, { state: "ready", step: "", browser: b.name === "browser" || this.lb.browser, used: now });
      if (this.lb.browser && !this.lb.url) Object.assign(this.lb, { url: a.url || "http://yss-app:8000/", title: "Counter", where: "app" });
      while (this.lb && (this.lb.paused || this.lb.control === "person")) { this.lb.waiting = true; await sleep(200); }
      if (this.lb) { this.lb.waiting = false; if (a.action === "click") this.liveClick({ x: 200, y: 260 }, true); this.lb.frame++; }
    }
    const seen = b.name === "browser" && this.lb?.browser ? { shot: this.livePicture(), ...(a.action === "click" ? { item: 'button "Add one"' } : {}) } : {};
    return { ...seen, ok: true, output: b.name === "run_app" ? "Running on port 8000 (demo)." : "Counter (http://yss-app:8000/)\n[1] button \"Add one\"\n[2] field \"Your name\"", truncated: false, ms: 1900, host: "DEMO-PC" };
  }
  liveClick(p, ai = false) {
    const s = this.lb;
    if (ai) s.click = { ...p, at: Date.now() / 1000 };
    if (p.x >= 80 && p.x <= 320 && p.y >= 220 && p.y <= 300) s.n += p.count || 1;
  }
  livePicture() {
    const s = this.lb, c = document.createElement("canvas"), g = c.getContext("2d");
    c.width = s.size.w; c.height = s.size.h;
    const box = (color, ...r) => { g.fillStyle = color; g.fillRect(...r); };
    const words = (t, x, y, size, color) => { g.fillStyle = color; g.font = `${size}px sans-serif`; g.fillText(t, x, y); };
    box("#ffffff", 0, 0, c.width, c.height);
    box("#1f4f8f", 0, 0, c.width, 90);
    words("Counter", 80, 60, 38, "#ffffff");
    words(`You pressed the button ${s.n} time${s.n === 1 ? "" : "s"}.`, 80, 170, 30, "#222222");
    box("#2f7d32", 80, 220, 240, 80);
    words("Add one", 135, 271, 32, "#ffffff");
    box("#888888", 80, 360, 500, 64);
    box("#ffffff", 82, 362, 496, 60);
    words(s.len ? "•".repeat(Math.min(30, s.len)) : "Your name", 100, 402, 28, s.len ? "#222222" : "#777777");
    return c.toDataURL("image/jpeg", 0.8);
  }
  async live({ chat, since = 0 }) {
    await sleep(30);
    const s = this.lb?.chat === chat ? this.lb : null, now = Date.now() / 1000;
    if (s?.control === "person") s.used = now;
    return { on: true, session: s ? { ...structuredClone(s), now, idle_left: Math.max(0, 600 - (now - s.used)) } : null,
      image: s?.browser && s.frame > since ? this.livePicture() : null, closed: s ? "" : this.lbClosed || "" };
  }
  async liveAction(b) {
    await sleep(80);
    const s = this.lb?.id === b.session ? this.lb : null;
    if (!s) throw new ApiError(404, "no_live_browser", "no live browser");
    if (b.action === "pause" || b.action === "resume") s.paused = b.action === "pause";
    if (b.action === "takeover" || b.action === "handback") s.control = b.action === "takeover" ? "person" : "ai";
    if (b.action === "snap") {
      const at = (role, label, sel, x, y, w, h) => ({ role, label, sel, x, y, w, h });
      return { ...await this.live({ chat: b.chat, since: s.frame }), snap: { image: this.livePicture(), why: "", items: [at("header", "Counter", "header.top", 0, 0, 1280, 90), at("heading", "Counter", "h1", 80, 25, 150, 45),
        at("form", "", "form#count", 60, 120, 560, 330), at("p", "You pressed the button", "p", 80, 140, 480, 40), at("button", "Add one", "button#add.main", 80, 220, 240, 80), at("field", "Your name", "input#name", 80, 360, 500, 64)] } };
    }
    if (b.action === "close") { this.lb = null; this.lbClosed = "You closed it."; }
    if (b.action === "input") {
      if (s.control !== "person") throw new ApiError(409, "not_in_control", "not in control");
      for (const e of b.events) {
        if (e.t === "click") this.liveClick(e);
        if (e.t === "text") s.len += e.text.length; // only how long it is
        if (e.t === "key" && e.key === "Backspace") s.len = Math.max(0, s.len - 1);
      }
      s.frame++;
    }
    return this.live({ chat: b.chat, since: s.frame - 1 });
  }
  async library() {
    await sleep(30);
    const kit = (name, title, what, category, mb, needs, installed, parts = []) => ({ name, title, what, category, mb, size: mb >= 1000 ? `about ${mb / 1000} GB` : `about ${mb} MB`,
      kind: name === "docker" ? "docker" : category === "voice" ? "voice" : "kit", needs, installed, busy: false, step: "", error: "", note: "", parts });
    const p = (name, by, source, size) => ({ name, by, source, size, sha256: "(demo)" });
    this.lib ||= { can_edit: true, docker_running: true, job: null,
      categories: { base: "Needed by most", web: "Web and apps", make: "Making and inspecting", voice: "Voice", lab: "Model comparison", train: "Training" },
      software: [kit("docker", "Docker Desktop", "Runs the assistant's tools in a virtual machine, away from your files", "base", 600, [], true, [p("Docker Desktop", "Docker Inc", "docker.com", "about 600 MB")]),
        kit("browser", "Isolated browser", "Opens web pages and tries out what the assistant builds", "web", 2000, ["docker"], true, [p("Chromium browser image", "Microsoft", "mcr.microsoft.com", "about 2 GB")]),
        kit("node", "Node.js", "Runs apps written in JavaScript, and checks JavaScript files for mistakes", "web", 80, ["docker"], true, [p("Node.js 22", "the Node.js project's official image", "Docker Hub", "about 80 MB")]),
        kit("cad", "CAD tools", "Makes and reads exact 3D parts (STEP, STL)", "make", 400, ["docker", "browser"], false, [p("CadQuery", "the CadQuery project", "pypi.org", "about 400 MB")]),
        kit("ghidra", "Ghidra", "Looks inside programs: what they do, why they fail", "make", 710, ["docker"], false, [p("Ghidra 12.2", "the US National Security Agency's open-source project", "github.com", "570 MB")]),
        kit("listen", "Speech to text", "Turns what you say into text, on this PC", "voice", 160, [], true, [p("whisper.cpp", "the whisper.cpp project", "github.com", "about 10 MB")]),
        kit("speak", "Natural voice", "Reads answers aloud with a natural voice made on this PC", "voice", 90, [], false, [p("Piper", "the Piper project", "github.com", "about 90 MB")]),
        kit("media", "Video tools", "The model comparison tests with videos, sound and 3D models", "lab", 90, ["docker", "browser"], false, [p("Video packages", "several projects", "pypi.org", "about 90 MB")]),
        { ...kit("train_fast", "Training: Fast", "Trains on the graphics card (NVIDIA GeForce GTX 1060 6GB). Much quicker.", "train", 2634, [], false, [p("PyTorch 2.14.1 (CUDA 12.6)", "the PyTorch project", "download.pytorch.org", "2.6 GB")]),
          kind: "torch", can: true, why: "", note: "Picked for this PC: PyTorch CUDA 12.6 build." },
        { ...kit("train_simple", "Training: Simple", "Trains on the processor. Works on any PC, slower: good for tiny models.", "train", 137, [], false, [p("PyTorch 2.14.1 (processor)", "the PyTorch project", "download.pytorch.org", "126 MB")]),
          kind: "torch", can: true, why: "" }],
      functions: [["sandbox", "Run code safely", "Tries out scripts in a throwaway box that can't see your files.", ["docker"], true],
        ["browser", "Use a real browser", "Opens what it builds, clicks through it and shows you the picture.", ["docker", "browser"], true],
        ["node", "Try out Node.js apps", "Also starts apps that need Node.js, and finds mistakes in JavaScript files.", ["docker", "browser", "node"], null],
        ["cad", "Design CAD parts", "Makes exact parts from a description, measures them, and shows them in 3D.", ["docker", "browser", "cad"], true],
        ["decompile", "Look inside programs", "Reads a program's code without starting it.", ["docker", "ghidra"], true],
        ["train", "Train and make models", "Makes a new model from your own text, or trains one made here further. Fast or Simple, either is enough.", ["train_fast"], null],
        ["listen", "Talk to it", "The microphone button turns speech into text, only on this PC.", ["listen"], null],
        ["speak", "Hear answers", "Answers are read aloud in a natural voice.", ["speak"], null],
        ["media", "Test models with video and 3D", "The model comparison tests that make or cut videos and build 3D models.", ["docker", "browser", "media"], null]]
        .map(([name, title, what, needs, on]) => ({ name, title, what, needs, on, tools: [], example: "" })) };
    const j = this.lib.job;
    if (j?.state === "running") {
      j.secs = Math.round((Date.now() - j.t) / 1000);
      if (Date.now() - j.t > 1500 * (j.done.length + 1)) { this.lib.software.find((s) => s.name === j.now).installed = true; j.done.push(j.now); }
      j.now = j.todo[j.done.length] || "";
      if (!j.now) j.state = "done";
    }
    for (const f of this.lib.functions) f.missing = f.needs.filter((n) => !this.lib.software.find((s) => s.name === n).installed);
    return structuredClone(this.lib);
  }
  async libraryAct(b) {
    await this.library();
    if (b.action === "install") this.lib.job = { state: "running", todo: [...b.names], done: [], failed: {}, now: b.names[0], step: "Downloading and checking", secs: 0, t: Date.now() };
    if (b.action === "cancel" && this.lib.job) Object.assign(this.lib.job, { state: "stopped", now: "" });
    if (b.action === "switch") this.lib.functions.find((f) => f.name === b.function).on = b.on;
    return this.library();
  }
  async liveSettings() {
    await sleep(40);
    this.lbSet ||= { on: true, idle_minutes: 10, browser_mb: 1024, app_mb: 768, min_free_gb: 1.5, can_change: true, can_turn_off: true,
      limits: { idle_minutes: [1, 120], browser_mb: [512, 4096], app_mb: [128, 4096], min_free_gb: [0, 16] },
      can_install: true, kit: { installed: true, busy: false, step: "", secs: 0, error: "", parts: [] }, node: { installed: true, busy: false, step: "", secs: 0, error: "", parts: [] },
      ghidra: { installed: false, busy: false, step: "", secs: 0, error: "", parts: [
        { name: "Ghidra 12.2", by: "the US National Security Agency's open-source project", source: "github.com", size: "570 MB", sha256: "(demo)" },
        { name: "Java 25 (Eclipse Temurin)", by: "the Eclipse Foundation's official image", source: "Docker Hub (docker.io)", size: "about 140 MB", sha256: "(demo)" }] } };
    return structuredClone(this.lbSet);
  }
  async liveSettingsSave(b) {
    await this.liveSettings();
    for (const k of ["on", "idle_minutes", "browser_mb", "app_mb", "min_free_gb"]) if (k in b) this.lbSet[k] = b[k];
    return this.liveSettings();
  }
  // permissions (demo only, kept in memory): prompt mode + allowed forever / in a chat
  demoAccess() {
    this.perm ||= { prompt_mode: "standard", always: [], chat_rules: [] };
    return { mode: "everywhere", folders: [], ...this.perm };
  }
  async viewFiles() { throw new Error("The demo has no real files to look at."); }
  async checkTool(b) {
    const r = await this.demoRisk(b);
    const p = this.demoAccess();
    const key = JSON.stringify(b.args || {});
    const high = r.risk === "high";
    const saved = !high && (p.always.some((x) => x.tool === b.name && (x.args == null || x.args === key))
      || p.chat_rules.some((x) => x.tool === b.name && x.chat === b.chat_id && x.args === key));
    const ask = p.prompt_mode === "strict" || (p.prompt_mode !== "none" && (high || (p.prompt_mode === "standard" && r.risky)) && !saved);
    return { ...r, ask, how: ask ? null : saved ? "forever" : null, prompt_mode: p.prompt_mode,
      can_save: !high && p.prompt_mode !== "strict" };
  }
  async demoRisk(b) {
    const cmd = String(b.args?.command || "");
    if (/remove-item[^\n]*-recurse|reg\s+add|set-mppreference/i.test(cmd)) {
      return { risky: true, risk: "high", reasons: ["deletes folders with everything in them"], host: "DEMO-PC" };
    }
    if (b.name === "run_sandboxed") {
      const net = b.args?.network === true;
      return { risky: net, risk: net ? "medium" : "low", reasons: net ? ["the script can use the internet"] : [], host: "DEMO-PC" };
    }
    if (b.name === "run_app" || b.name === "browser") {
      const net = !!b.args?.install, out = b.args?.action === "send";
      return { risky: net || out, risk: net || out ? "medium" : "low", host: "DEMO-PC",
        reasons: net ? [`the install command can use the internet: ${b.args.install}`] : out ? ["sends: POST https://example.com/comment (24 bytes)"] : [] };
    }
    const risky = !["list_dir", "read_file", "system_info", "search_files", "web_search", "fetch_page"].includes(b.name);
    return { risky, risk: risky ? "medium" : "low", reasons: [], host: "DEMO-PC" };
  }
  async cancelTool() { return { ok: true }; }
  async logsInfo() { return { chat_log: true, history: true, can_change: true, chat_log_bytes: 18432, kinds: [] }; }
  async activity() {
    const t = Date.now() / 1000;
    return { entries: [
      { t: t - 60, kind: "tool", action: "list_dir", tool: "list_dir", user: "you", ok: true, args: { path: "C:\\Users\\you\\Desktop" } },
      { t: t - 3600, kind: "access", action: "folders", user: "you", ok: true, details: { add: "C:\\Users\\you\\Documents" } },
      { t: t - 7200, kind: "signin", action: "sign in", user: "you", ok: true, details: { username: "you" } },
      { t: t - 9000, kind: "connection", action: "use", user: "you", ok: true, details: { server: "http://192.168.1.20:8080" } },
      { t: t - 9600, kind: "model", action: "auto-unload", user: "(idle timer)", ok: true, minutes: 30 },
    ] };
  }
  async logSettings(b) { return { ...(await this.logsInfo()), ...b }; }
  async notifyInfo() {
    this.ntfy ||= { on: false, topic: "", server: "https://ntfy.sh", when: "away", min_seconds: 30, title: true, errors: true, qr_svg: "" };
    return { ...this.ntfy, subscribe_url: this.ntfy.topic ? `${this.ntfy.server}/${this.ntfy.topic}` : "" };
  }
  async notifySettings(b) {
    await this.notifyInfo();
    const { new_topic, ...rest } = b;
    Object.assign(this.ntfy, rest);
    if (new_topic || (this.ntfy.on && !this.ntfy.topic)) this.ntfy.topic = "yss-demo" + Math.random().toString(36).slice(2, 12);
    return this.notifyInfo();
  }
  async notifyTest() { return { sent: true }; }
  async notifyDone() { return { sent: false }; }
  async voiceInfo() {
    this.voice ||= { ready: true, engine: true, model: "base", threads: 4, can_edit: true, setup: null, max_seconds: 300,
      languages: ["auto", "en", "de", "es", "fr"],
      models: [{ name: "base", label: "Fast (148 MB)", note: "Quick on a CPU; good for clear speech.", size: 147951465, have: true },
        { name: "small", label: "Better (488 MB)", note: "Fewer mistakes, about three times slower.", size: 487601967, have: false },
        { name: "turbo", label: "Best (574 MB)", note: "Most accurate, slowest on a CPU.", size: 574041195, have: false }] };
    return this.voice;
  }
  async voiceSettings(b) {
    const v = await this.voiceInfo();
    if (b.model && !b.action) v.model = b.model;
    if (b.action === "setup") v.models.find((m) => m.name === b.model).have = true;
    return v;
  }
  async transcribe(blob) {
    await new Promise((r) => setTimeout(r, 600));
    return { text: blob.size > 2000 ? "What's a good way to find the largest files on my PC?" : "", seconds: (blob.size - 44) / 32000, ms: 600 };
  }
  async chatLog() { return '{"t": 0, "u": "you", "c": "demo", "r": "u", "x": "hello"}\n'; }
  async toolsAccess(b = {}) {
    const p = this.demoAccess() && this.perm;
    if (b.prompt_mode) p.prompt_mode = b.prompt_mode;
    if (b.revoke_all) { p.always = []; p.chat_rules = []; if (["none", "minimal"].includes(p.prompt_mode)) p.prompt_mode = "standard"; }
    if (b.remove_chat) p.chat_rules = p.chat_rules.filter((x) => x.chat !== b.remove_chat);
    if (b.remove_rule) {
      const same = (x) => x.tool === b.remove_rule.tool && x.args === b.remove_rule.args && (x.chat || null) === (b.remove_rule.chat || null);
      p.always = p.always.filter((x) => !same(x));
      p.chat_rules = p.chat_rules.filter((x) => !same(x));
    }
    return { access: this.demoAccess() };
  }
  // chains (demo only, kept in memory; the real checks are in chains.py)
  chainData() {
    return this._chains ||= { version: 0, can_edit: true, chains: readyChains(), calls: { on: false, profiles: [], max: 8, reload: true },
      improve: { new_chats: false, mode: "show", profile: "", instructions: "" }, problems: [], notice: "" };
  }
  async chains() { await sleep(40); return structuredClone(this.chainData()); }
  async chainsAction(b) {
    await sleep(60);
    const d = this.chainData();
    const bad = (m, status = 400, code = "bad_request") => { throw new ApiError(status, code, m); };
    if (!d.can_edit) bad("only an admin can change chains", 403, "admin_only");
    if (b.version !== d.version) throw new ApiError(409, "stale", "the chains were changed somewhere else in the meantime, so nothing was saved.", { current: structuredClone(d) });
    const find = (id) => { const i = d.chains.findIndex((c) => c.id === id); return i < 0 ? bad("that chain isn't there any more", 404, "not_found") : i; };
    if (b.action === "save") {
      const c = structuredClone(b.chain), i = c.id ? find(c.id) : d.chains.length;
      if (d.chains.some((x, j) => j !== i && x.name.toLowerCase() === c.name.trim().toLowerCase())) bad(`there already is a chain called "${c.name}"; choose another name`);
      for (const [n, s] of c.steps.entries()) {
        if (s.instructions.length > 8000) bad(`step ${n + 1} (${s.name}): the instructions is longer than 8,000 characters`);
        if (!Number.isInteger(s.rounds) || s.rounds < 0 || s.rounds > 100) bad(`step ${n + 1} (${s.name}): the number of rounds must be a whole number from 0 to 100`);
        if (s.kind === "check" && s.found === "fix" && !c.steps.slice(0, n).some((w) => w.kind === "work")) bad(`step ${n + 1} (${s.name}): no work step comes before this check, so nothing could fix what it finds.`);
      }
      d.chains[i] = { ...c, name: c.name.trim(), id: c.id || `c${Date.now().toString(36)}${i}`, ready: !!d.chains[i]?.ready };
    } else if (b.action === "delete") d.chains.splice(find(b.id), 1);
    else if (b.action === "calls") d.calls = structuredClone(b.calls);
    else if (b.action === "improve") d.improve = structuredClone(b.improve);
    else if (b.action === "restore_ready") {
      for (const c of readyChains()) {
        const i = d.chains.findIndex((x) => x.id === c.id);
        if (i < 0 && (!b.id || b.id === c.id)) d.chains.push(c);
        else if (b.id === c.id) d.chains[i] = c;
      }
    } else bad("unknown action");
    d.version++;
    d.notice = "";
    return structuredClone(d);
  }
  // schedules (demo only, kept in memory)
  async schedules() {
    const now = Date.now() / 1000;
    this._sched ||= { on: true, paused_all: false, can_resume: true, admin: true,
      limits: { min_minutes: 5, max_jobs: 20, expire_days: 30, max_expire_days: 365, allow_commands: false },
      jobs: [
        { id: "s1a2b3c4d5", person: "you", tool: "fetch_page", args: { url: "https://example.com/status" }, title: "Status page each morning",
          when: "weekdays at 08:00", enabled: true, reason: "", next_run: now + 5 * 3600, last_run: now - 19 * 3600, last_ok: true,
          runs: 6, fails: 0, expires: now + 24 * 86400, risk: "low", signed: true },
        { id: "s9f8e7d6c5", person: "you", tool: "copy_path", args: { source: "C:\\Users\\you\\Documents\\notes.txt", destination: "C:\\Users\\you\\Backup" },
          title: "Back up my notes", when: "every day at 22:00", enabled: false, reason: "paused after 3 failed runs in a row", next_run: null,
          last_run: now - 2 * 3600, last_ok: false, runs: 9, fails: 3, expires: now + 10 * 86400, risk: "medium", signed: true }] };
    return structuredClone(this._sched);
  }
  async scheduleResults() {
    return { results: [{ at: Date.now() / 1000 - 19 * 3600, ok: true, output: "Example Domain\n\nAll systems normal." }] };
  }
  async scheduleAction(b) {
    await this.schedules();
    const j = this._sched.jobs.find((x) => x.id === b.id);
    if (b.action === "pause" && j) Object.assign(j, { enabled: false, reason: "paused by you" });
    if (b.action === "resume" && j) Object.assign(j, { enabled: true, reason: "", fails: 0, next_run: Date.now() / 1000 + 3600 });
    if (b.action === "remove") this._sched.jobs = this._sched.jobs.filter((x) => x !== j);
    if (b.action === "pause_all") this._sched.paused_all = true;
    if (b.action === "resume_all") this._sched.paused_all = false;
    if (b.action === "run_now") return { ok: true, output: "Example Domain" };
    return { ok: true, job: j };
  }
  // Google Calendar (demo only): calendar.js talks to /api/calendar through the generic req()
  async req(method, path, body = {}) {
    if (path === "/api/models") return this.modelsDemo(method, body);
    if (!path.startsWith("/api/calendar")) throw new ApiError(404, "not_found", "not in the demo");
    const ask = (r, c) => ({ read: r, change: c, delete: c, invite: c });
    this.cal ||= { configured: true, connected: true, account: "you@gmail.com", granted: "change", connected_at: Date.now() / 1000 - 86400,
      encrypted: true, use: "this_pc", access: "change", calendars: ["primary"],
      ask: { none: ask(false, false), minimal: ask(false, false), standard: ask(false, true), strict: ask(true, true) },
      signing_in: false, levels: ["read", "change", "full"], kinds: ["read", "change", "delete", "invite"],
      modes: ["none", "minimal", "standard", "strict"], allowed: true, reason: "", local: true, admin: true };
    this.cal.default_ask ||= structuredClone(this.cal.ask);
    if (method === "GET") return this.cal;
    if (body.action === "disconnect") { this.cal.connected = false; return { ok: true, revoked_at_google: true }; }
    if (body.action === "calendars") return { items: [{ id: "primary", name: "Me", role: "owner" }, { id: "team@group.calendar.google.com", name: "Team", role: "writer" }] };
    if (body.action === "settings") {
      for (const k of ["use", "access", "calendars"]) if (k in body) this.cal[k] = body[k];
      if (body.ask) for (const m of Object.keys(body.ask)) Object.assign(this.cal.ask[m], body.ask[m]);
      return this.cal;
    }
    return { ok: true };
  }
  // Models page (demo only): a few installed models, a small library, look-ups that answer from memory
  modelsDemo(method, b = {}) {
    const fit = (level, reason) => ({ level, reason });
    this.md ||= {
      can_edit: true, checked: "2026-12-14", queue: [], setup: null, loaded: "qwen4-35b",
      machine: { ram_gb: 42.8, vram_gb: 6, gpu: "Demo GPU 6 GB", disk_free_gb: 148.5, models_dir: "C:\\Users\\you\\YSSLabs\\models" },
      models: [
        { name: "qwen4-35b", source: "hf", ref: "unsloth/Qwen4-35B-A3B-GGUF", label: "unsloth/Qwen4-35B-A3B-GGUF [UD-Q4_K_XL]", quant: "UD-Q4_K_XL",
          mmproj: "F16", note: "", context: 65536, have: true, partial: false, bytes: 37.1e9, files: ["a.gguf", "b.gguf", "mmproj-F16.gguf"],
          folder: "models\\unsloth__Qwen4-35B-A3B-GGUF", profiles: ["chat", "code"], loaded: true, downloading: false,
          fit: fit("good", "mixture-of-experts (~3B per word): experts stay in memory, runs at a usable speed") },
        { name: "qwen36-35b", source: "hf", ref: "unsloth/Qwen3.6-35B-A3B-GGUF", label: "unsloth/Qwen3.6-35B-A3B-GGUF [UD-Q4_K_M]", quant: "UD-Q4_K_M",
          mmproj: "F16", note: "", context: 32768, have: true, partial: false, bytes: 23e9, files: ["Qwen3.6-35B-A3B-UD-Q4_K_M.gguf", "mmproj-F16.gguf"],
          folder: "models\\unsloth__Qwen3.6-35B-A3B-GGUF", profiles: [], loaded: false, downloading: false,
          fit: fit("good", "mixture-of-experts (~3B per word): experts stay in memory, runs at a usable speed") },
        { name: "gemma4-e4b", source: "ollama", ref: "gemma4:e4b", label: "ollama gemma4:e4b", quant: null, mmproj: "projector", note: "",
          context: 32768, have: false, partial: false, bytes: 0, files: [], folder: "models\\ollama__gemma4_e4b", profiles: [], loaded: false, downloading: false },
      ],
      orphans: [{ path: "old__Model-GGUF", bytes: 4.2e9, folder: true, files: 2 }],
      library: [
        { id: "gemma-4-26b-a4b-qat", name: "Gemma 4 26B-A4B (Google QAT)", maker: "Google", license: "apache-2.0", about: "Google's own 4-bit file. Mixture-of-experts with image input.",
          source: { hf: "google/gemma-4-26B-A4B-it-qat-q4_0-gguf", quant: "q4_0" }, size_gb: 15.6, moe: true, total_b: 25.2, active_b: 4, vision: true,
          fit: fit("good", "mixture-of-experts (~4B per word): experts stay in memory, runs at a usable speed"), installed: false, listed: false },
        { id: "qwen3.8-27b", name: "Qwen3.8 27B", maker: "Qwen", license: "apache-2.0", about: "Dense 27B model with image input.",
          source: { hf: "unsloth/Qwen3.8-27B-GGUF", quant: "UD-Q4_K_XL" }, size_gb: 17.7, moe: false, total_b: 27.3, vision: true,
          fit: fit("slow", "dense 27.3B: every word uses all of it, much slower than the MoE models here"), installed: false, listed: false },
        { id: "gpt-oss-120b", name: "gpt-oss 120B", maker: "OpenAI", license: "apache-2.0", about: "The big gpt-oss mixture-of-experts model.",
          source: { hf: "ggml-org/gpt-oss-120b-GGUF", quant: "MXFP4" }, size_gb: 63.4, moe: true, total_b: 116.8, vision: false,
          fit: fit("too_big", "about 63 GB; this PC has 43 GB of memory"), installed: false, listed: false },
        { id: "ollama-phi4-mini", name: "Phi-4 mini", maker: "Microsoft", license: "mit", about: "From the Ollama library.",
          source: { ollama: "phi4-mini:latest" }, size_gb: 2.5, moe: false, total_b: 3.8, vision: false,
          fit: fit("good", "fits on the graphics card: fast"), installed: false, listed: false },
      ],
    };
    const org = (vendor, by, trust = "known", changed = false) => ({ vendor, by, org: by, trust, changed, verified: trust === "official" });
    if (!this.md.auto) {
      const [a, b1] = this.md.models, checks = [{ what: "format", ok: true, text: "It is a real GGUF file: data only, nothing in it is run as a program" },
        { what: "source", ok: true, text: "Byte for byte the file its publisher put up (SHA-256)" }, { what: "defender", ok: true, text: "Windows Defender found no threats" }];
      a.origin = b1.origin = org("Qwen", "Unsloth");
      a.check = { at: Date.now() / 1000 - 3600, level: "ok", checks };
      this.md.models[2].origin = org("Google", "Ollama");
      this.md.library.forEach((e, i) => { e.origin = i ? org(e.maker, e.source.ollama ? "Ollama" : "Unsloth") : org("Google", "Google", "official"); e.tags = i === 1 ? ["reasoning", "code"] : ["chat"]; });
      const p = (label, id, name, more) => ({ label, id, name, size_gb: 15.6, fit: fit("good", ""), have: false, loaded: false, origin: org("Google", "Google", "official"),
        why: "Mixture-of-experts (~4B per word): experts stay in memory, runs at a usable speed", ...more });
      const now = { size_gb: 26.4, have: true, loaded: true, listed_as: "qwen4-35b", origin: org("Qwen", "Unsloth") };
      this.md.auto = { mode: "offer", advice: null, picks: { everyday: p("Everyday", "qwen4-35b-a3b", "Qwen4 35B-A3B", now), code: p("Coding", "qwen4-35b-a3b", "Qwen4 35B-A3B", now),
        pictures: p("Pictures", "gemma-4-26b-a4b-qat", "Gemma 4 26B-A4B (Google QAT)"), quick: p("Quick answers", "ollama-phi4-mini", "Phi-4 mini", { size_gb: 2.5, origin: org("Microsoft", "Ollama"), why: "Fits on the graphics card: fast" }) } };
    }
    const d = this.md;
    if (method === "GET") return structuredClone(d);
    if (b.action === "auto") { d.auto.mode = b.mode; return { ok: true, mode: b.mode }; }
    if (b.action === "check") { const r = d.models.find((x) => x.name === b.name); r.check = { ...d.models[0].check, at: Date.now() / 1000 }; return { ok: true }; }
    if (b.action === "use") { const p = Object.values(d.auto.picks).find((x) => x.id === b.id); return { ok: true, name: p.name, have: p.have, queued: false }; }
    if (b.action === "search") return { ok: true, results: [{ repo: "unsloth/Qwen3-Coder-30B-A3B-Instruct-GGUF", downloads: 1334463, likes: 900, updated: "2025-07-31", moe: true }] };
    if (b.action === "look") {
      return { ok: true, found: { kind: "hf", repo: "google/gemma-4-26B-A4B-it-qat-q4_0-gguf", quant: "gemma-4-26B_q4_0-it", moe: true, guessed: false,
        quants: [{ quant: "gemma-4-26B_q4_0-it", label: "q4_0", files: 1, bytes: 14.44e9, fit: fit("good", "") }],
        mmproj: ["gemma-4-26B-it-mmproj.gguf"], mmproj_pick: "gemma-4-26B-it-mmproj.gguf", size_gb: 14.4,
        fit: fit("good", "mixture-of-experts (~4B per word): experts stay in memory, runs at a usable speed"), name: "gemma-4-26b-a4b-qat", context: 32768 } };
    }
    if (b.action === "install") {
      d.models.push({ name: b.name, source: "hf", ref: b.found.repo, label: `${b.found.repo} [${b.quant}]`, quant: b.quant, mmproj: b.mmproj || null,
        note: "", context: b.context, have: false, partial: true, bytes: 1.2e9, files: [], folder: "models\\new", profiles: b.profile ? [b.profile] : [],
        loaded: false, downloading: !!b.download });
      if (b.download) d.setup = { state: "running", model: b.name, step: "model", file: "gemma-4-26B_q4_0-it.gguf", done: 1.2e9, total: 14.44e9, rate: 38.5, phase: "download" };
      return { ok: true, name: b.name, profile: b.profile, queued: false, ...structuredClone(d) };
    }
    if (b.action === "remove") {
      const r = d.models.find((x) => x.name === b.name);
      d.models = d.models.filter((x) => x !== r);
      return { ok: true, freed: r?.bytes || 0, files: r?.files || [], failed: [], ...structuredClone(d) };
    }
    if (b.action === "remove_orphan") {
      const o = d.orphans.find((x) => x.path === b.path);
      d.orphans = d.orphans.filter((x) => x !== o);
      return { ok: true, freed: o?.bytes || 0, ...structuredClone(d) };
    }
    if (b.action === "cancel") d.setup = { ...d.setup, state: "stopped" };
    return { ok: true, ...structuredClone(d) };
  }
  async gmail() {
    this.gm ||= { on_here: true, configured: true, connected: true, email: "you@gmail.com", level: "draft", granted: "send",
      effective: "draft", ask_every_send: true, recipients: [], connected_at: Date.now() / 1000 - 86400, connecting: false, this_pc: true,
      levels: { off: "Off", read: "Read only", draft: "Read + write drafts", send: "Read, drafts + send" } };
    return this.gm;
  }
  async gmailAction(b = {}) {
    const g = await this.gmail();
    if (b.action === "disconnect") Object.assign(g, { connected: false, level: "off", effective: "off", granted: "off", email: "" });
    if (b.action === "set") {
      Object.assign(g, Object.fromEntries(Object.entries(b).filter(([k]) => ["level", "ask_every_send", "recipients"].includes(k))));
      const r = { off: 0, read: 1, draft: 2, send: 3 };
      g.effective = r[g.level] <= r[g.granted] ? g.level : g.granted;
    }
    if (b.action === "connect") throw new ApiError(400, "demo", "The demo can't sign in to Google.");
    return g;
  }
  async toolsLog() { return { entries: [{ t: Date.now() / 1000 - 60, user: "you", tool: "list_dir", args: { path: "~/Desktop" }, ok: true }] }; }
  async chatStream(body, { signal, onDelta, onProgress, onWords }) {
    if (this.engine.state !== "ready") throw new ApiError(503, "engine_loading", "model is loading");
    if (body.logprobs) {
      const on = body.messages.at(-1).role === "assistant";
      if (body.chat_template_kwargs?.enable_thinking) for (const w of ["A", " simple", " question", "."]) { await sleep(20, signal); onWords?.([demoWord(w, .9, [[" short", .06]])], true); }
      for (const w of on ? [[" on", .7, [[" at", .2]]], [" some", .8], [" evenings", .6, [[" days", .3]]], [".", .99]]
        : [["The", .97, [["A", .02]]], [" sky", .62, [[" sea", .3]]], [" is", .98], [" blue", .4, [[" green", .45], [" grey", .1]]], [" today", .55, [["", .4]]], [".", .99]]) {
        await sleep(20, signal); onDelta({ reasoning: "", content: w[0] }); onWords?.([demoWord(...w)], false);
      }
      return { finish: "stop", toolCalls: [], timings: null, usage: null };
    }
    const askedNow = body.messages.at(-1)?.content;
    if (/^You shorten /.test(body.messages[0]?.content || "") || /^\[From the app, not from the person: your memory is nearly full/.test(typeof askedNow === "string" ? askedNow : "")) { // condensing
      const total = Math.ceil(body.messages.at(-1).content.length / 3.6);
      for (const k of [0.25, 0.5, 0.75, 1]) { await sleep(350, signal); onProgress?.({ reading: { total, cache: 0, processed: Math.round(total * k), ms: 0 } }); }
      const words = "- The demo's short version of an older message.".split(/(?<= )/);
      for (const [i, w] of words.entries()) { await sleep(120, signal); onProgress?.({ timings: { prompt_n: total, predicted_n: i + 1 } }); onDelta({ reasoning: "", content: w }); }
      return { finish: "stop", toolCalls: [], timings: null, usage: null };
    }
    if (/You are planning together with the person/.test(body.messages[0]?.content || "")) {
      const said = String(body.messages.findLast((m) => m.role === "user")?.content || "");
      const text = /^(My answers|I changed|Change the plan|That's enough)/.test(said) ? DEMO_PLAN : DEMO_QUESTIONS;
      for (const w of text.split(/(?<= )/)) { await sleep(12, signal); onDelta({ reasoning: "", content: w }); }
      return { finish: "stop", toolCalls: [], timings: { prompt_n: 900, prompt_per_second: 180, predicted_n: 220, predicted_per_second: 14 }, usage: null };
    }
    const last = body.messages.at(-1);
    const tool = (name, args) => ({ finish: "tool_calls", toolCalls: [{ id: `call_demo_${name}`, name, arguments: JSON.stringify(args) }], timings: null, usage: null });
    if (body.tools && last.role === "user" && /\bnotes?\b|remember/i.test(typeof last.content === "string" ? last.content : "")) {
      await sleep(300, signal);
      return tool("working_notes", { mode: "replace", content: "- Goal: fix the SSH/FTP traffic view in NetScanPro.pyw\n- Found: capture loop in lines 545-600\n- Left: edit_file the filter, then test" });
    }
    if (body.tools && last.role === "user" && /live browser|click/i.test(typeof last.content === "string" ? last.content : "")) {
      await sleep(300, signal);
      return tool("browser", /click/i.test(last.content) ? { action: "click", n: 1 } : { action: "open", url: "http://yss-app:8000/" });
    }
    if (body.tools && last.role === "user" && /desktop|disk|clean|files?\b|search|web|sandbox|test/i.test(typeof last.content === "string" ? last.content : "")) {
      await sleep(400, signal);
      for (const w of "Let me look first. ".split(/(?<= )/)) { await sleep(40, signal); onDelta({ reasoning: "", content: w }); }
      if (/search|web/i.test(last.content)) return tool("web_search", { query: "llama.cpp latest release" });
      if (/sandbox|test/i.test(last.content)) {
        return tool("run_sandboxed", { os: "linux", language: "bash", code: "python3 --version\npython3 -m unittest -q", network: /internet|network/i.test(last.content) });
      }
      if (/clean/i.test(last.content)) return tool("run_powershell", { command: "Remove-Item \"$env:TEMP\\*\" -Recurse -Force" }); // a high-risk card
      return /disk/i.test(last.content) ? tool("run_powershell", { command: "Get-PSDrive -PSProvider FileSystem | Select Name, Used, Free" })
        : tool("list_dir", { path: "~/Desktop" });
    }
    if (last.role === "tool") {
      const text = last.tool_call_id === "call_demo_working_notes" ? "I've written down the goal and what I found, so I keep it even when older results are shortened."
        : last.tool_call_id === "call_demo_list_dir"
        ? "Your Desktop has a **Projects** folder, the assistant's shortcut, `notes.txt` and a PDF receipt. Want me to open `notes.txt`?"
        : last.tool_call_id === "call_demo_browser" ? "The page is open in the live browser. You can watch it above the message box, or press **Take control** to use it yourself."
        : last.content.startsWith("The user denied") ? "OK, I didn't run it. What would you like instead?"
          : last.tool_call_id === "call_demo_web_search" ? "The newest llama.cpp builds are on its GitHub releases page (github.com/ggml-org/llama.cpp/releases)."
            : last.tool_call_id === "call_demo_run_sandboxed" ? "All 3 tests passed in a Linux sandbox; nothing on your PC was touched."
              : "Drive **C:** has about 188 GB free and **D:** about 394 GB free.";
      for (const w of text.split(/(?<= )/)) { await sleep(30, signal); onDelta({ reasoning: "", content: w }); }
      return { finish: "stop", timings: null, usage: null };
    }
    const hasImg = Array.isArray(last.content) && last.content.some((p) => p.type === "image_url");
    const r = hasImg ? { think: "Look at the image and describe what stands out.", text: "This is the demo preview, so I can't really see the image, but in the real app the vision model reads it. You'd get a description of what's in it and an answer to your question here." }
      : REPLIES[this.n++ % REPLIES.length];
    const t0 = performance.now();
    await sleep(350, signal);
    let n = 0;
    if (r.think && body.reasoning !== false) {
      for (const w of r.think.split(/(?<= )/)) { await sleep(22 + Math.random() * 30, signal); onDelta({ reasoning: w, content: "" }); n++; }
    }
    for (const w of r.text.split(/(?<=[ \n])/)) { await sleep(18 + Math.random() * 40, signal); onDelta({ reasoning: "", content: w }); n++; }
    const ms = performance.now() - t0;
    const pn = JSON.stringify(body.messages).length / 4 | 0;
    return { finish: "stop", usage: null,
      timings: { prompt_n: pn, prompt_ms: pn / 0.14, prompt_per_second: 140 + Math.random() * 10, predicted_n: n, predicted_ms: ms, predicted_per_second: n / (ms / 1000), cache_n: 0 } };
  }
}

const demoWord = (token, p, alts = []) => {
  const row = (t, q) => ({ token: t, bytes: [...new TextEncoder().encode(t)], logprob: Math.log(q) });
  return { ...row(token, p), top_logprobs: [row(token, p), ...alts.map(([t, q]) => row(t, q))] };
};

const FENCE = "`".repeat(3);
const DEMO_QUESTIONS = `I looked at your folder: there are 4,200 photos in 31 folders. Two things decide how the plan looks.

${FENCE}questions
${JSON.stringify({ questions: [{ q: "Should the photos be moved or copied?", why: "Copying needs 38 GB more room", options: ["Move them", "Copy them"] }, { q: "What should be sorted out as well?", why: "", options: ["Exact doubles", "Blurry ones", "Screenshots"], many: true }] })}
${FENCE}`;
const DEMO_PLAN = `Here is the plan. Your photos are copied first, so nothing can get lost.

${FENCE}plan
${JSON.stringify({ goal: "All photos sorted by year and month in Pictures/Sorted, exact doubles set aside.", decided: ["Photos are moved, after a safety copy of the list", "Without a date in the photo, the file's date counts"], phases: [{ name: "Take stock", do: "List every photo with its size, date and checksum in inventory.csv.", done: "inventory.csv has one line for each photo." }, { name: "Sort", do: "Make a folder for each year and month and move the photos there, as inventory.csv says.", done: "The number of photos before and after is the same." }, { name: "Set doubles aside", do: "Move exact doubles to Pictures/Doubles. Delete nothing.", done: "No checksum appears twice in Pictures/Sorted." }], risks: ["Two photos with the same name: the second gets a number."] })}
${FENCE}`;
