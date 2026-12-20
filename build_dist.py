"""Zero-dependency PEP 427 wheel (.whl) and PEP 625 sdist (.tar.gz) builder for periastra-coolops."""

from __future__ import annotations

import base64
import hashlib
import io
import os
from pathlib import Path
import tarfile
import zipfile

ROOT = Path(__file__).resolve().parent
PKG = "periastra_coolops"
DIST_NAME = "periastra_coolops"
VERSION = "1.2.0"
DIST_DIR = ROOT / "dist"


def _metadata_text() -> str:
    readme = (ROOT / "README.md").read_text("utf-8")
    return (
        "Metadata-Version: 2.1\n"
        f"Name: periastra-coolops\n"
        f"Version: {VERSION}\n"
        "Summary: Zero-dependency, fail-closed liquid-cooling digital twin, read-only Modbus/Redfish adapters, multi-channel fault diagnosis, CBF safety filter, Stage 3 shadow daemon, and verified OT supervisory runtime for AI data centers.\n"
        "Home-page: https://www.swapnilsingh.co.in/coolops.html\n"
        "Author: Swapnil Kumar Singh\n"
        "Author-email: swapnil@swapnilsingh.co.in\n"
        "License: Apache-2.0\n"
        "Project-URL: Documentation, https://www.swapnilsingh.co.in/coolops.html#terminal-stage\n"
        "Project-URL: Repository, https://github.com/swapnilsingh018/periastra-coolops\n"
        "Requires-Python: >=3.10\n"
        "Description-Content-Type: text/markdown\n"
        "Classifier: Development Status :: 5 - Production/Stable\n"
        "Classifier: Intended Audience :: Science/Research\n"
        "Classifier: License :: OSI Approved :: Apache Software License\n"
        "Classifier: Operating System :: OS Independent\n"
        "Classifier: Programming Language :: Python :: 3\n"
        "Classifier: Topic :: Scientific/Engineering :: Physics\n"
        "\n"
        + readme
    )


def _record_row(arcname: str, data: bytes) -> str:
    digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode("ascii")
    return f"{arcname},sha256={digest},{len(data)}\n"


def build_wheel() -> Path:
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    whl_path = DIST_DIR / f"{DIST_NAME}-{VERSION}-py3-none-any.whl"
    dist_info = f"{DIST_NAME}-{VERSION}.dist-info"
    records: list[str] = []

    with zipfile.ZipFile(whl_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for py_file in sorted((ROOT / PKG).glob("*.py")):
            arc = f"{PKG}/{py_file.name}"
            data = py_file.read_bytes()
            zf.writestr(arc, data)
            records.append(_record_row(arc, data))

        meta_bytes = _metadata_text().encode("utf-8")
        zf.writestr(f"{dist_info}/METADATA", meta_bytes)
        records.append(_record_row(f"{dist_info}/METADATA", meta_bytes))

        wheel_bytes = (
            "Wheel-Version: 1.0\n"
            "Generator: periastra-build-dist 1.0\n"
            "Root-Is-Purelib: true\n"
            "Tag: py3-none-any\n"
        ).encode("utf-8")
        zf.writestr(f"{dist_info}/WHEEL", wheel_bytes)
        records.append(_record_row(f"{dist_info}/WHEEL", wheel_bytes))

        ep_bytes = "[console_scripts]\nperiastra-coolops = periastra_coolops.cli:main\n".encode("utf-8")
        zf.writestr(f"{dist_info}/entry_points.txt", ep_bytes)
        records.append(_record_row(f"{dist_info}/entry_points.txt", ep_bytes))

        records.append(f"{dist_info}/RECORD,,\n")
        zf.writestr(f"{dist_info}/RECORD", "".join(records).encode("utf-8"))
    return whl_path


def build_sdist() -> Path:
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    tar_path = DIST_DIR / f"{DIST_NAME}-{VERSION}.tar.gz"
    top = f"{DIST_NAME}-{VERSION}"
    with tarfile.open(tar_path, "w:gz") as tf:
        def _add_bytes(arc: str, data: bytes) -> None:
            ti = tarfile.TarInfo(name=arc)
            ti.size = len(data)
            ti.mode = 0o644
            tf.addfile(ti, io.BytesIO(data))

        _add_bytes(f"{top}/PKG-INFO", _metadata_text().encode("utf-8"))
        for fname in ("pyproject.toml", "README.md"):
            _add_bytes(f"{top}/{fname}", (ROOT / fname).read_bytes())
        for sub in (PKG, "tests"):
            for py_file in sorted((ROOT / sub).glob("*.py")):
                _add_bytes(f"{top}/{sub}/{py_file.name}", py_file.read_bytes())
    return tar_path


def main() -> None:
    whl = build_wheel()
    sdist = build_sdist()
    print(f"Built wheel: {whl.name} ({whl.stat().st_size} bytes)")
    print(f"Built sdist: {sdist.name} ({sdist.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
