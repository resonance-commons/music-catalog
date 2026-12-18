"""Private SQLite canonical identities and auditable provider links."""

import json
import os
import sqlite3
import uuid
from pathlib import Path

from .identity import candidate_title_key, match_observations, normalize_observation


class Catalog:
    def __init__(self, path):
        self.path = Path(path)
        try:
            descriptor = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(descriptor)
        with self.connect() as c:
            app_id = c.execute("PRAGMA application_id").fetchone()[0]
            tables = c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            if app_id not in (0, 0x52434341) or (app_id == 0 and tables):
                raise ValueError("Database is not a music-catalog database")
            if c.execute("PRAGMA user_version").fetchone()[0] not in (0, 1):
                raise ValueError("Unsupported music-catalog database schema version")
            c.execute("PRAGMA application_id=1380139841")
            c.executescript("""
                CREATE TABLE IF NOT EXISTS recordings(id TEXT PRIMARY KEY, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS observations(provider TEXT, provider_id TEXT, recording_id TEXT,
                    data TEXT NOT NULL, evidence TEXT NOT NULL, PRIMARY KEY(provider,provider_id));
                CREATE TABLE IF NOT EXISTS collections(id TEXT PRIMARY KEY, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS memberships(collection_id TEXT,position INTEGER,provider TEXT,
                    provider_id TEXT,PRIMARY KEY(collection_id,position));
            """)
            c.execute("BEGIN IMMEDIATE")
            columns = {row[1] for row in c.execute("PRAGMA table_info(observations)")}
            if "title_key" not in columns:
                c.execute("ALTER TABLE observations ADD COLUMN title_key TEXT")
            c.execute("CREATE INDEX IF NOT EXISTS observation_title_key ON observations(title_key)")
            for row in c.execute(
                "SELECT provider,provider_id,data FROM observations WHERE title_key IS NULL"
            ).fetchall():
                c.execute(
                    "UPDATE observations SET title_key=? WHERE provider=? AND provider_id=?",
                    (
                        candidate_title_key(json.loads(row["data"])),
                        row["provider"],
                        row["provider_id"],
                    ),
                )
            c.execute("PRAGMA user_version=1")

    def connect(self):
        c = sqlite3.connect(self.path, timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("PRAGMA busy_timeout=30000")
        return c

    def import_collection(self, collection, *, infer_matches=False):
        if not isinstance(collection, dict) or collection.get("schema_version") != "1.0.0":
            raise ValueError("Expected collection schema_version 1.0.0")
        provider, cid = collection.get("provider"), collection.get("collection_id")
        if not isinstance(provider, str) or not provider or not isinstance(cid, str) or not cid:
            raise ValueError("Collection provider and collection_id are required")
        items, expected = collection.get("items"), collection.get("expected_count")
        if (
            not isinstance(items, list)
            or isinstance(expected, bool)
            or not isinstance(expected, int)
            or expected < 0
        ):
            raise ValueError("items and a nonnegative expected_count are required")
        prepared, positions = [], set()
        for item in items:
            pos = item.get("position") if isinstance(item, dict) else None
            if isinstance(pos, bool) or not isinstance(pos, int) or pos <= 0 or pos in positions:
                raise ValueError("Collection positions must be unique positive integers")
            positions.add(pos)
            track = normalize_observation(item["track"]) if item.get("track") is not None else None
            prepared.append((pos, track))
        key = json.dumps([provider, cid])
        imported = []
        with self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            c.execute(
                "INSERT OR REPLACE INTO collections VALUES(?,?)",
                (key, json.dumps(collection, allow_nan=False)),
            )
            c.execute("DELETE FROM memberships WHERE collection_id=?", (key,))
            for position, track in prepared:
                if track is None:
                    c.execute("INSERT INTO memberships VALUES(?,?,NULL,NULL)", (key, position))
                    continue
                existing = c.execute(
                    "SELECT recording_id,data,evidence FROM observations WHERE provider=? AND provider_id=?",
                    (track["provider"], track["provider_id"]),
                ).fetchone()
                evidence = {"method": "provider_identity", "accepted": True}
                if existing:
                    rid = existing["recording_id"]
                    evidence = json.loads(existing["evidence"])
                    previous = json.loads(existing["data"])
                    if _identity_changed(previous, track):
                        raise ValueError(
                            "Provider identity now has conflicting recording metadata; review before relinking"
                        )
                else:
                    candidates = {}
                    for row in c.execute(
                        "SELECT recording_id,data FROM observations WHERE title_key=?",
                        (candidate_title_key(track),),
                    ):
                        verdict = match_observations(track, json.loads(row["data"]))
                        if verdict["accepted"] and (verdict["same_isrc"] or infer_matches):
                            candidates.setdefault(row["recording_id"], verdict)
                    # Ambiguous ties remain separate identities, with no silent arbitrary merge.
                    if len(candidates) == 1:
                        rid, evidence = next(iter(candidates.items()))
                    else:
                        rid = "rec:" + str(uuid.uuid4())
                        evidence = {
                            "method": "new_identity",
                            "accepted": True,
                            "ambiguous_candidate_count": len(candidates),
                        }
                        recording = {
                            "schema_version": "1.0.0",
                            "recording_id": rid,
                            "title": track["title"],
                            "artists": track["artists"],
                            "album": track["album"],
                            "duration_seconds": track["duration_seconds"],
                            "available": track["available"],
                            "genres": [],
                            "provider_ids": {},
                        }
                        c.execute(
                            "INSERT INTO recordings VALUES(?,?)",
                            (rid, json.dumps(recording, allow_nan=False)),
                        )
                c.execute(
                    "INSERT OR REPLACE INTO observations(provider,provider_id,recording_id,data,evidence,title_key) VALUES(?,?,?,?,?,?)",
                    (
                        track["provider"],
                        track["provider_id"],
                        rid,
                        json.dumps(track, allow_nan=False),
                        json.dumps(evidence, allow_nan=False),
                        candidate_title_key(track),
                    ),
                )
                canonical = json.loads(
                    c.execute("SELECT data FROM recordings WHERE id=?", (rid,)).fetchone()[0]
                )
                for field in ("album", "duration_seconds"):
                    if canonical.get(field) is None and track[field] is not None:
                        canonical[field] = track[field]
                c.execute(
                    "UPDATE recordings SET data=? WHERE id=?",
                    (json.dumps(canonical, allow_nan=False), rid),
                )
                c.execute(
                    "INSERT INTO memberships VALUES(?,?,?,?)",
                    (key, position, track["provider"], track["provider_id"]),
                )
                imported.append({"position": position, "recording_id": rid, "evidence": evidence})
        complete = len(items) == expected and positions == set(range(1, expected + 1))
        return {
            "schema_version": "1.0.0",
            "collection_id": cid,
            "expected_count": expected,
            "inventoried_count": len(items),
            "null_entries": sum(t is None for _, t in prepared),
            "status": "inventoried" if complete else "metadata_incomplete",
            "links": imported,
        }

    def export_recordings(self):
        with self.connect() as c:
            output = []
            for row in c.execute("SELECT * FROM recordings ORDER BY id"):
                record = json.loads(row["data"])
                observations = c.execute(
                    "SELECT * FROM observations WHERE recording_id=? ORDER BY provider,provider_id",
                    (row["id"],),
                ).fetchall()
                refs = {}
                evidence = []
                availability = []
                for obs in observations:
                    refs.setdefault(obs["provider"], []).append(obs["provider_id"])
                    evidence.append(
                        {
                            "provider": obs["provider"],
                            "provider_id": obs["provider_id"],
                            **json.loads(obs["evidence"]),
                        }
                    )
                    availability.append(json.loads(obs["data"])["available"])
                record["provider_ids"] = refs
                record["available"] = (
                    True if True in availability else None if None in availability else False
                )
                record["identity_evidence"] = evidence
                output.append(record)
            return output


def _identity_changed(previous, current):
    # Missing duration can become known without changing a provider identity.
    evidence = match_observations(previous, current)
    return any(reason != "duration_unavailable" for reason in evidence["reasons"])
