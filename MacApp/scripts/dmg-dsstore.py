#!/usr/bin/env python3
"""dmg-dsstore.py - checks (and lightly fixes) the window layout Finder saved in a disk image.

    python3 -B -I dmg-dsstore.py check FILE ICON_SIZE NAME=X,Y ...
    python3 -B -I dmg-dsstore.py fix   FILE ICON_SIZE NAME=X,Y ...

FILE is the disk image's root .DS_Store. Exit status 0 means the layout is complete: window
settings ("bwsp"), an icon view with a background picture and the expected icon size ("icvp"),
and every NAME at its X,Y icon position ("Iloc").

"fix" also switches off the tab bar that Finder copies from the builder's own Finder settings
into "bwsp" (it would push the picture down on other Macs). The change is one byte inside the
saved property list, so nothing else in the file moves. Used by build-app.sh --dmg.
Standard library only; Python 3.9 or newer.
"""
import plistlib
import struct
import sys


def read_records(data):
    """Returns [(name, code, value, value_offset)] for every record of a .DS_Store (Bud1) file.

    value_offset is the file offset of a blob's bytes (None for other value types).
    """
    base = 4                                   # offsets in the file skip the 4-byte prefix
    if data[base:base + 4] != b"Bud1":
        raise ValueError("not a .DS_Store file")
    root_offset, root_size = struct.unpack(">II", data[base + 4:base + 12])
    root = data[base + root_offset:base + root_offset + root_size]
    block_count = struct.unpack(">I", root[0:4])[0]
    addresses = struct.unpack(">%dI" % block_count, root[8:8 + 4 * block_count])
    pos = 8 + 4 * ((block_count + 255) // 256 * 256)
    directory = {}
    for _ in range(struct.unpack(">I", root[pos:pos + 4])[0]):
        length = root[pos + 4]
        name = root[pos + 5:pos + 5 + length].decode("ascii")
        directory[name] = struct.unpack(">I", root[pos + 5 + length:pos + 9 + length])[0]
        pos += 5 + length

    def block(number):
        address = addresses[number]
        start = base + (address & ~0x1F)
        return start, data[start:start + (1 << (address & 0x1F))]

    records = []

    def walk(number, depth):
        if depth > 32:
            raise ValueError("the .DS_Store tree is too deep")
        start, node = block(number)
        right, count = struct.unpack(">II", node[0:8])
        p = 8
        for _ in range(count):
            if right:
                walk(struct.unpack(">I", node[p:p + 4])[0], depth + 1)
                p += 4
            length = struct.unpack(">I", node[p:p + 4])[0]
            name = node[p + 4:p + 4 + 2 * length].decode("utf-16-be")
            p += 4 + 2 * length
            code, kind = node[p:p + 4].decode("ascii"), node[p + 4:p + 8].decode("ascii")
            p += 8
            offset = None
            if kind in ("long", "shor"):
                value = struct.unpack(">I", node[p:p + 4])[0]
                p += 4
            elif kind == "type":
                value = node[p:p + 4]
                p += 4
            elif kind == "bool":
                value = bool(node[p])
                p += 1
            elif kind == "blob":
                length = struct.unpack(">I", node[p:p + 4])[0]
                offset = start + p + 4
                value = node[p + 4:p + 4 + length]
                p += 4 + length
            elif kind == "ustr":
                length = struct.unpack(">I", node[p:p + 4])[0]
                value = node[p + 4:p + 4 + 2 * length].decode("utf-16-be")
                p += 4 + 2 * length
            elif kind in ("comp", "dutc"):
                value = struct.unpack(">Q", node[p:p + 8])[0]
                p += 8
            else:
                raise ValueError("unknown record type %r" % kind)
            records.append((name, code, value, offset))
        if right:
            walk(right, depth + 1)

    _, header = block(directory["DSDB"])
    walk(struct.unpack(">I", header[0:4])[0], 0)
    return records


def without_true(blob, key):
    """The binary plist `blob` with its single `true` object made `false`, when `key` is the only
    true value; None when that cannot be done safely."""
    original = plistlib.loads(blob)
    if [k for k, v in original.items() if v is True] != [key]:
        return None
    offset_size = blob[-26]
    object_count, _top, table = struct.unpack(">QQQ", blob[-24:])
    starts = [int.from_bytes(blob[table + i * offset_size:table + (i + 1) * offset_size], "big")
              for i in range(object_count)]
    trues = [s for s in starts if blob[s] == 0x09]      # 0x09 = true, 0x08 = false
    if len(trues) != 1:
        return None
    patched = bytearray(blob)
    patched[trues[0]] = 0x08
    expected = dict(original)
    expected[key] = False
    return bytes(patched) if plistlib.loads(bytes(patched)) == expected else None


def main(argv):
    if len(argv) < 4 or argv[1] not in ("check", "fix"):
        print(__doc__.strip().splitlines()[2], file=sys.stderr)
        return 2
    mode, path, icon_size = argv[1], argv[2], float(argv[3])
    wanted = {}
    for item in argv[4:]:
        name, xy = item.rsplit("=", 1)
        x, y = xy.split(",")
        wanted[name] = (int(x), int(y))
    with open(path, "rb") as handle:
        data = handle.read()
    records = {(name, code): (value, offset) for name, code, value, offset in read_records(data)}

    problems = []
    window = records.get((".", "bwsp"))
    view = records.get((".", "icvp"))
    if window is None:
        problems.append("no window settings")
    if view is None:
        problems.append("no icon view settings")
    else:
        options = plistlib.loads(view[0])
        if options.get("backgroundType") != 2:
            problems.append("no background picture")
        if "backgroundImageAlias" not in options and (".", "pBBk") not in records:
            problems.append("no reference to the background file")
        if float(options.get("iconSize", 0)) != icon_size:
            problems.append("icon size %g instead of %g" % (options.get("iconSize", 0), icon_size))
    for name, position in sorted(wanted.items()):
        location = records.get((name, "Iloc"))
        if location is None:
            problems.append("no position for %s" % name)
        elif struct.unpack(">II", location[0][:8]) != position:
            problems.append("%s is at %s instead of %s" % (name, struct.unpack(">II", location[0][:8]), position))

    if window is not None:
        settings = plistlib.loads(window[0])
        if settings.get("ShowTabView") is True:
            patched = without_true(window[0], "ShowTabView") if mode == "fix" else None
            if patched is not None:
                with open(path, "r+b") as handle:
                    handle.seek(window[1])
                    handle.write(patched)
                print("switched off the saved tab bar")
            else:
                print("note: the saved window shows a tab bar", file=sys.stderr)

    if problems:
        print("layout incomplete: " + "; ".join(problems))
        return 1
    print("layout ok: background picture, %g-point icons, %d icon positions" % (icon_size, len(wanted)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
