"""Build a smaller diagnostic initramfs for colcrt and script/options only."""
import argparse
import gzip
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import stat


SOURCE = "d97bf2ecefde86e56129ca8e305a35d788684b5079be004c2335b02f17136a0c"
# The second gzip member of this exact input contains the init and blank.gz overlay.
OVERLAY_BYTES = 10802
TREE = "tmp/testonly/"
LIB = "usr/lib/x86_64-linux-gnu/"
# Only single-link regular files from these paths in the pinned first archive.
# Keep all tests, fixtures, .libs, Makefile, locales, shared commands and symlinks.
OMIT_PREFIXES = (
    *(TREE + name + "/" for name in ("po", "po-man", "autom4te.cache", "Documentation", "m4", ".pc")),
    *(TREE + "test_" + name + "_" for name in ("fdisk", "mount", "blkid", "mkfs")),
    "usr/lib/python3.13/", "usr/share/perl/",
    *(LIB + name + "/" for name in ("perl", "ruby", "gprofng", "ldscripts", "systemd")),
)
OMIT_FILES = {
    *(TREE + name for name in ("configure", "configure~", "config.log", "Makefile.in")),
    *("usr/bin/" + name for name in (
        "restic", "perror", "my_print_defaults", "resolve_stack_dump", "replace", "vim.basic",
        "scalar", "sqv", "bison", "flex", "troff", "innotop", "python3.13", "gprofng-display-html")),
    "usr/sbin/nginx",
}


def records(raw):
    """Read both newc members without unpacking guest paths onto the host."""
    with gzip.GzipFile(fileobj=raw, mode="rb") as stream:
        for part in range(2):
            while True:
                header = stream.read(110)
                if len(header) != 110 or header[:6] != b"070701":
                    raise ValueError("Invalid newc header")
                fields = [int(header[i:i+8], 16) for i in range(6, 110, 8)]
                mode, links, size, length = fields[1], fields[4], fields[6], fields[11]
                if not 1 <= length <= 4096 or size > 32 * 1024**2:
                    raise ValueError("Unexpected newc extent")
                name = stream.read(length + (-(110 + length) % 4))
                if len(name) < length or name[length-1] != 0:
                    raise ValueError("Invalid newc name")
                path = name[:length-1].decode().removeprefix("./")
                data = stream.read(size + (-size % 4))
                if len(data) < size:
                    raise ValueError("Short newc payload")
                yield part, path, mode, links, header + name + data
                if path == "TRAILER!!!":
                    break
            padding = -stream.tell() % 512
            if stream.read(padding) != bytes(padding):
                raise ValueError("Invalid newc padding")
        if stream.read(1):
            raise ValueError("Extra data after overlay")


def build(source, output):
    if file_digest(source, "sha256").hexdigest() != SOURCE:
        raise ValueError("Wrong corrected.cpio.gz")
    source.seek(-OVERLAY_BYTES, os.SEEK_END)
    overlay = source.read()
    if not overlay.startswith(b"\x1f\x8b\x08"):
        raise ValueError("Missing overlay")
    source.seek(0)
    expected = sha256()
    omitted = 0
    removed = 0
    with gzip.GzipFile(filename="", fileobj=output, mode="wb", compresslevel=6, mtime=0) as packed:
        for part, path, mode, links, record in records(source):
            if (part == 0 and stat.S_ISREG(mode) and links == 1
                    and (path in OMIT_FILES or path.startswith(OMIT_PREFIXES))):
                omitted += 1
                removed += len(record)
                continue
            expected.update(record)
            if part == 0:
                packed.write(record)
        packed.write(bytes(-packed.tell() % 512))
    output.write(bytes(-output.tell() % 4))
    output.write(overlay)
    output.flush()
    os.fsync(output.fileno())
    size = output.tell()
    output.seek(0)
    actual = sha256()
    counts = [0, 0]
    for part, path, _, _, record in records(output):
        actual.update(record)
        counts[part] += int(path != "TRAILER!!!")
    if actual.digest() != expected.digest() or counts != [13783 - omitted, 2]:
        raise ValueError("Retained newc records differ")
    output.seek(0)
    return dict(source=SOURCE, sha256=file_digest(output, "sha256").hexdigest(), bytes=size,
                retained=counts, omitted=omitted, removed_newc_bytes=removed, read_back=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    target = args.directory / "smaller.cpio.gz"
    with (args.directory / "corrected.cpio.gz").open("rb") as source, target.open("x+b") as output:
        try:
            result = build(source, output)
        except BaseException:
            target.unlink()
            raise
    print(json.dumps(result, sort_keys=True))
