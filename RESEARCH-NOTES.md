# aj-art-exim — Research Notes, Reversing Map, and Unfinished Leads

This document collects the deeper technical findings behind `aj-art-exim` so that
future contributors can extend instrument/audio support, port importers, or handle
newer Play Wild builds **without repeating our dead ends**.

Conventions used below:

- **Verified** means we checked the format or value directly against real local
  game files and/or x86_64 IL2CPP disassembly and round-tripped it in code.
- **Lead / Unresolved** means we located relevant code or assets but did not finish
  tracing or testing the full behavior. Treat unverified items as starting points,
  not guarantees.
- Addresses and file offsets in hexadecimal refer to **macOS x86_64 IL2CPP binary
  `GameAssembly.dylib` from public desktop build `osx_128.1.11_2590`** (published
  2026-12-16, Unity `2021.3.58f1`, IL2CPP metadata version `31`) unless stated
  otherwise. In that Mach-O slice's `__TEXT` and `__DATA` segments, `vmaddr` equals
  slice-relative file offset (`__TEXT` `vmaddr=0, fileoff=0, filesize=0x4258000`;
  `__DATA` `vmaddr=0x4258000, fileoff=0x4258000, filesize=0x60f000,
  vmsize=0x841000` — the tail is zero-fill BSS, so never read beyond `filesize`).
- Method-definition index `k` below is the **global method index** (`0 .. 166607`,
  position in the metadata `methods` array). `RID` is the method token's low 24 bits
  (`token & 0xFFFFFF`, 1-based per assembly). In the `methods` array on this build
  `k == RID - 1` for `Assembly-CSharp.dll`, but **do not assume that on other builds
  or other assemblies** — always read `token` and compute `RID`.

Related docs and code:

- `README.md` — user guide, bundle/human-export formats, `ObscuredPrefs` codec, and
  the verified instrument table.
- `tools/chart_cache_reader.py` — stdlib-only read-only `ChartCache` decoder CLI.
- `aj_art_exim.py` — `INSTRUMENT_CATALOG`, `TRACK_NAME_WORDS`, `DRUM_CLIP_GM`, track
  codec, human exports, and import planner.

---

## 1. Getting the IL2CPP binaries when local `build/` is missing

The launcher at `/Applications/Play Wild.app` is only an installer/updater
(`CFBundleIdentifier = com.WildWorks.AJPWInstaller`, launcher version `1.1.10`).
Its `Contents/Resources/config.plist` points to:

```
latestVersionEndpoint = http://ajpw-download.animaljam.com/desktop/osx/launcher.ini
```

`launcher.ini` is plain `KEY=VALUE` text:

```
ApplicationVersion=osx_128.1.11_2590
LauncherVersion=1.1.10
ApplicationDownloadUrl=http://ajpw-download.animaljam.com/desktop/osx/<sha256>.zip
ApplicationExecutablePrefix=build/
PurgeContent=1
```

Key facts (verified):

- The client zip is **~181–189 MB**, a normal ZIP archive (~227 entries in the
  checked build). Download it to a temporary directory with `curl` and read files
  directly with Python `zipfile` — you do **not** need to run or install anything:
  - `build/Play Wild.app/Contents/Frameworks/GameAssembly.dylib` (~154 MB)
  - `build/Play Wild.app/Contents/Resources/Data/il2cpp_data/Metadata/global-metadata.dat` (~23.6 MB)
  - Also present in the zip: `Data/resources.assets` (~2.1 MB), `Data/globalgamemanagers.assets`
    (~1.8 MB), `Data/sharedassets0.assets` … `sharedassets4.assets` and matching
    `.resS`/`.resource` files. **We never inspected these Unity built-in data files
    with UnityPy** — see Section 7 for why they are a top lead for synth patches.
- `PurgeContent=1` in `launcher.ini` instructs the launcher to purge/replace
  `build/` content on updates. On the investigated Mac the real game `build/` under
  `~/Library/Application Support/WildWorks/Play Wild/build/` was absent, while local
  art and tracks survived because they live in `Application.persistentDataPath`
  (`~/Library/Application Support/com.WildWorks.AnimalJam/`) and PlayerPrefs
  (`~/Library/Preferences/com.WildWorks.AnimalJam.plist`), **outside `build/`**.
- `GameAssembly.dylib` is a **FAT Mach-O** (magic `0xCAFEBABE` big-endian). Parse
  the fat arch entries (`>IIIII` starting at byte 8) to find the x86_64 slice
  (`cputype == 0x01000007`) and slice offset; all slice-relative offsets below
  assume you first slice `raw[slice_off:slice_off+slice_size]` (or slice to end).

---

## 2. Local caches and why bundle timestamps look mixed

macOS `Application.persistentDataPath` = `~/Library/Application Support/com.WildWorks.AnimalJam/`.
On Windows Play Wild (`win64`) the analogous folder is
`%USERPROFILE%\AppData\LocalLow\WildWorks\Animal Jam` (registry PlayerPrefs live
under `HKCU\Software\WildWorks\Animal Jam`). Verify exact Windows cache folder
names on a real Windows install before hardcoding.

- `BundleCache/`: ~4,545 UnityFS bundles (~445 MB) named
  `<bundleLogicalName>.<Timestamp>.unity3d`, e.g.
  `osx_audio_sequencers_seq_harp.1763663677.unity3d`.
  - `ManifestChart` (in `charts_bundles_osx.*.db`) maps
    `DefID = <bundleLogicalName>` (e.g. `osx_audio_sequencers_seq_harp`) →
    `Timestamp` (`1763663677`) and `Size` (`"0"` string in this snapshot).
  - **Timestamps are per-bundle content versions**, not game build versions.
    On the investigated machine `seq_*` bundles had timestamp `1763663677`
    (Nov 2025 content) inside a 2026 manifest while other bundles had 2026
    timestamps. So a filename timestamp from 2025 in a current cache is normal.
  - Bundle logical names are `osx_` + asset path lowercased with `/` → `_`
    (verified for all 10 `Audio/Sequencers/Seq_*` paths). `ManifestChart` uses that
    lowercase name as `DefID`, whereas the in-prefab asset/GameObject name is
    `Seq_Harp` (case preserved) and `BundleIDChart.Path` is
    `Audio/Sequencers/Seq_Harp`.
- `ChartCache/`: ~86 `.db` files named `<group>.<40-hex-sha1-like-hash>.db` (plus
  `charts_chat_en`). **Old snapshots accumulate**: on the investigated machine
  there were **23** `charts_localized_en` snapshots dating from Jan 2025 to Aug 2026.
  - Always select the **newest DB by `os.path.getmtime`**, never by sorting hex
    filenames lexicographically. Row counts grew from `36,393` (oldest) to
    `40,018` (newest) in `LocalizationChart`.
  - `charts_shared` group: `123` non-`sqlite_sequence` tables in the
    newest snapshot used for these notes.

---

## 3. `ChartCache` SQLite format (verified) and `tools/chart_cache_reader.py`

### Schema and read-only access

Every chart table has schema:

```sql
CREATE TABLE <Name> (
  data text NOT NULL,
  id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
  defId varchar(300) DEFAULT NULL
)
```

Also in each file: `sqlite_sequence` and `DBSettings` (same schema). In encrypted
DBs, `DBSettings` row `defId = 'encrypted'` has **plaintext** `data = 'true'` (and
`DBSettings` is queried by literal plaintext SQL string
`select data from DBSettings where defId = "encrypted"` in
`DBEntry.get_IsDBFileEncrypted`, VA `0x3561320`).

Open databases read-only with immutable URI so SQLite never creates `-wal`,
`-shm`, or rollback journal files inside the game directory:

```python
import pathlib, sqlite3
uri = pathlib.Path(db_path).resolve().as_uri() + "?mode=ro&immutable=1"
con = sqlite3.connect(uri, uri=True)
```

### Cell cipher (verified on all tested rows)

Implemented by `ChartDataObject<T>` methods (`XorEncryptOrDecrypt` metadata method
index `k=1057`, `XorDecrypt` `k=1058`, `XorEncrypt` `k=1059`). Native code at the
SQL query builder (function starting VA `0x7a9c00`, string sites `0x7a9ccd` and
`0x7a9f4c`) showed:

- SQL is built as `SELECT * FROM <Table> WHERE defId IN (...)`; `defId` filter values
  are encoded with key string `'key_id'` when `DBEntry.get_IsDBFileEncrypted` is true.
- Each row is read back and decrypted through an indirect generic call with
  signature shaped like `XorDecrypt(bool isEncrypted, string cellText, string key)`:
  - `defId` cell: `isEncrypted`, `cellText = row.defId`, `key = "key_id"`.
  - `data` cell: `isEncrypted`, `cellText = row.data`, then key built by
    `String.Concat("key_", decryptedDefId)` — i.e. `"key_"` + the **decrypted**
    numeric `defId` string (e.g. `"key_72847"`).

Pure-Python decryption (stdlib only):

```python
import base64

def xor_bytes(b, k):
    return bytes(x ^ k[i % len(k)] for i, x in enumerate(b))

def decode_row(data_b64, defid_b64):
    dpi = xor_bytes(base64.b64decode(defid_b64), b"key_id").decode("utf-8")
    pt  = xor_bytes(base64.b64decode(data_b64), ("key_" + dpi).encode("utf-8"))
    return dpi, pt.decode("utf-8")
```

Plaintext structure:

- Row `id = 1` (decrypted `defId` = `"-100"` on `LocalizationChart`/`ManifestChart`)
  is the **CSV header row**, e.g.:
  - `LocalizationChart`: `DefID,DefName,String,OverrideStandalone_`
  - `ManifestChart`: `DefID,Timestamp,Size`
  - `BundleIDChart`: `DefID,DefName,Path`
  - `ListChart`: `DefID,DefName,Description,LocalizedName,LocalizedNameRef,Refs,Strings`
  - `PotionChart`: `DefID,DefName,ResourceType,ImageRef,SecondImageRef,StoreCost,StoreCurrencyType,DateAdd,DateRemove,Duration,CantLinkInChat,Radius,LocalizedName,LocalizedDescription,StatusEffectRef,ItemRef,PurchaseOnce,Json,PrizeChestRef,BundleIdRef,UserVarRef,UserVarBit`
  - `UserVarsChart`: `DefID,DefName,ClientReadOnly,Type,AchievementTagsRefArray,Privacy,LocalizationRef,ImageRef`
- Subsequent rows are one CSV record per row (standard quotes `""` escaping; some
  localized strings may contain commas/newlines — always parse with
  `csv.reader(io.StringIO(txt, newline=""))`, never naive `.split(",")`).
  Note: the first CSV field `DefID` matches the decrypted `defId` cell on normal
  rows; check `header` column names rather than assuming column positions for
  other tables.
- A few rows had non-UTF8/garbled tail bytes in one snapshot when decoded with
  `errors='strict'` (e.g. very first localized row `id` after header on one file);
  `tools/chart_cache_reader.py` uses UTF-8 decode strictly for the XOR result in
  `decode_row` and skips with a warning unless `--strict` is passed. Most tables
  (`BundleIDChart`, `PotionChart`, `ListChart`, etc.) decode 100% cleanly.

### Tool usage

```sh
python3 tools/chart_cache_reader.py --list-tables
python3 tools/chart_cache_reader.py --table LocalizationChart --filter PatchNames
python3 tools/chart_cache_reader.py --table BundleIDChart --filter MusicSequencer --format csv
python3 tools/chart_cache_reader.py --table PotionChart --filter MusicSequencer
# Merge older cached snapshots too (newest value wins per DefID):
python3 tools/chart_cache_reader.py --table LocalizationChart --all-snapshots --filter Harp
# Read one specific snapshot file:
python3 tools/chart_cache_reader.py --db ~/Library/Application\ Support/com.WildWorks.AnimalJam/ChartCache/<file>.db --table BundleIDChart
```

Default `--chart-dir` auto-detects the standard macOS `ChartCache` path or standard
Windows `AppData/LocalLow/WildWorks/Animal Jam/ChartCache` path. It handles both
`encrypted='true'` and unencrypted (`data` read directly) tables.

### Cross-chart reference conventions (`*Ref`, `*RefArray`, `LocalizedName`, `BundleID`)

Verified from decrypted rows across tables — useful for navigating any chart without
guessing which column holds an ID:

- Columns ending in **`Ref`** usually hold a **numeric `DefID`** referencing another
  chart (or `LocalizationChart` when named `LocalizedName` / `Localized*Ref` /
  `LocalizedInfoID`). Verified cross-table matches on real rows:
  - `MiniGameChart` `70469` `LevelRef` = `'70468'` → `LevelChart` `DefID` `'70468'`
    (`MiniGames/MusicSequencer`).
  - `MiniGameChart` `ImageRef` = `'70559'` and `PotionChart` `ImageRef` = `'70559'` →
    `ImageChart` `DefID` `'70559'` (`Images/Minigames/MusicSequencer`).
  - `PotionChart` `UserVarRef` = `'70542'` → `UserVarsChart` `DefID` `'70542'`.
  - `LevelChart` `LocalizedName` = `'70566'` and `PotionChart` `LocalizedName` = loc ID
    → `LocalizationChart` `DefID` (`'70566'` → `"MasterTracks"`).
- Columns ending in **`RefArray`** (or list-like fields such as `ListChart` `Refs`)
  use **`&` separators** (sometimes after a leading type tag in `ListChart.Refs`).
- **Sentinel for "no reference"** is commonly `'-1'` (string `"-1"`) in `Ref` columns,
  and `''` (empty string) or `'-1'` in string fields (`DateRemove` was `''` for active
  potions; list columns had `'-1'`). Check both when filtering.
- Columns named **`BundleID`** or `Path` may hold **logical bundle/path strings**
  instead of numeric DefIDs: `LevelChart` `BundleID` = `'MiniGames/MusicSequencer/World'`
  (mixed case, slashes), whereas `ManifestChart` `DefID` is the **lowercased**
  underscore bundle name (`osx_levels_minigames_musicsequencer_world`). Convert via
  lowercase + `/` → `_` and verify against `ManifestChart` `DefID`.
- Inherited base-class fields: `TypeDefinition.fieldStart` / `field_count` lists only
  fields declared directly on that typedef (`BundleIDDef` declares just `path`).
  Instance field offsets in memory come from `fieldOffsets[typeDefIndex]` and include
  inherited base fields (`BundleIDDef` instance fields observed in `DownloadPatchPrefab`
  at `+0x38` and `+0x50` are inherited from its base `Def` classes).

### All `charts_shared` table names

Newest snapshot on the investigated machine had **123** non-`sqlite_sequence` tables:

`ABTestChart`, `AchievementCategoryChart`, `AchievementGroupChart`, `AchievementTagsChart`, `AchievementsChart`, `AdCountryEntryChart`, `AdNetworkChart`, `AnalyticsChart`, `AudioMusicChart`, `AvatarAccessoryChart`, `AvatarAccessorySetChart`, `AvatarAccessorySortChart`, `AvatarActionChart`, `AvatarActorChart`, `AvatarChart`, `AvatarEmoteChart`, `AvatarEyeChart`, `AvatarPatternChart`, `BadgeChart`, `BuddyCardItemsChart`, `BuildChart`, `BundleIDChart`, `BundlePackChart`, `CalendarChart`, `CollectionsChart`, `ColorChart`, `ConditionalEventChart`, `ContestsChart`, `CurrencyChart`, `CurrencyExchangeChart`, `CutsceneChart`, `DBSettings`, `DailyGiftChart`, `DailyInteractableChart`, `DebugChart`, `DenAccessoryChart`, `DenAccessorySortChart`, `DenAudioChart`, `DenChart`, `EBookChart`, `EpicDenChart`, `ErrorChart`, `ExchangeShopChart`, `ExchangeShopEntryChart`, `ExpeditionChart`, `FactsChart`, `FeedbackChart`, `FeedbackPollChart`, `GlobalChart`, `GlobalVarChart`, `HabitatChart`, `HighlightChart`, `HotSpotGroupChart`, `HotSpotLocationChart`, `IAPBoxChart`, `IAPChart`, `ImageChart`, `ItemMetadataChart`, `JamaaJournalChart`, `JourneyBookItemChart`, `JourneyBookRegionChart`, `KrisTestChart`, `LevelChart`, `LevelOverrideChart`, `ListChart`, `LoadingChart`, `LoreBookChart`, `MadLibsStoryChart`, `MadLibsWordOptionChart`, `MazeChart`, `MazeCollectionChart`, `MemberBenefitChart`, `MemberGiftChart`, `MiniGameBalanceChart`, `MiniGameChart`, `MissionTaskChart`, `MissionsChart`, `MovieChart`, `NPCChart`, `NPCDialogueChart`, `NPCTraderChart`, `NameBadgeChart`, `NotificationChart`, `PackCrestIconChart`, `PackCrestPatternChart`, `PackCrestShapeChart`, `PackPointsChart`, `PackStatusChart`, `PartyChart`, `PartyScheduleChart`, `PetAccessoryChart`, `PetChart`, `PetFoodChart`, `PetTraitChart`, `PetTraitsChart`, `PotionChart`, `PrizeChart`, `PrizeChestChart`, `PrizeOverrideChart`, `QuickSaleChart`, `RewardChart`, `RoomEventChart`, `RoomObjectChart`, `StatusEffectChart`, `StoreAccessoriesChart`, `StoreChart`, `SystemLocalizationChart`, `TaskChart`, `TouchableLayerChart`, `TouchableModeChart`, `TravelingSalesmanChart`, `TreasureHuntChart`, `TreasureHuntDifficultyChart`, `TreasureHuntMapChart`, `TreasureHuntScheduleChart`, `TutorialChart`, `URLChart`, `UserVarsChart`, `WindowChart`, `WishAttributeChart`, `WishTraitChart`, `WorldSurfaceChart`, `XPPointsChart`

Tables most relevant to Music Sequencer research (row counts in that snapshot):
- `BundleIDChart`: 318 rows
- `PotionChart`: 455 rows
- `UserVarsChart`: 495 rows
- `ListChart`: 520 rows
- `GlobalChart`: 627 rows
- `BundlePackChart`: 297 rows
- `StoreChart`: 179 rows
- `DenAudioChart`: 150 rows
- `AudioMusicChart`: 221 rows


Other `charts_shared` tables with music references found during our search:
- `GlobalChart`: `71879` `MusicSequencer/MaxSaves` (`Int` = `10`, "Max number of local
  saves for Mastertracks"), `72476` `MusicSequencer/MusicCost` (`Int` = `50`),
  `73349` `MusicSequencer/MenuMusicDelay` (`Float` = `1`).
- `ImageChart`: `70559` (`Images/Minigames/MusicSequencer` icon bundle
  `osx_images_minigames_musicsequencer`).
- `LevelChart`: `70468` `MiniGames/MusicSequencer` (level `UnityLevelName`
  `MusicSequencer`, `LocalizedName` loc ID `70566` = `"MasterTracks"`).
- `MiniGameChart`: `70469` `MusicSequencer` (`LevelRef` `70468`, `LocalizedName`
  `70566` = `"MasterTracks"`, hint `70567` = `"Create your own custom music!"`,
  `ImageRef` `70559`, `MovieRef` `75511`, `GameDataJson` empty).
- `WindowChart`: `71233` `UI_Window_MusicSequencer_CreateName`.
- **No `MusicSequencerPatchChart` table exists** in cached `charts_shared` despite
  the name sounding plausible — the track instrument list comes from `BundleIDChart`
  rows with `DefName` starting `MiniGames/MusicSequencer/` (11 rows: the 10 real
  instruments plus `70470` `Test`).

---

## 4. `ListChart` `Refs` encoding and auto-title words

`ListChart` columns are `DefID,DefName,Description,LocalizedName,LocalizedNameRef,Refs,Strings`.
`Refs` is an `&`-separated string whose **first token is the reference type** and
remaining tokens are numeric DefIDs. Always skip element `0` with `split('&')[1:]`:

- `72487` `Mastertracks/FreeInstruments`:
  `Potion&75412&75414&75413&75411&75404&75399&70562&70561&70560`
  → ref type `Potion`, 9 potion DefIDs (all 9 instrument unlock potions).
- `71228` `Music_Sequence_Name_Barrel1`: `Localization&...` → 30 `Localization` DefIDs
  (adjectives/openers: Soft, Yonder, Very, Totally, This, Loud, The, That, Super, …).
- `71229` `Music_Sequence_Name_Barrel2`: `Localization&...` → 51 `Localization` DefIDs
  (nouns/genres: Dumpster, Twilight, Traditional, Tango, Southern, Soul, Ska, Samba, …).
- `71295` `Music_Sequence_Name_Barrel3`: `Localization&...` → 37 `Localization` DefIDs
  (musical nouns/endings: Waltz, Tune, Time, Theme, Symphony, Swing, Song, Sonata, …).

All **118** unique word DefIDs across the three barrels exist in `LocalizationChart`
and are embedded as `TRACK_NAME_WORDS` in `aj_art_exim.py`. Track `name_def_ids`
uses **slashes** (`/` as separator between the 3 chosen IDs, e.g.
`72537/72568/72618`), while `ListChart.Refs` uses `&`. `UI_Window_MusicSequencer_CreateName`
(TD `5784`) has fields `_initialDefId1/2/3`, `name1/2/3`, `nameGenerator`, etc. —
its `LoadString`/chart call targets are a good place to verify barrel ordering
(`Barrel1/2/3`) if you want to confirm which barrel corresponds to each of the 3
slots beyond `ListChart` names.

---

## 5. IL2CPP v31 reversing map for `osx_128.1.11_2590` (x86_64)

These offsets were found dynamically and cross-checked; re-verify on any other build.

### `global-metadata.dat` header table offsets (byte offsets from start of header)

Header words are `(offset, size)` `uint32` pairs starting at byte 8:

| Header byte offset | Table | Offset | Size | Entry size / count |
|---|---|---|---|---|
| 8 | `stringLiteral` | `256` | `238,736` | 8 bytes (`length` u32, `dataIndex` i32) → 29,842 entries |
| 16 | `stringLiteralData` | `238,992` | `745,656` | raw UTF-8 bytes, **not** NUL-terminated |
| 24 | `string` (names pool) | `984,648` | `4,843,940` | NUL-terminated UTF-8 strings |
| 48 | `methods` (`MethodDefinition`) | `6,398,740` | `5,997,888` | 36 bytes → 166,608 methods |
| 64 | `fieldDefaultValues` | `12,442,732` | `1,149,456` | 12 bytes (`fieldIndex, typeIndex, dataIndex`) — 95,788 entries (we did not finish locating its data blob; don't trust byte-offset guesses there) |
| 88 | `parameters` (`ParameterDefinition`) | `14,553,752` | `1,850,976` | 12 bytes (`nameIndex, token, typeIndex`) — verified via param `inDef` row index `27609` |
| 96 | `fields` (`FieldDefinition`) | `16,404,728` | `2,229,468` | 12 bytes (`nameIndex, typeIndex, token`) — 185,789 fields |
| 160 | `typeDefinitions` | `19,989,432` | `2,070,728` | 88 bytes → 23,531 typedefs |

Notes:
- Header byte 72 (`13,592,192`, size `844,884`) is **not** `parameters` (reading it as
  parameter records gave garbage). We did not identify header byte 72 definitively.
- `string` name pool at `984,648` starts with `Assembly-CSharp\0\0\0\0\0Assembly-CSharp.dll\0<Module>\0...`
  — useful landmark to verify `str_off` on other builds: find `Assembly-CSharp.dll\0`
  in metadata, find its nearest preceding string pool start, or locate the header
  pair whose bytes begin with `Assembly-CSharp\0`.

### Struct layouts verified

`MethodDefinition` (36 bytes, `<9i`):
- `+0` `nameIndex` (int32 index into `string` pool)
- `+4` `declaringType` (int32 index into `typeDefinitions`, **not** a token)
- `+8` `returnType` (int32 `typeIndex` into `types` array)
- `+12` flags word (`0x08000000` seen)
- `+16` `parameterStart` (index into `parameters` table; `DownloadPatchPrefab` has `27609`)
- `+20` `genericContainerIndex` (`-1` when non-generic)
- `+24` `token` (`0x06xxxxxx`; RID = `token & 0xFFFFFF`)

`TypeDefinition` (88 bytes):
- `+0` `nameIndex`, `+4` `namespaceIndex` (strings in `string` pool)
- `+32` `fieldStart` (int32 index into `fields` table)
- `+36` `methodStart` (int32 index into `methods` table)
- u16 counts at `+64` (`<10H` at `+64`):
  - `u16[0]` = `method_count` (`+64`)
  - `u16[1]` = `property_count` (`+66`)
  - `u16[2]` = `field_count` (`+68`)
  - (remaining `u16` slots: `event_count`, `nested_type_count`, `vtable_count`,
    `interfaces_count`, `interface_offsets_count`)
- Field `k` of a typedef = `FieldDefinition` at `F_BASE + (fieldStart + k) * 12`;
  method `j` = `MethodDefinition` at `M_BASE + (methodStart + j) * 36`.

### Code pointer tables (`methodPointers`) and module lookup

Do **not** index a module's `methodPointers` array by global method index `k`.
Use the method's `RID - 1`:

```
methodPointers_off = D.va_to_off(mp_ptr)
va = unpack_from('<Q', data, methodPointers_off + (rid - 1) * 8)[0]
```

How we located module tables without `Il2CppCodeRegistration` symbol names:
1. Search `data` for cstring `b"Assembly-CSharp.dll\x00"`. Compute its VA (`s_va`).
2. Search `data` for `struct.pack('<Q', s_va)` — hits inside the module's
   `Il2CppCodeGenModule` struct. At `j + 8` is a count (`58,407` for
   `Assembly-CSharp.dll`, `5,644` for `Assembly-CSharp-firstpass.dll` — range-check
   `1000 < count < 200000`), and at `j + 16` is `methodPointers` VA (`va_to_off` valid).
   For `Assembly-CSharp.dll` on this build: `j = 72,006,912` (VA `0x44abd00`),
   `methodPointers` slice file offset `75,389,408` (`0x47e59e0`).
   For `Assembly-CSharp-firstpass.dll`: `methodPointers` slice file offset `72,939,312`.
3. Sanity-check your table by finding `Note.get_MidiNote` (`k=8861`, token RID):
   its code must disassemble to `push rbp; mov rbp, rsp; mov eax, dword ptr [rdi+0x10]; pop rbp; ret`
   (`55 48 89 e5 8b 47 10 5d c3`). We wasted a lot of time with three wrong pointer
   arrays that looked plausible (one had 92k entries of code pointers and gave
   sensible-looking functions for the wrong method indices!). **Always verify with
   a known tiny leaf method.**
4. Open generic methods (e.g. `ChartDataObject`2` methods `k=1034..1084`, all `AudioHelm`
   generic instantiations, `List<T>` methods) have `methodPointers[rid-1] == 0`.

### Finding class names & fields from Unity `MonoScript` via UnityPy

In `UnityFS` bundles, custom MonoBehaviours don't carry their C# class name inside
the `MonoBehaviour` typetree — their `m_Script` `PathID` points to a `MonoScript`
object in the same bundle:

```python
scripts = {o.path_id: o.read().m_ClassName for o in env.objects if o.type.name == "MonoScript"}
for obj in env.objects:
    if obj.type.name == "MonoBehaviour":
        tree = obj.read_typetree()
        cls = scripts.get(tree["m_Script"]["m_PathID"])
```

The `SequencerPatchLocalizedName` MonoBehaviour has a single custom field
`PatchDefId` (string) and `m_Script` class name `'SequencerPatchLocalizedName'`
(`Assembly-CSharp.dll`). In the 10 `seq_*` prefabs, every `PatchDefId` string matched
a `LocalizationChart` `DefID` (`PatchNames/...`), which is how we proved track
`patch_def_id` and prefab label `PatchDefId` are different namespaces.

---

## 6. `Il2CppType` and `fieldOffsets` tricks (no full IL2CPP dumper needed)

### Resolving a `typeIndex` to a typedef name

`Il2CppMetadataRegistration` `types` array is a big array of pointers to 16-byte
`Il2CppType` structs. On this build:
- `typesCount = 61,042`; `types` array VA `0x43ba6a0` (file offset `71,018,144`).
- Struct layout: `+0` qword `data` (for `CLASS`/`VALUETYPE` this is the **typedef
  index** directly!), `+10` byte `type` enum (`IL2CPP_TYPE_*`).

Verified `type` enum byte values seen:
- `2` = boolean (`type2`), `8` = `I4` int32, `12` = `R4` float, `14` = `string`,
  `17` = `VALUETYPE`, `18` = `CLASS`, `21` = `GENERICINST` (`List<T>` etc.),
  `29` = `SZARRAY`.

Snippet we used (`types_file_off` and `D.data` is the x86_64 slice bytes):

```python
tptr = struct.unpack_from('<Q', data, types_file_off + tidx*8)[0]
tfo  = va_to_off(tptr)
tdata = struct.unpack_from('<Q', data, tfo)[0]   # typedef index for type 17/18
tbyte = data[tfo + 10]
# for tbyte in (17, 18): typedef name = gs(typeDefs[tdata].nameIndex)
```

Examples verified with it:
- `DownloadPatchPrefab` parameter 0 (`nameIndex` = `'inDef'`, parameter row index
  `27609` in `parameters` table at header byte 88) has `typeIndex = 20759` →
  `Il2CppType` type byte `18` (`CLASS`), `data = 0x6b1` = `1713` → typedef `1713`
  name = **`BundleIDDef`**. That single fact unlocked the whole instrument chain.
- `MusicSequencerGame` field `patchDefList` has `typeIdx = 12076` (`GENERICINST`,
  `List<BundleIDDef>` shape shared with `UnlockedPatchUservars` — generic
  instantiation element resolution via `GENERICINST` data struct wasn't needed once
  `DownloadPatchPrefab` param type was known).

### Finding `Il2CppMetadataRegistration` and `fieldOffsets`

- Find `types` array by scanning `__DATA` for the longest run of pointers to
  16-byte structs whose byte `+10` is in `1..30` (one run of `61,042` entries here).
- Find pointer to the start of that `types` array preceded by `count == typesCount`
  → this is the `types` pair inside `Il2CppMetadataRegistration`.
- Relative to the `types` pair `(count, ptr)` at offset `T`:
  - `T - 3*16`: `genericClasses` (count `15,716`)
  - `T - 2*16`: `genericInsts` (count `10,913`)
  - `T - 1*16`: `genericMethodTable` (count `92,648`, ptr VA `0x3d15400`, rodata)
  - `T`: `types`
  - `T + 1*16`: `methodSpecs` (count `120,169`, ptr VA `0x3ee4320`) — **12-byte
    entries `<3i` = `(methodDefinitionIndex, classInstantiationIndex, methodInstantiationIndex)`**:
    verified entries:
    - `methodSpecs[10253] = (1058, 1061, -1)` → `ChartDataObject`2.XorDecrypt`
    - `methodSpecs[10254] = (1059, 1061, -1)` → `ChartDataObject`2.XorEncrypt`
    - `methodSpecs[10255] = (1057, 1061, -1)` → `ChartDataObject`2.XorEncryptOrDecrypt`
    - Also `methodSpecs[10880] = (1058, 62, -1)` (another class instantiation of
      `XorDecrypt`, class inst index `62`). Scan all 12-byte entries matching first
      int `== k` to find all generic instantiations of a generic method `k`.
  - `T + 2*16`: `fieldOffsets` (`int32*` per typedef index: `array[typeDefIndex]`
    points to a C array of `int32` instance field byte offsets in declaration order).
    Verified field offsets obtained this way:
    - `MusicSequencerGame` (TD `7421`): `defaultBPM` `0xd8`, `UnlockedPatchUservars`
      `0x128`, `patchDefList` `0x130`, `defaultPatchDefId` `0x138`, `FreePatchListDefId`
      `0x140`, `_patchPrefabs` `0x160`.
    - `AudioHelm.Keyzone` (TD `15738`): `audioClip` `0x10`, `outputAudioMixerGroupName`
      `0x18`, `mixer` `0x20`, `rootKey` `0x28`, `minKey` `0x2c`, `maxKey` `0x30`,
      `minVelocity` `0x34`, `maxVelocity` `0x38`, `lastScheduled` `0x40`.
    - `Note` (TD `1061`): `_midiNote` `0x10`, `<Gain>` `0x14`, `<StartIndex>` `0x18`,
      `<Duration>` `0x1c` (static `_midiMap` not an instance field).

---

## 7. Generic method code lookup — what worked, what didn't, and faster alternatives

Open generic methods (`ChartDataObject`2.XorDecrypt`, `List<T>` methods, etc.) have
`methodPointers[rid-1] == 0`. Their code lives in `genericMethodPointers` and is
shared/dispatched via `Il2CppGenericMethodFunctionsDefinitions` plus
`invokerPointers`. We located the arrays but **did not finish cleanly mapping a
method definition `k` to its generic body address through those tables**.

What we found:
- `Il2CppCodeRegistration` area: `codeGenModules` array was found via pointers to
  `.dll` `CodeGenModule` structs (102–107 modules). Nearby `genericMethodPointers`
  array VA `0x42b80c0` (~92,410 code-pointer entries — long contiguous run of
  pointers into `__TEXT`). `Il2CppCodeRegistration` `methodPointers` for open
  generics is 0, and `genericMethodTable` in `MetadataRegistration` had 16-byte
  entries like `(41, 1, 19160, -1)`; searching for `methodSpec` indices `10253/10254/10255`
  found 16-byte-spaced triples `(-1, 13051, 10253, 5862)` where `gmp[13051]` was a
  large non-XOR function and `gmp[5862]` was a virtual-dispatch thunk. So the exact
  index meaning in that 16-byte record is still unconfirmed. **Do not assume any of
  those were `XorEncryptOrDecrypt` — none of them disassembled to an XOR loop.**

What **did** work and is faster for non-generic or generic-adjacent targets:

1. **String-literal xrefs.** Decode string literals (see Section 8), compute slot
   addresses holding token `0xA0000001 | (index << 1)` (`bit` could be `0` or `1` —
   check both `0xA0000000 | (idx<<1)` and `|1`), and scan `__TEXT` for 7-byte
   RIP-relative `lea reg, [rip+disp32]` instructions
   (`REX in 0x48..0x4F, opcode 0x8D, ModRM & 0xC7 == 0x05`) where `site_va + 7 + disp == slot_va`.
   Index these in a dict `target_va -> [site_va]` once (~5 seconds over 69 MB).
   Also index `E8 rel32` direct calls (`target_va = site + 5 + disp32`) into
   `call_target -> [call_sites]`.
2. **Trace from known non-generic callers.** Non-generic classes like `DBEntry`,
   `LocalizationChartData`, `LocalizationDef`, `MusicSequencerGame`, and `Note` have
   real `methodPointers` addresses. From `LocalizationDef.LoadEntry` we found
   `LocalizationChartData.GetString`, and from `'SELECT * FROM '` string refs we
   landed in the generic SQL builder at `0x7a9c00`, which called `XorDecrypt` via an
   **indirect call**:
   - `mov rcx, [typeInfo + 0xc0]` (RGCTX / generic class info)
   - `mov rcx, [rcx + 0x28]` (for `XorDecrypt` on `defId`) or `+0x108` (for `defId` SQL
     encoding) and `call qword ptr [rcx + 8]` with `rdi = isEncrypted` (`movzx edi, al`),
     `rsi = cellText`, `rdx = keyString` (`'key_id'` or `String.Concat('key_', defId)`).
3. **Scan `genericMethodPointers` bodies by instruction signature (last resort).**
   Iterating 92k functions with Capstone in Python takes ~60–110 seconds. Naive
   filters for `xor` matched mostly `xor eax, eax` (zeroing) or `xor al, 1` (boolean
   `!flag`) and boolean coroutine code — filter for **two distinct register
   operands** and an enclosing backward branch (`target <= current address`) and
   array-length `+0x18` access if searching for a C# loop. Our SQL-caller trace found
   the answer in minutes after signature scans failed to isolate it.

### Disassembler practical tips

- Use Capstone with `md.detail = True`, and import constants from `capstone.x86`
  (`X86_OP_REG`, `X86_OP_MEM`, `X86_OP_IMM`, `X86_REG_RIP`) rather than remembering
  integer values.
- **Never** start disassembly by scanning backwards for `55 48 89 e5` from an
  arbitrary byte offset: IL2CPP functions don't always align that way and starting
  3 bytes into an instruction desyncs the entire stream. Compute exact function
  starts from `methodPointers` (all non-zero VAs) ∪ `genericMethodPointers` (all
  non-zero VAs), sort them, and take `bisect_right(starts, site) - 1`.
- **Do not stop at the first `ret`.** IL2CPP compiles multiple return blocks and
  cold exception blocks into one function. Stop when the next instruction's
  address reaches the next known function start (and print relative offset from
  function start, plus resolved `call` target VAs and strings).

### Common IL2CPP internal call targets in this build (noise to filter out)

Every IL2CPP method begins with type-init/metadata-init checks that call these:
- `0x490c50` = `il2cpp_codegen_initialize_runtime_metadata` (takes pointer to slot
  holding tag `1` TypeInfo or tag `6` MethodRef token — called right after `lea rdi, [rip+...]`).
- `0x490d90`, `0x490de0`, `0x490df0` = class-init / object-alloc / null-reference
  helpers (`0x490de0` allocates objects — `mov rdi, [slot]; call 0x490de0` right
  after loading a `TypeInfo` slot is `new T()` or array alloc).
- `0x49bc20` and `0x49c000` = generic virtual method dispatch thunks (`RGCTX` lookup).

Useful known managed method addresses on this build (to name calls in output):
- `0x147de20` = `String.Concat(string, string)` (or 2-string overload family —
  arg order in disasm: `rdi` string1, `rsi` string2)
- `0x1490b40` / `0x1490c30` = `String.Concat` / `String.Join` variants (4-arg concat used
  in URL builders)
- `0x147a840` = string equality/compare returning bool (`mov rdi, str; mov rsi, other`)
- `0x148fb40` = `String.IsNullOrEmpty` (or similar predicate returning `al`)
- `0x13cfd10` = `StringBuilder.Append(string)` (`rdi` builder, `rsi` str)
- `0x148e9d0` = `StringBuilder.Append(char[], int, int)` / internal append copy
- `0x147de20` also called for string concat in error messages with `' failed to load!'` etc.
- `0x1a07bc0` = `CultureInfo`/`Number` helper called before char formatting
- `0x31fb810` = `Me.GetUserVarBit`
- `0x31fb980` = `Me.SetUserVar`
- `0xf67220` / `0xf672c0` = `Dbg.LogError` / `Dbg.LogError` overload
- `0x3268260` = `List<T>.GetEnumerator` (returns bool-ish or enumerator struct — used in
  `List<T>` iteration loops with `0x3268250` / `0x3268250` Dispose/Current helpers; exact
  generic List method names not separately verified, so treat labels as inferred)
- `0x7bdcf0` / `0x7bdae0` = `Dictionary<string, T>` lookup / insert methods used on
  `_patchPrefabs` and `_parsedDefsByID` (inferred from usage — method names inferred,
  not symbol-verified)

Imported C / native function stubs are **6-byte `jmp [rip+disp]` thunks** around
`0x3ac6250` (`0x3ac6250`, `0x3ac625a`, `0x3ac6260`, `0x3ac63e0`, etc.). `LC_SYMTAB` is
mostly stripped (`nsyms = 756` total, none matching the addresses above). To resolve
which native library symbol (e.g. `powf`, `expf`) a thunk jumps to, use Mach-O fixup
info via Xcode command line tools (`xcrun dyld_info -fixups <dylib>` or `otool -l` /
`llvm-objdump --bind`) rather than `nm`.

---

## 8. Decoding IL2CPP string literals in `GameAssembly.dylib` (verified)

In IL2CPP v31 Mach-O builds, string-literal references in code look like:

```asm
lea rax, [rip + disp]     ; rax = VA of a __DATA slot
mov rdi, qword ptr [rax]  ; or direct lea rdi into arg for metadata init
```

In the **static** (pre-runtime) binary, the qword at that slot is an encoded
`Il2CppMetadataUsage` token, not a pointer:

- `tag = token >> 29` (top 3 bits):
  - `tag == 5` (`0xA0000000` mask): **StringLiteral** (`0xa...` values).
  - `tag == 1` (`0x20000000` mask): **TypeInfo** (do NOT confuse with strings — we
    briefly misread TypeInfo indices into `stringLiteral` and got random unrelated
    strings like `'Digital Signature'`).
  - `tag == 6` (`0xC0000000` mask): method/method-spec metadata usage (e.g. `MethodRef`).
- For `tag == 5`, the `stringLiteral` table index is:
  `index = (token & 0x1FFFFFFF) >> 1`
  (bit 0 is `1` on observed string tokens — i.e. full token is `0xA0000001 | (index << 1)`).
- Entry at `stringLiteralOffset + index*8` is `<Ii` `(length, dataIndex)`; UTF-8
  bytes are at `stringLiteralDataOffset + dataIndex : + length`.
- String literal `0` (index 0) is the empty string (`""`, token `0xA0000001`).
- Verified examples:
  - token `0xA0000453` → `index = (0x453 >> 1) = 553` → string `' failed to load!'`
  - token `0xA000A277` → `index = 0x513B = 20795` → string `'Unlocalized'`
  - string `'charts_localized'` has `stringLiteral` index `23402`, token
    `0xA0000001 | (23402 << 1) = 0xA000B6D5`, stored at `__DATA` VA `0x479C100`,
    referenced by `lea` at VA `0x319C08D` (`LocalizationChartData.get_DatabaseName`).

---

## 9. Music Sequencer IL2CPP class and method map (verified metadata)

Namespace notes: `MusicSequencerGame` and `MusicSequencerData` live in namespace
`MiniGames.MusicSequencer`; `MusicSequencer` (user-data helper) lives in
`MiniGameUserData`; UI classes (`UI_Sequencer`, `UI_Sequencer_Menu`,
`MusicSequencerUI_SaveLoad`, `UI_Btn_MusicSequencer`) and `MusicSequence`, `Note`,
`Song`, `SequencerPatch`, `SequencerPatchLocalizedName` are mostly in the global
namespace. `MusicSequencerGetMessage` (fields `<UUID>`, `<UsernameInfo>`, `<song>`),
`MusicSequencerService` (`GetEndpoint`, `Get`, `GetCompositions`),
`MusicSequencerGetResponse` (fields `creatorUserId`, `data`, `uuid`, `creatorUUID`),
`MusicSequencerGetCompositionsResponse` (field `response`) are in global namespace
(TDs `3239`, `3625`–`3627`).

User-facing product name is **MasterTracks** (`LocalizationChart` `70566`), while
code, PlayerPrefs keys, and bundle paths call it `MusicSequencer` / `Sequencer`.
When searching string literals or charts, search **both** `MusicSequencer` and
`MasterTrack` (also `Mastertracks`, e.g. `Mastertracks/FreeInstruments`,
`MasterTrack/Name/1:004` localization keys for title words).

### Key classes & method indices/addresses

| Class / struct (metadata `k` / TD) | Method or field | Address / offset | Verified behavior |
|---|---|---|---|
| `Note` (TD `1061`) | `_midiNote` | instance `+0x10` | int32 MIDI pitch |
| `Note` | `<Gain>` | `+0x14` | float velocity/gain (1.0 typical) |
| `Note` | `<StartIndex>` | `+0x18` | int32 start step (16th-note grid) |
| `Note` | `<Duration>` | `+0x1c` | int32 duration in steps |
| `Note` | `get_MidiNote` (`k=8861`) | VA `0x1a2a140` | `mov eax, [rdi+0x10]; pop rbp; ret` (use as table sanity check) |
| `Note` | `set_MidiNote` (`k=8862`) | VA `0x1a2a150` | clamps into `[0, 127]` |
| `Note` | `ShiftOctave` (`k=8871`) | VA `0x1a2a1d0` | adds `±12` (`0xc`) clamped `0..127` |
| `Note` | `GetOffsetFromC` (`k=8875`) | — | `MidiNote % 12` (via `0x2aaaaaab` magic multiply) |
| `Note` | `GetMidiNoteFromC` (`k=8876`) | — | `offset + octave*12 + 12` (`+0xc`) → octave 4 offset 0 = MIDI 60 (C4) |
| `Note` | `SerializeNote` (`k=8878`) | VA `0x1a24fe0` | writes `_midiNote, Gain, StartIndex, Duration` separated by `','` (7 string-array slots incl. 3 commas) — proves CSV note token order |
| `MusicSequence` | `GetNote` (`k=8775`), `SetNote` (`k=8776`), `IsNoteSet` (`k=8777`), `ClearNote` (`k=8780`) | `0x1a24030`, `0x1a24150`, `0x1a24240`, `0x1a245d0` | grid note table access; `SetNote` args `esi=row/idx1`, `edx/rcx` indices (C# instance args in registers: `rdi=this`, `rsi=Note` object, `edx`/`ecx` are the two integer grid indices) |
| `MusicSequence` | `GetAllNotes` (`k=8786`) | VA `0x1a24dd0` | flattens per-row note lists into `List<Note>` (order preserved by serializer) |
| `Note` | `get_EndIndex` | VA `0x1a245c0` | called by `addNoteToCurrentSequencer` to compute end = start + duration |
| `SequencerPatch` (TD `1065`) | fields `<DisplayName>` / `<DefId>` | `+0x10` string / `+0x18` string | `get_DefId` (`k=8900`) VA `0x1a2ada0` returns `[rdi+0x18]`; `.ctor` VA `0x1a2adc0` |
| `SequencerPatchLocalizedName` (TD `1066`) | `PatchDefId` | `+0x20` string | prefab label ID string (`LocalizationChart` DefID) |
| `SequencerPatchLocalizedName` | `get_LocalizedPatchName` (`k=8903`) | VA `0x1a2add0` | `GetDefWithDefID(this.PatchDefId, ...)` then returns `[result + 0x50]` (`LocalizationDef` localized string field) |
| `LocalizationDef` (TD `290`) | `LoadEntry` (`k=1168`) | VA `0x319bd10` | `ParsableDefBase.LoadString(this, "String")` stored to `+0x50`; also loads `"OverrideStandalone_"` (fallback if standalone override != `"-1"`), uses `LocalizationChartData.GetString` on non-standalone |
| `LocalizationChartData` (TD `291`) | `get_DatabaseName` (`k=1174`), `GetString` (`k=1180`), `Get` (`k=1181`) | `0x319c080`, `0x318b260`, `0x319c360` | DB name string literal `'charts_localized'`; `Get` calls `GetDefWithDefID` then reads `[def+0x50]` |
| `LocalizationChartData` | language enum map in `.cctor` (`k=1183`) | VA `0x319c530` | maps abbreviations to language enum ints: `en`→`10`, `fr`→`14`, `de`→`15`, `es`→`34` (`0x22`), `pt`→`28` (`0x1c`), `ru`→`30` (`0x1e`). Useful if you find cached `charts_localized_fr.*.db` etc. and want language selection logic |
| `MusicSequencerGame` (TD `7421`, 66 fields) | `.ctor` | VA `0x3274770` | sets `SaveListKey` string field from literal `'MusicSequencerSaveList'` |
| `MusicSequencerGame` | `addNoteToCurrentSequencer` (`k=50716`) | VA `0x32728c0` | reads `Note+0x10` (`_midiNote`) into `esi`, `Note.StartIndex` into `xmm0` (`cvtsi2ss`), `Note.get_EndIndex` into `xmm1`, calls `0x1f98900` (AudioHelm sequencer add-note path in `Assembly-CSharp-firstpass` address range `0x1f...`). Confirms stored `MidiNote` passed to AudioHelm without re-encoding here |
| `MusicSequencerGame` | `SetCurrentOctave` (`k=50720`), `DemoNote` (`k=50728`), `SpawnNote` (`k=50702`) | `0x32729f0`, `0x3272710`, `0x3271ad0` | octave slider stores `_currentOctave` at `this+0x21c` and toggles note placement |
| `MusicSequencerGame` | `DownloadPatchPrefab` (`k=50732`) coroutine `<DownloadPatchPrefab>d__146` (TD `7419`) `MoveNext` (`k=50774`) | VA `0x3274a40` | `inDef` (coroutine field `+0x20`) read at `inDef+0x38` (string prefab key for `_patchPrefabs` at `this+0x160`) and `inDef+0x50` (string bundle path passed to download call `0x13dd210` with `ecx=1` and callback/display class). Builds `SequencerPatch` objects into available-patch list at `this+0x168` (`SequencerPatch.DisplayName` from localized name path when localized entry found) |
| `MusicSequencerGame` | `DownloadAllPatchPrefabs` (`<DownloadAllPatchPrefabs>d__149` TD `7420`, has local `availablePatches`) and `<DownloadAllPatchPrefabsForCurrentSong>d__19` (TD `1050`) | — | `availablePatches` is filtered for song playback so a song with patches the listener hasn't unlocked can still download prefabs (behavior to verify in `MoveNext`) |
| `MiniGameUserData.MusicSequencer` (TD `6578`) | `GetPatchUnlockedStatus` (`k=44686`) | VA `0x98a5d0` | calls `Me.GetUserVarBit` (`0x31fb810`) forwarding its args with `edx=0` |
| `MiniGameUserData.MusicSequencer` | `UnlockFreePatches` (`k=44687`) | VA `0x98a620` | iterates a list of potion defs; for each reads potion fields at object offsets `+0xd8` and `+0xe0` (correspond to `PotionChart` `UserVarRef` and `UserVarBit`) and calls `Me.SetUserVar` with `rdi = [potion+0xd8]` (qword ref loaded from `UserVarRef` field), `esi` = `r14d` (32-bit `[potion+0xe0]` bit index), `edx = 1` (`mov edx, 1`, `xor ecx, ecx`, `xor r8d, r8d`), then adds pair to result list. Calls `GetDefWithDefID` (`0x7a7950`) on potion refs from a list loaded via `[r14+0x60]` |
| `MusicSequencerUI_SaveLoad` (TD `1059`) | fields `MaxSaveDefId`, `MaxSaveWarningDefId`, `SaveMenuTitleId`, `LoadMenuTitleId`, `MaxSave...` | — | `Save` / `Save` overloads and `BuildAvailableSaves` — start here for max save limits and exact save format validation (`GlobalChart` `MaxSaves` = 10) |
| `Song` / `TextCompressor` | `SerializeSong` / `DeSerializeSong`, `GetSongLengthInSeconds`, `TextCompressor.Compress`/`Decompress` | — | documented in `README.md` (`GetSongLengthInSeconds = SongLength / BPM * 0.25 * 60.0`; gzip + uint32LE len prefix + base64 with `0x13` gzip OS byte) |

### AudioHelm firstpass classes and methods (resolve via `Assembly-CSharp-firstpass` `mpo`!)

`AudioHelm` types are compiled into **`Assembly-CSharp-firstpass.dll`**, so their
`methodPointers` are in the **firstpass** table (file offset `72,939,312` here,
count `5,644`), NOT the `Assembly-CSharp.dll` table. Using the Assembly-CSharp table
for `AudioHelm` method indices gave `va=0` or completely unrelated methods earlier.

Verified `AudioHelm` methods (resolved with firstpass `mpo` + `RID-1`):

- `AudioHelm.Sampler` (TD `15749`, fields `mixerName, keyzones, keyzonePlayMode, volumeOverride, velocityTracking, numVoices, useNoteOff_, audioIndex, activeNotes, endEarlyTime`):
  - `AddKeyzone` (`k=115845`) VA `0x1f94d30`
  - `PrepNote` overloads (`k=115848`) VA `0x1f94fa0` and (`k=115849`) VA `0x1f950b0`
  - `GetValidKeyzones` (`k=115850`) VA `0x1f951c0`
  - `GetKeyzonesToPlay` (`k=115851`) VA `0x1f95440`
  - `NoteOn` (`k=115858`) VA `0x1f95e40`, `NoteOnScheduled` (`k=115859`) VA `0x1f96160`, `NoteOff` (`k=115861`) VA `0x1f96520`
- `AudioHelm.SampleSequencer` (TD `15750`, inherits `Sequencer` fields):
  - `NoteOn` (`k=115877`) VA `0x1f96d70` — obtains `Sampler` (`call 0x14f38b0`) and jumps
    to `Sampler.NoteOn` (`0x1f95e40`). So `SampleSequencer` delegates note pitches to `Sampler`.
- Key findings from those functions:
  - `GetValidKeyzones` compares `note` (`r14d`, from `esi` arg) against `Keyzone.maxKey`
    (`[kz+0x30]`, `jl skip`) and `Keyzone.minKey` (`[kz+0x2c]`, `jg skip`) — so the
    range predicate is literally `minKey <= note <= maxKey` — plus velocity bounds
    (`minVelocity`/`maxVelocity` float comparisons against velocity arg `xmm0`).
  - `PrepNote` second overload receives `(rdi Sampler, rsi AudioSource, rdx Keyzone, ecx note, xmm0 velocity)`:
    loads `Keyzone.rootKey` from `[rdx+0x28]` (`r13d`), computes `sub note, rootKey`,
    converts to float, divides by constant **`12.0`** (float constant verified in rodata),
    calls import thunk `0x3ac63e0` (presumed `powf`/`exp2` pitch calculation — resolve
    thunk symbol via fixups to confirm exact base `2.0` vs `exp`), sets AudioSource
    clip (`0x14701d0` call with `[kz+0x10]` `audioClip`), mixer group/output (`0x1470250`),
    and volume computed from velocity and `volumeOverride` (`[r14+0x30]` on Sampler field
    — `volumeOverride` offset on Sampler inferred from usage, cross-check with
    `fieldOffsets` for Sampler TD `15749` if needed) then `jmp 0x1470020`.

**Tip:** AudioHelm is a public/open-source Unity audio library. Fetching its matching
C# source (`Sampler.cs`, `SampleSequencer.cs`, `Sequencer.cs`, `Keyzone.cs`, `HelmPatch.cs`,
`Patch.cs`) from GitHub and matching against these method indices/VAs will be 10×
faster than reading stripped IL2CPP native code line by line — especially for
understanding why Drum Kit notes `0, 57, 58, 59` sit inside the `0..60` keyzone.

---

## 10. Instrument assets, bundles, and what is still missing for exact audio

### Verified prefab bundle contents (all 10 cached locally)

All 10 real `Audio/Sequencers/Seq_*` prefabs were in `BundleCache` under
`osx_audio_sequencers_seq_*` bundles (logical bundle name = lowercase path with `_`).
Sizes are tiny for Helm synth prefabs (~3.2 KB compressed) vs sample prefabs:

| Bundle base name | Size (bytes, compressed bundle file) | Root GameObject | Custom MonoBehaviours (by `MonoScript` class name) | `AudioClip` objects |
|---|---|---|---|---|
| `osx_audio_sequencers_seq_piano` | ~3,247 | `Seq_Piano` | `HelmSequencer`, `HelmAudioInit`, `SequencerPatchLocalizedName` (`70592`), `CoreAudioMixerReference` (`Piano`) | none |
| `osx_audio_sequencers_seq_grandpiano` | `457,402` | `Seq_GrandPiano` | `SampleSequencer`, `Sampler` (5 keyzones, `volumeOverride=1.0`, `velocityTracking=1.0`, `numVoices=8`, `useNoteOff_=1`), `SequencerPatchLocalizedName` (`75397`) | 5 clips `piano_upright_c0`..`c4` (~9.6–9.9s each, mono) |
| `osx_audio_sequencers_seq_drumkit1` | `78,651` | `Seq_DrumKit1` | `SampleSequencer`, `Sampler` (12 keyzones, `volumeOverride≈0.524`, `velocityTracking=1.0`, `numVoices=12`, `useNoteOff_=0`), `SequencerPatchLocalizedName` (`70593`) | 12 clips `DrumKit01_BD/SD/HT/MT/LT/CP/RS/CB/CH/OH/RC/CC` (0.12–1.82s, mono) |
| `osx_audio_sequencers_seq_bass` | ~3,242 | `Seq_Bass` | `HelmSequencer`, `HelmAudioInit`, `SequencerPatchLocalizedName` (`70591`), `CoreAudioMixerReference` (`Bass`) | none |
| `osx_audio_sequencers_seq_chipsynth` | ~3,256 | `Seq_ChipSynth` | same synth pattern, label `70594`, mixer `ChipSynth` | none |
| `osx_audio_sequencers_seq_bells` | ~3,255 | `Seq_Bells` | same synth pattern, label `75400`, mixer `Bells` | none |
| `osx_audio_sequencers_seq_grittybrass` | ~3,244 | `Seq_GrittyBrass` | same synth pattern, label `75401`, mixer `GrittyBrass` | none |
| `osx_audio_sequencers_seq_harp` | ~3,247 | `Seq_Harp` | same synth pattern, label `75403`, mixer `Harp` | none |
| `osx_audio_sequencers_seq_softbrass` | ~3,247 | `Seq_SoftBrass` | same synth pattern, label `75406`, mixer `SoftBrass` | none |
| `osx_audio_sequencers_seq_sunnysynth` | ~3,250 | `Seq_SunnySynth` | same synth pattern, label `75402`, mixer `SunnySynth` | none |

Synth prefab `HelmSequencer` typetree fields are standard AudioHelm `Sequencer`
fields (`noteOnEvent`, `noteOffEvent`, `beatEvent`, `length=16`, `currentIndex=-1`,
`loop=1`, `allNotes`, `scrollPosition`, `autoScroll`, `division`, `zoom`, `channel=1`).
`HelmAudioInit` fields (`spatialize`, `spatializeWithPlugin`, `synthesizerMixerGroup`,
`spatializerMixerGroup`) had `synthesizerMixerGroup` **null** (`m_PathID: 0`) in
serialized prefab data — mixer/synth bindings are applied at runtime.

`MultiSequencer` AudioMixer lives in bundle `osx_audio_mixers_multisequencer`
(`ManifestChart` timestamp `1775601705`, ~4.9 KB, cached locally). Its mixer groups
include `Master`, `Bass`, `Piano`, `GrandPiano`, `Bells`, `Harp`, `SoftBrass`,
`GrittyBrass`, `ChipSynth`, `SunnySynth`, `Kick ` (**trailing space** in group name —
preserve verbatim if matching by string!), `Snare`, `Toms`, `Cymbals`,
`Miscellaneous` — **15 `AudioMixerGroupController` groups total**. Exact bundle object
breakdown (18 objects total in UnityPy): 15 mixer groups + 1 `AudioMixerSnapshotController`
(`Snapshot`) + 1 `AudioMixerController` (`MultiSequencer`) + 1 `AssetBundle`.

### Unresolved: exact synth patch settings for the 8 Helm-synth instruments

We did **not** find `HelmPatch` / synth patch parameter data inside the `seq_*`
synth prefab bundles — those bundles only reference `HelmSequencer` + `HelmAudioInit`.
So our `.wav` previews use custom simple oscillators approximating each family, not
the exact AudioHelm patch. Leads to find the real patches:

1. **Default AudioHelm patches created in code or `Resources`:** inspect
   `Assembly-CSharp-firstpass.dll` `Sequencer`, `HelmSequencer`, `Synth`, `HelmPatch`
   methods (`Awake`, `Start`, `OnEnable`, `Reset`, `CreatePatch`, `LoadPatchData`,
   `GetPatch`, `.cctor`) using firstpass `mpo`. AudioHelm's `HelmPatch` / `Patch`
   ScriptableObject or `patchData` JSON (`HelmPatchFormat` has `settings` of type
   `HelmPatchSettings`, which has dozens of float synth fields `amp_attack`,
   `amp_decay`, `amp_sustain`, `cutoff`, `osc1...` etc. — TDs `15733`, `15735`,
   `15736` in metadata) is often loaded from `Resources.Load` or built by default
   patch factory code. Search `global-metadata.dat` string literals for patch
   names like `'bass'`, `'brass'`, `'harp'`? Note string literals in C# code are
   usually in `stringLiteral` pool — `AudioHelm` default patch assets are Unity
   assets, not C# literals, so inspect **Unity assets**, not just string literals.
2. **Client built-in Unity data files in the public client zip:** run `UnityPy.load`
   on `Data/resources.assets` (with its `.resS`), `Data/globalgamemanagers.assets`,
   and `Data/sharedassets*.assets` from the zip in `/tmp` (do not commit them).
   Filter objects by `MonoBehaviour` script class names containing `Patch`,
   `Helm`, `Synth`, or `ScriptableObject` names containing `Patch` / instrument
   names (`SoftBrass`, `ChipSynth`, etc.). Also search ALL bundles in `ManifestChart`
   (not just cached `BundleCache`) — earlier we only filtered `ManifestChart` names
   for `sequencer`/`patch`/`helm`; try searching `AudioHelm` or `Helm` case-sensitively,
   or check `BundleIDChart` `DefName` for non-`MusicSequencer` audio/synth rows.
3. **Runtime defaults on `HelmSequencer`:** AudioHelm `Sequencer`/`HelmSequencer`
   components themselves may reference a `Patch` through a base-class field that
   Unity's embedded typetree **did** show (our key list came straight from
   `read_typetree()` — `channel` was the last key, so no patch field was serialized
   on `HelmSequencer` in these prefabs; `HelmAudioInit` also had only those 4 fields).
   That strongly suggests `HelmAudioInit` or `Sequencer` loads/creates its synth
   patch by **code logic or mixer/channel index** (`channel=1` on all synth prefabs —
   `channel` is AudioHelm MIDI/sequencer channel index, not instrument ID, because
   all synth prefabs had `channel: 1`). Check `HelmAudioInit` methods in firstpass
   `methodPointers` — `HelmAudioInit` likely initializes the synthesizer AudioSource
   and assigns an `AudioHelm.Patch` asset referenced via prefab external references
   (`env.files` externals were `[]` for `seq_bass` — no external asset bundle
   dependencies in `seq_bass` bundle! That rules out an external ScriptableObject
   reference from `seq_bass` and points to code/`Resources` lookup).
4. **Real sample-based rendering for Sampler instruments:** extracting the `AudioClip`
   objects from `seq_drumkit1` and `seq_grandpiano` with UnityPy locally (their PCM
   sample data is in the bundle — `.resource`/embedded) is straightforward
   (`UnityPy` `AudioClip` export / `obj.read().samples`). For faithful preview you
   can map each note to its keyzone (`min_key <= note <= max_key`) and pitch-shift
   sample playback by ratio `2^((note - rootKey)/12)` scaled by velocity/gain and
   `volumeOverride` — **verify how AJ drum notes behave first** (see open question
   below). Do **not** commit AJ's proprietary audio samples to a public repository;
   extract them locally on the user's own machine only if desired and permitted.

### Open question: why Drum Kit stored pitches are `0, 57, 58, 59` all in `0..60` keyzone

Observed facts (all verified):
- Her Drum Kit layers (`patch_def_id = "70465"`) contain notes whose `midi_note`
  values are only `0` (76 notes), `57` (142), `58` (131), and `59` (270) across all
  her tracks. Melodic layers use pitch values in `57..69` (a 13-semitone octave+1
  staff row range around A3–A4: `57=A3` … `69=A4`).
- `addNoteToCurrentSequencer` passes `Note._midiNote` straight to AudioHelm add-note.
- Static `Seq_DrumKit1` prefab keyzones cover `0–60` (Kick), `61` (Snare), `62` (HT),
  `63` (MT), `64` (LT), `65` (CP), `66` (RS), `67` (CB), `68` (CH), `69` (OH),
  `70` (RC), `71–126` (CC). Static keyzones would put `0, 57, 58, 59` all on Kick.

Hypotheses **not yet verified** (good candidates for investigation):
1. `MusicSequencerGame` reconfigures staff/keyzones when switching to a percussion
   track (`RefreshStaffBackground` method exists on `MusicSequencerGame` — inspect
   its disassembly and callers of `Sampler.keyzones` / `AddKeyzone` / `Clear` via
   xrefs!). It may rebuild keyzones at runtime for the drum staff so staff rows map
   to different drum sounds than the serialized default prefab keyzones.
2. Playback path from `Song`/`MusicSequence` to AudioHelm clock (`MusicSequencePlaybackController`,
   `MusicSequence` → AudioHelm `Sequencer` beat callback) may transform `_midiNote`
   before calling `NoteOn` (note that `addNoteToCurrentSequencer` is the interactive
   editor path, whereas clock playback may use another method — check `Sequencer`
   `noteOnEvent` subscribers in `MusicSequencerGame`/`MusicSequencePlaybackController`
   and methods subscribing to `AudioHelm` `noteOnEvent` (`Note.add_OnNoteOn` k=115804
   exists in metadata with `methodPointers` VA `0x0` because open generic, but
   `AudioHelm.Sequencer` non-generic methods have real VAs — list all `AudioHelm.Sequencer`
   methods via firstpass `mpo` and disassemble `Awake`/`AddNote`/`HandleNoteOn`).
3. Note `0` could be an explicit percussion-row sentinel that maps differently at
   spawn/UI time (`SpawnNote` VA `0x3271ad0`, `ToggleCurrentNote` VA `0x3270bd0`).

Resolving this via AudioHelm's open-source C# `Sampler`/`Keyzone`/`Sequencer` source
plus `RefreshStaffBackground` disassembly is the cleanest route to exact percussion
preview and exact GM drum mapping.

---

## 11. Unlocks and store — verified details plus remaining leads

Verified chain (charts + native disassembly):

- 9 unlock potions in `PotionChart` with `DefName` `MusicSequencer/Unlock/<Name>`:
  `70560` Bass (bit 0), `70561` ChipSynth (bit 1), `70562` DrumKit1 (bit 2),
  `75399` GrandPiano (bit 3), `75404` Bells (bit 4), `75411` GrittyBrass (bit 5),
  `75412` SunnySynth (bit 6), `75413` Harp (bit 7), `75414` SoftBrass (bit 8).
  `PotionChart` columns: `StoreCost = '1'`, `StoreCurrencyType = '0'`, `Duration = '-1'`,
  `PurchaseOnce = '1'`, `Json = ''` (empty), `UserVarRef = '70542'`, `UserVarBit` as above.
  Note `UserVarRef` is a cross-reference field: in CSV it holds the target `UserVarsChart`
  DefID string (`"70542"`), and in native code `[potion+0xd8]` was loaded with `qword`
  (`mov r13, qword ptr [r12+0xd8]` — an object/string reference), consistent with
  `*Ref` fields being resolved to Def references after CSV parse.
- `UserVarsChart` `70542`: `DefName = Minigame/MusicSequencer/UnlockedPatches/Set1`,
  `Type = '2'` (bitfield userVar type; cross-check `Type` enum meaning if needed).
  `UserVarsChart` `70543` (`.../UnlockedPatches/Set2`) also exists, but no
  `PotionChart` rows referencing `70543` were found in our search of rows matching
  `Music` — double-check all `PotionChart` rows with `UserVarRef == '70543'` if a
  second instrument set ever ships.
- Some potions' `LocalizedName` points to `75396` (`"Grand Piano Sound Pack"`) even for
  non-piano instruments (e.g. Bells potion `75404` has `LocalizedName = '75396'`).
  This looks like an AJ content-chart placeholder reused across potions — do **not**
  label instruments from the potion `LocalizedName` column! Use `DefName` suffix and
  prefab `PatchNames` localization (`70569` Bass Sound Pack, `70570` Chip Synth Sound
  Pack, `70571` Drum Kit Sound Pack, `75396` Grand Piano Sound Pack). Other label
  localization IDs (`Bells`, `GrittyBrass`, etc. potion-specific labels) were **not**
  present in `LocalizationChart` — `LocalizationChart` `Potions/*` entries were only
  `70568`–`70571` and `75396` in all 23 snapshots. Another confirmation that prefab
  `PatchNames` (`70591` etc.) are the authoritative per-instrument names.
- `ListChart` `72487` `Mastertracks/FreeInstruments` lists all 9 potion IDs.
  `UnlockFreePatches` sets each referenced potion's userVar bit via `Me.SetUserVar`.

Concrete next leads:
- Find **callers of `UnlockFreePatches`** (VA `0x98a620`) via `call` xrefs in our
  `xref` index (note: if called via generic/virtual dispatch, find method token refs
  in vtable slots or search for methods on `MusicSequencer` user-data class called
  during `MusicSequencerGame` `StartGame`/`MAwake`/`DoPostDownloadInitialization`).
  This will show whether all 9 instruments are simply free to unlock on first entry
  to MasterTracks today (explaining `Mastertracks/FreeInstruments` + `UnlockFreePatches`)
  and why potions still have nominal `StoreCost=1` for legacy store display.
- `MusicSequencerGame` `UnlockedPatchUservars` list field @`0x128` and `patchDefList`
  @`0x130` — find code that populates `patchDefList` (likely `StartGame`,
  `InitLimits`, or `DoPostDownloadInitialization` calling `BundleIDChart` manager
  methods and filtering by `DefName` prefix `'MiniGames/MusicSequencer/'` and/or
  unlock status / `availablePatches`). Disassemble all non-generic methods of
  TD `7421` and look for stores to offsets `0x130`, `0x138` (`defaultPatchDefId`),
  `0x140` (`FreePatchListDefId`).
- Exact serialized values of `defaultPatchDefId` and `FreePatchListDefId` on the
  scene prefab: they are serialized strings on `MusicSequencerGame` inside level
  bundle **`osx_levels_minigames_musicsequencer_world`** (manifest timestamp
  `1783564387`, logical name `osx_levels_minigames_musicsequencer_world`). This
  bundle was **not** in local `BundleCache` (user never entered MasterTracks on that
  client after a cache clear, or level bundles aren't cached on disk in the same
  folder). We did not obtain it from CDN (see next section). On a machine that has
  opened MasterTracks recently, check `BundleCache` for
  `osx_levels_minigames_musicsequencer_world.*.unity3d` and read `MonoBehaviour`s
  whose typetree contains `patchDefList`, `defaultPatchDefId`, `FreePatchListDefId`
  with UnityPy — the strings are directly readable there without disassembly!

---

## 12. Bundle CDN download — tried patterns (all 404) and leads

We did **not** succeed in downloading uncached bundles from the public CDN. Record
exact findings so nobody repeats blind URL guesses:

- String literals in binary:
  - `'https://game-assets.animaljam.com/'` (prod base URL — returned by tiny getter
    function VA `0x2254470`, string literal refs at `0x225447d` and `0x2254490`).
  - Also in string pool: `'https://stage-game-assets.animaljam.com/'`,
    `'https://s3-us-west-1.amazonaws.com/origin-content-mobile-cdn-animaljam-com/'`,
    `'https://s3-us-west-1.amazonaws.com/origin-stage-content-mobile-cdn-animaljam-com/'`,
    `'https://content.dev.wildworks.systems/AJM/'`.
  - Path fragments: `'/assetBundles/'` (string literal refs at `0x3566ba0` and
    `0x3566ef0` inside URL builder function start VA **`0x3566b20`**), `'/Bundles/'`
    (refs at `0x3566e3a`/`0x3566ef0` — another branch of URL builder `0x3566b20`–`0x3566f...`),
    `'/Bundles/Tar/'`, `'/Bundles/Tgz/'`, `'.unity3d'`, `'_.unity3d'`, `'/BundledAssets/'`.
- URL builder function at VA `0x3566b20`:
  - Allocates a `5`-element `string[]` and calls `String.Concat(string[])` (`0x1490c30`):
    1. result of virtual call on `this` (branch on `[this+0xcc]` enum values `0/1/2` selecting
       vtable slots — likely base URL / environment / CDN type)
    2. `qword ptr [rbx + 0x68]` (instance field on URL-builder/manager object — **unidentified field!**
       Could be a version/build-number subfolder or path prefix like `content/...`)
    3. literal `'/assetBundles/'`
    4. lowercase string from `CoreBundleManager.GetSimplePlatformFromRunTime` (`0x318a390`)
       via `Enum.ToString` (`0x1960e90`) then `ToLower` (`0x1495490`)
    5. `'/'`
  - After that `5`-part string is stored at `[rbx+0xe8]` (base directory URL field),
    subsequent code appends bundle filename (in callers — inspect callers of `0x3566b20`
    or methods reading `[rbx+0xe8]`).
- `CoreBundleManager.GetSimplePlatformFromRunTime` (`0x318a390`) returns enum values
  depending on `Application.platform` (`UnityEngine.Application.platform` native call
  `0x38fc750`): branch `eax` (Application.platform) `== 0x11` (17 = `OSXPlayer` in
  `RuntimePlatform` enum? Actually Unity `OSXPlayer` = 0? — check `RuntimePlatform`
  enum values in metadata rather than assuming) returns enum **`0x28` (40)**; other
  branches return other enum ints. The returned enum's **name** after `.ToString().ToLower()`
  may be `'osx'` or something else (`'mac'`, `'osxstandalone'`, etc.). Resolve the enum
  type via return `typeIndex` of method `0x318a390`'s `MethodDefinition` (`returnType`
  at `+8`) and `types` array → enum typedef field names to get exact string for value `0x28`.
- `DBEntry.get_DBFileURL` VA `0x3561a40` and `get_HashFileURL` VA `0x3561910` build
  chart `.db` download URLs (chart DBs are downloaded by hash filename — you can
  fetch the **latest `charts_shared` DB for the current live server build** this way
  if you resolve the URL, which would give current instrument unlock/potion charts
  without running the game).
- Bundle asset path builder functions at VA `0x2c573c0` and `0x318c420` normalize
  paths (`\` → `/`, `//` → `/`) and build strings containing `/BundledAssets/` or
  `/BundledAssets/Resources/`, `'_'`, `'.unity3d'`, `'_.unity3d'` — explains how logical
  asset paths turn into bundle filenames.
- Exact URLs we tried with `HEAD` that returned **404** (do not bother retrying):
  - `https://game-assets.animaljam.com/osx_audio_sequencers_seq_harp.1763663677.unity3d`
  - `https://game-assets.animaljam.com/osx_audio_sequencers_seq_harp.unity3d` (and `/bundles/osx/`, `/osx/`, `/AssetBundles/osx/`, `/content/osx/` variants)
  - `https://game-assets.animaljam.com/assetBundles/osx/osx_audio_sequencers_seq_harp.unity3d`
  - `https://game-assets.animaljam.com/assetBundles/osx/osx_audio_sequencers_seq_harp.1763663677.unity3d`
  - `https://game-assets.animaljam.com/assetBundles/osx/Audio/Sequencers/Seq_Harp.unity3d` (and lowercase variant)
  - `https://game-assets.animaljam.com/assetBundles/osx/audio_sequencers_seq_harp.unity3d`
  - `https://game-assets.animaljam.com/assetBundles/<plat>/...` for `plat` in `osx, mac, macosx, standaloneosx, standalone, win, windows, os`
  - Same patterns under `https://s3-us-west-1.amazonaws.com/origin-content-mobile-cdn-animaljam-com/`.
- Faster shortcut than URL reverse engineering: **temporarily open MasterTracks once
  in the game** (or let the game itself download the level bundle) so the game caches
  `osx_levels_minigames_musicsequencer_world.*.unity3d` and any uncached patch
  prefabs into `BundleCache/`, then run our read-only inspection. Always close the game
  or treat cache files read-only.

---

## 13. Alternative and adjacent paths for music transfer (uninvestigated leads)

These are leads we noticed but **did not test** — they may matter for users moving
tracks between accounts or preserving playable music in-game:

1. **Export MasterTrack as Den Music item (built-in game feature).**
   - `LocalizationChart` `72818` (`UI/MiniGame/Musicsequencer/ExportConfirm`):
     `"Are you sure you want to export your MasterTrack as a Den Audio item for 0 1?"`
   - `LocalizationChart` `72932` (`UI/Minigame/MusicSequencer/Export`):
     `"Would you like to export this MasterTrack? It will cost 50 Sapphires. "`
   - `LocalizationChart` `72841` tutorial text `"Tap here to export your song as Den Music!"`
     and `72819`/`73131` related strings (`SaveBeforeExporting` = `73131`,
     `ReExportMessage` = `75428` — `"You've already exported this song. To make a new copy, use the re-export button in the main menu."`).
   - `GlobalChart` `72476` `MusicSequencer/MusicCost` = `50`.
   - `UI_Sequencer_Menu` fields `_reExport`, `_reExportDefID`, method `OnClicked_Export`,
     and `MusicSequencerGame` likely contain export logic (find `UI_Sequencer_Menu`
     TD `1079` methods and disassemble `OnClicked_Export`).
   - Den Audio items are **server-side account inventory**, and `DenAudioChart` table
     exists in `charts_shared`. Exported Den Music might also appear in
     `AudioMusicChart` or user inventory APIs. If a song is exported as Den Music on
     the account, it is accessible from any machine logged into that account —
     **at 50 Sapphires per song** (and subject to AJ's rules on den music playback
     / re-export). Different from local draft transfer, and costs currency — not a
     free bulk backup method, but relevant for in-game playability.
2. **Online / shared compositions (`MusicSequencerService`).**
   - Classes `MusicSequencerService` (methods `GetEndpoint`, `Get`, `GetCompositions`,
     TD `3625`), `MusicSequencerGetMessage` (fields `<UUID>`, `<UsernameInfo>`, `<song>`),
     `MusicSequencerGetResponse` (fields `creatorUserId`, `data`, `uuid`, `creatorUUID`)
     suggest MasterTracks supports querying shared/cloud compositions by UUID or
     creator. Disassemble `MusicSequencerService.GetEndpoint` (non-generic class TD
     `3625` — real method VAs in `Assembly-CSharp` `mpo`) and `GetCompositions` to find
     the server REST endpoint (base URLs like `https://...wildworks.systems/` are in
     `stringLiteral` pool). Understanding `MusicSequencerGetResponse.data` format could
     show whether cloud compositions use the **same compressed song string** as
     `MusicSequencer_` prefs (`TextCompressor` + CSV).
3. **PlayerPrefs key namespace on other IDs.** In plist, several numeric `<ID>`
   prefixes existed besides the active account ID (we noted other IDs in prefs).
   `export` auto-detects `<ID>` from filenames/save lists; if a user has multiple AJ
   accounts on one Mac, check `MusicSequencer_` pref keys for each `<ID>` prefix
   (`--source-id` selects which account to export). That is general behavior, not
   machine lock.

---

## 14. Methodological pitfalls we hit (so you don't repeat them)

1. **Wrong `.db` snapshot by sorting hex filenames.** `ChartCache` names contain
   SHA-like hex hashes; lexicographic sort picks an arbitrary old snapshot. Sort by
   `os.path.getmtime` and also confirm the DB actually contains the table you want
   (`BundleIDChart` is in `charts_shared`, `ManifestChart` in `charts_bundles_osx`,
   `LocalizationChart` in `charts_localized_en`). `tools/chart_cache_reader.py` does both.
2. **Opening SQLite without `immutable=1`.** Even `mode=ro` on a WAL-mode DB can
   create `-shm`/`-wal` or touch lock files. Always use `mode=ro&immutable=1` and
   verify directory listings/mtimes before and after read-only experiments.
3. **Confusing `k` (global method index) with `RID-1` (module table index).**
   Worked for `Note.get_MidiNote` only because `Assembly-CSharp` metadata happens to
   be ordered so `k == rid - 1` there. And AudioHelm lives in `Assembly-CSharp-firstpass.dll`
   with its **own** `methodPointers` table — using Assembly-CSharp's table gave
   plausible-looking wrong functions or `va=0`. Always compute per-module table and
   verify with a known method's machine code.
4. **Treating open generic `methodPointers` zeros as missing code.** Open generic
   methods have `0` in module `methodPointers`; trace indirect calls from callers or
   use `methodSpecs`/`genericMethodPointers` properly.
5. **Misinterpreting metadata-usage tokens.** `tag = token >> 29`: `1` is TypeInfo
   (`0x2...`), `5` is StringLiteral (`0xa...`, index `(token & 0x1FFFFFFF) >> 1`).
   Reading tag `1` indices as string-literal indices produced real-looking but
   wrong English strings that sent us down false hypotheses.
6. **Guessing XOR key period from autocorrelation alone.** Because `data` keys are
   `"key_" + defId` (e.g. 9-byte `"key_72847"`), autocorrelation peaked at 9 for
   5-digit IDs and made us think one global 9-byte key existed. The real key is
   **per-row**, derived from that row's `defId`. Reading disassembly around known
   string literals (`'key_'`, `'key_id'`) answered in seconds what hours of
   statistical key search could not — static strings + xrefs first, cryptanalysis second.
7. **Assuming `import` breaks when extra JSON files are added to a bundle.**
   `read_bundle` reads `manifest.json` and referenced files only; extra reference
   files like `instruments.json` are ignored by `import` and `verify`. Track JSON
   serialization (`serialize_track_csv`) reads only known fields, so extra metadata
   fields would also be ignored — but we kept machine track JSON format unchanged
   anyway to be maximally compatible with older `windows-import.ps1`.
8. **Pure-Python rendering performance.** Painting PNG compositing (unfiltering and
   alpha-compositing ~15–30 layers of 1880×1536 RGBA) dominates `human-export`
   runtime (~75–90s total). Track WAV rendering is ~11s for 9 tracks **provided drum
   hit waveforms are cached** (memoize per `(drum_code, sample_rate)` — computing
   `math.exp` per sample per note without caching cost ~80s extra).

---

## 15. Quick recipes for common next tasks

### Extract all instrument rows + names + prefab links offline in 20 lines (stdlib only, no UnityPy)

If `ChartCache` is present, you can map `patch_def_id` → `Path` and (via prefab
`PatchDefId` table embedded in `aj_art_exim.py`) to names without Unity:

```python
import json, sys
sys.path.insert(0, "tools")
import chart_cache_reader as C
from aj_art_exim import INSTRUMENT_CATALOG

rows = C.rows_as_dicts(C.find_dbs_for_table(C.default_chart_dir(), "BundleIDChart")[0], "BundleIDChart")
for r in rows:
    if r["DefName"].startswith("MiniGames/MusicSequencer/"):
        pid = r["DefID"]
        inst = INSTRUMENT_CATALOG.get(pid, {})
        print(pid, r["Path"], "->", inst.get("name", "UNKNOWN"))
```

### Inspect a downloaded UnityFS bundle for Music Sequencer components (needs `pip install UnityPy` in a temp venv — optional, not required by `aj_art_exim.py`)

```python
import UnityPy
env = UnityPy.load("path/to/bundle.unity3d")
scripts = {o.path_id: o.read().m_ClassName for o in env.objects if o.type.name == "MonoScript"}
for obj in env.objects:
    if obj.type.name == "MonoBehaviour":
        tree = obj.read_typetree()
        cls = scripts.get(tree["m_Script"]["m_PathID"])
        if cls in ("SequencerPatchLocalizedName", "Sampler", "HelmSequencer", "SampleSequencer", "HelmAudioInit", "CoreAudioMixerReference"):
            print(cls, tree)
```

### Find new method indices on a newer build without hardcoded `k`

- `k` changes when methods are added/removed, while names and namespaces are stable.
- Search metadata `methods` table for `nameIndex` matching target name string
  (`gs(nameIndex) == "XorEncryptOrDecrypt"`), verify `declaringType` points to typedef
  named ``ChartDataObject`2`` (or desired class), then compute code pointer via that
  method's own module `methodPointers` (`rid-1`) or trace string literal xrefs.
- For `metadata` header offsets on new builds, locate `M_BASE` by finding header
  pairs whose size is divisible by `36` and where `methods` entries' first int32
  values index NUL-terminated method names in `string` pool (`gs(v)` valid identifier
  and `token` at `+24` has top byte `0x06`). Same approach for `typeDefinitions`
  (88-byte records, `token` at `+84` top byte `0x02`) and `fields` (12-byte records
  referenced by `fieldStart` ranges).

---

*Last updated with findings verified on macOS client build `osx_128.1.11_2590` and
local caches through August 2026. If a newer client changes formats, please add
build version and exact offsets/VAs when documenting changes.*


---

## 16. MasterBlocks 3D geometry & interchange formats (verified + format gotchas)

Verified from all 26 real MasterBlocks JSON drafts (`positions`, `colors`,
`rotation`, `flags`, `name` — no other keys in any draft):

- `positions` are **integer** `{x, y, z}` grid cells; `y` starts at `0` (floor).
  Observed ranges: `x` in `-16..15`, `y` in `0..31`, `z` in `-11..8`. No duplicate
  positions within any draft; `len(colors) == len(positions)` for all 26.
- `colors` entries are `{r, g, b, a}` ints; `a` was `255` on all **6,343** blocks.
  `rotation` was `{"x": 0, "y": 0}` on all 26; `flags` was `0` on all 26. Their exact
  runtime semantics when non-zero were not observed on real data (likely placement
  rotation / flags metadata — preserved verbatim in JSON and web JSON, not applied
  to vertex positions when zero; if a nonzero `rotation` ever appears, inspect AJ's
  loader before rotating exported meshes).
- Block counts are small (141–929 per draft; ~6–12 unique colors per draft), so
  simple quad-mesh conversion is tiny and fast. Each block `(x, y, z)` is treated as
  occupying `[x, x+1] × [y, y+1] × [z, z+1]` — matching the pre-existing isometric
  preview (`render_masterblocks_preview`).

Conversion details worth knowing:

- **Handedness:** Unity is left-handed Y-up; glTF, USD, and standard OBJ math are
  right-handed. Mapping `(x, y, z) → (x, y, -z)` converts LH to RH while keeping
  Y up, then center X/Z around 0 (`ox, oz`) and set floor on `Y = 0` (`oy`).
  After conversion, **auto-orient every face's 4 corners** by computing the
  right-handed cross product `(p1-p0)×(p2-p0)` and comparing `dot` with outward
  normal `(nx, ny, -nz)`; reverse quad order if `dot < 0`. Then quad triangulation
  `(0,1,2), (0,2,3)` is guaranteed CCW outward. This avoids manual winding tables
  (easy to get mirrored when flipping Z).
- **Colors in glTF / USD / MTL are linear-light:** glTF 2.0 `COLOR_0` float factors
  multiply in linear space; Blender's glTF importer and USD `displayColor` likewise
  expect linear values. Convert sRGB `c = byte/255` via
  `c/12.92` if `c <= 0.04045` else `((c+0.055)/1.055)^2.4`, otherwise models look
  washed out. In `.obj` `.mtl`, `Kd` was also written in linear RGB (Blender treats
  MTL `Kd` as linear). 3MF `displaycolor` and CSV hex use original sRGB hex.
- **USDZ 64-byte alignment gotcha (verified with real `usdchecker`):** Apple requires
  each USDZ entry's uncompressed data start at a **multiple of 64 bytes** from the
  start of the ZIP file. A plain `zipfile.ZipFile` entry with filename `model.usda`
  starts its data at byte offset `30 + len("model.usda") = 40`, failing
  `usdchecker` with `File 'model.usda' in package ... has an invalid offset 40.
  (fails 'ByteAlignmentChecker')`.
  Fix with stdlib `zipfile` and a local-header extra field (stored uncompressed,
  first entry):
  - Local header size is 30 bytes; compute `need = (64 - ((30 + len(name)) % 64)) % 64`.
  - If `0 < need < 4`, add 64 (extra field header itself takes 4 bytes:
    `<HH` = header_id `0x0000`, data_size `need - 4`).
  - Set `zi = zipfile.ZipInfo("model.usda"); zi.compress_type = zipfile.ZIP_STORED;
    zi.extra = struct.pack("<HH", 0, need - 4) + b"\x00" * (need - 4)` and write with
    `z.writestr(zi, usda_bytes)`. Verify `(30 + fnlen + exlen) % 64 == 0` from bytes
    26–30 of the local header.
- **Verification tools available on macOS without installing anything:**
  - `usdchecker -t --arkit file.usdz` — Apple's strict compliance + RealityKit
    checker (`-t` fails even on warnings). All 26 exported `.usdz` pass.
  - `qlmanage -t -s 512 -o DIR file.usdz` — headless Quick Look thumbnail command
    **hung (>3 minutes)** on this Intel Mac in headless CLI context; avoid blocking
    on it in CI/automation. For visual verification of geometry we parsed exported
    `.glb` back into Python and rendered triangles with a small z-buffer rasterizer,
    comparing against AJ's isometric previews via image inspection.
- **WebGL viewer engineering notes:**
  - Pure WebGL1 (no extensions needed) with a single interleaved vertex buffer
    (`stride = 11` floats = 44 bytes: `pos3` @0, `norm3` @12, `color3` @24, `uv2` @36 —
    all byte offsets multiples of 4). An earlier prototype mixed 10 and 11 floats per
    vertex — unit test in Node (`buildDraftMesh` face counts vs Python `face_count*6`
    and normal lengths) caught it immediately before browser testing.
  - WebGL1 UV border darkening (`min(min(uv.x, 1-uv.x), min(uv.y, 1-uv.y)) < 0.035`)
    gives crisp block outlines without needing `OES_standard_derivatives` (`fwidth`).
  - `preserveDrawingBuffer: true` lets the "Save screenshot PNG" button read the
    canvas with `canvas.toDataURL()` reliably.
  - Pure math/mesh functions are wrapped between `// __PURE_JS_START__` and
    `// __PURE_JS_END__` markers and init is guarded by
    `if (typeof document === 'undefined') return;` — this lets tests run the script
    directly in Node without a DOM.
  - Headless Chrome on macOS renders WebGL fine via
    `"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless=new --enable-unsafe-swiftshader --virtual-time-budget=4000 --window-size=1400,900 --screenshot=out.png "file:///path/masterblocks/viewer.html?d=13"`.
    Confirmed clean rendering, working deep links, and zero console/shader errors.
- **glTF mesh convention used:** single mesh, single primitive with `POSITION`
  (`5126` float VEC3 with exact `min`/`max`), `NORMAL` (float VEC3), `COLOR_0`
  (float VEC4 linear RGBA), `indices` (`5125` uint32 SCALAR, mode `4` TRIANGLES),
  material `metallicFactor=0`, `roughnessFactor=0.9` (non-metallic matte blocks),
  `alphaMode: "BLEND"` added automatically only if any block alpha `< 255` (and face
  culling skips faces adjacent to transparent blocks only when both are opaque).

