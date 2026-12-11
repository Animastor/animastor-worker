# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Animastor
"""PNG with the reference check in a tEXt chunk — no ComfyUI imports.

The chunk keyword is ``animastor``; the text is JSON with ``ensure_ascii=True``,
so it is plain ASCII and fits tEXt (Latin-1) without iTXt. The backend reads the
chunk, then stores the canonical PNG (ADR IMAGE_REFERENCES §5.3, §6.1).
"""

import json
import struct
import zlib

KEYWORD = "animastor"
PNG_SIG = b"\x89PNG\r\n\x1a\n"


def dumps(meta):
    return json.dumps(meta, ensure_ascii=True, separators=(",", ":"), sort_keys=False)


def save_png(pil_image, path, meta):
    """Save RGB PNG with one tEXt 'animastor' chunk (JSON) and nothing else from ComfyUI."""
    from PIL.PngImagePlugin import PngInfo

    info = PngInfo()
    info.add_text(KEYWORD, dumps(meta), zip=False)
    pil_image.save(path, format="PNG", pnginfo=info, compress_level=4)


def chunks(buf):
    """[(type, data)] of a PNG byte string; raises ValueError on a broken file."""
    if buf[:8] != PNG_SIG:
        raise ValueError("not a PNG")
    out, pos = [], 8
    while pos + 8 <= len(buf):
        n = struct.unpack(">I", buf[pos:pos + 4])[0]
        t = buf[pos + 4:pos + 8]
        data = buf[pos + 8:pos + 8 + n]
        crc = struct.unpack(">I", buf[pos + 8 + n:pos + 12 + n])[0]
        if zlib.crc32(t + data) & 0xFFFFFFFF != crc:
            raise ValueError(f"bad CRC in {t!r}")
        out.append((t.decode("latin-1"), data))
        pos += 12 + n
        if t == b"IEND":
            break
    return out


def read_meta(path_or_bytes):
    """The 'animastor' tEXt JSON of a PNG, or None."""
    buf = path_or_bytes if isinstance(path_or_bytes, (bytes, bytearray)) else open(path_or_bytes, "rb").read()
    for t, data in chunks(bytes(buf)):
        if t == "tEXt":
            key, _, text = data.partition(b"\x00")
            if key.decode("latin-1") == KEYWORD:
                return json.loads(text.decode("latin-1"))
    return None
