"""
Cricinfo + Statsguru scraper.
Cricinfo match scraper returns (match_row, [delivery_rows]) matching the
ball-by-ball schema, by reading Cricinfo's commentary/ball-by-ball JSON API.

NOTE: Cricinfo's ball-by-ball endpoint is paginated and large. This module
fetches per-innings commentary and reconstructs deliveries as best it can.
Fields Cricsheet has but Cricinfo commentary lacks are left blank/derived.
"""
import re, time, requests
from urllib.parse import urlparse
from bs4 import BeautifulSoup

HS = "https://hs-consumer-api.espncricinfo.com/v1"
HDR = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"),
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://www.espncricinfo.com/",
    "Origin": "https://www.espncricinfo.com",
}

PP_END = {'T20I': 6, "Women's T20I": 6, 'IPL': 6, 'ODI': 10, "Women's ODI": 10}
DEATH_START = {'T20I': 16, "Women's T20I": 16, 'IPL': 16, 'ODI': 40, "Women's ODI": 40}
PASSIVE = {'run out','obstructing the field','handled the ball','hit the ball twice',
           'retired hurt','retired out','timed out'}

def _ids(url):
    nums = re.findall(r'\d+', urlparse(url).path)
    if len(nums) >= 2: return int(nums[-2]), int(nums[-1])
    if len(nums) == 1: return None, int(nums[-1])
    raise ValueError(f"Cannot extract IDs from {url}")

def _series_id(url):
    nums = re.findall(r'\d+', urlparse(url).path)
    if nums: return int(nums[0])
    raise ValueError(f"Cannot extract series id from {url}")

def _fmt(m):
    mf = (m.get('matchFormat') or m.get('matchType') or 'T20').upper()
    fem = (m.get('gender') or '').lower() == 'female'
    ser = ((m.get('series') or {}).get('name','') or '').lower()
    if 'indian premier league' in ser or ' ipl' in ser: return 'IPL'
    if mf == 'T20':        return "Women's T20I" if fem else 'T20I'
    if mf == 'ODI':        return "Women's ODI"  if fem else 'ODI'
    if mf in ('TEST','MDM'):return "Women's Test" if fem else 'Test'
    return mf

def _phase(fmt, over_no):
    if fmt not in PP_END: return ''
    if over_no < PP_END[fmt]: return 'powerplay'
    if over_no >= DEATH_START.get(fmt, 999): return 'death'
    return 'middle'

def scrape_match_url(url):
    series_id, match_id = _ids(url)
    # match meta
    meta = requests.get(f"{HS}/pages/match/scorecard?lang=en&seriesId={series_id}&matchId={match_id}",
                        headers=HDR, timeout=20).json()
    mi  = meta.get('match', {})
    fmt = _fmt(mi)
    date  = (mi.get('startDate') or '')[:10]
    year  = int(date[:4]) if len(date) >= 4 else 0
    venue = (mi.get('ground') or {}).get('name','')
    comp  = ((mi.get('series') or {}).get('name','') or '')
    uid   = f"ci_{match_id}"
    teams = [(t.get('team') or {}).get('name','') for t in (mi.get('teams') or [])]
    gender= (mi.get('gender') or 'male')

    match_row = dict(match_uid=uid, format=fmt, date=date or None, year=year,
        venue=venue, city='', comp=comp, stage=str(mi.get('stage','') or ''),
        team1=teams[0] if teams else '', team2=teams[1] if len(teams)>1 else '',
        toss_winner='', toss_decision='', winner='', result_type='', gender=gender)

    rows = []
    innings_list = mi.get('innings') or []
    for inn in innings_list:
        inn_no = inn.get('inningNumber', 1)
        # ball-by-ball commentary, paginated
        page = 1
        legal_seq = 0
        seen = []
        while True:
            cu = (f"{HS}/pages/match/comments?lang=en&seriesId={series_id}"
                  f"&matchId={match_id}&inningNumber={inn_no}&commentType=ALL&sortDirection=ASC&page={page}")
            resp = requests.get(cu, headers=HDR, timeout=20)
            if resp.status_code != 200: break
            cj = resp.json()
            items = cj.get('comments') or []
            if not items: break
            bat_team  = (inn.get('team') or {}).get('name','') if inn.get('team') else ''
            for it in items:
                over_no = int(it.get('oversUnique', it.get('overNumber', 0)) or 0)
                is_wide = bool(it.get('isWide'))
                is_nb   = bool(it.get('isNoball'))
                bat_r   = int(it.get('batsmanRuns') or 0)
                tot_r   = int(it.get('totalRuns') or 0)
                ex_r    = tot_r - bat_r
                batter  = (it.get('batsman') or {}).get('name','') if it.get('batsman') else ''
                bowler  = (it.get('bowler')  or {}).get('name','') if it.get('bowler')  else ''
                if not is_wide: legal_seq += 1
                if batter and batter not in seen: seen.append(batter)
                bat_pos = (seen.index(batter)+1) if batter in seen else 0
                wicket  = bool(it.get('isWicket'))
                rows.append(dict(match_uid=uid, format=fmt, date=date or None, year=year,
                    venue=venue, comp=comp, stage='', gender=gender,
                    inning=inn_no, bat_team=bat_team, bowl_team='',
                    over_no=over_no, ball_no=legal_seq, phase=_phase(fmt, over_no),
                    batter=batter, non_striker='', bowler=bowler,
                    bat_pos=bat_pos, bowl_type='',
                    runs_bat=bat_r, runs_extras=ex_r, runs_total=tot_r,
                    is_wide=is_wide, is_noball=is_nb, is_bye=False, is_legbye=False,
                    is_four=(bat_r==4), is_six=(bat_r==6),
                    is_dot=(tot_r==0 and not is_wide and not is_nb),
                    wicket=wicket, out_player=batter if wicket else '',
                    dismissal='', bowler_wicket=wicket, fielders=''))
            if cj.get('nextPage') in (None, '', 0): break
            page += 1
            time.sleep(0.3)
    return match_row, rows

def scrape_series_url(url):
    series_id = _series_id(url)
    data = requests.get(f"{HS}/pages/series/schedule?lang=en&seriesId={series_id}",
                        headers=HDR, timeout=20).json()
    urls = []
    for m in (data.get('content',{}).get('matches') or []):
        st = (m.get('matchStatus') or m.get('state') or '').lower()
        if st in ('complete','completed','result','finished'):
            mid = m.get('objectId') or m.get('id')
            if mid:
                urls.append(f"https://www.espncricinfo.com/series/-/{series_id}/match-{mid}/scorecard")
    return dict(series_id=series_id, match_urls=urls, total=len(urls))

def scrape_statsguru(url):
    hdrs = {"User-Agent": HDR["User-Agent"], "Referer": "https://stats.espncricinfo.com/"}
    r = requests.get(url, headers=hdrs, timeout=25); r.raise_for_status()
    soup = BeautifulSoup(r.text, 'lxml')
    table = soup.find('table', class_='engineTable')
    if not table:
        tables = soup.find_all('table')
        if not tables: return {"error": "No table found. Statsguru may require JavaScript."}
        table = max(tables, key=lambda t: len(t.find_all('tr')))
    hrow = table.find('tr', class_='headlinks') or (table.find('thead').find('tr') if table.find('thead') else None)
    headers = [td.get_text(strip=True) for td in hrow.find_all(['td','th'])] if hrow else []
    rows = []
    for tr in table.find_all('tr'):
        if any(c in tr.get('class', []) for c in ['data1','data2']):
            cells = [td.get_text(strip=True) for td in tr.find_all('td')]
            if cells and any(c not in ('','-') for c in cells):
                rows.append(dict(zip(headers, cells)) if headers else cells)
    if not rows: return {"error": "Table found but no rows extracted."}
    return {"headers": headers, "rows": rows, "count": len(rows)}
