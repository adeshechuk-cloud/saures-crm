"""Prepare the isolated Linux x86_64 PyAV/FFmpeg cache from pinned sources."""
import hashlib
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from urllib.request import urlretrieve

ROOT = Path(__file__).resolve().parent
CACHE = ROOT / ".runtime" / "media"
SOURCES = (
    "https://ffmpeg.org/releases/ffmpeg-9.1.tar.xz",
    "https://files.pythonhosted.org/packages/63/8f/2fde0455ca6da60fbb9a6f0e0d6b90f969ebd017207ffe83f4b5991513aa/av-19.1.0.tar.gz",
    "https://files.pythonhosted.org/packages/27/c1/b51acd1bb1f807c6a8b7ac3b2f1cd9b65bdea8a54daa4423e4bd4060c66d/cython-3.3.2-py3-none-any.whl",
    "https://files.pythonhosted.org/packages/9d/76/f789f7a86709c6b087c5a2f52f911838cad707cc613162401badc665acfe/setuptools-82.0.1-py3-none-any.whl",
)


def stage(out, target):
    entries = []
    for source in sorted(out.rglob("*")):
        if source.is_dir():
            continue
        name = source.relative_to(out)
        if name.parts[0] == "lib" and not re.fullmatch(r"lib\w+\.so\.\d+", source.name):
            continue
        if not source.resolve().is_relative_to(out.resolve()):
            raise SystemExit(f"Unexpected link: {name}")
        dest = target / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, dest)
        entries.append(f"{hashlib.sha256(dest.read_bytes()).hexdigest()} {name.as_posix()}")
    return sorted(entries)


def main():
    CACHE.mkdir(parents=True, exist_ok=True)
    target = CACHE / "runtime"
    if target.exists():
        raise SystemExit("Media cache already exists")
    with tempfile.TemporaryDirectory(dir=CACHE) as folder:
        root = Path(folder)
        context = root / "sources"
        context.mkdir()
        shutil.copyfile(ROOT / "media.Dockerfile", context / "Dockerfile")
        for url in SOURCES:
            name = url.rsplit("/", 1)[-1]
            if (CACHE / name).is_file():
                shutil.copyfile(CACHE / name, context / name)
            else:
                urlretrieve(url, context / name)
        out = root / "out"
        subprocess.run(["docker", "build", "--platform", "linux/amd64", "--network", "none",
                        "--pull=false", "--output", f"type=local,dest={out}", str(context)], check=True)
        entries = stage(out, root / "runtime")
        if entries != sorted((ROOT / "media.lock").read_text().splitlines()):
            candidate = CACHE / "candidate"
            if candidate.exists():
                raise SystemExit("Previous candidate exists. Review it before rebuilding.")
            (root / "media.lock").write_text("\n".join(entries) + "\n")
            (root / "runtime").rename(candidate)
            (root / "media.lock").rename(candidate / "media.lock")
            raise SystemExit(f"Build differs from media.lock. Review the candidate in {candidate}.")
        (root / "runtime").rename(target)


if __name__ == "__main__":
    main()
