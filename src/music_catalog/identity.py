"""Provider observations and evidence-based, version-aware candidate matching."""

import json
import math
import re
import unicodedata


def normalize_text(value):
    text = unicodedata.normalize("NFKD", value or "").casefold()
    return " ".join(
        re.findall(r"[^\W_]+", "".join(c for c in text if not unicodedata.combining(c)))
    )


def _text(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a nonempty string")
    return value.strip()


def normalize_observation(value):
    """Normalize metadata without asserting a recording identity."""
    if not isinstance(value, dict) or value.get("schema_version", "1.0.0") != "1.0.0":
        raise ValueError("Expected a provider observation with schema_version 1.0.0")
    json.dumps(value, allow_nan=False)
    provider = _text(value.get("provider"), "provider")
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,39}", provider):
        raise ValueError("Invalid provider name")
    artists = value.get("artists")
    if not isinstance(artists, list) or not artists:
        raise ValueError("artists must be a nonempty list")
    artists = list(dict.fromkeys(_text(a, "artist") for a in artists))
    duration = value.get("duration_seconds")
    if duration is not None and (
        isinstance(duration, bool)
        or not isinstance(duration, (int, float))
        or not math.isfinite(duration)
        or duration <= 0
    ):
        raise ValueError("duration_seconds must be positive and finite, or null")
    available = value.get("available")
    if available is not None and not isinstance(available, bool):
        raise ValueError("available must be a boolean or null")
    normalized = dict(
        value,
        schema_version="1.0.0",
        provider=provider,
        provider_id=_text(value.get("provider_id"), "provider_id"),
        title=_text(value.get("title"), "title"),
        artists=artists,
        duration_seconds=duration,
        available=available,
    )
    for field in ("album", "version"):
        item = value.get(field)
        if item is not None and not isinstance(item, str):
            raise ValueError(f"{field} must be a string or null")
        normalized[field] = item.strip() or None if item is not None else None
    isrc = value.get("isrc")
    if isrc is not None and not isinstance(isrc, str):
        raise ValueError("isrc must be a string or null")
    cleaned = re.sub(r"[\s-]", "", isrc or "").upper()
    normalized["isrc"] = cleaned if re.fullmatch(r"[A-Z]{2}[A-Z0-9]{3}\d{7}", cleaned) else None
    if cleaned and normalized["isrc"] is None:
        normalized["warnings"] = list(value.get("warnings", [])) + ["Invalid ISRC ignored"]
    return normalized


_NEUTRAL = re.compile(
    r"^(?:(?:album|single|original) (?:mix|version)|(?:\d{4} )?remaster(?:ed)?(?: \d{4})?)$"
)
_VERSIONS = {
    "live",
    "remix",
    "acoustic",
    "instrumental",
    "karaoke",
    "demo",
    "mixed",
    "extended",
    "edit",
    "dub",
    "slowed",
    "sped",
    "mono",
    "stereo",
}


def _full_title(track):
    title = track["title"]
    version = track.get("version")
    if version and normalize_text(version) not in normalize_text(title):
        title += f" ({version})"
    return title


def _decorations(title):
    return [a or b for a, b in re.findall(r"\(([^()]*)\)|\[([^\[\]]*)\]", title)] + title.split(
        " - "
    )[1:]


def _title_signature(title):
    def replace(match):
        text = normalize_text(match.group(1) or match.group(2))
        return (
            ""
            if _NEUTRAL.fullmatch(text) or re.match(r"^(feat|ft|featuring)\b", text)
            else match[0]
        )

    cleaned = re.sub(r"\(([^()]*)\)|\[([^\[\]]*)\]", replace, title)
    return normalize_text(
        " ".join(
            part
            for i, part in enumerate(cleaned.split(" - "))
            if i == 0 or not _NEUTRAL.fullmatch(normalize_text(part))
        )
    )


def _guest_credit(title):
    return {
        re.sub(r"^(feat|ft|featuring)\s+", "", normalize_text(text))
        for text in _decorations(title)
        if re.match(r"^(feat|ft|featuring)\b", normalize_text(text))
    }


def candidate_title_key(observation):
    """Lookup key only; a collision still requires full identity evidence checks."""
    return _title_signature(_full_title(observation))


def match_observations(left, right):
    """Return explicit evidence; an accepted metadata inference is not audio proof."""
    left, right = normalize_observation(left), normalize_observation(right)
    a, b = _full_title(left), _full_title(right)
    versions = [
        set(" ".join(normalize_text(t) for t in _decorations(x)).split()) & _VERSIONS
        for x in (a, b)
    ]
    guests_a, guests_b = _guest_credit(a), _guest_credit(b)
    title_equal = bool(_title_signature(a) and _title_signature(a) == _title_signature(b))
    artists_a = {normalize_text(v) for v in left["artists"]}
    artists_b = {normalize_text(v) for v in right["artists"]}
    primary_a = normalize_text(left["artists"][0])
    primary_b = normalize_text(right["artists"][0])
    album_a, album_b = normalize_text(left["album"]), normalize_text(right["album"])
    same_album = bool(album_a and album_a == album_b)
    artist_equal = bool(
        primary_a == primary_b
        or artists_a == artists_b
        or (same_album and (primary_a in artists_b or primary_b in artists_a))
    )
    same_isrc = bool(left["isrc"] and left["isrc"] == right["isrc"])
    durations_known = left["duration_seconds"] is not None and right["duration_seconds"] is not None
    difference = (
        abs(left["duration_seconds"] - right["duration_seconds"]) if durations_known else None
    )
    reasons = []
    if not title_equal:
        reasons.append("title_mismatch")
    if not artist_equal:
        reasons.append("artist_mismatch")
    if versions[0] != versions[1] or (guests_a and guests_b and guests_a != guests_b):
        reasons.append("version_conflict")
    if difference is None:
        reasons.append("duration_unavailable")
    elif difference > 3:
        reasons.append("duration_mismatch")
    accepted = not reasons
    return {
        "schema_version": "1.0.0",
        "accepted": accepted,
        "method": ("isrc_supported" if same_isrc else "metadata_inference") if accepted else None,
        "confidence_basis": ("catalog_identifier" if same_isrc else "metadata_inference")
        if accepted
        else None,
        "title_equal": title_equal,
        "artist_overlap": artist_equal,
        "same_isrc": same_isrc,
        "duration_difference_seconds": difference,
        "duration_tolerance_seconds": 3.0,
        "reasons": reasons,
        "limitation": "Metadata does not prove identical audio or mastering",
    }
