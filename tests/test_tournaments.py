"""Tests for the M-D tournament listing resolution.

Seam under test: resolve_event_names in usage.py, driven by an injected
fetcher serving tests/fixtures/tournaments.json — a recorded API response
shape taken from the Limitless developer docs. fetch_tournament_listing
is the network seam and stays untested offline, matching the existing
fetch_tournament_details / fetch_standings convention.
"""

import json
import unittest
from pathlib import Path

from usage import resolve_event_names

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "tournaments.json"


class ResolveEventNamesTests(unittest.TestCase):
    """resolve_event_names maps each M-D VGC event name to its
    tournament ID. Expected IDs come from the fixture, an independent
    source of truth, not from the implementation."""

    def setUp(self):
        self.fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))

    def _single_page(self, limit: int, page: int) -> list[dict]:
        """Fake fetcher: fixture on page 1, empty beyond it, matching
        the real API's pagination contract (exhausted listing)."""
        return self.fixture if page == 1 else []

    def test_resolve_maps_event_name_to_tournament_id(self):
        resolved = resolve_event_names(
            ["Chaos League Sunday Slam #121"], fetch=self._single_page
        )
        self.assertEqual(
            resolved, {"Chaos League Sunday Slam #121": "0123456789abcdef0123"}
        )

    def test_pagination_resolves_names_across_pages(self):
        self.pages_fetched: list[int] = []

        def paged(limit: int, page: int) -> list[dict]:
            self.pages_fetched.append(page)
            if page == 1:
                return self.fixture[:2]
            if page == 2:
                return self.fixture[2:]
            return []

        resolved = resolve_event_names(
            ["Pokestoppable #13", "Williams VGC Online #9"], fetch=paged
        )
        self.assertEqual(
            resolved,
            {
                "Pokestoppable #13": "abcdef01234567890123",
                "Williams VGC Online #9": "f0e9d8c7b6a543210987",
            },
        )
        # Both names live on pages 1 and 2, so paging must fetch both.
        self.assertEqual(self.pages_fetched, [1, 2])

    def test_pagination_stops_early_when_all_names_resolve(self):
        self.pages_fetched: list[int] = []

        def paged(limit: int, page: int) -> list[dict]:
            self.pages_fetched.append(page)
            if page == 1:
                return self.fixture[:2]
            return self.fixture[2:]

        resolved = resolve_event_names(
            ["Chaos League Sunday Slam #121"], fetch=paged
        )
        self.assertEqual(
            resolved, {"Chaos League Sunday Slam #121": "0123456789abcdef0123"}
        )
        # The name resolves on page 1, so page 2 is never fetched.
        self.assertEqual(self.pages_fetched, [1])

    def test_unresolved_name_raises_keyerror(self):
        def exhausted(limit: int, page: int) -> list[dict]:
            """Fake fetcher: fixture on page 1, empty from page 2 on."""
            return self.fixture if page == 1 else []

        with self.assertRaises(KeyError) as ctx:
            resolve_event_names(["Nonexistent Event"], fetch=exhausted)
        self.assertIn("Nonexistent Event", str(ctx.exception))

    def test_non_md_entry_is_not_resolved(self):
        # The fixture also holds an M-C event; resolving its name must
        # fail even though it appears in the listing, because only
        # M-D entries count.
        with self.assertRaises(KeyError):
            resolve_event_names(
                ["Chaos League Sunday Slam #120"], fetch=self._single_page
            )

    def test_invalid_names_raise_valueerror(self):
        with self.assertRaises(ValueError):
            resolve_event_names("not a list", fetch=self._single_page)
        with self.assertRaises(ValueError):
            resolve_event_names(["", "Chaos League Sunday Slam #121"], fetch=self._single_page)


if __name__ == "__main__":
    unittest.main()