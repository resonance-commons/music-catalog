# Music Catalog

Canonical music identities and evidence-aware provider matching for [Resonance Commons](https://github.com/resonance-commons).

This package owns identity and collection membership. It does not fetch audio, analyze sound, build taste profiles or rank recommendations. Code is **AGPL-3.0-or-later**; imported metadata retains its source's terms and stays local.

## Quick start

Python 3.12+ and [uv](https://docs.astral.sh/uv/) are required. The examples contain synthetic metadata, with no recordings or third-party account data.

```sh
uv sync --locked --dev
uv run --locked music-catalog match examples/observation-a.json examples/observation-b.json
mkdir -p private
uv run --locked music-catalog import --database private/catalog.sqlite --input examples/collection.json
uv run --locked music-catalog export --database private/catalog.sqlite --output private/recordings.json
```

`match` explains an alternate-ISRC metadata inference. `import` only merges an existing provider identity or a unique compatible ISRC-supported candidate by default. Add `--infer-matches` to explicitly permit a unique metadata-inferred link. Ambiguous candidate identities remain separate. IDs are persisted opaque UUIDs, not ISRC-derived hashes; rerunning an import keeps the same ID. A changed provider ID's version/title/artist metadata requires review instead of silently rewriting its identity.

## Public API and CLI

```python
from music_catalog import Catalog, match_observations, normalize_observation

observation = normalize_observation(provider_metadata)
evidence = match_observations(observation, candidate_metadata)
catalog = Catalog("private/catalog.sqlite")
receipt = catalog.import_collection(collection, infer_matches=False)
recordings = catalog.export_recordings()
```

- `music-catalog normalize INPUT [-o OUTPUT]`: normalized provider observation.
- `music-catalog match LEFT RIGHT [-o OUTPUT]`: evidence JSON, including accepted/rejected reasons, method and duration difference.
- `music-catalog import --database DB --input COLLECTION [--infer-matches]`: transactional import receipt.
- `music-catalog export --database DB [--output OUTPUT]`: enriched-recording identity array for `library-pipeline`.

New JSON output files are published atomically without overwriting existing files or symlinks; omit output to use stdout. Invalid input exits 2. Inputs are bounded to 64 MiB, duplicate JSON keys and nonfinite numbers are rejected. Newly created SQLite files are mode 0600 where supported; unrelated SQLite databases are refused.

## Identity policy

Matching requires compatible normalized title, credited/main artist, performance/version and durations within three seconds. Unicode titles remain distinct. Neutral album/original/remaster labels and equivalent guest-credit formatting can be normalized; live, acoustic, remix/remixer, edit, demo and conflicting explicit guest credits remain significant. An unavailable duration prevents automatic cross-provider matching. Invalid ISRCs become null with a warning.

`isrc_supported` is catalog evidence. `metadata_inference` is explicitly inferred and is **not** audio or mastering identity proof. Neither is a calibrated probability. This first release has no acoustic fingerprinting, full work/composition ontology, human merge-review UI or external catalog crawler. Those limits are intentional; uncertain observations can retain separate identities.

Collections preserve null entries and 1-based positions. Count/position discrepancies return `metadata_incomplete`; they are never declared complete merely because a page imported successfully. Provider mappings are lists per provider, and each stored link retains evidence. Availability is true if a linked provider reports true, null if otherwise unknown, and false only when all reported states are false; it is not a playback guarantee.

See [contracts](docs/contracts.md), [contribution rules](CONTRIBUTING.md) and [AI instructions](AGENTS.md). Independent repositories exchange versioned JSON and do not need sibling checkouts. Substantial initial implementation was AI-assisted.

## Verification

```sh
uv sync --locked --dev
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked pytest -q
uv build --wheel
```

Tests exercise identity preservation, inference opt-in, version/guest/remixer conflicts, Unicode, rollback, null memberships and safe publication using synthetic fixtures. They do not establish real-world matching accuracy or recommendation quality.
