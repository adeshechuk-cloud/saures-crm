"""Validate untrusted binary content in a bounded subprocess, without a site or credentials."""
from contextlib import closing
from io import BytesIO
import os
import re
import signal
import socket
import resource
from struct import unpack_from
import sys

FORMATS = {
    "audio/mpeg": ("mp3", "audio"),
    "audio/ogg": ("ogg", "audio"),
    "video/mp4": ("mov", "video"),
    "video/webm": ("matroska", "video"),
}


def wav(raw):
    import wave

    # wave.open reads PCM but rounds down incomplete frames and ignores trailing chunks.
    if int.from_bytes(raw[4:8], "little") + 8 != len(raw):
        raise ValueError
    with wave.open(BytesIO(raw), "rb") as audio:
        frame_size = audio.getnchannels() * audio.getsampwidth()
        frames = audio.getnframes()
        if not frames or len(audio.readframes(frames)) != frames * frame_size:
            raise ValueError
        rate = audio.getframerate()
        if rate <= 0:
            raise ValueError
    offset = 12
    seen = set()
    while offset < len(raw):
        kind, size = unpack_from("<4sI", raw, offset)
        start = offset + 8
        end = start + size
        if end > len(raw) or kind == b"RIFF" or not all(32 <= byte <= 126 for byte in kind):
            raise ValueError
        if kind in (b"fmt ", b"data"):
            if kind in seen:
                raise ValueError
            seen.add(kind)
        if kind == b"fmt ":
            if size < 16 or unpack_from("<IH", raw, start + 8) != (rate * frame_size, frame_size):
                raise ValueError
        if kind == b"data" and size != frames * frame_size:
            raise ValueError
        # A final odd-sized data chunk written by Python's wave can omit its padding.
        offset = end + (size % 2 if end < len(raw) else 0)
    if seen != {b"fmt ", b"data"}:
        raise ValueError


def check_jpeg_end(raw, offset):
    # Start after the first SOS header. Skip escaped bytes, restart markers
    # and length-delimited segments between scans in progressive JPEGs.
    while True:
        offset = raw.index(b"\xff", offset) + 1
        while raw[offset] == 0xff:
            offset += 1
        marker = raw[offset]
        offset += 1
        if marker == 0xd9:
            if offset != len(raw):
                raise ValueError
            return
        if marker in (0, 1) or 0xd0 <= marker <= 0xd7:
            continue
        size = int.from_bytes(raw[offset:offset + 2], "big")
        if marker == 0xd8 or size < 2:
            raise ValueError
        offset += size


def image(raw, mime):
    from PIL import Image

    # Register only the expected decoder. Otherwise Image.open can import
    # every available Pillow plugin to resolve an unregistered format.
    if mime == "image/png":
        from PIL import PngImagePlugin as plugin
        expected = plugin.PngImageFile.format
    else:
        from PIL import JpegImagePlugin as plugin
        expected = plugin.JpegImageFile.format
    stream = BytesIO(raw)
    with Image.open(stream, formats=[expected]) as picture:
        if Image.MIME[picture.format] != mime or picture.width * picture.height > 16000000:
            raise ValueError
        if mime == "image/jpeg":
            check_jpeg_end(raw, stream.tell())
            picture.load()
            return
        picture.verify()
        if stream.tell() != len(raw) - 4 or not raw.endswith(b"\x00\x00\x00\x00IEND\xaeB\x60\x82"):
            raise ValueError
    # PNG verify() checks chunk CRCs, but does not decompress the pixel data.
    with Image.open(BytesIO(raw), formats=["PNG"]) as picture:
        picture.load()


def pdf(raw):
    footer = re.search(rb"startxref\s+(\d+)\s+%%EOF\s*$", raw)
    if not raw.startswith(b"%PDF-") or not footer:
        raise ValueError
    offset = int(footer[1])
    if offset <= 0 or not re.match(rb"(?:xref\b|\d+\s+\d+\s+obj\b)", raw[offset:]):
        raise ValueError
    from pypdf import PdfReader

    reader = PdfReader(BytesIO(raw), strict=True)
    if reader.is_encrypted or not 1 <= len(reader.pages) <= 500:
        raise ValueError
    for page in reader.pages:
        if page.get("/Type") != "/Page" or len(page.mediabox) != 4:
            raise ValueError
        # Resolve references without decompressing streams or rendering content.
        if "/Contents" in page:
            page["/Contents"].get_object()


def mp4(raw):
    # Demuxers can ignore bytes following the last box or a truncated metadata box.
    pos = 0
    boxes = set()
    while pos < len(raw):
        if pos + 8 > len(raw):
            raise ValueError
        length = int.from_bytes(raw[pos:pos + 4], "big")
        kind = raw[pos + 4:pos + 8]
        header = 8
        if length == 1:
            length = int.from_bytes(raw[pos + 8:pos + 16], "big")
            header = 16
        if length == 0:
            length = len(raw) - pos
        if length < header or pos + length > len(raw) or (not pos and kind != b"ftyp"):
            raise ValueError
        boxes.add(kind)
        pos += length
    if not {b"ftyp", b"mdat", b"moov"} <= boxes:
        raise ValueError


def webm(raw):
    # Check the two finite EBML elements, including their declared sizes.
    offset = 0
    for marker in (b"\x1a\x45\xdf\xa3", b"\x18\x53\x80\x67"):
        if raw[offset:offset + 4] != marker:
            raise ValueError
        offset += 4
        width = 9 - raw[offset].bit_length()
        if not 1 <= width <= 8:
            raise ValueError
        size = int.from_bytes(raw[offset:offset + width], "big") ^ (1 << (7 * width))
        offset += width + size
        if marker == b"\x1a\x45\xdf\xa3" and b"\x42\x82\x84webm" not in raw[:offset]:
            raise ValueError
    if offset != len(raw):
        raise ValueError


def ogg(raw):
    pos = 0
    last = False
    while pos < len(raw):
        if last or raw[pos:pos + 5] != b"OggS\x00" or pos + 27 > len(raw):
            raise ValueError
        last = bool(raw[pos + 5] & 4)
        segments = raw[pos + 26]
        pos += 27
        pos += segments + sum(raw[pos:pos + segments])
    if not last or pos != len(raw):
        raise ValueError


def check_mp3_packet(packet):
    # FFmpeg may decode an incomplete last frame without flagging corruption.
    header = int.from_bytes(bytes(packet)[:4], "big")
    version = (header >> 19) & 3
    rate = (header >> 10) & 3
    index = (header >> 12) & 15
    if (header >> 21 != 0x7ff or version == 1 or (header >> 17) & 3 != 1
            or rate == 3 or index in (0, 15)):
        raise ValueError
    bitrate = ((32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
               if version == 3 else (8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160))
    sample_rate = (44100, 48000, 32000)[rate] >> (0 if version == 3 else 1 if version == 2 else 2)
    length = (144000 if version == 3 else 72000) * bitrate[index - 1] // sample_rate
    if packet.size != length + ((header >> 9) & 1):
        raise ValueError


def media(raw, mime):
    format_name, expected = FORMATS[mime]
    if mime == "video/mp4":
        mp4(raw)
    elif mime == "video/webm":
        webm(raw)
    elif mime == "audio/ogg":
        ogg(raw)

    elif not raw.startswith((b"ID3", b"\xff")):
        raise ValueError
    import av

    frames, end = 0, 0
    with av.open(BytesIO(raw), format=format_name, options={
            "protocol_whitelist": "none", "err_detect": "explode", "max_pixels": "16000000"}) as container:
        if not container.streams or any(stream.type not in ("audio", "video") for stream in container.streams):
            raise ValueError
        for stream in container.streams:
            stream.codec_context.thread_count = 1
            if stream.type == "video" and stream.width * stream.height > 16000000:
                raise ValueError
            if mime == "audio/mpeg" and stream.codec_context.name not in ("mp3", "mp3float"):
                raise ValueError
        for packet in container.demux():
            if packet.is_corrupt:
                raise ValueError
            if packet.size and packet.pos is not None:
                if mime == "audio/mpeg":
                    check_mp3_packet(packet)
                end = packet.pos + packet.size
            for frame in packet.decode():
                if frame.is_corrupt:
                    raise ValueError
                if packet.stream.type == expected:
                    frames += 1
    if not frames or (mime == "audio/mpeg" and end != len(raw)):
        raise ValueError


def pdf_page(raw, number):
    import pypdfium2 as pdfium

    # Never initialize a form environment, execute actions or return the PDF to a viewer.
    with pdfium.PdfDocument(raw) as document:
        pages = len(document)
        if not 1 <= number <= pages <= 500:
            raise ValueError
        with closing(document[number - 1]) as page:
            width, height = page.get_size()
            if not (1 <= width <= 20000 and 1 <= height <= 20000):
                raise ValueError
            scale = min(2, 1440 / max(width, height))
            with closing(page.render(scale=scale, may_draw_forms=False, draw_annots=False)) as bitmap:
                output = BytesIO()
                bitmap.to_pil().save(output, format="PNG")
                return pages, output.getvalue()


def video_clip(raw, mime):
    import av

    # Some browsers cannot decode the codec inside an otherwise valid container.
    # Sample the first four seconds, without audio, into a small animated image.
    frames = []
    with av.open(BytesIO(raw), format=FORMATS[mime][0], options={
            "protocol_whitelist": "none", "err_detect": "explode", "max_pixels": "16000000"}) as container:
        stream = container.streams.video[0]
        stream.codec_context.thread_count = 1
        first = None
        for index, frame in enumerate(container.decode(stream)):
            if index >= 120 or len(frames) >= 12:
                break
            if frame.is_corrupt or frame.width * frame.height > 16000000:
                raise ValueError
            stamp = frame.time if frame.time is not None else index / 30
            if first is None:
                first = stamp
            if stamp - first >= 4:
                break
            if stamp - first < len(frames) / 3:
                continue
            scale = min(1, 480 / max(frame.width, frame.height))
            frames.append(frame.to_image(width=max(1, int(frame.width * scale)),
                                         height=max(1, int(frame.height * scale))))
    if not frames:
        raise ValueError
    output = BytesIO()
    frames[0].save(output, format="WEBP", save_all=True, append_images=frames[1:], duration=333, loop=0)
    return 1, output.getvalue()


def limits():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024,) * 2)


def cpu_limit():
    resource.setrlimit(resource.RLIMIT_CPU, (5, 5))


def decode(stream, mime, page=None):
    raw = stream.read(5 * 1024 * 1024 + 1)
    if not raw or len(raw) > 5 * 1024 * 1024:
        raise ValueError
    if page is not None:
        limit = 5 * 1024 * 1024 + 16
        resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
        number = int(page)
        if mime == "application/pdf":
            pages, data = pdf_page(raw, number)
        elif mime in ("video/mp4", "video/webm") and number == 1:
            pages, data = video_clip(raw, mime)
        else:
            raise ValueError
        if not 0 < len(data) <= 5 * 1024 * 1024:
            raise ValueError
        sys.stdout.buffer.write(str(pages).encode() + b"\n" + data)
    elif mime in ("image/jpeg", "image/png"):
        image(raw, mime)
    elif mime == "audio/wav":
        wav(raw)
    elif mime == "application/pdf":
        pdf(raw)
    else:
        media(raw, mime)


def check_file(data, mime):
    try:
        decode(data, mime)
    except (MemoryError, ImportError):
        return 2
    except OSError as exc:
        # Pillow also raises OSError without errno for malformed images.
        return 2 if exc.errno is not None else 1
    except Exception:
        return 1
    return 0


def serve():
    # Trusted bootstrap only. No .pth hooks, CRM, user input or application environment.
    signal.alarm(180)
    sys.path.append(sys.argv[2])
    sys.path.insert(0, "/home/frappe/decoder")
    import pypdf
    if pypdf.__version__ != "7.4.2":
        raise RuntimeError("Unexpected attachment reader")
    import wave
    from PIL import JpegImagePlugin, PngImagePlugin

    # Importing PyAV alone leaves demuxer and codec initialization to each
    # child. Decode three fixed silent MPEG-1 Layer III frames (128 kb/s,
    # 44.1 kHz, no padding) once, before accepting any file descriptors.
    media((b"\xff\xfb\x90\x00" + bytes(413)) * 3, "audio/mpeg")
    if len(os.listdir("/proc/self/task")) != 1:
        raise RuntimeError
    signal.alarm(0)
    with socket.socket(fileno=0) as control:
        control.send(b"R")
        while True:
            mime, descriptors, flags, _ = socket.recv_fds(control, 64, 1)
            if not mime:
                return
            if flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC) or len(descriptors) != 1:
                raise ValueError
            with os.fdopen(descriptors[0], "rb") as data:
                pid = os.fork()
                if not pid:
                    try:
                        control.close()
                        signal.alarm(10)
                        cpu_limit()
                        os._exit(check_file(data, mime.decode("ascii")))
                    except BaseException:
                        os._exit(2)
            _, status = os.waitpid(pid, 0)
            code = os.waitstatus_to_exitcode(status)
            control.send({0: b"Y", 1: b"N"}.get(code, b"E"))


if __name__ == "__main__":
    limits()
    if sys.argv[1] == "--prepare":
        serve()
    else:
        cpu_limit()
        decode(sys.stdin.buffer, sys.argv[1], sys.argv[2] if len(sys.argv) == 3 else None)
