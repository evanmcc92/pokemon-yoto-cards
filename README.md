# Pokémon Yoto card audio builder

Makes homemade **Pokémon audio stories for Yoto "Make Your Own" cards** from scripts you provide. You write a
script for each track, and this tool turns it into one finished MP3 per track: AI character voices, Pokémon cries,
sound effects, background music and timed pauses for the listener to answer, ready to upload in the Yoto app.

**Read this first:**
- **It's built around the Alola region** (Pokémon Sun and Moon / Ultra Sun and Ultra Moon). The cast is Rotom Dex,
  Professor Kukui and Professor Oak. The name pronunciations cover Alola (Gen VII) and Kanto (Gen I). The music
  setup expects the Sun and Moon soundtrack. Other regions work, but you'll add your own characters and pronunciations.
- **It comes with no scripts and no audio.** You bring the scripts (see "Script markers" below), and you have to
  find and add every sound yourself: Pokémon cries (`sounds/pokemon/`), sound effects (`sounds/effects/`) and
  music (`sounds/music/`). None of them are included, since they belong to their owners. `--check` lists exactly
  which files a card still needs.
- **Voices come from [Voicebox](https://voicebox.sh)**, a local AI voice-cloning app. You make one voice profile per
  character in Voicebox; this tool sends it the script lines through Voicebox's local API at `http://127.0.0.1:17493`.
- **For personal, at-home use.** Pokémon characters, cries and music belong to their owners, so keep the cards you
  make for your own family.

## Requirements
- **Voicebox** ([voicebox.sh](https://voicebox.sh)), open and running whenever you build audio, with one profile per
  character. The profile names must match `VOICES` in config.py exactly; check with `python3 make_audio.py --list-voices`.
- **ffmpeg** (`brew install ffmpeg`) and **Python 3.9+**. No Python packages needed.
- **Your sounds**: Pokémon cries, sound effects and music, as above.
- Test runs with `--stub` (robot babble instead of voices) need only ffmpeg, not Voicebox. Missing sounds play as
  beeps, so you can try the tool before you've gathered anything.

Scripts can be written anywhere (the author uses Notion, one page per card) and are brought in with `import_card.py`.

## Your own links (.env)
Personal links (your Notion hub page, each card's Notion page, the pronunciation-guide pages) live in `.env`,
which git ignores. Copy `.env.example` to `.env` and fill it in; every value is optional and only shown for reference
(`make_audio.py <card> --check` prints the card's link). All card links share one variable, a JSON object of
card folder name -> link: `NOTION_CARDS={"card1_alola_math_quest": "https://...", "card2_tapu_koko": "https://..."}`.
Add a card by adding an entry; `import_card.py --notion <link>` does it for you.
The importer also keeps a local copy of each page as `cards/<card>/source.md`, which git ignores too.

## Layout
    config.py          shared: voices, timing, sound defaults, Bzzzt swap, pronunciations
    make_audio.py      builds a card's MP3s
    import_card.py     turns a card's Notion page into a card folder
    env.py             reads/writes .env
    yoto.py            uploads tracks to your Yoto library (--yoto)
    .env               your own links, not in git (template: .env.example)
    sounds/            shared sounds for every card
      effects/         sound effects (bzzt.mp3, ring.mp3, zap.mp3...)
      pokemon/         Pokémon cries, one per Pokémon (Pikachu.wav, Tapu Koko.wav...)
      music/           background songs, named by title (Route 1.mp3, Battle! (Tapu).mp3...)
    cache/             Voicebox takes, reused so re-runs only re-voice changed lines
    cards/             (not in git: your cards stay on your computer)
      card1_alola_math_quest/
        card.json      title, track titles, card-only pronunciations / sound tweaks
        scripts/       track1.txt, track2.txt...
        out/           the finished MP3s
        sounds/        (optional) a sound here beats the shared one with the same name
      card2_tapu_koko/ ...

## A new card, start to finish
1. **Write it in Notion.** One heading per track: `### Track 1: The Title`, script underneath.
2. **Import it.** Export the page (••• > Export > Markdown) or copy it all into a text file, then:

       python3 import_card.py page.md --name card3_something --notion <page link>

   On a Mac you can skip the file: copy the page, then `pbpaste | python3 import_card.py - --name card3_something`.
   Re-run the same command after editing the page in Notion: it updates the scripts and keeps your card.json tweaks
   (the old scripts go to `scripts/previous/`).
3. **Check it.** The import runs this for you; run it again any time:

       python3 make_audio.py card3 --check

   It lists sound files still missing, speakers not set up in config.py, and a length estimate per track.
4. **Gather sounds.** Every `[CUE]` in a script plays a sound file, found by name (lowercase, spaces as underscores):
   - **Pokémon cries** come from `sounds/pokemon/`, named like the Pokémon: `[TAPU KOKO]` plays `Tapu Koko.wav`,
     `[MR. MIME]` plays `Mr. Mime.wav`, `[NIDORAN FEMALE]` plays `Nidoran (Female).wav`. A plain name gets the normal
     cry, not a Mega form (`[CHARIZARD MEGA X]` for that). `[ALOLAN GEODUDE]` uses `Geodude.wav`.
   - **Sound effects** go in `sounds/effects/`: `[ZAP]` plays `sounds/effects/zap.mp3`, `[WHOOSH]` plays `sounds/effects/whoosh.mp3`.
   - A file straight in `sounds/` with the same name beats both (like `sounds/pikachu.mp3` to replace Pikachu's cry).
   - A card's own `sounds/` folder beats both, just for that card.
   Any of mp3, wav, m4a or ogg works. Sounds are trimmed to 3 s by default. Missing sounds become beeps so you can still test.
5. **Build it** (Voicebox app open):

       python3 make_audio.py card3            # all tracks -> cards/card3_.../out/
       python3 make_audio.py card3 2 5        # just tracks 2 and 5
       python3 make_audio.py card3 5 --fresh  # new voice takes for track 5 (ignores cache/)
       python3 make_audio.py card3 --stub     # robot-babble test run, no Voicebox needed -> out_stub/

   A card can be named by folder (`card3_something`), its start (`card3`), or just `3`. `python3 make_audio.py --list` shows them.
6. Upload the MP3s to the Yoto app in order, one per track, or add `--yoto` to step 5 to have it done for you
   (see "Uploading to Yoto").

## Uploading to Yoto
Add `--yoto` to a build and each track is uploaded to your Yoto library as soon as it's finished, while the next
one is being made:

    python3 make_audio.py card3 --yoto            # build every track, uploading as it goes
    python3 make_audio.py card3 4 6 --yoto        # rebuild tracks 4 and 6 and replace just those on Yoto
    python3 make_audio.py card3 4 6 --yoto-only   # upload tracks 4 and 6 from out/ without rebuilding

**Setup, once:** make a free client at [dashboard.yoto.dev](https://dashboard.yoto.dev/) and put its
client ID in `.env` as `YOTO_CLIENT_ID=...` (a Confidential client also needs `YOTO_CLIENT_SECRET=...`). On that client, add `http://127.0.0.1:8787/callback` as a callback URL.
The first `--yoto` run opens Yoto's login in your browser; log in and approve. The login is kept in `.yoto_token.json` (not in git), so later runs don't ask again.

**How it finds the playlist:** by name. It uses the playlist in your library titled exactly like the card's `title`
in card.json, and creates it with the first upload if there isn't one. Rename the title and you get a new playlist
(delete the old one in the app). If two playlists share the name it stops and asks you to remove one.
Each track has its own slot (track 4 is always slot 4); uploading a track replaces that slot and keeps the rest.
The playlist is saved after every track, so it fills in as the build goes.

**If something fails**, the build carries on (your MP3s are always saved in `out/`) and the end of the run lists
what reached Yoto and prints the command to finish the rest. Logging in and finding the playlist happen before
anything is built, so a login problem stops the run straight away. `--yoto` can't be used with `--stub`.

## Script markers
`SPEAKER:` starts a voice (ROTOM, KUKUI, OAK; a new character needs a line in config.py `VOICES` and a Voicebox profile).
`[PAUSE 4s]` silence for the answer. `[ANY NAME]` plays that sound. Rotom's spoken "Bzzzt" plays `sounds/effects/bzzt.mp3`.
Lines on their own inside a paragraph (like Oak's poems) get a short pause between them.
`[MUSIC: Song Title]` plays `sounds/music/Song Title.mp3` quietly under the voice. The title must match the file name
exactly; `--check` lists any that don't. One exception: if a `(USUM)` title has no file, the plain one is used
(`[MUSIC: Ending (USUM)]` plays `Ending.mp3`), and `--check` says so.
The song starts from its beginning, keeps playing through pauses and sounds, loops if the track outlasts it, and cuts
straight to the next song at the next `[MUSIC: ...]`. A track that opens with music gets 2 s of it before the first
line, and the music fades out over 3 s after the last line. A missing song means no music until the next cue (the
build warns). A track with no cue has no music.
`*( )*` stage directions are skipped. Edit `scripts/trackN.txt` freely, but edits made there are lost on the next import,
so make lasting changes in Notion.

## Tweaking
- **Pokémon names:** `pronunciations/` holds the Kanto (Gen I) and Alola (Gen VII) guides copied from Notion. Cards with
  `"use_pronunciation_guide": true` in card.json (new imports default to on; card 1 is off) send the Voicebox spelling
  for every name in those lists. `--check` lists the names each card respells. To change a spelling, fix it in Notion and
  re-save the page into `pronunciations/` (or edit the line there). New guide pages (another region) can go in the same folder.
- **Name said wrong on one card:** add it to that card's `card.json`, e.g. `"pronunciations": {"Rowlet": "Row-let"}` (wins over the guide),
  then rebuild those tracks. (The Voicebox spellings come from the guides in `pronunciations/`.)
- **Name said wrong everywhere:** add it to `PRONUNCIATIONS` in config.py and set `"respell": True` for that voice.
- **A sound too loud / too long:** shared settings in config.py `SOUNDS`; just for one card in card.json, e.g.
  `"sounds": {"zap": {"fx": "volume=0.6", "max_seconds": 1.5}}`.
- **Music too loud / too quiet:** `MUSIC_LUFS` in config.py (higher, like -30, is louder); just for one card,
  `"music_lufs": -30` in card.json. Every song is levelled to that, so they all sit at the same volume.
  `MUSIC_LEAD_IN` and `MUSIC_FADE_OUT` set the intro and the fade-out.
- **Voices, pacing, gaps between lines:** config.py.
- **Voicebox engine/quality/seed:** `VOICEBOX_EXTRA` in config.py, e.g. `{"engine": "qwen", "model_size": "1.7B", "seed": 7}`.
