# Cricket Stats DB — Backend

Ball-by-ball cricket statistics engine. Stores every delivery from Cricsheet
data (or scraped from Cricinfo) and computes SHD-style stats with deep filters:
phase, over range, batting position, opponent, venue, year, innings, and more.

## What it does

- **Stores every ball** in a Postgres `deliveries` table (one row per delivery)
- Every stat = a live SQL aggregation, so any filter combination works
- Supports: batting/bowling leaderboards, player splits (by year/opponent/venue/
  phase/position/innings), H2H (batter vs bowler), recent form, partnerships,
  fastest-to-X-runs
- Data sources: Cricsheet ZIP upload, Cricinfo match/series scraping, Statsguru table scraping

## Files

| File | Purpose |
|------|---------|
| `main.py` | FastAPI app — all API endpoints |
| `db.py` | Postgres schema + connection pool + insert/status |
| `cricsheet.py` | Parses Cricsheet JSON → ball rows (phase, position, wickets) |
| `queries.py` | The query engine — flexible WHERE builder + all stat views |
| `scraper.py` | Cricinfo (ball-by-ball API) + Statsguru (HTML table) scrapers |
| `requirements.txt` | Python dependencies |
| `Procfile` | Railway start command |

## Deploy to Railway (step by step)

1. **Create a Railway account** at railway.app (free to start)

2. **New Project → Deploy from GitHub repo**
   - Push this `cricket-backend` folder to a GitHub repo first, OR
   - Use Railway's "Empty Project" then drag-drop / CLI deploy

3. **Add a PostgreSQL database**
   - In your project: New → Database → PostgreSQL
   - Railway auto-creates a `DATABASE_URL` variable and links it

4. **Add environment variable** (optional but recommended)
   - Variables tab → New Variable
   - `API_KEY` = some-long-random-string-you-choose
   - This protects your load/clear endpoints. Leave unset to allow open access.

5. **Deploy** — Railway detects Python, installs `requirements.txt`, runs the Procfile

6. **Get your URL** — Settings → Networking → Generate Domain
   - You'll get something like `https://cricket-backend-production.up.railway.app`

7. **Enter URL + API key in the frontend** (Settings ⚙ button)

## Storage note

Ball-by-ball data is large:
- Men's T20Is: ~1.5M deliveries (~1 GB)
- + IPL: another ~1.5M
- + ODIs: ~2M
- Tests are huge (each match = thousands of balls)

Railway's free Postgres is 1 GB. For full coverage you'll want the paid tier
(~$5/mo for more storage), OR load selectively — e.g. just T20Is + IPL +
women's T20Is and skip Tests.

## Local testing

```bash
pip install -r requirements.txt
export DATABASE_URL="postgresql://user:pass@localhost:5432/cricket"
uvicorn main:app --reload
```

Then open `cricket-frontend.html` and point Settings at `http://localhost:8000`.

## API endpoints

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/status` | Match/delivery counts |
| GET | `/filters` | Teams, venues, competitions, players |
| POST | `/load/cricsheet` | Upload a Cricsheet ZIP (multipart file) |
| POST | `/load/cricinfo/match` | Scrape one match `{url}` |
| POST | `/load/cricinfo/series` | Scrape a whole series `{url}` |
| POST | `/load/statsguru` | Scrape a Statsguru table `{url}` (returns, doesn't store) |
| GET | `/batting` | Batting leaderboard (all filters) |
| GET | `/bowling` | Bowling leaderboard (all filters) |
| GET | `/player/batting/grouped` | Splits: `?player=&group_by=year` |
| GET | `/player/bowling/grouped` | Bowling splits |
| GET | `/h2h` | `?batter=&bowler=&format=` |
| GET | `/form/batting` | `?player=&n=10` |
| GET | `/form/bowling` | `?player=&n=10` |
| GET | `/partnerships` | `?p1=&p2=&format=` |
| GET | `/fastest` | `?player=&target=50` |
| DELETE | `/clear` | Wipe all data |

## Limitations (honest)

- **No ball-tag data**: SHD has human analysts tagging Stroke, Bat Contact,
  Crease Movement, Delivery Length, Pace/Spin per ball. Cricsheet has none of
  this, so those filters can't be built from free data.
- **Bowler pace/spin** is left blank unless you supply a name→type mapping.
- **Cricinfo scraping** uses their internal API. It works but isn't officially
  sanctioned — use gently, don't bulk-hammer it. Cricsheet is the reliable source.
- **Partnerships** are reconstructed from the at-crease pair per ball — a good
  approximation but not identical to official partnership records in edge cases.
