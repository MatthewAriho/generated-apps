"""Forgot the code for your health data? Run this on the NAS, in this folder: python3 set_code.py
Your readings stay. Every phone has to type the new code."""
from getpass import getpass

from core import lock
from core.store import Store

if __name__ == "__main__":
    code = getpass("New code (it won't show as you type): ").strip()
    if len(code) < 6:
        raise SystemExit("Use at least 6 numbers or letters. Nothing was changed.")
    if code != getpass("Once more: ").strip():
        raise SystemExit("Those were different. Nothing was changed.")
    lock.replace(Store(), code)
    print("Done. Open Stride and type the new code.")
