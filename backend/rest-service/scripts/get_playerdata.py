"""Read vrs.json and fetch Liquipedia profiles into playerdata.json"""

import argparse
import json
import os
import re
import sys
import time
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime

import mwparserfromhell
import requests
from dotenv import load_dotenv

from playerdata_common import (
    SERVICE_DIR,
    read_json,
    roster_players,
    utc_now,
    validate_playerdata,
    validate_vrs,
    write_json,
)


API_URL = "https://liquipedia.net/counterstrike/api.php"
CACHE_SECONDS = 24 * 60 * 60


class LiquipediaAPIError(ValueError):
    def __init__(self, error, params):
        self.code = error.get("code")
        title = params.get("page") or params.get("titles")
        context = f" for {title!r}" if title else ""
        super().__init__(f"Liquipedia API error{context}: {error.get('info', error)}")


class InfoboxNotFoundError(ValueError):
    pass


class LiquipediaClient:
    """Single-session API client: >=2s between all requests, >=30s between parses.

    No parallel requests, HTML scraping, proxy rotation or automatic HTTP-adapter retries.
    Successful API responses are cached on disk for 24 hours, including across runs.
    """

    def __init__(self, cache_path=SERVICE_DIR / ".liquipedia_cache.json"):
        load_dotenv(SERVICE_DIR / ".env")
        contact_email = os.getenv("LIQUIPEDIA_CONTACT_EMAIL", "").strip()
        if not contact_email:
            raise ValueError(
                "Set LIQUIPEDIA_CONTACT_EMAIL in backend/rest-service/.env "
                "before fetching Liquipedia data."
            )
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": f"cs2dle/1.0 ({contact_email}) updating player data",
            "Accept-Encoding": "gzip",
        })
        self.cache_path = cache_path
        self.cache = read_json(cache_path) if cache_path.exists() else {}
        self.last_request = None
        self.last_parse = None

    def close(self):
        self.session.close()

    def throttle(self, is_parse):
        now = time.monotonic()
        wait = 0
        if self.last_request is not None:
            wait = max(wait, 2 - (now - self.last_request))
        if is_parse and self.last_parse is not None:
            wait = max(wait, 30 - (now - self.last_parse))
        if wait > 0:
            time.sleep(wait)
        self.last_request = time.monotonic()
        if is_parse:
            self.last_parse = self.last_request

    def request(self, params):
        key = json.dumps(params, sort_keys=True)
        cached = self.cache.get(key)
        if cached and 0 <= time.time() - cached["timestamp"] < CACHE_SECONDS:
            return cached["data"]

        for attempt in range(3):
            self.throttle(params.get("action") == "parse")
            response = self.session.get(
                API_URL, params={**params, "format": "json", "maxlag": 5},
                timeout=30, allow_redirects=False,
            )
            if 300 <= response.status_code < 400:
                raise ValueError("Liquipedia redirected the API request; refusing unthrottled redirects.")
            if response.status_code in (429, 502, 503, 504) and attempt < 2:
                delay = retry_delay(response.headers.get("Retry-After"))
                print(f"\nLiquipedia returned {response.status_code}; waiting {delay:.1f}s.", flush=True)
                time.sleep(delay)
                continue
            response.raise_for_status()
            data = response.json()
            error = data.get("error")
            if error:
                if error.get("code") in ("maxlag", "ratelimited") and attempt < 2:
                    time.sleep(retry_delay(response.headers.get("Retry-After")))
                    continue
                raise LiquipediaAPIError(error, params)
            if "warnings" in data:
                print(f"\nLiquipedia API warning: {data['warnings']}", file=sys.stderr)
            self.cache[key] = {"timestamp": time.time(), "data": data}
            write_json(self.cache_path, self.cache)
            return data
        raise ValueError("Liquipedia retry limit reached.")

    def page(self, title):
        data = self.request({
            "action": "parse", "page": title, "prop": "wikitext", "redirects": 1
        })
        parsed = data.get("parse", {})
        text = parsed.get("wikitext", {}).get("*", "")
        if not text:
            raise ValueError(f"No wikitext for {title}; check liquipedia_page in vrs.json.")
        return parsed.get("title", title), text

    def image(self, filename):
        if not filename:
            return None
        filename = re.sub(r"^(?:File|Image):", "", filename, flags=re.IGNORECASE).strip()
        data = self.request({
            "action": "query", "titles": f"File:{filename}",
            "prop": "imageinfo", "iiprop": "url",
        })
        for page in data.get("query", {}).get("pages", {}).values():
            if page.get("imageinfo"):
                return page["imageinfo"][0].get("url")
        return None


def retry_delay(value):
    """Honor both delta-seconds and HTTP-date Retry-After headers."""
    if value:
        try:
            return max(30, float(value))
        except ValueError:
            try:
                return max(30, (
                    parsedate_to_datetime(value) - datetime.now(timezone.utc)
                ).total_seconds())
            except (TypeError, ValueError, OverflowError):
                pass
    return 30


def plain_text(value):
    code = mwparserfromhell.parse(str(value))
    # Team/role templates can otherwise disappear entirely when stripping wiki markup.
    for template in list(code.filter_templates()):
        if str(template.name).strip().casefold() in ("team", "role") and template.has("1"):
            code.replace(template, str(template.get("1").value).strip())
    return code.strip_code().strip()


def infobox(wikitext, kind):
    expected = f"infobox {kind}"
    for template in mwparserfromhell.parse(wikitext).filter_templates():
        if str(template.name).strip().casefold() == expected:
            return template
    raise InfoboxNotFoundError(
        f"No {expected}; check the Liquipedia page mapping (possibly ambiguous)."
    )


def field(template, name):
    return str(template.get(name).value).strip() if template.has(name) else ""


def team_history(value):
    code = mwparserfromhell.parse(value)
    history_templates = [
        template for template in code.filter_templates()
        if str(template.name).strip().casefold() == "th"
    ]
    teams = []
    for template in history_templates:
        # {{TH|date range|team|role}}, occasionally with named team/role parameters.
        team = field(template, "team") or field(template, "2")
        role = (field(template, "role") or field(template, "3")).casefold()
        if team and not any(status in role for status in ("substitute", "inactive", "stand-in")):
            teams.append(plain_text(team))
    if not history_templates:
        # Support the old script's plain/comma-separated history representation.
        # Never reinterpret excluded TH rows (or their headings) as team names.
        teams = [plain_text(item) for item in re.split(r",|\n", value) if item.strip()]
    # Preserve return spells: A -> B -> A must still end with A.
    result = []
    for team in teams:
        if team and (not result or team != result[-1]):
            result.append(team)
    return result


def fetch_team_image(client, team, cache):
    if team not in cache:
        try:
            _, text = client.page(team)
            template = infobox(text, "team")
        except LiquipediaAPIError as error:
            if error.code != "missingtitle":
                raise
            print(f"\nWarning: no team page for {team!r}; using a null logo.", file=sys.stderr)
            cache[team] = None
        except InfoboxNotFoundError:
            print(f"\nWarning: no team infobox for {team!r}; using a null logo.", file=sys.stderr)
            cache[team] = None
        else:
            cache[team] = client.image(field(template, "image"))
    return cache[team]


def normalize_birth_date(value):
    value = plain_text(value)
    if not re.fullmatch(r"\d{4}-\d{1,2}-\d{1,2}", value):
        raise ValueError(f"Invalid birth_date: {value!r}")
    return date(*map(int, value.split("-"))).isoformat()


def fetch_player_data(client, team, player, team_images):
    canonical_page, text = client.page(player["liquipedia_page"])
    template = infobox(text, "player")
    current_team = plain_text(field(template, "team")) or team["name"]
    history = team_history(field(template, "team_history"))
    if not history or history[-1] != current_team:
        history.append(current_team)

    data = {
        "name": player["name"],
        "liquipedia_page": canonical_page,
        "vrs_rank": team["rank"],
        "vrs_team": team["name"],
        "country": plain_text(field(template, "country")),
        "birth_date": normalize_birth_date(field(template, "birth_date")),
        "team": current_team,
        "roles": plain_text(field(template, "roles")),
        "image": client.image(field(template, "image")),
        "team_history": history,
        "team_images": [
            fetch_team_image(client, name, team_images) for name in history[-3:]
        ],
        "is_eligible": True,
    }
    if "database_name" in player:
        data["database_name"] = player["database_name"]
    return data


def format_duration(seconds):
    seconds = max(0, round(seconds))
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    if hours:
        return f"{hours}h {minutes}m {seconds}s"
    if minutes:
        return f"{minutes}m {seconds}s"
    return f"{seconds}s"


def print_remaining(completed, total, started):
    remaining = (
        (time.monotonic() - started) / completed * (total - completed)
        if completed else total * 60
    )
    message = f"Estimated time remaining: ~{format_duration(remaining)}"
    print(f"\r{message:<70}", end="", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=lambda value: SERVICE_DIR / value, default=SERVICE_DIR / "vrs.json")
    parser.add_argument("--output", type=lambda value: SERVICE_DIR / value, default=SERVICE_DIR / "playerdata.json")
    args = parser.parse_args()
    if args.input.resolve() == args.output.resolve():
        raise ValueError("The VRS input and playerdata output must be different files.")
    vrs = validate_vrs(read_json(args.input))
    result = {
        "schema_version": 1,
        "complete": False,
        "fetched_at": utc_now(),
        "vrs": vrs,
        "players": [],
    }
    failures = []
    client = LiquipediaClient()
    images = {}
    players = roster_players(vrs)
    started = time.monotonic()
    try:
        print_remaining(0, len(players), started)
        for completed, (team, player) in enumerate(players, start=1):
            try:
                result["players"].append(fetch_player_data(client, team, player, images))
            except (ValueError, requests.RequestException) as error:
                failures.append(player["name"])
                print(f"\nFailed: {player['name']}: {error}", file=sys.stderr)
                # Do not keep hitting a service that is blocking/rate-limiting us.
                if isinstance(error, requests.HTTPError) and error.response.status_code in (403, 429):
                    raise
                if isinstance(error, LiquipediaAPIError) and error.code == "ratelimited":
                    raise
            print_remaining(completed, len(players), started)
    finally:
        client.close()
        print(flush=True)

    if failures:
        raise ValueError(
            f"{len(failures)} profile(s) failed ({', '.join(failures)}). "
            f"{args.output} was not changed; see the errors above and rerun after fixing them."
        )
    result["complete"] = True
    validate_playerdata(result)
    result["fetched_at"] = utc_now()
    write_json(args.output, result)
    print(f"Saved {len(result['players'])} profiles to {args.output}. Review before publishing.")
    print("Existing rating/majors/top20 values will not be changed by the publisher.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, requests.RequestException) as error:
        print(f"Player fetch failed: {error}", file=sys.stderr)
        sys.exit(1)
