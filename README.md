# RomM Clean ROMs CLI Tool

This Python command-line utility helps you identify, list, and delete low-rated ROMs from your [RomM](https://github.com/rommapp/romm) instance library.

---

## 🎯 Selection criteria

Each ROM goes through these rules, in order:

1. **Protected — never targeted**: favorites, ROMs in any of your collections, "now playing", backlog, already played (`last_played`), or with a play status `incomplete` / `finished` / `completed_100`. (`retired` and `never_playing` are not protected.)
2. **Duplicates — one version per region**: RomM links the versions of a game (`sibling_roms`). True copies of the same file (identical digest + size on the same platform) are grouped too, even when RomM did not link them as siblings. Only versions of the **same title** are ever deduped together — if RomM over-links a whole franchise as siblings (e.g. Steins;Gate + Steins;Gate 0), each game keeps its own versions. For each region present, the best version covering it is kept (grouped per disc, so multi-disc sets stay complete); a version redundant for every region it covers is removed. A `(USA, Europe)` combined dump can be the keeper for both regions. The keeper must not itself be targeted by another rule (e.g. low rating): if every version of a game would be deleted anyway, dedupe is skipped and each ROM gets its own honest reason. The version kept per region is, in order: a protected one, the one you marked as main version, one you rated, a clean dump (no beta/proto/hack/alt/pirate/unlicensed tag), the best region (`--regions`, default `France,Europe,World,USA,England,Canada,Australia,Japan`), the best language (`--languages`, default `French,English` — so a Japanese game with a French fan translation keeps the translation), the latest revision, a verified `[!]` dump.
3. **Bad versions**: `(Demo)`, `(Sample)`, `(Kiosk)`, bad dumps `[b]`, overdumps `[o]`, trainers `[t]`. A lone `(Proto)` or `(Beta)` (e.g. an unreleased game) is not targeted by this rule. Broken entries (file missing on disk, `missing_from_fs`) are only targeted with `--include-broken`.
4. **Your own rating wins**: if you rated the game in RomM (1–10), `rating × 10` is compared to the threshold, whatever the providers say.
5. **Provider rating**: mean of the available provider ratings, normalised to 0–100 exactly like RomM's own `average_rating`:

   | Provider | Field | Scale in RomM | Multiplier |
   |---|---|---|---|
   | IGDB | `total_rating` | 0–100 | ×1 |
   | ScreenScraper | `ss_score` | 0–10 (RomM already halves the /20 note) | ×10 |
   | MobyGames | `moby_score` | 0–10 | ×10 |
   | LaunchBox | `community_rating` | 0–5 | ×20 |
   | gamelist.xml | `rating` | 0–1 | ×100 |

   Zero values are ignored. If IGDB is the **only** source and has fewer than `--min-votes` votes (default 5), the score is considered unreliable and the game is treated as unrated.
6. **Junk**: unlicensed `(Unl)`, pirate `[p]` and multicart (`4-in-1`, `29 in 1`…) ROMs with no reliable rating are targeted. A well-rated one (e.g. Micro Machines on NES) is kept.
7. **Unrated / unidentified — kept by default**: opt in with `--include-unrated` and/or `--include-unidentified`.
8. **Top N per platform (`--keep-top N`, env `ROMM_KEEP_TOP`)**: hard curation mode. After rules 1–7, each platform keeps only its N best ROMs — sorted by provider score first, IGDB vote count as a popularity tie-break. Everything else is targeted `NOT_TOP` (the export shows the rank and the cut line). Unrated/unidentified ROMs rank last, so they only survive on platforms with fewer than N rated games. Protected ROMs are never cut.

The export file is grouped by platform, then by reason, and shows for every targeted ROM its file name, score, sources (with IGDB vote count) and the reason — for duplicates, which version is kept instead. Deletion still runs in batches of 100 and always asks for confirmation.

---

## 🛠️ Configuration

The script uses a `.env` file to store connection settings and default options.

1. Create a `.env` file in the root directory (you can copy `.env.example`).
2. Configure the following variables:

```env
# Base URL of your RomM instance
ROMM_API_URL=http://romm.lan

# Personal Access Token (Bearer Token)
ROMM_API_TOKEN=your_token_here

# Target platform ID (leave commented to fetch all games across all platforms)
# ROMM_PLATFORM_ID=67

# Critical rating threshold (average rating below this threshold will be selected)
ROMM_THRESHOLD=60.0

# Minimum IGDB votes to trust an IGDB-only rating
ROMM_MIN_VOTES=5

# Also target unrated / unidentified ROMs (true/false)
ROMM_INCLUDE_UNRATED=false
ROMM_INCLUDE_UNIDENTIFIED=false

# Also target broken entries whose file is missing on disk (true/false)
ROMM_INCLUDE_BROKEN=false

# Hard curation: keep only the N best ROMs per platform (uncomment to enable)
# ROMM_KEEP_TOP=100

# Version preference when keeping one version per game
# ROMM_REGIONS=France,Europe,World,USA,England,Canada,Australia,Japan
# ROMM_LANGUAGES=French,English

# Enable verbose mode by default (true/false)
ROMM_VERBOSE=false
```

---

## 📖 Usage

### Option A: Import / Export Workflow (Recommended)

This two-step process allows you to review exactly what will be deleted before carrying out the cleanup.

#### Step 1: Export the target ROMs list
Generate a text file containing the targeted ROMs:
```bash
.venv/bin/python clean_roms.py --export-file to_delete.txt
```
This scans your library and writes to `to_delete.txt` using the following format:
```text
# ===== Game Boy Color =====

# --- extra version of a game (one version kept) ---
88123 # [Game Boy Color] Zelda DX (USA, Europe) (Rev 2).gbc — 90.0 (IGDB 90 (210v)) — other version kept: #88124 Zelda DX (France).gbc

# --- demo / sample / bad dump / trainer ---
88310 # [Game Boy Color] Pokemon Crystal (Europe) (Demo).gbc — 85.0 (IGDB 85 (300v)) — tag [Demo]

# --- rating below threshold ---
89938 # [Game Boy Color] RoboCop 2 (Europe).gbc — 43.9 (IGDB 41 (8v), SS 47) — 43.9 < 60
```

> [!TIP]
> You can open `to_delete.txt` and delete any lines or add `#` in front of specific ROM IDs to preserve the games you want to keep.

#### Step 2: Import the file and execute deletion
Once you've reviewed the file, run the deletion:
```bash
.venv/bin/python clean_roms.py --import-file to_delete.txt
```
The script will load the IDs, show a summary, and prompt for final confirmation (`y/N`) before running the bulk deletion.

---

### Option B: Direct Audit and Deletion (Interactive Mode)

#### 1. Simulation (Dry-run)
Displays a summary of the audit and prints target ROMs:
```bash
.venv/bin/python clean_roms.py
```

#### 2. Direct Deletion
Performs the audit and directly deletes targeted games after a confirmation prompt:
```bash
.venv/bin/python clean_roms.py --delete
```

---

## ⚙️ Command-Line Options (CLI Arguments)

All `.env` settings can be overridden at runtime using arguments:

- `--url` : Base URL of RomM.
- `--token` : Personal Access Token.
- `--platform-id` : Filter by a specific platform ID (e.g. `68` for GBA).
- `--threshold` : Score (0–100) under which a rated ROM is targeted (default 60).
- `--min-votes` : Minimum IGDB vote count to trust an IGDB-only rating (default 5).
- `--include-unrated` : Also target identified ROMs with no reliable rating.
- `--include-unidentified` : Also target ROMs with no metadata match.
- `--no-dedupe` : Keep every version of each game.
- `--regions` / `--languages` : Preference order used to pick the version kept.
- `--no-tag-filter` : Do not target demos, samples, kiosk, bad dumps, overdumps, trainers.
- `--no-junk-filter` : Do not target unrated unlicensed / pirate / multicart ROMs.
- `--no-protect-collections` : Only protect favorites, not your other collections.
- `--ignore-protection` : Disable every protection.
- `--keep-files` : Remove from the RomM database only, keep files on disk.
- `--export-file <path>` : Filepath to export targeted ROMs.
- `--import-file <path>` : Filepath of the list to import and delete.
- `--delete` : Trigger direct deletion mode.
- `-v`, `--verbose` : Show the full audit table (score, sources and decision for every ROM).
