"""
Ball-by-ball database layer.
ONE big `deliveries` table = one row per ball ever bowled.
Every stat is a SQL aggregation over this table with a flexible WHERE builder.
A small `matches` table holds match-level facts (result, toss, target).
"""
import os
from contextlib import contextmanager
import psycopg2
import psycopg2.pool
import psycopg2.extras

_raw = os.environ.get("DATABASE_URL", "")
URL = _raw.replace("postgres://", "postgresql://", 1) if _raw.startswith("postgres://") else _raw

_pool = None

def init():
    global _pool
    _pool = psycopg2.pool.ThreadedConnectionPool(1, 12, dsn=URL)
    _create_tables()

@contextmanager
def conn():
    c = _pool.getconn()
    try:
        yield c
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        _pool.putconn(c)

# -- SCHEMA --------------------------------------------------------------------

def _create_tables():
    sql = """
    CREATE TABLE IF NOT EXISTS matches (
        match_uid     VARCHAR(120) PRIMARY KEY,
        format        VARCHAR(40),
        date          DATE,
        year          SMALLINT,
        venue         VARCHAR(300),
        city          VARCHAR(200),
        comp          VARCHAR(300),
        stage         VARCHAR(120),
        team1         VARCHAR(150),
        team2         VARCHAR(150),
        toss_winner   VARCHAR(150),
        toss_decision VARCHAR(20),
        winner        VARCHAR(150),
        result_type   VARCHAR(60),
        gender        VARCHAR(10)
    );

    CREATE TABLE IF NOT EXISTS deliveries (
        id            BIGSERIAL PRIMARY KEY,
        match_uid     VARCHAR(120),
        format        VARCHAR(40),
        date          DATE,
        year          SMALLINT,
        venue         VARCHAR(300),
        comp          VARCHAR(300),
        stage         VARCHAR(120),
        gender        VARCHAR(10),
        inning        SMALLINT,
        bat_team      VARCHAR(150),
        bowl_team     VARCHAR(150),
        over_no       SMALLINT,
        ball_no       SMALLINT,
        phase         VARCHAR(12),
        batter        VARCHAR(150),
        non_striker   VARCHAR(150),
        bowler        VARCHAR(150),
        bat_pos       SMALLINT,
        bowl_type     VARCHAR(10),
        runs_bat      SMALLINT DEFAULT 0,
        runs_extras   SMALLINT DEFAULT 0,
        runs_total    SMALLINT DEFAULT 0,
        is_wide       BOOLEAN  DEFAULT FALSE,
        is_noball     BOOLEAN  DEFAULT FALSE,
        is_bye        BOOLEAN  DEFAULT FALSE,
        is_legbye     BOOLEAN  DEFAULT FALSE,
        is_four       BOOLEAN  DEFAULT FALSE,
        is_six        BOOLEAN  DEFAULT FALSE,
        is_dot        BOOLEAN  DEFAULT FALSE,
        wicket        BOOLEAN  DEFAULT FALSE,
        out_player    VARCHAR(150),
        dismissal     VARCHAR(40),
        bowler_wicket BOOLEAN  DEFAULT FALSE,
        fielders      VARCHAR(300)
    );

    CREATE INDEX IF NOT EXISTS d_match    ON deliveries(match_uid);
    CREATE INDEX IF NOT EXISTS d_batter   ON deliveries(batter);
    CREATE INDEX IF NOT EXISTS d_bowler   ON deliveries(bowler);
    CREATE INDEX IF NOT EXISTS d_format   ON deliveries(format);
    CREATE INDEX IF NOT EXISTS d_year     ON deliveries(year);
    CREATE INDEX IF NOT EXISTS d_batteam  ON deliveries(bat_team);
    CREATE INDEX IF NOT EXISTS d_phase    ON deliveries(phase);
    CREATE INDEX IF NOT EXISTS d_batpos   ON deliveries(bat_pos);
    CREATE INDEX IF NOT EXISTS d_bowltype ON deliveries(bowl_type);
    CREATE INDEX IF NOT EXISTS d_bat_fmt  ON deliveries(batter, format);
    CREATE INDEX IF NOT EXISTS d_bowl_fmt ON deliveries(bowler, format);
    """
    with conn() as c:
        c.cursor().execute(sql)

# -- INSERT --------------------------------------------------------------------

def insert_match(match_row: dict, deliveries: list) -> bool:
    with conn() as c:
        cur = c.cursor()
        cur.execute("SELECT 1 FROM matches WHERE match_uid = %s", (match_row['match_uid'],))
        if cur.fetchone():
            return False

        cur.execute("""
            INSERT INTO matches
              (match_uid,format,date,year,venue,city,comp,stage,team1,team2,
               toss_winner,toss_decision,winner,result_type,gender)
            VALUES (%(match_uid)s,%(format)s,%(date)s,%(year)s,%(venue)s,%(city)s,
                    %(comp)s,%(stage)s,%(team1)s,%(team2)s,%(toss_winner)s,
                    %(toss_decision)s,%(winner)s,%(result_type)s,%(gender)s)
            ON CONFLICT (match_uid) DO NOTHING
        """, match_row)

        if deliveries:
            cols = ('match_uid','format','date','year','venue','comp','stage','gender',
                    'inning','bat_team','bowl_team','over_no','ball_no','phase',
                    'batter','non_striker','bowler','bat_pos','bowl_type',
                    'runs_bat','runs_extras','runs_total',
                    'is_wide','is_noball','is_bye','is_legbye','is_four','is_six','is_dot',
                    'wicket','out_player','dismissal','bowler_wicket','fielders')
            psycopg2.extras.execute_values(
                cur,
                "INSERT INTO deliveries (" + ",".join(cols) + ") VALUES %s",
                [tuple(d.get(col) for col in cols) for d in deliveries],
                page_size=500
            )
    return True

# -- STATUS / FILTERS ----------------------------------------------------------

def get_stats():
    with conn() as c:
        cur = c.cursor()
        cur.execute("SELECT COUNT(*) FROM matches");    m = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM deliveries"); d = cur.fetchone()[0]
        cur.execute("SELECT format, COUNT(DISTINCT match_uid) FROM matches GROUP BY format ORDER BY 2 DESC")
        by_fmt = {r[0]: r[1] for r in cur.fetchall()}
        return {"matches": m, "deliveries": d, "by_format": by_fmt}

def get_filters():
    with conn() as c:
        cur = c.cursor()
        cur.execute("SELECT DISTINCT bat_team FROM deliveries WHERE bat_team<>'' ORDER BY 1")
        teams = [r[0] for r in cur.fetchall()]
        cur.execute("SELECT DISTINCT venue FROM matches WHERE venue<>'' ORDER BY 1")
        venues = [r[0] for r in cur.fetchall()]
        cur.execute("SELECT DISTINCT comp FROM matches WHERE comp<>'' ORDER BY 1")
        comps = [r[0] for r in cur.fetchall()]
        cur.execute("SELECT DISTINCT batter FROM deliveries WHERE batter<>'' ORDER BY 1 LIMIT 8000")
        bat = [r[0] for r in cur.fetchall()]
        cur.execute("SELECT DISTINCT bowler FROM deliveries WHERE bowler<>'' ORDER BY 1 LIMIT 8000")
        bowl = [r[0] for r in cur.fetchall()]
        return {"teams": teams, "venues": venues, "competitions": comps,
                "players": sorted(set(bat + bowl))}

def clear_all():
    with conn() as c:
        c.cursor().execute("TRUNCATE TABLE deliveries")
        c.cursor().execute("TRUNCATE TABLE matches")
