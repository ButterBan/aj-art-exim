# aj-art-exim
AnimalJam Art, MasterBlocks, and Music Sequencer track export / import tools

Export, back up, and transfer local **Art Studio** (2D Masterpiece) drafts,
**MasterBlocks** (3D) drafts, and **Music Sequencer** tracks from **macOS** Play
Wild (`Animal Jam`) to **Windows** Play Wild (`win64`), or to open formats
(`.png`, `.json`, `.mid`, `.wav`) that can be viewed, played, and recreated even
if Animal Jam disappears.

## What we found (summary)

- Local drafts **are extractable** and **are transferable** between computers.
  They are **not** locked to a hardware UUID.
- **2D paintings** are ordinary, unencrypted ZIP archives of PNG layers stored
  as files in the macOS app-data folder, with plaintext MD5 checksums of those
  files stored in `ObscuredPrefs` PlayerPrefs entries.
- **3D MasterBlocks drafts** are compact JSON stored inside `ObscuredPrefs`
  (Anti-Cheat Toolkit) encrypted PlayerPrefs entries. We reverse-engineered the
  exact key and value obfuscation (XOR + base64 + xxHash32 trailer, device lock
  disabled) and verified byte-identical round-trips on all real entries.
- **Music Sequencer tracks** are comma-separated note strings compressed with
  gzip (plus a 4-byte uncompressed-length prefix, then base64), stored as strings
  in `ObscuredPrefs` PlayerPrefs entries (`<ID>MusicSequencer_<saveName>`) with a
  comma-separated `MusicSequencerSaveList`. We verified **byte-identical**
  decode → re-encode round-trips on all 9 real tracks, and can export them to
  `.json`, standard `.mid`, rendered `.wav` previews, and piano-roll `.png` charts.
- The `<ID>` in draft filenames/keys (e.g. `99054512`) is a **numeric
  account/profile ID**, not a machine identifier. On import, files and pref keys
  are written for the chosen target account ID, checksums are recomputed, and
  values are re-encrypted with the **destination machine's own** `ObscuredPrefs`
  `cryptoKey` (so existing preferences on the target keep working).

## Tools included

- `aj_art_exim.py` — Python 3 CLI using **only the standard library** (no pip
  packages needed). Runs on macOS and Windows. Subcommands:
  `export`, `verify`, `flatten`, `human-export`, `import`.
- `windows-import.ps1` — self-contained PowerShell 5.1+ importer with inline C#
  crypto for Windows machines that **do not have Python installed**.

## Quick start: Mac to Windows

An export bundle is a directory or `.zip` containing clean, **unencrypted**
canonical data (`manifest.json`, painting ZIPs and thumbnails in `paintings/`,
decoded MasterBlocks JSON files in `masterblocks/`, structured track JSON in
`tracks/`). It contains no obfuscated PlayerPrefs values: import re-encodes and
re-encrypts everything on the destination machine. Add `--tracks-only` or
`--no-tracks` to `export` to export just tracks or exclude tracks.

1. **On the Mac (export is strictly read-only on game files):**

   ```sh
   python3 aj_art_exim.py export --out ajpw-art-export.zip
   python3 aj_art_exim.py verify ajpw-art-export.zip
   ```

   `export` auto-detects the source numeric account ID (`--source-id` overrides)
   and reads:
   - `~/Library/Application Support/com.WildWorks.AnimalJam/ArtStudioPainting__v2_*`
   - `~/Library/Preferences/com.WildWorks.AnimalJam.plist`

   Every exported painting is checked for ZIP CRC integrity and against the
   game's own MD5 checksum entries; every exported MasterBlocks draft is
   decrypted and verified with `xxHash32`; every exported Music Sequencer track
   is decompressed and verified by a byte-identical decode/re-encode round-trip.

2. **Copy `ajpw-art-export.zip` and `windows-import.ps1` to the Windows machine**
   (also copy `aj_art_exim.py` if you will use Python on Windows).

3. **On the Windows machine, prepare Play Wild once:**
   - Install and launch Play Wild on Windows, log into the desired account, and
     reach the main screen once. This creates
     `%USERPROFILE%\AppData\LocalLow\WildWorks\Animal Jam` and initializes
     PlayerPrefs in `HKCU\Software\WildWorks\Animal Jam`, including the
     `ObscuredPrefs` `cryptoKey`.
   - **Quit the game completely** before importing.

4. **Import into Windows** with the game fully closed. Bypass PowerShell
   execution policy for this one command only (nothing is permanently changed):

   No-Python method (built into Windows):
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\windows-import.ps1 -Bundle .\ajpw-art-export.zip
   ```

   Or Python method (**recommended when Python 3 is available**, because the
   Python import path has been exercised end-to-end on simulated targets):
   ```powershell
   python .\aj_art_exim.py import .\ajpw-art-export.zip
   ```

   Add `-DryRun` (PowerShell) / `--dry-run` (Python) first to preview the plan
   without writing anything (`--dry-run` creates no backup directories or files).
   Then do a real run after checking the plan.

5. **Verify in-game:** launch Play Wild on Windows, open Art Studio's Load
   screen, MasterBlocks' Load dialog, and the Music Sequencer's Load menu.
   Imported 2D paintings appear in their slots (kept in source slot numbers when
   free), all 20 listed MasterBlocks drafts appear in the Load list, and the 2
   listed music tracks appear in the Music Sequencer Load list (see track notes
   below about instrument patch unlocks).

Keep your Mac backups after importing; do not treat an in-game check as a reason
to delete the originals.

### Import behavior and options

| Purpose | Python (`aj_art_exim.py import`) | PowerShell (`windows-import.ps1`) |
| --- | --- | --- |
| Bundle path (dir or `.zip`) | positional `bundle` | `-Bundle <path>` (required) |
| Preview only, write nothing | `--dry-run` | `-DryRun` |
| Target numeric account ID | `--target-id ID` | `-TargetId ID` |
| MasterBlocks & track name collision | `--on-collision rename\|overwrite\|skip` | `-OnCollision rename\|overwrite\|skip` |
| Include unlisted MB and track drafts | `--all-drafts` | `-AllDrafts` |
| Skip Music Sequencer tracks | `--no-tracks` | `-NoTracks` |
| Overwrite occupied painting slots | `--overwrite-paintings` | `-OverwritePaintings` |
| Override game data dir | `--data-dir PATH` | `-DataDir PATH` |
| Override `ObscuredPrefs` `cryptoKey` | `--crypto-key KEY` | `-CryptoKey KEY` |
| Create a `cryptoKey` if target has none (fresh profiles only) | `--create-crypto-key` | *(not supported; launch game once instead)* |
| Custom backup directory | `--backup-dir PATH` | *(auto-named)* |
| Offline/mock registry JSON file (testing) | `--registry-json FILE` | *(not supported; uses real HKCU registry)* |

Behavior details:

- **Target account ID:** defaults to the bundle's `source_id`. On the
  investigated Mac `source_id` was `99054512` (four different numeric IDs were
  present in prefs from different accounts on the same Mac, confirming it is an
  account/profile ID rather than hardware-bound). If you log into the same
  account on Windows, the ID normally matches; otherwise pass `--target-id` /
  `-TargetId` and the importer rewrites filenames and preference keys and
  recomputes MD5 checksums for the target ID.
- **Painting slots:** by default source slot numbers are kept where free, and
  otherwise filled into the lowest free slot within `0..16` (17 slots observed).
  If target slots `0..16` are full, import aborts safely before writing instead
  of using slots the game grid may not display. `--overwrite-paintings` /
  `-OverwritePaintings` writes into the original source slot numbers,
  overwriting existing target paintings there (backed up first).
- **MasterBlocks saves:** `<ID>MasterblockSaveList` is the comma-separated list
  of save names shown in the in-game Load menu. Import merges imported names
  into the target's existing `MasterblockSaveList`. Name collisions default to
  renaming (appending ` (Mac)` and updating both the JSON `name` field and the
  pref key so they match).
- **Unlisted MasterBlocks drafts:** the investigated plist contained **26**
  `Masterblocks_*` draft entries in PlayerPrefs, of which **20** were listed in
  `MasterblockSaveList` (the 20 visible in-game; the other 6 are older/orphaned
  saves). `export` always exports all 26 with an `in_save_list` flag in
  `manifest.json`, but `import` only imports the listed ones by default. Pass
  `--all-drafts` / `-AllDrafts` to also import the 6 unlisted ones (they are
  added to `MasterblockSaveList` so the game lists them).
- **Music Sequencer tracks:** tracks are stored as `ObscuredPrefs` strings under
  `<ID>MusicSequencer_<saveName>` and listed in `<ID>MusicSequencerSaveList`
  (comma-separated names). On the investigated Mac there are **9** track entries
  but only **2** names in `MusicSequencerSaveList` (7 older/unlisted tracks are
  also exported with `in_save_list: false`). Import merges imported track names
  into the target's existing `MusicSequencerSaveList` without touching the
  target's other tracks. Track names are **not** stored inside the track payload
  (the payload holds name-part DefIds instead), so a `rename` collision simply
  writes `<name> (Mac)` as the pref key suffix and `SaveList` entry — the music
  data itself is byte-for-byte unchanged. Pass `--all-drafts` / `-AllDrafts` to
  import the unlisted tracks too, or `--no-tracks` / `-NoTracks` to skip tracks.
  Python import re-encodes gzip identically to the Mac client (zlib level 6,
  MTIME=0, OS byte `0x13` — byte-identical on all 9 tracks); PowerShell import
  compresses the exact same CSV with .NET `GZipStream`, which AJ's `GZipStream`
  decompresses back to the identical CSV.
- **Backups & undo:** real (non-dry-run) imports write `undo-manifest.json` plus
  backups of overwritten files and prior registry/plist values into
  `aj-import-backup-<timestamp>` as a **sibling** of the game data folder (i.e.
  in `.../LocalLow/WildWorks/` on Windows, unless `--backup-dir` overrides it).
  Only imported files and their specific PlayerPrefs/registry entries are
  written. `cryptoKey` on the target is **never** overwritten.
- **Game closed on Windows:** always import with the game fully closed. Unlike
  macOS `cfprefsd` plist caching, Windows registry writes via `winreg` /
  `Registry.SetValue` go straight to `HKCU` and are read by Unity at next launch.

### Status of verification (what is and isn't proven yet)

Verified on the real Intel Mac data:
- 17/17 painting ZIPs and 17/17 thumbnail PNGs exported, ZIP CRC and MD5 verified.
- 34/34 painting and thumbnail `_CheckSum` prefs equal `MD5(file bytes)`
  (plaintext value is the 32-character lowercase hex string).
- Key-name codec re-encodes **137/137** obfuscated plist keys byte-identically.
- Value codec re-encodes **61/61** art preference values byte-identically
  (34 MD5 checksums, 26 MasterBlocks JSON values, and `MasterblockSaveList`),
  and **10/10** Music Sequencer preference values byte-identically (9 tracks +
  `MusicSequencerSaveList`).
- All 26 MasterBlocks JSON documents parse and pass `xxHash32` verification.
- All **9/9** Music Sequencer tracks decode from `base64(len + gzip(CSV))`,
  parse to structured notes, re-serialize to the exact original CSV string, and
  re-compress to the exact original payload bytes (100% byte-identical).
- Track human-export files verified on all 9 tracks:
  - `.mid` files parse as valid SMF format-1 files with matching chunk lengths,
    tempo meta events, and zero unmatched note-on/note-off events;
  - `.wav` files parse with Python `wave` as 22,050 Hz 16-bit mono PCM and are
    non-silent and unclipped (peak-normalized to ~88% full scale);
  - piano-roll `.png` images decode cleanly; track JSON note counts and lengths match.
- Flattened composites were compared visually against the game's own thumbnails:
  layer stacking order and alpha compositing match.
- `human-export` output verified on the real data:
  - every extracted `paintings/layers/.../LayerNNN.png` is byte-identical to the
    corresponding entry inside the game's save ZIP;
  - all JSON files parse and `positions` / `colors` lengths match;
  - all preview PNGs are valid; `index.html` parses cleanly and references local
    relative files only.
  - pure-Python PNG unfiltering was tested bit-exact against synthetic images
    using all five PNG filters (0–4); the game's layer PNGs use filters 0, 1, 2, 4.
- Python `import` tested end-to-end against **simulated** Windows targets (mock
  registry via `JsonPrefs` / `--registry-json` and temp folders), covering:
  a fresh/different target `cryptoKey`, different `--target-id`, occupied slot
  remapping, name-collision rename/overwrite/skip for both MasterBlocks and
  tracks (including preservation of existing target tracks and `SaveList`
  merging), overwrites with undo backups, `--all-drafts`, `--no-tracks`,
  `--tracks-only` bundles, and side-effect-free `--dry-run`.

**Not yet tested / known gaps:**
- **Imports have never been run in a live Play Wild client on Windows.** Whether
  the game lists/loads imported paintings, MasterBlocks, and tracks in-game is
  verified by design and mock round-trips, not yet by launching the Windows game.
  Check the Load menus before relying on the transfer as your only copy.
- **Instrument patch unlocks are account-based:** tracks reference instrument
  patches by `PatchDefId` (e.g. `75409`, `70391`). Which instrument patches an
  account has unlocked is stored in server-side userVars (potions/purchases), not
  in these local preference entries. Importing a track does **not** grant locked
  instrument patches on the destination account — log into the same AJ account
  on Windows (or check how the game handles tracks using unowned patches) and
  verify in the Music Sequencer.
- **Instrument display names:** song `PatchDefId` values are not hardcoded in the
  binary and differ from the IDs in cached `seq_*` prefabs, so exports record
  `patch_def_id` verbatim without guessing instrument labels. `name_def_ids`
  (`72537/72568/72618`) are the three DefIds of AJ's auto-generated song title;
  AJ resolves their words via its server/chart string definitions, so JSON keeps
  those DefIds verbatim rather than inventing a title string.
- **`windows-import.ps1` has never been executed in PowerShell** (`pwsh` is not
  installed on the investigation Mac). Its inline C# crypto (`AjCrypto`) mirrors
  the byte-verified Python codec and uses real .NET `char[]` `Buffer.BlockCopy`
  and `Encoding.UTF8`, but PowerShell-specific code paths (`ConvertFrom-Json` /
  `ConvertTo-Json` round-trip on renamed MasterBlocks items, `GZipStream` /
  `Expand-Archive`, and live `HKCU` registry writes) are untested on a real
  machine (static brace/syntax structure and CSV-building logic were checked).
  If `windows-import.ps1` gives trouble, use `python aj_art_exim.py import ...`
  on Windows (or report the exact error).

## Human-readable exports (open `.png`, `.json`, `.mid`, `.wav` formats)

Two commands produce images and standard files readable **without Animal Jam**:

### `human-export` (full archive: PNGs + JSONs + offline HTML gallery)

```sh
# Read straight from this Mac's local saves:
python3 aj_art_exim.py human-export --out ~/Documents/aj-art-exim-human-backup

# Or convert an existing machine-compatible export bundle:
python3 aj_art_exim.py human-export --bundle ajpw-art-export.zip --out ./human-archive
```

Options: `--out DIR` (required), and `--bundle PATH` **or** direct-source options
`--data-dir`, `--plist`, `--source-id` (same defaults and auto-detection as
`export`). Also supports `--tracks-only` (just music tracks), `--no-tracks`
(skip tracks), and `--no-audio` (skip synthesized `.wav` previews — still writes
`.json`, `.mid`, and piano-roll `.png`). Standard library only; pure-Python PNG
decoding takes roughly 90–110 seconds for 17 multi-layer paintings, plus ~18
seconds to render 9 tracks with audio (~11 MB of art plus ~20 MB of tracks).

Output layout:
- `index.html` — open in any browser for an offline gallery of all paintings,
  3D MasterBlocks previews, and music tracks with built-in `<audio>` players and
  download links. Uses only local relative paths; no network or Animal Jam
  installation needed.
- `index.json` — catalog of every exported file, original IDs/slots, MD5s,
  and format notes.
- `paintings/slot-XX.png` — **flattened full-resolution PNGs** (1880×1536 RGBA)
  with layers properly composited (bottom layer stacked first, `Layer001`
  composited on top).
- `paintings/thumbnails/thumb-XX.png` — the game's own thumbnails (157×128 RGB)
  with `.png` extensions (byte-identical to AJ's extensionless thumbnail files).
- `paintings/layers/slot-XX/Layer001.png` … — **original lossless layer PNGs**
  (byte-identical to the layer PNGs inside AJ's save ZIPs), so you can open them
  as separate layers in Photoshop, GIMP, Krita, etc. Listed **top-to-bottom**
  (`Layer001.png` is the topmost layer, matching AJ's ZIP convention).
- `masterblocks/NNN_<safe-name>.json` — **pretty-printed UTF-8 JSON** containing
  the complete draft:
  - `name` (string), `rotation` (`{"x":..,"y":..}`), `flags` (int)
  - `positions`: array of `{"x":..,"y":..,"z":..}` integer grid coordinates
  - `colors`: parallel array of `{"r":..,"g":..,"b":..,"a":..}` integer 0–255
    RGBA values (same length and index order as `positions`; block `i` is at
    `positions[i]` with color `colors[i]`).

  Together these are everything needed to recreate the 3D voxel model in any
  voxel/3D tool or script.
- `masterblocks/NNN_<safe-name>.png` — rendered isometric 3D **preview PNG**
  companion to each `.json` model. This preview is a
  convenience render (painter's-order isometric cubes); the `.json` is the exact,
  authoritative block data.
- `tracks/NNN_<safe-name>.json` — human-readable track data:
  - `bpm` (quarter-note BPM), `song_length_steps` (sixteenth-note steps),
    `duration_seconds` (`steps / bpm * 15.0`, matching AJ's `GetSongLengthInSeconds`),
    `time_unit_note`, `in_game_save_list`
  - `name_def_ids` and `name_def_id_list`: the three name-part DefIds AJ combines
    into the displayed song title
  - `layers`: array of `{layer_index, patch_def_id, note_count, notes}`, each note
    with `midi_note` (standard MIDI pitch, C4 = 60), `note_name` (e.g. `"C4"`),
    `gain` (AJ float gain, 1 = default volume), `start_step`, `duration_steps`,
    `start_seconds`, `duration_seconds`
  - `raw_csv`: the exact uncompressed AJ CSV string for complete fidelity.
- `tracks/NNN_<safe-name>.mid` — **standard multi-track MIDI file** (SMF format 1,
  96 PPQ where 24 ticks = 1 game step, tempo meta event from BPM, 4/4 time
  signature, track-name meta events, one MIDI channel per AJ layer). Opens in
  GarageBand, Logic, Ableton Live, Audacity, MuseScore, etc. Velocity is mapped as
  `clamp(round(gain*110), 1, 127)`, and general-purpose GM program numbers are
  assigned per layer for convenient playback (AJ's own instrument patches are
  referenced by `patch_def_id` in the JSON, not GM numbers).
- `tracks/NNN_<safe-name>.wav` — **rendered audio preview** (22,050 Hz, 16-bit mono
  PCM WAV playable anywhere). **Important:** this is a simple software-synthesized
  preview using basic oscillators (different waveform per layer), **not** Animal
  Jam's proprietary AudioHelm synth/sample instrument sounds. Exact AJ playback
  requires Play Wild itself (via `import`); `.mid` lets you render clean audio
  with any instrument of your choice outside AJ.
- `tracks/NNN_<safe-name>.png` — **piano-roll chart PNG** (time left-to-right with
  bar lines every 16 steps and beat lines every 4 steps, MIDI pitch on Y, one color
  per AJ layer with color swatches along the bottom; very low pitch values like
  percussion-row `0` notes are drawn in a separate strip at the bottom so the
  melody remains legible).

`human-export` output is for viewing, editing, and recreation — **do not** feed
it to `import` (use the machine-compatible `export` bundle for that).

### `flatten` (flattened PNGs from an existing bundle)

```sh
python3 aj_art_exim.py flatten ajpw-art-export.zip --out-dir ./flattened-pngs
```

Writes one full-resolution flattened PNG per painting in a bundle without
re-reading the Mac's game folders.

## Export bundle format (`aj-art-exim/1`)

Produced by `export` as a folder or `.zip` (note: `.zip` is git-ignored by this
repo — never commit real artwork bundles to a public repository):

- `manifest.json`:
  - `format`: `"aj-art-exim/1"`
  - `exported_at`: local timestamp string
  - `source_id`: numeric account ID string detected on the source Mac
  - `source_save_list_count`: number of names in source `MasterblockSaveList`
  - `source_track_save_list_count`: number of names in source `MusicSequencerSaveList`
  - `paintings`: list of `{slot, filename, thumb_filename, layers, md5, thumb_md5, size}`
  - `masterblocks`: list of `{name, in_save_list, block_count, file}`
  - `tracks`: list of `{name, in_save_list, bpm, song_length, num_tracks, note_count, file}`
    (`tracks` may be `[]` or absent in older/art-only bundles; `import` and
    `verify` handle both transparently).
- `paintings/<filename>` and `paintings/<thumb_filename>`: exact original
  painting ZIP bytes and thumbnail PNG bytes from the source Mac (filenames in
  the bundle retain their source `<ID>`; `import` renames them for the target).
- `masterblocks/<NNN>.json`: decoded compact MasterBlocks JSON for each draft
  (all 26 on the investigated Mac, with `in_save_list` in `manifest.json`
  recording whether each was in `MasterblockSaveList`).
- `tracks/<NNN>.json`: compact structured track JSON:
  `{"format":"aj-music-track/1","name":"<saveName>","version":1,"name_def_ids":"72537/72568/72618","bpm":114,"num_tracks":4,"song_length":304,"layers":[{"patch_def_id":"75409","notes":[[59,1,0,2],...]}]}`
  Each note is `[midi_note, gain, start_step, duration_steps]`. `import` serializes
  `layers`/`bpm`/`song_length`/`version`/`name_def_ids` back to CSV and encodes it
  into AJ's exact compressed payload format (so editing notes or `bpm` in this JSON
  and re-importing applies your edits). Tracks have no file checksum preferences.

## Backups produced during the original investigation (this Mac)

For reference on the original Intel Mac, three backup sets were generated outside
the repo (none of them committed to git):
- `~/Documents/aj-art-exim-backup` — machine-compatible export folder
  (`verify`-passed; 17 paintings, 26 MasterBlocks JSONs, and 9 music track JSONs).
- `~/Documents/aj-art-exim-human-backup` — `human-export` output (art PNGs/JSONs,
  track `.json`/`.mid`/`.wav`/`.png` files, `index.html` gallery/player).
- `~/Desktop/ajpw-transfer/` — ready-to-copy Windows folder containing
  `ajpw-art-export.zip` (with tracks), `windows-import.ps1`, `aj_art_exim.py`, and
  `TRANSFER-INSTRUCTIONS.txt`.

## How to back up manually (without tools)

With the game closed, copy these two items somewhere safe:
- `~/Library/Application Support/com.WildWorks.AnimalJam/` (only the
  `ArtStudioPainting__v2_*` files are art drafts; there are also caches)
- `~/Library/Preferences/com.WildWorks.AnimalJam.plist` (holds Art Studio MD5
  checksums, `MasterblockSaveList`, MasterBlocks drafts, `MusicSequencerSaveList`,
  Music Sequencer track drafts, and `cryptoKey`)

Do not rely on `~/Library/Application Support/WildWorks/Play Wild/Play Wild.zip`
left over on the investigated machine — it is a truncated zip of the game app
`build/` folder (only ~2.4 MB, no End-of-Central-Directory record), **not** art.

Note: the launcher's `launcher.ini` contained `PurgeContent=1` on the investigated
Mac, which wiped `build/` game binaries during an interrupted update on
Sep 24. Local drafts live outside `build/` and survived `build/` being deleted
(`/Applications/Play Wild.app` itself is only the installer/launcher), but keep
independent backups anyway.

---

## Technical research notes

Investigated read-only on an Intel Mac (Darwin 24, x86_64) and from WildWorks'
public desktop build packages (Mac `osx_128.1.11_2590`, Windows `win64_128.1.11_2590`).

### App layout and data paths

- `/Applications/Play Wild.app` is only the **installer/launcher**
  (`CFBundleIdentifier = com.WildWorks.AJPWInstaller`, launcher `1.1.10`).
- The actual game uses Unity `2021.3.58f1`, bundle ID `com.WildWorks.AnimalJam`
  (IL2CPP native binary `GameAssembly.dylib` on Mac / `GameAssembly.dll` on Windows).
- Unity `Application.persistentDataPath`:
  - **macOS:** `~/Library/Application Support/com.WildWorks.AnimalJam/`
  - **Windows:** `%USERPROFILE%\AppData\LocalLow\WildWorks\Animal Jam` (verified
    `app.info` in the Windows package is `WildWorks\nAnimal Jam`; executable is
    `build/Play Wild.exe`).
- Unity `PlayerPrefs` backend:
  - **macOS:** binary plist `~/Library/Preferences/com.WildWorks.AnimalJam.plist`
    (values are strings or data blobs; obfuscated prefs are base64 ASCII strings).
  - **Windows:** registry `HKCU\Software\WildWorks\Animal Jam`, string values as
    `REG_SZ` (value names and values are base64 ASCII strings for obfuscated prefs).

### 2D Art Studio local paintings

- Painting file: `ArtStudioPainting__v2_<ID>_<slot>` (17 files, slots `0`–`16`).
- Thumbnail: `ArtStudioPainting__v2_<ID>_Thumb_<slot>` — plain 157×128 8-bit RGB
  PNG with no file extension.
- Painting container: unencrypted standard ZIP (deflate), entries
  `Layer001`..`LayerNNN` (1–10 observed), each a **1880×1536 8-bit RGBA PNG**.
  No zip comments or extra fields.
- **Layer order is top-to-bottom in the ZIP:** `Layer001` is the topmost layer and
  the highest-numbered `LayerNNN` is the bottom background (often a fully opaque
  solid fill). Stack from the last entry up to `Layer001` when compositing
  (`reversed(sorted(namelist()))`), alpha-over onto a transparent canvas.
- PlayerPrefs checksums: each painting and each thumbnail has an obfuscated
  PlayerPrefs string entry under plaintext key `<filename>_CheckSum`
  (34 total: 17 main + 17 thumb). Plaintext value is the **32-char lowercase MD5
  hex string of the file's bytes**. `PaintingSaveThumbnail.LoadFile` compares
  `SharedUtils.CalculateCheckSum` against the stored checksum, so imported files
  must have matching `_CheckSum` prefs for their target filenames (importer
  computes fresh MD5s of the exact bytes it writes).

### MasterBlocks local drafts

Stored in `ObscuredPrefs` PlayerPrefs entries, not separate files:

- Draft entry plaintext key: `<ID>Masterblocks_<saveName>` (e.g.
  `99054512Masterblocks_1/22/2025 3:45:32 AM`).
- Draft value plaintext is compact UTF-8 JSON (compact `,`/`:` separators, no
  spaces):
  `{"name":"<saveName>","rotation":{"x":0,"y":0},"positions":[{"x":..,"y":..,"z":..},...],"colors":[{"r":..,"g":..,"b":..,"a":255},...],"flags":0}`
  Each block's position and RGBA color are stored in parallel `positions` and
  `colors` arrays. `name` matches the `<saveName>` key suffix.
- `<ID>MasterblockSaveList` is a string of comma-separated `<saveName>` values
  that controls which drafts are listed/loaded in the save UI. Save names may
  contain commas in theory, though observed names (dates/timestamps or user
  names) did not; importer splits on `,`.

### ObscuredPrefs obfuscation (Anti-Cheat Toolkit)

Identified from IL2CPP code (`CodeStage.AntiCheat.Storage.ObscuredPrefs`). On this
machine device-locking was disabled (`lockToDevice` trailer byte `0x00`) and the
shared `CryptoKey` was stored unencrypted (base64) in PlayerPrefs under the
plaintext key `9978e9f39c218d674463dab9dc728bd6` (value is a base64 string encoding
8 bytes, e.g. `J1cpA1AewrA=`). Let
`ck_chars = Encoding.UTF8.GetChars(base64decode(cryptoKey_b64))` (7 `char`s for
that key; can differ per key depending on UTF-8 sequences in the 8 random bytes).

- **Key names (`pk`):**
  1. Take UTF-16 code units of plaintext key name; XOR char `i` with
     `ck_chars[i % len(ck_chars)]` (`ObscuredString.InternalEncryptDecrypt`).
  2. Convert resulting chars to a string, UTF-8 encode, then base64 encode.
- **Values (`pv`):**
  1. Build a `char[]` key buffer `arr` of length `len(kn) + len(ck_chars)` where
     `kn` is the **plaintext key name** (`GetCryptoKey(kn)`), populated via
     `Buffer.BlockCopy` with **byte**-offset/byte-count parameters on a 2-byte
     UTF-16 `char[]` (ACTk quirk — overlaps and gaps are intentional here):
     - `Buffer.BlockCopy(ckChars, 0, arr, 0, ckChars.Length)`
     - `Buffer.BlockCopy(knChars, 0, arr, ckChars.Length + 1, kn.Length)`
     In effect, viewing the zero-initialized buffer as bytes `b`: `b[0:Lck]` =
     first `Lck` bytes of UTF-16LE `ckChars`, `b[Lck+1 : Lck+1+Lkn]` = first `Lkn`
     bytes of UTF-16LE `knChars`, all other bytes `0` (`Lck = len(ck_chars)`,
     `Lkn = len(kn)` in UTF-16 code units). The XOR key bytes are then simply
     `b[0], b[2], b[4], ...` (the low byte of each `char` in `arr`).
  2. XOR plaintext UTF-8 bytes cyclically with that low-byte array
     (`EncryptDecryptBytes`).
  3. Append **7 unencrypted trailer bytes**: `[0x0F, 0x03, 0x00]` (string type tag
     `0x0F`, format marker `0x03`, device-lock byte `0x00`) followed by 4-byte
     little-endian **xxHash32** of the plaintext bytes.
  4. Base64 encode the whole buffer.
  5. Each registry/plist entry is a single `REG_SZ`/string value under `pk`.

Both bundled codecs implement this exact pipeline (the C# code in PowerShell
uses real `char[]` and `Buffer.BlockCopy` directly, and Python replicates the
byte-level `char[]` layout explicitly) and round-trip all 137 keys, 61 art
values, and 10 music values byte-for-byte on the source machine.

### Music Sequencer tracks (verified from IL2CPP disassembly)

Storage in PlayerPrefs (`ObscuredPrefs` strings — same codec as above, sharing
`cryptoKey`, which we never overwrite on import):
- Draft entry plaintext key: `<ID>MusicSequencer_<saveName>` (e.g.
  `99054512MusicSequencer_11/18/2025 9:14:15 AM`).
- `<ID>MusicSequencerSaveList`: comma-separated `<saveName>` values controlling
  which tracks are listed in the in-game Load menu (9 draft keys on this Mac, 2
  listed names). Unlike paintings, tracks have **no** `_CheckSum` prefs.

**Outer compression (`TextCompressor.Compress` / `Decompress`, confirmed from
x86_64 native code):**
- `Compress(string csv)`:
  1. `utf8 = Encoding.UTF8.GetBytes(csv)`.
  2. `gz = GZipStream` compression of `utf8`.
  3. Output buffer = `4 + len(gz)` bytes: first 4 bytes `BitConverter.GetBytes(len(utf8))`
     (uint32 little-endian uncompressed UTF-8 byte length), followed by `gz` bytes.
  4. `Convert.ToBase64String(...)` — this base64 string is the plaintext string
     value passed to `ObscuredPrefs.SetString` (so `dec_value` returns the ASCII
     bytes of that base64 text).
- Exact byte-for-byte match on all 9 Mac tracks using Python `zlib.compressobj(6,
  zlib.DEFLATED, 16+zlib.MAX_WBITS)` with gzip header byte 9 (OS byte) set to
  `0x13` and MTIME bytes 0–3 = 0 (matches Unity/.NET gzip header
  `1f 8b 08 00 00 00 00 00 00 13`).

**Inner CSV grammar** (verified from `Song.SerializeSong` / `DeSerializeSong`,
`MusicSequence.SerializeSequence` / `DeSerializeSequence`, `Note.SerializeNote`,
`SequenceStringReader`, and `Song..cctor`):
- Global header (**5 tokens**; `DataVersion = 1`):
  `DataVersion, CombinedNameDefIds, BPM, NumTracks, SongLength`
  - `DataVersion`: integer `1` (`NUM_TOKENS` per note is also `4`).
  - `CombinedNameDefIds`: slash-separated 3 DefIds string (e.g.
    `"72537/72568/72618"`) — AJ's Music Sequencer names songs from 3 name-word
    DefIds (`CombinedNameDefIds` / `SetNameByDefIds` / `setDefIdsByString`).
    The save filename/pref key suffix `<saveName>` is separate (timestamp string).
  - `BPM`: integer quarter-note BPM (e.g. `114`, `116`).
  - `NumTracks`: integer number of instrument layers/tracks (`0`–`4` observed;
    game enforces `maxTracks` via `MaxSongTracksDefId`).
  - `SongLength`: integer song length in **sixteenth-note steps** (`Song.GetSongLengthInSeconds`
    computes `(SongLength / BPM) * 0.25 * 60.0` seconds — verified constants
    `0.25` and `60.0` in native code). `SongLength` can exceed the last note's end
    (e.g. 73 steps vs last note ending at 58 after edits). `StaffSize` is not
    serialized in v1.
- Followed by `NumTracks` layer sections, each:
  `noteCount, PatchDefId,` then `noteCount` groups of **4 tokens**:
  `MidiNote, Gain, StartIndex, Duration`
  - `PatchDefId` is serialized as a **string** (`[r14+0x20]` string field), e.g.
    `"75409"`, `"70465"`, `"70391"`.
  - `MidiNote`: integer MIDI pitch (`0`–`127`; `Note` `_midiNote` at `+0x10`,
    `GetOffsetFromC` = `MidiNote % 12`, octave number = `MidiNote//12 - 1` so
    C4 = 60 — matches `GetMidiNoteFromC(offset, octave) = offset + octave*12 + 12`).
    On load `MusicSequence.DeSerializeSequence` clamps `MidiNote` into `[0, 127]`
    (`cmovge 127` / `cmovle 0`). Percussion-like layers can use small values
    such as `0`.
  - `Gain`: float (`movss` at `Note+0x14`, serialized via float `ToString` with
    culture-invariant `.` decimal point — `1` in all observed notes).
  - `StartIndex`: integer sixteenth-note step position (`Note+0x18`).
  - `Duration`: integer duration in sixteenth-note steps (`Note+0x1c`).
  - Serialized tokens are comma-separated with no trailing comma (`StringBuilder`
    trailing comma removed at end of `SerializeSong`). Each layer section is
    emitted in `GetAllNotes()` order (top-to-bottom order as stored — preserved
    verbatim by our parser and serializer).

### Legacy `.ajart` / `.ajgart` (not used here)

[ajart-studio-edit](https://github.com/v31l-sys/ajart-studio-edit) documents the
legacy Flash Animal Jam format (AES-CBC with a 36-char UUID key/IV, zlib + AMF,
711x434 PNG). Play Wild's Unity local drafts use none of that — 2D drafts are
unencrypted ZIPs of PNG layers, 3D drafts are JSON in obfuscated PlayerPrefs, and
Music Sequencer tracks are gzip+base64 CSV in obfuscated PlayerPrefs.

### Official feature references

- [Masterpieces](https://help.animaljam.com/hc/en-us/articles/360012109773-What-are-Masterpieces)
- [Masterblocks](https://help.animaljam.com/hc/en-us/articles/360049615053-What-are-Masterblocks)
- [Game issue / uninstall warning](https://help.animaljam.com/hc/en-us/articles/115013736628-What-if-I-have-a-Game-Issue)
