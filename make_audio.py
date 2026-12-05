#!/usr/bin/env python3
"""
Yoto card scripts -> one MP3 per track (for Yoto "Make Your Own" cards).
Voices come from Voicebox (https://voicebox.sh), which must be open while this runs.

Each card is a folder in cards/ with a card.json and scripts/trackN.txt files
(make one from a script page, e.g. a Notion export, with import_card.py).

Usage:
    python3 make_audio.py --list                  # show the cards
    python3 make_audio.py card2 --check           # missing sounds, unknown speakers, length estimate
    python3 make_audio.py card2                   # all tracks of card 2 -> cards/<card2...>/out/
    python3 make_audio.py card2 1 4               # only tracks 1 and 4
    python3 make_audio.py card2 5 --fresh         # brand-new voice takes for track 5 (ignores cache/)
    python3 make_audio.py card2 --stub            # robot-babble test run, no voices needed
    python3 make_audio.py --list-voices           # check the voices in config.py
    python3 make_audio.py card2 --yoto            # build, and upload each track to Yoto as it finishes
    python3 make_audio.py card2 4 6 --yoto-only   # upload tracks 4 and 6 from out/ without rebuilding

A card can be named by its folder name, the start of it ("card2"), or just its number ("2").
Edit config.py for voices, timing and sounds shared by all cards.
"""
import argparse, array, glob, json, os, re, shutil, subprocess, sys, tempfile, wave, math, random
import hashlib, time, urllib.request, urllib.error

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import config as C
import env
import yoto

SR = 44100  # working sample rate (mono, 16-bit)
CARDS_DIR = os.path.join(HERE, "cards")
SHARED_SOUNDS = os.path.join(HERE, "sounds")
GUIDE_DIR = os.path.join(HERE, "pronunciations")
SOUND_EXTS = ("mp3", "wav", "m4a", "ogg")


# ---------------------------------------------------------------- helpers
def run(cmd, **kw):
    r = subprocess.run(cmd, capture_output=True, text=True, **kw)
    if r.returncode != 0:
        raise RuntimeError("command failed: %s\n%s" % (" ".join(cmd), r.stderr[-1500:]))
    return r


def ffmpeg(*args):
    return run(["ffmpeg", "-y", "-loglevel", "error", *args])


def read_pcm(path):
    with wave.open(path, "rb") as w:
        assert w.getframerate() == SR and w.getnchannels() == 1 and w.getsampwidth() == 2
        a = array.array("h")
        a.frombytes(w.readframes(w.getnframes()))
        return a


def silence(seconds):
    return array.array("h", [0]) * int(SR * seconds)


def to_working_wav(src, dst, af=None, max_seconds=None):
    args = ["-i", src]
    if max_seconds:
        args += ["-t", str(max_seconds)]
    if af:
        args += ["-af", af]
    args += ["-ar", str(SR), "-ac", "1", "-sample_fmt", "s16", dst]
    ffmpeg(*args)


def safe_name(title):
    return re.sub(r"[^A-Za-z0-9]+", "_", title.replace("'", "").replace("’", "")).strip("_")


# ---------------------------------------------------------------- cards
class Card:
    def __init__(self, folder):
        self.dir = folder
        self.name = os.path.basename(folder)
        with open(os.path.join(folder, "card.json"), encoding="utf-8") as f:
            data = json.load(f)
        self.title = data.get("title", self.name)
        self.tracks = {int(k): v for k, v in data.get("tracks", {}).items()}
        self.pronunciations = data.get("pronunciations", {})
        self.use_guide = data.get("use_pronunciation_guide", False)
        self.sounds = data.get("sounds", {})
        self.music_lufs = data.get("music_lufs")
        self.notion_url = env.card_url(self.name)   # from NOTION_CARDS in .env, not in git

    def script(self, num):
        return os.path.join(self.dir, "scripts", "track%d.txt" % num)

    def out_dir(self, stub):
        return os.path.join(self.dir, "out_stub" if stub else "out")

    def mp3(self, num, stub):
        return os.path.join(self.out_dir(stub), "%02d_%s.mp3" % (num, safe_name(self.tracks[num])))


def all_cards():
    return sorted(os.path.dirname(p) for p in glob.glob(os.path.join(CARDS_DIR, "*", "card.json")))


def find_card(name):
    folders = all_cards()
    names = [os.path.basename(f) for f in folders]
    if name in names:
        return Card(folders[names.index(name)])
    if name.isdigit():
        name = "card" + name
    hits = [f for f, n in zip(folders, names)
            if n.startswith(name) and not n[len(name):len(name) + 1].isdigit()]
    if len(hits) == 1:
        return Card(hits[0])
    sys.exit("%s card %r. Cards: %s" % ("More than one" if hits else "No", name, ", ".join(names) or "none yet"))


# ---------------------------------------------------------------- script parsing
MUSIC_CUE = r"\[MUSIC:\s*([^\]]*?)\s*\]"
CUE = r"\[(PAUSE\s+[\d.]+s|[A-Z][A-Z0-9 '.\-]*)\]"
WORD_MARK = "\x00WORD:%s\x00"
MARKER = re.compile(MUSIC_CUE + "|" + CUE + r"|\x00WORD:([a-z0-9_]+)\x00")
MUSIC_ONLY = re.compile(r"^(?:\s*\[MUSIC:[^\]]*\]\s*)+$")
SPEAKER = re.compile(r"^([A-Z]+):\s*(.*)$", re.S)
STAGE = re.compile(r"\*\([^)]*\)\*\s*")
PHRASE_END = re.compile(r"(?<=[,;:—–.!?…])\s+")


def cue_sound(tag):
    """[TAPU KOKO] -> 'tapu_koko'"""
    return re.sub(r"[^a-z0-9]+", "_", tag.lower()).strip("_")


def add_say(events, speaker, txt):
    """Add a line, split at commas / sentence ends with a fixed pause between pieces
    (the voice engine doesn't reliably pause on its own). Tiny pieces are merged with the next."""
    if not C.SPLIT_PHRASES:
        events.append(("say", speaker, txt))
        return
    pieces, cur = [], ""
    for part in PHRASE_END.split(txt):
        cur = (cur + " " + part).strip()
        if len(re.findall(r"\w+", cur)) >= C.MIN_PHRASE_WORDS:
            pieces.append(cur)
            cur = ""
    if cur:
        if pieces and len(re.findall(r"\w+", cur)) < C.MIN_PHRASE_WORDS:
            pieces[-1] += " " + cur
        else:
            pieces.append(cur)
    for i, piece in enumerate(pieces):
        if not re.search(r"\w", piece):
            continue
        if i:
            prev = pieces[i - 1].rstrip()
            events.append(("pause", C.PAUSE_AT_SENTENCE if prev[-1:] in ".!?…" else C.PAUSE_AT_COMMA))
        events.append(("say", speaker, piece))


def apply_word_sounds(speaker, para):
    for ws in C.WORD_SOUNDS:
        p = ws["pattern"]
        run_of_words = re.compile(r"\b%s(?:-%s)*[!.…,]*\s*" % (p, p))
        if speaker == ws["speaker"]:
            # one sound per word, so "Bzzt-bzzt" plays it twice
            mark = " " + WORD_MARK % ws["sound"] + " "
            para = run_of_words.sub(lambda m: mark * len(re.findall(p, m.group(0))), para)
        else:
            para = run_of_words.sub(" ", para)
    return para


def parse_track(path):
    """Return a list of events: ("say", speaker, text) / ("pause", seconds) / ("sound", name) /
    ("music", song title). Paragraph breaks add a short natural pause."""
    raw = open(path, encoding="utf-8").read()
    events = []
    speaker = C.DEFAULT_SPEAKER
    prev_speaker = None
    for para in [p.strip() for p in re.split(r"\n\s*\n", raw) if p.strip()]:
        if MUSIC_ONLY.match(para):
            # a music cue on its own line adds no pause and doesn't change who is talking
            events.extend(("music", t) for t in re.findall(MUSIC_CUE, para))
            continue
        m = SPEAKER.match(para)
        if m:
            speaker, para = m.group(1), m.group(2)
        para = STAGE.sub("", para)
        para = para.replace("*", "")
        para = re.sub(r"\s*\n\s*", " ", para).strip()
        para = apply_word_sounds(speaker, para)
        if prev_speaker is not None:
            events.append(("pause", C.PAUSE_BETWEEN_SPEAKERS if speaker != prev_speaker else C.PAUSE_BETWEEN_PARAGRAPHS))
        prev_speaker = speaker
        pos = 0
        for mm in MARKER.finditer(para):
            txt = para[pos:mm.start()].strip()
            if re.search(r"\w", txt):
                add_say(events, speaker, txt)
            tag = mm.group(2)
            if mm.group(1) is not None:
                events.append(("music", mm.group(1)))
            elif tag is None:
                events.append(("sound", mm.group(3)))
            elif tag.startswith("PAUSE"):
                events.append(("pause", float(tag.split()[1].rstrip("s"))))
            else:
                events.append(("sound", cue_sound(tag)))
            pos = mm.end()
        txt = para[pos:].strip()
        if re.search(r"\w", txt):
            add_say(events, speaker, txt)
    return events


def word_re(word):
    # whole word only ("Mew" doesn't touch "Mewtwo"); works for names like "Nidoran\u2640" and "Mr. Mime"
    return re.compile(r"(?<!\w)%s(?!\w)" % re.escape(word))


def respell(text, table):
    for word in sorted(table, key=len, reverse=True):
        text = word_re(word).sub(table[word], text)
    return text


# A guide line: "- 0025 Pikachu (PEE-ka-choo) -> <b>Pee-ka-choo</b>" (Notion copy or markdown export)
GUIDE_LINE = re.compile(r"^\s*[-*]\s*(?:\d+\s+)?(.+?)\s*\((?:[^()]|\([^()]*\))*\)\s*(?:\u2192|->)\s*"
                        r"(?:<b>|\*\*)?\s*(.+?)\s*(?:</b>|\*\*)?\s*$")
_guide = None


def pronunciation_guide():
    """All name -> Voicebox spelling lines from pronunciations/*.md (the Notion guide pages)."""
    global _guide
    if _guide is None:
        _guide = {}
        for path in sorted(glob.glob(os.path.join(GUIDE_DIR, "*.md"))):
            for line in open(path, encoding="utf-8"):
                m = GUIDE_LINE.match(line)
                if m:
                    name, say = m.group(1).strip(), m.group(2).strip()
                    if name != say:
                        _guide[name] = say
    return _guide


def spoken_text(card, speaker, text):
    """What the voice is given. In order: the card's own pronunciations, then the shared guide
    (if the card turns it on), then config.py PRONUNCIATIONS (only for voices with respell: True)."""
    text = respell(text, card.pronunciations)
    if card.use_guide:
        text = respell(text, pronunciation_guide())
    if C.VOICES[speaker].get("respell"):
        text = respell(text, C.PRONUNCIATIONS)
    return text


def guide_hits(card, events):
    """Names from the guide that this card's lines will respell: {name: spelling}."""
    table = dict(pronunciation_guide()) if card.use_guide else {}
    table.update(card.pronunciations)
    said = " ".join(e[2] for e in events if e[0] == "say")
    return {w: table[w] for w in sorted(table) if word_re(w).search(said)}


# ---------------------------------------------------------------- synthesis
# ---- Voicebox (voicebox.sh): local REST API, the app must be running
_profiles = None


def vb_request(path, data=None, timeout=600, soft=False):
    """soft=True: return (None, None) on an HTTP error instead of quitting (used while polling)."""
    req = urllib.request.Request(
        C.VOICEBOX_URL + path,
        data=None if data is None else json.dumps(data).encode(),
        headers={"Content-Type": "application/json", "X-Voicebox-Client-Id": "yoto-audio"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.headers.get("Content-Type", ""), r.read()
    except urllib.error.HTTPError as e:
        if soft:
            return None, None
        detail = e.read().decode("utf-8", "replace")[:300]
        sys.exit("Voicebox error on %s: HTTP %s %s\n%s" % (path, e.code, e.reason, detail))
    except urllib.error.URLError as e:
        sys.exit("Can't reach Voicebox at %s (%s).\nOpen the Voicebox app (it must be running) and try again." % (C.VOICEBOX_URL, e))


def vb_profile_id(name):
    global _profiles
    if _profiles is None:
        _, body = vb_request("/profiles")
        data = json.loads(body)
        if isinstance(data, dict):
            data = data.get("profiles") or data.get("items") or []
        _profiles = {p["name"].strip().lower(): p["id"] for p in data}
    pid = _profiles.get(name.strip().lower())
    if not pid:
        sys.exit("No Voicebox profile named %r. Profiles found: %s" % (name, ", ".join(sorted(_profiles)) or "none"))
    return pid


FRESH = False  # set by --fresh: ignore cached lines and regenerate (overwrites the cache)


def voicebox_synth(speaker, text, out_wav):
    v = C.VOICES[speaker]
    body = {"text": text, "profile_id": vb_profile_id(v["profile"]), "language": "en"}
    body.update(C.VOICEBOX_EXTRA)
    body.update(v.get("voicebox_extra", {}))
    key = hashlib.sha1(json.dumps(body, sort_keys=True).encode()).hexdigest()
    cache = os.path.join(HERE, "cache", key + ".audio")
    if FRESH or not os.path.exists(cache):
        ctype, resp = vb_request("/generate", body)
        if "json" in ctype:
            meta = json.loads(resp)
            gid = meta.get("id") or meta.get("generation_id")
            audio = None
            for _ in range(300):  # the server answers before the audio is ready; poll until it is
                ct2, audio = vb_request("/audio/%s" % gid, soft=True)
                if audio and "json" not in (ct2 or ""):
                    break
                audio = None
                _, hist = vb_request("/history/%s" % gid, soft=True)
                if hist:
                    try:
                        h = json.loads(hist)
                    except ValueError:
                        h = {}
                    if str(h.get("status", "")).lower() in ("failed", "error", "cancelled"):
                        sys.exit("Voicebox failed on: %s\n%s" % (text[:60], h.get("error") or ""))
                time.sleep(2)
            if not audio:
                sys.exit("Voicebox generated nothing for: %s" % text[:60])
        else:
            audio = resp
        os.makedirs(os.path.dirname(cache), exist_ok=True)
        open(cache, "wb").write(audio)
    ffmpeg("-i", cache, out_wav)


def stub_synth(speaker, text, out_wav):
    """Fake 'voice' (pitched babble, one blip per word) so the whole pipeline can be tested."""
    base = {"ROTOM": 330, "KUKUI": 140, "OAK": 110}.get(speaker, 200)
    sr = 22050
    random.seed(len(text))
    out = array.array("h")
    for word in text.split():
        f = base * random.uniform(0.85, 1.25)
        n = int(sr * min(0.12 + 0.03 * len(word), 0.45))
        for i in range(n):
            env = math.sin(math.pi * i / n)
            out.append(int(9000 * env * math.sin(2 * math.pi * f * i / sr)))
        out.extend([0] * int(sr * 0.06))
    with wave.open(out_wav, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
        w.writeframes(out.tobytes())


# trim the silence the voice engine leaves at the start/end of each clip, so the pauses are exactly as set in config.py
TRIM = ("silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.03,areverse,"
        "silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.05,areverse")


def render_say(card, speaker, text, tmp, n, stub):
    v = C.VOICES[speaker]
    text = spoken_text(card, speaker, text)
    raw = os.path.join(tmp, "raw%d.wav" % n)
    (stub_synth if stub else voicebox_synth)(speaker, text, raw)
    out = os.path.join(tmp, "say%d.wav" % n)
    if v.get("fx_command"):
        # your own voice-pack step: a shell command that reads {in} and writes {out} (wav)
        mid = os.path.join(tmp, "pack%d.wav" % n)
        subprocess.run(v["fx_command"].format(**{"in": raw, "out": mid}), shell=True, check=True)
        to_working_wav(mid, out, TRIM + ("," + v["after_fx"] if v.get("after_fx") else ""))
    else:
        fx = v.get("fx")
        to_working_wav(raw, out, TRIM + ",aresample=22050" + ("," + fx if fx else ""))
    return read_pcm(out)


# ---------------------------------------------------------------- sounds
def sound_settings(card, name):
    s = dict(C.SOUND_DEFAULTS)
    s.update(C.SOUNDS.get(name, {}))
    s.update(card.sounds.get(name, {}))
    return s


_cry_index = None


def cry_index():
    """Pokémon cries in sounds/pokemon/ (folder name in any capitalisation), by cue name: 'Tapu Koko.wav' -> 'tapu_koko',
    'Nidoran (Female).wav' -> 'nidoran_female', 'Charizard (Mega X).wav' -> 'charizard_mega_x'."""
    global _cry_index
    if _cry_index is None:
        _cry_index = {}
        folders = [os.path.join(SHARED_SOUNDS, d) for d in sorted(os.listdir(SHARED_SOUNDS))
                   if d.lower() == "pokemon" and os.path.isdir(os.path.join(SHARED_SOUNDS, d))] \
            if os.path.isdir(SHARED_SOUNDS) else []
        for folder in folders:
            for f in sorted(os.listdir(folder)):
                stem, ext = os.path.splitext(f)
                if ext.lower().lstrip(".") in SOUND_EXTS:
                    _cry_index.setdefault(cue_sound(stem), os.path.join(folder, f))
    return _cry_index


def find_cry(name):
    idx = cry_index()
    for n in (name, re.sub(r"^alolan_", "", name)):   # [ALOLAN GEODUDE] -> Geodude.wav
        if n in idx:
            return idx[n]
        forms = sorted(k for k in idx if k.startswith(n + "_"))   # [LYCANROC] -> Lycanroc (Dusk Form).wav
        if forms:
            return idx[forms[0]]
    return None


def find_sound(card, name):
    """Order: the card's own sounds/, then the shared sounds/ (overrides for anything),
    then sound effects in sounds/effects/, then the Pokémon cries in sounds/pokemon/."""
    for folder in (os.path.join(card.dir, "sounds"), SHARED_SOUNDS, os.path.join(SHARED_SOUNDS, "effects")):
        for ext in SOUND_EXTS:
            p = os.path.join(folder, "%s.%s" % (name, ext))
            if os.path.exists(p):
                return p
    return find_cry(name)


class Sounds:
    """Loads each sound once per run; makes a placeholder (and remembers it) when a file is missing."""

    def __init__(self, card, tmp):
        self.card, self.tmp, self.cache, self.missing = card, tmp, {}, set()

    def __getitem__(self, name):
        if name not in self.cache:
            s = sound_settings(self.card, name)
            dst = os.path.join(self.tmp, "snd_%s.wav" % name)
            src = find_sound(self.card, name)
            if src:
                to_working_wav(src, dst, s.get("fx"), s.get("max_seconds"))
            else:
                self.missing.add(name)
                ffmpeg("-f", "lavfi", "-i", s["placeholder"], "-t", str(s["placeholder_seconds"]),
                       "-ar", str(SR), "-ac", "1", dst)
            self.cache[name] = read_pcm(dst)
        return self.cache[name]


# ---------------------------------------------------------------- music
MUSIC_DIR = os.path.join(SHARED_SOUNDS, "music")


USUM_TAG = re.compile(r"\s*\(USUM\)\s*$")


def find_music(card, title):
    """The song file named exactly like the cue's title: the card's own sounds/music/, then sounds/music/.
    If a "(USUM)" title has no file, the same title without the tag is used: [MUSIC: Ending (USUM)] -> Ending.mp3."""
    if not title or "/" in title:
        return None
    names = [title]
    if USUM_TAG.search(title):
        names.append(USUM_TAG.sub("", title))
    for name in names:
        for folder in (os.path.join(card.dir, "sounds", "music"), MUSIC_DIR):
            for ext in SOUND_EXTS:
                p = os.path.join(folder, "%s.%s" % (name, ext))
                if os.path.isfile(p):
                    return p
    return None


def measure_lufs(path):
    r = run(["ffmpeg", "-hide_banner", "-nostats", "-i", path, "-af", "loudnorm=print_format=json", "-f", "null", "-"])
    err = r.stderr
    return float(json.loads(err[err.rindex("{"):err.rindex("}") + 1])["input_i"])


class Music:
    """Loads each song once per run, turned to the card's music loudness. Missing songs are remembered."""

    def __init__(self, card, tmp):
        self.card, self.tmp, self.cache, self.missing = card, tmp, {}, set()
        self.lufs = card.music_lufs if card.music_lufs is not None else C.MUSIC_LUFS

    def get(self, title):
        if title not in self.cache:
            src = find_music(self.card, title)
            if not src:
                self.missing.add(title)
                self.cache[title] = None
            else:
                dst = os.path.join(self.tmp, "music_%s.wav" % hashlib.sha1(title.encode()).hexdigest()[:12])
                level = measure_lufs(src)
                gain = self.lufs - level if math.isfinite(level) else 0.0
                to_working_wav(src, dst, "volume=%.2fdB" % gain)
                self.cache[title] = read_pcm(dst)
        return self.cache[title]


def music_bed(music, cues, total):
    """The background music for a whole track: each cue's song from its start, looped, until the next cue."""
    bed = array.array("h")
    declick = int(SR * 0.01)   # 10 ms ramps where a song is cut, so the switch doesn't click
    for i, (start, title) in enumerate(cues):
        if len(bed) < start:
            bed.extend(silence((start - len(bed)) / SR))
        end = cues[i + 1][0] if i + 1 < len(cues) else total
        n = end - len(bed)
        if n <= 0:
            continue
        song = music.get(title)
        if not song:
            bed.extend(array.array("h", [0]) * n)
            continue
        seg = (song * (n // len(song) + 1))[:n]
        d = min(declick, n // 2)
        for k in range(d):
            seg[k] = int(seg[k] * k / d)
            seg[n - 1 - k] = int(seg[n - 1 - k] * k / d)
        bed.extend(seg)
    return bed


def write_wav(path, pcm):
    with wave.open(path, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes(pcm.tobytes())


# ---------------------------------------------------------------- build
LOUDNORM = "loudnorm=I=-16:TP=-1.5:LRA=11"


def build_track(card, num, stub, tmp, sounds, music):
    events = parse_track(card.script(num))
    pcm = array.array("h")
    cues = []   # (sample position, song title)
    n = 0
    for ev in events:
        if ev[0] == "say":
            n += 1
            pcm.extend(render_say(card, ev[1], ev[2], tmp, n, stub))
        elif ev[0] == "pause":
            pcm.extend(silence(ev[1]))
        elif ev[0] == "music":
            cues.append((len(pcm), ev[1]))
            if not pcm:   # the track opens with music: let it play a moment before anyone talks
                pcm.extend(silence(C.MUSIC_LEAD_IN))
        else:
            pcm.extend(silence(C.SILENCE_BEFORE_SOUND)); pcm.extend(sounds[ev[1]]); pcm.extend(silence(C.SILENCE_AFTER_SOUND))
    content_end = len(pcm)
    pcm.extend(silence(max(C.TAIL_SILENCE, C.MUSIC_FADE_OUT) if cues else C.TAIL_SILENCE))
    raw = os.path.join(tmp, "track%d.wav" % num)
    write_wav(raw, pcm)
    title = card.tracks[num]
    os.makedirs(card.out_dir(stub), exist_ok=True)
    out = card.mp3(num, stub)
    encode = ["-ar", "44100", "-ac", "1", "-codec:a", "libmp3lame", "-b:a", "128k", "-metadata", "title=%s" % title,
              "-metadata", "album=%s" % card.title, "-metadata", "track=%d" % num, out]
    if cues:
        bed = os.path.join(tmp, "bed%d.wav" % num)
        write_wav(bed, music_bed(music, cues, len(pcm)))
        # voice levelled as before, music faded out after the last line, then the two mixed
        # (the limiter only catches the rare peak where voice and music add up past full scale)
        ffmpeg("-i", raw, "-i", bed, "-filter_complex",
               "[0:a]%s,aresample=%d[v];[1:a]afade=t=out:st=%.3f:d=%.3f[b];"
               "[v][b]amix=inputs=2:normalize=0:duration=first,alimiter=limit=0.89:level=0[m]"
               % (LOUDNORM, SR, content_end / SR, C.MUSIC_FADE_OUT),
               "-map", "[m]", *encode)
    else:
        ffmpeg("-i", raw, "-af", LOUDNORM, *encode)
    secs = len(pcm) / SR
    nq = sum(1 for e in events if e[0] == "pause" and e[1] >= 2)
    print("  track %d  %-32s %5.1f min  (%d answer pauses)  -> %s" % (num, title, secs / 60, nq, os.path.relpath(out, HERE)))
    return out


# ---------------------------------------------------------------- check
WORDS_PER_SECOND = 3.9   # measured from card 1 Voicebox audio (silences trimmed), for --check


def estimate_seconds(card, events):
    has_music = any(e[0] == "music" for e in events)
    secs = max(C.TAIL_SILENCE, C.MUSIC_FADE_OUT) if has_music else C.TAIL_SILENCE
    if events and events[0][0] == "music":
        secs += C.MUSIC_LEAD_IN
    for ev in events:
        if ev[0] == "say":
            secs += len(ev[2].split()) / WORDS_PER_SECOND
        elif ev[0] == "pause":
            secs += ev[1]
        elif ev[0] == "sound":
            s = sound_settings(card, ev[1])
            secs += C.SILENCE_BEFORE_SOUND + C.SILENCE_AFTER_SOUND + (s.get("max_seconds") or 1.5)
    return secs


def check_card(card, nums):
    """Print problems that would spoil a build. Returns True if nothing blocks a build."""
    ok = True
    print("%s  (%s)" % (card.title, os.path.relpath(card.dir, HERE)))
    if card.notion_url:
        print("  Notion: %s" % card.notion_url)
    speakers, sounds, songs, total = {}, {}, {}, 0.0
    for n in nums:
        path = card.script(n)
        if not os.path.exists(path):
            print("  !! track %d: script missing (%s)" % (n, os.path.relpath(path, HERE)))
            ok = False
            continue
        events = parse_track(path)
        secs = estimate_seconds(card, events)
        total += secs
        nq = sum(1 for e in events if e[0] == "pause" and e[1] >= 2)
        print("  track %d  %-32s ~%4.1f min  (%d answer pauses)" % (n, card.tracks.get(n, "?"), secs / 60, nq))
        for e in events:
            if e[0] == "say":
                speakers.setdefault(e[1], set()).add(n)
            elif e[0] == "sound":
                sounds.setdefault(e[1], set()).add(n)
            elif e[0] == "music":
                songs.setdefault(e[1], set()).add(n)
    print("  total ~%.0f min (estimate: time a real build to be sure)" % (total / 60))
    tracks_txt = lambda ts: "track" + ("s " if len(ts) > 1 else " ") + ", ".join(map(str, sorted(ts)))

    print("\n  Speakers:")
    for sp, ts in sorted(speakers.items()):
        known = sp in C.VOICES
        ok &= known
        print("    %-3s %-10s %s%s" % ("ok" if known else "!!", sp, tracks_txt(ts),
                                       "" if known else "   <- not in config.py VOICES"))
    print("\n  Sounds (shared folder: sounds/, card folder: %s):" % os.path.relpath(os.path.join(card.dir, "sounds"), HERE))
    missing = []
    for name, ts in sorted(sounds.items()):
        src = find_sound(card, name)
        if not src:
            missing.append(name)
        print("    %-3s %-14s %-24s %s" % ("ok" if src else "--", name, tracks_txt(ts),
                                           os.path.relpath(src, HERE) if src else "MISSING: add sounds/effects/%s.mp3 (or a cry in sounds/pokemon/)" % name))
    if missing:
        print("\n  %d sound(s) missing. A build still works (beeps stand in), but add them before the real one."
              % len(missing))
    if songs:
        print("\n  Music (sounds/music/, titles must match file names; a missing (USUM) version falls back to the plain one):")
        no_song = []
        for title, ts in sorted(songs.items()):
            src = find_music(card, title)
            if not src:
                no_song.append(title)
                note = "MISSING: no sounds/music/%s.mp3" % title
            elif os.path.splitext(os.path.basename(src))[0] != title:
                note = "no (USUM) file, using %s" % os.path.basename(src)
            else:
                note = ""
            print("    %-3s %-30s %-16s %s" % ("ok" if src else "--", title, tracks_txt(ts), note))
        if no_song:
            print("\n  %d song(s) not found. A build still works, with no music from those cues until the next one."
                  % len(no_song))
    all_events = [e for n in nums if os.path.exists(card.script(n)) for e in parse_track(card.script(n))]
    hits = guide_hits(card, all_events)
    print("\n  Pronunciation guide: %s (card.json \"use_pronunciation_guide\")"
          % ("on, %d names in pronunciations/" % len(pronunciation_guide()) if card.use_guide else "off"))
    if hits:
        print("  Respelled for the voice (listen to these):")
        for w, say in hits.items():
            print("    %-14s -> %s%s" % (w, say, "   (card.json)" if w in card.pronunciations else ""))
    return ok


def yoto_summary(card, nums, up, built):
    """What reached Yoto, what didn't, and the command that finishes the job."""
    print("\nYoto: %r" % card.title)
    if up.done:
        print("  uploaded: track %s" % ", ".join(map(str, sorted(up.done))))
    for n, err in sorted(up.failed.items()):
        print("  FAILED:   track %d (%s)" % (n, err))
    not_built = [n for n in nums if n not in built]
    if not_built:
        print("  not built (so not uploaded): track %s" % ", ".join(map(str, not_built)))
    if up.failed:
        print("Re-upload the failed tracks with:  python3 make_audio.py %s %s --yoto-only"
              % (card.name, " ".join(map(str, sorted(up.failed)))))
    if not_built:
        print("Build and upload the rest with:    python3 make_audio.py %s %s --yoto"
              % (card.name, " ".join(map(str, not_built))))


def main():
    ap = argparse.ArgumentParser(description="Build Yoto card audio. Run --list to see the cards.")
    ap.add_argument("card", nargs="?", help="card folder name, its start (card2), or number (2)")
    ap.add_argument("tracks", nargs="*", type=int)
    ap.add_argument("--list", action="store_true", help="list the cards")
    ap.add_argument("--check", action="store_true", help="check scripts, speakers and sound files; build nothing")
    ap.add_argument("--stub", action="store_true", help="fake voices for testing (-> out_stub/)")
    ap.add_argument("--list-voices", action="store_true")
    ap.add_argument("--fresh", action="store_true", help="regenerate Voicebox lines for these tracks instead of using cache/")
    ap.add_argument("--yoto", action="store_true", help="upload each track to the card's Yoto playlist as it finishes")
    ap.add_argument("--yoto-only", action="store_true", help="upload these tracks' MP3s from out/ to Yoto, no rebuilding")
    a = ap.parse_intermixed_args()
    if (a.yoto or a.yoto_only) and a.stub:
        sys.exit("--yoto can't be used with --stub: stub audio is never uploaded.")
    global FRESH
    FRESH = a.fresh

    if a.list_voices:
        for sp, v in C.VOICES.items():
            vb_profile_id(v["profile"]); print("%-8s Voicebox profile %-20s OK" % (sp, v["profile"]))
        return
    if a.list or not a.card:
        for f in all_cards():
            c = Card(f)
            print("  %-34s %-40s %d tracks" % (c.name, c.title, len(c.tracks)))
        if not a.card:
            print("\nBuild one with: python3 make_audio.py <card> [track numbers]   (see --help)")
        return

    card = find_card(a.card)
    nums = a.tracks or sorted(card.tracks)
    bad = [n for n in nums if n not in card.tracks]
    if bad:
        sys.exit("%s has no track %s (tracks: %s)" % (card.name, ", ".join(map(str, bad)), ", ".join(map(str, sorted(card.tracks)))))
    if a.check:
        sys.exit(0 if check_card(card, nums) else 1)
    if a.yoto_only:
        missing = [n for n in nums if not os.path.exists(card.mp3(n, False))]
        if missing:
            sys.exit("No MP3 yet for track %s (looked in %s). Build with --yoto instead."
                     % (", ".join(map(str, missing)), os.path.relpath(card.out_dir(False), HERE)))
        up = yoto.Uploader(env.get("YOTO_CLIENT_ID"), card.title)
        try:
            for n in nums:
                up.add(n, card.tracks[n], card.mp3(n, False))
        finally:
            up.finish()
            yoto_summary(card, nums, up, built=nums)
        return

    unknown = sorted({e[1] for n in nums for e in parse_track(card.script(n)) if e[0] == "say"} - set(C.VOICES))
    if unknown:
        sys.exit("Speaker(s) %s are not in config.py VOICES. Add them (or fix the script), then try again."
                 % ", ".join(unknown))
    if not shutil.which("ffmpeg"):
        sys.exit("ffmpeg not found. Install it first (brew install ffmpeg / apt install ffmpeg).")
    up = yoto.Uploader(env.get("YOTO_CLIENT_ID"), card.title) if a.yoto else None   # logs in before building
    print("%s -> %s" % (card.title, os.path.relpath(card.out_dir(a.stub), HERE)))
    built = []
    try:
        with tempfile.TemporaryDirectory() as tmp:
            sounds = Sounds(card, tmp)
            music = Music(card, tmp)
            for n in nums:
                out = build_track(card, n, a.stub, tmp, sounds, music)
                built.append(n)
                if up:
                    up.add(n, card.tracks[n], out)
    finally:
        if up:
            up.finish()
            yoto_summary(card, nums, up, built)
    if sounds.missing:
        print("\nNote: placeholder beeps used for missing sounds: %s\n(add them to sounds/ and rebuild)"
              % ", ".join("%s.mp3" % m for m in sorted(sounds.missing)))
    if music.missing:
        print("\nWarning: no music for these cues (no file in sounds/music/ with that exact name): %s"
              % ", ".join("[MUSIC: %s]" % m for m in sorted(music.missing)))


if __name__ == "__main__":
    main()
