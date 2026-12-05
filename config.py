"""Shared settings for every card. Card-specific things (track titles, extra
pronunciations, per-card sound tweaks) live in cards/<card>/card.json."""


def pitch(semitones):
    """ffmpeg filter that raises pitch (and keeps speed the same)."""
    f = 2 ** (semitones / 12.0)
    return "asetrate=22050*%.4f,aresample=22050,atempo=%.4f" % (f, 1 / f)


# Built-in "computer-y" Rotom effect. Not used right now (Rotom's cloned voice is already
# computer-like); put it back as ROTOM's "fx" below if you want him extra robotic.
ROTOM_FX = (
    pitch(3) + ",highpass=f=250,vibrato=f=6:d=0.25,"
    "tremolo=f=40:d=0.25,acrusher=bits=10:mode=log:aa=1:mix=0.5,"
    "aecho=0.8:0.6:12:0.3"
)

# ---- Voicebox (voicebox.sh). The Voicebox app must be open while you run make_audio.py.
VOICEBOX_URL = "http://127.0.0.1:17493"
VOICEBOX_EXTRA = {}   # extra /generate fields for every line, e.g. {"engine": "qwen", "model_size": "1.7B", "seed": 7}

# ---- Voices (all from Voicebox). One entry per SPEAKER: label used in the scripts.
#   profile      the voice profile NAME in Voicebox (check with: python3 make_audio.py --list-voices)
#   respell      True = also apply the shared PRONUNCIATIONS below to this voice's lines
#   fx           optional ffmpeg filter applied after the voice
#   fx_command   optional shell command for your own voice pack: reads {in}, writes {out} (wav paths)
#   after_fx     optional ffmpeg filter applied after fx_command
#   voicebox_extra  optional extra /generate fields just for this voice
# A new character in a new card? Add a line here (and a profile in Voicebox).
VOICES = {
    "ROTOM":   {"profile": "Rotom Dex",       "respell": False, "fx": None},
    "KUKUI":   {"profile": "Professor Kukui", "respell": False, "fx": None},
    "OAK":     {"profile": "Professor Oak",   "respell": False, "fx": None},
}
DEFAULT_SPEAKER = "ROTOM"   # who talks if a track starts without a SPEAKER: label

# ---- Words a speaker says that get swapped for a sound file.
# Every "Bzzzt" Rotom says plays sounds/effects/bzzt.* instead ("Bzzt-bzzt" plays it twice).
# The word is dropped silently from everyone else's lines.
WORD_SOUNDS = [
    {"speaker": "ROTOM", "pattern": r"[BbKk]zz+t", "sound": "bzzt"},
]

# ---- Sounds. Any [CUE] in a script plays sounds/<cue>.(mp3|wav|m4a|ogg), name lowercased with
# spaces -> underscores: [TAPU KOKO] -> sounds/tapu_koko.mp3. A card can have its own
# cards/<card>/sounds/ folder; files there win over the shared sounds/ folder.
# Settings per sound (a card's card.json "sounds" can override these):
#   max_seconds  trim the clip to this length (None = no trim)
#   fx           ffmpeg filter, e.g. a volume tweak
#   placeholder  ffmpeg lavfi source used if the file is missing (so test runs still work)
SOUND_DEFAULTS = {"max_seconds": 3.0, "fx": "volume=0.9",
                  "placeholder": "sine=f=800:d=1,vibrato=f=8:d=0.5", "placeholder_seconds": 1}
SOUNDS = {
    "bzzt": {"max_seconds": 2.5, "fx": "volume=0.8",
             "placeholder": "sine=f=900:d=2,tremolo=f=30:d=1", "placeholder_seconds": 2},
    "ring": {"max_seconds": 3.0, "fx": "volume=0.7,afade=t=out:st=2.5:d=0.5",
             "placeholder": "sine=f=1400:d=3,tremolo=f=8:d=1", "placeholder_seconds": 3},
    "poof": {"max_seconds": None, "fx": "volume=0.9",
             "placeholder": "anoisesrc=d=0.6:c=pink:a=0.6,lowpass=f=1800,afade=t=out:d=0.6",
             "placeholder_seconds": 0.6},
    "mimikyu": {"placeholder": "sine=f=700:d=1,vibrato=f=9:d=0.6"},
    "mew": {"placeholder": "sine=f=1000:d=1,vibrato=f=7:d=0.5"},
}
SILENCE_BEFORE_SOUND = 0.15
SILENCE_AFTER_SOUND = 0.25

# ---- Background music. [MUSIC: Song Title] in a script plays sounds/music/<Song Title>.mp3
# (the title must match the file name exactly). The song starts from the beginning, loops if the
# track outlasts it, and cuts straight over when the next [MUSIC: ...] cue comes. A card's own
# cards/<card>/sounds/music/ folder wins over the shared one.
MUSIC_LUFS = -31       # music loudness. The voice ends up at -16, so -31 sits well under it.
                       # Higher (like -30) = louder music. Just for one card: "music_lufs" in card.json.
MUSIC_LEAD_IN = 2.0    # seconds of music before the first line, when a track opens with a music cue
MUSIC_FADE_OUT = 3.0   # the music keeps going this long after the track's last line, fading out

# ---- Timing (seconds)
PAUSE_BETWEEN_SPEAKERS = 0.5
PAUSE_BETWEEN_PARAGRAPHS = 0.6
# Lines are split at commas and sentence ends, with these pauses in between
# (the voice engine often runs straight through commas). Set SPLIT_PHRASES = False to turn off.
SPLIT_PHRASES = True
PAUSE_AT_COMMA = 0.2
PAUSE_AT_SENTENCE = 0.35
MIN_PHRASE_WORDS = 2   # pieces shorter than this stay joined to the next one (very short clips can sound odd)
TAIL_SILENCE = 1.5

# ---- Shared pronunciation helper: written word -> how to spell it so the voice says it right.
# Only used for voices with "respell": True. For a fix on one card, use that card's
# card.json "pronunciations" instead (those always apply).
PRONUNCIATIONS = {
    "Pokémon": "Poke-ay-mon", "Pokémons": "Poke-ay-mon", "Poké": "Poke-ay", "Pokédex": "Poke-ay-dex",
    "Pikachu": "Pee-ka-choo", "Pikipek": "Pee-kee-pek", "Alola": "Ah-low-lah", "Alolan": "Ah-low-lan",
    "Tauros": "Tow-ross", "Kukui": "Koo-koo-ee", "Mimikyu": "Mimi-kyoo", "Zubat": "Zoo-bat",
    "Rattata": "Rah-tah-tah", "Geodude": "Jee-oh-dood", "Magikarp": "Madge-ih-karp",
    "Gyarados": "Guy-uh-ra-dose", "Eevee": "Ee-vee", "Vaporeon": "Vay-por-ee-on",
    "Jolteon": "Jol-tee-on", "Flareon": "Flare-ee-on", "Bulbasaur": "Bulb-uh-sore",
    "Charmander": "Char-man-der", "Squirtle": "Squirt-ul", "Rowlet": "Row-let", "Litten": "Lit-en",
    "Popplio": "Pop-lee-oh", "Melemele": "Meh-leh-meh-leh", "Akala": "Ah-kah-lah",
    "Paniola": "Pah-nee-oh-lah", "Hau": "How", "malasadas": "mah-lah-sah-das",
    "Wingull": "Wing-gull", "Rotom": "Row-tom", "Mew": "Mew", "Supersonic": "Super-sonic",
    "Oran": "Or-an","Tapu": "Tah-poo","Melemele": "Meh-leh-meh-leh"
}