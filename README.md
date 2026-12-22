# aj-art-exim
AnimalJam Art file export / import tools

## Research notes

The initial target for this project is the macOS game app named **Play Wild.app**,
reported to be version **1.1.0**. The app name and version are user-provided;
they have not been independently verified. The aim is to preserve a user's own
artwork when moving between computers.

### Artwork covered by the game

- **Masterpieces (2D):** Animal Jam's help page describes the Painting
  minigame and says unfinished artwork can be saved on the device and loaded
  later to continue or publish it.
  [Official Masterpieces help](https://help.animaljam.com/hc/en-us/articles/360012109773-What-are-Masterpieces)
- **Masterblocks (3D):** Animal Jam's help page describes a 3D block-building
  feature with save slots and a load function for continuing drafts.
  [Official Masterblocks help](https://help.animaljam.com/hc/en-us/articles/360049615053-What-are-Masterblocks)
- Animal Jam's troubleshooting guidance warns that uninstalling the game can
  remove saved paintings and unfinished Masterpieces or Masterblocks.
  [Official game-issue help](https://help.animaljam.com/hc/en-us/articles/115013736628-What-if-I-have-a-Game-Issue)

These pages describe Animal Jam features generally; they do not establish that
the storage behavior or file layout is identical in Play Wild.app 1.1.0 on macOS.

### What is not yet verified

- The exact macOS directory containing Play Wild.app 1.1.0's saved artwork has
  not been identified. Do not treat generic Unity save locations as confirmed
  paths for this app.
- No sample save files or directory listing from the target app are available
  in this repository, so the artwork's on-disk representation and a safe
  export/import procedure remain unknown.
- A separate third-party project documents `.ajart` and `.ajgart` formats for
  Animal Jam artwork, but it does not verify that these are the formats used
  by Play Wild.app 1.1.0 or that they include Masterblocks.
  [Third-party format project](https://github.com/v31l-sys/ajart-studio-edit)

Until the target files are identified, avoid copying or modifying unrelated
game data. Sanitized sample files and their original paths are needed to
validate an exporter and importer.
