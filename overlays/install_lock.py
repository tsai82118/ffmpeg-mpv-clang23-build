"""Time the shared prefix lock without passing its descriptor to children."""

import os
import subprocess
import sys
import time
from contextlib import contextmanager


@contextmanager
def timed_lock(path, package):
    import fcntl

    trace = os.environ.get("CI_THINLTO_TRACE")
    with open(path, "a") as lock:
        start = time.monotonic()
        fcntl.flock(lock, fcntl.LOCK_EX)
        acquired = time.monotonic()
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
            end = time.monotonic()
            if trace:
                try:
                    with open(trace, "a", encoding="ascii") as stream:
                        print(f"install {package} {acquired - start:.6f} {end - acquired:.6f}", file=stream)
                        if os.environ.get("CI_STAGE_ID"):
                            print("stage-wait", os.environ["CI_STAGE_ID"], f"{acquired - start:.6f}", file=stream)
                except (OSError, UnicodeError):
                    pass


if __name__ == "__main__":
    path, package, *command = sys.argv[1:]
    with timed_lock(path, package):
        # Only the lock descriptor must stay private, as with flock -o.
        rc = subprocess.call(command, close_fds=False)
    sys.exit(rc if rc >= 0 else 128 - rc)
