# RomM Clean ROMs CLI Tool

This Python command-line utility helps you identify, list, and delete low-rated ROMs (average rating < 60) or unrated ROMs from your [RomM](https://github.com/rommapp/romm) instance library.

---

## 🚀 Features

- **Global Rating Calculation**: Automatically calculates the arithmetic mean of all available ratings (IGDB, ScreenScraper scaled to 100, RomM root rating, and generic fallback metadata). Games with no rating or rating below the threshold are selected for cleanup.
- **Optimized Pagination**: Fetches ROMs in batches of 250 by default to quickly scan large libraries without overloading the server.
- **Smart Terminal Output**: Avoids terminal flooding by hiding the complete database table if the list contains more than 100 items (unless verbose mode `-v` / `--verbose` is enabled).
- **Safe Bulk Deletion**: Deletes target ROMs from both the database and the filesystem in batches of 100 to prevent HTTP request timeouts.
- **Import/Export Workflow**: Allows exporting the list of target ROMs to a text file for manual review, editing, and executing the deletion from that file.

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

# Enable verbose mode by default (true/false)
ROMM_VERBOSE=false
```

---

## 📖 Usage

### Option A: Import / Export Workflow (Recommended)

This two-step process allows you to review exactly what will be deleted before carrying out the cleanup.

#### Step 1: Export the target ROMs list
Generate a text file containing the low-rated or unrated ROMs:
```bash
.venv/bin/python clean_roms.py --export-file to_delete.txt
```
This scans your library and writes to `to_delete.txt` using the following format:
```text
# ROMs targeted for cleanup (rating < threshold or no rating)
# Format: ID # Title (Global Rating)
19639 # Arctic Tale (No Rating)
19647 # Arkanoid DS (52.3)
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
- `--threshold` : Override the rating threshold (e.g. `--threshold 50.0`).
- `--export-file <path>` : Filepath to export targeted ROMs.
- `--import-file <path>` : Filepath of the list to import and delete.
- `--delete` : Trigger direct deletion mode.
- `-v`, `--verbose` : Enable verbose logging to see details of every rating score calculation and force output of the full audit table.
