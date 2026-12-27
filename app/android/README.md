# YSSVirus Assistant for Android

The phone app shows the AI PC's own web app (chats, tools, Settings), plus:

- **A server picker.** *Scan my network* finds YSSVirus Assistant on the phone's Wi-Fi (port 8080), or type an
  address such as `192.168.1.20`. Several servers can be saved; switch in **Settings → Phone notifications →
  This phone → Switch server**.
- **Answers keep going in the background.** While an answer is being written, a quiet "Working on your answer…"
  notification keeps the app awake, so locking the phone or opening another app doesn't stop it.
- **Notifications on your own network.** "Answer ready" (and "Waiting for you" when it needs your OK) come from
  the app itself: nothing goes through an outside service. Tap one to open that chat.

- **A safety stop.** (0.2.5) A conversation's recording stops after 10 minutes at most.
- **The AI PC's natural voice plays by itself.** (0.2.4) When the AI PC has Piper set up, answers are read with it
  without a tap first (older versions fell back to the phone's voice).
- **A more natural voice.** (0.2.3) Answers are read with the best voice installed on the phone (never one that
  needs the internet, which would send the answer to Google). Install more voices in Android's text-to-speech settings.
- **Talk as long as you like.** (0.2.2) The app streams what the microphone hears to the page, which has it turned
  into text on the AI PC piece by piece while you talk; no 2-minute limit and no cut-off at the first pause.
- **Always the current app.** (0.2.1) After an update on the AI PC the app loads the new version the next time you
  come back to it (never in the middle of an answer).
- **Voice** (0.2.0). Tap the mic in the message bar and talk; hold it for hands-free conversation. The app records
  itself (a WebView only allows the microphone on https, and the PC is reached over plain http at home), sends the
  recording to the AI PC to be turned into text there, and reads answers aloud with the phone's own voice. Android
  asks for the microphone the first time. Nothing is saved on the phone.

It only works while the phone is on the same network as the AI PC, and only for answers asked from the phone.

## Install

1. Copy `YSSVirus-Assistant.apk` to the phone and open it. Android asks to allow installing apps from that
   source (Files, Chrome…); allow it for this install.
2. Open **YSSVirus Assistant**, tap the PC it finds (or type its address) and sign in with your username and password.
3. Allow notifications when asked (and the microphone, the first time you tap the mic).

The AI PC needs sharing on (Settings → Server & sharing) so the phone can reach it.

## Build

```powershell
powershell -ExecutionPolicy RemoteSigned -File build.ps1
```

Needs a JDK 17 and the Android SDK (`platforms;android-36`, `build-tools;36.1.0`); see the top of `build.ps1`.
No Gradle. The output is `build\YSSVirus-Assistant.apk`. The signing key is made once outside the repo; keep
it, because Android only installs an update signed with the same key.

The page talks to the phone through `window.YSSAndroid` (`web/js/native.js`), which only works while the app
shows the server you picked.
