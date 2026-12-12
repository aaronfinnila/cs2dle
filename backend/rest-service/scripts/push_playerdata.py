"""Publish reviewed playerdata.json to PostgreSQL database"""

import argparse
import os
import sys

import psycopg2
from dotenv import load_dotenv
from psycopg2.extras import Json

from playerdata_common import SERVICE_DIR, read_json, validate_playerdata


def database_config():
    load_dotenv(SERVICE_DIR / ".env")
    names = ("DB_NAME", "DB_USER", "DB_PASSWORD", "DB_HOST", "DB_PORT")
    missing = [name for name in names if not os.getenv(name)]
    if missing:
        raise ValueError(f"Missing database configuration: {', '.join(missing)}")
    return {
        "dbname": os.environ["DB_NAME"],
        "user": os.environ["DB_USER"],
        "password": os.environ["DB_PASSWORD"],
        "host": os.environ["DB_HOST"],
        "port": os.environ["DB_PORT"],
        "sslmode": os.getenv("DB_SSLMODE", "require"),
        "connect_timeout": 15,
        "application_name": "cs2dle-playerdata-publisher",
    }


def match_existing_players(players, existing):
    by_name = {}
    for player_id, name in existing:
        by_name.setdefault(name.casefold(), set()).add(player_id)
    matches = []
    used_ids = set()
    for player in players:
        # An explicit mapping overrides both nickname and page-title matching.
        names = (
            [player["database_name"]] if "database_name" in player
            else [
                player["name"], player["liquipedia_page"],
                player["liquipedia_page"].replace(" ", "_"),
            ]
        )
        ids = set()
        for name in names:
            ids.update(by_name.get(name.casefold(), set()))
        if len(ids) > 1:
            raise ValueError(
                f"Ambiguous database match for {player['name']}. Set database_name to the "
                "existing name in playerdata.json; resolve case-insensitive duplicates in the DB."
            )
        if "database_name" in player and not ids:
            raise ValueError(
                f"The database_name mapping for {player['name']} matches no existing row. "
                "Correct it, or remove database_name if this is genuinely a new player."
            )
        player_id = next(iter(ids), None)
        if player_id is not None:
            if player_id in used_ids:
                raise ValueError(f"Multiple profiles map to the same database player: {player['name']}")
            used_ids.add(player_id)
        matches.append((player, player_id))
    return matches


def publish(connection, players):
    inserted = 0
    # A single transaction: failures roll back profile changes AND eligibility.
    with connection:
        with connection.cursor() as cursor:
            # Prevent simultaneous imports/profile writes from changing the matching set.
            cursor.execute("LOCK TABLE public.players IN SHARE ROW EXCLUSIVE MODE")
            cursor.execute("SELECT id, name FROM public.players")
            matches = match_existing_players(players, cursor.fetchall())
            cursor.execute("UPDATE public.players SET is_eligible = false WHERE is_eligible IS TRUE")
            for player, player_id in matches:
                values = (
                    player["country"],
                    player["birth_date"],
                    player["team"],
                    player["roles"],
                    player["image"],
                    Json(player["team_history"]),
                    Json(player["team_images"]),
                    player["is_eligible"],
                )
                if player_id is not None:
                    cursor.execute("""
                        UPDATE public.players SET
                            country = %s,
                            birth_date = %s,
                            team = %s,
                            roles = %s,
                            image = COALESCE(%s, image),
                            team_history = %s,
                            team_images = %s,
                            is_eligible = %s,
                            updated_at = CURRENT_TIMESTAMP
                        WHERE id = %s
                    """, (*values, player_id))
                else:
                    cursor.execute("""
                        INSERT INTO public.players
                            (name, country, birth_date, team, roles, image,
                             team_history, team_images, is_eligible)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """, (player["name"], *values))
                    inserted += 1
    return inserted


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=lambda value: SERVICE_DIR / value, default=SERVICE_DIR / "playerdata.json")
    args = parser.parse_args()
    # Validate everything before opening a database connection. Empty placeholders fail here.
    data = validate_playerdata(read_json(args.input))
    config = database_config()
    print(
        f"Publishing {len(data['players'])} profiles from VRS {data['vrs']['standings_date']} "
        f"to {config['host']}/{config['dbname']}...",
        flush=True,
    )
    connection = psycopg2.connect(**config)
    try:
        inserted = publish(connection, data["players"])
    finally:
        connection.close()
    eligible = sum(player["is_eligible"] for player in data["players"])
    print(
        f"Committed {len(data['players'])} profiles ({inserted} new); {eligible} eligible. "
        "All players outside this snapshot are now ineligible."
    )
    if inserted:
        print("New players need rating, majors and top20 values maintained separately.")
    print("Existing IDs, names, ratings, majors and top20 values were preserved.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, psycopg2.Error) as error:
        print(f"Publish failed; no partial import was committed: {error}", file=sys.stderr)
        sys.exit(1)
