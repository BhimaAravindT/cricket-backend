"""
Query engine. Every stat = SQL aggregation over `deliveries`.
Flexible WHERE builder supports all Cricsheet-derivable filters.

Batting aggregates from a delivery set:
  runs   = SUM(runs_bat)
  balls  = COUNT(*) FILTER (NOT is_wide)          -- balls faced
  outs   = COUNT(*) FILTER (wicket AND out_player = batter)
  SR     = runs/balls*100 ; Avg = runs/outs
Bowling aggregates:
  runs   = SUM(runs_bat + wides + noballs)         -- charged to bowler
  balls  = COUNT(*) FILTER (NOT is_wide AND NOT is_noball)
  wkts   = COUNT(*) FILTER (wicket AND bowler_wicket)
  Econ   = runs/(balls/6) ; Avg = runs/wkts ; SR = balls/wkts
"""
import psycopg2.extras
from db import conn

# ---- Filter spec: maps API arg -> SQL clause -------------------------------

def build_where(f: dict):
    """f = dict of filter args. Returns (where_sql, params)."""
    cl, p = [], []

    def eq(col, key):
        if f.get(key):
            cl.append(f"{col} = %s"); p.append(f[key])

    eq("format",   "format")
    eq("venue",    "venue")
    eq("comp",     "comp")
    eq("phase",    "phase")
    eq("bowl_type","bowl_type")
    eq("inning",   "inning")

    if f.get("year_from"): cl.append("year >= %s"); p.append(int(f["year_from"]))
    if f.get("year_to"):   cl.append("year <= %s"); p.append(int(f["year_to"]))

    # over range (0-indexed overs)
    if f.get("over_from") is not None and f.get("over_from") != "":
        cl.append("over_no >= %s"); p.append(int(f["over_from"]))
    if f.get("over_to") is not None and f.get("over_to") != "":
        cl.append("over_no <= %s"); p.append(int(f["over_to"]))

    # batting position range
    if f.get("pos_from"): cl.append("bat_pos >= %s"); p.append(int(f["pos_from"]))
    if f.get("pos_to"):   cl.append("bat_pos <= %s"); p.append(int(f["pos_to"]))

    where = ("WHERE " + " AND ".join(cl)) if cl else ""
    return where, p


# Bowler-perspective WHERE (team filters flip)
def build_where_bowl(f: dict):
    cl, p = [], []
    def eq(col, key):
        if f.get(key):
            cl.append(f"{col} = %s"); p.append(f[key])
    eq("format","format"); eq("venue","venue"); eq("comp","comp")
    eq("phase","phase"); eq("bowl_type","bowl_type"); eq("inning","inning")
    if f.get("year_from"): cl.append("year >= %s"); p.append(int(f["year_from"]))
    if f.get("year_to"):   cl.append("year <= %s"); p.append(int(f["year_to"]))
    if f.get("over_from") not in (None,""): cl.append("over_no >= %s"); p.append(int(f["over_from"]))
    if f.get("over_to")   not in (None,""): cl.append("over_no <= %s"); p.append(int(f["over_to"]))
    where = ("WHERE " + " AND ".join(cl)) if cl else ""
    return where, p


# Batting SELECT fragment (reused across group-bys)
BAT_AGG = """
    COUNT(DISTINCT match_uid)                                  AS matches,
    COUNT(DISTINCT (match_uid||'_'||inning))                   AS innings,
    SUM(runs_bat)                                              AS runs,
    COUNT(*) FILTER (WHERE NOT is_wide)                        AS balls,
    COUNT(*) FILTER (WHERE wicket AND out_player = batter)     AS outs,
    COUNT(*) FILTER (WHERE is_four)                            AS fours,
    COUNT(*) FILTER (WHERE is_six)                             AS sixes,
    COUNT(*) FILTER (WHERE is_dot)                             AS dots
"""

BOWL_AGG = """
    COUNT(DISTINCT match_uid)                                          AS matches,
    COUNT(DISTINCT (match_uid||'_'||inning))                           AS innings,
    COUNT(*) FILTER (WHERE NOT is_wide AND NOT is_noball)              AS balls,
    SUM(runs_bat) + COUNT(*) FILTER (WHERE is_wide)
                  + COUNT(*) FILTER (WHERE is_noball)                  AS runs,
    COUNT(*) FILTER (WHERE wicket AND bowler_wicket)                   AS wkts,
    COUNT(*) FILTER (WHERE is_four)                                    AS fours,
    COUNT(*) FILTER (WHERE is_six)                                     AS sixes,
    COUNT(*) FILTER (WHERE is_dot)                                     AS dots
"""

def _bat_row(r):
    runs, balls, outs = r['runs'] or 0, r['balls'] or 0, r['outs'] or 0
    return {
        "matches": r.get('matches'), "innings": r.get('innings'),
        "runs": runs, "balls": balls, "outs": outs,
        "average": round(runs/outs, 2) if outs else None,
        "strike_rate": round(runs/balls*100, 2) if balls else 0.0,
        "fours": r['fours'], "sixes": r['sixes'],
        "dot_pct": round(r['dots']/balls*100, 1) if balls else 0.0,
    }

def _bowl_row(r):
    runs, balls, wkts = r['runs'] or 0, r['balls'] or 0, r['wkts'] or 0
    return {
        "matches": r.get('matches'), "innings": r.get('innings'),
        "overs": f"{balls//6}.{balls%6}", "runs": runs, "wickets": wkts,
        "average": round(runs/wkts, 2) if wkts else None,
        "economy": round(runs/(balls/6), 2) if balls else 0.0,
        "strike_rate": round(balls/wkts, 1) if wkts else None,
        "dot_pct": round(r['dots']/balls*100, 1) if balls else 0.0,
    }

def _run(sql, params):
    with conn() as c:
        cur = c.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute(sql, params)
        return cur.fetchall()

# ---- LEADERBOARDS ----------------------------------------------------------

def batting_leaderboard(f, min_runs=0):
    # team filter applies to bat_team
    where, p = build_where(f)
    if f.get("team"):
        where += (" AND " if where else "WHERE ") + "bat_team = %s"; p.append(f["team"])
    if f.get("opp"):
        where += (" AND " if where else "WHERE ") + "bowl_team = %s"; p.append(f["opp"])
    sql = f"""
        SELECT batter AS player, MAX(bat_team) AS team, {BAT_AGG}
        FROM deliveries {where}
        GROUP BY batter
        HAVING SUM(runs_bat) >= %s
        ORDER BY runs DESC LIMIT 1000
    """
    p2 = p + [min_runs]
    return [{"player": r['player'], "team": r['team'], **_bat_row(r)} for r in _run(sql, p2)]

def bowling_leaderboard(f, min_wkts=0):
    where, p = build_where_bowl(f)
    if f.get("team"):
        where += (" AND " if where else "WHERE ") + "bowl_team = %s"; p.append(f["team"])
    if f.get("opp"):
        where += (" AND " if where else "WHERE ") + "bat_team = %s"; p.append(f["opp"])
    sql = f"""
        SELECT bowler AS player, MAX(bowl_team) AS team, {BOWL_AGG}
        FROM deliveries {where}
        GROUP BY bowler
        HAVING COUNT(*) FILTER (WHERE wicket AND bowler_wicket) >= %s
        ORDER BY wkts DESC LIMIT 1000
    """
    p2 = p + [min_wkts]
    return [{"player": r['player'], "team": r['team'], **_bowl_row(r)} for r in _run(sql, p2)]

# ---- SINGLE PLAYER, GROUPED VIEWS (SHD-style) ------------------------------

GROUPABLE = {
    "year":      "year",
    "opponent":  "bowl_team",
    "venue":     "venue",
    "phase":     "phase",
    "position":  "bat_pos",
    "innings":   "inning",
    "format":    "format",
    "competition":"comp",
    "bowl_type": "bowl_type",
}

def player_batting_grouped(player, group_by, f):
    col = GROUPABLE.get(group_by)
    if not col:
        return {"error": f"Cannot group by {group_by}"}
    where, p = build_where(f)
    clause = "LOWER(batter) = LOWER(%s)"
    where = (where + " AND " + clause) if where else "WHERE " + clause
    p.append(player)
    sql = f"""
        SELECT {col} AS grp, {BAT_AGG}
        FROM deliveries {where}
        GROUP BY {col} ORDER BY {col}
    """
    rows = _run(sql, p)
    return [{"group": r['grp'], **_bat_row(r)} for r in rows]

def player_bowling_grouped(player, group_by, f):
    col = GROUPABLE.get(group_by)
    if not col:
        return {"error": f"Cannot group by {group_by}"}
    where, p = build_where_bowl(f)
    clause = "LOWER(bowler) = LOWER(%s)"
    where = (where + " AND " + clause) if where else "WHERE " + clause
    p.append(player)
    # for bowling, "opponent" group should be the batting team
    if group_by == "opponent": col = "bat_team"
    sql = f"""
        SELECT {col} AS grp, {BOWL_AGG}
        FROM deliveries {where}
        GROUP BY {col} ORDER BY {col}
    """
    rows = _run(sql, p)
    return [{"group": r['grp'], **_bowl_row(r)} for r in rows]

# ---- H2H (batter vs bowler) ------------------------------------------------

def h2h(batter, bowler, f):
    where, p = build_where(f)
    extra = []
    if batter: extra.append("LOWER(batter) = LOWER(%s)"); p.append(batter)
    if bowler: extra.append("LOWER(bowler) = LOWER(%s)"); p.append(bowler)
    if not extra:
        return {"error": "Need batter and/or bowler"}
    full = (where + " AND " if where else "WHERE ") + " AND ".join(extra)

    if batter and bowler:
        sql = f"""
            SELECT batter, bowler,
                COUNT(*) FILTER (WHERE NOT is_wide)               AS balls,
                SUM(runs_bat)                                     AS runs,
                COUNT(*) FILTER (WHERE wicket AND bowler_wicket
                                 AND out_player = batter)         AS dismissals,
                COUNT(*) FILTER (WHERE is_dot)                    AS dots,
                COUNT(*) FILTER (WHERE is_four)                   AS fours,
                COUNT(*) FILTER (WHERE is_six)                    AS sixes,
                COUNT(DISTINCT match_uid)                         AS matches
            FROM deliveries {full}
            GROUP BY batter, bowler
        """
        rows = _run(sql, p)
        if not rows: return {"summary": None, "by_match": []}
        r = rows[0]
        balls = r['balls'] or 0; runs = r['runs'] or 0; dism = r['dismissals'] or 0
        summary = {
            "batter": r['batter'], "bowler": r['bowler'], "matches": r['matches'],
            "balls": balls, "runs": runs, "dismissals": dism,
            "average": round(runs/dism, 2) if dism else None,
            "strike_rate": round(runs/balls*100, 2) if balls else 0.0,
            "dot_pct": round(r['dots']/balls*100, 1) if balls else 0.0,
            "fours": r['fours'], "sixes": r['sixes'],
        }
        # per-match
        msql = f"""
            SELECT match_uid, MAX(date::text) AS date, MAX(format) AS format,
                MAX(bat_team) AS bat_team, MAX(bowl_team) AS bowl_team,
                COUNT(*) FILTER (WHERE NOT is_wide)           AS balls,
                SUM(runs_bat)                                 AS runs,
                COUNT(*) FILTER (WHERE wicket AND bowler_wicket
                                 AND out_player = batter)     AS dismissals
            FROM deliveries {full}
            GROUP BY match_uid ORDER BY MAX(date) DESC
        """
        by_match = _run(msql, p)
        return {"summary": summary, "by_match": [dict(m) for m in by_match]}
    else:
        # list mode
        sql = f"""
            SELECT batter, bowler,
                COUNT(*) FILTER (WHERE NOT is_wide) AS balls,
                SUM(runs_bat)                       AS runs,
                COUNT(*) FILTER (WHERE wicket AND bowler_wicket
                                 AND out_player = batter) AS dismissals
            FROM deliveries {full}
            GROUP BY batter, bowler
            ORDER BY runs DESC LIMIT 200
        """
        rows = _run(sql, p)
        out = []
        for r in rows:
            balls=r['balls'] or 0; runs=r['runs'] or 0; d=r['dismissals'] or 0
            out.append({"batter": r['batter'], "bowler": r['bowler'],
                        "balls": balls, "runs": runs, "dismissals": d,
                        "average": round(runs/d,1) if d else None,
                        "strike_rate": round(runs/balls*100,1) if balls else 0.0})
        return {"summary": None, "by_match": [], "list": out}

# ---- FORM (last N innings) -------------------------------------------------

def form_batting(player, fmt, n):
    where = "WHERE LOWER(batter) = LOWER(%s)"
    p = [player]
    if fmt: where += " AND format = %s"; p.append(fmt)
    sql = f"""
        SELECT match_uid, MAX(date::text) AS date, MAX(format) AS format,
            MAX(bowl_team) AS opp, MIN(bat_pos) AS position,
            SUM(runs_bat)                                       AS runs,
            COUNT(*) FILTER (WHERE NOT is_wide)                 AS balls,
            COUNT(*) FILTER (WHERE is_four)                     AS fours,
            COUNT(*) FILTER (WHERE is_six)                      AS sixes,
            BOOL_OR(wicket AND out_player = batter)             AS out
        FROM deliveries {where}
        GROUP BY match_uid, inning
        ORDER BY MAX(date) DESC LIMIT %s
    """
    p.append(n)
    rows = _run(sql, p)
    return [{"date": r['date'], "format": r['format'], "opp": r['opp'],
             "position": r['position'], "runs": r['runs'] or 0,
             "balls": r['balls'] or 0, "fours": r['fours'], "sixes": r['sixes'],
             "not_out": not r['out'], "player": player} for r in rows]

def form_bowling(player, fmt, n):
    where = "WHERE LOWER(bowler) = LOWER(%s)"
    p = [player]
    if fmt: where += " AND format = %s"; p.append(fmt)
    sql = f"""
        SELECT match_uid, MAX(date::text) AS date, MAX(format) AS format,
            MAX(bat_team) AS opp,
            COUNT(*) FILTER (WHERE NOT is_wide AND NOT is_noball)  AS balls,
            SUM(runs_bat) + COUNT(*) FILTER (WHERE is_wide)
                          + COUNT(*) FILTER (WHERE is_noball)      AS runs,
            COUNT(*) FILTER (WHERE wicket AND bowler_wicket)       AS wkts
        FROM deliveries {where}
        GROUP BY match_uid, inning
        ORDER BY MAX(date) DESC LIMIT %s
    """
    p.append(n)
    rows = _run(sql, p)
    return [{"date": r['date'], "format": r['format'], "opp": r['opp'],
             "balls": r['balls'] or 0, "runs": r['runs'] or 0,
             "wkts": r['wkts'] or 0, "player": player} for r in rows]

# ---- PARTNERSHIPS ----------------------------------------------------------

def partnerships(p1, p2, fmt):
    """
    Reconstruct partnerships from deliveries: a stand = consecutive balls where
    the same (batter,non_striker) unordered pair is at the crease in an innings.
    Simplified: group by match,inning and the sorted pair, summing runs while both in.
    """
    where = "WHERE TRUE"
    pr = []
    if fmt: where += " AND format = %s"; pr.append(fmt)

    # pair key = least/greatest of (batter, non_striker)
    sql = f"""
        WITH pair_balls AS (
            SELECT match_uid, inning, date::text AS date, format,
                   bat_team, bowl_team, venue,
                   LEAST(batter, non_striker)    AS a,
                   GREATEST(batter, non_striker) AS b,
                   runs_total, is_wide
            FROM deliveries {where}
        )
        SELECT a AS p1, b AS p2, format,
               MAX(bat_team) AS team, MAX(bowl_team) AS opp,
               MAX(date) AS date, MAX(venue) AS venue,
               SUM(runs_total) AS runs,
               COUNT(*) FILTER (WHERE NOT is_wide) AS balls,
               COUNT(DISTINCT (match_uid||inning)) AS stands
        FROM pair_balls
        WHERE (LOWER(a) = LOWER(%s) OR LOWER(b) = LOWER(%s))
        {"AND (LOWER(a)=LOWER(%s) OR LOWER(b)=LOWER(%s))" if p2 else ""}
        GROUP BY a, b, format
        ORDER BY runs DESC LIMIT 300
    """
    pr += [p1, p1]
    if p2: pr += [p2, p2]
    rows = _run(sql, pr)
    return [dict(r) for r in rows]

# ---- FASTEST TO X RUNS (within an innings) ---------------------------------

def fastest_to_x(player, fmt, target):
    """Fewest balls to reach `target` runs in a single innings."""
    where = "WHERE LOWER(batter) = LOWER(%s)"
    p = [player]
    if fmt: where += " AND format = %s"; p.append(fmt)
    # running total per innings, find first ball where cumulative >= target
    sql = f"""
        WITH seq AS (
            SELECT match_uid, inning, date::text AS date, bowl_team AS opp,
                   ROW_NUMBER() OVER (PARTITION BY match_uid, inning
                                      ORDER BY over_no, id)            AS faced,
                   SUM(runs_bat) OVER (PARTITION BY match_uid, inning
                                       ORDER BY over_no, id)           AS cum
            FROM deliveries {where}
        )
        SELECT match_uid, MAX(date) AS date, MAX(opp) AS opp,
               MIN(faced) FILTER (WHERE cum >= %s) AS balls_to_target
        FROM seq
        GROUP BY match_uid, inning
        HAVING MIN(faced) FILTER (WHERE cum >= %s) IS NOT NULL
        ORDER BY balls_to_target ASC LIMIT 20
    """
    p += [target, target]
    rows = _run(sql, p)
    return [dict(r) for r in rows]
