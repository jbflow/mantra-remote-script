#!/usr/bin/env python3
"""Build the Remote Script release package.

The zip has one top-level folder, Mantra/, holding the runtime modules and handlers/. Only .py files
outside tests/, scripts/, docs/, dist/ and hidden or cache folders are included. A .sha256 file in
sha256sum format sits beside the zip.

Usage:
    python scripts/package_remote_script.py [--out-dir dist]
    python scripts/package_remote_script.py --print-version
    python scripts/package_remote_script.py --check-channel {dev,main}
"""
import argparse
import ast
import hashlib
import os
import re
import sys
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PACKAGE_FOLDER = "Mantra"
EXCLUDED_DIRS = {"tests", "scripts", "docs", "dist", "__pycache__"}
# Licence texts of the vendored packages under vendor/ ship with them.
VENDOR_LICENSE_FILES = {"COPYING", "LICENSE.txt"}
# Fixed timestamp (the earliest zip allows) so the same source always produces the same bytes.
FIXED_TIMESTAMP = (1980, 1, 1, 0, 0, 0)
CHANNELS = ("dev", "main")
# SemVer 2.0.0 core and prerelease, without build metadata.
SEMVER_PATTERN = re.compile(
    r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-((?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*)(?:\.(?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*))*))?"
)


def read_version(root=REPO_ROOT):
    tree = ast.parse((root / "version.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "__version__" for target in node.targets
        ):
            return ast.literal_eval(node.value)
    raise SystemExit("__version__ not found in version.py")


def release_is_prerelease(version, channel):
    """Return True for a prerelease on the dev channel, False for a stable release on main.

    Raises ValueError for a version that is not SemVer, an unknown channel, or a version that
    does not match its channel: dev takes any prerelease, main takes only X.Y.Z.
    """
    if channel not in CHANNELS:
        raise ValueError(f"unknown release channel {channel!r}; expected one of {', '.join(CHANNELS)}")
    match = SEMVER_PATTERN.fullmatch(version)
    if match is None:
        raise ValueError(f"version {version!r} is not a SemVer string such as 0.5.0-beta or 0.5.0")
    is_prerelease = match.group(4) is not None
    if channel == "dev" and not is_prerelease:
        raise ValueError(f"the dev branch publishes prereleases only; {version} has no prerelease suffix")
    if channel == "main" and is_prerelease:
        raise ValueError(f"the main branch publishes stable X.Y.Z only; {version} has a prerelease suffix")
    return is_prerelease


def runtime_files(root=REPO_ROOT):
    files = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDED_DIRS and not d.startswith("."))
        for name in filenames:
            rel = Path(dirpath, name).relative_to(root)
            if rel.suffix == ".py" or (rel.parts[0] == "vendor" and name in VENDOR_LICENSE_FILES):
                files.append(rel)
    return sorted(files)


def normalize_line_endings(data):
    # Checkouts on Windows or with core.autocrlf can carry CRLF; the release must not depend on that.
    return data.replace(b"\r\n", b"\n")


def sha256_of(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_package(out_dir, root=REPO_ROOT):
    version = read_version(root)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    zip_path = out_dir / f"mantra-remote-script-{version}.zip"
    with zipfile.ZipFile(zip_path, "w") as archive:
        for rel in runtime_files(root):
            info = zipfile.ZipInfo(f"{PACKAGE_FOLDER}/{rel.as_posix()}", date_time=FIXED_TIMESTAMP)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, normalize_line_endings((root / rel).read_bytes()))
    sha_path = zip_path.with_name(zip_path.name + ".sha256")
    sha_path.write_text(f"{sha256_of(zip_path)}  {zip_path.name}\n", encoding="utf-8")
    return zip_path, sha_path


def main(argv=None):
    parser = argparse.ArgumentParser(description="Build the Mantra Remote Script release zip.")
    parser.add_argument("--out-dir", type=Path, default=REPO_ROOT / "dist")
    parser.add_argument("--print-version", action="store_true", help="print __version__ and exit")
    parser.add_argument(
        "--check-channel",
        choices=CHANNELS,
        help="exit non-zero if __version__ does not suit the branch; print true for a prerelease, false for stable",
    )
    args = parser.parse_args(argv)
    if args.print_version:
        print(read_version())
        return 0
    if args.check_channel:
        try:
            is_prerelease = release_is_prerelease(read_version(), args.check_channel)
        except ValueError as error:
            print(f"Release channel check failed: {error}", file=sys.stderr)
            return 1
        print("true" if is_prerelease else "false")
        return 0
    zip_path, sha_path = build_package(args.out_dir)
    print(zip_path)
    print(sha_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
