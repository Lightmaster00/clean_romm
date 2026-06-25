#!/usr/bin/env python3
import os
import sys
import argparse
import json

# Try to import requests, print a friendly tip if missing
try:
    import requests
except ImportError:
    print("Error: The 'requests' library is required to run this script.", file=sys.stderr)
    print("Please install it running: pip install requests", file=sys.stderr)
    sys.exit(1)

def extract_name(item):
    """
    Extracts the name or title of the ROM item.
    """
    for key in ['name', 'title', 'rom_name']:
        if item.get(key):
            return item.get(key)
            
    metadata = item.get('metadata')
    if isinstance(metadata, dict):
        for key in ['name', 'title']:
            if metadata.get(key):
                return metadata.get(key)
                
    return f"ROM ID: {item.get('id')}"

def extract_all_ratings(item, verbose=False):
    """
    Extracts all available rating scores from a ROM item.
    Returns a dict with keys: 'igdb', 'screenscraper', 'root', 'generic', 'selected'.
    """
    def to_float(val):
        if val is not None:
            try:
                return float(val)
            except (ValueError, TypeError):
                pass
        return None

    rom_id = item.get('id')
    name = extract_name(item)

    ratings = {
        'igdb': None,
        'screenscraper': None,
        'root': None,
        'generic': None,
        'selected': None
    }

    if verbose:
        print(f"[DEBUG] ROM #{rom_id} ('{name}'): extracting ratings...")

    # 1. IGDB rating (igdb_metadata)
    igdb_metadata = item.get('igdb_metadata')
    if isinstance(igdb_metadata, dict):
        for key in ['total_rating', 'aggregated_rating', 'rating', 'rating_value', 'score']:
            parsed = to_float(igdb_metadata.get(key))
            if parsed is not None:
                ratings['igdb'] = parsed
                break

    if verbose and ratings['igdb'] is not None:
        print(f"  - IGDB rating found: {ratings['igdb']}")

    # 2. ScreenScraper rating (ss_metadata)
    # Note: ss_score is on a 0-20 scale on screenscraper.fr, so we multiply by 5 to scale it to 100.
    ss_metadata = item.get('ss_metadata')
    if isinstance(ss_metadata, dict):
        for key in ['ss_score', 'rating', 'total_rating', 'score', 'critic_score', 'aggregated_rating']:
            parsed = to_float(ss_metadata.get(key))
            if parsed is not None:
                if key == 'ss_score':
                    ratings['screenscraper'] = parsed * 5.0
                else:
                    ratings['screenscraper'] = parsed
                break

    if verbose and ratings['screenscraper'] is not None:
        print(f"  - ScreenScraper rating found: {ratings['screenscraper']}")

    # 3. Root rating
    ratings['root'] = to_float(item.get('rating'))
    if verbose and ratings['root'] is not None:
        print(f"  - Root rating found: {ratings['root']}")

    # 4. Generic metadata (metadatum / metadata)
    # Check metadatum first (contains average_rating)
    metadatum = item.get('metadatum')
    if isinstance(metadatum, dict):
        parsed = to_float(metadatum.get('average_rating'))
        if parsed is not None:
            ratings['generic'] = parsed

    if ratings['generic'] is None:
        metadata = item.get('metadata')
        if isinstance(metadata, dict):
            for key in ['rating', 'total_rating', 'rating_value', 'score', 'critic_score']:
                parsed = to_float(metadata.get(key))
                if parsed is not None:
                    ratings['generic'] = parsed
                    break

    if verbose and ratings['generic'] is not None:
        print(f"  - Generic metadata rating found: {ratings['generic']}")

    # 5. Determine selected rating (arithmetic mean of all valid non-zero ratings)
    valid_ratings = []
    if ratings['igdb'] is not None and ratings['igdb'] != 0:
        valid_ratings.append(ratings['igdb'])
    if ratings['screenscraper'] is not None and ratings['screenscraper'] != 0:
        valid_ratings.append(ratings['screenscraper'])
    if ratings['root'] is not None and ratings['root'] != 0:
        valid_ratings.append(ratings['root'])
    if ratings['generic'] is not None and ratings['generic'] != 0:
        # Avoid duplicate values if generic is exactly equal to one we already have
        if ratings['generic'] not in valid_ratings:
            valid_ratings.append(ratings['generic'])

    if valid_ratings:
        ratings['selected'] = sum(valid_ratings) / len(valid_ratings)
        if verbose:
            print(f"  => Calculated average rating: {ratings['selected']:.2f} (from {len(valid_ratings)} source(s): {valid_ratings})")
    else:
        ratings['selected'] = 0.0
        if verbose:
            print("  => No valid ratings found. Selected rating: 0.0")

    return ratings

def fetch_roms_ratings(api_url, token, platform_id=None, threshold=60.0, limit=250, verbose=False):
    """
    Fetches ROMs (optionally filtered by platform), extracts their ratings,
    and returns them along with their inclusion/exclusion status.
    """
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json"
    }
    
    url = f"{api_url.rstrip('/')}/api/roms"
    offset = 0
    roms_data = []
    
    if platform_id is not None:
        print(f"Fetching ROMs for platform ID: {platform_id}...")
    else:
        print("Fetching ROMs for ALL platforms...")
    
    while True:
        params = {
            "limit": limit,
            "offset": offset
        }
        if platform_id is not None:
            params["platform_id"] = platform_id
        
        if verbose:
            print(f"[DEBUG] Calling GET {url} with params: {params}")
            
        try:
            response = requests.get(url, headers=headers, params=params, timeout=30)
            response.raise_for_status()
        except requests.exceptions.RequestException as e:
            print(f"Error fetching data from API: {e}", file=sys.stderr)
            sys.exit(1)
            
        data = response.json()
        
        items = []
        total = None
        
        if isinstance(data, list):
            items = data
        elif isinstance(data, dict):
            items = data.get('items') or data.get('results') or data.get('data') or []
            total = data.get('total')
            
        if verbose:
            print(f"[DEBUG] Fetched {len(items)} items in this batch. Total items in DB: {total}")
            
        if not items:
            break
            
        for item in items:
            rom_id = item.get('id')
            if rom_id is None:
                continue
                
            ratings = extract_all_ratings(item, verbose=verbose)
            name = extract_name(item)
            
            selected = ratings['selected']
            
            # Determine status
            if selected is None or selected == 0:
                status = "Targeted (No Rating)"
            elif selected < threshold:
                status = "Targeted"
            else:
                status = "Excluded (Ok)"
                
            if verbose:
                print(f"  => STATUS: {status}\n")
                
            roms_data.append({
                'id': rom_id,
                'title': name,
                'igdb': ratings['igdb'],
                'screenscraper': ratings['screenscraper'],
                'root': ratings['root'] if ratings['root'] is not None else ratings['generic'],
                'selected': selected,
                'status': status
            })
        
        offset += len(items)
        
        if total is not None and offset >= total:
            break
            
        if len(items) < limit:
            break
            
    return roms_data

def delete_roms_bulk(api_url, token, rom_ids, batch_size=100):
    """
    Sends POST requests to bulk delete ROMs in smaller batches to avoid server timeouts.
    Prints verbose request/response details by default.
    """
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Accept": "application/json"
    }
    url = f"{api_url.rstrip('/')}/api/roms/delete"
    
    total_ids = len(rom_ids)
    print(f"\nDividing deletion into batches of {batch_size} (total: {total_ids} ROMs)...")
    
    overall_success = True
    
    for i in range(0, total_ids, batch_size):
        batch = rom_ids[i:i+batch_size]
        print(f"\n[VERBOSE] Preparing batch {i // batch_size + 1} of {(total_ids - 1) // batch_size + 1}")
        print(f"  -> ROM IDs to delete: {batch}")
        print(f"  -> Sending POST {url}... ", end="", flush=True)
        
        payload = {
            "roms": batch,
            "delete_from_fs": batch
        }
        
        try:
            response = requests.post(url, headers=headers, json=payload, timeout=60)
            if response.status_code in [200, 204]:
                print("SUCCESS")
                try:
                    res_data = response.json()
                    print(f"  -> Response: {res_data}")
                except Exception:
                    print(f"  -> Response status: {response.status_code} (No JSON body)")
            else:
                print("FAILED")
                print(f"  -> Error: API status code {response.status_code}", file=sys.stderr)
                try:
                    print(f"  -> Response: {response.text}", file=sys.stderr)
                except Exception:
                    pass
                overall_success = False
        except requests.exceptions.RequestException as e:
            print("FAILED")
            print(f"  -> Connection error: {e}", file=sys.stderr)
            overall_success = False
            
    return overall_success, None

def load_dotenv(filepath=".env"):
    """
    Manually parses a simple .env file and adds keys to os.environ.
    """
    if os.path.exists(filepath):
        try:
            with open(filepath, 'r', encoding='utf-8') as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith('#'):
                        continue
                    if '=' in line:
                        key, val = line.split('=', 1)
                        key = key.strip()
                        val = val.strip().strip('"').strip("'")
                        os.environ[key] = val
        except Exception as e:
            print(f"Warning: Could not read .env file: {e}", file=sys.stderr)

def main():
    # Load environment variables from .env file if it exists
    load_dotenv()

    parser = argparse.ArgumentParser(
        description="List and clean up low-rated ROMs from RomM library."
    )
    parser.add_index = False # Avoid argparse issues
    
    parser.add_argument(
        "--url", 
        default=os.environ.get("ROMM_API_URL"),
        help="Base URL of RomM (e.g. http://192.168.1.100:8080). Can also be set via ROMM_API_URL env var."
    )
    parser.add_argument(
        "--token", 
        default=os.environ.get("ROMM_API_TOKEN"),
        help="Personal Access Token (Bearer Token). Can also be set via ROMM_API_TOKEN env var."
    )
    env_platform_id = os.environ.get("ROMM_PLATFORM_ID")
    default_platform = int(env_platform_id) if env_platform_id else None
    parser.add_argument(
        "--platform-id", 
        type=int, 
        default=default_platform, 
        help="Target platform ID. If not specified, fetches all games across all platforms."
    )
    parser.add_argument(
        "--threshold", 
        type=float, 
        default=float(os.environ.get("ROMM_THRESHOLD", 60.0)), 
        help="Critical score threshold (under which ROMs are selected). Default: 60.0."
    )
    parser.add_argument(
        "--delete", 
        action="store_true", 
        help="Execute deletion of targeted ROMs instead of simulation/dry-run."
    )
    parser.add_argument(
        "--export-file",
        help="Filepath to export targeted ROM IDs (with titles) for review."
    )
    parser.add_argument(
        "--import-file",
        help="Filepath containing ROM IDs (one per line, comments allowed after #) to delete."
    )
    
    # Read ROMM_VERBOSE from env
    env_verbose = os.environ.get("ROMM_VERBOSE", "").lower() in ["true", "1", "yes", "on"]
    parser.add_argument(
        "--verbose", "-v",
        action="store_true",
        default=env_verbose,
        help="Enable verbose output to show checking details and filtering."
    )
    
    args = parser.parse_args()
    
    # Validate requirements
    if not args.url:
        print("Error: RomM API URL is required. Use --url, set ROMM_API_URL env var, or configure it in your .env file.", file=sys.stderr)
        sys.exit(1)
    if not args.token:
        print("Error: Personal Access Token is required. Use --token, set ROMM_API_TOKEN env var, or configure it in your .env file.", file=sys.stderr)
        sys.exit(1)
        
    # --- METHOD 2: IMPORT & DELETE ---
    if args.import_file:
        if not os.path.exists(args.import_file):
            print(f"Error: Import file not found: {args.import_file}", file=sys.stderr)
            sys.exit(1)
            
        rom_ids = []
        import_details = []
        try:
            with open(args.import_file, 'r', encoding='utf-8') as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith('#'):
                        continue
                    # Strip comments starting with #
                    part = line.split('#')[0].strip()
                    if part:
                        try:
                            rom_id = int(part)
                            rom_ids.append(rom_id)
                            # Extract title if present after #
                            title = line.split('#', 1)[1].strip() if '#' in line else f"ROM ID {rom_id}"
                            import_details.append({'id': rom_id, 'title': title})
                        except ValueError:
                            pass
        except Exception as e:
            print(f"Error reading import file: {e}", file=sys.stderr)
            sys.exit(1)
            
        if not rom_ids:
            print(f"No valid ROM IDs found in import file: {args.import_file}")
            sys.exit(0)
            
        print(f"\nLoaded {len(rom_ids)} ROM IDs from {args.import_file}:")
        for item in import_details[:10]:
            print(f" - {item['id']}: {item['title']}")
        if len(rom_ids) > 10:
            print(f" ... and {len(rom_ids) - 10} more.")
            
        confirm = input(f"\nWARNING: Are you sure you want to bulk delete these {len(rom_ids)} ROMs from RomM? [y/N]: ")
        if confirm.lower().strip() not in ['y', 'yes']:
            print("Deletion cancelled by user.")
            sys.exit(0)
            
        print(f"\nStarting bulk deletion of {len(rom_ids)} ROMs...")
        success, res = delete_roms_bulk(args.url, args.token, rom_ids)
        if success:
            print("SUCCESS: ROMs deleted successfully.")
            if isinstance(res, dict):
                print(f"Details: {res}")
        else:
            print("FAILED: Bulk deletion failed.")
        sys.exit(0)

    # --- METHOD 1: FETCH & AUDIT/EXPORT ---
    all_roms = fetch_roms_ratings(
        api_url=args.url,
        token=args.token,
        platform_id=args.platform_id,
        threshold=args.threshold,
        verbose=args.verbose
    )
    
    if not all_roms:
        print("\nNo ROMs found for the specified platform.")
        sys.exit(0)
        
    def fmt(val):
        if val is None:
            return "N/A"
        return f"{val:.1f}"

    # Print the full library audit only if <= 100 items or verbose
    if len(all_roms) <= 100 or args.verbose:
        print("\n" + "=" * 115)
        print(f" {'ROM ID':<8} | {'Title':<45} | {'IGDB':<6} | {'ScreenScraper':<13} | {'Fallback':<8} | {'Selected':<8} | {'Status':<15}")
        print("=" * 115)
        for rom in all_roms:
            title_capped = rom['title']
            if len(title_capped) > 45:
                title_capped = title_capped[:42] + "..."
            print(f" {rom['id']:<8} | {title_capped:<45} | {fmt(rom['igdb']):<6} | {fmt(rom['screenscraper']):<13} | {fmt(rom['root']):<8} | {fmt(rom['selected']):<8} | {rom['status']:<15}")
        print("=" * 115)
    else:
        print(f"\n[INFO] Audited {len(all_roms)} total ROMs successfully. (Table printing skipped to avoid flooding the terminal; use --verbose to show the full list)")

    targeted_roms = [rom for rom in all_roms if rom['status'].startswith("Targeted")]
    print(f"\nSummary: Found {len(all_roms)} total ROMs. {len(targeted_roms)} are targeted for cleanup (rating < {args.threshold} or no rating).")
    
    # Export if requested
    if args.export_file:
        try:
            with open(args.export_file, 'w', encoding='utf-8') as f:
                f.write("# ROMs targeted for cleanup (rating < threshold or no rating)\n")
                f.write("# Format: ID # Title (Global Rating)\n")
                f.write("# You can delete or comment lines to keep specific games.\n")
                for rom in targeted_roms:
                    rating_str = f"({rom['selected']:.1f})" if (rom['selected'] is not None and rom['selected'] != 0) else "(No Rating)"
                    f.write(f"{rom['id']} # {rom['title']} {rating_str}\n")
            print(f"\n[INFO] Exported {len(targeted_roms)} ROM IDs to: {args.export_file}")
            sys.exit(0)
        except Exception as e:
            print(f"Error exporting file: {e}", file=sys.stderr)
            sys.exit(1)

    if not args.delete:
        print("\n[DRY-RUN / SIMULATION] No files were deleted.")
        print("To delete these files, run the command again with the '--delete' flag or use '--export-file'.")
        sys.exit(0)
        
    # Phase 2 Action (direct delete without import)
    confirm = input(f"\nWARNING: Are you sure you want to delete these {len(targeted_roms)} ROMs from RomM? [y/N]: ")
    if confirm.lower().strip() not in ['y', 'yes']:
        print("Deletion cancelled by user.")
        sys.exit(0)
        
    print(f"\nStarting bulk deletion of {len(targeted_roms)} ROMs...")
    rom_ids = [rom['id'] for rom in targeted_roms]
    success, res = delete_roms_bulk(args.url, args.token, rom_ids)
    if success:
        print("SUCCESS: ROMs deleted successfully.")
        if isinstance(res, dict):
            print(f"Details: {res}")
    else:
        print("FAILED: Bulk deletion failed.")

if __name__ == "__main__":
    main()
