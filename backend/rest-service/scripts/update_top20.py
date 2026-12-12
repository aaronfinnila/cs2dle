"""Update best HLTV Top 20 placements from 2013 onward; unlisted players get 0."""

import re
import sys
import unicodedata

import mwparserfromhell
import psycopg2
import requests

from push_playerdata import database_config


API_URL = "https://en.wikipedia.org/w/api.php"
# Lowercase alternative nickname -> canonical nickname; add known name changes here.
ALIASES = {"device": "dev1ce"}


def nickname_key(name):
    name = unicodedata.normalize("NFKC", name)
    name = "".join(char for char in name if unicodedata.category(char) != "Cf")
    key = name.strip().casefold()
    return ALIASES.get(key, key)


def parse_rankings(wikitext):
    section = re.search(
        r"^==\s*HLTV Top 20 players\s*==\s*\n(.*?)(?=^==[^=]|\Z)",
        wikitext, re.MULTILINE | re.DOTALL,
    )
    if not section:
        raise ValueError("Wikipedia's HLTV Top 20 section was not found.")
    blocks = re.split(r"(?m)^\s*'''(\d{4})'''\s*$", section[1])
    best, years = {}, []
    for year, block in zip(blocks[1::2], blocks[2::2]):
        year = int(year)
        if year < 2013:
            continue
        rows = re.findall(r"(?m)^#(?![#*:])\s*(.+)$", block)
        if len(rows) != 20 or year in years:
            raise ValueError(f"Expected one complete list of 20 players for {year}; nothing will be updated.")
        years.append(year)
        seen = set()
        for rank, row in enumerate(rows, start=1):
            code = mwparserfromhell.parse(row)
            for template in reversed(code.filter_templates()):
                if str(template.name).strip().casefold() == "proper name" and template.has("1"):
                    code.replace(template, str(template.get("1").value))
            match = re.search(r'["“]([^"”]+)["”]', code.strip_code())
            if not match:
                raise ValueError(f"Cannot read player #{rank} in {year}; nothing will be updated.")
            key = nickname_key(match[1])
            if not key or key in seen:
                raise ValueError(f"Empty or duplicate nickname in {year}; nothing will be updated.")
            seen.add(key)
            best[key] = min(best.get(key, rank), rank)
    if not years or sorted(years) != list(range(2013, max(years) + 1)):
        raise ValueError("Annual lists must be complete and consecutive starting in 2013.")
    return best, max(years)


def main():
    # Reuse the publisher's .env configuration only; importing it does not publish.
    config = database_config()
    response = requests.get(
        API_URL,
        params={"action": "parse", "page": "HLTV", "prop": "wikitext", "format": "json"},
        headers={"User-Agent": "cs2dle/1.0 (https://cs2dle.org; annual Top 20 update)"},
        timeout=30,
    )
    response.raise_for_status()
    data = response.json()
    if "error" in data:
        raise ValueError(f"Wikipedia API error: {data['error']}")
    best, last_year = parse_rankings(data.get("parse", {}).get("wikitext", {}).get("*", ""))

    changes, unmatched, matched = [], [], set()
    connection = psycopg2.connect(**config)
    try:
        with connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT id, name, top20 FROM public.players FOR UPDATE")
                for player_id, name, old_rank in cursor.fetchall():
                    key = nickname_key(name)
                    if key not in best:
                        unmatched.append(name)
                    else:
                        if key in matched:
                            raise ValueError(f"Multiple database players match {name}; resolve the names first.")
                        matched.add(key)
                    new_rank = best.get(key, 0)
                    if old_rank != new_rank:
                        cursor.execute(
                            "UPDATE public.players SET top20 = %s WHERE id = %s",
                            (new_rank, player_id),
                        )
                        changes.append((name, old_rank, new_rank))
    finally:
        connection.close()

    for name, old_rank, new_rank in changes:
        print(f"{name}: {old_rank} -> {new_rank}")
    print(f"Committed {len(changes)} updates using Wikipedia's complete 2013–{last_year} lists.")
    print(f"{len(matched)} ranked players matched; {len(unmatched)} unlisted players use 0.")
    if unmatched:
        print(f"No ranking match (0): {', '.join(unmatched)}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, requests.RequestException, psycopg2.Error) as error:
        print(f"Top 20 update failed; no partial update was committed: {error}", file=sys.stderr)
        sys.exit(1)
