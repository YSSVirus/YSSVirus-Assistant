# Building the Windows installer

`build.ps1` makes **`YSSVirus Assistant Setup.exe`**: one file that installs the app on any Windows 10/11 PC, for the current user, without administrator rights. Every PC gets the same file. Whether a PC runs the AI or uses another PC's is chosen afterwards in the app (Settings → Server → *AI runs on*).

```powershell
powershell -ExecutionPolicy RemoteSigned -File installer\build.ps1
```

It puts the exe on your desktop (`-Out <folder>` for elsewhere). It needs git, an internet connection and, for the best result, **Inno Setup 6** (free; `winget install JRSoftware.InnoSetup`). Without Inno Setup it falls back to Windows' own IExpress and warns: antivirus programs flag IExpress exes more often (see *Antivirus* below). `-Packager Inno` stops instead of falling back. `-PkgOut <folder>` also copies Setup's own files there, to install without the exe.

## What's inside

- **The app as committed in git** (`git archive`; `-Ref <commit>` for another one), without `tests/`, `dev/` and `installer/`. Your own `config.toml` changes, `.env`, chats, accounts, logs, engine and models are never included.
- **Python** (the official embeddable package, 3.14.11 by default, about 13 MB). The download must match the SHA-256 that python.org publishes, and `python.exe` must be validly signed by the Python Software Foundation, or the build stops. For another version, pass `-PythonVersion` and `-PythonSha256` (from `https://www.python.org/api/v2/downloads/release_file/?release=<id>`).
- The exe (Inno Setup, `installer/setup.iss`) only unpacks Setup's files into its temporary folder and opens **the Setup window**, `setup-gui.ps1` (Windows Forms, part of Windows). Inno itself installs nothing, adds no uninstaller and needs no administrator rights. The window runs `install.ps1`, which does the work. Both are also copied into the program's `setup\` folder, so Setup can carry on there after a restart. Plus `uninstall.ps1`. (The IExpress fallback runs `install.cmd`, which opens the same window.)

The program travels as one `payload.zip` that `install.ps1` unpacks.

## What Setup does

The Setup window asks everything up front, on two pages: **your data folder** (keep, copy or start fresh, or bring over a folder you used before) and **what to set up** (Docker, the extra tools in groups that open with a click, icons, open the app afterwards, and what to do if a restart is needed). Then it works through the steps below and shows each one live: a step list, a progress bar, the latest line, a timer, and *Show details* for the full log. At the end it lists what each step did. If something fails it shows the reason, and your data is never removed.

`install.ps1` still works on its own in a console (it asks there), and takes the answers as options: `-DataMode Keep|Copy|Fresh`, `-Import <folder>`, `-Docker Yes|No`, `-Software browser,node,cad,ghidra,listen,speak,media` (or `None`), `-WindowsSandbox Yes|No`, `-NoShortcuts`, `-NoOpen`, `-Detect` (prints what it finds as JSON, changes nothing).

1. Stops a running copy of the installed app (an update replaces its files).
2. Unpacks the program to `%LOCALAPPDATA%\Programs\YSSVirus Assistant` (replacing the old program files only).
3. Picks **your data folder** (settings, `.env`, chats, accounts, logs, engine and models) and writes it into `app\install.json`. Updates and the uninstaller never touch that folder.
   - **An update** keeps whatever folder the installed program already uses, so a data folder you moved or kept elsewhere stays in use.
   - **A first install** looks for the setup you use now: a running assistant, the desktop icon's target, or an earlier data folder. If it finds one, you choose **[K] keep using it where it is** (the default: nothing copied, it's stopped and restarted from the installed program, and the engine and models keep their paths), **[C] copy** its settings, chats and accounts into `%LOCALAPPDATA%\YSSVirus Assistant` (`ai import`; the old folder keeps working), or **[N] start fresh** there.
   - Nothing found: `%LOCALAPPDATA%\YSSVirus Assistant`.
4. **Docker**, for the Linux sandbox and the isolated web browser (`ai docker setup`):
   - Already installed (per-user or for all users, wherever it is): used where it is, started if it isn't running.
   - Not installed: downloads Docker Desktop's official installer, checks it's validly signed by Docker Inc, and installs it **for your Windows user** (`install --user`, no administrator rights). If Windows' WSL 2 isn't set up yet, Windows asks once to allow that (one administrator prompt) and may need a restart: Setup then finishes Docker after the restart (below).
   - Docker Desktop shows its own terms when it first starts; Setup never accepts them for you. Docker is free for personal use and small businesses.
   - Caps the memory of Docker's VM at 4 GB in `%UserProfile%\.wslconfig` (`[server] docker_memory_cap`), so sandboxes and the browser can't crowd out the AI model. An existing `memory=` line is never changed, the file is backed up first, and it's skipped when the engine itself runs in Docker.
   - Downloads the sandbox and browser images (about 2 GB, once) in the background.
   - **The extra tools** that were ticked, one step each (`ai software setup <name> --yes`): isolated browser (about 2 GB, ticked at first), Node.js (80 MB), CAD tools (400 MB), Ghidra (710 MB), video tools for the Model Lab (90 MB), speech to text (160 MB) and the natural voice (90 MB). They come from their makers' official pages, are checked against fixed SHA-256 checksums, and count as installed only after they worked once. They aren't inside the exe: that would make every install gigabytes bigger. All but voice run only in Docker's virtual machine; when Docker waits for a restart, they follow after it. CAD and video tools bring the browser along. A failure never stops Setup. All of it can be added later in the app: Settings -> Software library.
5. **Windows Sandbox**, for testing Windows scripts (PowerShell, cmd) in a throwaway virtual machine (`ai sandbox setup`). Windows 10/11 Pro, Enterprise or Education only (the window says so on Home). One administrator prompt, then a restart.
6. Makes the desktop and Start-menu icons, adds an **Apps & features** entry, and opens the app. Its first screen creates your account.

The order in the script is: program, data, icons, Apps & features, Docker, the extra tools, Windows Sandbox, open. So everything that doesn't need a restart is done first.

### Restarts

Only WSL 2 (for Docker) and Windows Sandbox can need one; `aictl` reports that with exit code 3010, as Windows installers do. Setup then:

- saves what's left in `.run\setup-resume.json` in your data folder. Nothing is set to start by itself at sign-in (no startup entry, no scheduled task);
- restarts as you chose on the options page: **automatically** (a 60-second countdown with *Restart now* and *Cancel restart*), **ask first** (the default: *Restart now* or *Later*), or **later**, when you restart yourself.

After the restart, **open the app from its desktop or Start-menu icon**: the Setup window opens first (`aictl finish_setup_first`), finishes what waited (checks Windows Sandbox is on, runs Docker's setup again), removes the resume file, and then the app opens. Running Setup again works too (a full install redoes those steps). If a step still needs another restart, it does the same again. It never signs you in or stores a password. The uninstaller removes the resume file if it's still there.

The assistant itself writes only to its program folder, your data folder, the icons and the Apps & features entry: no administrator rights, no services. Docker Desktop, if you let Setup install it, adds its own program, WSL 2 and its VM (Docker's files, kept where Docker puts them). At run time the scratch space for sandbox runs is `data/sandbox/` in your data folder, emptied after each run.

**Windows SmartScreen** warns about the exe while it isn't code-signed: *More info → Run anyway*. **Uninstall** in Apps & features removes the program and icons and keeps your data (the folder is shown at the end).

## Antivirus

Antivirus programs judge an unknown installer by what it does. Setup avoids everything they read as malware, and `tests/test_installer_script.py` (`CleanInstaller`) fails if any of it comes back:

- **No hidden PowerShell, no `-ExecutionPolicy Bypass`, no `-EncodedCommand`.** Scripts run with `-ExecutionPolicy RemoteSigned` (Setup's files are unpacked locally, so Windows doesn't treat them as downloaded). The Setup window's PowerShell starts minimised from Inno (`SW_SHOWMINNOACTIVE`; never hidden) or with no console window from the app (`CREATE_NO_WINDOW`), never with a `-WindowStyle Hidden` on its command line; `install.ps1` shares that console. The window restores itself and comes to the front when it appears.
- **Administrator rights only for Windows' own tools, in their own visible windows:** `wsl.exe --install` (WSL 2 for Docker) and `Dism.exe /Enable-Feature` (Windows Sandbox), started with Windows' normal prompt (`aictl.run_elevated`, `ShellExecuteEx` "runas"). Never a script, never hidden.
- **Nothing starts by itself at sign-in:** no Run/RunOnce entry, no scheduled task, no Startup-folder shortcut. After a restart, the app's icon finishes Setup.
- **No self-deleting command line:** the uninstaller removes the program folder itself (PowerShell has already read the script), and says so if a file was still in use.
- **A well-known installer format** (Inno Setup) with the app's icon, name, publisher and version in the exe's details, instead of IExpress.

**Code signing** is what helps most, and it needs a code-signing certificate (bought from a certificate authority; an EV certificate also gets past SmartScreen at once). With one in your certificate store:

```powershell
powershell -ExecutionPolicy RemoteSigned -File installer\build.ps1 -SignCert <thumbprint>
```

signs `install.ps1`, `setup-gui.ps1`, `uninstall.ps1` (inside the program too) and the exe, SHA-256 with a timestamp (`-TimestampUrl`, default DigiCert's). Without `-SignCert` nothing is signed.

**If a scanner still flags a build**, report it as a false positive with the exe: Microsoft Defender at https://www.microsoft.com/en-us/wdsi/filesubmission (as *Software developer*), and the scanner's own form for others (VirusTotal lists which ones flagged it). A new unsigned exe also needs some downloads before SmartScreen stops warning.

## Testing a build without touching your PC

```powershell
powershell -ExecutionPolicy RemoteSigned -File installer\build.ps1 -Out C:\temp\build -TestRoot C:\temp\sandbox
```

makes `YSSVirus Assistant Setup (test).exe`. It can only install under `-TestRoot` (the path is written into the exe), and in test mode: no icons, no Apps & features entry, no Docker or Windows Sandbox changes, nothing opened (*Restart now* only says it would restart). To try the restart path, set `YSS_INSTALL_FAKE_RESTART=1` before starting the test exe from the same shell (Windows Sandbox then pretends to need a restart). `YSS_INSTALL_SLOW=<ms>` waits before each step so the progress page can be watched. To try carrying on after the restart, run `...\sandbox\Programs\YSSVirus Assistant\setup\setup-gui.ps1 -Resume -Root <TestRoot> -Test` (what the app's icon runs). `tests/test_installer_script.py` runs `install.ps1` the same way, including the restart and resume. Then point the sandbox's `config.toml` at free ports and run `...\sandbox\Programs\YSSVirus Assistant\python\python.exe ...\app\aictl.py serve`.

Don't test with environment variables set in one shell and the exe started from another: they don't carry over, and the exe installs for real.
