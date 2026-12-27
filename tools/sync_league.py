"""Update games.json from the two league sites of Hapoel Holon.

Winner League   basket.co.il team page      -> kind home / away / cup
Champions League championsleague.basketball -> kind bcl

Each source replaces its own games (date, hour, "not final", result). Games with "manual": true
are never touched, and win over a league game on the same date. If one source cannot be read its
games stay as they are, the other one is still updated, and the run ends as failed.

A game with "instead": "YYYY-MM-DD" was moved by the club before the league site showed it. It replaces
the league's game (same team and kind) while the site still has that old date, or the new one, as
"not final". As soon as the site shows anything else, the site wins again.

Game fields: day, team, kind, home (cup/bcl when Holon hosts), country (bcl),
time "HH:MM" or tentative, score [host, guest], ifNeeded (third game of a best of 3, until it is 1-1).

    python tools/sync_league.py [--winner saved.html] [--bcl saved.html]
"""
import argparse, html, http.client, json, re, sys, time, urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

GAMES = Path(__file__).resolve().parent.parent / "games.json"
ISRAEL = ZoneInfo("Asia/Jerusalem")

WINNER_URL = "https://basket.co.il/team.asp?TeamId=2115"
WINNER_HOLON = "2115"
WINNER_TEAMS = {
    "2111": "maccabi-tel-aviv", "2112": "hapoel-tel-aviv", "2113": "maccabi-ramat-gan",
    "2114": "hapoel-jerusalem", "2116": "kiryat-ata", "2117": "hapoel-haemek",
    "2118": "ness-ziona", "2119": "hapoel-beer-sheva", "2120": "bnei-herzliya",
    "2121": "galil-elyon", "2122": "rishon-lezion", "2123": "maccabi-ashdod",
    "2124": "hapoel-eilat",
}
BCL_URL = "https://www.championsleague.basketball/en/games"
BCL_HOLON = "Hapoel Maoz Daniel Holon"
BCL_TEAMS = {"Cholet Basket": "cholet", "KK Spartak Subotica": "spartak-subotica",
             "RASTA Vechta Sport-Marketing GmbH": "rasta-vechta",
             "Pallacanestro Reggiana": "reggio-emilia", "BC Juventus Utena": "juventus-utena"}
COUNTRIES = {
    "ISR": "ישראל", "BUL": "בולגריה", "SRB": "סרביה", "FRA": "צרפת", "GER": "גרמניה", "GRE": "יוון",
    "TUR": "טורקיה", "ESP": "ספרד", "ITA": "איטליה", "LTU": "ליטא", "CZE": "צ׳כיה", "POL": "פולין",
    "HUN": "הונגריה", "CYP": "קפריסין", "BEL": "בלגיה", "LAT": "לטביה", "ROU": "רומניה",
    "SVK": "סלובקיה", "SLO": "סלובניה", "POR": "פורטוגל", "SUI": "שווייץ", "FIN": "פינלנד",
    "EST": "אסטוניה", "CRO": "קרואטיה", "BIH": "בוסניה", "MNE": "מונטנגרו", "MKD": "מקדוניה",
    "NED": "הולנד", "AUT": "אוסטריה", "UKR": "אוקראינה", "GBR": "אנגליה", "DEN": "דנמרק", "SWE": "שוודיה",
}


class SourceError(Exception):
    pass


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    for attempt in range(5):                   # basket.co.il sometimes drops the connection midway
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read().decode("utf-8")
        except (OSError, http.client.HTTPException) as e:
            print(f"attempt {attempt + 1} failed: {e!r}")
            time.sleep(5 * (attempt + 1))
    raise SourceError("could not download " + url)


def winner_games(page, now):
    """-> [(month key, game)]"""
    out, rounds = [], 0
    for row in re.findall(r'<tr class="row (?:odd|even)">(.*?)</tr>', page, re.S):
        cells = re.findall(r"<td.*?</td>", row, re.S)
        day = re.search(r"(\d\d)/(\d\d)/(\d{4})", cells[0]) if cells else None
        ids = re.findall(r"team\.asp\?TeamId=(\d+)", row)
        if not day or len(ids) != 2 or WINNER_HOLON not in ids:
            continue
        comp = re.search(r'space deskOnly">(.*?)<', row)
        cup = "גביע" in html.unescape(comp.group(1) if comp else "")
        rounds += not cup
        home = ids[0] == WINNER_HOLON
        rival = ids[1] if home else ids[0]
        g = {"day": int(day[1]), "team": WINNER_TEAMS.get(rival, rival), "kind": "cup" if cup else "home" if home else "away"}
        if cup and home:
            g["home"] = True
        hour = re.search(r">\s*(\d\d:\d\d)\s*<", cells[0])
        if "לא סופי" in cells[0]:
            g["tentative"] = True
        elif hour:
            g["time"] = hour[1]
        start = datetime.strptime(f"{day[1]}{day[2]}{day[3]} {hour[1] if hour else '00:00'}", "%d%m%Y %H:%M").replace(tzinfo=ISRAEL)
        # the page writes GUEST-HOST; a number seen too early could be a game still in play
        score = re.search(r">\s*(\d{2,3})\s*-\s*(\d{2,3})\s*<", cells[-1])
        if score and now > start + timedelta(minutes=110):
            g["score"] = [int(score[2]), int(score[1])]
            zone = re.search(r"game-zone\.asp\?GameId=(\d+)", cells[-1])
            if zone:
                g["recap"] = f"https://basket.co.il/game-zone.asp?GameId={zone[1]}"
        out.append((f"{day[3]}-{day[2]}", g))
    if rounds < 26:                            # a full regular season is 26 rounds
        raise SourceError(f"Winner League: only {rounds} league games on the page")
    return out


def bcl_games(page):
    text = "".join(json.loads(f'"{m}"') for m in re.findall(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)', page, re.S))
    out, seen, wins = [], set(), {}
    for m in re.finditer(r'\{"gameId":\d+', text):
        g = json.JSONDecoder().raw_decode(text[m.start():])[0]
        a, b = (g.get("teamA") or {}), (g.get("teamB") or {})
        names = [a.get("officialName"), b.get("officialName")]
        if BCL_HOLON not in names or not all(names) or g["gameId"] in seen:
            continue
        seen.add(g["gameId"])
        if g["gameDateTimeUTC"] < "2000":      # known opponent, date not set yet (year 0001)
            continue
        home = names[0] == BCL_HOLON
        start = datetime.fromisoformat(g["gameDateTimeUTC"]).replace(tzinfo=timezone.utc).astimezone(ISRAEL)
        rival = names[1] if home else names[0]
        item = {"day": start.day, "team": BCL_TEAMS.get(rival, rival), "kind": "bcl"}
        if home:
            item["home"] = True
        if g.get("hostCountryCode") in COUNTRIES:
            item["country"] = COUNTRIES[g["hostCountryCode"]]
        if g.get("hasTimeGameDateTime"):
            item["time"] = start.strftime("%H:%M")
        else:
            item["tentative"] = True
        if g.get("gameResultStatusCode") == "VALID" and not g.get("isLive"):
            item["score"] = [g["teamAScore"], g["teamBScore"]]
            if a.get("code") and b.get("code"):
                item["recap"] = f"https://www.championsleague.basketball/en/games/{g['gameId']}-{a['code']}-{b['code']}"
        series = (rival, (g.get("round") or {}).get("roundCode"))
        if series[1] in ("Play-ins", "QF") and "score" in item:
            k = series + (g["teamAScore"] > g["teamBScore"],) if home else series + (g["teamBScore"] > g["teamAScore"],)
            wins[k] = wins.get(k, 0) + 1
        if (g.get("round") or {}).get("gameSystemCode") == "BOF3" and g.get("gameNumber") == "C" and "score" not in item:
            item["ifNeeded"] = True
        out.append((start.strftime("%Y-%m"), item, series))
    if len(out) < 6:                           # the group stage alone is 6 games
        raise SourceError(f"Champions League: only {len(out)} Holon games on the page")
    # best of 3: a third game that is no longer needed is dropped
    over = {k[:2] for k, n in wins.items() if n >= 2}
    for _, item, series in out:
        if wins.get(series + (True,)) and wins.get(series + (False,)):
            item.pop("ifNeeded", None)         # 1-1: the third game will be played
    return [(m, item) for m, item, series in out if "score" in item or series not in over]


def merge(data, games, kinds):
    """replace all non-manual games of these kinds"""
    first = min(data["months"])
    moved = [(k, g) for k, v in data["months"].items() for g in v if g.get("instead")]

    def ours(key, g):
        for k, m in moved:
            if g.get("tentative") and (m["team"], m["kind"]) == (g["team"], g["kind"]) and \
                    f"{key}-{g['day']:02d}" in (m["instead"], f"{k}-{m['day']:02d}"):
                return k, m
        return key, g

    games = [ours(*x) for x in games if x[0] >= first]
    months = {k: [g for g in v if g.get("manual") or g["kind"] not in kinds] for k, v in data["months"].items()}
    for key, g in games:
        # watch_game.py may already have the final score while this page still lags behind
        for old in data["months"].get(key, []):
            if "score" not in g and "score" in old and (old["day"], old["team"], old["kind"]) == (g["day"], g["team"], g["kind"]):
                g.update({k: old[k] for k in ("score", "recap") if k in old})
        items = months.setdefault(key, [])
        if not any(x.get("manual") and x["day"] == g["day"] for x in items):
            items.append(g)
    data["months"] = {k: sorted(months[k], key=lambda g: g["day"]) for k in sorted(months)}


def dump(data):
    """one game per line"""
    lines = []
    for key, items in data["months"].items():
        body = ",\n".join("      { " + json.dumps(g, ensure_ascii=False)[1:-1] + " }" for g in items)
        lines.append(f'    "{key}": ' + (f"[\n{body}\n    ]" if items else "[]"))
    top = "".join(f'  "{k}": {json.dumps(v, ensure_ascii=False)},\n' for k, v in data.items() if k != "months")
    return "{\n" + top + '  "months": {\n' + ",\n".join(lines) + "\n  }\n}\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--winner"), ap.add_argument("--bcl")
    args = ap.parse_args()
    old = GAMES.read_text("utf-8")
    data, failed = json.loads(old), False

    def winner():
        games = winner_games(Path(args.winner).read_text("utf-8") if args.winner else fetch(WINNER_URL), datetime.now(ISRAEL))
        kinds = {"home", "away"}
        if any(g["kind"] == "cup" and k >= min(data["months"]) for k, g in games):
            kinds.add("cup")                   # until the page lists cup games, keep ours
        merge(data, games, kinds)

    def bcl():
        merge(data, bcl_games(Path(args.bcl).read_text("utf-8") if args.bcl else fetch(BCL_URL)), {"bcl"})

    for source in (winner, bcl):
        try:
            source()
        except Exception as e:                 # one broken site must not stop the other
            failed = True
            print(f"::error::{source.__name__}: {type(e).__name__}: {e}")
    new = dump(data)
    json.loads(new)                            # never write a broken file
    if new != old:
        GAMES.write_bytes(new.encode("utf-8"))
    print("games.json updated" if new != old else "no changes")
    sys.exit(failed)


if __name__ == "__main__":
    main()
