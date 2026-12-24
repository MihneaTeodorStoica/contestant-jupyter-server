"""Publish already tested image digests without rolling mutable aliases back."""

import re
import subprocess
import sys
from dataclasses import dataclass

SEMVER = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
SOURCE = "https://github.com/MihneaTeodorStoica/contestant-jupyter-server"


def version_tuple(version):
    if not SEMVER.fullmatch(version):
        raise ValueError(f"Not a stable semantic version: {version!r}")
    return tuple(map(int, version.split(".")))


def digest_of(ref):
    result = subprocess.run(
        ["docker", "buildx", "imagetools", "inspect", ref,
         "--format", "{{.Manifest.Digest}}"],
        capture_output=True, text=True,
    )
    if result.returncode:
        # Never treat auth, transport, or arbitrary inspect failures as missing.
        if re.search(r"manifest unknown", result.stderr, re.I) or re.search(
            re.escape(ref) + r": not found\s*$", result.stderr, re.I
        ):
            return None
        raise RuntimeError(f"Cannot inspect {ref}: {result.stderr.strip()}")
    digest = result.stdout.strip()
    if not DIGEST.fullmatch(digest):
        raise ValueError(f"Invalid digest for {ref}: {digest!r}")
    return digest


def label_of(ref, name):
    return subprocess.check_output(
        ["docker", "buildx", "imagetools", "inspect", ref,
         "--format", '{{ index .Image.Config.Labels "' + name + '" }}'],
        text=True,
    ).strip()


@dataclass(frozen=True)
class Existing:
    digest: str
    version: str


@dataclass(frozen=True)
class Change:
    ref: str
    previous: str | None
    target: str


def plan_alias(alias, version, current, desired):
    """Plan a paired alias update; refuse wrong-series or asymmetric rollback."""
    requested = version_tuple(version)
    if alias != "stable" and alias != version.rsplit(".", 1)[0]:
        raise ValueError(f"Invalid release alias: {alias}")
    for existing, digest in zip(current, desired, strict=True):
        if existing is None:
            continue
        actual = version_tuple(existing.version)
        if alias != "stable" and actual[:2] != requested[:2]:
            raise ValueError(f"{alias} points outside its minor series: {existing.version}")
        if actual == requested and existing.digest != digest:
            raise ValueError(f"{alias} already represents {version} with a different digest")
    newer = [entry for entry in current if entry and version_tuple(entry.version) > requested]
    if newer:
        if len(newer) != len(current) or len({entry.version for entry in newer}) != 1:
            raise ValueError(f"{alias} is inconsistent across the two images; repair manually")
        return [entry.digest for entry in newer]
    return desired


def inspect_existing(image, alias):
    digest = digest_of(f"{image}:{alias}")
    if digest is None:
        return None
    ref = f"{image}@{digest}"
    if label_of(ref, "org.opencontainers.image.source") != SOURCE:
        raise ValueError(f"Unexpected image source: {ref}")
    return Existing(digest, label_of(ref, "org.opencontainers.image.version"))


def publish(version, pairs):
    version_tuple(version)
    minor = version.rsplit(".", 1)[0]
    changes = []
    desired = [digest for _, digest in pairs]
    for image, digest in pairs:
        if not DIGEST.fullmatch(digest):
            raise ValueError(f"Invalid tested digest: {digest}")
        ref = f"{image}@{digest}"
        if label_of(ref, "org.opencontainers.image.source") != SOURCE:
            raise ValueError(f"Unexpected image source: {ref}")
        if label_of(ref, "org.opencontainers.image.version") != version:
            raise ValueError(f"Incorrect image version: {ref}")
        exact = f"{image}:{version}"
        current = digest_of(exact)
        if current not in (None, digest):
            raise ValueError(f"Refusing to overwrite immutable exact tag {exact}")
        changes.append(Change(exact, current, digest))
    for alias in (minor, "stable"):
        current = [inspect_existing(image, alias) for image, _ in pairs]
        targets = plan_alias(alias, version, current, desired)
        for (image, _), existing, target in zip(pairs, current, targets, strict=True):
            changes.append(Change(f"{image}:{alias}", existing.digest if existing else None, target))

    # Preflight the entire pair before writing anything. A second check catches
    # most manual concurrent edits; the workflow also serializes releases.
    for change in changes:
        if digest_of(change.ref) != change.previous:
            raise RuntimeError(f"Tag changed during preflight: {change.ref}")
        if change.previous != change.target:
            image = change.ref.rsplit(":", 1)[0]
            subprocess.run(
                ["docker", "buildx", "imagetools", "create", "--prefer-index=false",
                 "--tag", change.ref, f"{image}@{change.target}"],
                stdout=sys.stderr, check=True,
            )
        if digest_of(change.ref) != change.target:
            raise RuntimeError(f"Tag verification failed: {change.ref}")
    for change in changes:
        print(f"{change.ref}\t{change.target}")


if __name__ == "__main__":
    version, notebook, notebook_digest, proxy, proxy_digest = sys.argv[1:]
    publish(version, [(notebook, notebook_digest), (proxy, proxy_digest)])
