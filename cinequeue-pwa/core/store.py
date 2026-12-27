"""Small JSON files on disk, written atomically."""

import json
import os
import threading

_lock = threading.Lock()


def read_json(path, default):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return default
    except (OSError, ValueError):
        # Unreadable is not the same as empty: set the file aside so the next
        # save can't overwrite something that might still be recoverable.
        try:
            os.replace(path, f"{path}.corrupt")
        except OSError:
            pass
        return default
    return data if isinstance(data, type(default)) else default


def write_json(path, data):
    with _lock:
        tmp = f"{path}.tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
