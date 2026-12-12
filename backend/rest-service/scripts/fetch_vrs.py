"""Fetch Valve's latest published global Top 30 into vrs.json"""

import argparse
import re
import sys
from datetime import date

import requests

from playerdata_common import SERVICE_DIR, read_json, utc_now, validate_vrs, write_json


REPOSITORY = "ValveSoftware/counter-strike_regional_standings"
API_URL = f"https://api.github.com/repos/{REPOSITORY}"


def get_json(session, url, **params):
    response = session.get(url, params=params, timeout=30)
    response.raise_for_status()
    return response.json()


def latest_standings(session):
    # Pin all discovery and the final download to the same commit.
    commit = get_json(session, f"{API_URL}/git/ref/heads/main")["object"]["sha"]
    folders = get_json(session, f"{API_URL}/contents/live", ref=commit)
    years = sorted(
        (
            entry["name"] for entry in folders
            if entry["type"] == "dir"
            and re.fullmatch(r"\d{4}", entry["name"])
            and int(entry["name"]) <= date.today().year
        ),
        reverse=True,
    )
    for year in years:
        files = get_json(session, f"{API_URL}/contents/live/{year}", ref=commit)
        candidates = []
        for entry in files:
            match = re.fullmatch(r"standings_global_(\d{4}_\d{2}_\d{2})\.md", entry["name"])
            if entry["type"] == "file" and match:
                standings_date = date.fromisoformat(match[1].replace("_", "-"))
                if standings_date <= date.today():
                    candidates.append((standings_date, entry["path"]))
        if candidates:
            standings_date, path = max(candidates)
            url = f"https://raw.githubusercontent.com/{REPOSITORY}/{commit}/{path}"
            response = session.get(url, timeout=30)
            response.raise_for_status()
            return standings_date.isoformat(), url, response.text
    raise ValueError("No published global standings snapshot was found.")


def parse_standings(markdown):
    teams = []
    for line in markdown.splitlines():
        columns = [column.strip() for column in line.strip().strip("|").split("|")]
        if len(columns) < 4 or not columns[0].isdigit():
            continue
        rank = int(columns[0])
        if 1 <= rank <= 30:
            teams.append({
                "rank": rank,
                "name": columns[2],
                "players": [
                    {"name": name.strip(), "liquipedia_page": name.strip()}
                    for name in columns[3].split(",")
                    if name.strip()
                ],
            })
    return sorted(teams, key=lambda team: team["rank"])


def preserve_aliases(teams, previous):
    """Keep manually corrected page/database names when refreshing the snapshot."""
    aliases = {
        player["name"].casefold(): player
        for team in previous.get("teams", [])
        for player in team.get("players", [])
    }
    for team in teams:
        for player in team["players"]:
            previous_player = aliases.get(player["name"].casefold(), {})
            for field in ("liquipedia_page", "database_name"):
                if field in previous_player:
                    player[field] = previous_player[field]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=lambda value: SERVICE_DIR / value, default=SERVICE_DIR / "vrs.json")
    args = parser.parse_args()
    previous = read_json(args.output) if args.output.exists() else {}
    with requests.Session() as session:
        session.headers.update({"User-Agent": "cs2dle-vrs-updater/1.0"})
        standings_date, source_url, markdown = latest_standings(session)
    teams = parse_standings(markdown)
    preserve_aliases(teams, previous)
    snapshot = {
        "schema_version": 1,
        "ranking_source": "Valve Regional Standings",
        "standings_date": standings_date,
        "source_url": source_url,
        "fetched_at": utc_now(),
        "teams": teams,
    }
    validate_vrs(snapshot)
    write_json(args.output, snapshot)
    count = sum(len(team["players"]) for team in teams)
    print(f"Saved 30 teams / {count} players, standings dated {standings_date}, to {args.output}")
    print("Review liquipedia_page values (especially ambiguous nicknames) before fetching profiles.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, requests.RequestException) as error:
        print(f"VRS fetch failed: {error}", file=sys.stderr)
        sys.exit(1)
