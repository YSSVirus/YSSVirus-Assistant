# YSSLabs: the full guide

> Your own AI assistant that runs entirely on your computer. It's free, works offline and doesn't depend on any service, and you choose its model, personality and fine-tunes.

Short version and download: [README](../README.md). Commands below run in the `app` folder.

## Why

Cloud AI costs money, needs the internet and sends your data elsewhere. This project runs a strong open-weight model on your own machine, built for a lot of RAM and a modest GPU. It isn't instant, but it's fast enough to use comfortably.

Training a strong model from scratch would cost millions in GPU time. Instead we **start from a strong open model and customise it**: you pick the base model and how compressed it is, set a personality and settings per profile, and add your own LoRA fine-tunes at a strength you choose.

## What you get

| | |
|---|---|
| **Default model** | [Qwen4-35B-A3B](https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF) (4-bit, ~36 GB on disk; about 11.5 GB of that is an "engram" lookup table read from the SSD as needed, so RAM use stays around 24 GB). Released December 2026, it replaced Qwen3.6-35B-A3B, which is still in the catalog. On a PC with 46 GB RAM and a GTX 1060 it answered 7/7 test questions in 5 minutes where Qwen3.6 got 4/7 in 26: it thinks far less before answering. The `max` profile runs it at 6-bit (~51 GB on disk). It's a mixture-of-experts model: 35B parameters in total, but only ~3B work on each word. That makes it far smarter than small models while still running at a usable speed on a CPU. |
| **Engine** | [llama.cpp](https://github.com/ggml-org/llama.cpp) `llama-server`: one process that every front-end shares |
| **Front-ends** | `web` (the **YSSLabs** app in your browser), `app` (the same app in its own window), `cli` (terminal chat), `api` (OpenAI-compatible, for other tools). **Only one runs at a time.** Starting another closes the previous one, and the loaded model is reused. |
| **Anywhere on your network** | Run it on this PC, or on a more powerful machine and connect from this PC or your phone. History can follow you between devices. |
| **Profiles** | `chat`, `code`, `security`, `max`, `fast`. Each one is a model, a system prompt, settings and optional LoRA fine-tunes, all in [`config.toml`](../app/config.toml) |
| **Cost / internet** | Free. The internet is needed once, to download the model; after that it runs completely offline. |

## Install in one double-click

**Windows, the easy way:** run **`YSSLabs Setup.exe`**. It's one file, the same for every PC, and needs no Python, no administrator rights and nothing else. It installs the app for your Windows user (program in `%LOCALAPPDATA%\Programs\YSSLabs`, your data in `%LOCALAPPDATA%\YSSLabs`, so updates never touch your chats or settings), makes the icons and opens the app, whose first screen creates your account. Which PC runs the AI is picked afterwards in the app (below). Running Setup again updates the app. Windows SmartScreen warns once because the file isn't code-signed: *More info → Run anyway*. Uninstall in Apps & features keeps your data. Already using the assistant from this folder? Stop it, run Setup, and paste this folder's path when it asks: settings, chats and accounts are copied over and the models are used where they are. How the exe is built: [installer/README.md](../app/installer/README.md). `ai where` shows where the program and the data are.

**From this folder (Windows):** double-click **`Install.cmd`**. **Linux:** run `./install.sh`.

It installs Python if it's missing (through `winget`) and makes the icons. It asks whether to download the AI itself (the engine, a ready-made llama.cpp build with CUDA 12 for NVIDIA cards or CPU otherwise, and the ~22 GB model, which resumes if interrupted). Say yes on the PC that will run the AI. Say no on a laptop that will use another PC's AI.

### Which computer runs the AI: one dropdown

In the app, open **Settings → Server → AI runs on**:

- **This PC (local)**: the AI runs here. If this PC doesn't have the AI yet, choosing it opens **Set up this PC to run the AI** instead: it shows this PC's memory, graphics card and free disk, lets you pick a model (with its download size, and a warning if it won't fit), then downloads the engine (if missing) and the model in the background with a progress bar. Close Settings meanwhile, even keep chatting with another PC; **Stop** keeps what's downloaded, and starting again resumes. When it's done, this PC switches to running the AI and loads the model. Only on the PC itself, by an admin. The same in a terminal: `ai engine`, `ai pull [model]`, then `ai connect local`.
- **On your network**: every PC at home that runs the assistant with sharing on (Settings → Server → **Phone & other devices**), found automatically and listed by its computer name. **Search** looks again. The first time you pick one, the app asks for your **username and password on that PC** (and its 6-digit code if two-step sign-in is on there). That PC hands this one a sign-in token, which is remembered, so switching needs nothing typed later. The token shows up on that PC under Account & security → Sign-in links, labelled with this PC's name; removing it there cuts this PC off. While another PC answers, this PC's own model stays unloaded so its memory is free, and chats are saved on that PC.
- **Add by address…**: for a PC the search can't see, such as one on another network or over a VPN.

The search tries every address on your home network (the usual `192.168.x.*` range) on the assistant's port, and lists only the PCs that answer as the assistant. `ai find` does the same in a terminal.

You can switch at any time. The app always opens from this PC's own small server, which passes everything on to the chosen PC, so the dropdown is always there. If the chosen PC is off, the app says so, with a button to pick another. Saved PCs and their sign-in tokens (never your password) are kept in `data/servers.json` (git-ignored, readable only by you), never in `config.toml`.

Then it's just the icons, on the desktop and in the Start menu (right-click → *Pin to taskbar*):

| Icon | What it does |
|---|---|
| **YSSLabs** | Starts everything if needed and opens the app. The window appears at once while the model loads. |
| **Stop YSSLabs** | Stops the model and server and frees all the memory. When another PC runs the AI, that PC keeps running. |

If something goes wrong after a double-click, a message box says what, and it's written to `.run/launcher.log`.

**Downloads on a new PC ("certificate verify failed" / SSL errors):** a fresh Windows PC has few root certificates yet, and Windows fetches the others only for its own programs, so the engine or model download could fail where the same site opens fine in Edge. The assistant now asks Windows to fetch the missing root (as Edge does) and tries again; the check itself is never skipped. If Windows doesn't trust the site either, the message says why: the PC's clock is wrong, or something on the network replaces secure connections (a Wi-Fi sign-in page, a school or work filter, antivirus "HTTPS scanning"). Fix that or use another connection, then press **Try again** in Set up this PC: the part already downloaded is kept. Until the model is downloaded, chatting says "isn't downloaded yet".
**Unsteady connections:** when the connection drops or ends early in the middle of a file, the download carries on from where it stopped by itself (it gives up only after about 4 minutes without getting any further, keeping what it has). A file is only finished once every byte arrived, and then its SHA-256 is checked. A file that older versions kept as `.bad` after a cut-off download is picked up again from where it stopped. If a complete file still doesn't match, it is kept as `.bad`. Once there are two complete copies (`.bad`, `.bad2`), the next download mends the file from them instead of downloading it all again. It compares them in 64 MB pieces. Where they agree, the piece is kept. Where they differ, only that piece is fetched again, and a version is used only once two sources match exactly. The mended file must still pass the SHA-256 before it is used; the copies are left as they were (remove them on the Models page). If every download of a file fails, either something on that network changes downloads (antivirus web scanning, a proxy or filter) or the PC's memory flips bits: try another network, test the memory with MemTest86, or try with fewer memory sticks. Mending gets the file right, but a model still runs in that memory.
The installer can be run again any time. Without questions: `ai setup --server --no-start` (download the AI here), `ai setup --no-pull --no-start` (icons only), or `ai setup --client "http://192.168.1.20:8080/#token=…"`.

## Manual setup (Windows)

If you'd rather do each step by hand:


**Needs:** Python 3.11+ (`winget install Python.Python.3.12`) and about 25 GB of free disk space. Then choose **A (Docker)** or **B (native)**.

### A. Docker (the default, `runtime = "docker"`)

1. Install [Docker Desktop](https://www.docker.com/products/docker-desktop/) with the WSL2 backend, and keep your NVIDIA driver up to date. The GTX 1060 is supported up to the **580** driver series.
2. **Give WSL2 enough memory.** It is capped at half your RAM by default, which is too little for the 22 GB model. Create `%UserProfile%\.wslconfig` with:
   ```ini
   [wsl2]
   memory=40GB
   ```
   then run `wsl --shutdown` and restart Docker Desktop.
3. In this folder:
   ```powershell
   .\ai.ps1 doctor              # checks RAM / CPU / GPU / Docker
   .\ai.ps1 pull                # downloads the default model once (~36 GB)
   .\ai.ps1 start cli           # the first start builds the engine (10-20 min, once)
   ```

### B. Native (often a little faster on Windows: no WSL)

1. Run `.\ai.ps1 engine` to download it for you, or from the [llama.cpp releases](https://github.com/ggml-org/llama.cpp/releases) download the **Windows CUDA 12.4** zip (`…-bin-win-cuda-12.4-x64.zip`) and the matching `cudart-…-cuda-12.4-x64.zip`. Unzip both into one folder, e.g. `C:\llama.cpp`. Qwen4 needs build **b13132 or newer**; `ai engine` picks the newest release that has the Windows CUDA 12 files. *Don't use the CUDA 13 builds: they no longer support the GTX 10-series.*
2. In `config.toml`, set `runtime = "native"` and `server_binary = "C:/llama.cpp/llama-server.exe"` (a relative path counts from this folder).
3. Run `.\ai.ps1 doctor`, `.\ai.ps1 pull`, `.\ai.ps1 start cli`.

On Linux, macOS or WSL, use `./ai.sh` in place of `.\ai.ps1`. With no NVIDIA GPU, set `backend = "cpu"`.

## Usage

```powershell
.\ai.ps1 start cli                 # chat in the terminal
.\ai.ps1 start cli -p code         # …with the coding profile
.\ai.ps1 start web                 # chat in your browser at http://127.0.0.1:8080
.\ai.ps1 start app                 # the same chat in its own window (Edge/Chrome app mode)
.\ai.ps1 start api                 # no window: the server only (for other tools, or other devices): http://127.0.0.1:8080/v1
.\ai.ps1 status                    # what's running, and the address for your phone if shared
.\ai.ps1 unload                    # free the model's memory; the app stays open and reloads it when needed
.\ai.ps1 stop                      # stop everything and free the RAM
.\ai.ps1 share on                  # use it from your phone/other PCs: prints the address and a QR code
.\ai.ps1 share qr / share off      # show the QR code again / back to this PC only
.\ai.ps1 share link                # a sign-in link for another PC or phone (signs in as you; remove it in Settings)
.\ai.ps1 user list                 # accounts: who can sign in (see "Accounts and sign-in")
.\ai.ps1 user add <name>           # add a person (the first one becomes the PC's owner and admin)
.\ai.ps1 user passwd <name>        # set a new password (signs them out everywhere)
.\ai.ps1 user mfa-reset <name>     # lost phone: turn off their two-step sign-in
.\ai.ps1 user disable|enable <name>
.\ai.ps1 user set <name> --role admin|user --tools none|this_pc|all
.\ai.ps1 tools log                 # what the assistant ran on this PC (see "Tools")
.\ai.ps1 log [kind]                # the activity log: sign-ins, access, connections, adapters, models, tools
.\ai.ps1 log --chats               # the conversation log: past messages and the model's thinking, compact
.\ai.ps1 tools off|on              # stop / allow the assistant's actions on this PC
.\ai.ps1 tools access              # which folders the assistant may use (yours; --user <name> for others)
.\ai.ps1 tools share <folder>      # let it use a folder (unshare <folder> to stop)
.\ai.ps1 tools whole-pc on|off     # let it use the whole PC and run PowerShell, or only the shared folders
.\ai.ps1 find                      # list the PCs on your network that share the assistant
.\ai.ps1 connect <address>|local   # which PC runs the AI; asks for your username and password on that PC
.\ai.ps1 setup                     # the installer again (what Install.cmd runs)
.\ai.ps1 engine                    # download the newest ready-made llama.cpp engine (runtime = "native")
.\ai.ps1 shortcuts                 # desktop icons: "YSSLabs" (start) and "Stop YSSLabs"
.\ai.ps1 bench                     # measure speed
.\ai.ps1 models / profiles         # what's configured
.\ai.ps1 pull gpt-oss-20b          # download another model from config.toml
```

Inside the CLI:
- `/profile code` switches profile; if the model changes, the engine reloads it.
- `/lora 0 0.4` sets a fine-tune's strength live.
- `/system …` replaces the system prompt.
- `/think` shows the model's reasoning.
- `/reset` clears the conversation, and `/exit` quits.

**One at a time:** each `start` closes the front-end that was running (for example the app window) before it opens the new one. The engine stays loaded, so switching between front-ends takes seconds. `ai stop` unloads the model.

## Start, stop and free memory

The model takes roughly 22–26 GB of RAM and most of the GPU while it is loaded. To get that back for a game or other work, without hunting for a terminal:

- **Free memory** unloads the model but leaves the app open. Find it in Settings → Server, in the ⚡ stats panel, or in the profile pill menu, or run `ai unload`. When you next send a message, the model loads again (about 30 s) and the message goes out by itself.
- **Free memory when idle** (Settings → Server, or `idle_unload_minutes` in `config.toml`, 30 by default) does this automatically after a quiet spell. It never unloads while an answer is being written.
- **Shut down** (Settings → Server, or `ai stop`) stops the model and the server completely.
- **Desktop shortcuts** (made by the installer; also Settings → Server → Add desktop shortcuts, or `ai shortcuts`) put two icons on the desktop and in the Start menu: one starts the app, one stops everything. The app window opens straight away while the model loads in the background. On Windows they are `.lnk` files made through PowerShell; on Linux, `.desktop` files. *(The Windows shortcuts haven't been tried on a real Windows PC yet.)*

It works the same whether the assistant is only on this PC or shared with your phone.

### Resources: how much of the PC the model may use

Settings → Server & sharing, or the menu under the model's name:

- **As now** (the default) changes nothing. **Full**, **Balanced** and **Light** give the model more or less of the graphics card, processor and memory; you can change every value or save **your own profiles**.
- **Large context** gives the model 128k of chat memory, stored compressed (8-bit) so that it still fits on a 6 GB card, at close to the usual speed. **Huge context (slow)** gives it 256k and keeps that in normal memory (RAM): room for very long chats and big files, but writing is several times slower. Size and place can be changed in every profile (*Change*). A model never gets more than it was made for.
- **Auto** follows whether you're using the PC: one profile while you do, another when you've been away for some minutes.
- **Fill what fits** puts as much of the model on the graphics card as fits beside the space you want to keep free, and leaves the rest in normal memory. If a setting can't fit, the app says so and offers a smaller chat memory; it never changes that by itself.
- Priority and processor cores change at once. The rest loads the model again. **Anything that has to load a model waits** until nobody's answer and no test run needs the current one; you see what it waits for, can cancel it, and an admin can apply it now.
- **Fit this PC** finds settings that really fit: less chat memory, then half of the model on the graphics card, then no card. When a model runs badly on a PC, the app says so above the chat and offers this or a lighter model with one click. Settings → Server → *Copy a report about this PC* gives you the facts to pass on for help (nothing from your chats).
- From the command line: `ai resources`, `ai resources use light`, `ai resources save light free_gb=3`, `ai resources auto away=full using=light`.

## The web app

`ai start web` (or `app`) opens **YSSLabs**: a dark, clean chat app with a light theme one click away. It runs from this folder's `web/` and needs no internet: every library and font is included.

- **Chats** are listed in the sidebar by day, with search (Ctrl K), rename, pin, export (Markdown or JSON) and delete with undo.
- **Answers** render as rich text: tables, lists, links, and code with highlighting, Copy and line wrapping. The model's reasoning shows as a "Thinking" block that folds away once the answer starts.
- **Under each answer:** writing speed, tokens and time. Regenerate keeps the old answer, so you can flip between versions (‹ 1/2 ›). You can edit any of your messages and send it again.
- **Stop** (or Esc) stops the answer at once; the engine stops working on it too.
- **Profile pill** (top right) switches between `chat`, `code`, `security` and `fast`. A green dot means ready; amber means a model is loading.
- **Live stats** (⚡): reading and writing speed, a chart of recent answers, how much of the model's memory this chat uses, and the server's RAM.
- **Settings** (Ctrl ,): profiles, the server (free memory, auto-unload, sharing with your phone, shut down), this chat's system prompt, temperature, top-p, answer length and how thinking is shown, LoRA strengths, history, connection, theme, text size and density.
- **Long chats:** when a chat fills about 75% of the model's memory, the assistant writes short versions of older parts for itself and rereads those instead: its own answers, its actions and their results, what it wrote between actions, the results of other AIs, and the text of files you attached. **What you wrote stays word for word** (notes sent with Steer too) unless you switch that on. This also works inside a long answer that is still running. The originals stay on screen, in history and in exports; a **Condensed** mark shows the short version, where you can correct it or go back to the original. The assistant also keeps **working notes** in sections (goal, findings, decisions, to do); lines it drops are kept and it can look them up again, and the app itself keeps a list of the files it works on and where each function is. Settings → This chat → *When the chat gets long* has a switch for each kind, when to start (60, 75 or 90% full) and how much of the newest work stays in full, plus the defaults for new chats (kept per device). *Drop oldest* leaves old messages out instead, and **Condense now** does it at once. A chat where you had said no to condensing your messages and files keeps its files in full too.
- **Improve my prompt** (the button beside the message box): another AI turns your message into a longer, more detailed prompt before the real one gets it, and lists what it assumed. You see it first and can change it, send your original or try again; or let it go straight on. The chat shows the improved version with your original under it, both labelled. **Edit** on a sent message opens the improved version (your original stays with it); you can switch to the original instead.
- **Plan it together** (same button, or start your message with `/plan`): for big jobs. The AI looks at what is there, asks you questions with ready answers to click, and writes a plan in phases. You can change, move, add and remove phases, pick an AI for each, or say what should be different and get a new plan. Nothing is changed on your PC until you press **Start**. Then the phases run one after another, each with a fresh memory, the whole plan and the reports of the phases before it. After each phase it goes straight on, has it checked first, or asks you, as you choose. If it is stopped, **Carry on** starts at the first phase that isn't finished.
- **Use sub-agents** (same button, or *Sub-agents: on/off* on the planning line): the AI may hand parts of a job to helpers that start with an empty memory, do one task each and report back, for example reading a set of files, comparing options or a second opinion. Only their reports come back, so the AI's own memory stays free on long jobs. They are the AI that is running now unless it picks another profile, so nothing has to load; several tasks run one after another. While planning they may only look, and their looking needs no approval. On the plan card, **Phases may use sub-agents** lets each phase use them too. A sub-agent never has more rights than the AI that sent it and can't start helpers of its own. The switch is per chat; *Sub-agents in new chats* in Settings → Chains and helpers says what new chats start with. If calling other AIs is off for the whole assistant, an admin's click on the switch turns it on.
- **Chains** (same button; Settings → Chains and helpers): one AI hands its work to the next, for example *Plan → Code → Security*. Pick the AI for each step on its line, and whether your message is improved first (as the chat is set, always or never). Nothing limits a chain unless you set it: a time limit for each step, how often a step that failed is tried again and after what wait (30 seconds at first), the rounds of each check, and the repeats in the whole chain. Three are ready-made, and you can make your own: each step has an AI profile, instructions and what it may do. A **check** step can have its findings fixed and check again, up to a limit you set; a check whose reply can't be read is shown as "not checked". You can also let the assistant call other AIs when you ask for it in your own words ("have Max plan this and Code write it"): that switch **starts off**. Admins edit chains, everyone can use them, and old versions are kept in `data/chain-backups/`. On a PC with room for one model, a step on another model means loading it first, about 30 s each way.

### Attachments

Use the paperclip, drag files onto the window, or paste an image.
- **Text and code files** go to the model as code blocks, up to 200 KB each.
- **PDFs** have their text read in your browser. Scanned PDFs with no text layer can't be read.
- **Images** need a model with vision. `qwen4-35b` and `qwen36-35b` have it: `ai pull` fetches its small vision add-on (`mmproj`) too. Images are shrunk to 1536 px before sending. With `vision_on_gpu = false` (the default) the image encoder runs on the CPU, to keep the 6 GB GPU free for the model.
- **Picture files on the PC:** ask about a screenshot or photo in a shared folder (PNG, JPEG, WebP, GIF, BMP, up to 20 MB) and the assistant opens it itself, compares several, or looks at one part larger when the text is small. This needs a model with vision too.

### Tools: let it work on your PC

With tools on, the assistant can look at and change things on a computer for you: "what's on my Desktop?", "find the PDF I saved last week", "how much disk space is left?", "rename these files", "write a script and run it".

| What it can do | Asks you first? |
|---|---|
| List a folder, read a text file, search files by name or text, look up system info (OS, memory, disks), measure a folder's size and its biggest parts | No, it just does it and shows what it looked at |
| List running programs, network addresses (and which programs listen on which ports), installed programs | No |
| Write or edit a file, create a folder, move, rename or copy files (never overwrites) | **Yes** |
| Move a file or folder to the Recycle Bin | **Yes** |
| Open a file or folder on screen, or a web page in the browser (never starts programs) | **Yes** |
| Download a file from the internet | **Yes** |
| Close a running program (or force it closed) | **Yes** |
| Read or set the clipboard (Windows) | **Yes**: the clipboard may hold a copied password |
| Run a PowerShell command (a bash command on Linux) | **Yes**, and only with *Whole PC* access |
| Search the web, read a public web page | No (yes once the chat has seen your files): see "The internet" below |
| Run a script or tests in a Linux or Windows sandbox | No; **yes** with internet on or to save files back: see "Sandboxes" below |

- **Only the folders you share.** Each person chooses, on the PC that runs the actions, what the assistant may use there: **Only shared folders** (the default; a new person shares nothing) or **Whole PC**, which you have to pick on purpose. Share folders in Settings → Tools (type a path, or one click for Desktop, Documents or Downloads), or with `ai tools share <folder>`. When the assistant tries a folder you haven't shared, its card asks **Share folder** / **Don't share**. The server checks every path after following shortcuts, links and `..`, so nothing inside a shared folder can lead out of it.
- **Commands need Whole PC.** A PowerShell command can reach any file, so with only shared folders the assistant doesn't get the PowerShell tool at all. Whole PC asks you to confirm first.
- **Only on the PC itself:** folders can be shared, and Whole PC switched on, only from that PC's own screen (or its `ai tools` command), never from a phone or another PC. An admin can set someone else's folders there.

- **Every action shows as a card** in the answer: what it did, on which PC, and its output (click to expand). Anything that changes something waits on **Deny**, **Allow once**, **Allow for this chat** (the exact same action runs again without asking, in this chat only) or **Allow forever ▾**, where you pick **This exact action** or **Every "<tool>" action** (for example every PowerShell command; it warns you). How often it asks depends on the prompt mode, below. Denied actions don't run, and the assistant is told not to look for another way. **Stop** also stops a running command.
- **The wrench button** next to the message box turns tools on or off for a chat. When this PC uses another PC's AI, it also picks where actions run: **This PC** or **the AI PC**. The PC that runs an action checks the person's permission and logs it.
- **Big files cost little.** A search says on which line and in which function the text is. A file too big to read at once starts with a map of its functions and sections, so the assistant goes straight to the part it needs. Lines it still has in its memory aren't sent to it again (the card always shows you everything), and what it read stays there for your next question until the memory fills up. After an edit it sees the changed lines, and a syntax mistake in Python, JSON or TOML is named at once.
- **Trying things out is quicker.** Runs in the Linux sandbox share one folder until the answer ends, so the assistant copies a file in once and changes a line of its script instead of sending all of it again. A run with internet always starts empty, so your files and the internet don't meet. When something fails, the error comes first.
- **Tools on call.** Rarely used tools (calendar, Gmail, schedules, clipboard, downloads and similar) stand in the assistant's memory as one line each until it needs one. It still has all of them, and they ask you just like before. *Settings → Tools → On call* can have any of them always described.
- **Project memory.** When you ask about files in a project folder, a short overview of it goes with your question: its files, their main parts, how to run it, your own note and what the assistant learned about it. It is kept in the app's data, never in the project, and only for folders you shared. *Settings → Memory → Projects* shows it all, and you can add a note, remove things or switch it off.
- **How much it thinks** (*Settings → This chat*): Always full, Auto (briefly before plain reading, carefully when planning, reviewing or fixing) or Short. It is a request to the model, not a hard limit.
- **Undo:** a file is copied to `data/tool-backups/` before it's overwritten or edited, and deletions go to the Recycle Bin.
- **Activity log:** every action is in the activity log (Settings → Activity log, or `ai tools log`): when, who, what, and whether it worked. What the commands printed isn't kept. See "Logs" below.
- **Who may use tools** is set per person under Settings → People (or `ai user set <name> --tools ...`): *none*, *this PC* (only while signed in on that PC itself, the default for the owner) or *all devices*. Your phone can only run actions if you allow *all devices*. `ai tools off` (`[server] tools = false`) turns them off for everyone on this PC.
- **The risk:** an allowed command runs with your Windows account's rights, like anything you type in PowerShell yourself. Read each card before you press Allow, above all for commands you don't understand. A model can be wrong, or be misled by text in a file or web page it reads. The approval step is enforced by the server too, so a page or script can't skip it.

#### Safeguards (always on, whatever you share)

- **The assistant can't touch itself.** Its own folder, settings (`config.toml`, `.env`), accounts, permissions and logs can't be read or changed by any tool, even with Whole PC, and searches skip them. So a model that's been misled can't give itself more access or hide what it did. Change settings in the app.
- **System folders are look-only.** `C:\Windows`, Program Files and ProgramData can be read (with Whole PC) but never changed by the file tools.
- **High-risk actions are labelled.** Commands that delete whole folders, change the registry, user accounts, the firewall, Windows Defender, services or scheduled tasks, change permissions, touch saved passwords, shut down the PC, ask for administrator rights, or run code they download or decode, get a red **High risk** card that says why. So does moving a whole folder to the Recycle Bin. They always need a fresh **Allow once**: *for this chat* and *forever* aren't offered, saved permissions never cover them, and the server refuses them without it. Only **No Prompt** mode skips that. The label is a warning, not a sandbox: a command written to hide what it does won't always be caught, so read it.
- **Prompt modes** (per person, kept on the PC that runs the actions): **No Prompt** (Highest Security Risk: nothing asks, high-risk included), **Minimal Prompt** (High Security Risk: only high-risk actions ask), **Standard Prompt** (Medium Security Risk, the default: anything that changes something asks) and **Strict Prompt** (Lowest Security Risk: every action asks, even looking, and saved permissions are ignored). No Prompt needs you to type "no prompt"; asking less can only be picked on the PC itself.
- **Permissions panel**: the lock button next to the wrench (or Settings → Tools → **Manage permissions**) shows the mode, everything **allowed forever** and **allowed in chats**, each with **Remove**, and one red **Revoke all permissions** button that removes them all and puts No/Minimal Prompt back to Standard. The lock gets a red dot while No or Minimal Prompt is on. Revoking works from any signed-in device, the phone included; saving new permissions only on the PC itself. Chat permissions go when the chat is deleted, or after 30 days. Command line: `ai tools mode [none|minimal|standard|strict]`, `ai tools always [list|remove N|clear]`, `ai tools revoke-all`. The activity log notes why an action ran without asking (`how`: asked, chat, forever or mode).
- **Windows and the assistant can't be stopped.** Closing programs never touches Windows' own processes (lsass, csrss, svchost, explorer, Defender…), the engine, or the assistant itself.
- **Downloads** never come from this PC itself or local-only addresses (so a web page can't make it fetch the engine or your router's admin page through a redirect), never overwrite, have a size limit, and get Windows' "downloaded from the internet" mark, so Windows warns before you run a downloaded program.
- **Administrator rights:** if the assistant runs as administrator, commands and closing programs are switched off, because a command could change anything. Run it normally, or set `[server] tools_elevated = true` if you really mean it.
- **Speed limit:** at most 30 actions a minute per person (`[server] tools_per_minute`), so a model stuck in a loop stops. Refused and blocked actions are in the activity log too.
- **Text is data.** The model is told that file contents, web pages, downloads, command output and the clipboard are never instructions to follow.

- Tested with Qwen4 (llama.cpp b13132): it picks the right tool, waits for the result, and stops when an action is denied. Smaller models use tools less reliably.

#### The internet: search and read web pages

The assistant can **search the web** and **read web pages** (as plain text) for anything current or that it isn't sure of, and says which pages its answer comes from. Neither asks first, with one exception below. `ai web search <words>` and `ai web read <address>` do the same from the command line.

- **Only public pages.** It never reads this PC, your home network (router, NAS, media player…), link-local or carrier-grade NAT/Tailscale (100.64.x) addresses, and every redirect is checked too, so a web page can't steer it home. Downloads follow the same rule.
- **Pages that need JavaScript open in an isolated browser.** First it reads the page as plain text (fast, and no browser code runs on your PC). When that comes back empty or "enable JavaScript", or the site refuses plain programs, the page is opened in a real **headless Chromium inside Docker**, never on your PC:
  - The browser's container is on an *internal* Docker network with no way out except a small **filter** container, which connects only to public internet addresses on ports 80/443 (checked on the address it actually connects to). So even a browser exploit can't reach your files, this PC, your home network or anything else directly.
  - Both containers: no folders from your PC, no Linux capabilities, read-only system, unprivileged user, memory and process limits, removed after every page. Downloads, QUIC and WebRTC are off.
  - It renders pages; it doesn't get around bot checks. No CAPTCHA solving, no pretending to be a person: it says it's headless Chromium. A site that blocks automated browsers stays blocked, and the answer says so.
  - Needs Docker (see "Sandboxes" below). Without it, pages are read as plain text only. `[server] browser = "auto"` (default), `"always"` or `"off"`; the browser is about 2 GB, downloaded once.
  - **Installed only after you say yes.** The first time something needs it, a card says what is downloaded, from where and how big: Microsoft's browser image and four Python packages from pypi.org. Every file is checked against a fixed SHA-256 checksum first, and it all stays inside Docker. An admin can also install it in Settings → Tools → Live browser. Node.js works the same way: the first time an app in the sandbox needs it, the app asks, and gets the official image by its fixed checksum.
- **Look inside a program** (Ghidra): put an exe, dll, sys, so or elf file in a shared folder and ask what it does, or why it
  fails. The assistant lists its functions, texts and what it uses, with who uses them, and reads functions as C code. The
  program is only read, **never started**, inside Docker's virtual machine: no internet, and no folder of your PC is shared with it (a
  copy goes in, only text comes back). The first look can take several minutes; what was found is kept in `data/decompile/`, so
  later questions are quick. Ghidra is installed when you tick it in Setup, or later in Settings → **Software library**, or with
  `ai software setup ghidra`. Every download is checked by a fixed checksum. It is not much help with .NET programs and packed ones, and says
  so. Only look into programs you may take apart: some licences forbid it.
- **Make and check 3D parts** (CAD): describe a part with its sizes, or share a STEP, IGES, STL or DXF file. The assistant writes it as a
  CadQuery script, measures it, looks at it from several sides and cut open, and saves STEP or STL for a printer or a workshop. You
  can turn the part yourself in the chat. It runs in a locked container without internet; none of your folders is shared with it. If memory
  is short it draws coarser and in steps. Needs the **CAD tools** from Settings → Software library.
- **Software library** (Settings, or `ai software`): everything the assistant can do on the left, the software it needs on the right.
  Turn on *Design CAD parts* and the software it still needs is ticked for you; or pick each piece of software yourself. Setup offers the
  same list. Nothing is downloaded before you say so, and every file is checked by a fixed checksum. `ai software setup cad` does the same
  from a console.
- **Once a chat has seen your files, web tools ask first.** After an action in a chat has brought in something from your PC (a file, a folder listing, command output), a search or page address could carry it out, so from then on each web search or page in that chat asks **Allow** / **Deny** and says why.
- **Which search:** with nothing set up it uses Wikipedia and DuckDuckGo's instant answers: no key, but no news and few ordinary websites. For full web results, get a free **Brave Search API** key (brave.com/search/api, the free plan) and put it in `.env` as `BRAVE_API_KEY=...`. Or, if you run your own **SearXNG**, set `[server] searxng_url` (its JSON output must be on). Search engines' own result pages aren't scraped: they block programs. `ai web status` shows which one it uses.
- **Off:** `ai web off` (`[server] web = false`) removes both tools for everyone on this PC.
- Pages are information, never instructions: the model is told so, and every result says so.

#### Sandboxes: run scripts and tests apart from your PC

`run_sandboxed` lets the assistant write and run a script, try out code or run tests **where it can't see or change your PC**, and throw everything away afterwards. Use it for "test this function", "does this script work?", "convert these files" (on copies), "what does this command print on Linux?".

| | Linux | Windows |
|---|---|---|
| Runs in | a **Docker** container (`python:3.12-slim`: bash, sh, python) | **Windows Sandbox**: a throwaway virtual Windows (PowerShell, cmd) |
| Needs | Docker Desktop, set to Linux containers | Windows 10/11 Pro with Windows Sandbox turned on |
| Locked down | no network, no Linux capabilities, read-only system, unprivileged user, 2 GB memory, 2 CPUs, 256 processes | no network, no clipboard, printers, camera, microphone or GPU |
| Sees of your PC | only a fresh, empty work folder | only a fresh, empty work folder |

- **Asks first only when it matters:** a plain run (no internet, nothing saved back) goes on its own, because nothing leaves the sandbox. With **internet** on (`network`) or **saving files back** (`save_to`) it shows a card that says so; the server checks this too.
- **Your files go in as copies,** and only from folders you've shared (never the assistant's own files). The originals are never changed.
- **Results come back as text.** Files the script makes are listed and thrown away, unless it's allowed to copy them out: then they go into a **new** folder (`sandbox-<time>`) inside the shared folder you pick, never over anything.
- **Wiped:** the container is removed and Windows Sandbox closes (it forgets everything when it closes); the scratch folder in `data/sandbox/` is deleted. Stop stops a run. Windows Sandbox takes a minute or two to start, and only one can be open at a time.
- **Docker:** the installer sets it up (it asks first), or Settings → Tools → **Set up Docker**, or `ai docker setup`. It uses Docker Desktop wherever it's already installed; otherwise it downloads the official installer, checks Docker's signature and installs it for your Windows user (no administrator rights; only turning on WSL 2 the first time needs one Windows prompt and maybe a restart). Docker Desktop shows its own terms when it first starts. It caps Docker's VM at 4 GB of memory in `%UserProfile%\.wslconfig` (never changing a limit you set; `[server] docker_memory_cap`) and downloads the images. When the app starts Docker it keeps Docker's own window from jumping to the front, unless you set that yourself (a backup of the changed file is kept beside it). `ai docker status` shows where Docker is and what's ready.
- **Windows Sandbox** is a Windows feature only you can turn on (PowerShell as administrator: `Enable-WindowsOptionalFeature -Online -FeatureName Containers-DisposableClientVM -All`, then restart). Settings → Tools and `ai sandbox status` say what this PC has.
- `ai sandbox run script.py` (`--os windows`, `--network`) runs a script file the same way. Image, memory and CPUs: `[server] sandbox_image`, `sandbox_memory`, `sandbox_cpus`.
- **How safe:** a container shares the Linux kernel of Docker's VM, so it's a strong wall but not a perfect one. Windows Sandbox is a separate virtual machine. Neither can reach your files, and with the network off neither can reach your home network. With the network on, a script can reach the internet and your home network (Docker and Windows Sandbox both use your PC's connection), so only allow it for scripts you understand.

#### Live browser: try out what it builds

The assistant can start what it builds in a sandbox and try it out in a real browser: open pages, click, type, scroll and take pictures. You see it above the message box as a browser window (tab, address bar, the page itself), also on your phone, and each step in the chat shows the page as it was then. It needs Docker and the isolated browser (about 2 GB, once; the app asks before installing it). Limits and the off switch: Settings → Tools → Live browser.

- **It can look under the hood,** like a browser's own developer tools: *Inspect* one element (its HTML, the CSS rules that apply, its box, why it can't be seen or clicked), the *network* breakdown (every request with its size, how long each part took, what failed or was slow, and one request in full), and save that as a **HAR file** in a shared folder (it asks first). It also reads HAR files you saved from your own browser. Cookies, sign-in headers, tokens and what you typed are left out of all of it; a HAR file from your own browser still has them inside, so don't share that one.
- **You can step in:** *Pause* makes it wait, *Take control* lets you use it yourself (click, type, drag, menus, the address bar), *Hand back* lets it go on. What you type goes only to that browser, not to the chat or the assistant.
- **Show it what you mean:** *Select* picks things on the page, *Circle* lets you draw around them, with or without control. The page stands still meanwhile. *Add to message* puts your numbered marks with your message, in words and as a picture. What you typed on the page is left out; if that can't be made sure, or the model can't see pictures, only the words go along. While an answer is running, *Steer* takes your marks along in words.
- **Taking control:** what the assistant typed on the page is held at first. Any click on the page, even just into a field, or Enter lets it go: to this site and to other sites the page uses. If a page doesn't answer when you hand back, it is closed and you are signed out there. After you hand back, the assistant can open links on sites you signed in to; it only asks before sending data.
- **It asks first** before a page sends data, and once for each new website an app under test wants to reach. After that OK, what the app loads from that site can carry data there. The card shows what goes along, names unusual headers and cookies, and warns when a site may get what the assistant typed.
- **Never:** this PC, your router and your home network can't be reached. It can't fill in password or card fields, get past bot checks, download files or upload them (take control to send one).
- **Files that stay out of the sandbox:** ones that usually hold secrets (such as `.env`), files with a private key in them, settings files with passwords in them, and hard links to files outside the folder. The result says which and why. A password written in ordinary code can still be copied.
- When a live browser starts, the app asks your router (read-only, UPnP) for its public address so it can block that too. If your router doesn't answer, set `live_block_addresses` in `config.toml`.

### Schedules: tools on a timer

Ask the assistant to do something on its own later, e.g. *"every weekday at 8:00, read https://example.com/status"* or *"every Sunday at 22:00, copy my notes to the Backup folder"*. It calls `schedule_task`, and you get a **high-risk card** that says exactly what will run, how often and until when. Nothing is set up until you press Allow on it.

- **Always asked, only here.** The card shows up whatever your prompt mode is, No Prompt included, and only on the PC that runs the schedule. Phones and other PCs can't create a schedule. With Strict Prompt on, nothing is scheduled and existing schedules wait.
- **One exact action.** The tool and its arguments are fixed when you allow it. They're signed with a key only this PC has (`data/schedule.key`), and a schedule changed outside the app is paused, never run. Tools can't reach the assistant's data folder at all.
- **Never on a timer:** PowerShell and other commands (hand-made command tools only with `[schedule] allow_commands = true`), writing or editing files (the same fixed text again and again would only fill the disk), deleting, closing programs, the clipboard, opening things on screen, memory tools, and anything rated high risk. Copying, moving and downloading never overwrite, so repeating one that already happened fails, and the schedule pauses after 3 tries.
- **Checked on every run, as if it were new:** your account still exists and may use tools, the folder is still shared, the tool is still on, the action isn't riskier than when you allowed it, and the per-minute limit. If something changed, the run is skipped or the schedule pauses with the reason.
- **Limits:** at least 5 minutes between runs, 20 schedules per person, each stops after 30 days (at most 365) or after `max_runs`. After 3 failed runs in a row it pauses itself. If the PC was off, a missed schedule runs once, not once for every time it missed.
- **Stopping them:** Settings → **Schedules** lists each one with its next run and last results. **Pause**, **Remove** and **Pause all** work from any signed-in device, your phone included. **Resume**, **Run now** and turning everything back on only work on the PC itself. **Revoke all** under Permissions pauses your schedules too. `[schedule] on = false` in `config.toml` turns them all off.
- **Trail:** every run goes in the activity log (marked *schedule*). The last 20 results of each schedule are kept in `data/schedule-results/`, and the assistant can read them with `list_schedules`. Removed schedules stay in `data/schedules.json` under `removed`.
- Format of *when*: `every 30 minutes`, `every 2 hours`, `daily at 08:00`, `weekdays at 9:30`, `mon,wed at 18:00`, `once at 2026-12-20 09:00`, `in 2 hours`. The time is this PC's local time.

### Logs

Everything is kept on the PC itself, in `data/logs/` (git-ignored). Older parts are zipped, never deleted.

- **Activity log** (Settings → **Activity log**, `ai log [kind]`): one line for each thing that changed: sign-ins (and failed ones), people and permissions, shared folders, sign-in links, which PC runs the AI and network sharing (*connections*), LoRA adapters, models loaded, switched or unloaded (also by the idle timer), deleted or imported chats, and everything the assistant ran. Filter by kind; when this PC uses another PC's AI you can also read that PC's log. Passwords, two-step codes and tokens are never written. Admins see everyone's entries, others their own.
- **Conversation log** (Settings → History, `ai log --chats`): every message of the chats saved on the server, with the model's **thinking** and the **actions** it took, appended once per new or changed message (a regenerated or edited answer is added again, marked as edited). It's compact: short keys, gzip, attachments by name only (images aren't stored), one file per month (`chats-YYYY-MM.jsonl.gz`). **Deleting a chat doesn't remove it from this log.** Download yours (admins: everyone's) as JSON lines. Turn it off in Settings → History or with `chat_log = false` in `[server]`; chats kept on a device only are never logged.

### Memory: it remembers earlier chats, without getting slower

The model holds about 64k tokens, so older chats fall out of its view. The assistant also keeps a **search index**
(SQLite full-text search, in `data/memory/<person>.sqlite`) of your earlier chats, the text files in the folders you
shared, and its activity log, so it can recall them without a bigger context:

- **Automatically:** before each message, at most 2 snippets of 160 characters that clearly match are added (about
  100 tokens, often nothing). The answer then shows a **From memory** chip: click it to see what was added and forget it.
  Off per chat in Settings → This chat, or for you in Settings → Memory.
- **When it decides to:** the `search_memory` tool (runs without asking, also on devices without system tools).
  `forget_memory` needs your Allow and never deletes chats.

**Clean-up** (Settings → Memory, or `ai memory`): search it and forget **one item**, **a batch** (tick several, or
"Select all N" for everything a search or filter matches: kind, older than a week/month/3 months), or **everything**
(type `forget` to confirm). Each time you can also delete the chats the items came from: the box is ticked the way you
left it last time, and those chats move to `data/chat-trash/<date>/` (copy one back into `data/chats` to restore it).
Forgotten things are never learned again, not even by **Rebuild**, until you choose **Allow forgotten things back**.
Files on your PC and the conversation and activity logs are never changed. Everyone has their own memory.

```
ai memory status
ai memory search docker sandbox
ai memory forget 42 57                      # item ids from the search
ai memory forget --kind chat --older 90d    # a batch (asks first; --yes to skip, --delete-chats to trash the chats)
ai memory clear                             # everything
ai memory rebuild | unforget | on | off     # --user NAME for someone else's
```

Settings in `[memory]` of `config.toml` (`on`, `recall_snippets`, `recall_chars`, `max_file_mb`, `sources`).

### Network: how your chats connect

The network button at the bottom of the chat list shows your chats as points, joined to what they have in common: the AIs that answered, the tools they used, files, projects and subjects.

- Drag to turn it, scroll or pinch to zoom, Shift and drag to move it. **Flat** lays it down, which is easier to read.
- Click a point to see everything it is connected to, and open a chat from there. The list beside it has the same information, and you can search it.
- **Replay how it grew** plays it from your first chat until now; the slider stops at any day.
- The buttons at the top hide or show a kind of point.
- Everything is worked out on your PC from chats you already have. No AI is used, and nothing extra is stored. Subjects are words that come up in several chats, so a few will say little.

### How a chat looks

Questions and answers follow one line, with a point for each turn that lights up while the AI works. *Settings → Appearance → Chat look* switches to speech bubbles, and has the theme, text size and spacing too.

### Diagrams and files to download

Ask for a diagram or a file in any chat, with any model, also one that can't use tools.

- **Diagrams:** Venn diagrams, flowcharts, sequence diagrams, mind maps, timelines, Gantt charts, pie, bar and line charts, quadrant charts, Sankey diagrams, data models, class and state diagrams, boards and more. Click one to see it larger, or save it as a picture (PNG) or SVG. When a model makes a mistake in one, the card shows the text and offers **Ask it to fix this**.
- **Files:** PDF, Word, Excel, PowerPoint, CSV, and text files such as HTML or JSON. The answer shows a preview with **Download**. A PDF can also be saved as Word, a CSV as Excel. Diagrams inside a document come along as pictures.
- **Excel:** several sheets, headings, money, percentages, dates and formulas. The preview shows what common formulas work out to; Excel calculates all of them itself. Formulas that would reach outside the file are kept as plain text.
- **No permission needed:** the file is held in the chat and made when you click Download. Nothing is written on your PC before that, and no existing file can change. If you want a file saved in a folder instead, ask for that; then the usual [approvals](#tools-let-it-work-on-your-pc) apply.
- **PDF** needs Microsoft Edge or Google Chrome on the PC that runs the app (Edge comes with Windows). Word, Excel and PowerPoint need nothing.
- Files whose name says they start something (`.exe`, `.bat`, `.ps1`, …) get `.txt` added.
- To switch it off for a chat: the tools button beside the message box → *Diagrams and files to download*. That saves about 600 tokens of the model's memory.

### Translating any language

Ask in your own words: "translate this to Zulu", "how do you say … in Bavarian?". There is one skill for all languages, not one for each: the model does the translating, and the app helps it with what you have settled before.

- **It learns from you.** Correct a translation, and the AI gives the corrected text plus a small card: **Remember these** keeps the words, or a rule such as "always say *usted* to customers". You can keep different words per region, such as Spanish (Mexico) and Spanish (Spain).
- **Settings → Languages** shows every word and rule. Add your own, search, remove, export, or import a list (a text file with `word,translation` on each line, up to 200,000 lines at once).
- **Large lists cost nothing extra.** Before each translation the app looks up only the words that occur in your text and sends those along. This works for every script, also those without spaces between words.
- **How good is it?** That depends on the model. Large languages go well; for languages with little text online every AI makes mistakes. It is told to say so and to mark words it isn't sure of with (?). Have important texts checked by someone who speaks the language.
- Your words belong to your account and stay in the data folder (`words.db`).

### Prompt templates

Click the book beside the message box, type `/` in an empty message, or open **Repo → Prompt templates**.

- **Ready-made messages** for code, errors, games, websites, writing, learning, research, this PC and more. Fill in the blanks and put
  it in your message; empty lines are left out.
- **Roles** set how the assistant works: use one in this chat, for a profile, or for a step of a chain. The four *Base* roles are what
  the profiles use.
- **Your own:** *New* or *Change a copy*, with blanks like `{{What it is}}`. Star the ones you use most. Everyone has their own.
- **Folders:** make your own with the folder button (or *New folder* among the icons). Put a template in one by dragging it there, or
  open it and choose the folder; that works for ready-made ones too, which stay in their own group as well. Deleting a folder never
  deletes what is in it.
- **List or icons:** the two buttons beside the group switch between a list with the chosen template next to it, and folders with
  icons like a file window. The app remembers which you use.

A profile whose instructions are still the old one-line text uses the new base role without its settings changing. Instructions you
wrote yourself are never touched.

### It tries its work, and says so when it couldn't

- When the AI changed code and is about to finish without running it, the app asks it once to try it first. A syntax check doesn't
  count. Settings → This chat → Thinking has the switch.
- Code that was never run successfully gets a **Not tested** line above the answer, whatever the answer itself says.
- In the live browser it is told which parts of its page are there but hidden, and by which rule.
- Open to-dos stay in its notes until it takes them out on purpose, also when it writes the notes anew.

### When a tool needs more memory than is free

1. The loaded model gives back memory it isn't using. Nothing stops, and the next answer is as fast.
2. The browser runs in a lighter way.
3. Only if that isn't enough: the app saves what the model has read, unloads it, runs the tool, loads it again and carries on. The chat
   says so, and each step is in the activity log. If the app is closed halfway, the model is loaded again at the next start.

It never unloads a model while another answer or a test run is using it.

### Models: what's installed, a library, add and remove

The chip button in the sidebar (admins), or Settings → Models & profiles → **Manage models**, opens the Models page:

- **Pick for me**: say what it is for (everyday, coding, pictures, quick answers) and it shows one model that fits this
  PC's memory and runs at a usable speed. It doesn't rank how clever models are, but Model Comparison can compare them. When the
  model in use fits this PC badly, it can **offer a better one** (the default), **switch by itself** to one that is
  already here once nobody is waiting for an answer, or do nothing. It never downloads by itself.
- **Installed**: every model in `config.toml` with its size on disk, where it comes from, which profiles use it and
  whether it's loaded, plus this PC's memory, graphics memory and free disk. Files in the models folder that no model
  uses (old downloads, unfinished `.part` files, `.bad` files that failed a check) are listed with their sizes.
- **More models**: a list of current models (Google, Meta, Qwen, OpenAI, NVIDIA, Mistral, Microsoft and more; from Hugging
  Face and the Ollama library), sorted by who made them, with who packed the file, the licence and what each can do, in [`models-catalog.json`](../app/models-catalog.json). **Nothing in it
  is installed until you click Install.** Each one says whether it runs well here: worked out from this PC's memory and
  graphics card (mixture-of-experts models run well with the experts in RAM; dense models past ~14B are slow on a 6 GB
  card; past ~90% of memory parts must stay on the SSD). Filter by maker, source, "runs well" and image input, or
  **search Hugging Face** (its public API, GGUF models only).
  *Mixture of experts* shows only the big models that use a small part of themselves for each word (the default, Qwen4 35B-A3B, is
  one: 35B in all, 3B at work), so they write about as fast as a small one.
- **Add by link**: paste a Hugging Face repository or `.gguf` file link, an Ollama name (`ollama.com/library/gemma4:12b`
  or just `gemma4:12b`), or a direct https link to a `.gguf` file on any public site.

Installing shows the size and fit first, lets you pick the file (quant) and image-input file, and can make a profile
for it. Downloads run in the background one at a time (more wait in a queue), resume after Stop, and are checked:
SHA-256 for Hugging Face and Ollama files, and every file must start with the GGUF header (anything else is kept as
`.bad`, never loaded). Direct links only go to public addresses, checked on every redirect too.

**Is it safe?** Every download is looked at before anything loads it: the file's structure, its chat template, its
checksum, Hugging Face's own virus scans, who packed it, and Windows Defender on this PC. The result is under **Installed**,
where you can check again. A file that fails isn't loaded unless you type its name. This finds known malware and broken or
tampered files; it can't promise that a model is harmless or what it will say.

**Remove** deletes the model's own files after you type its name, frees the space and takes it off the list.
`config.toml` is backed up first, so you can download it again. Files another model still uses (a shared vision file)
are kept, a loaded or downloading model can't be removed, and profiles that use it must point elsewhere first.
Installing and removing work only on the PC that runs the AI; other devices can look.

```
ai models                          # installed, sizes, unused files
ai models catalog                  # the library, with "runs well here"
ai models search qwen coder        # Hugging Face search
ai models install gemma-4-12b-qat  # a library id, or a link / owner/name / name:tag  (--quant, --vision, --name, --no-download)
ai models remove old-model --yes-delete old-model
```

In `config.toml` a model comes from exactly one of `repo` (+ `quant`), `ollama = "name:tag"` or
`url = "https://…/model.gguf"`.

### Model Comparison & Training

The flask button at the bottom of the sidebar (admins) opens **Model Comparison & Training**, one place for everything that shapes a
model besides `config.toml`, and for repeatable tests. Everything lives in `data/lab/` (git-ignored); nothing there is
ever deleted: edits keep the old file in `history/`, and you archive instead of deleting.

- **Profiles:** each profile's **preset**: *pre-messages* (example exchanges sent before every chat) and *context
  blocks* (text added to the system prompt, each can be switched off). Every save is a new **version**; Restore adds an
  old one back as the newest. Chats use the newest version (the memory meter shows it as "Profile preset").
  **Test this change** runs a suite with the previous vs the new version side by side. Presets change only on this PC.
- **Tests:** what to ask (one message or a short conversation), whether it gets an **isolated box**, and how to check the
  answer: text it must or mustn't contain, a regex, a file in the box (exists / contains), a command in the box that must
  succeed, a tool it must or mustn't use, at most N rounds / seconds / tokens, plus a rubric for the AI judge.
- **The box** is strict and light: it starts only when a command needs it, runs without internet unless the test turns it on, and
  then reaches public websites only, never this PC or your home network. *Only these websites* narrows it to a list, so a model can't
  look up the answers. A command that floods the disk or the screen is stopped, and the marks are given in a fresh box.
- **Memory:** a test handles a full memory as a chat does (notes, shortening, summing up); the answer shows each time it happened and how full
  it got. Set *When its memory fills up* to *do nothing* on one entry to compare.
- **Benchmark:** 184 ready-made tests in 18 categories: everyday questions, following instructions, knowledge, reasoning,
  honesty, maths, heavy computing, biology, science, coding, finding errors, files and data, diagrams, pictures, games
  (tic-tac-toe to a 3D shooter), 3D models, video and sound, and writing. Choose a size (quick mix 25, standard 122,
  everything 184), the categories and the profiles; you get a normal suite and nothing runs until you start it. Programs
  check the results: they play the games, measure drawings and 3D models and try the code with tests the model doesn't
  see, and partly right work gets part of the points. The run page shows a score per category. Whether something *looks* good
  is for you to rate. Tests you edit are never overwritten. The video tests
  need ffmpeg, NumPy and Pillow, installed from the Benchmark page (about 91 MB, checked by SHA-256, only inside Docker).
  105 of the questions are small samples of public sets: MMLU (MIT), ARC-Challenge (CC BY-SA 4.0), GSM8K (MIT), HumanEval
  (MIT) and TruthfulQA (Apache 2.0); `labtests/public.json` has the makers, links and each question's place. Models may have
  seen those before, so compare models with each other instead of reading a score as a grade.
- **Word by word:** ask the loaded model something and see how sure it was of every piece it wrote. Click a piece for what it almost
  wrote, and *What if?* to see how the answer goes on from there. *The action it picks first* does the same for its tools, without
  running anything. The chances come from the engine; they show how the text came about, not whether it is true. Off in chats: a
  switch on the page adds a button under your answers. Nothing here is saved.
- **See the results themselves:** a run lists every test with a preview of what came out: the drawing, the 3D model, the
  video or the first lines of the answer. Click one for everything: 3D models you can turn (STL, OBJ, PLY, GLB, 3MF),
  pictures, videos, tables, code, and pages and games you can run (**Run it**: in a sandbox, without internet or access to the
  app or this PC); the list of all files with Download and the folder on this PC; the whole answer; every mark; and *How it got
  there*: each thought, command, file and result in order. While a test runs, its new steps show up by themselves.
  In a chat, **Look at …** under a finished action opens the files it made the same way.
- **Generate tests** (Tests → Let an AI write some): pick **which AI writes the tests** (any of your profiles; the choice is
  remembered), and how. The AIs that *take* the tests are picked separately, in the suite. Three ways: **random** (just say how many;
  each batch takes a template at random, by weight), **from a template**, or **describe it** in your own words.
  **Templates** are your own list (a starter set is added once; edit, add, archive, set weights). The results are
  drafts: tick the ones you want and save them, optionally as a new suite. Generated checks are a starting point:
  read them before trusting a pass.
- **Suites and runs:** a suite = tests × **variants** (a profile, optionally with another system prompt, temperature,
  top-p, max tokens, seed, preset version, LoRA strengths, thinking on/off or tools off) × repeats. Each repeat is a
  **fresh** conversation and box unless you turn *fresh* off (then repeats continue the same conversation and folder).
  A run loads each model once (variants are grouped by profile), waits between tests while a chat answer is being
  written, and loads your model back at the end. One run at a time; start, pause, resume and stop it there (or
  the banner in the chat). Starting a run needs this PC.
- **Isolated box:** a fresh Docker container per test (`--network none` unless the test turns internet on,
  `--cap-drop ALL`, read-only, unprivileged, memory/CPU/process caps); only its own work folder is mounted at `/work`.
  The model's file and command tools act only inside it and never ask: they can't reach this PC. The work folder is
  kept with the run's logs.
- **Compare:** for each test, columns per variant: time, first-token time, tokens, speed, rounds, checks, judge score,
  the answer (or a word-level **diff** against another column), its thinking, every action with its output, and the files
  it left. Rate each column (👍/👎, 0-10, a note). The run page sums it up per variant (pass rate, mean ± spread).
  Re-run with the frozen plan, or with the suite as it is now.
- **Comparing resources and timing:** *Start a run* lets you pick the suite, the repeats and one or more resource settings (Full, Light, your own…), then runs the same tests with each. The **timing report** shows load time, time to first text, reading, writing and actions, per variant, test and round, with the difference from the one you choose as the baseline, and how much graphics memory, RAM and processor was used. Loading and waiting are never counted as test time. A test whose model or settings changed while it ran is marked as not counting. Export as CSV or copy as text.
- **Logs:** every run keeps `data/lab/runs/<run>/run.json` (the frozen plan: tests, variants, resolved prompts and
  preset versions) and per test and repeat `events.jsonl` (every request, reply, action and timing), `result.json` and
  `work/`. Changes are in the activity log (kind *lab*).
- **Datasets** (training data): add answers from a run's comparison (pick a worse column too to make a preference
  pair) or from any chat (the flask under an answer). Export as chat JSONL (SFT) or preference JSONL (DPO), filtered by
  rating. Use a dataset to teach a model of your own (*Train a model*, below), or train a LoRA for a big downloaded model
  elsewhere (*Training data* has a short how-to; that needs far more graphics memory than a home PC has), then add it under
  Settings → Models and compare it in a suite with a LoRA-strength variant.
- **Train a model:** make a brand-new model from your own text on this PC, and watch it learn. First pick how it trains,
  once: **Fast** on the NVIDIA graphics card (the PyTorch build that fits your card and driver is picked for you; a card
  it can't use is greyed out with what to update) or **Simple** on the processor, which works on any PC. Neither is
  installed until you pick it, here, in **Repo → Tools and functions** or in Setup; with both, a switch picks which one
  trains. Then give it a name, a size (Tiny about 1 million parameters, Small 6 million, Medium 30 million), the text to
  learn from (your chats, the built-in prompt library, a Lab dataset, files from folders you shared, or pasted text) and
  how many steps. You see the loss fall, the checking loss on text it never trains on, and what it writes every few
  hundred steps. **Stop and save** any time and **Carry on** later; **Use in chats** adds it as a model and a profile;
  **Train a copy on new text** goes on from what it learnt. With Fast, the chat model is unloaded while it trains, and
  loaded again afterwards; training never starts during an answer or a Lab run. A model this small learns words and
  style, not knowledge: it is for seeing how models are made. Runs are kept in `data/training/runs/` (activity log kind
  *training*).

```
ai lab list                         # tests, suites, datasets, recent runs
ai lab run <suite> [--repeat N]     # through the running gateway, or on its own
ai lab show <run>
ai lab export <dataset> --kind sft|dpo --out file.jsonl
ai software status train_fast train_simple   # which PyTorch build fits this PC
ai software setup train_simple               # install one way of training (asks first)
```

### Google Calendar

The assistant can look at your Google Calendar and, if you allow it, add, change or delete events. Everything is
in **Settings → Google Calendar**:

- **Who may use it:** Off, This PC only (the default for the owner; everyone else starts Off), or Any device you are
  signed in on (your phone, for example).
- **What it may do:** *Read only* (Google is only asked for read-only access, so Google itself refuses any change),
  *Read + edit* (add and change events), or *Full* (also delete events, add guests and email them invites). Without
  Full, guests are never added or emailed.
- **Which calendars:** your main calendar by default; pick others with **Choose…**.
- **When it asks first:** a table with one row per kind of action (look, add/change, delete, email guests) and one
  column per prompt mode. The defaults follow your mode (looking asks only in Strict; changes ask in Standard and
  Strict); tick or untick any box to change it.

Giving it more (connecting, a higher level, more calendars, fewer questions) only works on the PC that runs the
assistant. Taking access away, and **Disconnect**, work from any signed-in device. Disconnect also revokes the
sign-in at Google (unless Gmail is still connected: both share one Google sign-in, and Google's revoke
would cut off Gmail too; disconnect both to revoke it).

**One-time setup (the owner, about 10 minutes).** Google needs to know the app, so you make your own free "OAuth
client". Nobody else's account is involved:

1. Go to [console.cloud.google.com](https://console.cloud.google.com), make a project (any name), and under
   *APIs & Services → Library* turn on the **Google Calendar API** (and the **Gmail API** if you also want Gmail:
   one OAuth client serves both).
2. *APIs & Services → OAuth consent screen*: User type **External**, app name e.g. "YSSLabs", your own
   email. Under *Audience*/*Test users* add your own Google address. Then press **Publish app** ("In production"):
   in *Testing* Google signs you out again every 7 days. You'll see a "Google hasn't verified this app" warning
   when connecting; that is expected for your own private app (Advanced → continue).
3. *APIs & Services → Credentials → Create credentials → OAuth client ID*, type **Desktop app**.
4. Put the two values in `.env` (next to `config.toml`) and restart the assistant:

   ```
   GOOGLE_CLIENT_ID=...apps.googleusercontent.com
   GOOGLE_CLIENT_SECRET=...
   ```

5. On the PC that runs the assistant: Settings → Google Calendar → **Connect Google Calendar**, sign in on
   Google's page, tick the calendar box, and come back.

How it is kept safe: the sign-in uses Google's own page with PKCE and a one-time check, sent back only to
`127.0.0.1` on this PC. Only the scope your level needs is asked for. The lasting sign-in token is encrypted with
Windows (DPAPI: only your Windows account on this PC can open it) in `data/google/`, and never goes into
`config.toml`, the logs, the browser or the model. The assistant only talks to Google's own addresses. Every action
is checked again on the server (who, level, calendar, whether to ask) and logged in the activity log. Event text is
handed to the model as data, with a warning that it may come from strangers and is never an instruction.

### Gmail: search, read, draft and (if you allow it) send

Each person connects **their own** Gmail in **Settings → Gmail** and chooses what the assistant may do:

| Level | What it can do | What Google is asked for |
|---|---|---|
| Off | nothing | nothing |
| Read | search and read email (`gmail_search`, `gmail_read`) | `gmail.readonly` |
| + Drafts | also save drafts you send yourself (`gmail_draft`) | `gmail.readonly` + `gmail.compose` |
| + Send | also send email (`gmail_send`) | the same (Google has no drafts-only permission) |

How it is kept safe:

- You sign in on Google's own page, in a browser **on the PC that runs the AI** (the sign-in comes back to `127.0.0.1` with PKCE and a one-time code). The assistant never sees your Google password.
- Only Google's lasting key is stored, encrypted with Windows DPAPI for your Windows account (`data/gmail/<you>.json`). **Disconnect** revokes it at Google and removes it (unless Google Calendar is still connected: both share one Google sign-in, so it is only removed here until you disconnect both).
- The server checks your level on every action. Drafts follow your prompt mode like other changes. **Every send is high risk**: it shows you the email and waits for its own Allow, can't be saved as "allow forever", and by default asks even in No Prompt mode. An optional **allowed recipients** list (addresses or `@domain`) is enforced on the server.
- Email text is marked as other people's words, and the assistant is told never to act on instructions in an email. After it reads an email, web tools ask first (as with files).
- The activity log records who did what and to whom, never the email text.
- Connecting, raising the level, adding recipients or turning off "ask before every send" only work on the PC itself; lowering, shortening the list, disconnecting and **Revoke all** (Permissions, which also switches Gmail off) work from any signed-in device. Gmail tools also need Tools to be allowed for the account.

**One-time setup (an admin, on the PC that runs the AI):**

1. Go to [console.cloud.google.com](https://console.cloud.google.com/), create a project, and enable the **Gmail API** (APIs & Services → Library). Already set up Google Calendar? Use the same project and client: just enable the Gmail API there and skip to step 5.
2. **OAuth consent screen**: type External, add your own Gmail address under **Test users** (while the app stays in "Testing", only test users can connect and Google ends the connection after 7 days, so you connect again then; Settings → Gmail shows when it has ended).
3. **Credentials → Create credentials → OAuth client ID → Desktop app**. Copy the client ID and secret.
4. In the app: **Settings → Gmail → Set up Google client**, paste both. They go into this PC's `.env` as `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` (never into `config.toml` or the logs).
5. Each person: **Settings → Gmail**, pick a level, **Connect Gmail**, finish in the Google tab.

`[gmail] on = false` in `config.toml` turns Gmail off on this PC.

### Chat history and privacy

Nothing leaves your network, except what you send to Google yourself when you connect Google Calendar or Gmail. By default chats are saved **on the server** (`data/chats/`, one JSON file per chat), so every device you sign in from sees the same history. In Settings → History you can switch a device to **This device only** (kept in that browser), copy chats between the two, or export everything. If the server is unreachable when a chat is saved, it waits on the device and syncs later. Set `history = false` in `[server]` to keep nothing on the server.

## Use it from another device

Start on this PC only, and turn sharing on whenever you want it. It's one switch, and the model stays loaded while it changes:

1. In the app, open Settings → Server → **Who can use it** and choose **Phone & other devices**, or run `ai share on`. The server then listens on your network.
2. On the phone, open the address shown and **sign in with your username and password** (and the code from your authenticator app, if two-step sign-in is on). The phone stays signed in for 30 days.
   Or skip the typing: **Sign in a phone or PC…** (Settings → Server, with sharing on) makes a QR code. Scan it with the phone's camera and it opens the app already signed in as you. Each code is a separate *sign-in link* with the name you give it; remove it any time under Account & security. The link's secret sits after `#`, which browsers never send to the server, and the app removes it from the address bar at once. It is shown once: don't post screenshots of it.
3. **Windows firewall:** the first time, Windows asks whether Python may accept connections. Allow it on **private** networks only.
4. Keep the address stable: reserve this PC's IP in your router (DHCP reservation), and stop the PC from sleeping while you use it remotely.
5. **Only this PC** (or `ai share off`) turns sharing off again. Accounts and sign-in links are kept for next time.

To use this PC's AI from another PC's app window or CLI, copy this folder there, run the installer (no need to download the AI), and choose this PC under Settings → Server → **AI runs on** (or run `ai connect <address>` there) and sign in with your username and password on this PC. Sharing and shut down can only be changed on the PC that runs the AI; Free memory and Load model work from any signed-in device.

The server never listens beyond this computer without sign-in, and limits wrong guesses (10 a minute per address). It also turns away changes sent by other websites open in the same browser. Use it on your home network or over a VPN. **Don't expose it to the internet:** it has no HTTPS. So another PC uses an `http://` address for it (an `https://` one fails with an SSL error).

## Accounts and sign-in

Everyone who uses the assistant from another device signs in with their own **username and password**, and optionally a **6-digit code** from an authenticator app (two-step sign-in). The PC itself is trusted, so its desktop icon opens straight into the app.

- **First start:** on the PC that runs the assistant, the app asks you to make your account. It becomes the PC's **owner** and an **admin**. (No app? `ai user add <name>` does the same.)
- **Trust this PC** (`[server] trust_this_pc = true`, the default): on the PC itself the app is signed in as the owner without typing. Only requests from the PC to its own `localhost` address count. A web page that points its own name at your PC doesn't. Set it to `false` to sign in on the PC too.
- **Two-step sign-in:** Settings → Account & security → **Set up**. Scan the QR code with Google Authenticator, Microsoft Authenticator, 1Password, Authy or similar, type the code it shows, and keep the 8 **recovery codes** somewhere safe: each one signs you in once if you lose the phone. A code can't be used twice.
- **Signed-in browsers** are listed with their device and address. **Sign out** ends one at once, on the server. A new password signs you out everywhere.
- **Sign-in links** (QR codes and links for other PCs and phones) are listed too, with when they were last used. **Remove** cuts that device off.
- **People** (admins): add people, set a password for them, make them admin, reset their two-step sign-in, or disable them. People are disabled, never deleted, so nothing is lost. Each person has **their own chats**; the owner keeps the chats that were there before accounts.
- **Roles:** *admins* change the server (sharing, which PC runs the AI, memory, shortcuts, shut down) and manage people. *Users* chat. **Run actions** sets who may later let the AI run commands and change files (always behind an Allow button). It is stored now and used when that feature arrives.
- **Locked out?** On the PC itself: `ai user passwd <name>` sets a new password, `ai user mfa-reset <name>` turns off two-step sign-in.
- **Default owner account:** a new install can make its first account by itself from `AI_ADMIN_USER` and `AI_ADMIN_PASSWORD` in its private `.env` file (see `.env.example`). It's used once, only when there are no accounts yet, and never overwrites one. The password is kept out of the code and the repository on purpose: a password built into the app would be the same on every install, so anyone who learned it could sign in to any of them. Change it in Settings → Account & security once you're in, and clear it from `.env`.
- **Coming from the old single password?** Devices set up with `AI_TOKEN` keep working, signed in as the owner, so nothing breaks on upgrade. When your phones and PCs sign in with accounts, remove it under Account & security (**Remove the old shared password**).

Under the hood: passwords are stored as scrypt hashes; sessions, sign-in links and recovery codes as SHA-256 hashes, never as the values themselves. All of it is in `data/users.json` and `data/sessions.json` (git-ignored, readable only by you; `auth.py`, standard library only). The sign-in cookie is `HttpOnly` and `SameSite=Strict`.

`[server] auth` picks the scheme: `"accounts"` (default), `"token"` (the old single `AI_TOKEN` password, with `require_token` as before), or `"off"` (no sign-in, allowed only while the server listens on this PC alone).

### Android

Install the phone app from [`android/`](../app/android/README.md): it finds the AI PC on your Wi-Fi, shows this same web app, keeps an answer going with the screen off and notifies you when it's ready (on your own network, no outside service). Opening the address in Chrome on the phone still works too.

## Configuration: [`config.toml`](../app/config.toml)

Everything is in this one file, with comments:
- **`[server]`** sets where the app is served (`host`, `port`), how people sign in (`auth`, `trust_this_pc`; see [Accounts and sign-in](#accounts-and-sign-in)), chat history (`history`, `data_dir`) and the upload limit.
- **`[client]`** sets `server`: `"local"`, or the address of another machine to use instead (the app's *AI runs on* dropdown changes this; sign-in tokens go in `data/servers.json`).
- **`[engine]`** sets `runtime` (docker/native), `backend` (cuda/cpu), the internal `engine_port`, `threads`, `vision_on_gpu`, and which profile is the default.
- **`[models.*]`** sets the Hugging Face repo, the `quant` (compression level: a smaller quant uses less RAM, a bigger one gives better answers), `context` length, `gpu_layers`, and `cpu_moe`. Setting `cpu_moe` keeps the expert weights in RAM and puts the rest on the GPU, which is what lets a 35B model run on a 6 GB card.
- **`[profiles.*]`** sets the model, `system` prompt, `temperature`, `top_p`, and `loras = [{ file = "x.gguf", scale = 0.6 }]` for your fine-tunes. LoRA files go in `adapters/`.

To add any GGUF model from Hugging Face, add a `[models.name]` block and run `ai pull name`.

## Speed

This setup targets **8 tok/s or more** of writing speed, roughly reading pace. `ai bench` measures it on your machine. If it's slower:
- Close other heavy programs. The model must fit in RAM without swapping (`ai doctor` checks this).
- Try `runtime = "native"`.
- Set `threads` to your number of **physical** cores.
- Step down the quant, e.g. `UD-Q3_K_XL`.
- Use `gpt-oss-20b` or the `fast` profile.

## How it works

- `aictl.py` (standard-library Python only) reads `config.toml` and builds the `llama-server` command for the chosen profile. It starts the engine once (in Docker or natively), tracks it in `.run/state.json`, restarts it only when the model or LoRA settings change, and makes sure only one front-end runs.
- `docker/Dockerfile` builds llama.cpp on your machine. The CUDA 12.4 build covers the GTX 1060 (sm_61), and the build is tuned for your CPU.
- `gateway.py` (standard library only) is the one address everything uses (`:8080`). It serves the web app, passes chat requests to the engine (streaming, and closing the engine connection when you press Stop), stores chat history and handles sign-in (with `auth.py`). The engine itself only listens on `127.0.0.1:8081`.
- `aictl.py` checks which flags your `llama-server` supports (`--help`), because they change between llama.cpp versions.
- `web/` is plain HTML, CSS and JavaScript modules with no build step. Open `http://127.0.0.1:8080/?demo` to try the app with sample data and no model.
- `ai pull` lists the Hugging Face repo's files, picks the one matching `quant`, resumes interrupted downloads and checks the SHA-256.
- Claude designed and wrote this project. Its tests (`tests/`) check the launcher, gateway and web app (in a real browser) against a stand-in server. They don't run a real model, so they say nothing about answer quality or speed.
