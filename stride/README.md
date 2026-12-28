# Stride

Your running plan, intervals that tell you when to switch, your runs and your gym workouts.
Port 8320, `/stride`.

    source ~/appgen/venv/bin/activate   # unless your prompt already says (venv)
    cd stride && ./deploy.sh     # not with sudo

Your runs, workouts, sessions, weight and connections are in `~/.stride`.

**Strava:** Settings, Connect Strava, and follow the three steps. Where you ran is
never asked for or kept, because the app's address is public. If Strava refuses the
address, “Connect without the domain” goes through `localhost`, which it always takes.

**Progress, Body** (`core/body.py`, `static/body.js`) has weight, body fat, sleep and resting heart rate.
Weight and body fat are typed in, or come from Withings (`core/withings.py`, nothing else is asked for; it needs a
free app from developer.withings.com). Where a day has both, the scale's counts. "Usual" is where eight in ten of the
60 days before this week were. Like everything else here, anyone with the address can see it.

Sleep and heart rate come from Health Connect through [Life Dashboard](https://github.com/owen282000/life-dashboard-companion-app),
an open-source Android app that posts them to `/stride/api/body/nights`; Settings has the steps. Samsung has no web API,
and its own SDK needs a partnership. A night arrives in pieces, so `core/nights.py` keeps them (`naps`, and `beats` for a
week) and works the night out again each time. Resting heart rate is the lowest half hour, since Samsung doesn't share
its own. Times use the NAS's time zone, unless "Record metadata in payload" is on in Life Dashboard.

**Today** (`core/today.py`) puts the running plan, the gym plan and what was recorded together
by date. Where both plans have gym days, the gym plan's own weekdays are used. "Recovery"
(`core/recovery.py`) sets last night's sleep, its resting heart rate, seven days of training and how you feel against
your usual, in words. When two or more are off it offers an easier day: a hard run becomes an easy one about as long, a
workout loses one set of each exercise. That's kept by date (`eased`), so the plan itself never changes.

**The plan** is read from pasted text by `core/plan.py`: a table with a row for each
week, or lines like "Week 1" and "Tue: 30 min easy". Runs tick themselves off when
one is there that day or a day either side; your own ticks win.

**Gym** reads a plan from pasted notes (`core/gymread.py`: "Back squat 255x5(8)/x5(9)" is
weight x reps with RPE, a missing weight is the one before) or tables, or from a training
spreadsheet (`core/gymsheet.py`, the two layouts LiftLog reads). `core/gym.py` picks the weights: percentages of today's top set, or
a little more once every set reached the top of its range. Changes wait on the phone
until the server has them. Weights keep the unit they were lifted in.

Plans don't have to say RPE or weights. `core/gymwords.py` knows the ways exercises get written
("Curl: 3 sets of 12-15", "3x12 curl", "Dips 3 x failure", a table with Sets and Reps) and what a
plan says about its weeks: "Week 2: 2 reps short. Add a set to rows and Saturday curls", "Week 5:
deload with half the sets and 10% less weight". "3 ascending sets of 5" builds up to a top set. A
weight in a plan is where to start; after that it's what you lifted, and a little more once you hit the target.

**Progress, Gym** (`core/gymstats.py`, `static/gymstats.js`) has lifts, blocks and muscles. A block
is a tab of a spreadsheet, a plan followed in Stride, or else a month. Settings, Estimated max
picks the formula for every lift there; the weights Stride suggests always go by RPE.

**Old workouts** come from the original spreadsheets, a block for each tab. Every workout
remembers its block, so opening a newer copy updates it instead of adding it again; one
changed in Stride is left alone. `gymsheet.when` works out dates, and each can be changed
before saving. `core/muscles.py` decides which names are one lift; "Lift names" joins or
splits the rest.

**Copies** (`core/backup.py`): one a day in `~/.stride/backups`, every day for two weeks and
then one a month for a year. "Download everything" in Settings gives a zip with `stride.json`,
which can be brought back, and tables for Excel. It leaves out the Strava and Withings keys.

**The timer** is one sound file for the whole session, made by `core/track.py` from
the recordings in `cues/`. A phone keeps sound going with the screen off, and
stops ordinary timers. It also gives sound to one app at a time, so music stops,
unless "Keep my music playing" is on; then the screen has to stay on.

The voice is Kokoro's (Apache 2.0). `make_cues.py` makes the recordings again.

    python3 -m pytest tests/
