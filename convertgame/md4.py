"""Pure-Python MD4 (RFC 1320). OpenSSL 3 disables MD4 in hashlib, but Unity uses it to derive the
fileID of a MonoBehaviour class that lives in a DLL: fileID = int32(MD4("s\\0\\0\\0" + namespace + name)[:4]).
"""

from __future__ import annotations

import struct


def _f(x, y, z): return (x & y) | (~x & z)
def _g(x, y, z): return (x & y) | (x & z) | (y & z)
def _h(x, y, z): return x ^ y ^ z
def _rotl(x, n): return ((x << n) | (x >> (32 - n))) & 0xFFFFFFFF


def md4(data: bytes) -> bytes:
    msg = bytearray(data)
    bit_len = (8 * len(data)) & 0xFFFFFFFFFFFFFFFF
    msg.append(0x80)
    while len(msg) % 64 != 56:
        msg.append(0)
    msg += struct.pack("<Q", bit_len)
    a, b, c, d = 0x67452301, 0xEFCDAB89, 0x98BADCFE, 0x10325476
    for off in range(0, len(msg), 64):
        x = struct.unpack("<16I", msg[off:off + 64])
        aa, bb, cc, dd = a, b, c, d
        for i in (0, 4, 8, 12):  # round 1
            a = _rotl((a + _f(b, c, d) + x[i]) & 0xFFFFFFFF, 3)
            d = _rotl((d + _f(a, b, c) + x[i + 1]) & 0xFFFFFFFF, 7)
            c = _rotl((c + _f(d, a, b) + x[i + 2]) & 0xFFFFFFFF, 11)
            b = _rotl((b + _f(c, d, a) + x[i + 3]) & 0xFFFFFFFF, 19)
        for i in (0, 1, 2, 3):  # round 2
            a = _rotl((a + _g(b, c, d) + x[i] + 0x5A827999) & 0xFFFFFFFF, 3)
            d = _rotl((d + _g(a, b, c) + x[i + 4] + 0x5A827999) & 0xFFFFFFFF, 5)
            c = _rotl((c + _g(d, a, b) + x[i + 8] + 0x5A827999) & 0xFFFFFFFF, 9)
            b = _rotl((b + _g(c, d, a) + x[i + 12] + 0x5A827999) & 0xFFFFFFFF, 13)
        for i in (0, 2, 1, 3):  # round 3
            a = _rotl((a + _h(b, c, d) + x[i] + 0x6ED9EBA1) & 0xFFFFFFFF, 3)
            d = _rotl((d + _h(a, b, c) + x[i + 8] + 0x6ED9EBA1) & 0xFFFFFFFF, 9)
            c = _rotl((c + _h(d, a, b) + x[i + 4] + 0x6ED9EBA1) & 0xFFFFFFFF, 11)
            b = _rotl((b + _h(c, d, a) + x[i + 12] + 0x6ED9EBA1) & 0xFFFFFFFF, 15)
        a, b, c, d = (a + aa) & 0xFFFFFFFF, (b + bb) & 0xFFFFFFFF, (c + cc) & 0xFFFFFFFF, (d + dd) & 0xFFFFFFFF
    return struct.pack("<4I", a, b, c, d)


def unity_script_file_id(namespace: str, name: str) -> int:
    """fileID Unity writes for a MonoBehaviour/ScriptableObject class compiled into a DLL."""
    digest = md4(b"s\x00\x00\x00" + (namespace + name).encode("utf-8"))
    return struct.unpack("<i", digest[:4])[0]
