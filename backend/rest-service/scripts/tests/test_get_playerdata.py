import contextlib
import io
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import Mock, patch

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from get_playerdata import (
    LiquipediaAPIError,
    LiquipediaClient,
    fetch_player_data,
    fetch_team_image,
    main,
    normalize_birth_date,
    team_history,
)
from playerdata_common import validate_playerdata, write_json


class TeamHistoryTests(unittest.TestCase):
    def test_date_range_and_team_parameters(self):
        self.assertEqual(
            team_history(
                "{{TH|2023-07-29 — 2025-01-07|MOUZ NXT}}\n"
                "{{TH|2025-01-08 — 2026-07-14|GamerLegion}}\n"
                "{{TH|2026-07-14 — '''Present'''|MOUZ}}"
            ),
            ["MOUZ NXT", "GamerLegion", "MOUZ"],
        )

    def test_excluded_roles_are_not_teams(self):
        self.assertEqual(
            team_history(
                "{{TH|2021 — 2022|ENCE}}\n"
                "{{TH|2022 — 2025|Team Vitality}}\n"
                "{{TH|2025|Team Vitality|Inactive}}\n"
                "{{TH|2025|Other Team|Substitute}}\n"
                "{{TH|2025|Another Team|Stand-in}}\n"
                "{{TH|2025 — Present|MOUZ}}"
            ),
            ["ENCE", "Team Vitality", "MOUZ"],
        )

    def test_named_parameters_and_team_markup(self):
        self.assertEqual(
            team_history(
                "{{TH|2020|team={{Team|ENCE}}|role=Trial}}\n"
                "{{TH|2021|team=ENCE|role=INACTIVE}}\n"
                "{{TH|2022|[[MOUZ]]}}"
            ),
            ["ENCE", "MOUZ"],
        )

    def test_headings_and_comments_do_not_become_teams(self):
        self.assertEqual(
            team_history(
                "'''Counter-Strike: Global Offensive'''\n"
                "{{TH|2022-01-03 — 2024-12-31|FaZe Clan}}<br>\n"
                "'''Counter-Strike 2'''<!--\n"
                "-->{{TH|2025-01-10 — '''Present'''|Team Vitality}}"
            ),
            ["FaZe Clan", "Team Vitality"],
        )

    def test_all_excluded_rows_do_not_trigger_plain_text_fallback(self):
        self.assertEqual(
            team_history(
                "'''Counter-Strike 2'''<!--\n"
                "-->{{TH|2025|MOUZ|Inactive}}\n"
                "{{TH|2026|ENCE|Substitute}}\n"
                "{{TH|2026|Team Liquid|Stand-in}}"
            ),
            [],
        )

    def test_missing_team_does_not_trigger_plain_text_fallback(self):
        self.assertEqual(team_history("{{TH|2025|role=Trial}}"), [])

    def test_plain_history_and_return_spells_are_preserved(self):
        self.assertEqual(
            team_history("ENCE, ENCE\nMOUZ\nENCE"),
            ["ENCE", "MOUZ", "ENCE"],
        )
        self.assertEqual(
            team_history(
                "{{TH|2020|ENCE}}{{TH|2021|ENCE}}"
                "{{TH|2022|MOUZ}}{{TH|2023|ENCE}}"
            ),
            ["ENCE", "MOUZ", "ENCE"],
        )
        self.assertEqual(team_history(""), [])

    def test_player_fetch_only_requests_real_team_pages(self):
        client = Mock()
        profile = """{{Infobox player
|team=MOUZ
|birth_date=2000-9-13
|team_history=
'''Counter-Strike: Global Offensive'''
{{TH|2021 — 2022|ENCE}}
{{TH|2022 — 2025|Team Vitality}}<br>
'''Counter-Strike 2'''<!--
-->{{TH|2025|Team Vitality|Inactive}}
{{TH|2025 — Present|MOUZ}}
}}"""
        pages = {
            "Spinx": profile,
            **{
                team: "{{Infobox team|image=" + team + ".png}}"
                for team in ("ENCE", "Team Vitality", "MOUZ")
            },
        }
        client.page.side_effect = lambda title: (title, pages[title])
        client.image.return_value = None

        result = fetch_player_data(
            client,
            {"name": "MOUZ", "rank": 1},
            {"name": "Spinx", "liquipedia_page": "Spinx"},
            {},
        )

        self.assertEqual(result["team_history"], ["ENCE", "Team Vitality", "MOUZ"])
        self.assertEqual(
            [call.args[0] for call in client.page.call_args_list],
            ["Spinx", "ENCE", "Team Vitality", "MOUZ"],
        )
        self.assertEqual(result["team_images"], [None, None, None])
        self.assertEqual(result["birth_date"], "2000-09-13")


def missing_page(title):
    return LiquipediaAPIError(
        {"code": "missingtitle", "info": "The page you specified doesn't exist."},
        {"page": title},
    )


class TeamImageTests(unittest.TestCase):
    def test_missing_page_is_optional_and_only_checked_once(self):
        client = Mock()
        client.page.side_effect = missing_page("OompaLoompa")
        cache = {}
        with contextlib.redirect_stderr(io.StringIO()) as stderr:
            self.assertIsNone(fetch_team_image(client, "OompaLoompa", cache))
            self.assertIsNone(fetch_team_image(client, "OompaLoompa", cache))
        client.page.assert_called_once_with("OompaLoompa")
        client.image.assert_not_called()
        self.assertIn("OompaLoompa", stderr.getvalue())

    def test_page_without_team_infobox_has_null_logo(self):
        client = Mock()
        client.page.return_value = ("Last Dance", "A disambiguation page.")
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertIsNone(fetch_team_image(client, "Last Dance", {}))
        client.image.assert_not_called()

    def test_existing_team_logo_is_cached(self):
        client = Mock()
        client.page.return_value = ("MOUZ", "{{Infobox team|image=MOUZ.png}}")
        client.image.return_value = "https://example.com/MOUZ.png"
        cache = {}
        for _ in range(2):
            self.assertEqual(
                fetch_team_image(client, "MOUZ", cache),
                "https://example.com/MOUZ.png",
            )
        client.page.assert_called_once_with("MOUZ")
        client.image.assert_called_once_with("MOUZ.png")

    def test_service_errors_are_not_hidden_as_missing_logos(self):
        errors = [
            LiquipediaAPIError({"code": code, "info": code}, {"page": "MOUZ"})
            for code in ("invalidtitle", "maxlag", "ratelimited")
        ]
        errors += [
            requests.HTTPError(response=Mock(status_code=status))
            for status in (403, 429, 503)
        ]
        errors.append(requests.Timeout("Timed out"))
        for error in errors:
            with self.subTest(error=error):
                client = Mock()
                client.page.side_effect = error
                cache = {}
                with self.assertRaises(type(error)):
                    fetch_team_image(client, "MOUZ", cache)
                self.assertEqual(cache, {})

    def test_image_api_errors_are_not_hidden(self):
        client = Mock()
        client.page.return_value = ("MOUZ", "{{Infobox team|image=MOUZ.png}}")
        client.image.side_effect = requests.Timeout("Timed out")
        with self.assertRaises(requests.Timeout):
            fetch_team_image(client, "MOUZ", {})

    def test_missing_player_page_still_fails(self):
        client = Mock()
        client.page.side_effect = missing_page("Player")
        with self.assertRaises(LiquipediaAPIError):
            fetch_player_data(
                client, {"name": "MOUZ", "rank": 1},
                {"name": "Player", "liquipedia_page": "Player"}, {},
            )

    def test_missing_team_logo_does_not_discard_player(self):
        client = Mock()
        profile = """{{Infobox player
|team=FURIA
|birth_date=1991-05-30
|team_history={{TH|2022|Last Dance}}{{TH|2023|FURIA}}
}}"""

        def page(title):
            if title == "FalleN":
                return title, profile
            if title == "Last Dance":
                raise missing_page(title)
            return title, "{{Infobox team|image=FURIA.png}}"

        client.page.side_effect = page
        client.image.side_effect = lambda name: f"https://example.com/{name}" if name else None
        with contextlib.redirect_stderr(io.StringIO()):
            result = fetch_player_data(
                client, {"name": "FURIA", "rank": 2},
                {"name": "FalleN", "liquipedia_page": "FalleN"}, {},
            )
        self.assertEqual(result["team_history"], ["Last Dance", "FURIA"])
        self.assertEqual(result["team_images"], [None, "https://example.com/FURIA.png"])


class APIErrorTests(unittest.TestCase):
    def test_api_error_contains_requested_title_and_code(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict("os.environ", {"LIQUIPEDIA_CONTACT_EMAIL": "test@example.com"}):
                client = LiquipediaClient(Path(directory) / "cache.json")
            self.addCleanup(client.close)
            response = Mock(status_code=200)
            response.json.return_value = {
                "error": {"code": "missingtitle", "info": "The page you specified doesn't exist."}
            }
            with patch.object(client.session, "get", return_value=response):
                with self.assertRaises(LiquipediaAPIError) as caught:
                    client.page("DMS")
            self.assertEqual(caught.exception.code, "missingtitle")
            self.assertIn("'DMS'", str(caught.exception))
            self.assertFalse(client.cache_path.exists())


class BirthDateTests(unittest.TestCase):
    def test_normalizes_unpadded_dates(self):
        for value in ("2000-9-3", "2000-09-3", "2000-9-03", "2000-09-03"):
            self.assertEqual(normalize_birth_date(value), "2000-09-03")

    def test_invalid_dates_are_not_guessed(self):
        for value in ("", "2000", "2000-02-30", "unknown", "2000-13-01"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                normalize_birth_date(value)


class OutputTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.input = Path(directory) / "vrs.json"
        self.output = Path(directory) / "playerdata.json"
        self.previous = b'{"previous": "output must survive failure"}\n'
        self.output.write_bytes(self.previous)
        self.vrs = {
            "schema_version": 1,
            "ranking_source": "Valve Regional Standings",
            "standings_date": date.today().isoformat(),
            "source_url": "https://example.com/vrs",
            "teams": [
                {
                    "rank": rank, "name": f"Team{rank}",
                    "players": [
                        {"name": f"P{rank}_{i}", "liquipedia_page": f"P{rank}_{i}"}
                        for i in range(3)
                    ],
                }
                for rank in range(1, 31)
            ],
        }
        write_json(self.input, self.vrs)
        self.client = Mock()
        self.client.page.side_effect = self.page
        self.client.image.return_value = None
        self.enterContext(patch("get_playerdata.LiquipediaClient", return_value=self.client))
        self.enterContext(patch("get_playerdata.print_remaining"))
        self.enterContext(patch.object(
            sys, "argv",
            ["get_playerdata.py", "--input", str(self.input), "--output", str(self.output)],
        ))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.stderr = self.enterContext(contextlib.redirect_stderr(io.StringIO()))
        self.write = self.enterContext(patch("get_playerdata.write_json", wraps=write_json))

    def page(self, title):
        # Even the final request must happen before the output is replaced.
        if self.output.exists():
            self.assertEqual(self.output.read_bytes(), self.previous)
        if title.startswith("P"):
            rank = title[1:].split("_")[0]
            return title, (
                "{{Infobox player|country=Israel|birth_date=2000-9-13"
                f"|roles=rifle|team=Team{rank}"
                "|team_history={{TH|2020|Missing historical team}}}}"
            )
        raise missing_page(title)

    def test_success_writes_once_without_errors_and_publisher_accepts_it(self):
        main()
        self.write.assert_called_once()
        self.client.close.assert_called_once()
        result = json.loads(self.output.read_text())
        self.assertNotIn("errors", result)
        self.assertTrue(result["complete"])
        self.assertEqual(len(result["players"]), 90)
        validate_playerdata(result)
        self.assertEqual(result["players"][0]["team_images"], [None, None])
        for legacy_errors in ([], [{"error": "failed"}]):
            legacy = {**result, "errors": legacy_errors}
            if legacy_errors:
                with self.assertRaises(ValueError):
                    validate_playerdata(legacy)
            else:
                validate_playerdata(legacy)
        with self.assertRaises(ValueError):
            validate_playerdata({**result, "complete": False})

    def test_profile_failure_preserves_previous_output(self):
        self.client.page.side_effect = missing_page("P1_0")
        with self.assertRaisesRegex(ValueError, "was not changed"):
            main()
        self.write.assert_not_called()
        self.assertEqual(self.output.read_bytes(), self.previous)
        self.client.close.assert_called_once()
        self.assertIn("P1_0", self.stderr.getvalue())

    def test_failure_does_not_create_new_output(self):
        self.output.unlink()
        self.client.page.side_effect = missing_page("P1_0")
        with self.assertRaises(ValueError):
            main()
        self.assertFalse(self.output.exists())
        self.write.assert_not_called()

    def test_interruption_preserves_previous_output(self):
        self.client.page.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            main()
        self.write.assert_not_called()
        self.assertEqual(self.output.read_bytes(), self.previous)
        self.client.close.assert_called_once()

    def test_validation_failure_preserves_previous_output(self):
        page = self.page
        self.client.page.side_effect = lambda title: (
            (title, page(title)[1].replace("country=Israel", "country="))
            if title.startswith("P") else page(title)
        )
        with self.assertRaisesRegex(ValueError, "country"):
            main()
        self.write.assert_not_called()
        self.assertEqual(self.output.read_bytes(), self.previous)

    def test_access_denied_and_rate_limits_abort_immediately(self):
        for status in (403, 429):
            with self.subTest(status=status):
                self.client.reset_mock()
                self.client.page.side_effect = requests.HTTPError(
                    response=Mock(status_code=status)
                )
                with self.assertRaises(requests.HTTPError):
                    main()
                self.client.page.assert_called_once()
                self.client.close.assert_called_once()
                self.write.assert_not_called()
                self.assertEqual(self.output.read_bytes(), self.previous)

    def test_api_rate_limit_aborts_immediately(self):
        self.client.page.side_effect = LiquipediaAPIError(
            {"code": "ratelimited", "info": "Too many requests."}, {"page": "P1_0"}
        )
        with self.assertRaises(LiquipediaAPIError):
            main()
        self.client.page.assert_called_once()
        self.client.close.assert_called_once()
        self.write.assert_not_called()
        self.assertEqual(self.output.read_bytes(), self.previous)


if __name__ == "__main__":
    unittest.main()
