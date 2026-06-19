import io, json, os, time, zipfile
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware

import cricsheet, db, queries, scraper

app = FastAPI(title="Cricket Stats DB (ball-by-ball)", version="2.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True,
                   allow_methods=["*"], allow_headers=["*"])

API_KEY = os.environ.get("API_KEY", "")

@app.on_event("startup")
async def startup():
    db.init()

def _check(req: Request):
    if API_KEY and req.headers.get("X-API-Key") != API_KEY:
        raise HTTPException(401, "Invalid or missing API key")

# -- health / status --
@app.get("/")
def root(): return {"status": "ok", "service": "Cricket Stats DB", "mode": "ball-by-ball"}

@app.get("/status")
def status(): return db.get_stats()

@app.get("/filters")
def filters(): return db.get_filters()

# -- LOAD: Cricsheet ZIP --
@app.post("/load/cricsheet")
async def load_cricsheet(request: Request, file: UploadFile = File(...)):
    _check(request)
    content = await file.read()
    try:
        zf = zipfile.ZipFile(io.BytesIO(content))
    except Exception as e:
        raise HTTPException(400, f"Not a valid ZIP: {e}")
    jfiles = [n for n in zf.namelist() if n.endswith('.json') and not n.startswith('__')]
    loaded = skipped = errors = 0
    for fname in jfiles:
        try:
            data = json.loads(zf.read(fname))
            uid  = os.path.basename(fname).replace('.json', '')
            match_row, rows = cricsheet.parse_match(data, uid)
            ok = db.insert_match(match_row, rows)
            loaded += 1 if ok else 0
            skipped += 0 if ok else 1
        except Exception:
            errors += 1
    return {"loaded": loaded, "skipped": skipped, "errors": errors, "total": len(jfiles)}

# -- LOAD: Cricinfo match / series --
@app.post("/load/cricinfo/match")
async def load_match(request: Request, payload: dict):
    _check(request)
    url = (payload.get("url") or "").strip()
    if not url: raise HTTPException(400, "url is required")
    try:
        match_row, rows = scraper.scrape_match_url(url)
        ok = db.insert_match(match_row, rows)
        return {"status": "ok", "match": match_row['match_uid'],
                "deliveries": len(rows), "new": ok}
    except Exception as e:
        raise HTTPException(400, str(e))

@app.post("/load/cricinfo/series")
async def load_series(request: Request, payload: dict):
    _check(request)
    url = (payload.get("url") or "").strip()
    if not url: raise HTTPException(400, "url is required")
    try:
        info = scraper.scrape_series_url(url)
    except Exception as e:
        raise HTTPException(400, f"Could not read series: {e}")
    loaded = skipped = errors = 0
    for murl in info.get("match_urls", []):
        try:
            match_row, rows = scraper.scrape_match_url(murl)
            ok = db.insert_match(match_row, rows)
            loaded += 1 if ok else 0
            skipped += 0 if ok else 1
        except Exception:
            errors += 1
        time.sleep(1)
    return {"status": "ok", "total": info.get("total", 0),
            "loaded": loaded, "skipped": skipped, "errors": errors}

# -- LOAD: Statsguru (returns table, not stored) --
@app.post("/load/statsguru")
async def load_statsguru(payload: dict):
    url = (payload.get("url") or "").strip()
    if not url: raise HTTPException(400, "url is required")
    if "espncricinfo.com" not in url:
        raise HTTPException(400, "Only espncricinfo.com URLs supported")
    try:
        return scraper.scrape_statsguru(url)
    except Exception as e:
        raise HTTPException(400, str(e))

# -- QUERIES: leaderboards --
def _filters_from_query(**kw):
    return {k: v for k, v in kw.items() if v not in (None, "")}

@app.get("/batting")
def batting(format: str = None, team: str = None, opp: str = None,
            venue: str = None, comp: str = None, phase: str = None,
            bowl_type: str = None, inning: int = None,
            year_from: int = None, year_to: int = None,
            over_from: int = None, over_to: int = None,
            pos_from: int = None, pos_to: int = None, min_runs: int = 0):
    f = _filters_from_query(format=format, team=team, opp=opp, venue=venue,
        comp=comp, phase=phase, bowl_type=bowl_type, inning=inning,
        year_from=year_from, year_to=year_to, over_from=over_from,
        over_to=over_to, pos_from=pos_from, pos_to=pos_to)
    return queries.batting_leaderboard(f, min_runs or 0)

@app.get("/bowling")
def bowling(format: str = None, team: str = None, opp: str = None,
            venue: str = None, comp: str = None, phase: str = None,
            bowl_type: str = None, inning: int = None,
            year_from: int = None, year_to: int = None,
            over_from: int = None, over_to: int = None, min_wkts: int = 0):
    f = _filters_from_query(format=format, team=team, opp=opp, venue=venue,
        comp=comp, phase=phase, bowl_type=bowl_type, inning=inning,
        year_from=year_from, year_to=year_to, over_from=over_from, over_to=over_to)
    return queries.bowling_leaderboard(f, min_wkts or 0)

# -- QUERIES: grouped single-player views --
@app.get("/player/batting/grouped")
def pbg(player: str, group_by: str = "year", format: str = None,
        venue: str = None, comp: str = None, phase: str = None,
        bowl_type: str = None, year_from: int = None, year_to: int = None):
    f = _filters_from_query(format=format, venue=venue, comp=comp,
        phase=phase, bowl_type=bowl_type, year_from=year_from, year_to=year_to)
    return queries.player_batting_grouped(player, group_by, f)

@app.get("/player/bowling/grouped")
def pbowlg(player: str, group_by: str = "year", format: str = None,
           venue: str = None, comp: str = None, phase: str = None,
           year_from: int = None, year_to: int = None):
    f = _filters_from_query(format=format, venue=venue, comp=comp,
        phase=phase, year_from=year_from, year_to=year_to)
    return queries.player_bowling_grouped(player, group_by, f)

# -- QUERIES: H2H / form / partnerships / fastest --
@app.get("/h2h")
def h2h(batter: str = None, bowler: str = None, format: str = None):
    f = _filters_from_query(format=format)
    return queries.h2h(batter, bowler, f)

@app.get("/form/batting")
def fb(player: str, format: str = None, n: int = 10):
    return queries.form_batting(player, format, n)

@app.get("/form/bowling")
def fbo(player: str, format: str = None, n: int = 10):
    return queries.form_bowling(player, format, n)

@app.get("/partnerships")
def part(p1: str, p2: str = None, format: str = None):
    return queries.partnerships(p1, p2, format)

@app.get("/fastest")
def fastest(player: str, target: int = 50, format: str = None):
    return queries.fastest_to_x(player, format, target)

# -- admin --
@app.delete("/clear")
async def clear(request: Request):
    _check(request)
    db.clear_all()
    return {"status": "ok"}
