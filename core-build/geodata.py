#!/usr/bin/env python3
"""Prepare checksum-verified Geo databases before Gradle builds the smoke app."""
import hashlib
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

FILES = ("geoip.metadb", "geosite.dat")


def verify(directory, name):
    checksum = (directory / f"{name}.sha256sum").read_text(encoding="ascii").split()
    if (len(checksum) != 2 or not re.fullmatch(r"[0-9a-fA-F]{64}", checksum[0])
            or checksum[1].removeprefix("*") != name):
        raise ValueError(f"Invalid Geo checksum file: {name}")
    data = (directory / name).read_bytes()
    if len(data) <= 1_000_000 or hashlib.sha256(data).hexdigest() != checksum[0].lower():
        raise ValueError(f"Geo database checksum or size mismatch: {name}")


def download_geodata(assets):
    with tempfile.TemporaryDirectory(prefix="mihomet-geodata-") as temporary:
        directory = Path(temporary)
        # Resolve fresh release asset URLs before Gradle starts its downloads.
        command = ["gh", "release", "download", "latest", "--repo", "MetaCubeX/meta-rules-dat",
                   "--dir", str(directory), "--clobber"]
        for name in FILES:
            command.extend(["--pattern", name, "--pattern", f"{name}.sha256sum"])
        for attempt in range(3):
            try:
                subprocess.run(command, check=True, capture_output=True, text=True, timeout=180)
                break
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
                if attempt == 2:
                    raise RuntimeError("Geo database download failed after three attempts") from error
                time.sleep(2 ** attempt)
        for name in FILES:
            verify(directory, name)
        assets.mkdir(parents=True, exist_ok=True)
        for name in FILES:
            shutil.copyfile(directory / name, assets / name)


if __name__ == "__main__":
    download_geodata(Path(sys.argv[1]))
