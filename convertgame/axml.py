"""Minimal, dependency-free readers for Android binary XML (AndroidManifest.xml) and resources.arsc.

Only what ConvertGame needs: manifest elements/attributes, and resolving @0x7f… references to strings
(app name) or file paths (launcher icon) with their language / density. Format reference: AOSP
ResourceTypes.h (same layout androguard's AXMLPrinter / ARSCParser read).
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

RES_STRING_POOL, RES_TABLE, RES_XML = 0x0001, 0x0002, 0x0003
RES_XML_START_ELEMENT, RES_XML_RESOURCE_MAP = 0x0102, 0x0180
RES_TABLE_PACKAGE, RES_TABLE_TYPE = 0x0200, 0x0201

# android:* attribute ids, used when a shrunk manifest stores empty attribute names
ANDROID_ATTRS = {
    0x01010003: "name", 0x01010001: "label", 0x01010002: "icon", 0x0101021B: "versionCode",
    0x0101021C: "versionName", 0x0101020C: "minSdkVersion", 0x01010270: "targetSdkVersion",
    0x0101001E: "screenOrientation", 0x01010024: "value", 0x01010025: "resource",
    0x0101000F: "debuggable", 0x01010281: "required", 0x0101052C: "roundIcon",
    0x010103D3: "glEsVersion", 0x01010010: "exported", 0x0101026C: "split",
}
ORIENTATION = {-1: "unspecified", 0: "landscape", 1: "portrait", 4: "sensor", 6: "sensorLandscape",
               7: "sensorPortrait", 10: "fullSensor", 11: "userLandscape", 12: "userPortrait", 13: "fullUser",
               14: "locked"}


def _string_pool(data: bytes, off: int) -> list[str]:
    _, hsize, _size, count, _styles, flags, start, _ = struct.unpack_from("<HHIIIIII", data, off)
    utf8 = bool(flags & 0x100)
    offsets = struct.unpack_from(f"<{count}I", data, off + hsize)
    base = off + start
    out = []
    for o in offsets:
        p = base + o
        try:
            if utf8:
                n = data[p]
                p += 2 if n & 0x80 else 1  # utf-16 length, skipped
                n = data[p]
                if n & 0x80:
                    n = ((n & 0x7F) << 8) | data[p + 1]
                    p += 2
                else:
                    p += 1
                out.append(data[p:p + n].decode("utf-8", "replace"))
            else:
                n = struct.unpack_from("<H", data, p)[0]
                p += 2
                if n & 0x8000:
                    n = ((n & 0x7FFF) << 16) | struct.unpack_from("<H", data, p)[0]
                    p += 2
                out.append(data[p:p + 2 * n].decode("utf-16-le", "replace"))
        except (IndexError, struct.error):
            out.append("")
    return out


def _typed(dtype: int, value: int, strings: list[str], raw: int):
    if raw != 0xFFFFFFFF and raw < len(strings):
        return strings[raw]
    if dtype == 0x03:
        return strings[value] if value < len(strings) else ""
    if dtype == 0x01:
        return f"@0x{value:08x}"
    if dtype == 0x12:
        return value != 0
    if dtype in (0x10, 0x11):
        return struct.unpack("<i", struct.pack("<I", value))[0]
    if dtype == 0x04:
        return struct.unpack("<f", struct.pack("<I", value))[0]
    return value


@dataclass
class Element:
    tag: str
    attrs: dict
    depth: int


def parse_axml(data: bytes) -> list[Element]:
    """Flat list of start elements (with depth) of a binary XML file."""
    if len(data) < 8 or struct.unpack_from("<H", data, 0)[0] != RES_XML:
        raise ValueError("not a binary XML file")
    strings: list[str] = []
    resmap: list[int] = []
    out: list[Element] = []
    depth = 0
    off = struct.unpack_from("<H", data, 2)[0]
    while off + 8 <= len(data):
        ctype, hsize, size = struct.unpack_from("<HHI", data, off)
        if size < 8:
            break
        if ctype == RES_STRING_POOL:
            strings = _string_pool(data, off)
        elif ctype == RES_XML_RESOURCE_MAP:
            resmap = list(struct.unpack_from(f"<{(size - hsize) // 4}I", data, off + hsize))
        elif ctype == RES_XML_START_ELEMENT:
            ext = off + hsize
            _ns, name, a_start, a_size, a_count = struct.unpack_from("<IIHHH", data, ext)
            attrs = {}
            for i in range(a_count):
                a = ext + a_start + i * (a_size or 20)
                _ans, aname, raw, _vsize, _r, dtype, value = struct.unpack_from("<IIIHBBI", data, a)
                key = strings[aname] if aname < len(strings) else ""
                if not key and aname < len(resmap):
                    key = ANDROID_ATTRS.get(resmap[aname], f"0x{resmap[aname]:08x}")
                attrs[key] = _typed(dtype, value, strings, raw)
            out.append(Element(strings[name] if name < len(strings) else "?", attrs, depth))
            depth += 1
        elif ctype == 0x0103:  # end element
            depth -= 1
        off += size
    return out


@dataclass
class ResValue:
    value: object
    language: str = ""
    density: int = 0


@dataclass
class ResTable:
    values: dict[int, list[ResValue]] = field(default_factory=dict)
    names: dict[int, str] = field(default_factory=dict)  # 0x7f…: "type/key"

    def resolve(self, ref) -> list[ResValue]:
        if isinstance(ref, str) and ref.startswith("@0x"):
            ref = int(ref[1:], 16)
        return self.values.get(ref, []) if isinstance(ref, int) else []

    def string(self, ref, language: str = "") -> str | None:
        vals = [v for v in self.resolve(ref) if isinstance(v.value, str)]
        for want in (language, ""):
            for v in vals:
                if v.language == want:
                    return v.value
        return vals[0].value if vals else (ref if isinstance(ref, str) and not ref.startswith("@") else None)

    def best_file(self, ref) -> str | None:
        """Highest-density file for a drawable/mipmap reference (follows one level of aliasing)."""
        vals = [v for v in self.resolve(ref) if isinstance(v.value, str) and v.value.startswith("res/")]
        if not vals:
            alias = [v.value for v in self.resolve(ref) if isinstance(v.value, str) and v.value.startswith("@0x")]
            return self.best_file(alias[0]) if alias else None
        return max(vals, key=lambda v: (v.density if v.density not in (0xFFFE, 0xFFFF) else 0,
                                        v.value.endswith(".png"))).value


def parse_arsc(data: bytes) -> ResTable:
    table = ResTable()
    if struct.unpack_from("<H", data, 0)[0] != RES_TABLE:
        raise ValueError("not a resources.arsc")
    hsize = struct.unpack_from("<H", data, 2)[0]
    off = hsize
    gstrings: list[str] = []
    while off + 8 <= len(data):
        ctype, chs, size = struct.unpack_from("<HHI", data, off)
        if size < 8:
            break
        if ctype == RES_STRING_POOL:
            gstrings = _string_pool(data, off)
        elif ctype == RES_TABLE_PACKAGE:
            _package(data, off, chs, size, gstrings, table)
        off += size
    return table


def _package(data: bytes, off: int, hsize: int, size: int, gstrings: list[str], table: ResTable) -> None:
    pkg_id = struct.unpack_from("<I", data, off + 8)[0]
    type_off, _, key_off = struct.unpack_from("<III", data, off + 8 + 4 + 256)
    types = _string_pool(data, off + type_off)
    keys = _string_pool(data, off + key_off)
    p, end = off + hsize, off + size
    while p + 8 <= end:
        ctype, chs, csize = struct.unpack_from("<HHI", data, p)
        if csize < 8:
            break
        if ctype == RES_TABLE_TYPE:
            tid, flags, _res, count, entries_start = struct.unpack_from("<BBHII", data, p + 8)
            cfg = p + 20
            lang = data[cfg + 8:cfg + 10]
            language = lang.decode("ascii", "ignore").strip("\0") if lang[0] < 0x80 else ""
            density = struct.unpack_from("<H", data, cfg + 14)[0]
            idx = p + chs
            pairs: list[tuple[int, int]] = []
            if flags & 0x01:  # sparse: (entry index, offset/4)
                for i in range(count):
                    ei, eo = struct.unpack_from("<HH", data, idx + 4 * i)
                    pairs.append((ei, eo * 4))
            elif flags & 0x02:  # 16-bit offsets
                for i in range(count):
                    eo = struct.unpack_from("<H", data, idx + 2 * i)[0]
                    if eo != 0xFFFF:
                        pairs.append((i, eo * 4))
            else:
                for i in range(count):
                    eo = struct.unpack_from("<I", data, idx + 4 * i)[0]
                    if eo != 0xFFFFFFFF:
                        pairs.append((i, eo))
            tname = types[tid - 1] if 0 < tid <= len(types) else "?"
            for ei, eo in pairs:
                e = p + entries_start + eo
                try:
                    esize, eflags = struct.unpack_from("<HH", data, e)
                    rid = (pkg_id << 24) | (tid << 16) | ei
                    if eflags & 0x08:  # compact entry: key in size field, type in high byte of flags
                        key, dtype, value = esize, eflags >> 8, struct.unpack_from("<I", data, e + 4)[0]
                    elif eflags & 0x01:  # complex (style/array): not needed
                        key = struct.unpack_from("<I", data, e + 4)[0]
                        table.names.setdefault(rid, f"{tname}/{keys[key] if key < len(keys) else key}")
                        continue
                    else:
                        key = struct.unpack_from("<I", data, e + 4)[0]
                        _vs, _r0, dtype, value = struct.unpack_from("<HBBI", data, e + 8)
                except struct.error:
                    continue
                table.names.setdefault(rid, f"{tname}/{keys[key] if key < len(keys) else key}")
                v = _typed(dtype, value, gstrings, 0xFFFFFFFF)
                table.values.setdefault(rid, []).append(ResValue(v, language, density))
        p += csize
