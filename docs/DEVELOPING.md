# For developers

## Layout

| Folder | What's there |
|---|---|
| `app/` | The program: Python (standard library only) and `config.toml` |
| `app/web/` | The page: plain HTML, CSS and JavaScript, no build step |
| `app/installer/` | Builds the Windows Setup exe ([details](../app/installer/README.md)) |
| `app/android/` | The phone app ([details](../app/android/README.md)) |
| `app/tests/` | Tests; they need no model, graphics card or internet |
| `app/labtests/` | The tasks model comparison gives to models |
| `download/` | The finished Setup exe and Android app, with checksums |

`gateway.py` is the web server, `aictl.py` starts the engine and is the `ai` command, `tools.py` holds the actions the AI can use, `web/js/chat.js` is the chat itself.

## Run it from source

```powershell
cd app
python aictl.py start web
```

To look at the page without a model, open it with `/?demo` at the end of the address.

## Tests

```powershell
cd app
python -m unittest discover -s tests
```

One after another they take a while; every `test_*.py` file also runs on its own. The page tests run in a browser: serve the `app` folder (`python -m http.server 8812 --bind 127.0.0.1`), open `http://127.0.0.1:8812/web/?demo` and run this in the console (an empty list means passed):

```js
(await import("/tests/run_browser_cases.mjs")).runAll().then(console.log)
```

## Build Setup

```powershell
powershell -ExecutionPolicy RemoteSigned -File app\installer\build.ps1 -Out download
```

It packs what is committed in git, so commit first.

## Rules worth keeping

- `gateway.py` and `aictl.py` use only Python's standard library.
- Every request within one answer must be an exact continuation of the one before; otherwise the engine reads the whole chat again.
- Some rules exist twice, in Python for model comparison (`lab.py`) and in JavaScript for chats (`checked`, `labmemory`). Shared test cases keep them the same.
- Raise the version in `app/web/sw.js` when a web file changes, and add new files to its list.
- Save files with `atomic.replace`, never by writing over them directly.
- Nothing in the installer may look like malware: no hidden windows, no `-ExecutionPolicy Bypass`, no encoded commands.
