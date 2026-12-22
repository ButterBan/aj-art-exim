# aj-art-exim
AnimalJam Art file export / import tools

## Research notes

The initial target for this project is the macOS game app named **Play Wild.app**.
The aim is to preserve a user's own artwork when moving between computers.

Local draft storage on macOS was investigated read-only on an Intel Mac
(macOS 15 / Darwin 24, x86_64). All 17 local 2D paintings and 17 local 3D
MasterBlocks drafts on that machine were located and verified without modifying
any game files.

### App layout and persistent data path

- `/Applications/Play Wild.app` is only the **installer/launcher**
  (`CFBundleIdentifier = com.WildWorks.AJPWInstaller`, launcher version `1.1.10`),
  not the game itself.
- The actual Unity game (engine `2021.3.58f1`, game version `124.1.13 (2500)`,
  bundle ID `com.WildWorks.AnimalJam`) ran from:
  `~/Library/Application Support/WildWorks/Play Wild/build/Play Wild.app`
- On the investigated machine the `build/` directory had been deleted during an
  interrupted archive on 2026-09-24. The leftover
  `~/Library/Application Support/WildWorks/Play Wild/Play Wild.zip` (~2.4 MB)
  starts with `PK\x03\x04` (`build/Play Wild.app/...`) but has **no End-of-Central-Directory
  record**, so `unzip` cannot read it. It is an incomplete zip of the app binary,
  **not** an art backup.
- Unity's `Application.persistentDataPath` for the real game is:
  `~/Library/Application Support/com.WildWorks.AnimalJam/`
  (named after the bundle ID, not the "Play Wild" folder name).
- Unity PlayerPrefs for the game live in:
  `~/Library/Preferences/com.WildWorks.AnimalJam.plist` (binary plist, ~485 KB).
- Deleting/replacing the game app under `WildWorks/Play Wild/build/` did **not**
  delete the saved drafts in either location.

### Masterpieces / 2D Art Studio local drafts

Files in `~/Library/Application Support/com.WildWorks.AnimalJam/`:

- Main draft: `ArtStudioPainting__v2_<ID>_<slot>`
- Thumbnail: `ArtStudioPainting__v2_<ID>_Thumb_<slot>` (no file extension)

Verified details on the target machine (`<ID>` = `99054512`, 17 drafts at slots
`0`–`16`, every slot has both main file and thumbnail):

- Each main draft is a **standard, unencrypted ZIP archive** (deflate method 8,
  no archive comment, no per-entry extra fields). `ZipFile.testzip()` passes for
  all 17 files.
- ZIP entries are named `Layer001`, `Layer002`, ... `Layer010` (1–10 layers
  observed per painting).
- Every layer entry is a plain **1880x1536, 8-bit RGBA PNG** (`\x89PNG\r\n\x1a\n`).
  All layers within a painting share the same dimensions.
- Each `_Thumb_<slot>` file is a plain **157x128, 8-bit RGB PNG** with no extension.
- Some slots are byte-size duplicates (e.g. slots 3/4 and 6/7).
- Also present: `115296195_JamCam0`, a plain 400x300 PNG JamCam screenshot.
- Nothing in the ZIP container or PNG layers is encrypted or keyed to the
  computer. The only install/account-specific token observed is the `<ID>` field
  in the filenames (`99054512`).

### MasterBlocks (3D) local drafts

MasterBlocks local saves are **not separate files on disk** — they are stored in
Unity PlayerPrefs in `~/Library/Preferences/com.WildWorks.AnimalJam.plist`.

- Each draft is a `str` value in the binary plist: a base64-encoded byte string.
- Decoding: base64-decode the string, then XOR with a repeating 48-byte mask:

  ```python
  prefix = b"\x27W)\x03" + b"99054512" + b"Masterblocks_"  # 25 bytes
  mask = prefix + b"\x00" * (48 - len(prefix))             # 23 NUL bytes
  plain = bytes(b ^ mask[i % 48] for i, b in enumerate(raw))
  ```

- `plain` contains a complete UTF-8 JSON document followed by a **7-byte binary
  trailer**. Parse with `json.JSONDecoder().raw_decode(...)` rather than
  `json.loads` (the trailer is not JSON; JSON ends 7 bytes before EOF).
- JSON structure:

  ```json
  {"name":"1/22/2025 3:45:32 AM","rotation":{"x":0,"y":0},"positions":[{"x":0,"y":0,"z":0}, ...]}
  ```

  `name` is the local timestamp auto-name shown in the Load dialog;
  `positions` holds block coordinates (154–929 blocks in the 17 drafts found).
- 17 MasterBlocks drafts were decoded and JSON-parsed cleanly this way.
- PlayerPrefs key names are also obfuscated base64 strings (XOR'd before/after
  base64). 34 additional preference keys had a decoded-key prefix beginning
  `ArtS...` and 87 began with `9905...`; their exact key names and value schemas
  are not yet decoded (likely ArtStudio slot metadata / ordering / titles).

### Relationship to legacy `.ajart` / `.ajgart` and server-side art

The third-party [ajart-studio-edit](https://github.com/v31l-sys/ajart-studio-edit)
documents `.ajart` / `.ajgart` from the **legacy Flash Animal Jam**: AES-CBC
encrypted (key and IV derived from the user's 36-char UUID), zlib-compressed AMF
object `{"b": png_bytes, "h": "aja2id"|"ajg1id", "p": uuid}` with a ~711x434 canvas.

That format does **not** match Play Wild Unity's local saves:
- Play Wild local 2D drafts are unencrypted ZIPs of 1880x1536 PNG layers.
- Local MasterBlocks drafts are obfuscated-JSON entries in PlayerPrefs, not `.ajart`.

Server-side items (published Masterpieces in dens, MasterBlocks already converted
to den items via `DenItemXtHandler:RequestMasterBlockBuy`, JamCam photos uploaded
to Animal Jam's servers) live on WildWorks' servers and are not part of these
local drafts.

### Working hypothesis on portability

Local drafts do not appear cryptographically bound to this Mac. Likely transfer
requirements (still to be tested end-to-end on a second Mac/install):

1. **2D paintings:** copy `ArtStudioPainting__v2_<ID>_<slot>` and matching
   `_Thumb_<slot>` files into `~/Library/Application Support/com.WildWorks.AnimalJam/`
   on the destination, renaming `<ID>` and choosing free `<slot>` numbers if the
   target install uses a different `<ID>` or non-empty slots. Confirm whether the
   game lists drafts by scanning filenames or via PlayerPrefs metadata.
2. **MasterBlocks drafts:** merge the decoded base64 plist entries (and decode /
   re-encode their obfuscated preference keys, plus any PlayerPrefs index of save
   names) into `~/Library/Preferences/com.WildWorks.AnimalJam.plist` on the target.
   Preserve each value's 7-byte trailer verbatim. Write while the game is **closed**
   and flush `cfprefsd` (e.g. via `defaults` / `defaults import`, or restarting
   `cfprefsd`) so cached preferences do not overwrite the import.
3. Always take a full backup of both `com.WildWorks.AnimalJam/` (draft files) and
   `com.WildWorks.AnimalJam.plist` before testing imports.

### Still unverified / next steps

- What `<ID>` (`99054512`) actually is (player account ID vs install/machine
  identifier) and whether cross-account import requires renaming or editing it.
- Exact obfuscation and schema of PlayerPrefs key names and the `ArtS...` entries,
  to find how local 2D save slots/titles are enumerated and how MasterBlocks keys
  are constructed on a fresh install.
- Exact format of the 7-byte MasterBlocks trailer (preserve byte-for-byte for now).
- End-to-end import test on a clean machine/reinstall with the game reinstalled
  via `Play Wild.app`.
- Published server-side Masterpieces (if desired beyond local drafts) require a
  different approach (in-game save to local or server API).

### General safety notes

These pages describe Animal Jam features generally:
- [Official Masterpieces help](https://help.animaljam.com/hc/en-us/articles/360012109773-What-are-Masterpieces)
- [Official Masterblocks help](https://help.animaljam.com/hc/en-us/articles/360049615053-What-are-Masterblocks)
- [Official game-issue help](https://help.animaljam.com/hc/en-us/articles/115013736628-What-if-I-have-a-Game-Issue)

Do not modify `BundleCache` or `ChartCache`. Never run imports while the game is
running. Do not commit personal artwork or raw preference plists to a public repo.
