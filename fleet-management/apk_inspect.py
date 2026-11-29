"""Read the facts the release page needs straight from an APK file.

No Android tools on the server: an APK is a zip; the manifest inside is
Android's *binary* XML (AXML); the signer is in the "APK Signing Block" that
sits just before the zip central directory (signature scheme v2/v3).

  inspect_apk(path) -> {
      sha256, size_bytes,                      # of the whole file (what the app verifies)
      package_name, version_name, version_code, min_sdk,
      signer_sha256,                           # SHA-256 of the signer certificate (DER), or None
      signature_scheme,                        # 'v3' | 'v2' | None (v1-only / unsigned)
  }

Raises ApkError with a plain sentence when the file is not a usable APK.
Pure (no network, no DB) → unit-tested in tests/test_apk_inspect.py.
"""

from __future__ import annotations

import hashlib
import struct
import zipfile
from typing import Optional

ATTR_VERSION_CODE = 0x0101021B
ATTR_VERSION_NAME = 0x0101021C
ATTR_MIN_SDK = 0x0101020C

_RES_XML_TYPE = 0x0003
_RES_STRING_POOL_TYPE = 0x0001
_RES_XML_RESOURCE_MAP_TYPE = 0x0180
_RES_XML_START_ELEMENT_TYPE = 0x0102
_UTF8_FLAG = 0x100

_TYPE_STRING = 0x03
_TYPE_INT_DEC = 0x10
_TYPE_INT_HEX = 0x11

_SIG_BLOCK_MAGIC = b"APK Sig Block 42"
_V2_ID = 0x7109871A
_V3_ID = 0xF05368C0
_V31_ID = 0x1B93AD61


class ApkError(ValueError):
    pass


# ── binary AndroidManifest.xml ──────────────────────────────────────────────

def _string_pool(buf: bytes, off: int) -> list[str]:
    _type, header_size, _size = struct.unpack_from("<HHI", buf, off)
    count, _styles, flags, strings_start, _styles_start = struct.unpack_from("<IIIII", buf, off + 8)
    utf8 = bool(flags & _UTF8_FLAG)
    offsets = struct.unpack_from(f"<{count}I", buf, off + header_size) if count else ()
    base = off + strings_start
    out: list[str] = []
    for so in offsets:
        p = base + so
        if utf8:
            # utf-16 length (1-2 bytes), then utf-8 byte length (1-2 bytes)
            n = buf[p]
            p += 2 if n & 0x80 else 1
            n = buf[p]
            if n & 0x80:
                n = ((n & 0x7F) << 8) | buf[p + 1]
                p += 2
            else:
                p += 1
            out.append(buf[p:p + n].decode("utf-8", errors="replace"))
        else:
            n = struct.unpack_from("<H", buf, p)[0]
            p += 2
            if n & 0x8000:
                n = ((n & 0x7FFF) << 16) | struct.unpack_from("<H", buf, p)[0]
                p += 2
            out.append(buf[p:p + n * 2].decode("utf-16-le", errors="replace"))
    return out


def parse_manifest(axml: bytes) -> dict:
    """The <manifest> element's package / versionCode / versionName and the
    <uses-sdk> minSdkVersion from a binary AndroidManifest.xml."""
    if len(axml) < 8 or struct.unpack_from("<H", axml, 0)[0] != _RES_XML_TYPE:
        raise ApkError("The manifest inside this file is not Android binary XML.")
    strings: list[str] = []
    res_ids: list[int] = []
    out: dict = {"package_name": None, "version_code": None, "version_name": None, "min_sdk": None}
    off = struct.unpack_from("<H", axml, 2)[0]  # skip the file header
    end = len(axml)
    while off + 8 <= end:
        ctype, header_size, size = struct.unpack_from("<HHI", axml, off)
        if size < 8 or off + size > end:
            break
        if ctype == _RES_STRING_POOL_TYPE:
            strings = _string_pool(axml, off)
        elif ctype == _RES_XML_RESOURCE_MAP_TYPE:
            n = (size - header_size) // 4
            res_ids = list(struct.unpack_from(f"<{n}I", axml, off + header_size))
        elif ctype == _RES_XML_START_ELEMENT_TYPE:
            _ns, name_idx, attr_start, attr_size, attr_count = struct.unpack_from("<IIHHH", axml, off + 16)
            tag = strings[name_idx] if 0 <= name_idx < len(strings) else ""
            if tag in ("manifest", "uses-sdk"):
                a = off + 16 + attr_start
                for i in range(attr_count):
                    p = a + i * attr_size
                    _ans, aname, raw, _vsize, _res0, dtype, data = struct.unpack_from("<IIIHBBI", axml, p)
                    rid = res_ids[aname] if 0 <= aname < len(res_ids) else None
                    nm = strings[aname] if 0 <= aname < len(strings) else ""
                    if dtype == _TYPE_STRING:
                        val: object = strings[data] if 0 <= data < len(strings) else None
                    elif raw != 0xFFFFFFFF and 0 <= raw < len(strings) and dtype not in (_TYPE_INT_DEC, _TYPE_INT_HEX):
                        val = strings[raw]
                    else:
                        val = data
                    if tag == "manifest":
                        if nm == "package" and rid is None:
                            out["package_name"] = val if isinstance(val, str) else None
                        elif rid == ATTR_VERSION_CODE or nm == "versionCode":
                            out["version_code"] = int(val) if not isinstance(val, str) else int(val, 0)
                        elif rid == ATTR_VERSION_NAME or nm == "versionName":
                            out["version_name"] = val if isinstance(val, str) else str(val)
                    elif tag == "uses-sdk" and (rid == ATTR_MIN_SDK or nm == "minSdkVersion"):
                        out["min_sdk"] = int(val) if not isinstance(val, str) else int(val, 0)
        off += size
    if not out["package_name"]:
        raise ApkError("This APK has no package name in its manifest.")
    return out


# ── APK Signing Block (v2 / v3) ─────────────────────────────────────────────

def _lp(buf: bytes, off: int) -> tuple[bytes, int]:
    (n,) = struct.unpack_from("<I", buf, off)
    if off + 4 + n > len(buf):
        raise ApkError("The APK signature block is damaged.")
    return buf[off + 4:off + 4 + n], off + 4 + n


def _first_cert_sha256(scheme_value: bytes) -> str:
    signers, _ = _lp(scheme_value, 0)
    signer, _ = _lp(signers, 0)
    signed_data, _ = _lp(signer, 0)
    _digests, o = _lp(signed_data, 0)
    certs, _ = _lp(signed_data, o)
    cert, _ = _lp(certs, 0)
    return hashlib.sha256(cert).hexdigest()


def signing_block(f) -> dict[int, bytes]:
    """id -> value of every pair in the APK Signing Block ({} when absent)."""
    f.seek(0, 2)
    size = f.tell()
    tail_len = min(size, 65536 + 22)
    f.seek(size - tail_len)
    tail = f.read(tail_len)
    eocd = tail.rfind(b"PK\x05\x06")
    if eocd < 0:
        raise ApkError("This file is not a zip/APK (no end-of-archive record).")
    (cd_offset,) = struct.unpack_from("<I", tail, eocd + 16)
    if cd_offset < 32:
        return {}
    f.seek(cd_offset - 24)
    footer = f.read(24)
    if footer[8:] != _SIG_BLOCK_MAGIC:
        return {}
    (block_size,) = struct.unpack_from("<Q", footer, 0)
    start = cd_offset - (block_size + 8)
    if start < 0:
        return {}
    f.seek(start)
    block = f.read(block_size + 8)
    pairs: dict[int, bytes] = {}
    p, stop = 8, len(block) - 24
    while p + 12 <= stop:
        (ln,) = struct.unpack_from("<Q", block, p)
        (pid,) = struct.unpack_from("<I", block, p + 8)
        pairs[pid] = block[p + 12:p + 8 + ln]
        p += 8 + ln
    return pairs


def inspect_apk(path: str) -> dict:
    h = hashlib.sha256()
    size = 0
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
            size += len(chunk)
    if size == 0:
        raise ApkError("The file is empty.")
    try:
        with zipfile.ZipFile(path) as z:
            try:
                axml = z.read("AndroidManifest.xml")
            except KeyError:
                raise ApkError("This file has no AndroidManifest.xml — it is not an APK.")
    except zipfile.BadZipFile:
        raise ApkError("This file is not a zip/APK.")
    info = parse_manifest(axml)
    signer = None
    scheme = None
    with open(path, "rb") as f:
        pairs = signing_block(f)
    for pid, name in ((_V31_ID, "v3"), (_V3_ID, "v3"), (_V2_ID, "v2")):
        if pid in pairs:
            try:
                signer = _first_cert_sha256(pairs[pid])
                scheme = name
                break
            except (ApkError, struct.error):
                continue
    return {"sha256": h.hexdigest(), "size_bytes": size, **info, "signer_sha256": signer, "signature_scheme": scheme}


def signer_status(new: Optional[str], previous: Optional[str]) -> str:
    """'first' (nothing to compare), 'match', 'different', or 'unsigned'."""
    if not new:
        return "unsigned"
    if not previous:
        return "first"
    return "match" if new.lower() == previous.lower() else "different"
