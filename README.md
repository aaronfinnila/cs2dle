# cs2dle

cs2dle is a guessing game for Counter-Strike 2 professional players. Test your esports knowledge by guessing the pro player based on attributes like nationality, team, age, and role.

**Live Website:** [cs2dle.org](https://cs2dle.org)  

## Features

- **Player to Guess:** A new pro player appears on every page refresh.
- **Attribute Clues:** Get feedback on your guesses based on:
  - Nationality
  - Team
  - Rating
  - Roles
  - Majors Won
  - Highest Top20 Placement
  - Age
- **Player Database:** Comprehensive database of top tier CS2 professionals.

## Tech Stack

This project is built as a fullstack application using React for the frontend, Spring Boot for the backend, and PostgreSQL for the database.

### Frontend
- **Framework:** React + TypeScript
- **Build Tool:** Vite
- **Styling:** Tailwind CSS
- **Icons:** Lucide React
- **Animations:** Canvas Confetti

### Backend
- **Framework:** Java Spring Boot
- **Database:** PostgreSQL
- **Build Tool:** Maven

### Data Pipeline
- **Scripting:** Python
- **Source:** Player data is fetched from [Liquipedia](https://liquipedia.net/counterstrike/) using their MediaWiki API
- **Additional Data:** Player ratings and majors won are gathered by hand from [HLTV](https://www.hltv.org). Historical Top 20 placements are updated from Wikipedia.
- **Libraries:** `requests`, `mwparserfromhell`, `psycopg2`

## Getting Started

Follow these instructions to set up the project locally for development.

### Prerequisites
- Node.js & npm
- Java JDK 17+
- PostgreSQL
- Python 3.x

### 1. Database Setup
Create a PostgreSQL database for the application.

```sql
CREATE DATABASE cs2dle;
```

### 2. Backend Setup
Navigate to the backend directory and configure the environment.

```bash
cd backend/rest-service
```

You need to set the following environment variables (or configure them in `application.properties`):
- `DB_URL`: JDBC URL (e.g., `jdbc:postgresql://localhost:5432/cs2dle`)
- `DB_USER`: Database username
- `DB_PASSWORD`: Database password

Run the application:
```bash
./mvnw spring-boot:run
```

### 3. Frontend Setup
Navigate to the frontend directory.

```bash
cd frontend
```

Install dependencies and start the development server:
```bash
npm install
npm run dev
```

### 4. Player Data Updates

Run the scripts in this order:

1. **`python scripts/fetch_vrs.py`** fetches Valve's global Top 30 teams and rosters and saves them in **`vrs.json`**.
2. **`python scripts/get_playerdata.py`** reads `vrs.json`, fetches those players' data from Liquipedia, and replaces **`playerdata.json`** only after the entire result passes validation. Failed or interrupted runs leave the previous file unchanged; errors are printed to the terminal, not stored in the output.
3. **`python scripts/push_playerdata.py`** reads `playerdata.json` and pushes it to the **PostgreSQL database configured in `.env`**.

Only the push script writes to the database.

**Annual Top 20 update:** Run `python scripts/update_top20.py` to fetch the
[annual HLTV lists on Wikipedia](https://en.wikipedia.org/wiki/HLTV#HLTV_Top_20_players)
from **2013 onward** and immediately update each player's best placement
(lowest number) in PostgreSQL using the same `.env` credentials. It changes only
`top20`; players not found in the lists get **0**.
Request/parsing failures abort before any database writes; database errors roll
back the entire update. Known nickname differences can be added to `ALIASES` in the script.

#### Setup

```bash
cd backend/rest-service
python -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate
pip install requests mwparserfromhell python-dotenv psycopg2
cp .env.example .env
```

Fill in the empty database values in `.env` before running `push_playerdata.py`.
Set `LIQUIPEDIA_CONTACT_EMAIL` in `.env` before running `get_playerdata.py`;
this contact email is included in its Liquipedia User-Agent.

`get_playerdata.py` follows [Liquipedia's API terms](https://liquipedia.net/api-terms-of-use), so it is quite slow. Liquipedia fetching waits at least 2 seconds between requests and 30 seconds between
parse requests.
It shows a single estimated-time-remaining line, updated after each player using the average time taken so far.
Successful API responses are cached in `.liquipedia_cache.json` for 24 hours, including
across failed or interrupted runs. Missing historical-team pages or team infoboxes
produce a warning and a `null` team logo instead of failing the player's profile.
Profile failures, access errors and rate limits are not treated as missing logos.

## License & Credits

- **Data Source:** Player data is fetched from [Liquipedia Counter-Strike](https://liquipedia.net/counterstrike/) under the CC-BY-SA 3.0 license.
- **Top 20 Source:** [Wikipedia's HLTV article](https://en.wikipedia.org/wiki/HLTV#HLTV_Top_20_players), under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).
- **Disclaimer:** This project is not affiliated with Valve Corporation or Counter-Strike 2.
