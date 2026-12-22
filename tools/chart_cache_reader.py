#!/usr/bin/env python3
"""Read-only decoder for Animal Jam (Play Wild) ChartCache SQLite databases.

Opens databases with SQLite URI mode=ro&immutable=1 so no journal, -wal, or -shm
files are created or modified in the game's ChartCache folder.

Cell format (verified on Play Wild builds in 2025-2026):
  - Table schema: (data TEXT, id INTEGER PRIMARY KEY AUTOINCREMENT, defId TEXT)
  - DBSettings has row defId='encrypted', data='true' when cells are obfuscated.
  - defId cell: base64( bytes XOR repeating key b"key_id" ) -> ASCII decimal DefID
    (header row id=1 decrypts to defId "-100" and data header CSV "DefID,...").
  - data cell: base64( bytes XOR repeating key ("key_" + defId_plaintext) ) -> UTF-8 CSV record.

Examples:
  python3 tools/chart_cache_reader.py --list-tables
  python3 tools/chart_cache_reader.py --table LocalizationChart --filter PatchNames
  python3 tools/chart_cache_reader.py --table BundleIDChart --filter MusicSequencer --format csv
"""

import argparse
import base64
import csv
import glob
import io
import json
import os
import pathlib
import sqlite3
import sys

DEFAULT_MAC_CHART_DIR = os.path.expanduser("~/Library/Application Support/com.WildWorks.AnimalJam/ChartCache")
DEFAULT_WIN_CHART_DIR = os.path.expanduser("~/AppData/LocalLow/WildWorks/Animal Jam/ChartCache")


def xor_key_bytes(raw, key_bytes):
    n = len(key_bytes)
    if n == 0:
        raise ValueError("empty XOR key")
    return bytes(b ^ key_bytes[i % n] for i, b in enumerate(raw))


def dec_def_id(b64_text):
    return xor_key_bytes(base64.b64decode(b64_text), b"key_id").decode("utf-8")


def dec_data(b64_text, def_id_plain):
    return xor_key_bytes(base64.b64decode(b64_text), ("key_" + def_id_plain).encode("utf-8")).decode("utf-8")


def open_ro(db_path):
    uri = pathlib.Path(os.path.abspath(db_path)).as_uri() + "?mode=ro&immutable=1"
    return sqlite3.connect(uri, uri=True)


def list_tables_in_db(db_path):
    con = open_ro(db_path)
    try:
        return sorted(
            r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")
            if r[0] != "sqlite_sequence"
        )
    finally:
        con.close()


def is_db_encrypted(con):
    try:
        row = con.execute('SELECT data FROM DBSettings WHERE defId = "encrypted" LIMIT 1').fetchone()
    except sqlite3.Error:
        return True
    if row is None:
        return True
    return str(row[0]).strip().lower() == "true"


def table_count(db_path, table):
    con = open_ro(db_path)
    try:
        return con.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
    finally:
        con.close()


def find_dbs_for_table(chart_dir, table):
    """Return all .db files in chart_dir containing `table`, newest mtime first."""
    matches = []
    for p in glob.glob(os.path.join(chart_dir, "*.db")):
        try:
            con = open_ro(p)
            try:
                has = con.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name=? LIMIT 1", (table,)
                ).fetchone()
            finally:
                con.close()
            if has:
                matches.append(p)
        except sqlite3.Error:
            continue
    matches.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    return matches


def iter_chart_rows(db_path, table, strict=False):
    """Yield (def_id_plain, parsed_csv_fields, header_list_or_None) for each row.

    Header row (first field 'DefID'/'DefId' or decrypted defId '-100') is skipped.
    Unencrypted databases are read directly. Malformed encrypted rows are skipped
    with a stderr warning unless strict=True.
    """
    con = open_ro(db_path)
    try:
        encrypted = is_db_encrypted(con)
        cur = con.execute(f'SELECT data, defId, id FROM "{table}" ORDER BY id')
        header = None
        skipped = 0
        for data_val, did_val, row_id in cur:
            if not encrypted:
                txt = data_val
                dpi = str(did_val) if did_val is not None else ""
            else:
                try:
                    dpi = dec_def_id(did_val)
                    txt = dec_data(data_val, dpi)
                except Exception as e:
                    skipped += 1
                    if strict:
                        raise
                    print(f"warning: skipping undecodable row id={row_id}: {e}", file=sys.stderr)
                    continue
            try:
                rdr = csv.reader(io.StringIO(txt, newline=""))
                parsed = next(rdr, None)
            except csv.Error as e:
                skipped += 1
                if strict:
                    raise
                print(f"warning: skipping bad CSV row id={row_id}: {e}", file=sys.stderr)
                continue
            if parsed is None:
                continue
            if parsed and parsed[0] in ("DefID", "DefId") or dpi == "-100":
                if header is None:
                    header = parsed
                continue
            yield dpi, parsed, header
        if skipped:
            print(f"note: skipped {skipped} row(s) in {os.path.basename(db_path)}:{table}", file=sys.stderr)
    finally:
        con.close()


def rows_as_dicts(db_path, table, strict=False):
    header = None
    for dpi, parsed, h in iter_chart_rows(db_path, table, strict=strict):
        if header is None and h is not None:
            header = h
        cols = header if header is not None and len(header) == len(parsed) else [f"col_{i}" for i in range(len(parsed))]
        d = {name: val for name, val in zip(cols, parsed)}
        d["_defId_cell"] = dpi
        yield d


def default_chart_dir():
    for cand in (DEFAULT_MAC_CHART_DIR, DEFAULT_WIN_CHART_DIR):
        if os.path.isdir(cand):
            return cand
    return DEFAULT_MAC_CHART_DIR


def cmd_list_tables(args):
    out = []
    by_group = {}
    for p in glob.glob(os.path.join(args.chart_dir, "*.db")):
        base = os.path.basename(p)
        group = base.split(".")[0] if "." in base else base
        by_group.setdefault(group, []).append(p)
    for group in sorted(by_group):
        paths = sorted(by_group[group], key=os.path.getmtime, reverse=True)
        newest = paths[0]
        tables = []
        for t in list_tables_in_db(newest):
            try:
                cnt = table_count(newest, t)
            except sqlite3.Error:
                cnt = None
            tables.append({"table": t, "rows": cnt})
        out.append({
            "group": group,
            "db_files_in_cache": len(paths),
            "newest_db": os.path.basename(newest),
            "newest_mtime": int(os.path.getmtime(newest)),
            "tables": tables,
        })
    print(json.dumps(out, indent=2))


def cmd_dump_table(args):
    if args.db:
        db_paths = [args.db]
    else:
        db_paths = find_dbs_for_table(args.chart_dir, args.table)
        if not db_paths:
            print(f"error: no .db containing table {args.table!r} found in {args.chart_dir}", file=sys.stderr)
            return 2

    if args.all_snapshots:
        # Merge across all snapshots, newest wins per decrypted defId / DefID column value.
        by_key = {}
        for db_path in db_paths:
            for row in rows_as_dicts(db_path, args.table, strict=args.strict):
                key = row.get("DefID") or row.get("DefId") or row["_defId_cell"]
                if key not in by_key:
                    by_key[key] = row
        rows = list(by_key.values())
    else:
        rows = list(rows_as_dicts(db_paths[0], args.table, strict=args.strict))

    print(f"source db: {db_paths[0] if not args.all_snapshots else str(len(db_paths)) + ' snapshots'}", file=sys.stderr)
    if args.filter:
        needle = args.filter.lower()
        filtered = []
        for r in rows:
            if any(needle in str(v).lower() for v in r.values()):
                filtered.append(r)
        rows = filtered
    if args.limit and args.limit > 0:
        rows = rows[: args.limit]

    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="") as f:
            _write_rows(f, rows, args.format)
    else:
        _write_rows(sys.stdout, rows, args.format)
    return 0


def _write_rows(f, rows, fmt):
    if fmt == "json":
        json.dump(rows, f, indent=2, ensure_ascii=False)
        f.write("\n")
    else:
        if not rows:
            return
        fieldnames = []
        for r in rows:
            for k in r.keys():
                if k not in fieldnames:
                    fieldnames.append(k)
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(rows)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--chart-dir", default=default_chart_dir(), help="ChartCache folder (auto-detected by default)")
    ap.add_argument("--list-tables", action="store_true", help="list chart groups, newest DB per group, and table row counts")
    ap.add_argument("--table", help="table to dump (newest DB containing this table is chosen automatically)")
    ap.add_argument("--db", help="specific .db file to read instead of auto-selecting by table")
    ap.add_argument("--all-snapshots", action="store_true", help="merge rows from all cached snapshots of the table (newest wins by DefID)")
    ap.add_argument("--filter", help="case-insensitive substring filter across all field values")
    ap.add_argument("--limit", type=int, default=0, help="maximum rows to output (0 = all)")
    ap.add_argument("--format", choices=["json", "csv"], default="json")
    ap.add_argument("--out", help="output file path (default stdout)")
    ap.add_argument("--strict", action="store_true", help="raise on decode/CSV errors instead of skipping with a warning")
    args = ap.parse_args()

    if not os.path.isdir(args.chart_dir):
        print(f"error: chart dir not found: {args.chart_dir} (pass --chart-dir)", file=sys.stderr)
        return 2
    if args.list_tables:
        cmd_list_tables(args)
        return 0
    if not args.table:
        ap.error("pass --list-tables or --table NAME")
    return cmd_dump_table(args)


if __name__ == "__main__":
    sys.exit(main())
