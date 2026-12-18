"""Canonical music identity and evidence-based catalog matching."""

__version__ = "0.1.0"

from .identity import match_observations, normalize_observation
from .store import Catalog

__all__ = ["Catalog", "match_observations", "normalize_observation"]
