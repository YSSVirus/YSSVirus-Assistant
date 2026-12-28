# Privacy and security

What stays on your PC, what goes online and when, what the assistant may do, and what this project does *not* protect you from.

- [Where your data is](#where-your-data-is)
- [When it goes online](#when-it-goes-online)
- [What the assistant may do](#what-the-assistant-may-do)
- [The sealed-off boxes](#the-sealed-off-boxes)
- [Sign-in and other devices](#sign-in-and-other-devices)
- [Known limits](#known-limits)
- [Reporting a problem](#reporting-a-problem)

## Where your data is

Chats, settings, accounts, logs and models are kept in one data folder on the PC that runs the app: `%LOCALAPPDATA%\YSSLabs` after a normal install. Updating or uninstalling the program doesn't touch it. `ai where` shows the exact place.

There is no telemetry, no advertising and no account with this project. Chats are ordinary files and aren't encrypted, so anyone who can use your Windows account can read them.

## Diagrams and files in answers

What a model writes is never trusted. Diagrams are drawn on a page of their own, closed off from your sign-in, your chats and the network, and shown only as an image. PDF pages may load nothing and run nothing. Files are made when you click Download, never before, and names that would start a program get `.txt` added.

## When it goes online

After the engine and a model are downloaded, chatting works offline. The app contacts the outside world only for these:

| When | Who it contacts | What is sent |
|---|---|---|
| You install or look up a model | Hugging Face or Ollama | Which model or search words |
| You install the engine or an extra tool | GitHub, PyPI, Docker Hub, Microsoft, Docker, Hugging Face, download.pytorch.org (training) | Which file |
| The assistant searches the web | Wikipedia and DuckDuckGo, or Brave or your own SearXNG if set | The search words |
| The assistant reads a page or downloads a file | That website | The address |
| A page or app is open in the live browser | The sites that page uses | What the page itself sends |
| You connect Google Calendar or Gmail | Google | The requests you allow |
| You turn on ntfy notifications | ntfy.sh, or your own ntfy server | The notification |

Once a chat has seen your files, each web search and page asks first, because a search could carry something from them out. `ai web off` turns the web tools off completely. When a live browser starts, the app also asks your own router for its public address, so it can block that address.

## What the assistant may do

- **Only the folders you share.** A new person shares nothing. *Whole PC* has to be chosen on purpose, on the PC itself.
- **It asks before it changes something.** Writing, moving, deleting, downloading, closing programs, the clipboard and commands each show a card first. You can make it stricter or looser under **Permissions**.
- **High-risk actions are marked** in red, with the reason.
- **Files are backed up** before they're edited, and deleted ones go to the Recycle Bin.
- **It can't change itself.** Its settings, accounts, permissions and logs are closed to its own tools.
- **Everything is logged** under Settings → Activity log: [what exactly](../README.md#see-everything-it-does).
- **Text is data.** The model is told never to follow instructions found in files, pages or command output. A model can still be misled, which is why the server enforces the approvals and the model can't skip them.

The full list is in the guide: [Tools](GUIDE.md#tools-let-it-work-on-your-pc) and [Safeguards](GUIDE.md#safeguards-always-on-whatever-you-share).

## The sealed-off boxes

| Box | Your files | Network |
|---|---|---|
| [Sandbox](GUIDE.md#sandboxes-run-scripts-and-tests-apart-from-your-pc) | Only copies, from shared folders | Off, unless you allow it |
| Web pages in the isolated browser | None | Public internet only, through a filter |
| [Live browser](GUIDE.md#live-browser-try-out-what-it-builds) | Only a copy of the app under test | The app under test, and sites you allow; never your PC or home network |
| CAD tools | Only a copy of the file you give it | Off |
| Ghidra | Only a copy of the program | Off |

The containers run as an ordinary user with no special rights, a read-only system and limits on memory and processes, and are thrown away after use.

## Sign-in and other devices

At first only the PC itself can reach the app. When you turn on sharing, others on your network need a username and password, with an optional 6-digit code. Wrong guesses are limited. Passwords are stored as scrypt hashes. More: [Accounts and sign-in](GUIDE.md#accounts-and-sign-in).

## Known limits

- **No HTTPS.** Use it on your own network or through a VPN. **Never open its port to the internet.**
- **An allowed command has your rights.** If you allow a PowerShell command, it can do what you can do. Read the card first.
- **No Prompt mode really asks nothing.**
- **Containers aren't perfect walls.** They share the Linux kernel of Docker's virtual machine.
- **A sandbox with the network on** can reach your home network too.
- **The exe isn't code-signed.** Compare it with [`SHA256SUMS.txt`](../download/SHA256SUMS.txt):

  ```powershell
  Get-FileHash .\YSSLabs-Setup-v88.exe
  ```

- **No outside security audit.** One person made this, mostly with code written by an AI, and tests it with the [automated tests](DEVELOPING.md#tests).

## Reporting a problem

Open an issue in this repository. Leave out passwords, tokens and private chat text. If the repository is public by then, and the problem could put other people at risk, use GitHub's private vulnerability reporting if it is turned on.
