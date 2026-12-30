# How it works

The parts of the program, how they talk to each other, and which file does what.

- [The big picture](#the-big-picture)
- [What happens when you ask something](#what-happens-when-you-ask-something)
- [Making a big model fit](#making-a-big-model-fit)
- [Which file does what](#which-file-does-what)
- [Ports and folders](#ports-and-folders)

## The big picture

```mermaid
flowchart TB
  subgraph Devices["Your devices"]
    Web["App window or browser"]
    Phone["Android app"]
    Other["Other programs<br/>(OpenAI-compatible API)"]
  end
  subgraph PC["Your PC"]
    Gateway["gateway.py<br/>sign-in, chats, tools, page<br/>port 8080"]
    Engine["llama-server<br/>port 8081, this PC only"]
    Data[("Data folder<br/>chats, settings, logs, models")]
    Files["Folders you share"]
    subgraph VM["Docker's virtual machine"]
      Box["Sandbox"]
      Browser["Live browser"]
      Extra["CAD, Ghidra"]
    end
  end
  Web --> Gateway
  Phone --> Gateway
  Other --> Gateway
  Gateway --> Engine
  Gateway --> Data
  Gateway -->|asks you first| Files
  Gateway --> VM
```

One server, [`gateway.py`](../app/gateway.py), stands between everything. The engine only listens on the PC itself, so nothing reaches the model without going through sign-in.

## What happens when you ask something

1. The page ([`chat.js`](../app/web/js/chat.js)) puts together the request: the profile's instructions, the chat so far, your question and the tools that are on.
2. The gateway passes it to llama.cpp, and the answer streams back as it's written.
3. If the model asks for a tool, the page shows a card. When it needs your approval it waits for you. The gateway checks the permission again, runs the tool and logs it.
4. The result goes back to the model, and it carries on from step 2 until it's done.
5. If it changed code but never tried it, it's told to test it first ([`checked.js`](../app/web/js/checked.js)). What couldn't be tested is shown above the answer.

Long answers can keep going when you close the page: [`runner.py`](../app/runner.py) then finishes them on the PC.

## Making a big model fit

- **Mixture-of-experts models.** The default has 35 billion parameters but uses about 3 billion for each word. The expert parts stay in normal memory and, if there is a graphics card, the rest goes on it, which is how it runs with only 6 GB of graphics memory. Without a card it runs entirely from RAM.
- **Chat memory.** Requests continue exactly where the last one ended, so the engine doesn't have to read the whole chat again.
- **Condensing.** When the memory fills up, older results are shortened and older parts summarised. What you wrote is kept by default ([`condense.js`](../app/web/js/condense.js)).
- **Reading files sparingly.** Big files start with a map of their functions, and lines the model still has aren't sent twice ([`filemap.py`](../app/filemap.py), [`reads.js`](../app/web/js/reads.js)).
- **Making room for tools.** If a tool needs more memory than is free, the app first borrows some from the model. If that isn't enough it unloads the model, runs the tool, loads the model again and restores the chat ([`parking.py`](../app/parking.py)).

## Which file does what

### Core

| File | What it does |
|---|---|
| [`aictl.py`](../app/aictl.py) | The `ai` command: starts and stops everything, downloads engine and models, builds the engine's settings |
| [`gateway.py`](../app/gateway.py) | The web server and API |
| [`auth.py`](../app/auth.py) | Accounts, passwords, two-step codes, sign-in links |
| [`logs.py`](../app/logs.py) | Activity log and conversation log |
| [`runner.py`](../app/runner.py) | Answers that go on without an open page |
| [`resources.py`](../app/resources.py), [`resourcectl.py`](../app/resourcectl.py) | How much of the PC the model may use |
| [`pace.py`](../app/pace.py), [`parking.py`](../app/parking.py), [`switchqueue.py`](../app/switchqueue.py) | Adapting to slow PCs, low memory, and changing models safely |
| [`config_edit.py`](../app/config_edit.py), [`atomic.py`](../app/atomic.py) | Saving settings and files safely |

### Tools

| File | What it does |
|---|---|
| [`tools.py`](../app/tools.py) | Files, search, system information, PowerShell |
| [`custom_tools.py`](../app/custom_tools.py) | Tools you make yourself, and settings per tool |
| [`sandbox.py`](../app/sandbox.py) | Running scripts in Docker or Windows Sandbox |
| [`websearch.py`](../app/websearch.py), [`browser.py`](../app/browser.py) | Searching the web and reading pages |
| [`livebrowser.py`](../app/livebrowser.py), [`livedriver.py`](../app/livedriver.py), [`harview.py`](../app/harview.py) | The live browser and its network view |
| [`cad.py`](../app/cad.py), [`cadbox.py`](../app/cadbox.py) | CAD models |
| [`decompile.py`](../app/decompile.py) | Looking inside programs with Ghidra |
| [`schedule.py`](../app/schedule.py) | Tools on a timer |
| [`gcal.py`](../app/gcal.py), [`gmail.py`](../app/gmail.py), [`notify.py`](../app/notify.py) | Google Calendar, Gmail, phone notifications |
| [`voice.py`](../app/voice.py) | Speech to text, and reading aloud |

### Memory, prompts and models

| File | What it does |
|---|---|
| [`memory.py`](../app/memory.py) | Finding things from earlier chats (SQLite search) |
| [`projectmap.py`](../app/projectmap.py), [`filemap.py`](../app/filemap.py) | Overviews of projects and files |
| [`brainmap.py`](../app/brainmap.py) | What chats have in common, for the network view |
| [`makefile.py`](../app/makefile.py) | PDF, Word, Excel and PowerPoint files from the text of an answer |
| [`wordstore.py`](../app/wordstore.py) | Words and rules for translating, looked up by an index |
| [`promptlib.py`](../app/promptlib.py), [`prompts_ready.py`](../app/prompts_ready.py) | The prompt library |
| [`chains.py`](../app/chains.py) | Handing work from one AI to the next |
| [`models_lib.py`](../app/models_lib.py), [`models_safety.py`](../app/models_safety.py) | Installing models and checking them |
| [`software.py`](../app/software.py), [`browserkit.py`](../app/browserkit.py) | Installing the [extra tools](DEPENDENCIES.md#optional-tools) |

### Model Comparison & Training

| File | What it does |
|---|---|
| [`lab.py`](../app/lab.py), [`testruns.py`](../app/testruns.py) | Saved tests, and running them |
| [`boxtools.py`](../app/boxtools.py), [`labmemory.py`](../app/labmemory.py) | The box a test works in, and its memory |
| [`labpack.py`](../app/labpack.py), [`labtests/`](../app/labtests/) | The ready-made benchmark |
| [`testgen.py`](../app/testgen.py) | Having a model write tests |
| [`trainkit.py`](../app/trainkit.py) | Which PyTorch build fits this PC, and installing it (checked) |
| [`training.py`](../app/training.py), [`trainer.py`](../app/trainer.py) | Training runs, and the trainer itself (its own process, with PyTorch) |
| [`tokenizer.py`](../app/tokenizer.py), [`ggufwrite.py`](../app/ggufwrite.py) | Word pieces for a new model, and writing it as a GGUF file the engine runs |

### The page

[`app/web/`](../app/web/) is plain HTML, CSS and JavaScript modules. [`main.js`](../app/web/js/main.js) starts it, [`chat.js`](../app/web/js/chat.js) is the conversation, [`tools.js`](../app/web/js/tools.js) the action cards, and [`render.js`](../app/web/js/render.js) turns the model's text into safe HTML. The Lab is in [`js/lab/`](../app/web/js/lab/), Settings in [`js/settings/`](../app/web/js/settings/) and the file and 3D viewer in [`js/show/`](../app/web/js/show/).

## Ports and folders

| Port | What | Reachable from |
|---|---|---|
| 8080 | The app and API | This PC; your network when sharing is on |
| 8081 | The engine | This PC only |

| Folder (normal install) | What's in it |
|---|---|
| `%LOCALAPPDATA%\Programs\YSSLabs` | The program; replaced by updates |
| `%LOCALAPPDATA%\YSSLabs` | Your data: `config.toml`, `.env`, `data/`, `engine/`, `models/`, `adapters/` |

Next: [Dependencies](DEPENDENCIES.md) · [Privacy and security](SECURITY.md) · [For developers](DEVELOPING.md)
