# YSSLabs

**An AI assistant for Windows that runs on your own PC, does real work on it, and tests that work before it says "done".**

No cloud, no subscription, and no special hardware: it suggests a model that fits your PC's memory.

> **Base requirements:** Windows 10 or 11 (64-bit), 16 GB of memory and 10 GB of free disk space. A graphics card is optional. [Full list](#what-you-need)

**[Download the latest release](https://github.com/YSSVirus/YSSVirus-Assistant/releases/latest)** (Windows and Android) · [Full guide](docs/GUIDE.md) · [Dependencies](docs/DEPENDENCIES.md) · [How it works](docs/ARCHITECTURE.md) · [Privacy and security](docs/SECURITY.md) · [For developers](docs/DEVELOPING.md)

![A chat in YSSLabs, with sample data](docs/images/chat.png)

## Contents

1. [What makes it different](#what-makes-it-different)
2. [What it can do](#what-it-can-do)
3. [See everything it does](#see-everything-it-does)
4. [What you need](#what-you-need)
5. [Install](#install)
6. [First steps](#first-steps)
7. [Dependencies](#dependencies)
8. [How it works](#how-it-works)
9. [Privacy and security](#privacy-and-security)
10. [Settings and commands](#settings-and-commands)
11. [Build it yourself](#build-it-yourself)
12. [What's in this repository](#whats-in-this-repository)
13. [If something goes wrong](#if-something-goes-wrong)
14. [Status, licence and credits](#status-licence-and-credits)

## What makes it different

- **It tries its own work.** When it changes code, it runs it. For a page or a game it opens a real browser in a sealed-off container, clicks through it and looks at the screen. If it couldn't test something, a line above the answer says so.
- **You see everything it does.** The model's thinking, every tool, every command and what came back are shown while it works, and kept in logs on your own PC. [What is logged](#see-everything-it-does)
- **It's careful with your PC.** It only sees folders you share, asks before it changes anything and backs up files it edits. Scripts run in Docker, apart from your files.
- **It copes with small PCs.** Long chats and big files are condensed instead of cut off. If a tool needs more memory than is free, the app unloads the model, runs the tool, loads the model again and carries on where it was.
- **You can compare models on your own hardware.** **Model Comparison & Training** runs the same tasks on several models or settings and shows the actual results (files, 3D models, games), not only scores.

## What it can do

The app has three areas:

- **Agent Handler:** the chats, where agents plan, work on your files and test what they made, and you watch every step.
- **Repo:** the AI models, ready-made prompts, and tools you can switch on.
- **Model Comparison & Training:** the same tests on several models side by side, with what each one really made.

| | What you get | Extra software |
|---|---|---|
| **[Work on files](docs/GUIDE.md#tools-let-it-work-on-your-pc)** | Read, search, edit and write files of any length, with approvals | None |
| **[Search the web](docs/GUIDE.md#the-internet-search-and-read-web-pages)** | Finds and reads public pages, and names its sources | None for simple pages |
| **[Run code safely](docs/GUIDE.md#sandboxes-run-scripts-and-tests-apart-from-your-pc)** | Tries scripts and tests in a throwaway box | [Docker](docs/DEPENDENCIES.md#docker-desktop) |
| **[Live browser](docs/GUIDE.md#live-browser-try-out-what-it-builds)** | Watch it use a page, take over, or circle something and say "fix this" | [Isolated browser](docs/DEPENDENCIES.md#isolated-browser) |
| **[Diagrams](docs/GUIDE.md#diagrams-and-files-to-download)** | Draws Venn diagrams, flowcharts, timelines, mind maps, charts and more, with every model | None |
| **[Files to download](docs/GUIDE.md#diagrams-and-files-to-download)** | PDF, Excel, Word and PowerPoint, made from the answer. Nothing on your PC changes, so it needs no permission | None (PDF uses Edge or Chrome) |
| **[Translate](docs/GUIDE.md#translating-any-language)** | Any language the model knows. It remembers how you want words said | None |
| **CAD parts** | Makes exact 3D parts from a description (STEP, STL) and shows them | [CAD tools](docs/DEPENDENCIES.md#cad-tools) |
| **Look inside programs** | Reads what an exe does without starting it | [Ghidra](docs/DEPENDENCIES.md#ghidra) |
| **Voice** | Talk to it and have answers read aloud, all on your PC | [Speech](docs/DEPENDENCIES.md#speech-to-text) and [voice](docs/DEPENDENCIES.md#natural-voice) |
| **[Memory](docs/GUIDE.md#memory-it-remembers-earlier-chats-without-getting-slower)** | Finds things from earlier chats and keeps an overview of each project | None |
| **Plans and chains** | Plan a big job together, or hand work from one AI to the next (plan, code, review) | None |
| **[Prompt library](docs/GUIDE.md#prompt-templates)** | 99 ready-made prompts and roles, plus your own in folders, as a list or icons | None |
| **[Model library](docs/GUIDE.md#models-whats-installed-a-library-add-and-remove)** | Models from many makers, checked for unsafe content before loading | None |
| **[Model Comparison & Training](docs/GUIDE.md#model-comparison--training)** | Tests and compares models side by side, and collects training data for fine-tuning elsewhere | [Docker](docs/DEPENDENCIES.md#docker-desktop); [video tools](docs/DEPENDENCIES.md#video-tools) for some tests |
| **[Word by word](docs/GUIDE.md#model-comparison--training)** | How sure the model was of every piece it wrote, what it almost wrote, which tool it nearly picked, and how the answer goes on from another word | None |
| **[Network view](docs/GUIDE.md#network-how-your-chats-connect)** | Your chats, AIs, tools, files and subjects as a network you can turn, search and replay | None |
| **[Schedules](docs/GUIDE.md#schedules-tools-on-a-timer)** | Runs a tool at set times | None |
| **Google [Calendar](docs/GUIDE.md#google-calendar) and [Gmail](docs/GUIDE.md#gmail-search-read-draft-and-if-you-allow-it-send)** | Reads, drafts, plans or sends, as far as you allow | Your own Google sign-in |
| **API** | OpenAI-compatible, so other programs can use your model | None |

![The Repo, where tools and the software they need are switched on](docs/images/library.png)

![Word by word: how sure the model was of each piece of its answer](docs/images/words.png)

![The network view: chats, AIs, tools and subjects and what connects them, with sample data](docs/images/network.png)

## See everything it does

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

You don't have to work this out yourself: **Repo > Pick a model for me** looks at your PC and suggests one that fits.

**How fast is it?** That depends on your PC and the model. As one measured example, an older 6 GB graphics card (GTX 1060) with 40 GB of memory writes about 10 to 17 tokens (7 to 13 words) a second with the default model. Smaller models and newer cards are faster. It isn't as fast or as clever as the big cloud models: small jobs take minutes, big ones much longer.

These sizes are worked out from what each model needs plus about 5 GB for Windows and the chat. The app has been tested on few PCs so far, so [reports from other hardware](https://github.com/YSSVirus/YSSVirus-Assistant/issues) are very welcome.

## Install

1. Download **YSSLabs-Setup-v87.exe** (17 MB) from the [latest release](https://github.com/YSSVirus/YSSVirus-Assistant/releases/latest). The same file is in [`download/`](download/).
2. If you like, compare it with [`SHA256SUMS.txt`](download/SHA256SUMS.txt):

   ```powershell
   Get-FileHash .\YSSLabs-Setup-v87.exe
   ```

3. Run it. Windows warns once because the file isn't code-signed: *More info → Run anyway*. The app itself needs no administrator rights. Turning on WSL 2 for Docker asks for them once.
4. Tick the extra tools you want. You can add them later as well.
5. Open the app, make your account and let it pick a model that fits your PC.

**Android:** copy the [apk](download/YSSLabs-0.2.6.apk) to your phone, open it and pick your PC. It uses your PC's AI over your own Wi-Fi, once sharing is on ([details](app/android/README.md)).

**Update:** run a newer Setup. Your chats, settings and models stay. **Uninstall:** Windows' *Apps & features*; your data stays there too.

## First steps

1. **Share a folder:** Settings → Tools. The assistant sees nothing until you do.
2. **Ask for something small,** for example: *"Make a to-do page in this folder and check in the browser that adding an item works."*
3. **Read the cards.** Anything that changes something waits for *Allow* or *Deny*.
4. **Pick a profile** at the top: `chat`, `code`, `security`, `max` or `fast`.

## Dependencies

The program uses **no pip packages and no npm packages to install**: only Python's standard library, and a few web libraries that are included. What it uses beyond that:

| Part | What for | Needed? | Licence |
|---|---|---|---|
| [Python 3.14](docs/DEPENDENCIES.md#python) | Runs the app | Included in Setup | PSF-2.0 |
| [marked, DOMPurify, highlight.js, PDF.js, fonts](docs/DEPENDENCIES.md#web-page-libraries) | The page | Included in Setup | MIT, Apache-2.0, BSD, OFL |
| [llama.cpp](docs/DEPENDENCIES.md#llamacpp) | Runs the model | **Yes** | MIT |
| [A model](docs/DEPENDENCIES.md#a-model) | The AI itself | **Yes**, you choose | Differs per model |
| [Docker Desktop](docs/DEPENDENCIES.md#docker-desktop) | Keeps tools away from your files | Optional | Docker's own terms |
| [Isolated browser](docs/DEPENDENCIES.md#isolated-browser) (Playwright, Chromium) | Opens and tests pages | Optional | Apache-2.0 and others |
| [Node.js](docs/DEPENDENCIES.md#nodejs) | Runs JavaScript apps | Optional | MIT and others |
| [CAD tools](docs/DEPENDENCIES.md#cad-tools) (CadQuery, Open CASCADE) | 3D parts | Optional | Apache-2.0, LGPL and others |
| [Ghidra](docs/DEPENDENCIES.md#ghidra) | Looks inside programs | Optional | Apache-2.0 |
| [Video tools](docs/DEPENDENCIES.md#video-tools) (FFmpeg) | Some model comparison tests | Optional | BSD and others |
| [whisper.cpp](docs/DEPENDENCIES.md#speech-to-text) | Speech to text | Optional | MIT |
| [Piper](docs/DEPENDENCIES.md#natural-voice) | Natural voice | Optional | MIT, with a GPL part |

**[The full breakdown](docs/DEPENDENCIES.md)** has every package with its version, size, source, licence and checksum, plus [what needs what](docs/DEPENDENCIES.md#what-needs-what), [online services](docs/DEPENDENCIES.md#online-services-all-optional) and [how downloads are checked](docs/DEPENDENCIES.md#how-downloads-are-checked).

## How it works

```mermaid
flowchart LR
  You["App window, browser<br/>or phone"] --> Gateway["The app's server<br/>sign-in, chats, tools"]
  Gateway --> Engine["llama.cpp<br/>with your model"]
  Gateway -->|asks you first| Files["Folders you share"]
  Gateway --> Docker["Docker: sandbox, live browser,<br/>CAD, Ghidra"]
```

One small server on your PC stands between everything, and the model is only reachable through it. [How it works](docs/ARCHITECTURE.md) explains the steps behind an answer, how a 35B model fits on a 6 GB card, and [which file does what](docs/ARCHITECTURE.md#which-file-does-what).

## Privacy and security

- Your chats, files and voice stay on your PC. There's no telemetry.
- It goes online only to download what you choose, or when you let it use the web or connect an account: [the full list](docs/SECURITY.md#when-it-goes-online).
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
| `.\ai.ps1 software` | Extra tools: what's there, and installing them |
| `.\ai.ps1 bench` | Measures the speed |

All of them: [Usage](docs/GUIDE.md#usage).

## Build it yourself

```powershell
git clone <this repository's address>
cd YSSVirus-Assistant\app
python aictl.py start web
```

The tests need no model, graphics card or internet:

```powershell
python -m unittest discover -s tests
```

[For developers](docs/DEVELOPING.md) covers the page tests and rules worth keeping. There are separate pages for building [Setup](app/installer/README.md) and the [Android app](app/android/README.md).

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

## If something goes wrong

| What you see | What to do |
|---|---|
| Windows blocks the Setup file | It isn't code-signed: *More info → Run anyway*, after comparing the checksum |
| "Missing Visual C++ runtime" | Install it [from Microsoft](docs/DEPENDENCIES.md#visual-c-runtime), then load the model again |
| The model won't load, or is very slow | Choose a smaller one: Repo → *Pick a model for me*. See [Speed](docs/GUIDE.md#speed) |
| A tool says Docker isn't running | Open Docker Desktop and try again |
| A model download stops | Start it again: it carries on where it stopped |
| Your phone can't find the PC | Turn on sharing, use the same Wi-Fi, and allow Python in Windows' firewall on private networks ([steps](docs/GUIDE.md#use-it-from-another-device)) |

## Status, licence and credits

Experimental, made by one person for their own use first. Expect rough edges, and please report them.

- **Licence:** the project's code is [MIT](LICENSE). Models and extra tools have [their own licences](docs/DEPENDENCIES.md#licence-notes).
- **Made by** YSSVirus, with most of the code written by Claude (Anthropic).
- **Stands on** [llama.cpp](https://github.com/ggml-org/llama.cpp), open-weight models, and everything on the [dependencies page](docs/DEPENDENCIES.md).
