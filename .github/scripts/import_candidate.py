"""Import only the exact, approved synthetic candidate ZIP. No code execution."""
from pathlib import Path, PurePosixPath
import hashlib
import stat
import zipfile

ARCHIVE = Path("SAURES-CRM-Qualification-Package.zip")
EXPECTED = "5c33f64f2d97bd5f4a2a47a832be519673956b7da80248eb155d22a1c3c8aa3d"
assert hashlib.sha256(ARCHIVE.read_bytes()).hexdigest() == EXPECTED, "Unexpected archive SHA-256"
root = Path.cwd().resolve()
with zipfile.ZipFile(ARCHIVE) as z:
    assert z.testzip() is None, "ZIP CRC failure"
    assert len(z.infolist()) == 478, "Unexpected archive inventory"
    seen = set()
    entries = []
    for info in z.infolist():
        p = PurePosixPath(info.filename)
        assert not info.is_dir() and len(p.parts) > 1 and p.parts[0] == "SAURES-CRM"
        rel = PurePosixPath(*p.parts[1:])
        assert not any(part in ("..", ".", ".git") for part in rel.parts)
        assert "\\" not in str(rel) and not stat.S_ISLNK(info.external_attr >> 16)
        assert str(rel).casefold() not in seen, "Duplicate path"
        seen.add(str(rel).casefold())
        target = root.joinpath(*rel.parts)
        assert target.resolve().is_relative_to(root)
        data = z.read(info)
        if str(rel).startswith(".github/workflows/"):
            assert target.is_file() and target.read_bytes() == data, f"Workflow mismatch: {rel}"
        else:
            entries.append((target, data))
    for target, data in entries:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
print("Imported 478 verified files, including five preinstalled workflow definitions.")
