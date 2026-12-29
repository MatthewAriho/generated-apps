# Attic

What fills your Google accounts, moving old files from Drive to the NAS when you say so, and tools for files:
convert, make smaller, join and sort PDFs, lock, and make scans searchable.
Port 8330, `/attic`, on Tailscale only.

    source ~/appgen/venv/bin/activate   # unless your prompt already says (venv)
    cd attic && ./deploy.sh     # not with sudo

First make a shared folder called Attic in DSM (Control Panel, Shared Folder), writable by the user that
runs this. `ATTIC_ARCHIVE_DIR=/somewhere ./deploy.sh` uses another folder, and remembers it.
Then open the address it prints, on a device with Tailscale on, and connect an account in Settings.

**Nothing moves without a yes.** Rules (`core/drive.py`) only list files. A move starts from the sheet that asks,
and that yes covers exactly the files it showed, for an hour (`ask_move`, `approve` in `core/move.py`, the only code
that changes a file). A file that has changed, been renamed or been shared since is left alone.

**A move** copies to `.attic-unfinished`, reads the copy back from the disk, compares it with Google's checksum, looks
at the Drive file again, and only then puts the original in Drive's trash. It carries on after a dropped line or a
restart. Files keep their Drive folders, in one folder for each account, and open without Attic.

**Who gets in** (`OnlyYou` in `main.py`): only the Tailscale account the NAS is signed in as. The server listens on
the NAS itself and nowhere else, `tailscale serve` adds a secret to the address inside the NAS so nothing else on it
can pretend to be you, and requests from other sites are refused, your own public apps included. `deploy.sh` stops if
the port is open through Funnel.

**Google** (`core/google.py`) needs a project of your own; Settings, Accounts has the steps. It asks for full Drive
access because trashing needs it. If Google refuses the private address, "Connect by pasting instead" goes through
`localhost`. The keys are in `~/.attic/attic.db`: treat that folder like a password.

**Notifications** (`core/notify.py`, `core/push.py`) come from the NAS through the phone's own push service, encrypted.
Each is sent once, and waits out the quiet hours. Tapping one only opens a screen.

**File tools** (`core/tools.py`, `tools/`). LibreOffice, ffmpeg, Ghostscript and the rest aren't on the NAS, so they're
in a container, `attic-tools`, that `deploy.sh` starts last (`tools/start.sh`). The first build downloads about 650 MB
and takes 2.5 GB. After that it's built or restarted only when `tools/` changes. Files come from anywhere, so the box
gets no network, no root, half the memory at most, and two folders: files to read, and jobs to write
(`~/.attic/work`). Attic checks what comes out as if a stranger had sent it. One slow job at a time.

- What comes out is a new file, kept for a day unless you save it. The file you gave it is never written to.
- Swapping a Drive file for a smaller one asks first, like a move. The original goes to the NAS and is checked, then
  the smaller one goes under the same link. Putting it back does the reverse.
- "Share" on Android lists Attic once it's on the home screen. If it doesn't, remove it from there and add it again.
- PDF to Word is good with plain text and rough with columns. A scan comes out as text only.
- Passwords are never saved: one is in the job's folder while it runs, and goes with it.
- Stuck? `sudo docker logs attic-tools`. To start over: `sudo docker rm -f attic-tools`, then deploy.

Not here yet: server tools, and importing Google Photos from Takeout. Google doesn't let an app move
photos that are already there, and gives Photos and Gmail as one figure.

**Tests:** `python3 -m pytest attic/tests`. `test_box.py` puts real files through the real container, and is skipped
where there isn't one. `tests/pretend.py` is a pretend Google that drops lines, spoils
downloads, and changes files half way. Whatever it does, the original has to still be in Drive.
