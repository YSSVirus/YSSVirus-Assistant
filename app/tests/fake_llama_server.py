#!/usr/bin/env python3
"""Test stand-in for llama-server: same endpoints and response shapes, canned answers, no model.

Used only by the tests (and the screenshot run) to check plumbing. It proves nothing about model
quality or speed.

Environment knobs:
  FAKE_DIALECT=new|old   which --help to print (new: --lora-scaled FNAME:SCALE, no --no-mmap)
  FAKE_LOAD_SECONDS=N    /health answers 503 "Loading model" for N seconds after start
  FAKE_DELAY=S           seconds between streamed chunks (default 0.01)
  FAKE_LOG=path          append one JSON line per request body, plus {"cancelled": true} events
"""
import json
import os
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HELP_NEW = """usage: llama-server [options]
-m,    --model FNAME                    model path
--host HOST                             ip address to listen
--port PORT                             port to listen (default: 8080)
-c,    --ctx-size N                     size of the prompt context
-ngl,  --gpu-layers N                   number of layers to store in VRAM
--alias STRING                          set alias for model name
--jinja, --no-jinja                     use jinja template for chat (default: enabled)
--ui, --webui, --no-ui, --no-webui      whether to enable the Web UI (default: enabled)
-cmoe, --cpu-moe                        keep all Mixture of Experts weights in the CPU
-ncmoe, --n-cpu-moe N                   keep the MoE weights of the first N layers in the CPU
--load-mode MODE                        how to load the model (default: auto)
--mmproj FILE                           path to a multimodal projector file
--no-mmproj-offload                     do not offload multimodal projector to GPU
--lora FNAME                            path to LoRA adapter
--lora-scaled FNAME:SCALE,...           path to LoRA adapter with user defined scaling
-kvo,  --kv-offload, -nkvo, --no-kv-offload  keep the KV cache on the GPU
-ctk,  --cache-type-k TYPE              KV cache data type for K
-ctv,  --cache-type-v TYPE              KV cache data type for V
-t,    --threads N                      number of threads
"""
HELP_OLD = HELP_NEW.replace("--lora-scaled FNAME:SCALE,...  ", "--lora-scaled FNAME SCALE      ").replace(
    "--load-mode MODE                        how to load the model (default: auto)",
    "--no-mmap                               do not memory-map model")

argv = sys.argv[1:]
if "--help" in argv:
    print(HELP_OLD if os.environ.get("FAKE_DIALECT") == "old" else HELP_NEW)
    sys.exit(0)


def opt(name, default=None):
    return argv[argv.index(name) + 1] if name in argv else default


loras = []
i = 0
while i < len(argv):
    if argv[i] == "--lora-scaled":
        nxt = argv[i + 1]
        if ":" in nxt and (i + 2 >= len(argv) or argv[i + 2].startswith("-")):
            path, scale = nxt.rsplit(":", 1)
            i += 2
        else:
            path, scale = nxt, argv[i + 2]
            i += 3
        loras.append({"id": len(loras), "path": path, "scale": float(scale)})
    else:
        i += 1

ALIAS = opt("--alias", "fake")
N_CTX = int(opt("-c", "4096"))
VISION = "--mmproj" in argv
STARTED = time.time()
LOAD = float(os.environ.get("FAKE_LOAD_SECONDS", "0"))
DELAY = float(os.environ.get("FAKE_DELAY", "0.01"))
LOG = os.environ.get("FAKE_LOG")

MARKDOWN = """Here is a quick comparison:

| Method | Lookup | Notes |
|---|---|---|
| Chaining | O(1) avg | lists per bucket |
| Open addressing | O(1) avg | probe sequence |

```python
def add(a: int, b: int) -> int:
    return a + b
```

Done."""


def log(obj):
    if LOG:
        with open(LOG, "a") as f:
            f.write(json.dumps(obj) + "\n")


class H(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def send(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def loading(self):
        return time.time() - STARTED < LOAD

    def do_GET(self):
        if self.path == "/health":
            if self.loading():
                return self.send({"error": {"code": 503, "message": "Loading model"}}, 503)
            return self.send({"status": "ok"})
        if self.path == "/props":
            return self.send({"default_generation_settings": {"n_ctx": N_CTX}, "model_path": opt("-m", "fake.gguf"),
                              "modalities": {"vision": VISION}, "build_info": "b9999-fake", "total_slots": 1})
        if self.path == "/lora-adapters":
            return self.send(loras)
        if self.path == "/args":
            return self.send(argv)
        if self.path == "/slots":
            return self.send([{"id": 0, "n_ctx": N_CTX, "is_processing": False, **({"n_prompt_tokens": 42} if os.environ.get("FAKE_SLOTS") else {})},
                              {"id": 1, "n_ctx": N_CTX, "is_processing": False}])
        self.send({"error": "not found"}, 404)

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        log({"path": self.path, "body": req})
        if self.loading():
            return self.send({"error": {"code": 503, "message": "Loading model"}}, 503)
        if self.path == "/lora-adapters":
            for x in req:
                loras[x["id"]]["scale"] = x["scale"]
            return self.send(loras)
        if self.path.startswith("/slots/"):   # what was read, kept on disk
            f = os.path.join(os.environ["LLAMA_ARG_SLOT_SAVE_PATH"], req["filename"])
            if self.path.endswith("action=save"):
                with open(f, "w") as h:
                    h.write("42")
                return self.send({"n_saved": 42})
            with open(f) as h:
                return self.send({"n_restored": int(h.read())})
        if self.path == "/completion":
            return self.send({"content": "x", "timings": {"prompt_per_second": 50.0, "predicted_per_second": 9.5}})
        if self.path != "/v1/chat/completions":
            return self.send({"error": "not found"}, 404)
        last = req["messages"][-1]["content"]
        text = last if isinstance(last, str) else " ".join(p.get("text", "[image]") for p in last)
        tool_names = [t["function"]["name"] for t in req.get("tools") or []]
        call = None  # "use a tool" asks for system_info; "use a tool to run a command" for the shell tool
        cut = None   # "write a big file to <path>": a cut-off write_file first, then the file in two parts
        first_user = next((m.get("content") for m in req["messages"] if m.get("role") == "user"), "")
        if isinstance(first_user, str) and "write a big file to " in first_user and tool_names:
            path = first_user.split("write a big file to ", 1)[1].strip()
            said = text if req["messages"][-1].get("role") == "tool" else ""
            if not said and "slowly" in first_user:  # a long file written over ~12 s, for the progress display
                body = "".join(f"line {i}: print('hello from the fake model')\n" for i in range(1, 61))
                call = ("write_file", {"path": path.replace(" slowly", ""), "content": body})
                answer = "Writing it."
            elif not said:  # like llama-server when the call is cut off: part of it streamed, then this error
                call = ("write_file", None)
                cut = ('{"path": ' + json.dumps(path) + ', "content": "#!/usr/bin/env python3\\nimport os\\n',
                       "Failed to parse tool call arguments as JSON: [json.exception.parse_error.101] parse error at "
                       "line 1, column 19004: syntax error while parsing value - invalid string: missing closing quote")
                answer = "Writing it."
            elif "cut off" in said:
                # the app may have kept the lines typed so far and asks to go on with append_file
                call = ("append_file" if "Nothing is lost" in said else "write_file", {"path": path, "content": "part one\n" + "x" * 2000 + "\n"})
                answer = "Part one."
            elif said.startswith("Wrote") or (said.startswith("Added") and "Part two." not in json.dumps(req["messages"])):
                call = ("write_file", {"path": path, "content": "part two\n", "append": True})
                answer = "Part two."
            else:
                answer = f"[{ALIAS}] big file done: " + said[:80].replace("\n", " ")
        elif isinstance(first_user, str) and "fill a file with x at " in first_user and tool_names:
            # a stuck model: types x's into one write_file forever, until it's told it was looping
            path = first_user.split("fill a file with x at ", 1)[1].strip()
            said = text if req["messages"][-1].get("role") == "tool" else ""
            if not said:
                call = ("write_file", {"path": path, "content": "x" * 60000})
                answer = "I'll write it."
            elif "repeat set to the exact count" in said:
                call = ("write_file", {"path": path, "content": "x", "repeat": 17000})
                answer = "I'll write it with repeat instead."
            else:
                answer = f"[{ALIAS}] x file done: " + said[:80].replace("\n", " ")
        elif isinstance(first_user, str) and "keep running the same command" in first_user and tool_names \
                and req["messages"][-1].get("role") == "tool":
            # a stuck model: runs the exact same action again whatever comes back
            call = ("system_info", {})
            answer = "Again."
        elif req["messages"][-1].get("role") == "tool":
            answer = f"[{ALIAS}] tool said: " + text[:80].replace("\n", " ")
        elif tool_names and "keep running the same command" in text:
            call = ("system_info", {})
            answer = "Running it."
        elif "search_memory" in tool_names and "search your memory for " in text:  # the memory tool
            call = ("search_memory", {"query": text.split("search your memory for ", 1)[1].strip(" ?.")})
            answer = "Let me look."
        elif (m := re.search(r"call (\w+) with (\{.*\})", text, re.S)) and m.group(1) in tool_names:
            call = (m.group(1), json.loads(m.group(2)))  # any tool, with the arguments given in the message
            answer = "Calling it."
        elif tool_names and "use a tool" in text:
            shell = next((n for n in tool_names if n.startswith("run_")), None)
            call = (shell, {"command": "Write-Output fake-ok"}) if "command" in text and shell else ("system_info", {})
            if " to list " in text:  # "use a tool to list <folder>"
                call = ("list_dir", {"path": text.split(" to list ", 1)[1].strip()})
            answer = "Let me check."
        elif "markdown" in text:
            answer = MARKDOWN
        elif "long" in text:
            answer = " ".join(f"word{i}" for i in range(400))
        else:
            answer = f"[{ALIAS}] echo: {text}"
        head = req["messages"][0]["content"]
        if isinstance(head, str) and "<improved>" in head:  # the prompt helper
            said = re.search(r"<message>\n(.*)\n</message>", text, re.S)
            answer = (f"<improved>\nPlease do this carefully: {said.group(1) if said else ''}\n</improved>\n"
                      "<assumed>\n- you want it in English\n</assumed>")
        if not req.get("stream"):
            first = req["messages"][0]["content"]
            if isinstance(first, str) and first.startswith("You shorten an AI assistant's earlier answer"):
                return self.send({"choices": [{"message": {"role": "assistant", "content": "- fake condensed answer"},
                                               "finish_reason": "stop"}]})
            if isinstance(first, str) and first.startswith("You grade an AI assistant's work"):  # the test-run judge
                return self.send({"choices": [{"message": {"role": "assistant", "content":
                                  '{"score": 7, "reason": "fake judge"}'}, "finish_reason": "stop"}]})
            if isinstance(first, str) and first.startswith("You write test cases"):  # the Lab test generator
                user = req["messages"][-1]["content"]
                n = int(re.search(r"Write (\d+) test", user).group(1))
                H.gen_count = getattr(H, "gen_count", 0) + n
                tests = [{"name": f"Generated {H.gen_count - n + i + 1}",
                          "prompt": f"fake generated task {H.gen_count - n + i + 1}",
                          "checks": [{"kind": "contains", "value": "echo"},
                                     {"kind": "file_exists", "path": "out.txt"}, {"kind": "bogus", "value": "x"}],
                          "rubric": "fake rubric"} for i in range(n)]
                tests.append({"name": "broken", "prompt": ""})  # dropped by the parser
                return self.send({"choices": [{"message": {"role": "assistant", "content":
                                  "Here you go:\n" + json.dumps({"tests": tests})}, "finish_reason": "stop"}]})
            if isinstance(first, str) and first.startswith("You shorten a user's earlier message"):
                return self.send({"choices": [{"message": {"role": "assistant", "content": "- fake condensed message"},
                                               "finish_reason": "stop"}]})
            return self.send({"choices": [{"message": {"role": "assistant", "content": "Fake chat title"}}],
                              "timings": {"predicted_per_second": 20.0}})
        first = req["messages"][0]["content"]
        condensed = next((a for s, a in (("You shorten an AI assistant's earlier answer", "- fake condensed answer"),
                                         ("You shorten a user's earlier message", "- fake condensed message"))
                          if isinstance(first, str) and first.startswith(s)), None)  # condensing is streamed (v59)
        if condensed:
            answer, call, cut = condensed, None, None
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        pieces = [] if condensed else [{"reasoning_content": "Thinking about it… "}, {"reasoning_content": "done."}]
        words = answer.split(" ")
        pieces += [{"content": w + (" " if i < len(words) - 1 else "")} for i, w in enumerate(words)]
        if cut:
            pieces += [{"tool_calls": [{"index": 0, "id": "call_cut1", "type": "function", "function": {"name": call[0], "arguments": cut[0]}}]}]
            try:
                for d in pieces:
                    self.wfile.write(f"data: {json.dumps({'choices': [{'delta': d}]})}\n\n".encode())
                self.wfile.write(f"data: {json.dumps({'error': {'code': 500, 'message': cut[1], 'type': 'server_error'}})}\n\n".encode())
                self.wfile.flush()
            except (BrokenPipeError, ConnectionError):
                log({"cancelled": True})
            return
        slow = call is not None and "slowly" in str(first_user)
        # like llama-server: "return_progress" sends prompt_progress while the prompt is read, and
        # "timings_per_token" puts the counts so far in every chunk ("read slowly" in a message: ~2 s of reading)
        prompt_n = max(1, len(json.dumps(req["messages"])) // 4)
        cache_n = prompt_n // 2 if len(req["messages"]) > 3 else 0
        per_token = bool(req.get("timings_per_token"))
        n_out = [0]

        def timed(d):
            chunk = {"choices": [{"delta": d}]}
            if per_token:
                n_out[0] += 1
                chunk["timings"] = {"prompt_n": prompt_n - cache_n, "cache_n": cache_n, "predicted_n": n_out[0],
                                    "predicted_per_second": 12.5}
            return chunk
        if call:  # streamed like llama-server: the name first, the arguments in pieces
            args = json.dumps(call[1])
            n = 150 if slow else 2
            step = -(-len(args) // n)
            pieces += [{"tool_calls": [{"index": 0, "id": "call_fake1", "type": "function", "function": {"name": call[0], "arguments": ""}}]}]
            pieces += [{"tool_calls": [{"index": 0, "function": {"arguments": args[i:i + step]}}]} for i in range(0, len(args), step)]
        try:
            if req.get("return_progress"):
                read_slowly = "read slowly" in json.dumps(req["messages"])
                for k in range(1, 5):
                    done = cache_n + (prompt_n - cache_n) * k // 4
                    prog = {"total": prompt_n, "cache": cache_n, "processed": done, "time_ms": 100 * k}
                    self.wfile.write(f"data: {json.dumps({'choices': [], 'prompt_progress': prog})}\n\n".encode())
                    self.wfile.flush()
                    time.sleep(0.5 if read_slowly else DELAY)
            for d in pieces:
                self.wfile.write(f"data: {json.dumps(timed(d))}\n\n".encode())
                self.wfile.flush()
                time.sleep(0.08 if slow and "tool_calls" in d else DELAY)
            final = {"choices": [{"delta": {}, "finish_reason": "tool_calls" if call else "stop"}],
                     "timings": {"prompt_n": prompt_n - cache_n if per_token else 40, "prompt_ms": 400,
                                 "prompt_per_second": 100.0, "cache_n": cache_n if per_token else 0,
                                 "predicted_n": n_out[0] if per_token else len(words), "predicted_ms": 1000,
                                 "predicted_per_second": 12.5}}
            self.wfile.write(f"data: {json.dumps(final)}\n\ndata: [DONE]\n\n".encode())
            self.wfile.flush()
        except (BrokenPipeError, ConnectionError):  # Windows raises ConnectionAbortedError
            log({"cancelled": True})


port = int(opt("--port", "8080"))
ThreadingHTTPServer((opt("--host", "127.0.0.1"), port), H).serve_forever()
