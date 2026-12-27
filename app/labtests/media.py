"""Editing video and sound: needs the media tools (ffmpeg, NumPy and Pillow; the Lab offers to install them)."""
from __future__ import annotations

from . import MEDIA_IMAGE, number, script, boxed

HAVE = " ffmpeg is installed (ffprobe isn't; `ffmpeg -i <file>` shows what is in a file), and so are Python with NumPy and Pillow."
FF = "ffmpeg -v error -y "
X264 = "-c:v libx264 -preset ultrafast -pix_fmt yuv420p"
# 12 seconds: 4 red, 4 green, 4 blue, with a tone
CLIP = (FF + "-f lavfi -i color=red:s=1280x720:r=25:d=4 -f lavfi -i color=lime:s=1280x720:r=25:d=4 -f lavfi -i color=blue:s=1280x720:r=25:d=4 -f lavfi -i sine=440:d=12 "
        "-filter_complex '[0][1][2]concat=n=3[v]' -map '[v]' -map 3:a " + X264 + " -c:a aac clip.mp4")
M = {"image": MEDIA_IMAGE, "memory": "3g"}

TESTS = [
    boxed("video-trim", "video", 1, "Cut and shrink a video",
         "Take the part from second 3 to second 9 of /work/clip.mp4 and save it as /work/cut.mp4: 640 × 360, H.264, with its sound." + HAVE,
         [script("The cut is right", '''
i = {}
ok("cut.mp4 can be opened", lambda: i.update(info("cut.mp4")) or i["secs"] > 0)
ok("6 seconds long", lambda: abs(i["secs"] - 6) < .2)
ok("640 x 360, H.264", lambda: (i["w"], i["h"], i["codec"]) == (640, 360, "h264"))
ok("starts red, then green, ends blue", lambda: [int(mean("cut.mp4", t).argmax()) for t in (.4, 1.6, 4.4, 5.6)] == [0, 1, 1, 2])
ok("with its sound", lambda: i["audio"] and loud("cut.mp4", 1, 5) > -50)
''', media=True)], setup=CLIP, **M),
    boxed("video-find", "video", 2, "Find a moment in a video",
         "In /work/camera.mp4 (a dark, noisy camera recording) a light goes on for about one second, once. At which second does it go on? Look at the frames with a program, then end with a line that says: Answer: <the second>" + HAVE,
         [number("37.4", 0.35)],
         setup=FF + "-f lavfi -i color=0x202428:s=320x180:r=10:d=60 -vf \"noise=alls=30:allf=t,drawbox=x=200:y=30:w=60:h=50:color=0xffeeaa:t=fill:enable='between(t,37.4,38.4)'\" " + X264 + " camera.mp4", **M),
    boxed("video-join", "video", 2, "Join two videos",
         "Join /work/a.mp4 and /work/b.mp4 (they differ in size, speed and shape) into /work/joined.mp4: first a, then b, 1280 × 720, 30 frames a second, nothing stretched (black bars where needed), a one-second fade from black at the "
         "start and a one-second fade to black at the end. Both have sound; keep it." + HAVE,
         [script("The film is right", '''
i = {}
ok("joined.mp4 can be opened", lambda: i.update(info("joined.mp4")) or i["secs"] > 0)
ok("9 seconds long", lambda: abs(i["secs"] - 9) < .35)
ok("1280 x 720 at 30 frames", lambda: (i["w"], i["h"]) == (1280, 720) and abs(i["fps"] - 30) < .1)
ok("first a, then b", lambda: int(mean("joined.mp4", 2.5).argmax()) == 0 and int(mean("joined.mp4", 6.5).argmax()) == 2)
def bars():
    f = frame("joined.mp4", 6.5, 64, 36); return f[:, :14].mean() < 30 and f[:, 50:].mean() < 30 and f[4:32, 28:36, 2].mean() > 120
ok("the tall video has black bars and isn't stretched", bars)
ok("fades in and out", lambda: mean("joined.mp4", .03).max() < 60 and mean("joined.mp4", 8.9).max() < 60 and mean("joined.mp4", 1.5).max() > 110)
ok("sound in both parts", lambda: loud("joined.mp4", 1.5, 4) > -50 and loud("joined.mp4", 6, 7.5) > -50)
''', media=True)],
         setup=FF + "-f lavfi -i color=red:s=640x360:r=25:d=5 -f lavfi -i sine=330:d=5 " + X264 + " -c:a aac -ar 44100 a.mp4\n"
         + FF + "-f lavfi -i color=blue:s=360x640:r=24:d=4 -f lavfi -i sine=550:d=4 " + X264 + " -c:a aac -ar 48000 b.mp4", **M),
    boxed("video-sheet", "video", 3, "A contact sheet and a silent fast version",
         "From /work/clip.mp4 make two files. 1) /work/sheet.png: twelve frames, one for every second (0.5, 1.5, ... 11.5), in 4 columns and 3 rows, each 320 × 180, without gaps, so 1280 × 540 in all. "
         "2) /work/fast.mp4: the whole video at double speed, without a sound track." + HAVE,
         [script("Both files are right", '''
from PIL import Image
i = {}
def sheet():
    a = np.asarray(Image.open("/work/sheet.png").convert("RGB")).astype(float); i["sheet"] = a; return a.shape == (540, 1280, 3)
ok("sheet.png is 1280 x 540", sheet)
ok("the right frames in order", lambda: [int(i["sheet"][r * 180 + 20:r * 180 + 160, c * 320 + 20:c * 320 + 300].mean(axis=(0, 1)).argmax()) for r in range(3) for c in range(4)] == [0] * 4 + [1] * 4 + [2] * 4)
ok("fast.mp4 is 6 seconds long", lambda: i.update(info("fast.mp4")) or abs(i["secs"] - 6) < .2)
ok("the whole video", lambda: [int(mean("fast.mp4", t).argmax()) for t in (.5, 3, 5.5)] == [0, 1, 2])
ok("without sound", lambda: i["secs"] > 0 and not i["audio"])
''', media=True)], setup=CLIP, **M),
    boxed("sound-edit", "video", 2, "Clean up a sound recording",
         "/work/talk.wav starts and ends with silence and is very quiet. Make /work/clean.wav: without the silence at the start and the end (keep the pause in the middle), and louder, so that its highest peak is between -3 and -0.5 dB "
         "without distortion. Same sample rate, mono, 16 bit." + HAVE,
         [script("The recording is right", '''
import wave
i = {}
def load(p):
    w = wave.open("/work/" + p); return w.getframerate(), w.getnchannels(), w.getsampwidth(), np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(float)
ok("clean.wav: 22,050 Hz, mono, 16 bit", lambda: i.update(a=load("clean.wav")) or i["a"][:3] == (22050, 1, 2))
ok("the silence at both ends is gone", lambda: abs(len(i["a"][3]) / 22050 - 5) < .4)
ok("the pause is still there", lambda: (lambda x: min(np.abs(x[k:k + 11025]).mean() for k in range(22050, len(x) - 33075, 2205)) < np.abs(x).mean() * .1)(i["a"][3]))
ok("the right loudness", lambda: -3.05 <= 20 * math.log10(np.abs(i["a"][3]).max() / 32768) <= -.45)
ok("no distortion", lambda: (np.abs(i["a"][3]) >= np.abs(i["a"][3]).max() * .9999).mean() < .05)
''', media=True)],
         setup=FF + "-f lavfi -i \"aevalsrc='0.05*sin(2*PI*(220+60*sin(3*t))*t)*(between(t,3,5)+between(t,6,8))':s=22050:d=11\" -ac 1 -c:a pcm_s16le talk.wav", **M),
]
