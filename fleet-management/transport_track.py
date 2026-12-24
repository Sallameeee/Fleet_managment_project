"""TRANSPORT MODULE — a trip's track in a few KB.

A tracking device sends a point every few seconds; as ordinary rows a company of
120 buses would fill the database in weeks. A finished (or running) trip keeps
ONE packed track instead: whole-number differences, zlib, base64.

point = (t seconds after `t0`, lat, lng, speed m/s, heading)
"""

from __future__ import annotations

import base64
import struct
import zlib


def pack(points: list) -> str:
    out = bytearray()
    pt = pla = pln = 0
    for t, lat, lng, v, h in points:
        a, b, c = round(t), round(lat * 1e5), round(lng * 1e5)
        for x in (a - pt, b - pla, c - pln):
            z = (x << 1) ^ (x >> 63)
            while z > 127:
                out.append((z & 127) | 128)
                z >>= 7
            out.append(z)
        out += struct.pack("BB", min(255, max(0, round((v or 0) * 5))), round(((h or 0) % 360) / 1.5) % 240)
        pt, pla, pln = a, b, c
    return base64.b64encode(zlib.compress(bytes(out), 9)).decode()


def unpack(s: str) -> list:
    raw = zlib.decompress(base64.b64decode(s)) if s else b""
    i, n = 0, len(raw)
    pt = pla = pln = 0
    out = []
    while i < n:
        d = []
        for _ in range(3):
            z = k = 0
            while True:
                byte = raw[i]
                i += 1
                z |= (byte & 127) << k
                if byte < 128:
                    break
                k += 7
            d.append((z >> 1) ^ -(z & 1))
        pt, pla, pln = pt + d[0], pla + d[1], pln + d[2]
        out.append((pt, pla / 1e5, pln / 1e5, raw[i] / 5.0, raw[i + 1] * 1.5))
        i += 2
    return out


def thin(points: list, every_s: float = 8.0) -> list:
    """Fewer points without losing the shape: keep one per `every_s`, and every start, stop and sharp change of speed."""
    if len(points) < 3:
        return list(points)
    out = [points[0]]
    for prev, p, nxt in zip(points, points[1:], points[2:]):
        moving, was = (p[3] or 0) > 0.7, (out[-1][3] or 0) > 0.7
        gap = p[0] - out[-1][0]
        if gap >= (every_s if moving else 30) or moving != was or abs((p[3] or 0) - (out[-1][3] or 0)) > 3.5:
            out.append(p)
    out.append(points[-1])
    return out
