"""Exclusive OS lock for one active runtime per SQLite path."""
import os
from contextlib import contextmanager
from pathlib import Path

@contextmanager
def single_instance(database):
    path = Path(database + ".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        handle.seek(0, 2)
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise RuntimeError("ScalpWatch sudah berjalan untuk database ini.") from None
        # Closing releases OS lock even after a process crash.
        yield

