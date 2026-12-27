# Stride

Your running plan, intervals that tell you when to switch, and your runs. Port 8320, `/stride`.
Gym workouts are still to come.

    source ~/venv/bin/activate   # the one your other apps use
    cd stride && ./deploy.sh     # not with sudo

Your runs, sessions and Strava connection are in `~/.stride`.

**Strava:** Settings, Connect Strava, and follow the three steps. Where you ran is
never asked for or kept, because the app's address is public. If Strava refuses the
address, “Connect without the domain” goes through `localhost`, which it always takes.

**The plan** is read from pasted text by `core/plan.py`: a table with a row for each
week, or lines like "Week 1" and "Tue: 30 min easy". Runs tick themselves off when
one is there that day or a day either side; your own ticks win.

**The timer** is one sound file for the whole session, made by `core/track.py` from
the recordings in `cues/`. A phone keeps sound going with the screen off, and
stops ordinary timers. It also gives sound to one app at a time, so music stops,
unless "Keep my music playing" is on; then the screen has to stay on.

The voice is Kokoro's (Apache 2.0). `make_cues.py` makes the recordings again.

    python3 -m pytest tests/
