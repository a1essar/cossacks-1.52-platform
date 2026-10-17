#!/usr/bin/env python3
# Copy loose mission/history DLLs plus Sound/ and Tracks/ from the GOG Back to War install into
# web/data/en. Those files are not inside ALL.GSC. Canonical path = game-relative, UPPERCASE,
# forward-slash (matches the runtime request). Then regenerate web/data/en/manifest.txt from disk.
import os, shutil

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
GAME = "/Users/magomedesmurziev/Applications/Cossacks Back to War.app/Contents/SharedSupport/prefix/drive_c/GOG Games/Cossacks - Back To War"
WEB  = os.path.join(_ROOT, "web", "data")
EN   = os.path.join(WEB, "en")
# Loose files the GSCfmt archive does not contain. DLL roots are walked for *.dll only;
# Sound and Tracks are copied in full. Paths are stored UPPERCASE to match runtime lookups.
DLL_DIRS = ["Missions", "History_battl", "UserMissions", "Horizon"]
COPY_DIRS = ["Sound", "Tracks"]

def copy_file(src, canon):
    dst = os.path.join(EN, *canon.split("/"))
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copyfile(src, dst)
    return os.path.getsize(src)

def main():
    n = 0; bytes_ = 0; canons = set()
    for folder in DLL_DIRS:
        base = os.path.join(GAME, folder)
        if not os.path.isdir(base):
            continue
        for root, _, files in os.walk(base):
            for fn in files:
                if not fn.lower().endswith(".dll"):
                    continue
                src = os.path.join(root, fn)
                canon = os.path.relpath(src, GAME).replace("\\", "/").upper()
                bytes_ += copy_file(src, canon)
                canons.add(canon); n += 1
    print("shipped %d mission DLLs, %.1f MB -> data/en" % (n, bytes_/1e6))
    print("unique canonical DLL paths:", len(canons), "(should equal shipped count)")

    for folder in COPY_DIRS:
        base = os.path.join(GAME, folder)
        if not os.path.isdir(base):
            print("  missing loose dir:", folder)
            continue
        copied = 0
        for root, _, files in os.walk(base):
            for fn in files:
                src = os.path.join(root, fn)
                if not os.path.isfile(src):
                    continue
                canon = os.path.relpath(src, GAME).replace("\\", "/").upper()
                copy_file(src, canon)
                copied += 1
        print("copied %d files from %s" % (copied, folder))

    def walk(d):
        out = []
        for root, _, files in os.walk(d):
            for fn in files:
                if fn.lower() == "manifest.txt": continue
                out.append(os.path.relpath(os.path.join(root, fn), d).replace("\\", "/").upper())
        return out
    en = sorted(set(walk(EN)))
    with open(os.path.join(EN, "manifest.txt"), "w", newline="\n") as f: f.write("\n".join(en) + "\n")
    print("manifest regenerated  en:%d" % len(en))

if __name__ == "__main__":
    main()
