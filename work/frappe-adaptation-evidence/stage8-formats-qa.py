"""In-memory attachment QA. No site, external connections, or persistent files."""
from base64 import b64decode, b64encode
import json
from io import BytesIO
from itertools import combinations
import select
import subprocess
import sys
from time import monotonic
import wave
from zlib import crc32

import frappe
from PIL import Image
from saures_crm import messenger_files as files

# The two tables in stage8-files-security.md, in their original order.
SAMPLES = (
    ("pdf", b"%PDF-"),
    ("mp4", b"1234ftyp"),
    ("webm", bytes.fromhex("1a45dfa3")),
    ("mp3", b"ID3"),
    ("wav", b"RIFF0000WAVE"),
    ("ogg", b"OggS"),
    ("pdf", b"%PDF-1.7\nstartxref\n0\n%%EOF"),
    ("mp3", b"ID3" + bytes(125)),
    ("mp4", bytes.fromhex("0000000c") + b"ftypmoovmdat"),
    ("webm", bytes.fromhex("1a45dfa3") + b"webm" + bytes.fromhex("18538067")),
    ("ogg", b"OggS" + bytes(22) + b"\x01\x00"),
)
MIME = {"pdf": "application/pdf", "mp3": "audio/mpeg", "ogg": "audio/ogg",
        "mp4": "video/mp4", "webm": "video/webm", "wav": "audio/wav",
        "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "txt": "text/plain"}
FAILURES = []
SKIPPED = []
TIMINGS = []


def check(label, ext, raw, valid=False):
    name = "sample." + ext
    encoded = b64encode(raw).decode("ascii")
    for method, value in ((files.validate, raw), (files.outgoing, encoded)):
        start = monotonic()
        try:
            result = method(name, value)
        except frappe.ValidationError as exc:
            cause = exc.__context__
            if ext != "txt" and not (
                    isinstance(cause, subprocess.CalledProcessError) and cause.returncode == 1):
                FAILURES.append((label, method.__name__, "decoder failure", type(cause).__name__))
            if valid:
                FAILURES.append((label, method.__name__, "rejected"))
        except Exception as exc:
            FAILURES.append((label, method.__name__, type(exc).__name__))
        else:
            if not valid:
                FAILURES.append((label, method.__name__, "accepted"))
            elif result != (name, raw, MIME[ext]):
                FAILURES.append((label, method.__name__, "incorrect result"))
        TIMINGS.append(monotonic() - start)
        if len(TIMINGS) % 40 == 0:
            print("Completed", len(TIMINGS), "failures", len(FAILURES), flush=True)


def basic():
    result = {"txt": "Синтетический текст\n".encode()}
    for ext, fmt in (("png", "PNG"), ("jpg", "JPEG")):
        output = BytesIO()
        Image.new("RGB", (16, 16), "blue").save(output, format=fmt)
        result[ext] = output.getvalue()
    result["jpeg"] = result["jpg"]
    output = BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setparams((1, 2, 8000, 0, "NONE", ""))
        audio.writeframes(bytes(1600))
    result["wav"] = output.getvalue()
    return result


def pdf():
    from pypdf import PdfReader, PdfWriter

    output = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.write(output)
    raw = output.getvalue()
    assert len(PdfReader(BytesIO(raw), strict=True).pages) == 1
    return raw


def media(av, ext, codec):
    output = BytesIO()
    audio = ext in ("mp3", "ogg")
    with av.open(output, mode="w", format=ext) as container:
        stream = container.add_stream(codec, rate=48000 if audio else 10)
        if not audio:
            stream.codec_context.width = stream.codec_context.height = 32
            stream.codec_context.pix_fmt = "yuv420p"
        for _ in range(6):
            if audio:
                frame = av.AudioFrame(format="s16", layout="stereo", samples=1152)
                frame.sample_rate = 48000
            else:
                frame = av.VideoFrame(32, 32, "yuv420p")
            for plane in frame.planes:
                plane.update(bytes(plane.buffer_size))
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode(None):
            container.mux(packet)
    raw = output.getvalue()
    with av.open(BytesIO(raw)) as reader:
        assert next(reader.decode(), None) is not None
    return raw


def fixtures(encoded=None):
    samples = basic()
    try:
        samples["pdf"] = pdf()
    except ImportError:
        SKIPPED.append("pdf: pypdf unavailable")
    try:
        import av
    except ImportError:
        SKIPPED.append("mp3,ogg,mp4,webm: PyAV unavailable")
        return samples
    for ext, codec in (("mp3", "libmp3lame"), ("ogg", "libopus"),
                       ("mp4", "mpeg4"), ("webm", "libvpx-vp9")):
        try:
            if encoded is None:
                samples[ext] = media(av, ext, codec)
            else:
                samples[ext] = b64decode(encoded[ext], validate=True)
                with av.open(BytesIO(samples[ext]), format=ext) as reader:
                    assert next(reader.decode(), None) is not None
        except Exception as exc:
            SKIPPED.append(f"{ext}: {codec} {type(exc).__name__}")
    return samples


def main(encoded=None):
    start = monotonic()
    decoder = files.attachment_decoder
    decoder.prepare()
    if not select.select([decoder._control], [], [], 185)[0]:
        raise RuntimeError("decoder preparation failed")
    print("Preparation seconds", round(monotonic() - start, 3), flush=True)
    selected = set(sys.argv[1:])
    assert selected <= MIME.keys()
    cases = [(index, ext, raw) for index, (ext, raw) in enumerate(SAMPLES, 1)
             if not selected or ext in selected]
    for index, ext, raw in cases:
        check(f"security-{index:02d}-{ext}", ext, raw)
    samples = fixtures(encoded)
    if selected:
        samples = {ext: raw for ext, raw in samples.items() if ext in selected}
        if "png" not in samples:
            samples["png"] = basic()["png"]
    for ext, raw in samples.items():
        check("valid-" + ext, ext, raw, valid=True)
        if ext == "txt":
            continue
        check("truncated-" + ext, ext, raw[:len(raw) // 2])
        check("tail-" + ext, ext, raw.rstrip()[:-1] if ext == "pdf" else raw[:-1])
    for left, right in combinations(samples, 2):
        if MIME[left] == MIME[right]:
            continue
        check(f"renamed-{left}-as-{right}", right, samples[left])
        check(f"renamed-{right}-as-{left}", left, samples[right])
    for ext, raw in samples.items():
        if ext != "txt":
            check("mixed-" + ext, ext, raw + samples["png"])
    for ext in ("jpg", "jpeg"):
        if ext in samples:
            check("concatenated-" + ext, ext, samples[ext] * 2)
    if "png" in samples:
        raw = samples["png"]
        start = raw.index(b"IDAT")
        end = start + 4 + int.from_bytes(raw[start - 4:start], "big")
        chunk = b"IDAT" + bytes(8)
        broken = raw[:start - 4] + (8).to_bytes(4, "big") + chunk
        broken += crc32(chunk).to_bytes(4, "big") + raw[end + 4:]
        check("png-invalid-pixels-valid-crc", "png", broken)
    print("Generated", ", ".join(f"{ext}={len(raw)}" for ext, raw in samples.items()))
    for reason in SKIPPED:
        print("SKIP", reason)
    for failure in FAILURES:
        print("FAIL", *failure)
    print("Checks", len(TIMINGS), "max seconds", round(max(TIMINGS), 3))
    print("Security samples", len(cases), "failures", len(FAILURES), "skipped", len(SKIPPED))
    raise SystemExit(1 if FAILURES else 2 if SKIPPED else 0)


if __name__ == "__main__":
    if "--media-stdin" in sys.argv:
        sys.argv.remove("--media-stdin")
        main(json.load(sys.stdin))
    else:
        main()
