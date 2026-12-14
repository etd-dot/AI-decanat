"""Install the pinned Windows Rhubarb recognizer beside the 2D app."""

from __future__ import annotations

import argparse
import json
import shutil
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

from decanat.speech import file_sha256

if __package__:
    from .install_models import download, verify
else:
    from install_models import download, verify

VERSION = "1.14.0"
RELEASE = f"Rhubarb-Lip-Sync-{VERSION}-Windows"
URL = f"https://github.com/DanielSWolf/rhubarb-lip-sync/releases/download/v{VERSION}/{RELEASE}.zip"
ARCHIVE_SHA256 = "62fa416a8d5e382a3828ee4bef358ce520d0b4cabdeaea75a7ac266d098d1fe3"
APP_FILES = {"rhubarb.exe", "LICENSE.md"}


def verify_runtime(root: Path) -> dict:
    record = json.loads((root / "runtime.json").read_text(encoding="utf-8"))
    if record["archive_sha256"] != ARCHIVE_SHA256 or record["version"] != VERSION:
        raise ValueError("Unexpected Rhubarb release")
    files = record["files"]
    if not APP_FILES <= files.keys() or "res/sphinx/en-us-phone.lm.bin" not in files:
        raise ValueError("Incomplete Rhubarb runtime")
    for name, digest in files.items():
        file = (root / name).resolve()
        if not file.is_relative_to(root.resolve()):
            raise ValueError("Invalid Rhubarb resource path")
        verify(file, digest)
    return record


def install(output: Path, archive: Path | None) -> dict:
    if output.exists():
        return verify_runtime(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".rhubarb-") as directory:
        stage = Path(directory)
        if archive is None:
            archive = stage / f"{RELEASE}.zip"
            download(URL, archive, ARCHIVE_SHA256)
        else:
            verify(archive, ARCHIVE_SHA256)

        payload = stage / "runtime"
        files = {}
        with zipfile.ZipFile(archive) as release:
            for entry in release.infolist():
                parts = PurePosixPath(entry.filename)
                if entry.is_dir() or parts.parts[0] != RELEASE:
                    continue
                relative = PurePosixPath(*parts.parts[1:])
                if relative.as_posix() not in APP_FILES and relative.parts[0] != "res":
                    continue
                file = (payload / relative).resolve()
                if not file.is_relative_to(payload):
                    raise ValueError("Invalid path in Rhubarb release")
                file.parent.mkdir(parents=True, exist_ok=True)
                with release.open(entry) as source, file.open("wb") as target:
                    shutil.copyfileobj(source, target)
                files[relative.as_posix()] = file_sha256(file)
        (payload / "runtime.json").write_text(json.dumps({
            "version": VERSION, "url": URL, "archive_sha256": ARCHIVE_SHA256, "files": files,
        }, indent=2) + "\n", encoding="utf-8")
        record = verify_runtime(payload)
        payload.rename(output)
        return record


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--archive", type=Path)
    args = parser.parse_args()
    result = install(args.output.resolve(), args.archive)
    print(f"Rhubarb {result['version']} installed in {args.output}")
