# aj-art-exim
AnimalJam Art file export / import tools

Transfer local Art Studio (2D Masterpiece) drafts and MasterBlocks (3D) drafts
between computers. The initial target is moving local drafts from **macOS**
Play Wild to **Windows** Play Wild (`win64`).

## Quick start: Mac to Windows

### What is included

- `aj_art_exim.py` — Python 3 CLI using **only the standard library** (no pip
  packages needed). Runs on macOS and Windows.
- `windows-import.ps1` — self-contained PowerShell 5.1+ importer with inline C#
  crypto for Windows machines that **do not have Python installed**.

An export bundle is a directory or `.zip` containing clean, unencrypted canonical
data (`manifest.json`, painting ZIPs and thumbnails in `paintings/`, decoded
MasterBlocks JSON files in `masterblocks/`). It contains **no** obfuscated
PlayerPrefs values: import re-encrypts everything on the destination machine
using that machine's own `ObscuredPrefs` key and rewrites IDs/slots/checksums.

### Step-by-step

1. **On the Mac (game closed, though export is strictly read-only):**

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
   decrypted and verified with `xxHash32` before export.

### Human-readable archival export (`human-export`)

For long-term preservation **independent of Animal Jam**, export everything in
open standard formats (`.png` images and `.json` data files) with a local web
gallery:

```sh
python3 aj_art_exim.py human-export --out ~/Documents/aj-art-exim-human-backup
```

This reads the Mac's local saves directly (same `--data-dir`, `--plist`,
`--source-id` options as `export`, or pass `--bundle existing-export.zip` to
convert an already-exported bundle). Uses only Python's standard library; pure
Python PNG decoding takes ~90 seconds for 17 multi-layer paintings.

Output layout:
- `index.html` — open in any browser for an offline gallery of all paintings
  and 3D MasterBlocks previews (no network or AJ installation needed).
- `index.json` — catalog of every file, original IDs/slots, MD5s, and format notes.
- `paintings/slot-00.png` … `paintings/slot-16.png` — **flattened full-resolution
  PNGs** (1880x1536) with layers properly composited.
- `paintings/thumbnails/thumb-XX.png` — the game's own thumbnails with `.png`
  extensions.
- `paintings/layers/slot-XX/Layer001.png` … — **original lossless layer PNGs**
  (byte-identical to the layer PNGs inside AJ's save ZIPs), for editing or
  re-importing into image editors as separate layers. Listed top-to-bottom
  (`Layer001.png` is the topmost layer).
- `masterblocks/000_<name>.json` — **pretty-printed standard JSON** containing
  the full draft data (`name`, `rotation`, `positions` array of grid `x,y,z`
  coordinates, parallel `colors` array of `{r,g,b,a}` 0–255 RGBA values, `flags`).
  Everything needed to recreate the 3D model in any voxel/3D tool.
- `masterblocks/000_<name>.png` — rendered isometric 3D **preview PNG** of each
  MasterBlocks model so the builds can be viewed as images too. (Preview is a
  helper render; the `.json` is the exact authoritative block data.)

A machine-compatible `export` bundle remains the way to import drafts back into
Play Wild itself (`human-export` output is for viewing/recreation, not for
feeding to `import`).

2. **Copy both `ajpw-art-export.zip` and `windows-import.ps1`** (or
   `aj_art_exim.py` if using Python) to the Windows machine.

3. **On the Windows machine, prepare Play Wild once:**
   - Install and launch Play Wild on Windows, log into the desired account, and
     reach the main screen once. This creates
     `%USERPROFILE%\AppData\LocalLow\WildWorks\Animal Jam` and initializes
     PlayerPrefs in `HKCU\Software\WildWorks\Animal Jam`, including the
     `ObscuredPrefs` crypto key.
   - **Quit the game completely** before importing.

4. **Import into Windows.** Close PowerShell restrictions with
   `-ExecutionPolicy Bypass` on the command only (nothing is permanently changed):

   No-Python method (built into Windows):
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\windows-import.ps1 -Bundle .\ajpw-art-export.zip
   ```

   Or Python method (if Python 3 is installed):
   ```powershell
   python .\aj_art_exim.py import .\ajpw-art-export.zip
   ```

   Add `-DryRun` (PowerShell) / `--dry-run` (Python) to preview the plan without
   writing anything. Do a real (non-dry-run) run after checking the plan.

5. **Verify in-game:** launch Play Wild on Windows, open Art Studio's Load
   screen and MasterBlocks' Load dialog. Imported 2D paintings appear in their
   slots (kept in source slot numbers when free) and all 20 listed MasterBlocks
   drafts appear in the Load list.

### Import behavior and options

- **Target account ID:** `--target-id` (PowerShell `-TargetId`) defaults to the
  bundle's `source_id`. On the investigated Mac `source_id` was `99054512`, a
  numeric account/profile identifier (four different numeric IDs were present
  in prefs from different accounts), **not** a hardware UUID. If you log into
  the same account on Windows, the ID normally matches; otherwise pass
  `--target-id` and the importer rewrites filenames and preference keys and
  recomputes everything for the target ID.
- **Painting slots:** by default source slot numbers are kept where free, and
  otherwise filled into the lowest free slot within `0..16`. If target slots
  `0..16` are full, import aborts safely instead of writing to slots the game
  grid may not display. Use `--overwrite-paintings` (PowerShell
  `-OverwritePaintings`) to write into the original slot numbers, overwriting
  existing target paintings there (original files and registry values are backed
  up first).
- **MasterBlocks saves:** `MasterblockSaveList` is the comma-separated list of
  save names shown in the Load menu. Import merges imported names into the
  target's existing `MasterblockSaveList`. Name collisions default to renaming
  (appending ` (Mac)`, updating the JSON `name` field and key to match). Options:
  `--on-collision rename|overwrite|skip` (PowerShell `-OnCollision`).
- **Unlisted MasterBlocks drafts:** the investigated plist contained **26**
  `Masterblocks_*` draft entries in PlayerPrefs, of which **20** were listed in
  `MasterblockSaveList` (the 20 visible in-game). All 26 are exported, but import
  only imports the 20 listed ones by default. Pass `--all-drafts` (PowerShell
  `-AllDrafts`) to also import the 6 unlisted ones.
- **Backups & undo:** imports write an `undo-manifest.json` plus backups of any
  overwritten files into `aj-import-backup-<timestamp>` next to the game data
  folder. Only imported files and their specific PlayerPrefs/registry entries
  are written — no other preferences are touched.
- **Game closed on Windows:** always import with the game fully closed. Unlike
  macOS `cfprefsd` plist caching, Windows registry writes via `winreg` /
  `Registry.SetValue` are written straight to `HKCU` and read by Unity at next
  launch.

### Status of verification

- Verified on real macOS data:
  - 17/17 painting ZIPs and 17/17 thumbnail PNGs exported, CRC/MD5 verified.
  - 34/34 painting and thumbnail `_CheckSum` prefs equal `MD5(file bytes)`.
  - Key-name codec re-encodes **137/137** obfuscated plist keys byte-identically.
  - Value codec re-encodes **61/61** art preference values byte-identically
    (34 MD5 checksums, 26 MasterBlocks JSON values, and `MasterblockSaveList`).
  - All 26 MasterBlocks JSON documents parse and pass `xxHash32` verification.
  - `flatten` output checked visually against the game's own thumbnails
    (layer order and alpha compositing match exactly).
  - Imports tested end-to-end against simulated Windows targets (different
    target `cryptoKey`, different `--target-id`, occupied slots, name
    collisions, overwrites with backups, dry runs).
- **Not yet tested:** running the import on a live Windows Play Wild client and
  opening the imported saves inside the Windows game. Follow the steps above and
  verify in the Load menus before relying on the transfer as your only copy.

## How to back up manually (without tools)

With the game closed, copy these two items somewhere safe:
- `~/Library/Application Support/com.WildWorks.AnimalJam/` (only the
  `ArtStudioPainting__v2_*` files are art drafts; there are also caches)
- `~/Library/Preferences/com.WildWorks.AnimalJam.plist` (holds Art Studio MD5
  checksums and MasterBlocks drafts)

Do not rely on `~/Library/Application Support/WildWorks/Play Wild/Play Wild.zip`
left over on the investigated machine — it is a truncated zip of the game app
`build/` folder (only ~2.4 MB, no End-of-Central-Directory record), **not** art.

Note: the launcher's `launcher.ini` contains `PurgeContent=1`, which can wipe the
`build/` game binaries on launcher updates. Your local drafts live outside
`build/` and survived `build/` being deleted, but keep backups anyway.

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
  - **Windows:** registry `HKCU\Software\WildWorks\Animal Jam`, string values as
    `REG_SZ` (value names and values are base64 ASCII strings for obfuscated prefs).

### 2D Art Studio local paintings

- Painting file: `ArtStudioPainting__v2_<ID>_<slot>` (17 files, slots `0`–`16`).
- Thumbnail: `ArtStudioPainting__v2_<ID>_Thumb_<slot>` — plain 157x128 RGB PNG
  with no file extension.
- Painting container: unencrypted standard ZIP (deflate), entries
  `Layer001`..`LayerNNN` (1–10 observed), each a **1880x1536 8-bit RGBA PNG**.
  No zip comments or extra fields.
- **Layer order is top-to-bottom in the ZIP:** `Layer001` is the topmost layer and
  the highest-numbered `LayerNNN` is the bottom background (often a fully opaque
  solid fill). Stack from the last entry up to `Layer001` when compositing.
- PlayerPrefs checksums: each painting and each thumbnail has an obfuscated
  PlayerPrefs string entry under plaintext key `<filename>_CheckSum`
  (34 total: 17 main + 17 thumb). Plaintext value is the **32-char lowercase MD5
  hex string of the file's bytes**. `PaintingSaveThumbnail.LoadFile` compares
  `SharedUtils.CalculateCheckSum` against the stored checksum, so imported files
  must have matching `_CheckSum` prefs for their target filenames.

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
  that controls which drafts are listed/loaded in the save UI.

### ObscuredPrefs obfuscation (Anti-Cheat Toolkit)

Identified from IL2CPP code (`CodeStage.AntiCheat.Storage.ObscuredPrefs`). On this
machine device-locking was disabled (`lockToDevice` trailer byte `0x00`) and the
shared `CryptoKey` was stored unencrypted in PlayerPrefs under key
`9978e9f39c218d674463dab9dc728bd6` (value is a base64 string encoding 8 bytes).
Let `ck_chars = Encoding.UTF8.GetChars(base64decode(cryptoKey_b64))` (7 `char`s on
this machine; can differ per key depending on UTF-8 sequences in the 8 random bytes).

- **Key names (`pk`):**
  1. Take UTF-16 code units of plaintext key name; XOR char `i` with
     `ck_chars[i % len(ck_chars)]` (`ObscuredString.InternalEncryptDecrypt`).
  2. Convert resulting chars to a string, UTF-8 encode, then base64 encode.
- **Values (`pv`):**
  1. Build a `char[]` key buffer `arr` of length `len(kn) + len(ck_chars)` where
     `kn` is the **plaintext key name** (`GetCryptoKey(kn)`), populated via
     `Buffer.BlockCopy` with byte-count parameters (ACTk quirk):
     - `Buffer.BlockCopy(ckChars, 0, arr, 0, ckChars.Length)` (byte offset 0, byte count `len(ck_chars)`)
     - `Buffer.BlockCopy(knChars, 0, arr, ckChars.Length + 1, kn.Length)` (byte offset `len(ck_chars)+1`, byte count `len(kn)`)
     Then take the low byte of each `char` of `arr` (`arr[i] & 0xFF`) as the XOR key.
  2. XOR plaintext UTF-8 bytes cyclically with that low-byte array
     (`EncryptDecryptBytes`).
  3. Append **7 unencrypted trailer bytes**: `[0x0F, 0x03, 0x00]` (string type tag
     `0x0F`, format marker `0x03`, device-lock byte `0x00`) followed by 4-byte
     little-endian **xxHash32** of the plaintext bytes.
  4. Base64 encode the whole buffer.
  5. Each registry/plist entry is a single `REG_SZ`/string value under `pk`.

The bundled Python and PowerShell codecs implement this exact pipeline (the C#
code in PowerShell uses `char[]` and `Buffer.BlockCopy` directly) and round-trip
all existing entries byte-for-byte.

### Music Sequencer note

Preferences also contain `<ID>MusicSequencerSaveList` and `<ID>MusicSequencer_<timestamp>`
drafts (obfuscated similarly, with compressed/base64 payloads). They are outside
the current scope of `aj-art-exim` (art only), but share `cryptoKey` — which is
why we **never** overwrite the target's `cryptoKey` on import; we re-encrypt
imported entries with the target's existing `cryptoKey` so existing preferences
on the destination machine keep working.

### Legacy `.ajart` / `.ajgart` (not used here)

[ajart-studio-edit](https://github.com/v31l-sys/ajart-studio-edit) documents the
legacy Flash Animal Jam format (AES-CBC with a 36-char UUID key/IV, zlib + AMF,
711x434 PNG). Play Wild's Unity local drafts use none of that — 2D drafts are
unencrypted ZIPs of PNG layers and 3D drafts are JSON in obfuscated PlayerPrefs.

### Official feature references

- [Masterpieces](https://help.animaljam.com/hc/en-us/articles/360012109773-What-are-Masterpieces)
- [Masterblocks](https://help.animaljam.com/hc/en-us/articles/360049615053-What-are-Masterblocks)
- [Game issue / uninstall warning](https://help.animaljam.com/hc/en-us/articles/115013736628-What-if-I-have-a-Game-Issue)
