"""Wait for today's Hapoel Holon game to end and put the final score in games.json within a minute or two.

    watch_game.py wait  out.json   find a game that is on now or starts soon, wait for the final buzzer,
                                   write {"month", "day", "team", "score", "recap"}; no game -> no file
    watch_game.py apply out.json   write that result into games.json

Winner League: live box score of the league's own live page (has an explicit "gameFinished").
Champions League: the games page ("VALID" and not live), same as the hourly sync.
If nothing is found in time the hourly sync still brings the result.
"""
import json, sys, time
from datetime import datetime, timedelta
from pathlib import Path

import sync_league as sync

GAMES_ALL = "https://basket.co.il/pbp/json/games_all.json"
BOXSCORE = "https://stats.segevstats.com/realtimestat_heb/api/?method=getBoxScore&game_id="
EARLY = timedelta(minutes=75)                  # runs start late at times, so begin waiting well before tip-off
FIRST_LOOK = timedelta(minutes=80)             # no game ends sooner than this
GIVE_UP = timedelta(minutes=210)
EVERY = 40                                     # seconds between looks


def find_game(data, now):
    for month, games in data["months"].items():
        for g in games:
            if g.get("score") or not g.get("time"):
                continue
            tip = datetime.strptime(f"{month}-{g['day']:02d} {g['time']}", "%Y-%m-%d %H:%M").replace(tzinfo=sync.ISRAEL)
            if tip - EARLY <= now <= tip + GIVE_UP:
                return month, g, tip


def winner_result(month, game, get):
    """-> (score [host, guest], recap) or None while the game is on"""
    y, m = month.split("-")
    date, holon = f"{game['day']:02d}/{m}/{y}", int(sync.WINNER_HOLON)
    for x in json.loads(get(GAMES_ALL).lstrip("\ufeff"))[0]["games"]:
        if x["game_date_txt"] == date and holon in (x["team1"], x["team2"]):
            break
    else:
        return None
    result = json.loads(get(BOXSCORE + str(x["ExternalID"])).lstrip("\ufeff"))["result"]
    info = (result.get("boxscore") or {}).get("gameInfo") or {}
    score = [int(info.get("homeScore") or 0), int(info.get("awayScore") or 0)]
    if str(info.get("gameFinished")).lower() not in ("true", "1") or min(score) < 30 or score[0] == score[1]:
        return None
    return score, f"https://basket.co.il/game-zone.asp?GameId={x['id']}"


def bcl_result(month, game, get):
    for key, g in sync.bcl_games(get(sync.BCL_URL)):
        if key == month and g["day"] == game["day"] and g.get("score") and g["score"][0] != g["score"][1]:
            return g["score"], g.get("recap")
    return None


def wait(out, get=sync.fetch, clock=lambda: datetime.now(sync.ISRAEL), sleep=time.sleep):
    found = find_game(json.loads(sync.GAMES.read_text("utf-8")), clock())
    if not found:
        return print("no game now")
    month, game, tip = found
    print(f"watching {month}-{game['day']:02d} {game['team']}, tip-off {tip:%H:%M}", flush=True)
    sleep(max(0, (tip + FIRST_LOOK - clock()).total_seconds()))
    look = bcl_result if game["kind"] == "bcl" else winner_result
    while clock() <= tip + GIVE_UP:
        try:
            result = look(month, game, get)
        except Exception as e:                 # a hiccup on the site: look again
            print(f"{clock():%H:%M:%S} {type(e).__name__}: {e}", flush=True)
            result = None
        if result:
            print(f"{clock():%H:%M:%S} final {result[0]}", flush=True)
            Path(out).write_text(json.dumps({"month": month, "day": game["day"], "team": game["team"],
                                             "score": result[0], "recap": result[1]}), "utf-8")
            return
        sleep(EVERY)
    print("::warning::no final result in time, leaving it to the hourly sync")


def apply(out):
    r = json.loads(Path(out).read_text("utf-8"))
    data = json.loads(sync.GAMES.read_text("utf-8"))
    for g in data["months"][r["month"]]:
        if g["day"] == r["day"] and g["team"] == r["team"]:
            g["score"] = r["score"]
            if r["recap"]:
                g["recap"] = r["recap"]
    sync.GAMES.write_bytes(sync.dump(data).encode("utf-8"))


if __name__ == "__main__":
    {"wait": wait, "apply": apply}[sys.argv[1]](sys.argv[2])
