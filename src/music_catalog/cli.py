import argparse
import json
import sqlite3
import sys

from .identity import match_observations, normalize_observation
from .io import read_json, write_json
from .store import Catalog


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Canonical identities and evidence-aware music metadata matching"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    normal = commands.add_parser("normalize")
    normal.add_argument("input")
    normal.add_argument("-o", "--output")
    match = commands.add_parser("match")
    match.add_argument("left")
    match.add_argument("right")
    match.add_argument("-o", "--output")
    ingest = commands.add_parser("import")
    ingest.add_argument("--database", required=True)
    ingest.add_argument("--input", required=True)
    ingest.add_argument("--infer-matches", action="store_true")
    export = commands.add_parser("export")
    export.add_argument("--database", required=True)
    export.add_argument("--output")
    args = parser.parse_args(argv)
    try:
        if args.command == "normalize":
            result = normalize_observation(read_json(args.input))
        elif args.command == "match":
            result = match_observations(read_json(args.left), read_json(args.right))
        elif args.command == "import":
            result = Catalog(args.database).import_collection(
                read_json(args.input), infer_matches=args.infer_matches
            )
        else:
            result = Catalog(args.database).export_recordings()
        write_json(result, getattr(args, "output", None))
        return 0
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error, json.JSONDecodeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
