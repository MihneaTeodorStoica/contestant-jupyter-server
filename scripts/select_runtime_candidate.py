"""Find an immutable release tag or reuse a commit-specific tested candidate."""

import sys
import time

from scripts.promote_runtime_aliases import DIGEST, digest_of


def select(exact, candidate):
    if digest_of(exact) is not None:
        return exact, False
    if digest_of(candidate) is not None:
        return candidate, False
    return candidate, True


def verify(ref, expected, attempts=6):
    if not DIGEST.fullmatch(expected):
        raise ValueError(f"Invalid digest: {expected}")
    for attempt in range(attempts):
        actual = digest_of(ref)
        if actual == expected:
            return
        if actual is not None:
            raise ValueError(f"{ref}: expected {expected}, found {actual}")
        if attempt + 1 < attempts:
            time.sleep(5)
    raise RuntimeError(f"Manifest still unavailable: {ref}")


if __name__ == "__main__":
    if sys.argv[1] == "--verify":
        verify(*sys.argv[2:])
    else:
        ref, build = select(*sys.argv[1:])
        print(ref, str(build).lower())
