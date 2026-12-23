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
- **Track instruments are identifiable and map to real named instruments.**
  Each layer's `PatchDefId` in the CSV is a **`BundleIDChart` `DefID`** (a
  `BundleIDDef` passed to `DownloadPatchPrefab`), which resolves to a prefab
  asset (`Audio/Sequencers/Seq_*`). Each prefab's
  `SequencerPatchLocalizedName.PatchDefId` component field is a separate
  **`LocalizationChart` `DefID`** that gives the English instrument name. We
  verified all 10 real instruments plus unlock bits, keyzones, and auto-title
  words from local chart caches, Unity asset bundles, and the IL2CPP binary.
- The `<ID>` in draft filenames/keys (e.g. `99054512`) is a **numeric
  account/profile ID**, not a machine identifier. On import, files and pref keys
  are written for the chosen target account ID, checksums are recomputed, and
  values are re-encrypted with the **destination machine's own** `ObscuredPrefs`
  `cryptoKey` (so existing preferences on the target keep working).

## Tools included

- `aj_art_exim.py` — Python 3 CLI using **only the standard library** (no pip
  packages needed). Runs on macOS and Windows. Subcommands:
  `export`, `export-users`, `site-export`, `verify`, `flatten`,
  `human-export`, `import`.
  `export-users` scans `~/Library` and `/Users/*/Library` for Animal Jam data
  and writes one `<out>/<sanitized macOS username>/<AJ account id>/` bundle per
  macOS user and AJ account (users whose data is unreadable from the current
  session are reported, not failed — run it while logged in as that user).
- `windows-import.ps1` — self-contained PowerShell 5.1+ importer with inline C#
  crypto for Windows machines that **do not have Python installed**.
- `tools/chart_cache_reader.py` — stdlib-only **read-only** decoder for AJ's cached
  `ChartCache/*.db` SQLite chart databases (`BundleIDChart`, `LocalizationChart`,
  `PotionChart`, `ListChart`, etc.). Opens databases with `mode=ro&immutable=1` and
  handles encrypted and unencrypted cells. Useful for looking up instruments,
  unlocks, or strings beyond the built-in catalog.

## Deep research notes (reversing map & open leads)

For contributors extending this project (synth patches, percussion mapping, new
builds, cloud/shared compositions, or the built-in "export as Den Music" path), see
[`RESEARCH-NOTES.md`](RESEARCH-NOTES.md). It records exact IL2CPP v31 metadata/table
offsets, `methodPointers` indexing rules, `Il2CppType`/`fieldOffsets` lookup tricks,
string-literal token encoding, verified class/method VAs for build
`osx_128.1.11_2590`, generic-method resolution dead ends, CDN URL patterns we tried
that returned 404, and concrete next leads — written so others don't repeat them.

`tools/chart_cache_reader.py` quick start:

```sh
python3 tools/chart_cache_reader.py --list-tables
python3 tools/chart_cache_reader.py --table BundleIDChart --filter MusicSequencer
python3 tools/chart_cache_reader.py --table LocalizationChart --filter PatchNames
```


## Quick start: Mac to Windows

An export bundle is a directory or `.zip` containing clean, **unencrypted**
canonical data (`manifest.json`, painting ZIPs and thumbnails in `paintings/`,
decoded MasterBlocks JSON files in `masterblocks/`, structured track JSON in
`tracks/`, and a reference `instruments.json`). It contains no obfuscated
PlayerPrefs values: import re-encodes and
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

## Backing up every user on a shared Mac (`export-users`)

`export` covers one AJ account (auto-detected, `--source-id` overrides). On a
shared Mac, `export-users` backs up **every** macOS user and **every** AJ
account in one run:

```sh
python3 aj_art_exim.py export-users --out ajpw-backups
```

It scans `~/Library` and `/Users/*/Library` for
`Application Support/com.WildWorks.AnimalJam` and
`Preferences/com.WildWorks.AnimalJam.plist`, then for each macOS user detects
all numeric AJ account IDs present (from `ArtStudioPainting__v2_<ID>_*`
filenames and decrypted `MasterblockSaveList` / `MusicSequencerSaveList`
PlayerPrefs keys) and writes one canonical `aj-art-exim/1` bundle per account:

```
ajpw-backups/
  <macOS username>/          # sanitized, e.g. "eleanor"
    <AJ account id>/         # e.g. "99054512" — one bundle per AJ account
      manifest.json
      paintings/  masterblocks/  tracks/  instruments.json
```

- **Folder naming:** the macOS username forms the user folder; the numeric AJ
  account ID forms the account folder. The game does not store AJ usernames in
  readable local data (only `username_set`-style flags), so the account ID is
  the only reliable per-player identifier.
- **Sanitization** (`sanitize_folder_name`): characters `<>:"/\|?*` and
  control characters become `_`; trailing dots and spaces are stripped
  (Windows); reserved DOS device names (`CON`, `PRN`, `AUX`, `NUL`,
  `COM1`–`COM9`, `LPT1`–`LPT9`) gain a leading underscore; names are capped at
  64 characters; collisions get `-2`, `-3`, … suffixes. Resulting names are
  safe on both macOS and Windows.
- **Permissions:** another macOS user's `~/Library` is typically mode `700` and
  unreadable from your session. Such users are listed in the JSON report as
  `inaccessible (run export-users while logged in as this user)` — no data is
  skipped silently and the run does not fail. Log in as each user (or run the
  command once per user) to capture their data.
- **Tracks:** add `--no-tracks` to exclude Music Sequencer tracks.

The per-account bundles are canonical: verify them with
`python3 aj_art_exim.py verify <bundle dir>` and convert each to open formats
with `human-export --bundle <bundle dir> --out <folder>` for per-account
`index.html` galleries.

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
- MasterBlocks 3D / D3 outputs verified on all 26 real drafts:
  - **USDZ / USD:** all 26 `.usdz` pass macOS Apple `usdchecker -t --arkit` (strict
    mode, zero warnings, RealityKit compatibility rules) and internal 64-byte
    entry offset alignment checks. (An initial unaligned prototype was rejected
    by `usdchecker` and fixed by padding the ZIP local-header extra field.)
  - **`.glb`:** validated binary header/chunk lengths, JSON/BIN chunk alignment,
    bufferView byte offsets/lengths, accessor `min`/`max` matching vertex data,
    index bounds, and CCW-outward winding against normals; additionally rendered
    back from exported `.glb` bytes with a Python z-buffer triangle rasterizer and
    visually compared against AJ's isometric previews (geometry and orientation match).
  - **`.obj`+`.mtl`, `.stl`, `.3mf`, `.csv`, `.json`, `.svg`:** `.obj` vertex/face
    indices and `usemtl` material names verified against `.mtl` definitions;
    binary `.stl` size = `84 + 50*triangle_count`; `.3mf` ZIP CRCs and all three XML
    parts parsed with ElementTree, triangle vertex/material indices checked and
    `.3mf` triangle counts equal `.stl` counts; SVG parses as XML with `data-*`
    attributes; CSV/web JSON row and block counts match.
  - **WebGL viewer:** JavaScript syntax checked with `node --check`; pure JS mesh
    builder face counts and unit normals verified in Node to match Python's mesh
    builder on all 26 drafts; and `masterblocks/viewer.html` opened via `file://`
    in **headless Google Chrome with SwiftShader WebGL** (`?d=13` and `?d=2` deep
    links) with zero console/shader errors and screenshots visually verified
    (sidebar selection, 3D model, edges/shading, ground grid, and links all rendered).
  - All relative links in `index.html` and `viewer.html` verified to point to
    existing files. `tools/blender_import_grid.py` passed Python AST/syntax checks.
- **Not tested in real runtime:** Blender itself (not installed on the Mac —
  `.glb` follows glTF 2.0 spec and passed structural/mesh checks, but native Blender
  import and `tools/blender_import_grid.py` execution inside Blender are untested),
  USDZ in macOS Quick Look GUI (`qlmanage -t` headless hung, so `usdchecker` CLI and
  Python z-buffer renders were used instead), and slicers importing `.3mf`.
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
- **Instrument patch unlocks are account-based (server userVars):** which
  instrument sound packs an account has unlocked is stored in AJ server-side
  userVar bits (`UserVarsChart` `70542`, bitfield bits `0`–`8`), not in local
  PlayerPrefs draft entries. Importing a track does **not** grant locked
  instrument patches on a different account. Log into the **same AJ account**
  on Windows so server-synced unlocks carry over, and verify playback in the
  Music Sequencer (or choose how the target handles tracks using unowned
  patches). The full bit/potion mapping is in `instruments.json` and the
  [instrument reference section](#instruments-and-unlocks-verified).
- **Instrument names & auto-title words are now resolved and verified:**
  `patch_def_id` (`BundleIDChart` DefID) is mapped to its real instrument name
  via prefab asset + prefab label `LocalizationChart` DefID, and `name_def_ids`
  (`72537/72568/72618`, etc.) resolve via AJ's 3 name-barrel `ListChart` lists
  to the English title words (e.g. `"Cool Cool Composition"`). Both raw IDs and
  resolved labels are exported.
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
# Read straight from local macOS saves:
python3 aj_art_exim.py human-export --out ./aj-human-backup

# Or convert an existing machine-compatible export bundle:
python3 aj_art_exim.py human-export --bundle ajpw-art-export.zip --out ./human-archive
```

Options: `--out DIR` (required), and `--bundle PATH` **or** direct-source options
`--data-dir`, `--plist`, `--source-id` (same defaults and auto-detection as
`export`). Also supports `--tracks-only` (just music tracks), `--no-tracks`
(skip tracks), `--no-audio` (skip synthesized `.wav` previews — still writes
`.json`, `.mid`, and piano-roll `.png`), and `--mb-formats LIST` (comma-separated
MasterBlocks 3D/D3 formats; default is all of `html,glb,obj,stl,3mf,usdz,d3,svg`,
pass `none` for just the original AJ JSON + isometric PNG). Standard library only; pure-Python PNG
decoding takes roughly 75–110 seconds for 17 multi-layer paintings, plus ~11–18
seconds to render 9 tracks with audio (~11 MB of art plus ~20 MB of tracks).

**Watermarking** (`--watermark`): overlays a watermark block, centered, on
every flattened painting PNG and MasterBlocks preview PNG (layer images,
thumbnails, and the canonical export bundle are never modified). The block is
the watermark image on top, with the logo left of the site-name text below it;
the whole block is alpha-blended at `--watermark-opacity` (default `0.5`,
multiplying each layer's own alpha — the site text is rendered with a built-in
5×7 pixel font, white with a dark outline). Both images are caller-supplied;
**no watermark assets ship with this project**:

```sh
python3 aj_art_exim.py human-export --bundle ajpw-art-export.zip --out ./human-archive \
  --watermark \
  --watermark-image ~/Downloads/watermark.png \
  --watermark-logo /path/to/logo.png \
  --watermark-text example.com \
  --watermark-opacity 0.5
```

`--watermark-image` and `--watermark-logo` are required when `--watermark` is
used; both should be PNGs with alpha. `--watermark-text` defaults to
`pecangoose.art`. The exact image and logo bytes used are copied into the
export under `watermark/` (original file names) together with
`watermark.json` (text, opacity, source paths, sha256, timestamp), so a
watermark file changed on disk later never retroactively alters what an old
export was marked with. `site-export` additionally writes a
`watermark/.htaccess` denying Apache HTTP access to those assets on the
deployed site.

### `site-export` (watermarked art straight into a site clone)

For sites like pecangoose.art that display the exports, `site-export` writes
watermarked painting PNGs and MasterBlocks previews directly into a site
repository and regenerates its gallery:

```sh
python3 aj_art_exim.py site-export --site-repo ../pecangoose.art \
  --bundle ajpw-backups/eleanor/99054512 \
  --watermark --watermark-image ~/Downloads/watermark.png --watermark-logo logo.png
```

Each run writes watermarked PNGs under
`<site-repo>/art/archive/<source-name>/<account-id>/` (`paintings/`,
`masterblocks/`, `watermark/`, `models3d/`), plus saved-list Music Sequencer
tracks (`in_save_list`) into the shared content-addressed folder
`<site-repo>/art/tracks/tr-<hash>.{json,mid,png}` (slim remix JSON with step
timing, MIDI pitches, gain, and resolved drum codes; original MIDI; watermarked
piano-roll PNG — deduplicated globally by musical content hash). It then runs
the site's `gen_archive.py`, `gen_models.py`, `gen_tracks.py`,
`gen_sculpture_groups.py` (rebuilds the unified `/admin` sculpture pair map
`admin/sculpture-groups.json`), and `publish_state.py` (`sync` default) if
present — the last step removes any
re-exported files matching the site's git-tracked `deleted` tombstones (assets
permanently deleted from the site's `/admin`) and refreshes `pub/` symlinks and
`published.js`. The `watermark/` directory gets
an Apache `.htaccess` denying web access to the full-resolution assets. Each
(source, account) folder is written independently — exports from different
machines into clones of the same site never overwrite each other's files.
Without `--bundle` it reads local macOS saves like `export`.

`paintings/` and `masterblocks/` get watermarked PNGs (listed on the site's
`archive.html`), deduplicated by rendered PNG content within each account folder
so two slots/dates with identical output produce one image. Any stale `*.png`
files in those two folders from an earlier run (for example after save-list
indices shifted) are deleted on re-export; only that machine's own
`<source-name>/<account-id>/` folder is touched. `models3d/<hash16>/` gets full 3D
model packages (`.glb`, `.obj`+`.mtl`, `.stl`, `.3mf`, `.usdz`, watermarked
`preview.png`, and `model.json` voxel data) for saved-list (`in_save_list`)
MasterBlocks models only. Unreferenced `models3d/<hash16>` folders are kept on
disk because existing `3d-data.js` links may still point at them; the site's
`gen_models.py` decides what enters `3d-data.js` — appending only models that
match neither an existing entry's canonical (order-independent) voxel hash nor
its trivial near-copy rule (≤5% block-count difference, ≥95% shared positions of
the larger model, ≥98% identical colors on shared positions). Existing model
indices, IDs, and `?d=N` links stay unchanged on subsequent exports.

**The source name is required and never your real username.** It resolves
from `--source-name`, then from the gitignored per-clone `local.yaml`:

```yaml
source_aliases:
  eleanor: pecangoose
```

If neither is set, `site-export` fails loudly instead of publishing your
macOS username. Copy `local.yaml.example` to `local.yaml` on each machine and
map its username to that machine's public alias.

Output layout:
- `index.html` — open in any browser for an offline gallery of all paintings,
  3D MasterBlocks previews, and music tracks with instrument names on each
  card, built-in `<audio>` players, download links, and an **Instruments
  Reference** table at the bottom. Uses only local relative paths; no network
  or Animal Jam installation needed.
- `index.json` — catalog of every exported file, original IDs/slots, MD5s,
  resolved track `display_title` and `instrument_names` summaries, and format notes.
- `instruments.json` — standalone verified instrument catalog (the 10 real
  instruments plus one unlisted test entry, ID namespaces, prefab bundle names,
  AudioHelm engine types, mixer groups, unlock potion/userVar-bit mappings,
  sampler keyzones) plus the 118 `track_name_words` used for auto-titles.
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
- `masterblocks/viewer.html` — **interactive offline 3D visualizer** for all
  MasterBlocks drafts (self-contained WebGL1, zero external scripts or CDN calls).
  Open directly from disk (`file://`) or click through from `index.html`. Supports
  draft list + filter search, dropdown, prev/next buttons and `←`/`→` keys, deep
  links (`viewer.html?d=13` opens the 14th draft, 0-based index), drag to orbit,
  Shift+drag/right-drag to pan, scroll to zoom, double-click reset, toggles for
  block edges, lighting, ground grid, and auto-rotate, background color picker,
  PNG screenshot export, per-model download links, and an automatic static-PNG
  fallback if WebGL is unavailable.
- `masterblocks/3d/` — 3D model files per draft (`NNN_<safe-name>` basename):
  - `.glb` — **glTF 2.0 binary** with vertex colors (`COLOR_0` linear float RGBA),
    normals, and indexed triangles. Best single-file choice for Blender,
    Three.js (`GLTFLoader`), Babylon.js, `<model-viewer>`, etc.
  - `.obj` + `.mtl` — **Wavefront text mesh** (quad faces grouped by color with a
    `usemtl` material per unique color; `.mtl` `Kd` in linear RGB). Universal
    fallback for Blender and nearly every 3D tool.
  - `.usdz` — **Apple USDZ** package (`model.usda` first entry, uncompressed and
    64-byte aligned, per-mesh `displayColor`/`displayOpacity` in linear color).
    For macOS/iOS Quick Look, RealityKit, and USD pipelines.
  - `.stl` — **binary STL** triangle mesh (no color — STL never stores color).
    1 AJ block = 1 STL unit (unitless in slicer; scale in your slicer).
  - `.3mf` — **3MF** Core package with `<basematerials>` base colors and per-triangle
    `p1` material indices, declared in **millimeters** with 1 AJ block = 1 mm
    (a 24-block model is 24 mm wide — scale up/down in PrusaSlicer, OrcaSlicer,
    Bambu Studio, Cura, etc.). Interior shared faces are culled in all mesh formats.
- `masterblocks/d3/` — **D3 / web-data friendly outputs** per draft:
  - `.csv` — one row per block: `index,x,y,z,r,g,b,a,color_hex`. Load directly with
    `d3.csv(...)`. Coordinates are **exact original AJ integer grid coordinates**.
  - `.json` — normalized viewer/data JSON (`format: "aj-masterblocks-3d/1"`) with
    `blocks` (`x`, `y`, `z`, `color` hex, `rgba` array), `block_count`,
    `exposed_face_count`, `origin_offset` (`[ox, oy, oz]`), and `axis_note`.
  - `*_views.svg` — crisp **three-view orthographic SVG chart** (top, front, side;
    one `<rect>` per visible grid pixel). Every `<rect>` carries `data-x`, `data-y`,
    `data-z` (original AJ grid coords) and `data-rgb` attributes, so D3 can select,
    filter, restyle, or bind data to individual blocks in each view.

### MasterBlocks 3D coordinate convention and face culling

Verified on all 26 real MasterBlocks drafts on the investigated Mac:
`positions` are integer grid cells (x in `-16..15`, y in `0..31` starting at the
floor, z in `-11..8`; no duplicate cells), `colors` is parallel with `a = 255`
for every block, `rotation` was `{"x":0,"y":0}` and `flags` `0` on all drafts.
Drafts range from 141 to 929 blocks (6,343 total), with only ~6–12 unique colors
per draft.

- Each block at integer `(x, y, z)` occupies the unit cube
  `[x, x+1] × [y, y+1] × [z, z+1]` (matching the existing isometric preview).
- Unity/AJ is **left-handed, Y-up**; Blender, glTF, USD, and OBJ conventions are
  **right-handed**. Mesh exporters convert to **right-handed Y-up** with:

  `X = x_aj + ox`, `Y = y_aj + oy`, `Z = -z_aj + oz`

  where `ox, oz` center the model's X and Z bounds around `0` and `oy` places its
  lowest cube face on `Y = 0`. The exact `[ox, oy, oz]` is recorded in the web JSON
  and OBJ header comments (also in `masterblocks_mesh()`'s return). Triangle
  winding is CCW-outward in right-handed space (checked in tests). Blender's glTF
  importer automatically converts glTF Y-up to Blender Z-up and stands models on
  the Blender ground plane (Z=0). STL and 3MF keep the same right-handed orientation
  (STL/3MF slicers treat Z as up in many tools — rotate or orient in slicer if needed;
  Blender's glTF importer handles up-axis conversion for `.glb` automatically).
- **Interior face culling:** faces shared by two adjacent opaque blocks are omitted
  (saves ~60% of triangles and makes files smaller and cleaner in Blender). Colors
  use **sRGB→linear conversion** for glTF `COLOR_0`, OBJ `.mtl` `Kd`, and USD
  `displayColor` so renderers using linear color space reproduce AJ's sRGB block
  colors accurately. `.3mf` `displaycolor` uses the exact sRGB hex (`#RRGGBBFF`).

### Recommended formats by tool (and how to use them)

- **Blender (best interchange): use `.glb`.** In Blender: *File → Import → glTF 2.0
  (.glb/.gltf)*. One file per model, native materials/vertex colors, fast import,
  upright on Z=0. Use `.obj` (with sibling `.mtl` in the same folder) if you want
  plain-text editing or an older importer. To assemble **all** exported models into
  one labeled grid scene in a `.blend` file (and optionally render an overview
  PNG), a helper script is included — run it **inside Blender** (tested for syntax
  only; Blender itself was not installed on the test Mac):

  ```sh
  blender --background --python tools/blender_import_grid.py --       /path/to/aj-human-backup/masterblocks/3d --out masterblocks_grid.blend       --render masterblocks_grid.png
  ```

  Options after `--`: `--format glb|obj`, `--cols N`, `--spacing FLOAT`, `--out PATH`,
  `--render PATH`.
- **D3.js / data visualization:** D3 is primarily a **2D DOM/SVG/Canvas data-binding
  library**, not a 3D mesh engine — so there isn't a single "D3 3D file format".
  What D3 understands natively are **JSON, CSV, and SVG DOM elements**, all provided
  in `masterblocks/d3/` with exact AJ grid coordinates:

  ```js
  // With D3 v7 loaded (in Observable via d3 = require("d3"), or in an HTML page with D3):
  const blocks = await d3.csv("path/to/000_...csv", d3.autoType);
  // blocks -> [{index, x, y, z, r, g, b, a, color_hex}, ...] in exact AJ grid coords.

  const svgText = await (await fetch("path/to/000_..._views.svg")).text();
  const svgDoc = new DOMParser().parseFromString(svgText, "image/svg+xml");
  const rects = d3.select(svgDoc.documentElement).selectAll("rect[data-x]");
  // rects are 2D view <rect> elements carrying data-x / data-y / data-z / data-rgb
  // (in Observable, use FileAttachment("..._views.svg").text() instead of fetch).
  ```
  For **interactive 3D in a browser**, use our self-contained WebGL `viewer.html`
  (no dependencies, handles ~1,000 cubes at 60fps), or load the `.glb` files into
  **Three.js** / **`<model-viewer>`** (`.glb` is the standard web 3D format for both).
- **macOS Quick Look / iOS / RealityKit:** `.usdz` — opens in Quick Look or Reality
  Converter/Composer Pro, and all 26 pass Apple's strict `usdchecker -t --arkit`.
- **3D printing:** `.3mf` (keeps block colors) or `.stl` (universal, single-color;
  rotate to Z-up in your slicer if needed since coordinates are Y-up). Shared faces
  between adjacent opaque blocks are removed for **all** colors, so the exported
  mesh is one continuous outer boundary surface rather than hundreds of separate
  overlapping cube shells — slicers handle this cleanly (use your slicer's standard
  mesh check if your model touches only at corners/edges in a few places).
- `tracks/NNN_<safe-name>.json` — human-readable track data:
  - `bpm` (quarter-note BPM), `song_length_steps` (sixteenth-note steps),
    `duration_seconds` (`steps / bpm * 15.0`, matching AJ's `GetSongLengthInSeconds`),
    `time_unit_note`, `in_game_save_list`
  - `name_def_ids` and `name_def_id_list`: the three name-part DefIds AJ combines
    into the displayed song title, plus `display_title`: the resolved English
    words (e.g. `"Cool Cool Composition"`) from `TRACK_NAME_WORDS`
  - `instruments_used`: ordered unique instrument display names across layers
  - `layers`: array with `layer_index`, `patch_def_id` (exact AJ `BundleIDChart`
    ID string), `instrument_name`, `instrument_prefab`, `instrument_bundle_name`,
    `instrument_engine` (`"helm_synth"` or `"sampler"`), `default_unlocked`,
    `unlock` (`{potion_def_id, uservar_def_id, uservar_bit}` or `null`), suggested
    `gm_program` / `gm_program_name` and `midi_channel` (1-based MIDI channel
    used in `.mid`), `note_count`, and `notes`. Each note has `midi_note` (AJ's
    exact stored pitch value, standard MIDI C4 = 60), `note_name` (e.g. `"C4"`),
    `gain` (AJ float gain, 1 = default volume), `start_step`, `duration_steps`,
    `start_seconds`, `duration_seconds`. Sampler layers also include
    `keyzone_clip` and `keyzone_group` on notes that fall in a keyzone range,
    and Drum Kit notes include `gm_drum_note` / `gm_drum_name` showing the GM
    percussion equivalent written to `.mid`.
  - `raw_csv`: the exact uncompressed AJ CSV string for complete fidelity.
- `tracks/NNN_<safe-name>.mid` — **standard multi-track MIDI file** (SMF format 1,
  96 PPQ where 24 ticks = 1 game step, tempo meta event from BPM, 4/4 time
  signature, descriptive track-name meta events including instrument name).
  Opens in GarageBand, Logic, Ableton Live, Audacity, MuseScore, etc. Velocity is
  mapped as `clamp(round(gain*110), 1, 127)`. Melodic layers use a General MIDI
  program matched to the instrument (Simple/Grand Piano → GM 1 Acoustic Grand
  Piano in 1-based numbering / program 0 in 0-based, Harp → GM 47 Orchestral Harp,
  Chirping Bells → GM 11 Music Box, Chip Synth → GM 81 Lead 1 Square, Sunny Synth
  → GM 90 Pad 2 Warm, Gentle Brass → GM 62 Brass Section, Gritty Brass → GM 64
  Synth Brass 2, Bass → GM 39 Synth Bass 1) on non-percussion channels. **Drum
  Kit layers are written to GM percussion channel 10 (1-based)** with each
  keyzone's sample mapped to its standard GM drum note (see the keyzone table
  below). The original AJ `midi_note` values are **never** altered in JSON,
  `raw_csv`, or machine re-import — GM drum translation applies only to `.mid`.
- `tracks/NNN_<safe-name>.wav` — **rendered audio preview** (22,050 Hz, 16-bit mono
  PCM WAV playable anywhere). **Important:** this is an instrument-informed
  software-synthesized preview (matched oscillator timbres for the melodic/synth
  instruments and short percussive one-shots for Drum Kit keyzones), **not**
  Animal Jam's exact AudioHelm synth patches or recorded sample library. Exact AJ
  playback requires Play Wild itself (via `import`); `.mid` lets you render with
  real instruments in any DAW.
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
  - `tracks`: list of `{name, in_save_list, bpm, song_length, num_tracks, note_count, display_title, instrument_names, file}`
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
- `instruments.json`: reference-only catalog of the verified instrument table
  and auto-title words (also embedded in `aj_art_exim.py`, so all labels resolve
  offline on any OS without reading `ChartCache` or `BundleCache`). `import` and
  `read_bundle` do not require it and ignore it when present; `patch_def_id` and
  note values in `tracks/<NNN>.json` remain exact and unmodified.

## How to back up manually (without tools)

With the game closed, copy these two items somewhere safe:
- `~/Library/Application Support/com.WildWorks.AnimalJam/` (the
  `ArtStudioPainting__v2_*` files are 2D art drafts; there are also caches)
- `~/Library/Preferences/com.WildWorks.AnimalJam.plist` (holds Art Studio MD5
  checksums, `MasterblockSaveList`, MasterBlocks drafts, `MusicSequencerSaveList`,
  Music Sequencer track drafts, and `cryptoKey`)

Note: the launcher's `launcher.ini` can contain `PurgeContent=1`, which tells the
launcher to delete `build/` game binaries during launcher updates. Local art and
music drafts live outside `build/` (in the app-data folder and PlayerPrefs plist),
and `/Applications/Play Wild.app` itself is only the installer/launcher — so local
drafts are unaffected by `build/` being replaced, but keep independent backups anyway.

---

## Technical research notes

(Companion deep-dive with exact IL2CPP offsets, VAs, and open leads: [`RESEARCH-NOTES.md`](RESEARCH-NOTES.md).)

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
8 bytes). Let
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
- Draft entry plaintext key: `<ID>MusicSequencer_<saveName>` (where `<saveName>`
  is typically a timestamp string like `11/18/2025 9:14:15 AM`).
- `<ID>MusicSequencerSaveList`: comma-separated `<saveName>` values controlling
  which tracks are listed in the in-game Load menu (9 draft keys on the
  investigated machine, 2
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
    `"75409"`, `"70465"`, `"70391"`. It is a `BundleIDChart` `DefID` — see
    [Instruments and unlocks](#instruments-and-unlocks-verified) for the full
    name/prefab mapping.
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

### Instruments and unlocks (verified)

There are **three different numeric ID namespaces** involved in a Music Sequencer
layer's instrument — confusing them is why prefab `PatchDefId` values initially
looked mismatched:

1. **Track CSV `PatchDefId` = `BundleIDChart` `DefID`** (serialized as a string by
   `MusicSequence.SerializeSequence`). In `MusicSequencerGame`, `patchDefList` and
   `DownloadPatchPrefab(inDef)` use `BundleIDDef` rows: `inDef` has its prefab
   asset-name key at `+0x38` and bundle path field at `+0x50` (passed to bundle
   download), and the loaded GameObject's mixer/sequencer is wired up via
   `MusicSequencePlaybackController.SetupMixersOnSequencer`.
2. **Prefab `Path` / asset** (`BundleIDChart` column `Path`, e.g.
   `Audio/Sequencers/Seq_Harp`), which ships in a Unity asset bundle named
   `osx_` + `Path` lowercased with `/` replaced by `_` (e.g.
   `osx_audio_sequencers_seq_harp`). All 10 real prefab assets exist in local
   `BundleCache` (`*.unity3d`, UnityFS 2021.3.58f1) and were inspected with
   UnityPy. Each prefab's root GameObject has a
   `SequencerPatchLocalizedName` MonoBehaviour with a single field
   `PatchDefId` (string) — and **that** `PatchDefId` is a `LocalizationChart`
   `DefID` whose `String` column is the English instrument name (verified in
   `SequencerPatchLocalizedName.get_LocalizedPatchName` disassembly and in
   `LocalizationChart` rows of key `MiniGame/MusicSequencer/PatchNames/*`).
3. **`LocalizationChart` display-name `DefID`** (e.g. `75403` = `"Harp"`), distinct
   from the `BundleIDChart` DefID `75409` that selects the Harp prefab in a track.

#### Verified instrument table

| Track `patch_def_id` (`BundleIDChart` DefID) | Display name (English) | Prefab label loc DefID | Prefab asset (`Path` leaf) | Bundle base name | AudioHelm engine | Unlock (potion DefID → userVar `70542` bit) |
|---|---|---|---|---|---|---|
| `70391` | Simple Piano | `70592` | `Seq_Piano` | `osx_audio_sequencers_seq_piano` | Helm synth (`HelmSequencer`), mixer `Piano` | Default unlocked (no potion) |
| `70465` | Drum Kit | `70593` | `Seq_DrumKit1` | `osx_audio_sequencers_seq_drumkit1` | Sampler (`SampleSequencer` + `Sampler`), 12 keyzones | `70562` → bit 2 |
| `70466` | Chip Synth | `70594` | `Seq_ChipSynth` | `osx_audio_sequencers_seq_chipsynth` | Helm synth, mixer `ChipSynth` | `70561` → bit 1 |
| `70467` | Bass | `70591` | `Seq_Bass` | `osx_audio_sequencers_seq_bass` | Helm synth, mixer `Bass` | `70560` → bit 0 |
| `75398` | Grand Piano | `75397` | `Seq_GrandPiano` | `osx_audio_sequencers_seq_grandpiano` | Sampler, 5 upright-piano keyzones | `75399` → bit 3 |
| `75405` | Chirping Bells | `75400` | `Seq_Bells` | `osx_audio_sequencers_seq_bells` | Helm synth, mixer `Bells` | `75404` → bit 4 |
| `75407` | Gritty Brass | `75401` | `Seq_GrittyBrass` | `osx_audio_sequencers_seq_grittybrass` | Helm synth, mixer `GrittyBrass` | `75411` → bit 5 |
| `75408` | Sunny Synth | `75402` | `Seq_SunnySynth` | `osx_audio_sequencers_seq_sunnysynth` | Helm synth, mixer `SunnySynth` | `75412` → bit 6 |
| `75409` | Harp | `75403` | `Seq_Harp` | `osx_audio_sequencers_seq_harp` | Helm synth, mixer `Harp` | `75413` → bit 7 |
| `75410` | Gentle Brass | `75406` | `Seq_SoftBrass` | `osx_audio_sequencers_seq_softbrass` | Helm synth, mixer `SoftBrass` | `75414` → bit 8 |

(`BundleIDChart` also contains `70470` → `MiniGames/MusicSequencer/Test` with
path `Audio/Sequencers/Test`. It is an unlisted test asset, not one of the 10
`PatchNames/` display names; the tool labels it `"Test (unlisted test patch)"`.)

All 8 Helm synth patches have a `HelmSequencer` component (channel `1`) and
`CoreAudioMixerReference` pointing to AudioMixer `MultiSequencer` (defined in
bundle `osx_audio_mixers_multisequencer`). Two instruments are sample-based
(`SampleSequencer` + AudioHelm `Sampler`, `mixerName: "MultiSequencer"`):

- **Grand Piano** (`patch_def_id` `75398`): `Sampler` `volumeOverride` = `1.0`,
  `useNoteOff_` = `1`, 5 keyzones from upright piano samples (`piano_upright_c0`
  through `c4`, root keys `24`, `36`, `48`, `60`, `72` covering ranges `0–31`,
  `32–43`, `44–55`, `56–67`, `68–126`).
- **Drum Kit** (`patch_def_id` `70465`): `Sampler` `volumeOverride` ≈ `0.524`,
  `useNoteOff_` = `0`, 12 one-shot keyzones. AudioHelm's `GetValidKeyzones`
  selects keyzones with `minKey <= note <= maxKey` (verified in native code), and
  `PrepNote` computes pitch ratio relative to `rootKey` (divisor `12.0`):

| Keyzone range (`minKey`–`maxKey`) | `rootKey` | Sample clip in prefab | Prefab mixer group | `.mid` GM percussion note (channel 10) |
|---|---|---|---|---|
| `0`–`60` | 60 | `DrumKit01_BD` (bass drum / kick) | `Kick ` | 36 (Kick / Bass Drum 1) |
| `61`–`61` | 61 | `DrumKit01_SD` (snare) | `Snare` | 38 (Snare) |
| `62`–`62` | 62 | `DrumKit01_HT` (high tom) | `Snare` (label as in prefab) | 50 (High Tom) |
| `63`–`63` | 63 | `DrumKit01_MT` (mid tom) | `Toms` | 47 (Low-Mid Tom) |
| `64`–`64` | 64 | `DrumKit01_LT` (low tom) | `Toms` | 45 (Low Tom) |
| `65`–`65` | 65 | `DrumKit01_CP` (clap) | `Miscellaneous` | 39 (Hand Clap) |
| `66`–`66` | 66 | `DrumKit01_RS` (rimshot) | `Miscellaneous` | 37 (Rimshot / Side Stick) |
| `67`–`67` | 67 | `DrumKit01_CB` (cowbell) | `Miscellaneous` | 56 (Cowbell) |
| `68`–`68` | 68 | `DrumKit01_CH` (closed hi-hat) | `Cymbals` | 42 (Closed Hi-Hat) |
| `69`–`69` | 69 | `DrumKit01_OH` (open hi-hat) | `Cymbals` | 46 (Open Hi-Hat) |
| `70`–`70` | 70 | `DrumKit01_RC` (ride cymbal) | `Cymbals` | 51 (Ride) |
| `71`–`126` | 71 | `DrumKit01_CC` (crash cymbal) | `Cymbals` | 49 (Crash) |

Note: `midi_note` values in saved tracks are passed to AudioHelm from `Note`
(`_midiNote` at `+0x10` — `addNoteToCurrentSequencer` passes `Note._midiNote`
straight into AudioHelm's `AddNote`). On real investigated Drum Kit layers, the
stored pitches are `0`, `57`, `58`, `59` (which all fall inside the `0–60` keyzone
range in the static prefab table); AJ's runtime staff/keyzone setup for
percussion tracks may remap playback further. The tool therefore reports the
static keyzone table verbatim and **never changes stored pitches** in bundles or
re-imports. Only `.mid` translates keyzones to standard GM percussion notes.

#### Unlock model (account userVars, potions, and free-instrument list)

- `PotionChart` has 9 rows with `DefName` `MusicSequencer/Unlock/<Name>` (Bass,
  ChipSynth, DrumKit1, GrandPiano, Bells, GrittyBrass, SunnySynth, Harp, SoftBrass).
  Each row has `PurchaseOnce = 1`, `StoreCost = 1`, `StoreCurrencyType = 0`, and
  sets `UserVarRef = 70542`, `UserVarBit` = `0`–`8` (mapping shown in the table
  above). `Simple Piano` has no unlock potion and is the default unlocked patch.
- `UserVarsChart` row `70542` is
  `Minigame/MusicSequencer/UnlockedPatches/Set1` with `Type` = `2` (bitfield).
  `MusicSequencer.GetPatchUnlockedStatus` calls `Me.GetUserVarBit` with these
  bits — so unlock state is **server-synced per AJ account**, not tied to the
  machine's hardware or local plist.
- `ListChart` row `72487` (`Mastertracks/FreeInstruments`) holds
  `Refs` = `Potion&75412&75414&75413&75411&75404&75399&70562&70561&70560`
  (all 9 unlock potions), and `MusicSequencer` `UnlockFreePatches` iterates a
  list of potion defs and calls `Me.SetUserVar(userVarRef, bit, 1)` for each.
- **Consequence for Mac → Windows transfer:** log into the same AJ account on
  Windows and instrument unlocks follow the account automatically. Tracks
  imported onto a *different* account will retain their exact notes and
  `patch_def_id` values, but locked instruments depend on what that account has
  unlocked (unverified in a live Windows client).

#### Auto-title words (`name_def_ids`)

`ListChart` rows `71228`, `71229`, and `71295`
(`Music_Sequence_Name_Barrel1/2/3`) each hold `Refs` starting with
`Localization&<defId>...` (30, 51, and 37 IDs respectively — **118 unique
localization DefIDs** total, all present in `LocalizationChart`). Resolving each
slash-separated `name_def_ids` element through `LocalizationChart` gives the
three displayed words (e.g. `72537/72568/72618` → `Cool` + `Cool` + `Composition`
= `"Cool Cool Composition"`). All 118 word IDs and words are embedded in
`aj_art_exim.py` and written to `instruments.json`.

#### How local chart caches were read (generalizable to other installs)

AJ's cached chart databases live in `<Application.persistentDataPath>/ChartCache/`
as ordinary SQLite 3 files (`charts_localized_en.*.db`, `charts_shared.*.db`,
`charts_bundles_osx.*.db`, etc.; open read-only with `immutable=1`). Each chart
table has `(data TEXT, id INTEGER, defId TEXT)`:

- `DBSettings` row `defId = "encrypted"` has `data = 'true'`.
- Both `data` and `defId` cells are `base64` strings of **repeating-key XOR** over
  UTF-8 bytes (implemented in `ChartDataObject<T>.XorDecrypt` /
  `XorEncryptOrDecrypt`, verified in IL2CPP disassembly and SQL builder code):
  - `defId` cell plaintext = `bytes(base64_decode(defId)) XOR repeat("key_id")`
    (ASCII key string `key_id`), yielding the numeric `DefID` string (e.g.
    `"75409"`).
  - `data` cell plaintext = `bytes(base64_decode(data)) XOR repeat("key_" + defId_plaintext)`
    — i.e. per-row key `"key_"` concatenated with that row's decrypted `defId`
    string (for a 5-digit ID like `"72847"`, key is `"key_72847"`, 9 bytes).
  - Decrypted `data` is a single CSV record matching the table's header row
    (row `id=1` has `data` starting with `DefID,...`, e.g. `LocalizationChart`
    header `DefID,DefName,String,OverrideStandalone_`). Fields may be quoted with
    standard CSV quoting.
- Unity `UnityFS` bundles in `BundleCache/` use LZ4-compressed blocks; `UnityPy`
  reads prefab GameObjects, MonoBehaviours (via embedded type trees and
  `MonoScript` class names), and `AudioClip` objects directly.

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
