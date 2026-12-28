"""Putting a finished file in the place of an old one, also while another part of the app is just reading that one.

Windows refuses to replace a file that anyone has open ("Access is denied"), even for the few milliseconds a read takes.
Standard library only.
"""
import os
import time


def patient(do, seconds: float = 2.0):
    """Run `do`, again while Windows says the file is in use, for at most this long."""
    end = time.monotonic() + seconds
    while True:
        try:
            return do()
        except PermissionError:
            if time.monotonic() >= end:
                raise
            time.sleep(0.02)


def replace(new, old) -> None:
    patient(lambda: os.replace(new, old))


def write_json(path, data) -> None:
    """Write JSON next to the file, then put it in its place, so a reader never sees half of it."""
    import json
    from pathlib import Path
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    replace(tmp, path)
