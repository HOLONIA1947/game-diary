"""Update games.json from the Winner League page of Hapoel Holon (basket.co.il).

Replaces every league game (and cup games, when the page lists them) with what the page shows
now: date, home/away, and "not final". Left alone: Champions League games ("kind": "bcl") and
any game with "manual": true. If the page looks wrong, nothing is written and the run fails.

    python tools/sync_league.py [--html saved_page.html]
"""
import html, http.client, json, re, sys, time, urllib.request
from datetime import date
from pathlib import Path

URL = "https://basket.co.il/team.asp?TeamId=2115"
HOLON = "2115"
TEAMS = {
    "2111": "maccabi-tel-aviv", "2112": "hapoel-tel-aviv", "2113": "maccabi-ramat-gan",
    "2114": "hapoel-jerusalem", "2116": "kiryat-ata", "2117": "hapoel-haemek",
    "2118": "ness-ziona", "2119": "hapoel-beer-sheva", "2120": "bnei-herzliya",
    "2121": "galil-elyon", "2122": "rishon-lezion", "2123": "maccabi-ashdod",
    "2124": "hapoel-eilat",
}
GAMES = Path(__file__).resolve().parent.parent / "games.json"


def fetch():
    req = urllib.request.Request(URL, headers={"User-Agent": "Mozilla/5.0"})
    for attempt in range(5):                   # the site sometimes drops the connection midway
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read().decode("utf-8")
        except (OSError, http.client.HTTPException) as e:
            print(f"attempt {attempt + 1} failed: {e!r}")
            time.sleep(10 * (attempt + 1))
    sys.exit("could not download the league page - nothing changed")


def parse(page):
    """-> [(date, team key, kind, tentative)], every game on the page"""
    out = []
    for row in re.findall(r'<tr class="row (?:odd|even)">(.*?)</tr>', page, re.S):
        cells = re.findall(r"<td.*?</td>", row, re.S)
        day = re.search(r"(\d\d)/(\d\d)/(\d{4})", cells[0]) if cells else None
        ids = re.findall(r"team\.asp\?TeamId=(\d+)", row)
        if not day or len(ids) != 2 or HOLON not in ids:
            continue
        comp = re.search(r'space deskOnly">(.*?)<', row)
        comp = html.unescape(comp.group(1)) if comp else ""
        home = ids[0] == HOLON
        rival = ids[1] if home else ids[0]
        kind = "cup" if "גביע" in comp else ("home" if home else "away")
        out.append((date(int(day[3]), int(day[2]), int(day[1])), rival, kind, "לא סופי" in cells[0]))
    return out


def merge(data, games):
    first = min(data["months"])
    league = [g for g in games if g[2] != "cup"]
    if len(league) < 26:                       # a full regular season is 26 rounds
        sys.exit(f"only {len(league)} league games found on the page - nothing changed")
    games = [g for g in games if g[0].strftime("%Y-%m") >= first]
    unknown = {g[1] for g in games} - TEAMS.keys()
    if unknown:
        sys.exit(f"unknown team id on the page: {sorted(unknown)} - add it to TEAMS")
    page_has_cup = any(g[2] == "cup" for g in games)

    months = {}
    for key, items in data["months"].items():
        months[key] = [g for g in items if g.get("manual") or g["kind"] == "bcl"
                       or (g["kind"] == "cup" and not page_has_cup)]
    for day, rival, kind, tentative in games:
        items = months.setdefault(day.strftime("%Y-%m"), [])
        if any(g.get("manual") and g["day"] == day.day for g in items):
            continue                           # a manual entry wins on its date
        item = {"day": day.day, "team": TEAMS[rival], "kind": kind}
        if tentative:
            item["tentative"] = True
        items.append(item)
    data["months"] = {k: sorted(months[k], key=lambda g: g["day"]) for k in sorted(months)}
    return data


def dump(data):
    """same layout as the hand-written file: one game per line"""
    lines = []
    for key, items in data["months"].items():
        body = ",\n".join("      " + json.dumps(g, ensure_ascii=False)
                          .replace("{", "{ ", 1)[:-1] + " }" for g in items)
        lines.append(f'    "{key}": ' + (f"[\n{body}\n    ]" if items else "[]"))
    top = "".join(f'  "{k}": {json.dumps(v, ensure_ascii=False)},\n' for k, v in data.items() if k != "months")
    return "{\n" + top + '  "months": {\n' + ",\n".join(lines) + "\n  }\n}\n"


def main():
    page = Path(sys.argv[2]).read_text("utf-8") if sys.argv[1:2] == ["--html"] else fetch()
    old = GAMES.read_text("utf-8")
    new = dump(merge(json.loads(old), parse(page)))
    json.loads(new)                            # never write a broken file
    if new == old:
        print("no changes")
        return
    GAMES.write_bytes(new.encode("utf-8"))
    print("games.json updated")


if __name__ == "__main__":
    main()
