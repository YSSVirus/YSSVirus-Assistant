# YSSLabs Assistant

**An AI assistant for Windows that runs on your own PC and has to test its work before it says "done".**

It's free and works offline. You don't need a graphics card: it runs on the processor and normal RAM, and picks a model that fits the memory your PC has. A graphics card is optional and makes answers faster. Long chats can use up to 256k tokens of memory, kept in RAM.

> **Base requirements:** Windows 10 or 11 (64-bit), 16 GB of memory and 10 GB of free disk space. A graphics card is optional. [Full list](#what-you-need)

**[Download the latest release](https://github.com/YSSVirus/YSSLabs-Assistant/releases/latest)** (Windows and Android) · [Full guide](docs/GUIDE.md) · [Dependencies](docs/DEPENDENCIES.md) · [How it works](docs/ARCHITECTURE.md) · [Privacy and security](docs/SECURITY.md) · [For developers](docs/DEVELOPING.md)

![A chat in YSSLabs, with sample data](docs/images/chat.png)

This page has two parts. **[Part 1](#part-1-the-short-version)** is the short version: what it is, whether your PC can run it, and how to start. You don't need anything else to use it. **[Part 2](#part-2-the-technical-breakdown)** is the full technical breakdown, for when you want to know exactly how it works.

## Contents

**Part 1: the short version**

1. [What it is, in plain words](#what-it-is-in-plain-words)
2. [What makes it different](#what-makes-it-different)
3. [What it can do](#what-it-can-do)
4. [What you need](#what-you-need)
5. [Install](#install)
6. [First steps](#first-steps)
7. [If something goes wrong](#if-something-goes-wrong)

**Part 2: the technical breakdown**

8. [The parts and how they fit](#the-parts-and-how-they-fit)
9. [What happens when you ask something](#what-happens-when-you-ask-something)
10. [Running a big model on a small PC](#running-a-big-model-on-a-small-pc)
11. [Tools, permissions and the sealed-off boxes](#tools-permissions-and-the-sealed-off-boxes)
12. [Memory and long work](#memory-and-long-work)
13. [See everything it does: logs](#see-everything-it-does-logs)
14. [Model Comparison & Training, inside](#model-comparison--training-inside)
15. [Training a model from scratch, inside](#training-a-model-from-scratch-inside)
16. [Dependencies](#dependencies)
17. [Privacy and security](#privacy-and-security)
18. [Settings and commands](#settings-and-commands)
19. [Build and test it yourself](#build-and-test-it-yourself)
20. [What's in this repository](#whats-in-this-repository)
21. [Status, licence and credits](#status-licence-and-credits)
22. [Support the project](#support-the-project)

---

# Part 1: the short version

## What it is, in plain words

YSSLabs puts an AI model on your own computer, like the ones you chat with online, and lets it actually do things: read and change files in folders you allow, run code in a safe box, open web pages, make documents and 3D parts. Everything it does is shown on screen while it happens, and nothing changes on your PC unless you press *Allow*.

The app has three areas:

| Area | What you do there |
|---|---|
| **Agent Handler** | The chats. Ask for something, and watch the AI plan it, work on it and test it, step by step. |
| **Repo** | Pick AI models, ready-made prompts, and extra tools to switch on. It checks each model before loading it. |
| **Model Comparison & Training** | Give several models the same tasks and compare what each one really made. Look inside one answer word by word. Train a small model of your own from scratch. |

## What makes it different

It tries its own work. When it changes code, it runs it. For a page or a game it opens a real browser in a sealed-off container, clicks through it and looks at the screen. If it couldn't test something, a line above the answer says so.

You can watch what it does. The model's thinking, each tool it uses, each command and what came back show up while it works, and the logs stay on your own PC. [What is logged](#see-everything-it-does-logs)

It's careful with your PC. It only sees folders you share, asks before it changes anything and backs up files it edits. Scripts run in Docker, apart from your files.

Big models fit on ordinary PCs, with or without a graphics card. Without one, everything runs on the processor and RAM. With one, the app puts on the card whatever fits and keeps the rest in RAM. As an example, the PC in the videos has an older 6 GB card, and the 35-billion-parameter default runs there because its expert layers stay in RAM and only the rest goes on the card. Context can be set per model: *Large context* stores 128k tokens compressed so it takes less room, and *Huge context (slow)* puts 256k in RAM for very long chats and big files, at a few times slower writing. Before loading, the app checks free graphics memory and RAM and sizes everything to fit. Long chats get condensed when memory fills up, and if a tool needs more memory than is free, the app unloads the model, runs the tool, then loads it again and carries on.

You can compare and make models on your own hardware. **Model Comparison & Training** gives several models or settings the same tasks and shows what each one made (files, 3D models, games) next to its score. It can also train a brand-new small model from your own text, so you can watch how a model learns.

## What it can do

| | What you get | Extra software |
|---|---|---|
| **[Work on files](docs/GUIDE.md#tools-let-it-work-on-your-pc)** | Read, search, edit and write files of any length, with approvals | None |
| **[Search the web](docs/GUIDE.md#the-internet-search-and-read-web-pages)** | Finds and reads public pages, and names its sources | None for simple pages |
| **[Run code safely](docs/GUIDE.md#sandboxes-run-scripts-and-tests-apart-from-your-pc)** | Tries scripts and tests in a throwaway box | [Docker](docs/DEPENDENCIES.md#docker-desktop) |
| **[Live browser](docs/GUIDE.md#live-browser-try-out-what-it-builds)** | Watch it use a page, take over, or circle something and say "fix this" | [Isolated browser](docs/DEPENDENCIES.md#isolated-browser) |
| **[Diagrams](docs/GUIDE.md#diagrams-and-files-to-download)** | Draws Venn diagrams, flowcharts, timelines, mind maps, charts and more, with every model | None |
| **[Files to download](docs/GUIDE.md#diagrams-and-files-to-download)** | PDF, Excel, Word and PowerPoint, made from the answer. Nothing on your PC changes, so it needs no permission | None (PDF uses Edge or Chrome) |
| **[Translate](docs/GUIDE.md#translating-any-language)** | Any language the model knows. It remembers how you want words said | None |
| **Pictures and videos** | Every model can make them with make_media: posters, logos, charts, photo edits, GIFs, animations, slideshows, cut or captioned clips. It writes the code that draws them in a sealed-off box and you see them in the chat | [Video tools](docs/DEPENDENCIES.md#video-tools) |
| **CAD parts** | Makes exact 3D parts from a description (STEP, STL) and shows them | [CAD tools](docs/DEPENDENCIES.md#cad-tools) |
| **Look inside programs** | Reads what an exe does without starting it | [Ghidra](docs/DEPENDENCIES.md#ghidra) |
| **Voice** | Talk to it and have answers read aloud, all on your PC | [Speech](docs/DEPENDENCIES.md#speech-to-text) and [voice](docs/DEPENDENCIES.md#natural-voice) |
| **[Memory](docs/GUIDE.md#memory-it-remembers-earlier-chats-without-getting-slower)** | Finds things from earlier chats and keeps an overview of each project | None |
| **Plans, sub-agents and chains** | Plan a big job together, let the AI send sub-agents with a fresh memory to read and check things (also while planning), or hand work from one AI to the next (plan, code, review). A tile for each one shows what works, what waits and about how long is left | None |
| **[Prompt library](docs/GUIDE.md#prompt-templates)** | 99 ready-made prompts and roles, plus your own in folders, as a list or icons | None |
| **[Model library](docs/GUIDE.md#models-whats-installed-a-library-add-and-remove)** | Models from many makers, checked for unsafe content before loading | None |
| **[Model comparison](docs/GUIDE.md#model-comparison--training)** | Tests and compares models side by side, with timing and what each one made | [Docker](docs/DEPENDENCIES.md#docker-desktop); [video tools](docs/DEPENDENCIES.md#video-tools) for some tests |
| **[Word by word](docs/GUIDE.md#model-comparison--training)** | How sure the model was of every piece it wrote, what it almost wrote, which tool it nearly picked, and how the answer goes on from another word | None |
| **[Train a model](docs/GUIDE.md#model-comparison--training)** | Makes a new model from your own text and shows it learn; then chat with it | [PyTorch](docs/DEPENDENCIES.md#training-pytorch): Fast (graphics card) or Simple (any PC) |
| **[Network view](docs/GUIDE.md#network-how-your-chats-connect)** | Your chats, AIs, tools, files and subjects as a network you can turn, search and replay | None |
| **[Schedules](docs/GUIDE.md#schedules-tools-on-a-timer)** | Runs a tool at set times | None |
| **Google [Calendar](docs/GUIDE.md#google-calendar) and [Gmail](docs/GUIDE.md#gmail-search-read-draft-and-if-you-allow-it-send)** | Reads, drafts, plans or sends, as far as you allow | Your own Google sign-in |
| **API** | OpenAI-compatible, so other programs can use your model | None |

![The Repo, where tools and the software they need are switched on](docs/images/library.png)

![Word by word: how sure the model was of each piece of its answer](docs/images/words.png)

![The network view: chats, AIs, tools and subjects and what connects them, with sample data](docs/images/network.png)

## What you need

| | Minimum | Better | Full experience |
|---|---|---|---|
| **Memory (RAM)** | 16 GB | 24 GB | 32 GB or more |
| **Free disk space** | 10 GB | 20 GB | 50 GB, on an SSD |
| **Model that suits it** | Qwen3.5 4B (2.7 GB) | gpt-oss 20B (12 GB) | Qwen4 35B-A3B (36 GB), the default |
| **Good for** | Questions, writing, small edits | Longer answers, simple code | Fixing and building things, long jobs |

**For every size**

- **System:** Windows 10 or 11, 64-bit, with an Intel or AMD processor. Linux works through [`app/install.sh`](app/install.sh), with less testing.
- **Graphics card:** not required. An NVIDIA card (CUDA 12) makes answers faster, and 6 GB on it already helps. With AMD or Intel graphics, the model runs on the processor.
- **Internet:** for downloading the engine, a model and any tools you choose. After that, chatting works offline.
- **Phone app (optional):** Android 8 or newer, on the same network as your PC.

**Only for the extra tools** (running code safely, the live browser, CAD, Ghidra)

- [Docker Desktop](docs/DEPENDENCIES.md#docker-desktop), with virtualization switched on in the PC's BIOS. Setup can install Docker for you.
- About 4 GB more disk space if you take all of them, and a few GB of free memory while they run. If there isn't enough, the app unloads the model for a moment and loads it again afterwards.

**Only for training your own model:** Simple works on any PC (a 137 MB download). Fast needs an NVIDIA card from the GTX 900 series or newer with at least 2 GB, and an up-to-date driver (about 2 to 2.6 GB). The app looks at your card and offers only what fits.

You don't have to work this out yourself: **Repo > Pick a model for me** looks at your PC and suggests one that fits.

**How fast is it?** That depends on your PC and the model. As one measured example, an older 6 GB graphics card (GTX 1060) with 40 GB of memory writes about 10 to 17 tokens (7 to 13 words) a second with the default model. Smaller models and newer cards are faster. It isn't as fast or as clever as the big cloud models: small jobs take minutes, big ones much longer.

These sizes are worked out from what each model needs plus about 5 GB for Windows and the chat. The app has been tested on few PCs so far, so [reports from other hardware](https://github.com/YSSVirus/YSSLabs-Assistant/issues) are very welcome.

## Install

1. Download **YSSLabs-Setup-v90.exe** (17 MB) from the [latest release](https://github.com/YSSVirus/YSSLabs-Assistant/releases/latest). The same file is in [`download/`](download/).
2. If you like, compare it with [`SHA256SUMS.txt`](download/SHA256SUMS.txt):

   ```powershell
   Get-FileHash .\YSSLabs-Setup-v90.exe
   ```

3. Run it. Windows warns once because the file isn't code-signed: *More info → Run anyway*. The app itself needs no administrator rights. Turning on WSL 2 for Docker asks for them once.
4. Tick the extra tools you want, all of them with *Select all*, or none. You can add them later as well.
5. Open the app, make your account and let it pick a model that fits your PC.

**Android:** copy the [apk](download/YSSLabs-0.2.6.apk) to your phone, open it and pick your PC. It uses your PC's AI over your own Wi-Fi, once sharing is on ([details](app/android/README.md)).

**Update:** run a newer Setup. Your chats, settings and models stay. **Uninstall:** Windows' *Apps & features*; your data stays there too.

## First steps

1. **Share a folder:** Settings → Tools. The assistant sees nothing until you do.
2. **Ask for something small,** for example: *"Make a to-do page in this folder and check in the browser that adding an item works."*
3. **Read the cards.** Anything that changes something waits for *Allow* or *Deny*.
4. **Pick a profile** at the top: `chat`, `code`, `security`, `max` or `fast`.
5. **Curious how models work?** Open Model Comparison & Training → *Train a model*, pick Fast or Simple, and train a tiny model on your own chats in a few minutes.

## If something goes wrong

| What you see | What to do |
|---|---|
| Windows blocks the Setup file | It isn't code-signed: *More info → Run anyway*, after comparing the checksum |
| "Missing Visual C++ runtime" | Install it [from Microsoft](docs/DEPENDENCIES.md#visual-c-runtime), then load the model again |
| The model won't load, or is very slow | Choose a smaller one: Repo → *Pick a model for me*. See [Speed](docs/GUIDE.md#speed) |
| A tool says Docker isn't running | Open Docker Desktop and try again |
| A model download stops | Start it again: it carries on where it stopped |
| Your phone can't find the PC | Turn on sharing, use the same Wi-Fi, and allow Python in Windows' firewall on private networks ([steps](docs/GUIDE.md#use-it-from-another-device)) |
| Training: Fast is greyed out | It says why: usually the NVIDIA driver is too old (update it from NVIDIA), or the card is too old. Simple works on any PC |
| Training stops with "ran out of memory" | Leave *Unload the chat model while it trains* ticked, or pick a smaller size |

That's all you need to use it. The rest of this page is for the curious.

---

# Part 2: the technical breakdown

## The parts and how they fit

```mermaid
flowchart TB
  subgraph Devices["Your devices"]
    Web["App window or browser"]
    Phone["Android app"]
    Other["Other programs<br/>(OpenAI-compatible API)"]
  end
  subgraph PC["Your PC"]
    Gateway["gateway.py<br/>sign-in, chats, tools, page<br/>port 8080"]
    Engine["llama-server (llama.cpp)<br/>port 8081, this PC only"]
    Trainer["trainer.py + PyTorch<br/>its own process, only while training"]
    Data[("Data folder<br/>chats, settings, logs, models")]
    Files["Folders you share"]
    subgraph VM["Docker's virtual machine"]
      Box["Sandbox"]
      Browser["Live browser"]
      Extra["CAD, Ghidra, Node.js"]
    end
  end
  Web --> Gateway
  Phone --> Gateway
  Other --> Gateway
  Gateway --> Engine
  Gateway --> Trainer
  Gateway --> Data
  Gateway -->|asks you first| Files
  Gateway --> VM
```

| Part | What it is | Code |
|---|---|---|
| **The app's server** | One Python program, standard library only, no pip packages. Sign-in, chats, tools, logs, the page and the API all go through it. | [`gateway.py`](app/gateway.py) |
| **Control and command line** | Starts and stops the engine, downloads models and tools, and every `ai …` command. | [`aictl.py`](app/aictl.py) |
| **The engine** | [llama.cpp](https://github.com/ggml-org/llama.cpp)'s `llama-server`, running a GGUF model. It listens on the PC itself only, so nothing reaches the model without signing in. | [`engine/`](docs/DEPENDENCIES.md#llamacpp) |
| **The page** | Plain HTML, CSS and JavaScript modules, no build step. Works offline as an installable app. | [`app/web/`](app/web/) |
| **Background answers** | Long answers carry on when you close the page: a hidden browser on the PC finishes them. | [`runner.py`](app/runner.py) |
| **Sealed-off boxes** | Docker containers for running code, the live browser, CAD and Ghidra, with no access to your files. | [`sandbox.py`](app/sandbox.py), [`browser.py`](app/browser.py) |
| **The trainer** | Only when you train a model: a separate process with PyTorch, so the server itself never loads it. | [`trainer.py`](app/trainer.py) |
| **Phone app** | A small Android app without outside libraries that connects to the server over your own network. | [`app/android/`](app/android/) |

More, with every file: [How it works](docs/ARCHITECTURE.md) and [which file does what](docs/ARCHITECTURE.md#which-file-does-what).

## What happens when you ask something

1. **The request is put together** in the page ([`chat.js`](app/web/js/chat.js)): the profile's instructions, the chat so far (condensed where needed), your question and the tools that are on. Rarely used tools are listed in one line each and described only when the model asks for one ([`oncall.js`](app/web/js/oncall.js)), so they don't take room in every request.
2. **The server passes it to the engine**, and the answer streams back as it's written: thinking first (if the model thinks), then the answer.
3. **When the model asks for a tool**, the page shows a card. Anything that changes something waits for your approval. The server checks the permission again (the page is never trusted on its own), runs the tool, logs it and sends the result back.
4. **It goes round again** from step 2 until the model is done. Each new request continues exactly where the last one ended, so the engine doesn't read the whole chat again.
5. **It checks itself.** If it changed code but never ran it, it's told to test it first ([`checked.js`](app/web/js/checked.js)). What it couldn't test is shown above the answer.

Optional extras around this: an AI can rewrite your question more fully before it's sent ([`improve.js`](app/web/js/improve.js)), you can plan a big job together first ([`plan.js`](app/web/js/plan.js)), the AI can send sub-agents (helpers with an empty memory that do one task and report back, so its own memory stays free), or hand the work from one AI to the next ([`steps.js`](app/web/js/steps.js), [`chains.py`](app/chains.py)). A sub-agent never gets more rights than the AI that sent it, only looks while planning, and can't send sub-agents of its own. While they work, the **work overview** at the top of the answer has a tile for each sub-agent, step and longer action: working, waiting or done, how long it has run and about how long is left. The estimate comes from how long the same kind of work took before on your device; until it has seen some, it says so instead of guessing. Finished tiles fold away after a few seconds, a click opens that step, and Settings → Appearance → Work overview switches it off ([`tiles.js`](app/web/js/tiles.js), [`tileview.js`](app/web/js/tileview.js)).

## Running a big model on a small PC

- **Mixture-of-experts models.** The default, Qwen4 35B-A3B, has 35 billion parameters but uses about 3 billion for each word. The expert layers stay in normal memory (`cpu_moe`) and, if there is a graphics card, the rest goes on it. That is how it runs on a card with only 6 GB, and with no card it all runs from RAM.
- **Fitting the memory.** Before a model loads, the app works out what fits from the free graphics memory and RAM, and sizes the context to it. You can choose *Full*, *Balanced*, *Light*, your own settings, or Auto ([`resources.py`](app/resources.py), [`pace.py`](app/pace.py)).
- **Long context in RAM.** *Large context* gives the model 128k tokens, with the KV cache stored at 8 bits so it takes half the room (on a 6 GB card it still fits, at close to normal speed). *Huge context (slow)* gives it 256k and keeps the cache in system RAM, for very long chats and big files; writing gets several times slower. Both can be set per profile, and a model never gets more context than it was trained for.
- **Never reading twice.** Requests are exact continuations, so the engine reuses what it already read.
- **Condensing.** When the memory fills up, older tool results are shortened first and older parts summarised; what you wrote is kept by default ([`condense.js`](app/web/js/condense.js)).
- **Reading files sparingly.** A big file starts with a map of its functions and sections, search results show line numbers, and lines the model can still see aren't sent again ([`filemap.py`](app/filemap.py), [`reads.js`](app/web/js/reads.js)).
- **Making room for tools.** If a tool needs more memory than is free, the app first borrows some from the model. If that isn't enough it unloads the model, runs the tool, loads the model again and restores the chat, and logs each step ([`parking.py`](app/parking.py)).
- **Slow PCs.** It notices when the engine stops responding, restarts it once, and waits for a cancelled request to end before the next one starts ([`pace.py`](app/pace.py)).

## Tools, permissions and the sealed-off boxes

- **Shared folders only.** File tools see only folders you shared, never protected files (keys, `.env`, the app's own data), and every path is checked on the server ([`tools.py`](app/tools.py) `Scope`).
- **Approval cards.** Reading is free; writing, running and sending ask first, with the exact change or command on the card. Edits are backed up first.
- **Risk levels.** Every tool has a risk level, and the log records it with whether you approved.
- **Boxes.** Code runs in Docker with no network unless you allow it, limited memory and processes, and no access to your files. The live browser runs in its own container and can reach the app under test and sites you allow, never your PC or home network.
- **Web after files.** Once a chat has seen your files, each web search or page asks first, because a search could carry something from them out.
- **Files in answers.** Diagrams render in a closed frame without network; PDFs, Word, Excel and PowerPoint files are made in memory and only offered for download.

Details: [What the assistant may do](docs/SECURITY.md#what-the-assistant-may-do) and [the sealed-off boxes](docs/SECURITY.md#the-sealed-off-boxes).

## Memory and long work

- **Long-term memory.** Earlier chats, shared files and the activity log are indexed on your PC, and relevant parts are found and added to a question when they help ([`memory.py`](app/memory.py)). The network view draws how chats connect ([`brainmap.py`](app/brainmap.py)).
- **Project memory.** For each shared project folder the app keeps a short map: main files, how to run and test it, decisions. It's built from the code itself and kept in the app's data, never in your project ([`projectmap.py`](app/projectmap.py)).
- **Working notes.** During a long answer the model keeps notes line by line, and the app adds facts from what really ran (files changed, last test result) ([`notes.js`](app/web/js/notes.js)).
- **Stuck loops.** Repeating the same action without progress is noticed and stopped, with a note why ([`runaway.js`](app/web/js/runaway.js)).

## See everything it does: logs

You shouldn't have to trust an AI blindly on your own PC. Nothing here happens out of sight: you can follow it live, and look it up afterwards.

![An answer with the model's thinking and each action it took, with sample data](docs/images/actions.png)

| What | Live, in the chat | Kept in the log |
|---|---|---|
| **Thinking** | The model's own reasoning, as it writes it. Folded, open or hidden: your choice | The full text, with how long it thought |
| **Tools** | A card for each one: which tool, on which PC, with what, and the complete result | Who, when, tool, arguments, how long it took, whether it worked, its risk level, and whether you approved it |
| **Commands and programs** | The exact PowerShell command before it runs, then its output and exit code | The command, exit code, duration and size of the output |
| **Files** | What it read, and each change line by line | The path and what it asked for. A copy of the old version goes to the backup folder |
| **Several AIs in a row** | Every step: which AI, what it did, how it ended | Each step with its model, time, thinking and actions |
| **What the model gets** | How full its memory is, what was condensed, and which earlier chats were added | The improved wording, if an AI rewrote your question |
| **Speed** | Reading progress, words per second, time taken | |
| **Training** | The loss, samples, speed and time left | When it started and stopped, the text it learnt from, models added, and the chat model unloaded for it |
| **The app itself** | | Sign-ins, also failed ones, permissions, shared folders, connections, and models loaded or unloaded |

One action in the log looks like this:

```json
{"t": 1798160736.8, "kind": "tool", "action": "run_app", "user": "sam", "ok": true, "args": {"folder": "C:\\Projects\\game", "port": 8000}, "approved": false, "ms": 4070, "output_chars": 365, "risk": "low"}
```

![The activity log in Settings, with sample data](docs/images/activity.png)

- **Two logs, both only on your PC.** The *activity log* has one line for each action and change. The *conversation log* has every message with its thinking and actions. Neither is ever sent anywhere.
- **Read them your way:** in **Settings > Activity log**, with `ai log` and `ai log --chats` on the command line, or as plain JSON lines for your own tools.
- **The AI can't touch them.** No tool can read or change the logs, and older parts are zipped, not deleted.
- **What is left out, on purpose:** passwords, codes and tokens are never written. Long arguments are shortened in the log, and what a command printed stays in the chat only. It records what the app and its tools do, not every low-level call Windows makes for them.
- **Your choice:** the conversation log can be switched off, and chats you keep only on a device are never in it.

More about this: [logs in the guide](docs/GUIDE.md#logs) and [`logs.py`](app/logs.py).

## Model Comparison & Training, inside

| Tab | What it does | How |
|---|---|---|
| **Results** | Runs a set of tests on several models or settings, several times each, and shows what each one made side by side | Each test runs in its own box with the same tools and memory handling as a chat ([`testruns.py`](app/testruns.py), [`boxtools.py`](app/boxtools.py), [`labmemory.py`](app/labmemory.py)) |
| **Benchmark** | Ready-made tests in many subjects, from everyday questions to games and 3D parts | A program checks each result, so scores are the same for every model ([`labpack.py`](app/labpack.py), [`labtests/`](app/labtests/)) |
| **Tests, Test sets** | Your own tests, or tests another AI writes for you | [`lab.py`](app/lab.py), [`testgen.py`](app/testgen.py) |
| **Timing** | Load time, time to first text, reading, writing and actions, with graphics memory, RAM and processor use | Loading and waiting are never counted as test time |
| **Training data** | Good answers collected from tests and chats, as chat or preference examples | Exported as JSONL, or used to train a model here |
| **Train a model** | A new model from your own text, trained on this PC | [Below](#training-a-model-from-scratch-inside) |
| **Word by word** | How sure the model was of each piece | The engine's own probabilities (`logprobs`): for each piece the chance it had and the top alternatives. *What if?* forces another piece and lets the model go on from there. The action view compares the chance of each tool name among the real tool names, because the engine only allows valid names ([`words.js`](app/web/js/lab/words.js)) |

## Training a model from scratch, inside

What *Train a model* does, start to finish. A model made like this is small (about 1 to 30 million parameters) and learns words and style, not knowledge: it is for seeing how models are made. Training big downloaded models (LoRA fine-tuning) needs far more graphics memory than a home PC has, so that is done elsewhere and the result added as an adapter.

1. **PyTorch, picked for your PC.** Nothing is installed until you choose. [`trainkit.py`](app/trainkit.py) asks `nvidia-smi` for the card's compute capability, memory and driver, then picks:

   | Your card | Driver | Build |
   |---|---|---|
   | RTX 20 series or newer (compute 7.5 and up) | 580 or newer | CUDA 13.0 (2.0 GB) |
   | GTX 900 series to RTX 40 series (compute 5.0 to 9.0) | 528.33 or newer | CUDA 12.6 (2.6 GB), the last build that still runs GTX 900 and 10 series cards |
   | Older card, less than 2 GB, or an older driver | | Fast is greyed out, with what to update |
   | Any PC | | Simple: the processor build (126 MB) |

   All three are PyTorch 2.14.1, so a model trains the same either way and you can switch at any time. Every file is pinned by address, size and SHA-256 ([the list](docs/DEPENDENCIES.md#training-pytorch)), unpacked next to the app (not into Python), and tried once before it counts.
2. **The text.** From your chats (only what you and the assistant wrote, never system prompts or tool output), the built-in prompt library, Lab datasets, files from shared folders (through the same checks as the file tools) or pasted text ([`training.py`](app/training.py)).
3. **Word pieces.** A byte-level BPE tokenizer like GPT-2's is learnt from the text ([`tokenizer.py`](app/tokenizer.py)), with 2,048 to 8,192 pieces depending on the size.
4. **The model.** The same layout as Llama: token embeddings, then blocks of RMS norm, attention with rotary positions and grouped-query heads, and a SwiGLU feed-forward layer, then a final norm and the output layer ([`trainer.py`](app/trainer.py)).

   | Size | Parameters | Layers | Width | Heads (key/value) | Context | Word pieces |
   |---|---|---|---|---|---|---|
   | Tiny | about 1.3 million | 4 | 128 | 4 (4) | 512 | 2,048 |
   | Small | about 6.5 million | 6 | 256 | 8 (4) | 512 | 4,096 |
   | Medium | about 30 million | 8 | 512 | 8 (4) | 512 | 8,192 |

5. **Training.** AdamW with warm-up and a cosine schedule, gradient clipping, and 5% of the text kept apart to measure the *checking loss* on text it never trains on. It saves a checkpoint every few minutes and when stopped, so it can carry on later. If the checking loss climbs well above its best, the page says the model is learning the text by heart, and how many times it has read it. With Fast, the chat model is unloaded while it trains and loaded again after; it never starts during an answer or a Lab run.
6. **A model the engine runs.** At the end the trainer writes a GGUF file itself ([`ggufwrite.py`](app/ggufwrite.py)): the weights, the word pieces and a chat template. *Use in chats* copies it to `models/trained__<name>/` and adds a model and a profile, so it appears in the model menu like any other.
7. **Checked against the real engine.** The tests build a small random model this way and load it in llama.cpp: the engine cuts text into the same pieces and gives the same probabilities as a plain-Python version of the same maths ([`test_ggufwrite.py`](app/tests/test_ggufwrite.py)).

## Dependencies

The program uses **no pip packages and no npm packages to install**: only Python's standard library, and a few web libraries that are included. What it uses beyond that:

| Part | What for | Needed? | Licence |
|---|---|---|---|
| [Python 3.14](docs/DEPENDENCIES.md#python) | Runs the app | Included in Setup | PSF-2.0 |
| [marked, DOMPurify, highlight.js, PDF.js, Mermaid, fonts](docs/DEPENDENCIES.md#web-page-libraries) | The page | Included in Setup | MIT, Apache-2.0, BSD, OFL |
| [llama.cpp](docs/DEPENDENCIES.md#llamacpp) | Runs the model | **Yes** | MIT |
| [A model](docs/DEPENDENCIES.md#a-model) | The AI itself | **Yes**, you choose | Differs per model |
| [Docker Desktop](docs/DEPENDENCIES.md#docker-desktop) | Keeps tools away from your files | Optional | Docker's own terms |
| [Isolated browser](docs/DEPENDENCIES.md#isolated-browser) (Playwright, Chromium) | Opens and tests pages | Optional | Apache-2.0 and others |
| [Node.js](docs/DEPENDENCIES.md#nodejs) | Runs JavaScript apps | Optional | MIT and others |
| [CAD tools](docs/DEPENDENCIES.md#cad-tools) (CadQuery, Open CASCADE) | 3D parts | Optional | Apache-2.0, LGPL and others |
| [Ghidra](docs/DEPENDENCIES.md#ghidra) | Looks inside programs | Optional | Apache-2.0 |
| [Video tools](docs/DEPENDENCIES.md#video-tools) (FFmpeg) | Making pictures and videos, some model comparison tests | Optional | BSD and others |
| [whisper.cpp](docs/DEPENDENCIES.md#speech-to-text) | Speech to text | Optional | MIT |
| [Piper](docs/DEPENDENCIES.md#natural-voice) | Natural voice | Optional | MIT, with a GPL part |
| [PyTorch](docs/DEPENDENCIES.md#training-pytorch) | Training your own models | Optional | BSD-3-Clause; NVIDIA's terms for the CUDA builds |

**[The full breakdown](docs/DEPENDENCIES.md)** has every package with its version, size, source, licence and checksum, plus [what needs what](docs/DEPENDENCIES.md#what-needs-what), [online services](docs/DEPENDENCIES.md#online-services-all-optional) and [how downloads are checked](docs/DEPENDENCIES.md#how-downloads-are-checked).

## Privacy and security

- Your chats, files and voice stay on your PC. There's no telemetry.
- It goes online only to download what you choose, or when you let it use the web or connect an account: [the full list](docs/SECURITY.md#when-it-goes-online).
- Every download is checked: fixed SHA-256 checksums in the code, or the checksum the publisher gives, and signatures for installers.
- It has no HTTPS. Use it on your own network, and **never open its port to the internet**.
- An action you allow runs with your rights, so read the card before you press *Allow*.

More: [Privacy and security](docs/SECURITY.md), including its [known limits](docs/SECURITY.md#known-limits).

## Settings and commands

Nearly everything can be set in the app, with an explanation behind each **i**. Underneath is one commented file, [`config.toml`](app/config.toml) ([guide](docs/GUIDE.md#configuration-configtoml)).

From source, `ai.ps1` in the `app` folder gives you the same in a terminal:

| Command | What it does |
|---|---|
| `.\ai.ps1 start web` | Starts the app in your browser |
| `.\ai.ps1 stop` | Stops everything and frees the memory |
| `.\ai.ps1 doctor` | Checks this PC |
| `.\ai.ps1 pull` | Downloads a model |
| `.\ai.ps1 software` | Extra tools and training: what's there, what fits this PC, and installing them |
| `.\ai.ps1 lab` | Model comparison runs and datasets |
| `.\ai.ps1 bench` | Measures the speed |

All of them: [Usage](docs/GUIDE.md#usage).

| Port | What | Reachable from |
|---|---|---|
| 8080 | The app and API | This PC; your network when sharing is on |
| 8081 | The engine | This PC only |

| Folder (normal install) | What's in it |
|---|---|
| `%LOCALAPPDATA%\Programs\YSSLabs` | The program; replaced by updates |
| `%LOCALAPPDATA%\YSSLabs` | Your data: `config.toml`, `.env`, `data/` (chats, logs, Lab runs, training runs), `engine/` (llama.cpp, voice, PyTorch), `models/`, `adapters/` |

## Build and test it yourself

```powershell
git clone <this repository's address>
cd YSSLabs-Assistant\app
python aictl.py start web
```

The tests need no model, graphics card or internet:

```powershell
python -m unittest discover -s tests
```

About 1,270 automated tests in 65 files cover the server, tools, permissions, downloads and checksums, the Lab, the GGUF writer (against the real engine when it's there) and training (with stand-ins, and a real short run when PyTorch is installed). 35 groups of page tests run in a browser against a demo of the app. [For developers](docs/DEVELOPING.md) covers both, and the rules worth keeping. There are separate pages for building [Setup](app/installer/README.md) and the [Android app](app/android/README.md).

## What's in this repository

| Folder | What's there |
|---|---|
| [`app/`](app/) | The program's source code |
| [`app/web/`](app/web/) | The page |
| [`app/tests/`](app/tests/) | Automated tests |
| [`app/installer/`](app/installer/) | Builds the Setup exe |
| [`app/android/`](app/android/) | The phone app |
| [`docs/`](docs/) | [Guide](docs/GUIDE.md), [dependencies](docs/DEPENDENCIES.md), [how it works](docs/ARCHITECTURE.md), [security](docs/SECURITY.md), [developers](docs/DEVELOPING.md) |
| [`download/`](download/) | The finished Setup exe and Android app, with checksums |

## Status, licence and credits

Experimental, made by one person for their own use first. Expect rough edges, and please report them.

- **Licence:** the project's code is [MIT](LICENSE). Models and extra tools have [their own licences](docs/DEPENDENCIES.md#licence-notes).
- **Made by** YSSVirus, with most of the code written by Claude (Anthropic).
- **Stands on** [llama.cpp](https://github.com/ggml-org/llama.cpp), [PyTorch](https://pytorch.org/), open-weight models, and everything on the [dependencies page](docs/DEPENDENCIES.md).

## Support the project

YSSLabs is free and always will be. If it saves you time and you'd like to say thanks, the **Sponsor** button at the top of this page has the ways to chip in. Every bit goes into keeping it going.

| | Monthly | One time |
|---|---|---|
| Thanks and a Sponsor badge | $3 | $5 |
| Your name in the list below | $10 | $25 |
| Your bug reports and feature requests looked at first | $25 | $100 |
| Your logo and link here, issues get priority | $100 | |

[GitHub Sponsors](https://github.com/sponsors/YSSVirus) · [Buy Me a Coffee](https://buymeacoffee.com/ysslabs)

### Supporters

Thank you to everyone who keeps YSSLabs going. *(Be the first!)*
