"""Pull Golden Shimmer league data from ESPN's fantasy API and save one normalized JSON per season.
Needs ESPN_S2 and SWID (private league cookies) as environment variables / GitHub secrets."""
import json, os, sys, requests
LEAGUE = os.environ.get("LEAGUE_ID", "1177434286")
COOK = {"espn_s2": os.environ.get("ESPN_S2", ""), "SWID": os.environ.get("SWID", "")}
STAT = {"1": "H", "5": "HR", "21": "RBI", "23": "SB", "17": "OBP", "48": "K", "53": "W", "57": "SV",
        "47": "ERA", "41": "WHIP", "0": "AB", "34": "OUTS"}
BASE = "https://lm-api-reads.fantasy.espn.com/apis/v3/games/flb"

def get(season):
    url = f"{BASE}/seasons/{season}/segments/0/leagues/{LEAGUE}"
    r = requests.get(url, params=[("view", v) for v in ("mTeam", "mSettings", "mMatchup")], cookies=COOK, timeout=60)
    if r.status_code == 404:  # older seasons live under leagueHistory
        r = requests.get(f"{BASE}/leagueHistory/{LEAGUE}", params=[("seasonId", season)] + [("view", v) for v in ("mTeam", "mSettings", "mMatchup")], cookies=COOK, timeout=60)
        r.raise_for_status(); return r.json()[0]
    r.raise_for_status(); return r.json()

def side(s):
    sbs = (s.get("cumulativeScore") or {}).get("scoreByStat") or {}
    return {"teamId": s["teamId"], "stats": {STAT[k]: v.get("score") for k, v in sbs.items() if k in STAT}}

def normalize(j):
    st = j["settings"]["scheduleSettings"]
    out = {"season": j["seasonId"], "name": j["settings"]["name"],
           "regularSeasonPeriods": st["matchupPeriodCount"], "playoffTeams": st["playoffTeamCount"],
           "currentPeriod": j["status"]["currentMatchupPeriod"], "previousSeasons": j["status"].get("previousSeasons", []),
           "teams": [{"id": t["id"], "name": t["name"].strip(), "abbrev": t.get("abbrev", ""),
                      "seed": t.get("playoffSeed") or None, "finalRank": t.get("rankCalculatedFinal") or None} for t in j["teams"]],
           "matchups": []}
    for m in j["schedule"]:
        if "away" not in m: continue  # bye
        out["matchups"].append({"period": m["matchupPeriodId"], "tier": m.get("playoffTierType", "NONE"),
                                "winner": m.get("winner", "UNDECIDED"), "home": side(m["home"]), "away": side(m["away"])})
    return out

if __name__ == "__main__":
    os.makedirs("data", exist_ok=True)
    cur = int(sys.argv[1]) if len(sys.argv) > 1 else None
    seasons = [cur] if cur else []
    if cur is None:  # discover: newest season ESPN serves, plus all previous seasons
        for y in range(2030, 2024, -1):
            try: j = get(y); break
            except Exception: continue
        seasons = [y] + j["status"].get("previousSeasons", [])
    for y in seasons:
        d = normalize(get(y))
        if not any(m["home"]["stats"] for m in d["matchups"]): print(y, "no results yet"); 
        json.dump(d, open(f"data/league_{y}.json", "w"), indent=1); print("saved", y, len(d["matchups"]), "matchups")
