"""Shared functions that are used in the Python scripts"""

import json
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlparse


SERVICE_DIR = Path(__file__).resolve().parent.parent


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def read_json(path):
    with Path(path).open(encoding="utf-8") as file:
        data = json.load(file)
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a JSON object.")
    return data


def write_json(path, data):
    """Replace the output only after the whole JSON document has been written."""
    path = Path(path)
    temporary = path.with_suffix(path.suffix + ".tmp")
    try:
        with temporary.open("w", encoding="utf-8") as file:
            json.dump(data, file, ensure_ascii=False, indent=2, allow_nan=False)
            file.write("\n")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def require_text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string.")
    if value != value.strip():
        raise ValueError(f"{label} must not have leading or trailing whitespace.")
    return value


def validate_date(value, label):
    require_text(value, label)
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value or parsed > date.today():
        raise ValueError(f"{label} must be an ISO date, not in the future.")


def validate_image(value, label):
    if value is not None:
        require_text(value, label)
        url = urlparse(value)
        if url.scheme not in ("https", "http") or not url.netloc:
            raise ValueError(f"{label} must be an HTTP(S) URL or null.")


def validate_vrs(data):
    if not isinstance(data, dict):
        raise ValueError("The VRS snapshot must be an object.")
    if data.get("schema_version") != 1:
        raise ValueError("Run scripts/fetch_vrs.py first: missing/unsupported VRS schema.")
    if data.get("ranking_source") != "Valve Regional Standings":
        raise ValueError("The roster must use Valve Regional Standings.")
    validate_date(data.get("standings_date"), "standings_date")
    require_text(data.get("source_url"), "source_url")
    teams = data.get("teams")
    if not isinstance(teams, list) or len(teams) != 30:
        raise ValueError("The global Top 30 snapshot must contain exactly 30 teams.")

    ranks, team_names, player_names = set(), set(), set()
    for team in teams:
        if not isinstance(team, dict):
            raise ValueError("Each team must be an object.")
        rank = team.get("rank")
        if type(rank) is not int or rank not in range(1, 31) or rank in ranks:
            raise ValueError("Team ranks must be unique integers from 1 to 30.")
        ranks.add(rank)
        name = require_text(team.get("name"), "team.name")
        if name.casefold() in team_names:
            raise ValueError(f"Duplicate team: {name}")
        team_names.add(name.casefold())

        # Valve sometimes publishes incomplete (three/four-player) rosters.
        players = team.get("players")
        if not isinstance(players, list) or not 3 <= len(players) <= 5:
            raise ValueError(f"{name} must have between three and five roster members.")
        for player in players:
            if not isinstance(player, dict):
                raise ValueError(f"Each player in {name} must be an object.")
            nickname = require_text(player.get("name"), "player.name")
            require_text(player.get("liquipedia_page"), f"{nickname}.liquipedia_page")
            if "database_name" in player:
                require_text(player["database_name"], f"{nickname}.database_name")
            if nickname.casefold() in player_names:
                raise ValueError(
                    f"Duplicate roster nickname: {nickname}. Resolve this before fetching."
                )
            player_names.add(nickname.casefold())
    return data


def roster_players(vrs):
    return [
        (team, player)
        for team in sorted(vrs["teams"], key=lambda team: team["rank"])
        for player in team["players"]
    ]


def validate_playerdata(data):
    if data.get("schema_version") != 1:
        raise ValueError("Run scripts/get_playerdata.py first: missing/unsupported playerdata schema.")
    if data.get("complete") is not True or data.get("errors", []) != []:
        raise ValueError("Refusing to publish an incomplete/failed player fetch.")
    vrs = validate_vrs(data.get("vrs", {}))
    expected = {
        player["name"].casefold(): team["rank"]
        for team, player in roster_players(vrs)
    }
    players = data.get("players")
    if not isinstance(players, list) or len(players) != len(expected):
        raise ValueError("Player data must include every member of the embedded VRS roster.")

    seen = set()
    seen_pages = set()
    for player in players:
        if not isinstance(player, dict):
            raise ValueError("Each player profile must be an object.")
        name = require_text(player.get("name"), "player.name")
        key = name.casefold()
        if key in seen or key not in expected:
            raise ValueError(f"Duplicate or unexpected player profile: {name}")
        seen.add(key)
        if type(player.get("vrs_rank")) is not int or player["vrs_rank"] != expected[key]:
            raise ValueError(f"{name} does not match their VRS team rank.")
        for field in ("liquipedia_page", "country", "team", "roles"):
            require_text(player.get(field), f"{name}.{field}")
        page_key = player["liquipedia_page"].replace("_", " ").casefold()
        if page_key in seen_pages:
            raise ValueError(f"Multiple roster members resolve to the same Liquipedia page: {name}")
        seen_pages.add(page_key)
        if "database_name" in player:
            require_text(player["database_name"], f"{name}.database_name")
        validate_date(player.get("birth_date"), f"{name}.birth_date")
        if type(player.get("is_eligible")) is not bool:
            raise ValueError(f"{name}.is_eligible must be true or false.")
        validate_image(player.get("image"), f"{name}.image")
        history = player.get("team_history")
        images = player.get("team_images")
        if not isinstance(history, list) or not history:
            raise ValueError(f"{name}.team_history must be a non-empty list.")
        for team_name in history:
            require_text(team_name, f"{name}.team_history entry")
        if not isinstance(images, list) or len(images) != min(3, len(history)):
            raise ValueError(f"{name}.team_images must align with the last three history entries.")
        for image in images:
            validate_image(image, f"{name}.team_images entry")

    if not any(player["is_eligible"] for player in players):
        raise ValueError("Refusing to publish a snapshot with no eligible players.")
    return data
