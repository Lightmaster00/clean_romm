#!/usr/bin/env python3
"""
List and clean up low-rated ROMs from a RomM library.

Selection criteria (in order):
  1. Protected  -> never targeted: favorites, ROMs in one of your collections,
                   "now playing", backlogged, played (last_played set) or with a
                   play status (incomplete / finished / completed_100).
  2. Duplicates -> versions of the same game (RomM "sibling_roms", same disc,
                   plus true copies of the same file — identical digest + size on
                   the same platform — even when RomM did not link them). Only
                   versions of the SAME TITLE are compared (RomM sometimes links
                   whole franchises as siblings; those are never deduped together):
                   one version is kept PER REGION. For each region present, the
                   best version covering it stays; a version redundant for every
                   region it covers is removed. Preference: protected / your main
                   version / rated by you > clean dump > region order (--regions)
                   > language order (--languages) > latest revision > verified [!].
  3. Bad dumps  -> demos, samples, kiosk, bad dumps [b], overdumps [o], trainers [t].
                   Broken entries (file missing on disk) are targeted only with
                   --include-broken.
  4. User score -> if YOU rated the game in RomM (1-10), your rating x10 decides.
  5. Providers  -> average of the provider ratings, normalised to 0-100 exactly
                   like RomM does (IGDB x1, ScreenScraper x10, MobyGames x10,
                   LaunchBox x20, gamelist x100). Zero values are ignored.
                   An IGDB-only score backed by fewer than --min-votes votes is
                   considered unreliable and the game is treated as unrated.
  6. Junk       -> unlicensed / pirate / multicart ("4-in-1") ROMs with no
                   reliable rating are targeted (a well-rated one is kept).
  7. Unrated    -> NOT targeted by default (use --include-unrated). Unidentified
                   ROMs (no metadata match at all) need --include-unidentified.
  8. Top N      -> with --keep-top N, each platform keeps only its N best ROMs
                   (provider score first, IGDB vote count as popularity tie-break);
                   the rest is targeted NOT_TOP. Unrated/unidentified rank last.
"""
import os
import re
import sys
import argparse
from collections import Counter, defaultdict

try:
    import requests
except ImportError:
    print("Error: The 'requests' library is required to run this script.", file=sys.stderr)
    print("Please install it running: pip install requests", file=sys.stderr)
    sys.exit(1)


# (metadata field, key, multiplier to a 0-100 scale, label)
# Mirrors RomM's own `average_rating` computation (alembic 0098_generated_metadata_columns).
# Note: RomM already halves ScreenScraper's /20 "note", so ss_score is 0-10 -> x10.
PROVIDER_SCALES = [
    ("igdb_metadata", "total_rating", 1.0, "IGDB"),
    ("ss_metadata", "ss_score", 10.0, "SS"),
    ("moby_metadata", "moby_score", 10.0, "Moby"),
    ("launchbox_metadata", "community_rating", 20.0, "LaunchBox"),
    ("gamelist_metadata", "rating", 100.0, "gamelist"),
]

# Play statuses that mean "I care about this game". retired / never_playing are not protected.
PROTECTED_STATUSES = {"incomplete", "finished", "completed_100"}

DEFAULT_REGIONS = "France,Europe,World,USA,England,Canada,Australia,Japan"
DEFAULT_LANGUAGES = "French,English"

# File-name tags (as parsed by RomM, or from the file name) that are never worth keeping.
ALWAYS_BAD_TAG = re.compile(r"^(demo|sample|kiosk|bad|overdumps?|trainers?|b\d*|o\d*|t\d*)(\b.*)?$", re.I)
# Tags that make a version a worse pick when another version of the same game exists.
VARIANT_TAG = re.compile(r"^(beta|alpha|proto|prototype|debug|hack|pirate|alt|h\d*|p\d*|a\d*)(\b.*)?$", re.I)
PIRATE_TAG = re.compile(r"^(pirate|p\d*)(\b.*)?$", re.I)
UNLICENSED_TAG = re.compile(r"^(unl|unlicensed)$", re.I)
DISC_TAG = re.compile(r"^(disc|disk|cd|side|tape)\s*\w+", re.I)
MULTICART_NAME = re.compile(r"\d+\s*[-~]?\s*in\s*[-~]?\s*1\b|\bin-1\b", re.I)
FS_TAG = re.compile(r"\(([^)]+)\)|\[([^]]+)\]")

# Decision codes
TARGET_DUP = "DUPLICATE"
TARGET_BAD = "BAD_VERSION"
TARGET_JUNK = "JUNK_NO_RATING"
TARGET_LOW = "LOW_RATING"
TARGET_USER = "USER_LOW_RATING"
TARGET_UNRATED = "UNRATED"
TARGET_UNIDENTIFIED = "UNIDENTIFIED"
TARGET_BROKEN = "BROKEN"
TARGET_NOT_TOP = "NOT_TOP"
KEEP_OK = "OK"
KEEP_USER = "USER_RATED_OK"
KEEP_PROTECTED = "PROTECTED"
KEEP_UNRATED = "UNRATED_KEPT"
KEEP_UNIDENTIFIED = "UNIDENTIFIED_KEPT"
TARGET_CODES = {TARGET_DUP, TARGET_BAD, TARGET_JUNK, TARGET_LOW, TARGET_USER, TARGET_UNRATED,
                TARGET_UNIDENTIFIED, TARGET_BROKEN, TARGET_NOT_TOP}


def to_float(val):
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (ValueError, TypeError):
        return None


def to_int(val):
    try:
        return int(val)
    except (ValueError, TypeError):
        return 0


def extract_name(item):
    for key in ["name", "fs_name_no_tags", "fs_name"]:
        if item.get(key):
            return item[key]
    return f"ROM ID: {item.get('id')}"


def extract_provider_ratings(item):
    """Returns ({label: score_0_100}, igdb_vote_count)."""
    ratings = {}
    for field, key, mult, label in PROVIDER_SCALES:
        meta = item.get(field)
        if not isinstance(meta, dict):
            continue
        val = to_float(meta.get(key))
        if val is None or val <= 0:
            continue
        ratings[label] = min(val * mult, 100.0)
    igdb = item.get("igdb_metadata") or {}
    votes = to_int(igdb.get("total_rating_count")) if isinstance(igdb, dict) else 0
    return ratings, votes


def protection_reason(item, protected_ids):
    rom_id = item.get("id")
    if rom_id in protected_ids:
        return protected_ids[rom_id]
    ru = item.get("rom_user") or {}
    if not isinstance(ru, dict):
        return None
    if ru.get("now_playing"):
        return "now playing"
    if ru.get("backlogged"):
        return "backlog"
    status = (ru.get("status") or "")
    status = getattr(status, "value", status)
    if str(status).lower() in PROTECTED_STATUSES:
        return f"status: {status}"
    if ru.get("last_played"):
        return "already played"
    return None


def rom_tags(item):
    """Tags read from the file name: RomM's parsed `tags` + `regions`, or parsed here as a fallback."""
    tags = list(item.get("tags") or [])
    regions = list(item.get("regions") or [])
    languages = list(item.get("languages") or [])
    if not tags and not regions:
        fs_name = item.get("fs_name_no_ext") or item.get("fs_name") or ""
        for m in FS_TAG.findall(fs_name):
            tags.extend(t.strip() for t in (m[0] or m[1]).split(",") if t.strip())
    return tags, regions, languages


def revision_key(item):
    """Sortable key for revision / version (higher is newer)."""
    def num(v):
        v = str(v or "").strip()
        if not v:
            return 0.0
        try:
            return float(v)
        except ValueError:
            if len(v) == 1 and v.isalpha():
                return float(ord(v.upper()) - 64)
            digits = re.findall(r"\d+", v)
            return float(digits[0]) if digits else 0.0
    return (num(item.get("revision")), num(item.get("version")))


def analyze_rom(item, args, protected_ids):
    """Collects everything the criteria need about one ROM."""
    ratings, votes = extract_provider_ratings(item)
    ru = item.get("rom_user") if isinstance(item.get("rom_user"), dict) else {}
    user_rating = to_int(ru.get("rating"))

    # Score from providers (our own normalised mean, RomM's metadatum as fallback)
    score, note = None, ""
    if ratings:
        if list(ratings) == ["IGDB"] and votes < args.min_votes:
            note = f"IGDB only, {votes} vote(s)"
        else:
            score = sum(ratings.values()) / len(ratings)
    else:
        metadatum = item.get("metadatum") if isinstance(item.get("metadatum"), dict) else {}
        avg = to_float(metadatum.get("average_rating"))
        if avg:
            score = avg
            ratings = {"RomM avg": avg}

    tags, regions, languages = rom_tags(item)
    name = extract_name(item)
    fs_name = item.get("fs_name") or ""
    bad_tags = [t for t in tags if ALWAYS_BAD_TAG.match(t)]
    variant_tags = [t for t in tags if VARIANT_TAG.match(t)]
    junk = []
    if any(UNLICENSED_TAG.match(t) for t in tags) or any(str(x).lower() == "unlicensed" for x in regions):
        junk.append("unlicensed")
    if any(PIRATE_TAG.match(t) for t in tags):
        junk.append("pirate")
    if MULTICART_NAME.search(name) or MULTICART_NAME.search(fs_name):
        junk.append("multicart")
    disc = next((t.lower() for t in tags if DISC_TAG.match(t)), "")

    prot = None if args.ignore_protection else protection_reason(item, protected_ids)
    # Title stem (name without parenthesised/bracketed tags): versions of the same
    # game share it; RomM sometimes over-links whole franchises as siblings, and
    # dedupe must only ever compare versions of one title.
    stem_src = item.get("fs_name_no_ext") or name
    stem = re.sub(r"[^a-z0-9]+", " ",
                  re.sub(r"\([^)]*\)|\[[^]]*\]", " ", stem_src).lower()).strip()
    digest = item.get("sha1_hash") or item.get("md5_hash") or item.get("crc_hash")
    hash_key = f"{item.get('platform_id')}:{digest}:{item.get('fs_size_bytes')}" if digest else None
    broken = bool(item.get("missing_from_fs")) or item.get("has_file_on_disk") is False
    return {
        "id": item.get("id"),
        "title": name,
        "fs_name": fs_name,
        "platform": item.get("platform_display_name") or item.get("platform_slug") or "?",
        "hash_key": hash_key,
        "broken": broken,
        "stem": stem,
        "ratings": ratings,
        "votes": votes,
        "user_rating": user_rating,
        "score": score,
        "note": note,
        "tags": tags,
        "regions": regions,
        "languages": languages,
        "bad_tags": bad_tags,
        "variant_tags": variant_tags,
        "junk": junk,
        "disc": disc,
        "revision_key": revision_key(item),
        "verified": "!" in tags,
        "main_sibling": bool(ru.get("is_main_sibling")),
        "protected": prot,
        "identified": not (item.get("is_unidentified") or not item.get("is_identified", True)),
        "siblings": [s.get("id") for s in (item.get("sibling_roms") or []) if isinstance(s, dict)],
        "dup_of": None,
    }


def version_label(r):
    if r["fs_name"]:
        return f"#{r['id']} {r['fs_name']}"
    return f"#{r['id']} {r['title']} ({', '.join(r['regions']) or '?'})"


def mark_duplicates(infos, args):
    """Groups versions of the same game (RomM siblings, same disc) and keeps one
    version per region: for every region covered by the group, the best viable
    version covering it is kept; a version that is not the best for ANY region it
    covers is marked as a duplicate.

    A keeper must not itself be targeted by another rule (low rating, bad dump...):
    regions whose versions would all be deleted anyway are skipped, so each ROM
    gets its own honest decision."""
    regions_pref = [x.strip().lower() for x in args.regions.split(",") if x.strip()]
    langs_pref = [x.strip().lower() for x in args.languages.split(",") if x.strip()]
    by_id = {r["id"]: r for r in infos}

    parent = {rid: rid for rid in by_id}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for r in infos:
        for sid in r["siblings"]:
            if sid in by_id:
                parent[find(sid)] = find(r["id"])

    # Merge true copies of the same file (same digest + size, same platform)
    # that RomM did not link as siblings.
    by_hash = defaultdict(list)
    for r in infos:
        if r.get("hash_key"):
            by_hash[r["hash_key"]].append(r["id"])
    for ids in by_hash.values():
        first = find(ids[0])
        for other in ids[1:]:
            parent[find(other)] = first

    groups = defaultdict(list)
    for r in infos:
        # Same game family + same disc + same title stem: never dedupe across
        # different titles even when RomM links them as siblings.
        groups[(find(r["id"]), r["disc"], r["stem"])].append(r)

    def rank(r):
        region_idx = min([regions_pref.index(x.lower()) for x in r["regions"] if x.lower() in regions_pref]
                         or [len(regions_pref)])
        lang_idx = min([langs_pref.index(x.lower()) for x in r["languages"] if x.lower() in langs_pref]
                       or [len(langs_pref)])
        rev, ver = r["revision_key"]
        return (
            0 if r["protected"] else 1,
            0 if r["main_sibling"] else 1,
            0 if r["user_rating"] else 1,
            1 if (r["bad_tags"] or r["variant_tags"] or r["junk"]) else 0,
            region_idx,
            lang_idx,
            -rev, -ver,
            0 if r["verified"] else 1,
            r["id"],
        )

    def covers(m, reg):
        if reg == "":  # pseudo-region for ROMs with no region info
            return not m["regions"]
        return reg in [x.lower() for x in m["regions"]]

    n_groups = 0
    for members in groups.values():
        if len(members) < 2:
            continue
        n_groups += 1
        viable = [m for m in members if not m.get("pre_targeted")]
        if not viable:
            continue  # every version is targeted anyway: no point claiming one is kept
        region_keys = sorted({x.lower() for m in viable for x in m["regions"]})
        if any(not m["regions"] for m in viable):
            region_keys.append("")
        keepers = {}  # id(member) -> member, the best version per region
        for reg in region_keys:
            cands = [m for m in viable if covers(m, reg)]
            if cands:
                best = min(cands, key=rank)
                keepers.setdefault(id(best), best)
        if not keepers:
            continue
        reference = min(keepers.values(), key=rank)  # shown in the "other version kept" reason
        for r in members:
            if id(r) not in keepers and not r["protected"]:
                r["dup_of"] = reference
    return n_groups


def decide(r, args, skip_dup=False):
    """Applies the criteria in order and sets r['decision'], r['reason'], r['targeted'].

    skip_dup=True evaluates the ROM as if dedupe had not run (pre-pass used to
    pick duplicate keepers that are themselves worth keeping)."""
    score = r["score"]
    if r["protected"]:
        d, reason = KEEP_PROTECTED, r["protected"]
    elif r["dup_of"] is not None and not skip_dup:
        d, reason = TARGET_DUP, f"other version kept: {version_label(r['dup_of'])}"
    elif r["bad_tags"] and not args.no_tag_filter:
        d, reason = TARGET_BAD, "tag " + ", ".join(f"[{t}]" for t in r["bad_tags"])
    elif r["broken"] and args.include_broken:
        d, reason = TARGET_BROKEN, "file missing on disk"
    elif r["user_rating"] > 0:
        r["score"] = r["user_rating"] * 10.0
        d = TARGET_USER if r["score"] < args.threshold else KEEP_USER
        reason = f"your rating {r['user_rating']}/10"
    elif score is not None:
        if score < args.threshold:
            d, reason = TARGET_LOW, f"{score:.1f} < {args.threshold:g}"
        else:
            d, reason = KEEP_OK, f"{score:.1f}"
    elif r["junk"] and not args.no_junk_filter:
        d, reason = TARGET_JUNK, " + ".join(r["junk"]) + ", " + (r["note"] or "no rating")
    elif not r["identified"]:
        d = TARGET_UNIDENTIFIED if args.include_unidentified else KEEP_UNIDENTIFIED
        reason = "no metadata match"
    else:
        d = TARGET_UNRATED if args.include_unrated else KEEP_UNRATED
        reason = r["note"] or "no rating"
    r["decision"], r["reason"] = d, reason
    r["targeted"] = d in TARGET_CODES
    return r


def api_get(url, token, params=None, timeout=60):
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    response = requests.get(url, headers=headers, params=params, timeout=timeout)
    response.raise_for_status()
    return response.json()


def fetch_protected_ids(api_url, token, protect_collections=True, verbose=False):
    """Returns {rom_id: reason} for favorites (and every user collection if requested),
    or None if the collections could not be read (protections cannot be honoured)."""
    protected = {}
    try:
        collections = api_get(f"{api_url.rstrip('/')}/api/collections", token)
    except requests.exceptions.RequestException as e:
        print(f"[ERROR] Could not read collections ({e}).", file=sys.stderr)
        return None
    if isinstance(collections, dict):
        collections = collections.get("items") or []
    for col in collections:
        if not isinstance(col, dict):
            continue
        is_fav = col.get("is_favorite") or str(col.get("name", "")).lower() == "favourites"
        if not (is_fav or protect_collections):
            continue
        reason = "favorite" if is_fav else f"collection: {col.get('name')}"
        for rid in col.get("rom_ids") or []:
            if rid not in protected or is_fav:
                protected[rid] = reason
    if verbose:
        print(f"[DEBUG] {len(protected)} ROM(s) protected by favorites/collections")
    return protected


def fetch_roms(api_url, token, platform_id=None, limit=250, verbose=False):
    url = f"{api_url.rstrip('/')}/api/roms"
    offset = 0
    items_all = []
    print(f"Fetching ROMs for {'platform ID ' + str(platform_id) if platform_id else 'ALL platforms'}...")
    while True:
        params = {
            "limit": limit,
            "offset": offset,
            "with_provider_metadata": "true",
            "with_char_index": "false",
            "with_rom_id_index": "false",
            "with_files": "false",
        }
        if platform_id is not None:
            params["platform_ids"] = platform_id
        try:
            data = api_get(url, token, params=params)
        except requests.exceptions.RequestException as e:
            print(f"Error fetching data from API: {e}", file=sys.stderr)
            sys.exit(1)
        total = None
        if isinstance(data, list):
            items = data
        else:
            items = data.get("items") or []
            total = data.get("total")
        if verbose:
            print(f"[DEBUG] offset={offset}: {len(items)} items (total={total})")
        if not items:
            break
        items_all.extend(i for i in items if i.get("id") is not None)
        offset += len(items)
        if (total is not None and offset >= total) or len(items) < limit:
            break
    return items_all


def fmt_ratings(r):
    parts = [f"{k} {v:.0f}" for k, v in r["ratings"].items()]
    if "IGDB" in r["ratings"] and r["votes"]:
        parts = [p + (f" ({r['votes']}v)" if p.startswith("IGDB") else "") for p in parts]
    return ", ".join(parts)


def delete_roms_bulk(api_url, token, rom_ids, batch_size=100, delete_files=True):
    """Deletes ROMs in batches to avoid server timeouts."""
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    url = f"{api_url.rstrip('/')}/api/roms/delete"
    total_ids = len(rom_ids)
    n_batches = (total_ids - 1) // batch_size + 1
    print(f"\nDeleting {total_ids} ROMs in {n_batches} batch(es) of {batch_size}"
          f" ({'database + files' if delete_files else 'database only'})...")
    ok = True
    for i in range(0, total_ids, batch_size):
        batch = rom_ids[i:i + batch_size]
        print(f"  Batch {i // batch_size + 1}/{n_batches} ({len(batch)} ROMs)... ", end="", flush=True)
        payload = {"roms": batch, "delete_from_fs": batch if delete_files else []}
        try:
            response = requests.post(url, headers=headers, json=payload, timeout=120)
            if response.status_code in (200, 204):
                print("OK")
            else:
                print(f"FAILED (HTTP {response.status_code}): {response.text[:300]}", file=sys.stderr)
                ok = False
        except requests.exceptions.RequestException as e:
            print(f"FAILED: {e}", file=sys.stderr)
            ok = False
    return ok


def load_dotenv(filepath=".env"):
    if not os.path.exists(filepath):
        return
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))
    except Exception as e:
        print(f"Warning: Could not read .env file: {e}", file=sys.stderr)


def env_bool(name, default=False):
    val = os.environ.get(name)
    if val is None:
        return default
    return val.lower() in ("true", "1", "yes", "on")


def read_import_file(path):
    rom_ids, details = [], []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            part, _, comment = line.partition("#")
            try:
                rom_id = int(part.strip())
            except ValueError:
                continue
            if rom_id not in rom_ids:
                rom_ids.append(rom_id)
                details.append({"id": rom_id, "title": comment.strip() or f"ROM ID {rom_id}"})
    return rom_ids, details


def confirm(prompt):
    return input(prompt).lower().strip() in ("y", "yes")


def main():
    load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

    p = argparse.ArgumentParser(description="List and clean up low-rated ROMs from a RomM library.")
    p.add_argument("--url", default=os.environ.get("ROMM_API_URL"), help="Base URL of RomM (env ROMM_API_URL).")
    p.add_argument("--token", default=os.environ.get("ROMM_API_TOKEN"), help="Personal Access Token (env ROMM_API_TOKEN).")
    env_pid = os.environ.get("ROMM_PLATFORM_ID")
    p.add_argument("--platform-id", type=int, default=int(env_pid) if env_pid else None,
                   help="Only audit this platform ID. Default: all platforms.")
    p.add_argument("--threshold", type=float, default=float(os.environ.get("ROMM_THRESHOLD", 60.0)),
                   help="Score (0-100) under which a rated ROM is targeted. Default: 60.")
    p.add_argument("--min-votes", type=int, default=int(os.environ.get("ROMM_MIN_VOTES", 5)),
                   help="If IGDB is the only rating source, minimum IGDB vote count to trust it. Default: 5.")
    p.add_argument("--include-unrated", action="store_true", default=env_bool("ROMM_INCLUDE_UNRATED"),
                   help="Also target identified ROMs that have no (reliable) rating.")
    p.add_argument("--include-unidentified", action="store_true", default=env_bool("ROMM_INCLUDE_UNIDENTIFIED"),
                   help="Also target ROMs with no metadata match at all.")
    p.add_argument("--include-broken", action="store_true", default=env_bool("ROMM_INCLUDE_BROKEN"),
                   help="Also target broken entries whose file is missing on disk (env ROMM_INCLUDE_BROKEN).")
    env_top = os.environ.get("ROMM_KEEP_TOP")
    p.add_argument("--keep-top", type=int, default=int(env_top) if env_top else None,
                   help="Curate hard: keep only the N best-rated ROMs per platform "
                        "(score first, IGDB votes as tie-break); target the rest (env ROMM_KEEP_TOP).")
    p.add_argument("--no-dedupe", action="store_true",
                   help="Do not remove extra versions of the same game.")
    p.add_argument("--regions", default=os.environ.get("ROMM_REGIONS", DEFAULT_REGIONS),
                   help=f"Region preference when choosing the version kept for a region. Default: {DEFAULT_REGIONS}.")
    p.add_argument("--languages", default=os.environ.get("ROMM_LANGUAGES", DEFAULT_LANGUAGES),
                   help=f"Language preference (tie-breaker after region). Default: {DEFAULT_LANGUAGES}.")
    p.add_argument("--no-tag-filter", action="store_true",
                   help="Do not target demos, samples, kiosk, bad dumps [b], overdumps [o], trainers [t].")
    p.add_argument("--no-junk-filter", action="store_true",
                   help="Do not target unrated unlicensed / pirate / multicart ROMs.")
    p.add_argument("--no-protect-collections", action="store_true",
                   help="Only protect favorites, not ROMs in your other collections.")
    p.add_argument("--ignore-protection", action="store_true",
                   help="Disable every protection (favorites, collections, played, backlog...).")
    p.add_argument("--keep-files", action="store_true",
                   help="Remove ROMs from the RomM database only, leave files on disk.")
    p.add_argument("--delete", action="store_true", help="Delete targeted ROMs (after confirmation).")
    p.add_argument("--export-file", help="Write targeted ROM IDs (with details) to this file for review.")
    p.add_argument("--export-keep-file", help="Write the KEPT ROMs (grouped and ranked per platform) to this file.")
    p.add_argument("--import-file", help="Delete the ROM IDs listed in this file (after confirmation).")
    p.add_argument("--verbose", "-v", action="store_true", default=env_bool("ROMM_VERBOSE"),
                   help="Show the full audit table and per-ROM details.")
    args = p.parse_args()

    if not args.url or not args.token:
        print("Error: ROMM_API_URL and ROMM_API_TOKEN are required (.env, env vars or --url/--token).", file=sys.stderr)
        sys.exit(1)

    # --- IMPORT & DELETE ---
    if args.import_file:
        if not os.path.exists(args.import_file):
            print(f"Error: Import file not found: {args.import_file}", file=sys.stderr)
            sys.exit(1)
        rom_ids, details = read_import_file(args.import_file)
        if not rom_ids:
            print(f"No valid ROM IDs found in {args.import_file}")
            sys.exit(0)
        print(f"\nLoaded {len(rom_ids)} ROM IDs from {args.import_file}:")
        for d in details[:10]:
            print(f" - {d['id']}: {d['title']}")
        if len(rom_ids) > 10:
            print(f" ... and {len(rom_ids) - 10} more.")
        if not confirm(f"\nWARNING: delete these {len(rom_ids)} ROMs from RomM"
                       f"{'' if args.keep_files else ' AND from disk'}? [y/N]: "):
            print("Deletion cancelled.")
            sys.exit(0)
        ok = delete_roms_bulk(args.url, args.token, rom_ids, delete_files=not args.keep_files)
        print("SUCCESS: ROMs deleted." if ok else "FAILED: some batches failed.")
        sys.exit(0 if ok else 1)

    # --- AUDIT ---
    protected_ids = {}
    if not args.ignore_protection:
        protected_ids = fetch_protected_ids(
            args.url, args.token, protect_collections=not args.no_protect_collections, verbose=args.verbose)
        if protected_ids is None:
            print("Aborting: favorites/collections could not be verified, so nothing would be protected.\n"
                  "Fix the connection, or re-run with --ignore-protection if you accept that risk.", file=sys.stderr)
            sys.exit(1)
    items = fetch_roms(args.url, args.token, platform_id=args.platform_id, verbose=args.verbose)
    if not items:
        print("\nNo ROMs found.")
        sys.exit(0)

    results = [analyze_rom(item, args, protected_ids) for item in items]
    # Pre-pass: which ROMs would be targeted on their own merits (ignoring dedupe)?
    # Duplicate keepers are chosen among these so a game is never wiped out while
    # the report claims one version was kept.
    for r in results:
        decide(r, args, skip_dup=True)
        r["pre_targeted"] = r["targeted"]
    n_groups = 0 if args.no_dedupe else mark_duplicates(results, args)
    for r in results:
        decide(r, args)

    # Top-N curation: among everything still kept, each platform retains only its
    # N best ROMs (score desc, IGDB votes as popularity tie-break). Unrated and
    # unidentified rank last, so they only survive on small platforms.
    if args.keep_top is not None:
        by_platform = defaultdict(list)
        for r in results:
            if not r["targeted"] and not r["protected"]:
                by_platform[r["platform"]].append(r)
        n_cut = 0
        for plat, cands in by_platform.items():
            cands.sort(key=lambda r: (-(r["score"] if r["score"] is not None else -1.0),
                                      -r["votes"], r["title"].lower()))
            for i, r in enumerate(cands):
                if i >= args.keep_top:
                    r["decision"] = TARGET_NOT_TOP
                    r["targeted"] = True
                    rank_note = "no rating" if r["score"] is None else f"{r['score']:.1f}"
                    r["reason"] = f"rank {i + 1} on platform, top {args.keep_top} kept ({rank_note})"
                    n_cut += 1
        print(f"(top-{args.keep_top} per platform: {n_cut} ROM(s) cut)")

    def fmt(v):
        return "N/A" if v is None else f"{v:.1f}"

    if len(results) <= 100 or args.verbose:
        print("\n" + "=" * 130)
        print(f" {'ID':<7} | {'Platform':<14} | {'Title':<40} | {'Score':<5} | {'Decision':<17} | Sources / reason")
        print("=" * 130)
        for r in sorted(results, key=lambda r: (r["platform"], r["title"].lower())):
            title = r["title"] if len(r["title"]) <= 40 else r["title"][:37] + "..."
            plat = r["platform"][:14]
            print(f" {r['id']:<7} | {plat:<14} | {title:<40} | {fmt(r['score']):<5} | {r['decision']:<17} | "
                  f"{fmt_ratings(r) or '-'} — {r['reason']}")
        print("=" * 130)

    counts = Counter(r["decision"] for r in results)
    targeted = [r for r in results if r["targeted"]]
    print(f"\nAudited {len(results)} ROMs (threshold {args.threshold:g}, min IGDB votes {args.min_votes}):")
    if not args.no_dedupe:
        print(f"  ({n_groups} game(s) found in several versions)")
    labels = [
        (TARGET_DUP, "targeted  - extra version of a game (one version kept)"),
        (TARGET_BAD, "targeted  - demo / sample / bad dump / trainer"),
        (TARGET_BROKEN, "targeted  - broken entry (file missing on disk)"),
        (TARGET_JUNK, "targeted  - unlicensed / pirate / multicart with no rating"),
        (TARGET_LOW, "targeted  - rating below threshold"),
        (TARGET_USER, "targeted  - your own rating below threshold"),
        (TARGET_UNRATED, "targeted  - no reliable rating"),
        (TARGET_UNIDENTIFIED, "targeted  - unidentified"),
        (TARGET_NOT_TOP, "targeted  - not in the top N of its platform"),
        (KEEP_OK, "kept      - rating OK"),
        (KEEP_USER, "kept      - your own rating OK"),
        (KEEP_PROTECTED, "kept      - protected (favorite/collection/played/backlog)"),
        (KEEP_UNRATED, "kept      - no reliable rating (use --include-unrated)"),
        (KEEP_UNIDENTIFIED, "kept      - unidentified (use --include-unidentified)"),
    ]
    for code, label in labels:
        if counts.get(code):
            print(f"  {counts[code]:>6}  {label}")
    print(f"  => {len(targeted)} ROM(s) targeted")

    if targeted:
        per_platform = Counter(r["platform"] for r in targeted)
        print("\nTargeted per platform: " + ", ".join(f"{k}: {v}" for k, v in per_platform.most_common()))

    if args.export_keep_file:
        try:
            kept_by_platform = defaultdict(list)
            for r in results:
                if not r["targeted"]:
                    kept_by_platform[r["platform"]].append(r)
            with open(args.export_keep_file, "w", encoding="utf-8") as fh:
                fh.write(f"# ROMs KEPT after cleanup"
                         f"{f' (top {args.keep_top} per platform)' if args.keep_top is not None else ''}\n")
                fh.write("# Format: rank. score — file name (#rom id)\n")
                for plat in sorted(kept_by_platform):
                    cands = kept_by_platform[plat]
                    cands.sort(key=lambda r: (-(r["score"] if r["score"] is not None else -1.0),
                                              -r["votes"], r["title"].lower()))
                    fh.write(f"\n# ===== {plat} ({len(cands)} kept) =====\n")
                    for i, r in enumerate(cands, 1):
                        score = f"{r['score']:.1f}" if r["score"] is not None else "unrated"
                        prot = f"  [PROTECTED: {r['protected']}]" if r["protected"] else ""
                        fh.write(f"{i:>4}. {score:>7} — {r['fs_name'] or r['title']} (#{r['id']}){prot}\n")
            n_kept = sum(len(v) for v in kept_by_platform.values())
            print(f"\n[INFO] Kept list ({n_kept} ROMs) written to: {args.export_keep_file}")
        except OSError as e:
            print(f"Error writing keep list: {e}", file=sys.stderr)
            sys.exit(1)

    if args.export_file:
        try:
            with open(args.export_file, "w", encoding="utf-8") as f:
                f.write(f"# ROMs targeted for cleanup (threshold {args.threshold:g}, min IGDB votes {args.min_votes},"
                        f" unrated {'included' if args.include_unrated else 'excluded'},"
                        f" dedupe {'off' if args.no_dedupe else 'on: ' + args.regions}"
                        f"{', top ' + str(args.keep_top) + ' per platform' if args.keep_top is not None else ''})\n")
                f.write("# Format: ID # [Platform] file name — score (sources) — reason\n")
                f.write("# Delete or comment out (#) a line to keep that game.\n")
                order = {code: i for i, (code, _) in enumerate(labels)}
                current = None
                for r in sorted(targeted, key=lambda r: (r["platform"], order.get(r["decision"], 99),
                                                         r["title"].lower(), r["fs_name"])):
                    section = (r["platform"], r["decision"])
                    if section != current:
                        if r["platform"] != (current or ("",))[0]:
                            f.write(f"\n# ===== {r['platform']} =====\n")
                        current = section
                        f.write(f"\n# --- {dict(labels)[r['decision']].split('- ', 1)[1]} ---\n")
                    src = fmt_ratings(r)
                    shown = r["fs_name"] or r["title"]
                    f.write(f"{r['id']} # [{r['platform']}] {shown} — {fmt(r['score'])}"
                            f"{' (' + src + ')' if src else ''} — {r['reason']}\n")
            print(f"\n[INFO] Exported {len(targeted)} ROM IDs to: {args.export_file}")
            sys.exit(0)
        except OSError as e:
            print(f"Error exporting file: {e}", file=sys.stderr)
            sys.exit(1)

    if not args.delete:
        print("\n[DRY-RUN] Nothing was deleted. Use --export-file to review, or --delete to delete now.")
        sys.exit(0)

    if not targeted:
        sys.exit(0)
    if not confirm(f"\nWARNING: delete these {len(targeted)} ROMs from RomM"
                   f"{'' if args.keep_files else ' AND from disk'}? [y/N]: "):
        print("Deletion cancelled.")
        sys.exit(0)
    ok = delete_roms_bulk(args.url, args.token, [r["id"] for r in targeted], delete_files=not args.keep_files)
    print("SUCCESS: ROMs deleted." if ok else "FAILED: some batches failed.")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
