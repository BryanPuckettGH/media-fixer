#!/usr/bin/env python3
"""rt_helper.py - small tools for the Plex Fixer round-trip scripts (read-only on libraries).

    rt_helper.py listing ROOT OUT            sorted listing: "<relpath>\\t<size>" per file,
                                             "<relpath>/\\tDIR" per folder; OUT.mtime has mtimes
    rt_helper.py compare A B                 exit 0 when two listings are identical (path+size)
    rt_helper.py compare-mtimes A B          exit 0 when the files' mtimes are identical too
    rt_helper.py run-dir RESULT.json         the holding run folder named in an apply/tidy result
    rt_helper.py json-done LOG               run_dir of the last {"event":"done"} line in a log
    rt_helper.py newest-run HOLDING SUFFIX SINCE_EPOCH   newest "<stamp><SUFFIX>" run folder
    rt_helper.py preview-count LOG           preview_items in a --json-progress dry run log
    rt_helper.py check-jsonl STDOUT_FILE     stdout of a --json-progress run is JSON lines only
    rt_helper.py check-pristine MANIFEST SECTION LISTING   library still exactly as generated?
    rt_helper.py plan-check PLAN.json        movie plan: what an automatic run would still do
    rt_helper.py tv-plan-check PLAN.json     the same for a tv-plan.json
    rt_helper.py analyze --manifest M --library LIB --after-lib L --after-holding H
                         --r1 DIR [--r2 DIR] [--r3 DIR] [--section movies|tv] --out FILE
                                             compare what the engine did with EXPECTED

Standard library only, Python 3.9+, one process. Never writes inside a library.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import re
import sys
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

STAGE1 = ("duplicate", "junk", "sample", "leftover")


# ---------------------------------------------------------------------------
# listings
# ---------------------------------------------------------------------------

def walk_listing(root: str) -> Tuple[Dict[str, int], Dict[str, int], List[str]]:
    """({file relpath: size}, {file relpath: mtime_ns}, [dir relpaths]) - NFC paths."""
    files, mtimes, dirs = {}, {}, []
    if not os.path.isdir(root):
        return files, mtimes, dirs
    for folder, subdirs, names in os.walk(root, followlinks=False):
        rel_folder = os.path.relpath(folder, root)
        rel_folder = "" if rel_folder == "." else rel_folder
        for d in subdirs:
            dirs.append(unicodedata.normalize("NFC", os.path.join(rel_folder, d)))
        for n in names:
            p = os.path.join(folder, n)
            try:
                st = os.lstat(p)
            except OSError:
                continue
            rel = unicodedata.normalize("NFC", os.path.join(rel_folder, n))
            files[rel] = st.st_size
            mtimes[rel] = st.st_mtime_ns
    return files, mtimes, sorted(dirs)


def cmd_listing(args) -> int:
    files, mtimes, dirs = walk_listing(args.root)
    lines = ["{}\t{}".format(p, s) for p, s in files.items()] + ["{}/\tDIR".format(d) for d in dirs]
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write("\n".join(sorted(lines)) + ("\n" if lines else ""))
    with open(args.out + ".mtime", "w", encoding="utf-8") as fh:
        fh.write("\n".join("{}\t{}".format(p, m) for p, m in sorted(mtimes.items())) + "\n")
    print("{} files ({} bytes), {} folders -> {}".format(len(files), sum(files.values()), len(dirs),
                                                          args.out))
    return 0


def read_listing(path: str) -> Dict[str, str]:
    out = {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.rstrip("\n")
            if not line:
                continue
            p, _, v = line.rpartition("\t")
            out[p] = v
    return out


def cmd_compare(args) -> int:
    a, b = read_listing(args.a), read_listing(args.b)
    missing = sorted(set(a) - set(b))
    extra = sorted(set(b) - set(a))
    changed = sorted(p for p in set(a) & set(b) if a[p] != b[p])
    if not (missing or extra or changed):
        print("identical: {} entries".format(len(a)))
        return 0
    print("DIFFERENT: {} missing, {} extra, {} changed size".format(len(missing), len(extra), len(changed)))
    for title, items, fmt in (("missing (in the first listing only)", missing, lambda p: "{}  [{}]".format(p, a[p])),
                              ("extra (in the second listing only)", extra, lambda p: "{}  [{}]".format(p, b[p])),
                              ("changed size", changed, lambda p: "{}  {} -> {}".format(p, a[p], b[p]))):
        if items:
            print("  {}:".format(title))
            for p in items[:60]:
                print("    " + fmt(p))
            if len(items) > 60:
                print("    ... and {} more".format(len(items) - 60))
    return 1


def cmd_compare_mtimes(args) -> int:
    a, b = read_listing(args.a + ".mtime"), read_listing(args.b + ".mtime")
    diff = sorted(p for p in set(a) & set(b) if a[p] != b[p])
    if not diff:
        print("all {} common files have the same modification time".format(len(set(a) & set(b))))
        return 0
    print("{} files have a different modification time:".format(len(diff)))
    for p in diff[:30]:
        print("    {}".format(p))
    return 1


# ---------------------------------------------------------------------------
# run folders
# ---------------------------------------------------------------------------

def cmd_run_dir(args) -> int:
    try:
        with open(args.result, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return 1
    run_dir = (data.get("header") or {}).get("run_dir") or data.get("run_dir")
    if not run_dir and data.get("journal"):
        run_dir = os.path.dirname(data["journal"])
    if not run_dir:
        return 1
    print(run_dir)
    return 0


def cmd_json_done(args) -> int:
    run_dir = None
    try:
        with open(args.log, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if isinstance(ev, dict) and ev.get("event") == "done":
                    run_dir = ev.get("run_dir") or (os.path.dirname(ev["journal"]) if ev.get("journal") else None) or run_dir
    except OSError:
        return 1
    if not run_dir:
        return 1
    print(run_dir)
    return 0


def cmd_check_pristine(args) -> int:
    """Is the library exactly as make_messy_library.sh made it (files + sizes from manifest.json)?"""
    manifest = load(args.manifest)
    prefix = args.section.rstrip("/") + "/"
    want = {e["rel"][len(prefix):]: str(e["size"]) for e in manifest["entries"] if e["rel"].startswith(prefix)}
    have = {p: v for p, v in read_listing(args.listing).items() if v != "DIR"}
    missing = sorted(set(want) - set(have))
    extra = sorted(set(have) - set(want))
    changed = sorted(p for p in set(want) & set(have) if want[p] != have[p])
    if not (missing or extra or changed):
        print("PRISTINE: the library is exactly as the test rig made it ({} files)".format(len(want)))
        return 0
    print("NOT PRISTINE: {} missing, {} extra, {} changed (rebuild it with make_messy_library.sh --replace)"
          .format(len(missing), len(extra), len(changed)))
    for p in (missing + extra + changed)[:10]:
        print("    " + p)
    return 1


def cmd_check_jsonl(args) -> int:
    """--json-progress contract: stdout has ONLY JSON objects with an "event", ending in done/error."""
    bad, events, last = [], collections.Counter(), None
    try:
        with open(args.file, encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()
    except OSError as exc:
        print("JSONL_BAD cannot read {}: {}".format(args.file, exc))
        return 1
    for i, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            bad.append((i, line))
            continue
        if not isinstance(ev, dict) or "event" not in ev:
            bad.append((i, line))
            continue
        events[ev["event"]] += 1
        if ev["event"] in ("done", "error"):
            last = ev
    if bad:
        for i, line in bad[:5]:
            print("JSONL_BAD line {}: {}".format(i, line[:200]))
        return 1
    if last is None:
        print("JSONL_BAD no done/error event (events: {})".format(dict(events)))
        return 1
    extra = {k: last.get(k) for k in ("command", "exit", "run_dir", "report_dir", "preview") if k in last}
    if isinstance(last.get("preview_items"), list):
        extra["preview_items"] = len(last["preview_items"])
    print("JSONL_OK {} lines, events {}, last {}: {}".format(sum(events.values()), dict(events), last["event"],
                                                          json.dumps(extra, ensure_ascii=False)))
    return 0


def cmd_preview_count(args) -> int:
    """Number of preview_items in the last {"event":"done"} line of a --json-progress log."""
    n = None
    try:
        with open(args.log, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if isinstance(ev, dict) and ev.get("event") == "done" and isinstance(ev.get("preview_items"), list):
                    n = len(ev["preview_items"])
    except OSError:
        pass
    print("PREVIEW_ITEMS={}".format("?" if n is None else n))
    return 0 if n is not None else 1


def cmd_newest_run(args) -> int:
    best = None
    try:
        names = os.listdir(args.holding)
    except OSError:
        return 1
    for n in names:
        p = os.path.join(args.holding, n)
        if not os.path.isdir(p) or not re.match(r"^\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d" + re.escape(args.suffix)
                                                 + r"( \(\d+\))?$", n):
            continue
        m = os.stat(p).st_mtime
        if m + 1 < float(args.since):
            continue
        if best is None or m > best[0]:
            best = (m, p)
    if not best:
        return 1
    print(best[1])
    return 0


# ---------------------------------------------------------------------------
# plan checks
# ---------------------------------------------------------------------------

def load(path: str) -> Dict[str, Any]:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def cmd_plan_check(args) -> int:
    plan = load(args.plan)
    s = plan.get("summary") or {}
    ops = plan.get("operations") or []
    by = collections.Counter((o.get("op"), o.get("category"), o.get("status")) for o in ops)
    auto_clean = [o for o in ops if o.get("op") == "to_holding" and o.get("category") in STAGE1
                  and o.get("status") == "auto"]
    any_clean = [o for o in ops if o.get("op") == "to_holding"]
    renames = [o for o in ops if o.get("op") == "move"]
    print("summary: movies={} folders_to_tidy={} duplicate_groups={} (auto {}, review {}) copies_to_remove={} "
          "junk_files={} sample_files={} cleanup_files={} low_quality={} unreadable={} needs_lookup={} "
          "collections={}".format(
              s.get("movies"), s.get("folders_to_tidy"), s.get("duplicate_groups"), s.get("duplicate_auto"),
              s.get("duplicate_review"), s.get("copies_to_remove"), s.get("junk_files"), s.get("sample_files"),
              s.get("cleanup_files"), s.get("low_quality_movies"), s.get("unreadable"), s.get("needs_lookup"),
              s.get("collections")))
    print("operations by (op, category, status):")
    for k, v in sorted(by.items(), key=lambda kv: tuple(str(x) for x in kv[0])):
        print("    {:<16} {:<12} {:<7} {}".format(*(str(x) for x in k), v))
    if args.verbose:
        for o in any_clean:
            print("    hold [{}/{}] {}  ({})".format(o.get("category"), o.get("status"), o.get("src"),
                                                    o.get("reason")))
        for o in renames:
            print("    move [{}/{}] {} -> {}".format(o.get("category"), o.get("status"), o.get("src"), o.get("dst")))
    print("AUTO_CLEANUP_LEFT={}".format(len(auto_clean)))
    print("ANY_CLEANUP_LEFT={}".format(len(any_clean)))
    print("FOLDERS_TO_TIDY={}".format(s.get("folders_to_tidy")))
    print("RENAMES_IN_PLAN={}".format(len(renames)))
    return 0 if not auto_clean else 1


def cmd_tv_plan_check(args) -> int:
    plan = load(args.plan)
    s = plan.get("summary") or {}
    ops = plan.get("operations") or []
    by = collections.Counter((o.get("op"), o.get("category"), o.get("status")) for o in ops)
    auto_ops = [o for o in ops if o.get("status") == "auto" and o.get("op") in ("move", "to_holding")]
    print("summary: " + json.dumps(s, ensure_ascii=False)[:1500])
    print("operations by (op, category, status):")
    for k, v in sorted(by.items(), key=lambda kv: tuple(str(x) for x in kv[0])):
        print("    {:<16} {:<12} {:<7} {}".format(*(str(x) for x in k), v))
    if args.verbose:
        for o in ops:
            if o.get("op") in ("move", "to_holding"):
                print("    {} [{}/{}] {} -> {}".format(o.get("op"), o.get("category"), o.get("status"),
                                                      o.get("src"), o.get("dst")))
    print("AUTO_OPS_LEFT={}".format(len(auto_ops)))
    print("ANY_OPS_LEFT={}".format(sum(1 for o in ops if o.get("op") in ("move", "to_holding"))))
    return 0 if not auto_ops else 1


# ---------------------------------------------------------------------------
# analysis: what did the engine do with each item of the messy library?
# ---------------------------------------------------------------------------

QUALITY_TAG_RE = re.compile(r"\s*\[(?:4K HDR|4K|1080p|720p|SD|576p|480p|360p|HDR)\]\s*$", re.IGNORECASE)


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.replace("½", "1/2")
    return re.sub(r"[^a-z0-9]+", "", s.lower())


def strip_tags(component: str) -> str:
    c = component
    while True:
        new = QUALITY_TAG_RE.sub("", c)
        if new == c:
            return c.strip()
        c = new


def folder_matches(actual_dir: str, expected: str) -> bool:
    a = [strip_tags(p) for p in actual_dir.split("/") if p]
    e = [p for p in expected.split("/") if p]
    if len(a) != len(e):
        return False
    return all(norm(x) == norm(y) for x, y in zip(a, e))


def build_size_index(listing: Dict[str, str]) -> Dict[int, List[str]]:
    idx = collections.defaultdict(list)
    for p, v in listing.items():
        if v != "DIR":
            idx[int(v)].append(p)
    return idx


class Tracker:
    """Where did each original file end up (library or holding), found by its size."""

    def __init__(self, section_prefix: str, after_lib: Dict[str, str], after_holding: Dict[str, str]):
        self.prefix = section_prefix
        self.lib = build_size_index(after_lib)
        self.hold = build_size_index(after_holding)
        self.after_lib = after_lib

    def where(self, entry: Dict[str, Any]) -> Tuple[str, List[str]]:
        size = entry["size"]
        orig = entry["rel"][len(self.prefix):]
        lib_hits = self.lib.get(size, [])
        hold_hits = self.hold.get(size, [])
        if orig in lib_hits:
            return "same", [orig] + [p for p in lib_hits if p != orig]
        if lib_hits and hold_hits:
            return "both", lib_hits + ["(holding) " + h for h in hold_hits]
        if lib_hits:
            return "moved", lib_hits
        if hold_hits:
            return "holding", hold_hits
        return "missing", []


def video_unit_ids(plan: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    units = {}
    for u in (plan.get("scan") or {}).get("units") or []:
        for v in u.get("videos") or []:
            units[v.get("relpath")] = u
    return units


def analyze_movies(args, manifest, after_lib, after_hold, out) -> Tuple[int, int]:
    prefix = "Movies/"
    tr = Tracker(prefix, after_lib, after_hold)
    entries = [e for e in manifest["entries"] if e["rel"].startswith(prefix)]
    r1 = load(os.path.join(args.r1, "plan.json"))
    r3 = load(os.path.join(args.r3, "plan.json")) if args.r3 and os.path.isfile(os.path.join(args.r3, "plan.json")) else None
    good, bad = [], []

    # final folder of each film's kept main video(s)
    film_final = collections.defaultdict(list)
    film_orig_dir = {}
    for e in entries:
        if e["kind"] in ("video", "broken"):
            state, hits = tr.where(e)
            lib_hits = [h for h in hits if not h.startswith("(holding)")]
            if state in ("same", "moved", "both") and lib_hits:
                film_final[e.get("film")].append(os.path.dirname(lib_hits[0]))
            film_orig_dir[e["rel"][len(prefix):]] = os.path.dirname(e["rel"][len(prefix):])

    rows = []
    for e in entries:
        rel = e["rel"][len(prefix):]
        state, hits = tr.where(e)
        exp = e.get("expect")
        verdict, detail = "?", ""
        final = hits[0] if hits else ""
        if exp == "keep":
            if state in ("same", "moved", "both"):
                lib_hit = [h for h in hits if not h.startswith("(holding)")][0]
                ok_place = folder_matches(os.path.dirname(lib_hit), e.get("expect_folder") or "")
                verdict = "OK" if ok_place else "MESSY"
                detail = lib_hit if ok_place else "{}   (expected folder: {}/)".format(lib_hit, e.get("expect_folder"))
            elif state == "holding":
                verdict, detail = "WRONG", "moved to holding but should be kept: " + hits[0]
            else:
                verdict, detail = "LOST", "not found anywhere (size {})".format(e["size"])
        elif exp == "holding":
            if state == "holding":
                verdict, detail = "OK", "in holding"
            elif state == "missing":
                verdict, detail = "LOST", "not found anywhere"
            else:
                verdict, detail = "LEFT", "still in the library: " + [h for h in hits if not h.startswith("(holding)")][0]
        elif exp == "follow":
            film = e.get("film")
            dests = film_final.get(film, [])
            lib_hits = [h for h in hits if not h.startswith("(holding)")]
            if state == "holding":
                # fine when the video it belonged to went to holding too (a removed copy)
                own_dir = os.path.dirname(rel)
                vids_here = [p for p, d in film_orig_dir.items() if d == own_dir or own_dir.startswith(d + "/")]
                gone = vids_here and all(tr.where({"rel": prefix + v, "size": next(x["size"] for x in entries if x["rel"] == prefix + v)})[0] == "holding" for v in vids_here)
                if gone:
                    verdict, detail = "OK", "went to holding with its (removed) copy"
                elif e["kind"] == "artwork":
                    verdict, detail = "NOTE", "artwork sent to holding (spare copy?): " + hits[0]
                else:
                    verdict, detail = "WRONG", "sent to holding, but its movie is kept: " + hits[0]
            elif lib_hits:
                d = os.path.dirname(lib_hits[0])
                coll_art = (str(e.get("art_type", "")).startswith("movieset-") and "/" not in d and d
                            and os.path.basename(lib_hits[0]) in ("poster.jpg", "fanart.jpg")
                            and any(x.startswith(d + "/") for x in dests))
                if any(d == x or d.startswith(x + "/") for x in dests):
                    verdict, detail = "OK", lib_hits[0]
                elif coll_art:
                    verdict, detail = "OK", "became the collection's art: " + lib_hits[0]
                else:
                    verdict, detail = "MESSY", "{}   (its movie is in: {})".format(lib_hits[0], ", ".join(dests) or "?")
            else:
                verdict, detail = "LOST", "not found anywhere"
        elif exp == "flag":
            units = video_unit_ids(r1)
            flags = [f for f in r1.get("quality_flags") or [] if f.get("unit_id") == rel]
            in_lib = state in ("same", "moved", "both")
            verdict = "OK" if in_lib and flags else ("WRONG" if not in_lib else "MISSED")
            detail = "{}; flags: {}".format("kept" if in_lib else "REMOVED",
                                           ", ".join("{} ({})".format(f.get("problem"), f.get("suggested_action")) for f in flags) or "none")
            if rel not in units and not flags:
                detail += "; not even a movie unit in the plan"
        elif exp == "leave":
            verdict = "OK" if state == "same" else "WRONG"
            detail = "untouched" if state == "same" else "moved: {}".format(hits)
        rows.append((verdict, e["kind"], rel, detail, e.get("note") or ""))

    for d in manifest.get("dirs") or []:
        if not d["rel"].startswith(prefix):
            continue
        rel = d["rel"][len(prefix):]
        still = (rel + "/") in after_lib
        rows.append(("OK" if not still else "LEFT", "empty_dir", rel + "/",
                     "removed from the library" if not still else "still in the library", d.get("note") or ""))

    # copied subtitles (a removed copy's extra language next to the kept copy)
    for e in entries:
        if e.get("film") == "inception" and e.get("lang") == "es":
            hits = tr.lib.get(e["size"], [])
            keep_dirs = film_final.get("inception", [])
            ok = any(os.path.dirname(h) in keep_dirs for h in hits)
            rows.append(("OK" if ok else "MISSED", "subtitle-copy", "(Spanish subtitle of the removed 1080p Inception)",
                         "copied next to the kept 4K copy: {}".format(hits) if ok else "no Spanish subtitle next to the kept copy",
                         "README promise: extra subtitle languages are copied next to the kept copy"))

    # headline checks ------------------------------------------------------------
    hp = [e for e in entries if e["kind"] == "video" and str(e.get("film", "")).startswith("hp")]
    hp_in = []
    for e in hp:
        state, hits = tr.where(e)
        lib_hits = [h for h in hits if not h.startswith("(holding)")]
        if lib_hits and lib_hits[0].split("/")[0] == "Harry Potter":
            hp_in.append(e)
    headline = []
    headline.append(("Harry Potter films in one 'Harry Potter/' folder", "{}/8".format(len(hp_in)), len(hp_in) == 8))
    trailing = [p for p in after_lib if p.split("/")[0] == "Harry Potter "]
    headline.append(("old 'Harry Potter ' folder (trailing space) gone", "gone" if not trailing else "still there", not trailing))

    def kept(film, copy):
        for e in entries:
            if e.get("film") == film and e.get("copy") == copy and e["kind"] == "video":
                return tr.where(e)[0] in ("same", "moved", "both")
        return None

    headline.append(("Inception: 4K kept, 1080p and 720p removed",
                     "4K {} / 1080p {} / 720p {}".format(*("kept" if kept("inception", c) else "removed" for c in ("4K", "1080p", "720p"))),
                     kept("inception", "4K") and not kept("inception", "1080p") and not kept("inception", "720p")))
    matrix_status = next((g.get("status") for g in r1.get("groups") or [] if "matrix" in str(g.get("group_id", "")).lower()), None)
    m_ok = kept("matrix", "1080p") and not kept("matrix", "720p")
    headline.append(("The Matrix (name-only duplicate): 1080p kept, 720p removed",
                     "1080p {} / 720p {} (engine group status: {})".format(
                         *("kept" if kept("matrix", c) else "removed" for c in ("1080p", "720p")), matrix_status),
                     True if m_ok else ("NOTE" if matrix_status == "review" and kept("matrix", "1080p") else False)))
    headline.append(("Interstellar (same quality): higher bit rate kept, other removed",
                     "hi {} / lo {}".format(*("kept" if kept("interstellar", c) else "removed" for c in ("1080p-hi", "1080p-lo"))),
                     kept("interstellar", "1080p-hi") and not kept("interstellar", "1080p-lo")))
    headline.append(("Gladiator Extended kept next to the theatrical cut",
                     "theatrical {} / extended {}".format(*("kept" if kept("gladiator", c) else "removed" for c in ("1080s", "extended"))),
                     bool(kept("gladiator", "1080s") and kept("gladiator", "extended"))))
    headline.append(("Alien Director's Cut kept next to the theatrical cut",
                     "theatrical {} / DC {}".format(*("kept" if kept("alien", c) else "removed" for c in ("1080s", "dc"))),
                     bool(kept("alien", "1080s") and kept("alien", "dc"))))
    # an unreadable file must not get a quality tag the engine could not check
    for e in entries:
        if e["kind"] == "broken":
            state, hits = tr.where(e)
            lib_hits = [h for h in hits if not h.startswith("(holding)")]
            if lib_hits:
                tagged = bool(QUALITY_TAG_RE.search(os.path.splitext(os.path.basename(lib_hits[0]))[0]))
                renamed = lib_hits[0] != e["rel"][len(prefix):]
                headline.append(("unreadable file kept and not given an unchecked quality tag",
                                 "{}{}".format("renamed to " if renamed else "kept as ", lib_hits[0]),
                                 not tagged))
    junk_left = [r for r in rows if r[1] in ("junk", "sample") and r[0] == "LEFT"]
    headline.append(("junk files and samples removed", "{} left in the library{}".format(
        len(junk_left), (": " + "; ".join(r[2] for r in junk_left))[:300] if junk_left else ""), not junk_left))
    sys_left = [r for r in rows if r[1] == "system" and r[0] == "LEFT"]
    headline.append(("hidden system files (.DS_Store, Thumbs.db) removed", "{} left{}".format(
        len(sys_left), (": " + "; ".join(r[2] for r in sys_left))[:300] if sys_left else ""),
        True if not sys_left else "NOTE"))

    # messy names left at the top level of the library
    tops = sorted({p.split("/")[0] for p in after_lib})
    messy_tops = [t for t in tops if not re.search(r"\(\d{4}\)", t) and t not in
                  {"Harry Potter", "Kung Fu Panda", "Top Gun", "The Lion King", "Pending Files", ".deletedByTMM",
                   "X-Men", "Alien", "The Matrix", "The Dark Knight", "The Godfather", "Avatar",
                   "The Fast and the Furious", ".DS_Store"}]
    headline.append(("top-level names without '(Year)' (not collections)", "{}: {}".format(len(messy_tops), "; ".join(messy_tops)[:400]),
                     not messy_tops))

    counts = collections.Counter(r[0] for r in rows)
    out.append("MOVIES - what the engine did with the messy library (traced by file size)")
    out.append("=" * 78)
    for title, value, ok in headline:
        out.append("  [{}] {}: {}".format("NOTE" if ok == "NOTE" else ("GOOD" if ok else "BAD "), title, value))
    out.append("")
    out.append("  per-item verdicts: " + ", ".join("{} {}".format(v, k) for k, v in sorted(counts.items())))
    out.append("")
    order = {"LOST": 0, "WRONG": 1, "LEFT": 2, "MESSY": 3, "MISSED": 4, "NOTE": 5, "OK": 6, "?": 7}
    for verdict, kind, rel, detail, note in sorted(rows, key=lambda r: (order.get(r[0], 9), r[2])):
        out.append("  {:<6} {:<12} {}".format(verdict, kind, rel))
        if verdict != "OK" or args.verbose:
            out.append("         -> {}".format(detail))
            if note:
                out.append("            ({})".format(note))
    # engine's own view -----------------------------------------------------------------
    out.append("")
    out.append("  The engine's first scan (r1) in short:")
    for g in r1.get("groups") or []:
        mem = "; ".join("{} {} {}".format(m.get("action"), m.get("tier_label") or m.get("tier") or "", m.get("unit_id"))
                        for m in g.get("members") or [])
        out.append("    group [{}] {} ({}): {}".format(g.get("status"), g.get("title") or g.get("group_id"),
                                                     g.get("kind"), mem[:600]))
    for f in r1.get("quality_flags") or []:
        out.append("    flag {} -> {}: {}".format(f.get("problem"), f.get("suggested_action"), f.get("unit_id")))
    nl = r1.get("needs_lookup") or []
    if nl:
        out.append("    needs online lookup: {}".format("; ".join(nl)))
    cols = r1.get("collections") or {}
    out.append("    collections planned: {}".format(", ".join("{} ({})".format(k, len(v)) for k, v in sorted(cols.items()))))
    if r3 is not None:
        lay = [l for l in r3.get("layout") or [] if l.get("changed")]
        if lay:
            out.append("")
            out.append("  Still planned as 'changed' in the last scan (r3) ({}):".format(len(lay)))
            for l in lay[:40]:
                out.append("    {} -> {}  {}".format(l.get("current_folder"), l.get("target_folder"),
                                                    "; ".join(l.get("notes") or [])[:200]))
    tidy_res = os.path.join(args.r2, "tidy-result.json") if args.r2 else None
    if tidy_res and os.path.isfile(tidy_res):
        tr2 = load(tidy_res)
        left = tr2.get("movies_left_as_they_are") or {}
        if left:
            out.append("")
            out.append("  Tidy left these movies as they were ({}):".format(len(left)))
            for k, v in sorted(left.items()):
                out.append("    {}  ({})".format(k, v))
    return (sum(1 for _, _, ok in headline if ok is True),
            sum(1 for _, _, ok in headline if ok is False))


def analyze_tv(args, manifest, after_lib, after_hold, out) -> Tuple[int, int]:
    prefix = "TV Shows/"
    tr = Tracker(prefix, after_lib, after_hold)
    entries = [e for e in manifest["entries"] if e["rel"].startswith(prefix)]
    rows = []
    for e in entries:
        rel = e["rel"][len(prefix):]
        state, hits = tr.where(e)
        lib_hits = [h for h in hits if not h.startswith("(holding)")]
        exp = e.get("expect")
        verdict, detail = "?", ""
        if exp == "keep":
            if lib_hits:
                final = lib_hits[0]
                target = e.get("expect_target") or ""
                parts = final.split("/")
                want_show = target.split("/")[0].split(" - ")[0]
                want_title = re.sub(r"\s*\(\d{4}\)$", "", want_show)
                got_show = strip_tags(parts[0]) if parts else ""
                got_title = re.sub(r"\s*\(\d{4}\)$", "", got_show)
                show_ok = norm(got_title) == norm(want_title)
                year_ok = norm(got_show) == norm(want_show)
                if e.get("air_date"):
                    name_ok = e["air_date"] in parts[-1]
                    season_ok = True
                else:
                    code = "s{:02d}e{:02d}".format(e["season"], e["episodes"][0])
                    name_ok = code in parts[-1].lower()
                    season_ok = len(parts) >= 3 and re.fullmatch(r"Season {:02d}".format(e["season"]), parts[-2]) is not None
                verdict = "OK" if (show_ok and name_ok and season_ok) else "MESSY"
                if verdict == "OK" and not year_ok:
                    verdict = "NOYEAR"
                detail = final if verdict == "OK" else "{}   (expected like: {})".format(final, target)
            elif state == "holding":
                verdict, detail = "WRONG", "moved to holding but should be kept: " + hits[0]
            else:
                verdict, detail = "LOST", "not found anywhere"
        elif exp in ("holding", "holding_or_follow"):
            if state == "holding":
                verdict, detail = "OK", "in holding"
            elif lib_hits:
                verdict = "LEFT" if exp == "holding" else "OK"
                detail = "still in the library: " + lib_hits[0]
            else:
                verdict, detail = "LOST", "not found anywhere"
        elif exp == "follow":
            if lib_hits:
                verdict, detail = "OK?", lib_hits[0]
            elif state == "holding":
                verdict, detail = "WRONG", "sent to holding: " + hits[0]
            else:
                verdict, detail = "LOST", "not found anywhere"
        elif exp == "flag":
            verdict = "OK" if lib_hits else "WRONG"
            detail = "kept" if lib_hits else "removed: {}".format(hits)
        elif exp == "leave":
            verdict = "OK" if state == "same" else "WRONG"
            detail = "untouched" if state == "same" else "moved: {}".format(hits)
        rows.append((verdict, e["kind"], rel, detail, e.get("note") or ""))
    for d in manifest.get("dirs") or []:
        if d["rel"].startswith(prefix):
            rel = d["rel"][len(prefix):]
            still = (rel + "/") in after_lib
            rows.append(("OK" if not still else "LEFT", "empty_dir", rel + "/",
                         "removed" if not still else "still in the library", d.get("note") or ""))
    tops = sorted({p.split("/")[0] for p in after_lib if "/" in p})
    headline = []
    eps = [r for r in rows if r[1] in ("episode", "special")]
    placed = [r for r in eps if r[0] in ("OK", "NOYEAR")]
    headline.append(("episodes in <Show>/Season NN/<Show> - sNNeNN ... (year ignored)",
                     "{}/{}".format(len(placed), len(eps)), len(placed) == len(eps)))
    with_year = [r for r in eps if r[0] == "OK"]
    headline.append(("show folders carry the right year (Breaking Bad (2008), The Office (US) (2005) ...)",
                     "{}/{} episodes; show folders now: {}".format(len(with_year), len(eps), ", ".join(tops)[:300]),
                     len(with_year) == len(eps)))
    odd = sorted({"/".join(p.split("/")[:2]) for p in after_lib
                  if p.count("/") >= 2 and not re.fullmatch(r"Season \d{2,4}", p.split("/")[1])
                  and p.split("/")[0] not in ("Pending Files",) and not p.split("/")[0].startswith(".")})
    headline.append(("no leftover non-standard season folders (Season 1, S02, Specials, Series 1, release folders)",
                     "; ".join(odd)[:300] or "none", not odd))
    for e in entries:
        if e["kind"] == "broken":
            state, hits = tr.where(e)
            lib_hits = [h for h in hits if not h.startswith("(holding)")]
            if lib_hits:
                tagged = bool(QUALITY_TAG_RE.search(os.path.splitext(os.path.basename(lib_hits[0]))[0]))
                headline.append(("unreadable episode not given an unchecked quality tag",
                                 lib_hits[0], not tagged))
    bb_tops = [t for t in tops if "breaking" in t.lower()]
    headline.append(("Breaking Bad in exactly one show folder", ", ".join(bb_tops) or "none", len(bb_tops) == 1))
    off_tops = [t for t in tops if "office" in t.lower()]
    headline.append(("The Office (US) in exactly one show folder", ", ".join(off_tops) or "none", len(off_tops) == 1))
    left_junk = [r for r in rows if r[1] in ("junk", "system", "sample") and r[0] == "LEFT"]
    headline.append(("junk, system files and samples removed", "{} left".format(len(left_junk)), not left_junk))
    specials = [r for r in rows if r[1] == "special"]
    headline.append(("short specials kept as specials in Season 00 (not samples)",
                     ", ".join("{}: {}".format(r[2], r[0]) for r in specials), all(r[0] in ("OK", "NOYEAR") for r in specials)))
    daily = [r for r in rows if r[1] == "episode" and "daily" in r[2].lower()]
    headline.append(("daily show keeps its own year (The Daily Show (1996)), not the air date's",
                     "; ".join(r[3].split("   ")[0] for r in daily)[:300], all(r[0] == "OK" for r in daily)))
    counts = collections.Counter(r[0] for r in rows)
    out.append("TV SHOWS - what the engine did with the messy library (traced by file size)")
    out.append("=" * 78)
    for title, value, ok in headline:
        out.append("  [{}] {}: {}".format("GOOD" if ok else "BAD ", title, value))
    out.append("")
    out.append("  per-item verdicts: " + ", ".join("{} {}".format(v, k) for k, v in sorted(counts.items())))
    out.append("")
    order = {"LOST": 0, "WRONG": 1, "LEFT": 2, "MESSY": 3, "MISSED": 4, "NOYEAR": 5, "OK?": 6, "OK": 7, "?": 8}
    for verdict, kind, rel, detail, note in sorted(rows, key=lambda r: (order.get(r[0], 9), r[2])):
        out.append("  {:<6} {:<12} {}".format(verdict, kind, rel))
        if verdict not in ("OK",) or args.verbose:
            out.append("         -> {}".format(detail))
            if note:
                out.append("            ({})".format(note))
    return sum(1 for _, _, ok in headline if ok), sum(1 for _, _, ok in headline if not ok)


def cmd_analyze(args) -> int:
    manifest = load(args.manifest)
    after_lib = read_listing(args.after_lib)
    after_hold = read_listing(args.after_holding) if args.after_holding and os.path.isfile(args.after_holding) else {}
    out: List[str] = []
    if args.section == "movies":
        good, bad = analyze_movies(args, manifest, after_lib, after_hold, out)
    else:
        good, bad = analyze_tv(args, manifest, after_lib, after_hold, out)
    out.append("")
    out.append("HEADLINE: {} good, {} bad".format(good, bad))
    text = "\n".join(out) + "\n"
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write(text)
    print(text, end="")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("listing"); p.add_argument("root"); p.add_argument("out"); p.set_defaults(fn=cmd_listing)
    p = sub.add_parser("compare"); p.add_argument("a"); p.add_argument("b"); p.set_defaults(fn=cmd_compare)
    p = sub.add_parser("compare-mtimes"); p.add_argument("a"); p.add_argument("b"); p.set_defaults(fn=cmd_compare_mtimes)
    p = sub.add_parser("run-dir"); p.add_argument("result"); p.set_defaults(fn=cmd_run_dir)
    p = sub.add_parser("json-done"); p.add_argument("log"); p.set_defaults(fn=cmd_json_done)
    p = sub.add_parser("check-pristine"); p.add_argument("manifest"); p.add_argument("section")
    p.add_argument("listing"); p.set_defaults(fn=cmd_check_pristine)
    p = sub.add_parser("check-jsonl"); p.add_argument("file"); p.set_defaults(fn=cmd_check_jsonl)
    p = sub.add_parser("preview-count"); p.add_argument("log"); p.set_defaults(fn=cmd_preview_count)
    p = sub.add_parser("newest-run"); p.add_argument("holding"); p.add_argument("suffix"); p.add_argument("since")
    p.set_defaults(fn=cmd_newest_run)
    p = sub.add_parser("plan-check"); p.add_argument("plan"); p.add_argument("-v", "--verbose", action="store_true")
    p.set_defaults(fn=cmd_plan_check)
    p = sub.add_parser("tv-plan-check"); p.add_argument("plan"); p.add_argument("-v", "--verbose", action="store_true")
    p.set_defaults(fn=cmd_tv_plan_check)
    p = sub.add_parser("analyze")
    p.add_argument("--manifest", required=True); p.add_argument("--library", required=True)
    p.add_argument("--after-lib", required=True); p.add_argument("--after-holding")
    p.add_argument("--r1", required=True); p.add_argument("--r2"); p.add_argument("--r3")
    p.add_argument("--section", choices=("movies", "tv"), default="movies")
    p.add_argument("--out", required=True); p.add_argument("-v", "--verbose", action="store_true")
    p.set_defaults(fn=cmd_analyze)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
