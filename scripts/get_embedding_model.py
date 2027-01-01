"""Download the sentence-embedding model the router uses. About 135 MB, done once.

    uv run python -m scripts.get_embedding_model

The version is fixed and every file's checksum is checked, here and again when the app loads it.
"""

import hashlib
import os
import sys

import httpx

from app.routing.embedding import FILES, FOLDER, REVISION, SOURCE, sha256


def download(name: str, checksum: str) -> None:
    target = FOLDER / name
    if target.exists() and sha256(target) == checksum:
        print(f"{name}: already here")
        return
    remote = f"onnx/{name}" if name.endswith(".onnx") else name
    partial = target.with_suffix(".partial")
    digest = hashlib.sha256()
    url = f"{SOURCE}/resolve/{REVISION}/{remote}"
    with (
        httpx.stream("GET", url, follow_redirects=True, timeout=60) as response,
        partial.open("wb") as file,
    ):
        response.raise_for_status()
        for chunk in response.iter_bytes(1 << 20):
            file.write(chunk)
            digest.update(chunk)
    if digest.hexdigest() != checksum:
        partial.unlink()
        sys.exit(f"{name}: wrong checksum, so it was not kept")
    os.replace(partial, target)
    print(f"{name}: saved")


def main() -> None:
    FOLDER.mkdir(parents=True, exist_ok=True)
    for name, checksum in FILES.items():
        download(name, checksum)


if __name__ == "__main__":
    main()
