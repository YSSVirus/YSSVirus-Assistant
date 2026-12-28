# Dependencies

Everything YSSLabs is built on: what it's for, which version, where it comes from, its licence and how the download is checked.

**The short version:** the program itself is Python with **no pip packages at all**, and a web page with **no npm install and no build step**. One thing is needed to chat: an engine (llama.cpp) with a model. Everything else is optional, is only downloaded after you say yes, and mostly runs inside Docker.

## Contents

- [At a glance](#at-a-glance)
- [What needs what](#what-needs-what)
- [In the Setup file](#in-the-setup-file): [Python](#python) · [Web page libraries](#web-page-libraries)
- [Needed to chat](#needed-to-chat): [llama.cpp](#llamacpp) · [A model](#a-model) · [Visual C++ runtime](#visual-c-runtime)
- [Optional tools](#optional-tools): [Docker Desktop](#docker-desktop) · [Sandbox](#sandbox-image) · [Isolated browser](#isolated-browser) · [Node.js](#nodejs) · [CAD tools](#cad-tools) · [Ghidra](#ghidra) · [Video tools](#video-tools) · [Speech to text](#speech-to-text) · [Natural voice](#natural-voice) · [Training: PyTorch](#training-pytorch) · [Windows Sandbox](#windows-sandbox)
- [Online services](#online-services-all-optional)
- [Model comparison question sets](#model-comparison-question-sets)
- [Only to build it yourself](#only-to-build-it-yourself)
- [How downloads are checked](#how-downloads-are-checked)
- [Licence notes](#licence-notes)

## At a glance

| Part | Needed? | Download | Runs | Licence |
|---|---|---|---|---|
| [Python 3.14](#python) | Yes, inside Setup | included | on your PC | PSF-2.0 |
| [Web page libraries](#web-page-libraries) | Yes, inside Setup | included | in your browser | MIT, Apache-2.0, BSD, OFL |
| [llama.cpp](#llamacpp) | Yes | a few hundred MB with CUDA | on your PC, or in Docker | MIT |
| [A model](#a-model) | Yes | about 1 to 36 GB and more | in the engine | differs per model |
| [Docker Desktop](#docker-desktop) | Optional | about 600 MB | on your PC (a virtual machine) | Docker's own terms |
| [Isolated browser](#isolated-browser) | Optional | about 2 GB | in Docker | Apache-2.0 and others |
| [Node.js](#nodejs) | Optional | about 80 MB | in Docker | MIT and others |
| [CAD tools](#cad-tools) | Optional | about 400 MB | in Docker, no internet | Apache-2.0, LGPL and others |
| [Ghidra](#ghidra) | Optional | about 710 MB | in Docker, no internet | Apache-2.0 |
| [Video tools](#video-tools) | Optional (model comparison) | about 90 MB | in Docker | BSD and others |
| [Speech to text](#speech-to-text) | Optional | about 160 MB | on your PC | MIT |
| [Natural voice](#natural-voice) | Optional | about 90 MB | on your PC | MIT, with a GPL part |
| [Training: PyTorch](#training-pytorch) | Optional | 137 MB (Simple) or about 2 to 2.6 GB (Fast) | on your PC | BSD-3-Clause, with NVIDIA's terms for Fast |

Install any of the optional ones in Setup, later under **Settings → Software library**, or with `ai software setup <name>`.

## What needs what

```mermaid
flowchart LR
  App["The app<br/>(Python, no packages)"] --> Engine["llama.cpp"] --> Model["A model (GGUF)"]
  App -. optional .-> Voice["Speech to text<br/>Natural voice"]
  App -. optional .-> Docker["Docker Desktop"]
  Docker --> Sandbox["Sandbox"]
  Docker --> Browser["Isolated browser"]
  Docker --> Ghidra["Ghidra"]
  Docker --> Node["Node.js"]
  Browser --> CAD["CAD tools"]
  Browser --> Media["Video tools"]
  App -. optional .-> Torch["PyTorch<br/>(Fast or Simple)"]
```

| To do this | You need |
|---|---|
| Chat, work on files, search the web, use memory | Engine and a model |
| Run code safely | Docker Desktop |
| Use a real browser, test pages and games | Docker Desktop, isolated browser |
| Try out Node.js apps | Docker Desktop, isolated browser, Node.js |
| Design CAD parts | Docker Desktop, isolated browser, CAD tools |
| Look inside programs | Docker Desktop, Ghidra |
| Talk to it / hear answers | Speech to text / Natural voice |
| Model comparison tests with video and 3D | Docker Desktop, isolated browser, video tools |
| Train and make models | Training: Fast or Training: Simple (either one) |

This list lives in [`app/software.py`](../app/software.py).

## In the Setup file

### Python

[Python](https://www.python.org/) 3.14.11, the official *embeddable* package from [python.org](https://www.python.org/downloads/windows/), about 13 MB. Licence: [PSF-2.0](https://docs.python.org/3/license.html).

- The app uses only Python's **standard library**. There is no `requirements.txt` because there is nothing to put in it.
- When Setup is built, the file must match python.org's SHA-256, and `python.exe` must be signed by the Python Software Foundation.
- From source you can use your own Python 3.11 or newer (the app reads its settings with `tomllib`).

### Web page libraries

Copied unchanged into [`app/web/vendor/`](../app/web/vendor/), so the page works offline and loads nothing from a CDN. Full licence texts: [LICENSES.md](../app/web/vendor/LICENSES.md).

| Library | Version | What it's for | Licence |
|---|---|---|---|
| [marked](https://github.com/markedjs/marked) | 18.2.1 | Turns the model's Markdown into HTML | MIT |
| [DOMPurify](https://github.com/cure53/DOMPurify) | 3.4.18 | Removes anything unsafe from that HTML | Apache-2.0 or MPL-2.0 |
| [highlight.js](https://github.com/highlightjs/highlight.js) | 11.12.0 | Colours code | BSD-3-Clause |
| [PDF.js](https://github.com/mozilla/pdf.js) | 6.5.438 | Reads the text of attached PDFs, in your browser | Apache-2.0 |
| [Mermaid](https://github.com/mermaid-js/mermaid) | 13.0.0 | Draws the diagrams in answers, in a closed box without network | MIT |
| [Inter](https://github.com/rsms/inter) | 5.3.0 (Fontsource) | The font | OFL-1.1 |
| [JetBrains Mono](https://github.com/JetBrains/JetBrainsMono) | 5.3.0 (Fontsource) | The font for code | OFL-1.1 |

The 3D viewer, the QR codes and everything else on the page are the project's own code.

## Needed to chat

### llama.cpp

[llama.cpp](https://github.com/ggml-org/llama.cpp) (MIT) runs the model. The app starts its `llama-server` and is the only thing that talks to it. There are two ways to have it:

| | Ready-made (what Setup's app downloads on Windows) | Built on your PC in Docker |
|---|---|---|
| Version | Build **b13132**, from [llama.cpp's releases](https://github.com/ggml-org/llama.cpp/releases/tag/b13132) | Tag **v1.1.1**, from source ([Dockerfile](../app/docker/Dockerfile)) |
| Graphics card | NVIDIA with CUDA 12.x, or CPU only | CUDA 12.4.1 image from NVIDIA, or CPU only |
| Also uses | [Visual C++ runtime](#visual-c-runtime) | `nvidia/cuda` or `ubuntu` 22.04 images, CMake, Git |
| Good for | Most people | Linux with an NVIDIA card, tuning to your CPU |

CUDA 12 rather than 13, because 13 dropped older cards such as the GTX 10 series. The NVIDIA files are checked against these fixed checksums:

| File | SHA-256 |
|---|---|
| `llama-b13132-bin-win-cuda-12.4-x64.zip` | `5f65acd7c7f9c00be902b79d7fc40d405203c2bd3447672f331f5b237d99aeb9` |
| `cudart-llama-bin-win-cuda-12.4-x64.zip` | `8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6` |

The CPU build, and a newer build if b13132 ever disappears, are checked against the SHA-256 GitHub publishes. A file without one is not used.

### A model

Models are GGUF files from [Hugging Face](https://huggingface.co/) or [Ollama's library](https://ollama.com/library). None is included, and each has **its own licence**, shown before you install it.

These are set up from the start in [`config.toml`](../app/config.toml):

| Model | Download | For | Licence |
|---|---|---|---|
| [Qwen4 35B-A3B](https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF) (4-bit) | about 36 GB | The default; about 24 GB of memory | Apache-2.0 |
| [Qwen4 35B-A3B](https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF) (6-bit) | about 51 GB | The `max` profile | Apache-2.0 |
| [Qwen3.6 35B-A3B](https://huggingface.co/unsloth/Qwen3.6-35B-A3B-GGUF) | about 22 GB | The earlier default | Apache-2.0 |
| [gpt-oss 20B](https://huggingface.co/ggml-org/gpt-oss-20b-GGUF) | about 12 GB | PCs with less memory | Apache-2.0 |
| [Qwen3.5 4B](https://huggingface.co/bartowski/Qwen_Qwen3.5-4B-GGUF) | about 2.7 GB | The `fast` profile; fits on a 6 GB card | Apache-2.0 |

The [library](../app/models-catalog.json) lists more, from Qwen, Google, Meta, OpenAI, NVIDIA, Mistral, Microsoft, IBM and others, and you can add any GGUF by its link. Every download is checked by SHA-256, and the file is looked through for unsafe content before it is loaded ([`models_safety.py`](../app/models_safety.py)).

### Visual C++ runtime

[Microsoft's Visual C++ runtime](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist) is needed by llama.cpp's Windows builds. Most PCs have it. If yours doesn't, the app says so and links to Microsoft's download; it doesn't install it for you.

## Optional tools

### Docker Desktop

[Docker Desktop](https://www.docker.com/products/docker-desktop/) keeps the assistant's tools in a virtual machine, away from your files. On Windows it uses [WSL 2](https://learn.microsoft.com/en-us/windows/wsl/).

- Setup can download the official installer, and checks that it's signed by Docker Inc.
- It isn't open source. It's free for personal use and small businesses; see [Docker's terms](https://www.docker.com/legal/docker-subscription-service-agreement/). Docker shows them itself, and Setup never accepts them for you.
- Without it you can still chat and work on files.

### Sandbox image

[`python:3.12-slim`](https://hub.docker.com/_/python), Python's official Docker image (Debian). Scripts and tests run in it, without network unless you allow it. Code: [`sandbox.py`](../app/sandbox.py). This one image is taken by its name rather than a fixed checksum, so it gets security updates. Change it with `sandbox_image` in `config.toml`.

### Isolated browser

A real Chromium for reading pages that need JavaScript and for testing what the assistant builds. Code: [`browserkit.py`](../app/browserkit.py).

- Base: Microsoft's [Playwright image](https://mcr.microsoft.com/en-us/artifact/mar/playwright/python/about), `mcr.microsoft.com/playwright/python:v1.66.0-noble`, fixed by checksum `sha256:3bf4f79ee1a7…`
- Plus 4 Python packages from PyPI (sizes for Intel/AMD PCs):

| Package | Version | What it's for | Size | Licence | SHA-256 starts with |
|---|---|---|---|---|---|
| [playwright](https://github.com/microsoft/playwright-python) | [1.66.0](https://pypi.org/project/playwright/1.66.0/) | Drives the browser: opens pages, clicks, types, takes pictures | 54.5 MB | Apache-2.0 | `1c761e39d5b6` |
| [greenlet](https://github.com/python-greenlet/greenlet) | [3.5.6](https://pypi.org/project/greenlet/3.5.6/) | Needed by Playwright | 621 KB | MIT and PSF-2.0 | `975736b002ed` |
| [pyee](https://github.com/jfhbrook/pyee) | [16.1.1](https://pypi.org/project/pyee/16.1.1/) | Needed by Playwright (events) | 18 KB | MIT | `0cc6a84ae263` |
| [typing_extensions](https://github.com/python/typing_extensions) | [4.16.0](https://pypi.org/project/typing_extensions/4.16.0/) | Type hints; needed by several packages | 46 KB | PSF-2.0 | `481caa481374` |

### Node.js

The official [Node.js image](https://hub.docker.com/_/node), version 22 LTS, fixed by checksum `sha256:c88745c2d38b…`. It runs JavaScript apps under test and checks JavaScript files for mistakes. [Node.js licence](https://github.com/nodejs/node/blob/main/LICENSE).

### CAD tools

For making and measuring exact 3D parts. 17 Python packages on top of the [isolated browser](#isolated-browser)'s image; they run without internet. Code: [`cad.py`](../app/cad.py) (outside the box) and [`cadbox.py`](../app/cadbox.py) (inside).

| Package | Version | What it's for | Size | Licence | SHA-256 starts with |
|---|---|---|---|---|---|
| [cadquery](https://github.com/CadQuery/cadquery) | [2.8.0](https://pypi.org/project/cadquery/2.8.0/) | The CAD language the assistant writes parts in | 202 KB | Apache-2.0 | `0acaddf36415` |
| [cadquery-ocp](https://github.com/CadQuery/OCP) | [7.9.3.1](https://pypi.org/project/cadquery-ocp/7.9.3.1/) | Python access to the [Open CASCADE](https://dev.opencascade.org/) geometry engine (LGPL-2.1 with an exception) | 67.8 MB | see project | `8f8810f39a15` |
| [cadquery-ocp-proxy](https://pypi.org/project/cadquery-ocp-proxy/) | [7.9.3.1](https://pypi.org/project/cadquery-ocp-proxy/7.9.3.1/) | Small helper package of the one above | 3 KB | see project | `8259b5366878` |
| [vtk](https://vtk.org) | [9.5.2](https://pypi.org/project/vtk/9.5.2/) | 3D data and meshes; this OpenCascade build needs it | 112.3 MB | BSD | `454711c51038` |
| [casadi](https://github.com/casadi/casadi) | [3.8.2](https://pypi.org/project/casadi/3.8.2/) | Solves the constraints of assemblies | 92.4 MB | LGPL-3.0-or-later | `e7565f06da49` |
| [scipy](https://github.com/scipy/scipy) | [1.18.1](https://pypi.org/project/scipy/1.18.1/) | Maths | 35.3 MB | BSD | `f55fa87b6c61` |
| [numba](https://github.com/numba/numba) | [0.68.1](https://pypi.org/project/numba/0.68.1/) | Makes number work fast | 3.9 MB | BSD | `8b33fee23919` |
| [llvmlite](https://github.com/numba/llvmlite) | [0.50.0](https://pypi.org/project/llvmlite/0.50.0/) | Needed by Numba | 59.7 MB | BSD-2-Clause, Apache-2.0 with LLVM exception | `d501e5103076` |
| [numpy](https://github.com/numpy/numpy) | [2.5.5](https://pypi.org/project/numpy/2.5.5/) | Arrays and maths | 15.7 MB | BSD-3-Clause and others | `704d819265e5` |
| [ezdxf](https://github.com/mozman/ezdxf) | [1.4.5](https://pypi.org/project/ezdxf/1.4.5/) | Reads and writes DXF drawings | 6.2 MB | MIT | `0b2b1bd330a4` |
| [fonttools](https://github.com/fonttools/fonttools) | [4.69.1](https://pypi.org/project/fonttools/4.69.1/) | Fonts; needed by ezdxf | 1.3 MB | MIT | `20e9dfac7169` |
| [nlopt](https://github.com/DanielBok/nlopt-python) | [2.11.0](https://pypi.org/project/nlopt/2.11.0/) | Optimisation for sketches | 403 KB | MIT (the package; see [NLopt](https://github.com/stevengj/nlopt) for the library) | `b7ea0d34cb00` |
| [multimethod](https://github.com/coady/multimethod) | [1.12](https://pypi.org/project/multimethod/1.12/) | Needed by CadQuery | 11 KB | Apache-2.0 | `fd0c473c4355` |
| [runtype](https://github.com/erezsh/runtype) | [0.5.3](https://pypi.org/project/runtype/0.5.3/) | Needed by CadQuery | 32 KB | MIT | `ea8cc6828217` |
| [pyparsing](https://github.com/pyparsing/pyparsing) | [3.3.4](https://pypi.org/project/pyparsing/3.3.4/) | Needed by CadQuery and ezdxf | 125 KB | MIT | `908d480b884e` |
| [typing_extensions](https://github.com/python/typing_extensions) | [4.16.0](https://pypi.org/project/typing_extensions/4.16.0/) | Type hints; needed by several packages | 46 KB | PSF-2.0 | `481caa481374` |
| [pillow](https://github.com/python-pillow/Pillow) | [13.0.0](https://pypi.org/project/pillow/13.0.0/) | Draws and saves pictures | 7.1 MB | MIT-CMU | `42d63be3af4f` |

### Ghidra

[Ghidra](https://github.com/NationalSecurityAgency/ghidra) **12.2**, the NSA's free reverse-engineering tool (Apache-2.0). It reads a program without starting it, in a container with no internet. Code: [`decompile.py`](../app/decompile.py) and [`YssLook.java`](../app/ghidra/YssLook.java).

| Part | Source | Size | Check |
|---|---|---|---|
| `ghidra_12.2_PUBLIC_20261016.zip` | [Ghidra's GitHub releases](https://github.com/NationalSecurityAgency/ghidra/releases/tag/Ghidra_12.2_build) | 569.7 MB | SHA-256 `2c2cd776db3c…` |
| Java 25 | [Eclipse Temurin image](https://hub.docker.com/_/eclipse-temurin) (GPL-2.0 with Classpath exception) | about 140 MB | `sha256:4b8048a40721…` |

### Video tools

Only for the model comparison tests with video, sound and 3D models. 3 packages on top of the isolated browser's image. Code: [`labpack.py`](../app/labpack.py).

| Package | Version | What it's for | Size | Licence | SHA-256 starts with |
|---|---|---|---|---|---|
| [imageio-ffmpeg](https://github.com/imageio/imageio-ffmpeg) | [0.8.2](https://pypi.org/project/imageio-ffmpeg/0.8.2/) | Makes, cuts and reads videos | 68.0 MB | BSD-2-Clause (the package; the [FFmpeg](https://ffmpeg.org/legal.html) program in it has its own licence) | `4749aa8d7c46` |
| [numpy](https://github.com/numpy/numpy) | [2.5.5](https://pypi.org/project/numpy/2.5.5/) | Arrays and maths | 15.7 MB | BSD-3-Clause and others | `704d819265e5` |
| [pillow](https://github.com/python-pillow/Pillow) | [13.0.0](https://pypi.org/project/pillow/13.0.0/) | Draws and saves pictures | 7.1 MB | MIT-CMU | `42d63be3af4f` |

### Speech to text

[whisper.cpp](https://github.com/ggml-org/whisper.cpp) (MIT), build **b5907**, `whisper-bin-x64.zip` (9.2 MB, SHA-256 `ecca07b277d9…`). It runs on your processor, and your voice never leaves your network. Code: [`voice.py`](../app/voice.py).

It uses one of [OpenAI's Whisper models](https://github.com/openai/whisper) (MIT), [converted for whisper.cpp](https://huggingface.co/ggerganov/whisper.cpp):

| File | Choice | Size | SHA-256 starts with |
|---|---|---|---|
| `ggml-base.bin` | Fast: Quick on a CPU; good for clear speech. | 148.0 MB | `60ed5bc3dd14` |
| `ggml-small.bin` | Better: Fewer mistakes, about three times slower. | 487.6 MB | `1be3a9b20638` |
| `ggml-large-v3-turbo-q5_0.bin` | Best: Most accurate, slowest on a CPU. | 574.0 MB | `394221709cd5` |

### Natural voice

[Piper](https://github.com/rhasspy/piper) (MIT), version **2023.11.14-2**, `piper_windows_amd64.zip` (22.5 MB, SHA-256 `f3c58906402b…`). Windows only for now.

- Voice: [Lessac, US English](https://huggingface.co/rhasspy/piper-voices/tree/main/en/en_US/lessac/medium) (63.2 MB). The recordings it was trained on have [their own terms](https://www.cstr.ed.ac.uk/projects/blizzard/2013/lessac_blizzard2013/license.html).
- Piper's download also contains [eSpeak NG](https://github.com/espeak-ng/espeak-ng) (GPL-3.0) and [ONNX Runtime](https://github.com/microsoft/onnxruntime) (MIT).
- Piper's original project is archived: this is its last ready-made Windows version, and it gets no more updates.

### Training: PyTorch

[PyTorch](https://pytorch.org/) **2.14.1** (BSD-3-Clause) trains models on this PC, from scratch or further. It is only downloaded after you pick one of the two ways, in Setup, in **Repo → Tools and functions** or with `ai software setup train_fast` / `train_simple`. Code: [`trainkit.py`](../app/trainkit.py) (picking and installing), [`trainer.py`](../app/trainer.py) (the training itself), [`training.py`](../app/training.py) (runs).

- **Fast** uses the NVIDIA graphics card. The build is picked for your card and driver: cards from the RTX 20 series on, with driver 580 or newer, get CUDA 13.0; older cards back to the GTX 900 series (and newer cards with an older driver from 528.33) get CUDA 12.6, the last build that still runs them. A card or driver no build fits is shown greyed out, with what to update. Less than 2 GB on the card is too little.
- **Simple** uses the processor and works on any 64-bit Windows PC.
- Both are the same PyTorch version, so a model trains the same either way and you can switch at any time when both are installed.
- The files are unpacked into `engine/torch/<fast|simple>/site` next to the app; nothing is installed into Python. A way only counts as installed after PyTorch started from there once (and Fast saw the card).
- 2.14 is the last PyTorch with CUDA 12 builds. To update: change `TORCH`, `BUILDS` and `DEPS` in [`trainkit.py`](../app/trainkit.py) together, from [download.pytorch.org](https://download.pytorch.org/whl/torch/) and PyPI.

| File | Build | Size | SHA-256 |
|---|---|---|---|
| `torch-2.14.1+cu130-cp314-cp314-win_amd64.whl` | CUDA 13.0 | 1,999 MB | `e25757e423be3c107a36d7495fa5aeb021b9ab506457cd7c7e068505f0283ae0` |
| `torch-2.14.1+cu126-cp314-cp314-win_amd64.whl` | CUDA 12.6 | 2,623 MB | `7297cd4c9cea15d93acb74cae927f5043705fb3570bad9e552adedc9ce2d6a77` |
| `torch-2.14.1+cpu-cp314-cp314-win_amd64.whl` | processor | 126 MB | `a93db7947d53caab62c2436205a60ddf9c3150c2e09eb9b24610c1c3f4cbaf99` |

From [download.pytorch.org](https://download.pytorch.org/whl/torch/). The CUDA builds contain NVIDIA's CUDA and cuDNN libraries, under [NVIDIA's licence terms](https://docs.nvidia.com/cuda/eula/index.html). What PyTorch needs, from PyPI:

| Package | Version | Size | Licence | SHA-256 |
|---|---|---|---|---|
| [filelock](https://pypi.org/project/filelock/4.7.0/) | 4.7.0 | 251 KB | Unlicense | `4683ff145006a0a568ae9ebcacedab5b7c36974ff1852beb8d24eb543b68769b` |
| [typing_extensions](https://pypi.org/project/typing_extensions/4.16.0/) | 4.16.0 | 46 KB | PSF-2.0 | `481caa481374e813c1b176ada14e97f1f67a4539ce9cfeb3f350d78d6370c2e8` |
| [setuptools](https://pypi.org/project/setuptools/84.2.1/) | 84.2.1 | 876 KB | MIT | `ca140b45d5325a9478f880e351484f62fef15f336462e449ca0c03c873d589c2` |
| [sympy](https://pypi.org/project/sympy/1.14.0/) | 1.14.0 | 6,299 KB | BSD-3-Clause | `e091cc3e99d2141a0ba2847328f5479b05d94a6635cb96148ccb3f34671bd8f5` |
| [mpmath](https://pypi.org/project/mpmath/1.4.1/) | 1.4.1 | 568 KB | BSD-3-Clause | `dc4f0ea2304480d4a9a48a94c1020571558ade522b44a6912efac63a586e140f` |
| [networkx](https://pypi.org/project/networkx/3.7/) | 3.7 | 2,142 KB | BSD-3-Clause | `e3fd2c13a7814cee3746340d8d7f8598a67f16a58bf47fb7f8793fab6efca1b0` |
| [jinja2](https://pypi.org/project/jinja2/3.1.6/) | 3.1.6 | 135 KB | BSD-3-Clause | `85ece4451f492d0c13c5dd7c13a64681a86afae63a5f347908daf103ce6d2f67` |
| [MarkupSafe](https://pypi.org/project/MarkupSafe/3.0.4/) | 3.0.4 | 15 KB | BSD-3-Clause | `c1bc67752d5f21013cfe430df4062441714eab79f65a6a05e01505957e9c35fe` |
| [fsspec](https://pypi.org/project/fsspec/2026.9.0/) | 2026.9.0 | 222 KB | BSD-3-Clause | `8dd6e646e99ea382bd85f97a45e6b526a442d79423a7dc673f1e2756d05fcb5f` |

### Windows Sandbox

[Windows Sandbox](https://learn.microsoft.com/en-us/windows/security/application-security/application-isolation/windows-sandbox/) is part of Windows Pro, Enterprise and Education. The assistant can use it to test PowerShell and cmd scripts. Nothing to download; Setup can turn it on.

## Online services (all optional)

Chatting needs none of these. What is sent to each is on the [privacy and security page](SECURITY.md#when-it-goes-online).

| Service | For | Needs an account or key? |
|---|---|---|
| [Wikipedia](https://www.mediawiki.org/wiki/API:Main_page) and [DuckDuckGo](https://duckduckgo.com/) instant answers | Basic web search | No |
| [Brave Search API](https://brave.com/search/api/) | Full web search | Your own key |
| [SearXNG](https://github.com/searxng/searxng) | Full web search through your own server | Your own server |
| [Google Calendar](https://developers.google.com/calendar/api/guides/overview) and [Gmail](https://developers.google.com/gmail/api/guides) | Reading and, if you allow it, changing or sending | Your own Google sign-in and OAuth client |
| [ntfy](https://ntfy.sh/) | Phone notifications without the Android app | No |

## Model comparison question sets

[`app/labtests/public.json`](../app/labtests/public.json) holds small samples of public question sets, each with its source and licence:

| Set | By | Licence |
|---|---|---|
| [MMLU](https://huggingface.co/datasets/cais/mmlu) | Hendrycks et al. | MIT |
| [ARC-Challenge](https://huggingface.co/datasets/allenai/ai2_arc) | Allen Institute for AI | CC BY-SA 4.0 |
| [GSM8K](https://huggingface.co/datasets/openai/gsm8k) | OpenAI | MIT |
| [HumanEval](https://huggingface.co/datasets/openai/openai_humaneval) | OpenAI | MIT |
| [TruthfulQA](https://huggingface.co/datasets/truthfulqa/truthful_qa) | Lin, Hilton and Evans | Apache-2.0 |

## Only to build it yourself

| Tool | For |
|---|---|
| [Git](https://git-scm.com/) | Building Setup (it packs what is committed) |
| [Inno Setup 6](https://jrsoftware.org/isinfo.php) | Making the Setup exe ([how](../app/installer/README.md)) |
| [JDK 17](https://adoptium.net/temurin/releases/?version=17) and the [Android SDK](https://developer.android.com/studio#command-line-tools-only) (platform 36, build-tools 36.1.0) | The Android app ([how](../app/android/README.md)); no Gradle, no outside libraries |

## How downloads are checked

1. **Fixed in the code.** The NVIDIA engine, the browser, Node.js, CAD, Ghidra, video, voice and PyTorch files each have a SHA-256 written in the source. A changed file is refused, even if it comes from the right address.
2. **Checked against the publisher.** Models and other engine builds are compared with the SHA-256 that Hugging Face, Ollama or GitHub publishes.
3. **Signature.** Docker's installer must be signed by Docker Inc, and Setup's Python by the Python Software Foundation.
4. **Tried once.** A Docker tool only counts as installed after it has started and worked, locked down as in real use. PyTorch only after it started once.
5. **Checked again.** The voice programs and the files next to them are compared again before they run.

The exception is the [sandbox image](#sandbox-image), as explained there.

To update one, change its version, size and checksum in the file linked above, then run the [tests](DEVELOPING.md#tests).

## Licence notes

The project's own code is [MIT](../LICENSE). Things worth knowing if you share or sell something built on it:

- **Setup contains** only the project's code, Python and the [web page libraries](#web-page-libraries). The other tools are downloaded by each person from their makers.
- **eSpeak NG** (in Piper's download) is GPL-3.0, and **CasADi** and **Open CASCADE** (in the CAD tools) are LGPL. Passing those on yourself brings their conditions along.
- The **ARC-Challenge** samples stay under CC BY-SA 4.0.
- **Models** have their own licences, and some limit commercial use.

This is an overview, not legal advice. Licences were read from PyPI, GitHub and Hugging Face on 27 December 2026.
