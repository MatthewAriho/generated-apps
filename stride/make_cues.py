"""Makes the sounds in cues/: beeps, and every phrase the timer can say.

Only needed to change them; the NAS never runs this. In a separate venv:

    pip install kokoro-onnx soundfile        (and ffmpeg)
    python make_cues.py kokoro-v1.0.int8.onnx voices-v1.0.bin

The two files are the Kokoro voice (Apache 2.0), from
https://github.com/thewh1teagle/kokoro-onnx/releases/tag/model-files-v1.0

Every file is 24 kHz mono mp3 at 32 kbit/s with no bit reservoir, so each 24 ms
is exactly 96 bytes that stand alone. core/track.py joins them by copying bytes.
"""
import subprocess
import sys
from pathlib import Path

import numpy as np
from kokoro_onnx import Kokoro

from core.sessions import KINDS, LENGTHS, say_length

RATE, OUT = 24000, Path(__file__).parent / "cues"


def save(name, sound):
    pcm = (np.clip(sound, -1, 1) * 32767).astype("<i2").tobytes()
    mp3 = subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "s16le", "-ar", str(RATE), "-ac", "1", "-i", "-", "-c:a", "libmp3lame",
         "-b:a", "32k", "-reservoir", "0", "-write_xing", "0", "-id3v2_version", "0", "-f", "mp3", "-"],
        input=pcm, stdout=subprocess.PIPE, check=True).stdout
    assert len(mp3) % 96 == 0 and all(mp3[i] == 0xFF for i in range(0, len(mp3), 96)), name
    (OUT / f"{name}.mp3").write_bytes(mp3)


def beep(hz, seconds):
    t = np.arange(int(RATE * seconds)) / RATE
    edge = np.minimum(1, np.minimum(t, seconds - t) / 0.008)
    return 0.8 * edge * (np.sin(2 * np.pi * hz * t) + 0.25 * np.sin(4 * np.pi * hz * t)) / 1.25


def main(model, voices):
    OUT.mkdir(exist_ok=True)
    kokoro = Kokoro(model, voices)

    def say(name, words):
        sound, rate = kokoro.create(words, voice="af_heart", speed=1.05, lang="en-us")
        assert rate == RATE
        loud = np.flatnonzero(np.abs(sound) > 0.012)
        sound = sound[max(0, loud[0] - 480):loud[-1] + 1900]
        sound = np.tanh(sound / np.sqrt(np.mean(sound ** 2)) * 0.2) * 0.95
        save(name, sound)

    save("silence", np.zeros(RATE // 10))
    save("beep", beep(880, 0.14))
    save("beep-go", beep(1318, 0.55))
    for kind, (_, spoken) in KINDS.items():
        say(kind, spoken + ".")
    say("last", "Last one.")
    say("done", "All done. Nice work.")
    for s in LENGTHS:
        say(f"for-{s}", say_length(s) + ".")


if __name__ == "__main__":
    main(*sys.argv[1:])
