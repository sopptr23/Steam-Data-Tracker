# Steam Data Tracker

Steam Data Tracker finds games that are actually similar to the ones you like, then tracks how that group of games is doing on Steam every day: player counts, ratings, prices, and what players say in reviews. It's a daily Python ETL job that loads data from four sources into PostgreSQL with SQL, plus a FastAPI backend and React web app on top.

![Group overview page](docs/images/group-overview.png)

## Why I Built This

I wanted to find new games to play that were similar to ones I already liked. Steam's tags make that harder than it should be. They're very broad ("Multiplayer", "Co-op", "Indie"), so browsing by tag brings back thousands of games that have nothing in common.

As a case study, I used **friendslop**. [Friendslop](https://en.wikipedia.org/wiki/Friendslop) is internet slang for cheap, simple multiplayer games that are mostly fun because you're playing them with friends: think *Lethal Company*, *R.E.P.O.*, and *PEAK*. They usually have low-fi 3D graphics, proximity voice chat, and lots of physics chaos, and they're easy for anyone to pick up. The term started as a joke in 2025, but it stuck, and some developers (like PEAK's) now use it themselves. Steam has no "friendslop" tag, so it was a good test for whether this tool could find a genre that Steam's own tags can't.

## How It Works

1. **Make a group.** Pick 2 to 10 games you like (the "seeds").
2. **Find similar games.** The app combines the seeds' Steam user tags into one tag profile, searches the store with it, and keeps the 100 closest matches.
3. **Collect daily.** A Python collector extracts fresh numbers for every game, cleans them up (owner ranges into numbers, hourly player counts into daily peaks), and loads them into Postgres with SQL upserts.
4. **Browse the trends.** SQL queries turn the stored history into each group's page: stats, a 30 day player chart, the week's biggest movers, review likes and dislikes, and a CSV export.

![Data pipeline](docs/images/pipeline.png)

## Features

- **Similarity matching:** Finds games by their weighted Steam user tags, not by genre. Every match shows a score from 0 to 100%.
- **Group overview:** Total peak players, average rating, average price, a 30 day peak player chart, and the biggest movers this week.
- **Review insights:** The words and phrases that show up much more in positive reviews than in negative ones, and the other way around.
- **Games table:** All 100 games, sortable by match, players, rating, review count, or price.
- **CSV export:** Download any group's data for your own analysis.
- **Auto refresh:** A new or edited group starts collecting right away in the background, so its page fills in within a few minutes.

![Picking seed games for a group](docs/images/edit-group.png)

## Case Study: Friendslop

I seeded the group with 8 games: *Among Us*, *Lethal Company*, *R.E.P.O.*, *PEAK*, *Gamble With Your Friends*, *How to Fish*, *MECCHA CHAMELEON*, and *Scam With Your Friends*.

The top match was *Content Warning* (74.9%), which is about as friendslop as it gets. The rest of the list was mostly small co-op games I'd never heard of, like *YAPYAP*, *Pratfall*, and *Rat Game*, which was the whole point.

![Games in the friendslop group](docs/images/group-games.png)

The review comparison backed up the definition. The word that shows up most in positive reviews is "friends" (279 reviews). Negative reviews lean on "boring" and "unplayable", which fits games that are only fun with the right group and can be rough around the edges.

![What players like and don't like](docs/images/group-reviews.png)

*Numbers are from late November 2026 and change daily.*

## Tech Stack

- **Collector:** Python 3.11, `requests`, `psycopg`
- **Database:** PostgreSQL on Supabase, plain SQL (no ORM) for the schema, loads, and analytics queries
- **API:** FastAPI, Uvicorn
- **Frontend:** React 19, TypeScript, Vite, React Router (plain CSS, no UI library)
- **Testing:** pytest, Vitest, React Testing Library, Ruff
- **Data sources:** Steam Store and Community hub, SteamSpy, SteamCharts (no API keys needed)

## Project Structure

```
Steam-Data-Tracker/
├── collector/
│   ├── steam.py, steamspy.py,   # One client per data source
│   │   steamcharts.py, community.py
│   ├── http_client.py           # Shared client: per-site rate limits, retries, backoff
│   ├── similarity.py            # Tag profile, store search, similarity scoring
│   ├── review_words.py          # Likes and dislikes from review text
│   ├── daily.py                 # The daily collection run
│   ├── dashboard.py             # Numbers for the group page and CSV export
│   └── migrate.py               # Applies db/migrations/ in order
├── api/
│   ├── main.py                  # FastAPI routes under /api
│   └── refresh.py               # Background collection after a group is saved
├── web/src/
│   ├── pages/                   # Groups list, new/edit group, group page
│   └── components/              # Chart, stats strip, games table
├── db/migrations/               # Numbered SQL migrations
├── tests/                       # pytest tests with saved Steam responses
└── scripts/schedule_daily.ps1   # Windows scheduled task for the daily run
```

## Technical Details

### Similarity matching (`collector/similarity.py`)

- **Tag profile:** Each seed's tags come with weights (how many players applied them). The weights are averaged across the seeds, so tags most seeds share end up strongest.
- **Search:** The store is searched with the profile's top 3 tags, alone and in pairs. Generic tags like "Singleplayer" or "Indie" are skipped, since nearly every game has them.
- **Scoring:** Each candidate gets a cosine similarity score against the profile. Generic tags count at 0.2x, so two games don't look alike just because both are "Multiplayer". Games with fewer than 10 reviews are dropped as noise.

### Daily collection (`collector/daily.py`)

- **Batched where possible:** Ratings, tags, and prices come from a few large batched requests. Player counts, SteamSpy, and SteamCharts are one request per game.
- **Staggered work:** Store details refresh weekly. Reviews are collected for about 50 games per run, so each game gets fresh reviews about once a week.
- **Fault tolerant:** One game failing is logged and skipped, never stopping the run.
- **Polite to sources:** A shared HTTP client enforces per-site rate limits (SteamSpy asks for 1 request per second) and retries with backoff.

### Review insights (`collector/review_words.py`)

For every word and two-word phrase, the app counts how many positive and negative reviews mention it. A phrase is a "like" when it shows up in a much bigger share of positive reviews, and a "dislike" when it's the reverse. Filler words are skipped. No reviewer names or IDs are stored.

### Database and SQL

Everything is stored in PostgreSQL, and every read and write is a hand-written SQL query run through `psycopg` (no ORM).

- **Schema:** `games`, `segments` (groups), `game_segments`, `tags`, `reviews`, and `game_snapshots`, a daily time series with one row per game per day. Foreign keys, `CHECK` constraints (no negative counts or prices), and indexes keep the data clean and the joins fast.
- **Migrations:** 10 numbered `.sql` files. `collector/migrate.py` applies them in order and stores each file's checksum, so an already-applied migration can't be quietly edited.
- **Idempotent loads:** Snapshots load with `INSERT ... ON CONFLICT (app_id, snapshot_date) DO UPDATE`, so rerunning a day updates its row instead of duplicating it. `COALESCE(EXCLUDED.col, game_snapshots.col)` keeps the saved value when a source returns nothing.
- **Analytics queries:** The group page comes straight from SQL. `LEFT JOIN LATERAL` gets each game's latest non-null reading, a CTE with `FILTER` aggregates compares this week's average peak to last week's (the movers), and a `GROUP BY` date builds the 30 day chart.
- **Transactions:** Saving a group writes to several tables in one transaction, so it saves completely or not at all.
- **Data correctness:** Prices are integer cents plus a currency code (no floating point errors). Today's peak isn't final yet, so the chart and movers only use finished days.
- **Security:** Values always go in as query parameters, never string-built SQL. Row-level security is on for every table with no policies, so Supabase's public API can't read anything.
- **Tested:** SQL tests run every migration against a throwaway Postgres database and check the upsert and constraints (`tests/sql/`).

## Getting Started

### Prerequisites

- Python 3.11+
- Node.js 20.19+
- A PostgreSQL database (I use a free Supabase project)

### Installation

```bash
git clone https://github.com/sopptr23/Steam-Data-Tracker.git
cd Steam-Data-Tracker
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt
cd web && npm install && cd ..
```

Copy `env.example` to `.env` and set `DATABASE_URL` to your Postgres connection string. Then create the tables:

```bash
.venv/Scripts/python -m collector.migrate --apply
```

### Running the App

```bash
.venv/Scripts/python -m api
```

This starts the API (port 8000) and the web app together. Open http://localhost:5173 and make your first group.

### Running the Collector

```bash
.venv/Scripts/python -m collector                    # Full run, about 15 to 20 minutes
.venv/Scripts/python -m collector --review-games 0   # Skip reviews, a few minutes
```

To run it every day on Windows:

```bash
powershell -ExecutionPolicy Bypass -File scripts/schedule_daily.ps1
```

### Running Tests

```bash
.venv/Scripts/python -m pip install -r requirements-dev.txt
.venv/Scripts/python -m pytest
cd web && npm test && npm run typecheck
```

## Project Status

A portfolio project and a tool I actually use. The friendslop group is collected daily.

## Future Improvements

- Re-match groups weekly so new releases join automatically
- Compare two groups side by side
- Price history and sale tracking per game
- Deploy it so it runs without my computer on

## Contributors

Built by Sophie Truong.

## License

This is a private/portfolio project and is not licensed for public or commercial use.
