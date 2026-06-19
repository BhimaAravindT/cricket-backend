"""
Cricsheet -> ball-by-ball rows.
Each match becomes (match_row, [delivery_row, ...]).
Derives: phase (powerplay/middle/death), batting position, bowler type (pace/spin)
from the registry/people where available, and full extras/wicket breakdown.
"""

PASSIVE = {
    'run out', 'obstructing the field', 'handled the ball',
    'hit the ball twice', 'retired hurt', 'retired out', 'timed out',
}

# Powerplay over boundaries (0-indexed overs)
PP_END = {'T20I': 6, "Women's T20I": 6, 'IPL': 6, 'ODI': 10, "Women's ODI": 10}
# Death starts (0-indexed). Middle = between PP end and death start.
DEATH_START = {'T20I': 16, "Women's T20I": 16, 'IPL': 16, 'ODI': 40, "Women's ODI": 40}


def detect_format(info: dict) -> str:
    ev  = ((info.get('event') or {}).get('name','') or info.get('competition','') or '').lower()
    mt  = (info.get('match_type') or '').upper()
    fem = (info.get('gender') or 'male').lower() == 'female'
    if 'indian premier league' in ev or ' ipl' in ev or ev == 'ipl':
        return 'IPL'
    if mt == 'T20':         return "Women's T20I" if fem else 'T20I'
    if mt == 'ODI':         return "Women's ODI"  if fem else 'ODI'
    if mt in ('TEST','MDM'):return "Women's Test" if fem else 'Test'
    return mt or 'Unknown'


def _phase(fmt: str, over_no: int) -> str:
    if fmt not in PP_END:
        return ''  # tests have no phase
    if over_no < PP_END[fmt]:
        return 'powerplay'
    if over_no >= DEATH_START.get(fmt, 999):
        return 'death'
    return 'middle'


def _bowl_type(name: str, registry: dict) -> str:
    """
    Cricsheet match JSON has no per-bowler style. We leave it '' unless a
    registry mapping (built externally) is supplied. Kept as a hook so a
    name->type dict can be passed in later without reparsing.
    """
    if not registry:
        return ''
    return registry.get(name, '')


def parse_match(data: dict, match_uid: str, bowl_registry: dict = None) -> tuple:
    info  = data.get('info', {})
    inns  = data.get('innings', [])
    fmt   = detect_format(info)
    dates = info.get('dates') or []
    date  = dates[0] if dates else ''
    year  = int(date[:4]) if len(date) >= 4 else 0
    venue = info.get('venue', '')
    city  = info.get('city', '')
    comp  = ((info.get('event') or {}).get('name','') or info.get('competition','') or '')
    stage = ((info.get('event') or {}).get('stage','') or
             (info.get('event') or {}).get('match_number','') or '')
    teams = info.get('teams', [])
    gender = (info.get('gender') or 'male')

    outcome = info.get('outcome', {})
    winner  = outcome.get('winner', '')
    if 'result' in outcome:        # tie / no result / draw
        result_type = outcome['result']
    elif winner:
        bywhat = outcome.get('by', {})
        result_type = 'runs' if 'runs' in bywhat else 'wickets' if 'wickets' in bywhat else 'win'
    else:
        result_type = ''

    toss = info.get('toss', {})

    match_row = dict(
        match_uid=match_uid, format=fmt, date=date or None, year=year,
        venue=venue, city=city, comp=comp, stage=str(stage),
        team1=teams[0] if len(teams) > 0 else '',
        team2=teams[1] if len(teams) > 1 else '',
        toss_winner=toss.get('winner',''), toss_decision=toss.get('decision',''),
        winner=winner, result_type=result_type, gender=gender,
    )

    rows = []

    for inn_idx, inn in enumerate(inns):
        bat_team  = inn.get('team', '')
        bowl_team = next((t for t in teams if t != bat_team), '')

        seen_batters = []          # batting order
        legal_ball_seq = 0

        for ov in inn.get('overs', []):
            over_no = ov.get('over', 0)
            phase   = _phase(fmt, over_no)

            for d in ov.get('deliveries', []):
                batter = d.get('batter', '')
                ns     = d.get('non_striker', '')
                bowler = d.get('bowler', '')
                extras = d.get('extras') or {}
                runs   = d.get('runs') or {}

                is_wide   = 'wides'   in extras
                is_nb     = 'noballs' in extras
                is_bye    = 'byes'    in extras
                is_legbye = 'legbyes' in extras
                bat_r     = runs.get('batter', 0)
                ex_r      = runs.get('extras', 0)
                tot_r     = runs.get('total', bat_r + ex_r)

                if not is_wide:
                    legal_ball_seq += 1

                # batting position
                if batter not in seen_batters:
                    seen_batters.append(batter)
                bat_pos = seen_batters.index(batter) + 1

                # wickets
                wicket = False
                out_player = dismissal = fielders = ''
                bowler_wicket = False
                for w in (d.get('wickets') or []):
                    wicket = True
                    out_player = w.get('player_out', '')
                    dismissal  = w.get('kind', '')
                    bowler_wicket = dismissal not in PASSIVE
                    fnames = [(f.get('name','') if isinstance(f, dict) else str(f))
                              for f in (w.get('fielders') or [])]
                    fielders = ', '.join(n for n in fnames if n)

                rows.append(dict(
                    match_uid=match_uid, format=fmt, date=date or None, year=year,
                    venue=venue, comp=comp, stage=str(stage), gender=gender,
                    inning=inn_idx + 1, bat_team=bat_team, bowl_team=bowl_team,
                    over_no=over_no, ball_no=legal_ball_seq, phase=phase,
                    batter=batter, non_striker=ns, bowler=bowler,
                    bat_pos=bat_pos, bowl_type=_bowl_type(bowler, bowl_registry),
                    runs_bat=bat_r, runs_extras=ex_r, runs_total=tot_r,
                    is_wide=is_wide, is_noball=is_nb, is_bye=is_bye, is_legbye=is_legbye,
                    is_four=(bat_r == 4), is_six=(bat_r == 6),
                    is_dot=(tot_r == 0 and not is_wide and not is_nb),
                    wicket=wicket, out_player=out_player, dismissal=dismissal,
                    bowler_wicket=bowler_wicket, fielders=fielders,
                ))

    return match_row, rows
