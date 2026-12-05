#!/usr/bin/env python3
"""
Turn a card's Notion page into a card folder that make_audio.py can build.

The page needs one heading per track, like "### Track 3: The Magnet Quarry", with that track's
script below it. Anything under other headings (icons, recording tips...) is ignored.

Get the page text either way:
  - In Notion: ... menu > Export > Markdown, unzip, and pass the .md file, or
  - select the whole page, copy, and paste into a text file.

Usage:
    python3 import_card.py page.md --name card2_tapu_koko
    python3 import_card.py page.md --name card2_tapu_koko --notion https://www.notion.so/...
    pbpaste | python3 import_card.py - --name card2_tapu_koko      # straight from the clipboard (Mac)

Re-importing the same card (after you edit the page in Notion) rewrites its scripts and track
titles, keeps its pronunciations and sound settings in card.json, and then runs a check.
Old scripts are kept in scripts/previous/ so you can compare.
"""
import argparse, html, json, os, re, shutil, subprocess, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import env

HERE = os.path.dirname(os.path.abspath(__file__))
TRACK_HEAD = re.compile(r"^#{1,6}\s*\**\s*Track\s+(\d+)\s*[:.\-\u2013\u2014]\s*(.+?)\s*\**\s*$", re.I | re.M)
ANY_HEAD = re.compile(r"^#{1,6}\s", re.M)


def clean(body):
    """Notion markdown -> plain script text in the format make_audio.py reads."""
    t = body.replace("\r\n", "\n")
    # Verse lines joined with <br> (like Oak's poems): one line each, ending in a full stop so the voice pauses
    t = re.sub(r"\s*<br\s*/?>\s*", "\n", t, flags=re.I)
    t = re.sub(r"<[^>]+>", "", t)                      # <i>, <b>, <span ...> etc.
    t = html.unescape(t)
    t = re.sub(r"\\([\[\]*_#!.()\-+`>|~])", r"\1", t)   # Notion escapes: \[PAUSE 4s\] -> [PAUSE 4s]
    t = re.sub(r"\*\*(.+?)\*\*", r"\1", t)              # bold
    t = re.sub(r"(?<!\w)_(.+?)_(?!\w)", r"\1", t)        # _italic_
    lines = []
    for line in t.split("\n"):
        line = line.strip()
        if lines and line and lines[-1] and not re.search(r"[,;:.!?\u2026\]][*_]*$", lines[-1]):
            lines[-1] += "."                            # a line break inside a paragraph = a pause (no commas: the voice handles them badly)
        lines.append(line)
    t = "\n".join(lines)
    t = re.sub(r"\n{3,}", "\n\n", t).strip()
    return t + "\n"


def parse_page(text):
    title = None
    m = re.search(r"^#\s+(.+?)\s*$", text, re.M)
    if m:
        title = m.group(1).strip()
    heads = list(TRACK_HEAD.finditer(text))
    if not heads:
        sys.exit("No track headings found. Each track needs a heading like '### Track 1: The Title'.")
    tracks = {}
    for h in heads:
        start = h.end()
        nxt = ANY_HEAD.search(text, start)
        body = text[start:nxt.start() if nxt else len(text)]
        num = int(h.group(1))
        if num in tracks:
            sys.exit("Track %d appears twice on the page." % num)
        tracks[num] = (h.group(2).strip().strip("*").strip(), clean(body))
    return title, tracks


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("page", help="the page as a markdown/text file, or - to read it from stdin")
    ap.add_argument("--name", required=True, help="card folder name, e.g. card2_tapu_koko")
    ap.add_argument("--title", help="card title (default: the page's top heading)")
    ap.add_argument("--notion", help="link to the card's Notion page, saved in .env (kept out of git)")
    a = ap.parse_args()

    if not re.match(r"^[A-Za-z0-9_\-]+$", a.name):
        sys.exit("--name should be letters, numbers, _ and - only (e.g. card2_tapu_koko)")
    text = sys.stdin.read() if a.page == "-" else open(a.page, encoding="utf-8").read()
    page_title, tracks = parse_page(text)

    nums = sorted(tracks)
    if nums != list(range(1, len(nums) + 1)):
        print("Warning: track numbers are %s (expected 1 to %d with no gaps)" % (nums, len(nums)))
    for n in nums:
        if not re.search(r"\w", tracks[n][1]):
            print("Warning: track %d has no script text under its heading." % n)

    card_dir = os.path.join(HERE, "cards", a.name)
    scripts = os.path.join(card_dir, "scripts")
    cfg_path = os.path.join(card_dir, "card.json")
    cfg = {}
    if os.path.exists(cfg_path):
        cfg = json.load(open(cfg_path, encoding="utf-8"))
        old = [f for f in os.listdir(scripts) if f.endswith(".txt")] if os.path.isdir(scripts) else []
        if old:
            prev = os.path.join(scripts, "previous")
            os.makedirs(prev, exist_ok=True)
            for f in old:
                shutil.move(os.path.join(scripts, f), os.path.join(prev, f))
        print("Updating %s (old scripts moved to scripts/previous/)" % os.path.relpath(card_dir, HERE))
    else:
        print("Creating %s" % os.path.relpath(card_dir, HERE))
    os.makedirs(scripts, exist_ok=True)

    for n in nums:
        with open(os.path.join(scripts, "track%d.txt" % n), "w", encoding="utf-8") as f:
            f.write(tracks[n][1])
    with open(os.path.join(card_dir, "source.md"), "w", encoding="utf-8") as f:   # local copy of the page, kept out of git
        f.write(text)

    new = {
        "title": a.title or page_title or cfg.get("title") or a.name,
        "tracks": {str(n): tracks[n][0] for n in nums},
        "use_pronunciation_guide": cfg.get("use_pronunciation_guide", True),
        "pronunciations": cfg.get("pronunciations", {}),
        "sounds": cfg.get("sounds", {}),
    }
    if a.notion:
        env.set_card_url(a.name, a.notion)
        print("Saved the Notion link in .env (NOTION_CARDS -> %s)" % a.name)
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(new, f, indent=2, ensure_ascii=False)
        f.write("\n")
    print("Wrote %d track scripts and card.json\n" % len(nums), flush=True)
    subprocess.run([sys.executable, os.path.join(HERE, "make_audio.py"), a.name, "--check"])


if __name__ == "__main__":
    main()
