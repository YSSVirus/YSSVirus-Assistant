# YSSVirus Assistant

**An AI assistant for Windows that runs on your own PC, does real work on it, and tests that work before it says "done".**

No cloud, no account, no subscription. It was built on, and for, an ordinary gaming PC (GTX 1060 with 6 GB, 46 GB RAM), not a server.

![A chat](docs/images/chat.jpg)

## Download

1. Get **[YSSVirus-Assistant-Setup-v83.exe](download/YSSVirus-Assistant-Setup-v83.exe)** (16 MB, Windows 10/11, no administrator rights needed for the app itself).
2. Run it. Windows warns once because the file isn't code-signed: *More info → Run anyway*. The checksum is in [`download/SHA256SUMS.txt`](download/SHA256SUMS.txt).
3. Open the app, make your account, and let it pick a model that fits your PC.

The model is a separate download (a few GB for a small one, about 36 GB for the default). After that it works offline. There is also an [Android app](download/YSSVirus-Assistant-0.2.5.apk) that uses your PC's AI over your own Wi-Fi.

## What makes it different

- **It tries its own work.** When it changes code, it runs it. For a page or a game it opens a real browser in a sealed-off container, clicks through it and looks at the screen. If it couldn't test something, a line above the answer says so.
- **It's careful with your PC.** It only sees folders you share, asks before it changes anything, backs up files it edits, and keeps a log you can read. Scripts run in Docker, apart from your files.
- **It copes with small PCs.** Long chats and big files are condensed instead of cut off. If a tool needs more memory than is free, the app unloads the model, runs the tool, loads the model again and carries on where it was.
- **You can compare models on your own hardware.** The Model Lab runs the same tasks on several models or settings and shows the actual results (files, 3D models, games), not only scores.

## What's in it

| | |
|---|---|
| **Work on files** | Read, search, edit and write files of any length, with approvals |
| **Live browser** | Watch it use a page, take over, or circle something and say "fix this" |
| **Plans and chains** | Plan a big job together, or hand work from one AI to the next (plan, code, review) |
| **Library** | Models from many makers, checked for unsafe content before loading; 99 ready-made prompts and roles |
| **Extra tools** | CAD models with 3D view, looking inside programs with Ghidra, video tools, network inspection |
| **Voice** | Talk to it and have answers read aloud, all on your PC |
| **Memory and notes** | Finds things from earlier chats; keeps a map of each project |
| **Connections** | Google Calendar and Gmail, with levels you choose; OpenAI-compatible API for other programs |

![Library](docs/images/library.jpg)

## What you need

- Windows 10 or 11 (Linux works through `app/install.sh`, with less testing)
- 16 GB RAM for small models; about 32 GB or more for the default one
- An NVIDIA card helps but isn't required
- Docker Desktop for the sandbox, the live browser and most extra tools (Setup offers it)

On the PC above, the default model writes about 14 tokens (roughly 10 words) a second. It isn't as fast or as clever as the big cloud models; small jobs take minutes, big ones much longer.

## Learn more

- [Full guide](docs/GUIDE.md): every feature and setting
- [For developers](docs/DEVELOPING.md): how it's built, tested and packaged
- [Third-party licences](app/web/vendor/LICENSES.md)

## Status and credits

Experimental, made by one person for their own use first. Expect rough edges and please report them. Don't open its port to the internet: it's meant for your own network.

Designed by YSSVirus, with most of the code written by Claude (Anthropic). It stands on [llama.cpp](https://github.com/ggml-org/llama.cpp) and open-weight models. [MIT licence](LICENSE); models and extra tools have their own licences.
