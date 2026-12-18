import json
import sqlite3

import pytest

from music_catalog import Catalog, match_observations, normalize_observation
from music_catalog.cli import main
from music_catalog.io import read_json, write_json


def observation(**changes):
    return {
        "schema_version": "1.0.0",
        "provider": "fixture",
        "provider_id": "a",
        "title": "Synthetic Tide",
        "artists": ["Fixture Ensemble"],
        "album": "Synthetic Album",
        "duration_seconds": 180,
        "isrc": "FRABC2400001",
        "version": None,
        "available": True,
    } | changes


def collection(*tracks, expected=None):
    return {
        "schema_version": "1.0.0",
        "provider": "fixture",
        "collection_id": "test",
        "name": "Synthetic collection",
        "expected_count": len(tracks) if expected is None else expected,
        "items": [{"position": i, "track": t} for i, t in enumerate(tracks, 1)],
    }


def test_isrc_normalization_and_invalid_identifier():
    assert normalize_observation(observation(isrc="fr-abc-24-00001"))["isrc"] == "FRABC2400001"
    normalized = normalize_observation(observation(isrc="unknown"))
    assert normalized["isrc"] is None and normalized["warnings"]


def test_alternate_isrc_and_neutral_mastering_are_inferred():
    result = match_observations(
        observation(), observation(isrc="USABC2400002", title="Synthetic Tide - 2020 Remaster")
    )
    assert result["accepted"] and result["method"] == "metadata_inference"
    assert result["confidence_basis"] == "metadata_inference"


@pytest.mark.parametrize(
    "change",
    [
        {"version": "Live"},
        {"version": "Acoustic"},
        {"version": "Instrumental"},
        {"title": "Synthetic Tide - Person A Remix"},
        {"artists": ["Different Performer"]},
        {"duration_seconds": 190},
        {"title": "Another Work"},
    ],
)
def test_same_isrc_does_not_override_recording_conflicts(change):
    assert not match_observations(observation(), observation(**change))["accepted"]


def test_remixers_guests_and_unicode_are_preserved():
    assert not match_observations(
        observation(title="Track (Person A Remix)"), observation(title="Track - Person B Remix")
    )["accepted"]
    assert not match_observations(
        observation(title="Track (feat. A)"), observation(title="Track (feat. B)")
    )["accepted"]
    assert not match_observations(observation(title="夢"), observation(title="光"))["accepted"]
    assert not match_observations(
        observation(artists=["Main A", "Guest"]), observation(artists=["Main B", "Guest"])
    )["accepted"]


def test_identity_is_stable_null_memberships_and_inference_opt_in(tmp_path):
    catalog = Catalog(tmp_path / "catalog.sqlite")
    first = catalog.import_collection(collection(observation(), None), infer_matches=False)
    rid = first["links"][0]["recording_id"]
    assert first["null_entries"] == 1
    assert catalog.import_collection(collection(observation()))["links"][0]["recording_id"] == rid
    alternate = observation(provider="qobuz", provider_id="b", isrc="USABC2400002")
    second = catalog.import_collection(collection(alternate))
    assert second["links"][0]["recording_id"] != rid
    # A separate catalog demonstrates explicitly enabled metadata linking.
    inferred = Catalog(tmp_path / "inferred.sqlite")
    first = inferred.import_collection(collection(observation()))
    second = inferred.import_collection(collection(alternate), infer_matches=True)
    assert first["links"][0]["recording_id"] == second["links"][0]["recording_id"]
    exported = inferred.export_recordings()[0]
    assert exported["provider_ids"] == {"fixture": ["a"], "qobuz": ["b"]}
    assert exported["identity_evidence"][1]["method"] == "metadata_inference"
    inferred.import_collection(collection(alternate))
    assert inferred.export_recordings()[0]["identity_evidence"][1]["method"] == "metadata_inference"


def test_existing_provider_can_fill_unknown_duration_without_inventing_identity(tmp_path):
    catalog = Catalog(tmp_path / "catalog.sqlite")
    original = catalog.import_collection(collection(observation(duration_seconds=None, album=None)))
    updated = catalog.import_collection(collection(observation()))
    assert original["links"][0]["recording_id"] == updated["links"][0]["recording_id"]
    assert catalog.export_recordings()[0]["duration_seconds"] == 180


def test_conflicting_update_rolls_back_and_count_mismatch_is_explicit(tmp_path):
    catalog = Catalog(tmp_path / "catalog.sqlite")
    catalog.import_collection(collection(observation()))
    with pytest.raises(ValueError, match="conflicting"):
        catalog.import_collection(collection(observation(version="Live")))
    assert catalog.export_recordings()[0]["title"] == "Synthetic Tide"
    assert (
        catalog.import_collection(collection(observation(), expected=2))["status"]
        == "metadata_incomplete"
    )


def test_other_database_and_json_overwrite_rejected(tmp_path):
    database = tmp_path / "other.sqlite"
    with sqlite3.connect(database) as c:
        c.execute("CREATE TABLE unrelated(id)")
    with pytest.raises(ValueError, match="not a music-catalog"):
        Catalog(database)
    output = tmp_path / "output.json"
    write_json({"a": 1}, output)
    with pytest.raises(FileExistsError):
        write_json({"a": 2}, output)
    assert read_json(output) == {"a": 1}
    output.write_text('{"a":1,"a":2}')
    with pytest.raises(ValueError, match="Duplicate"):
        read_json(output)


def test_lookup_migration_preserves_ids_and_future_schema_is_refused(tmp_path):
    path = tmp_path / "catalog.sqlite"
    catalog = Catalog(path)
    rid = catalog.import_collection(collection(observation()))["links"][0]["recording_id"]
    with catalog.connect() as c:
        c.execute("DROP INDEX observation_title_key")
        c.execute("ALTER TABLE observations DROP COLUMN title_key")
        c.execute("PRAGMA user_version=0")
    upgraded = Catalog(path)
    imported = upgraded.import_collection(
        collection(observation(provider="qobuz", provider_id="b"))
    )
    assert imported["links"][0]["recording_id"] == rid
    with upgraded.connect() as c:
        c.execute("PRAGMA user_version=99")
    with pytest.raises(ValueError, match="schema version"):
        Catalog(path)


def test_cli_match_returns_json(tmp_path, capsys):
    left, right = tmp_path / "a.json", tmp_path / "b.json"
    left.write_text(json.dumps(observation()))
    right.write_text(json.dumps(observation(provider_id="b")))
    assert main(["match", str(left), str(right)]) == 0
    assert json.loads(capsys.readouterr().out)["accepted"]
