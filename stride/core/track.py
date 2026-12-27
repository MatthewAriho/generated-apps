"""One sound file for a whole session: silence, with the beeps and voice in place.

A phone lets sound that is already playing carry on with the screen off, but stops
ordinary timers. So the timer IS a sound file, and where it has got to is the time.

The files in cues/ are mp3 where every 24 ms is 96 bytes that stand alone (see
make_cues.py), so joining them is copying bytes: nothing to install on the NAS.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from . import sessions

FRAME, FRAME_SECONDS = 96, 0.024
BYTES_PER_SECOND = FRAME / FRAME_SECONDS
CUES = Path(__file__).resolve().parents[1] / "cues"


@lru_cache(maxsize=None)
def cue(name: str) -> bytes:
    return (CUES / f"{name}.mp3").read_bytes()


def build(plan: dict, beeps: bool = True, voice: bool = True) -> tuple[bytes, list[dict]]:
    """The file, and where in it each sound is: [{at, seconds}]. The second is for
    playing the sounds one by one over music."""
    still = cue("silence")[FRAME:2 * FRAME]
    length = sessions.total(plan) + sessions.TAIL
    out = bytearray(still * int(round(length / FRAME_SECONDS)))
    places, busy = [], 0
    # In time order: a voice still talking gives way to the beeps that follow it.
    for c in sorted(sessions.cues(plan, beeps, voice), key=lambda c: c["at"]):
        sound = b"".join(cue(n) for n in c["play"])
        start = int(round(c["at"] / FRAME_SECONDS)) * FRAME
        if places and start < busy:
            cut = places[-1]
            out[start:busy] = still * ((busy - start) // FRAME)
            cut["seconds"] = round(start / BYTES_PER_SECOND - cut["at"], 3)
        sound = sound[:len(out) - start]
        out[start:start + len(sound)] = sound
        busy = start + len(sound)
        places.append({"at": round(start / BYTES_PER_SECOND, 3), "seconds": round(len(sound) / BYTES_PER_SECOND, 3)})
    return bytes(out), places
