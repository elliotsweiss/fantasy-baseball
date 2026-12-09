"""Turn data/league_*.json into docs/data/site.json for the website.
Standings, all-play luck, category strengths, weekly results, playoff/payout odds (Monte Carlo), history."""
import glob, json, os
import numpy as np

CATS = ["H", "HR", "RBI", "SB", "OBP", "K", "W", "SV", "ERA", "WHIP"]
LOW = {"ERA", "WHIP"}                       # lower is better
SIGN = np.array([-1.0 if c in LOW else 1.0 for c in CATS])
PAY = {"champ": 435, "runner": 135, "rs1": 105, "rs2": 75}
BUYIN = 75
NSIM = 5000
SHRINK = 6        # weeks of league-average data blended into each team's own weekly distribution
MIN_OUTS = 60     # 20 IP minimum for weekly ERA/WHIP records
rng = np.random.default_rng(2027)


def vec(stats):
    return np.array([stats.get(c, np.nan) for c in CATS], dtype=float)


def compare(a, b):
    """Category W, L, T for side a vs side b (arrays, last axis = categories)."""
    d = (a - b) * SIGN
    return (d > 0).sum(-1), (d < 0).sum(-1), (d == 0).sum(-1)


def done(m):
    return m["winner"] != "UNDECIDED" and bool(m["home"]["stats"])


def season_tables(L):
    RS = L["regularSeasonPeriods"]
    names = {t["id"]: t["name"] for t in L["teams"]}
    ids = sorted(names)
    reg = [m for m in L["matchups"] if m["tier"] == "NONE" and m["period"] <= RS]
    played = [m for m in reg if done(m)]
    last = max([m["period"] for m in played], default=0)

    # weekly stat lines
    weeks = {}  # period -> {team: vec}
    for m in played:
        for s in ("home", "away"):
            weeks.setdefault(m["period"], {})[m[s]["teamId"]] = vec(m[s]["stats"])

    # standings + category totals
    rec = {i: dict(W=0, L=0, T=0, cW=0, cL=0, cT=0, apW=0.0, apG=0, catAP={c: [0.0, 0] for c in CATS}) for i in ids}
    for m in played:
        h, a = m["home"]["teamId"], m["away"]["teamId"]
        w, l, t = compare(vec(m["home"]["stats"]), vec(m["away"]["stats"]))
        for x, y, cw, cl in ((h, a, w, l), (a, h, l, w)):
            rec[x]["cW"] += int(cw); rec[x]["cL"] += int(cl); rec[x]["cT"] += int(t)
        if m["winner"] == "HOME": rec[h]["W"] += 1; rec[a]["L"] += 1
        elif m["winner"] == "AWAY": rec[a]["W"] += 1; rec[h]["L"] += 1
        else: rec[h]["T"] += 1; rec[a]["T"] += 1

    # all-play: every team vs every other team, every week
    for p, wk in weeks.items():
        for x in wk:
            for y in wk:
                if x == y: continue
                w, l, t = compare(wk[x], wk[y])
                rec[x]["apW"] += 1.0 if w > l else (0.5 if w == l else 0.0)
                rec[x]["apG"] += 1
                d = (wk[x] - wk[y]) * SIGN
                for k, c in enumerate(CATS):
                    rec[x]["catAP"][c][0] += 1.0 if d[k] > 0 else (0.5 if d[k] == 0 else 0.0)
                    rec[x]["catAP"][c][1] += 1

    standings = []
    for i in ids:
        r = rec[i]; g = r["W"] + r["L"] + r["T"]
        cg = r["cW"] + r["cL"] + r["cT"]
        cat_ap = sum(v[0] for v in r["catAP"].values()) / max(sum(v[1] for v in r["catAP"].values()), 1)
        exp = cat_ap * cg            # expected category wins (ties count half) vs. an average opponent
        standings.append({
            "id": i, "name": names[i], "W": r["cW"], "L": r["cL"], "T": r["cT"],   # standings = category record
            "pct": (r["cW"] + 0.5 * r["cT"]) / max(cg, 1),
            "mW": r["W"], "mL": r["L"], "mT": r["T"],                               # matchup record (info)
            "allPlayPct": r["apW"] / r["apG"] if r["apG"] else None,                # matchup all-play
            "catAllPlayPct": cat_ap,
            "expW": exp, "luck": (r["cW"] + 0.5 * r["cT"]) - exp,
            "catAllPlay": {c: (v[0] / v[1] if v[1] else None) for c, v in r["catAP"].items()},
            "catAvg": {c: float(np.nanmean([weeks[p][i][k] for p in weeks if i in weeks[p]])) if weeks else None
                       for k, c in enumerate(CATS)},
        })
    final_rs = last >= RS
    seeds = {t["id"]: t.get("seed") for t in L["teams"]}
    standings.sort(key=lambda s: (seeds[s["id"]] or 99) if final_rs and all(seeds.values())
                   else (-s["pct"], -(s["mW"] + 0.5 * s["mT"])))
    for k, s in enumerate(standings, 1): s["rank"] = k

    # weekly results
    weekly = []
    for m in sorted(L["matchups"], key=lambda m: (m["period"], m["tier"] != "WINNERS_BRACKET")):
        if not done(m): continue
        h, a = m["home"], m["away"]
        w, l, t = compare(vec(h["stats"]), vec(a["stats"]))
        weekly.append({"period": m["period"], "tier": m["tier"], "home": h["teamId"], "away": a["teamId"],
                       "score": [int(w), int(l), int(t)], "winner": m["winner"],
                       "homeStats": {c: h["stats"].get(c) for c in CATS + ["OUTS"]},
                       "awayStats": {c: a["stats"].get(c) for c in CATS + ["OUTS"]}})
    return dict(RS=RS, ids=ids, names=names, reg=reg, weeks=weeks, last=last, standings=standings, weekly=weekly)


# ---------------------------------------------------------------- simulation
def simulate(L, T, upto):
    """Odds given results through period `upto` (0 = preseason). Returns {team: probs}."""
    ids, RS = T["ids"], T["RS"]
    idx = {t: k for k, t in enumerate(ids)}
    nT = len(ids)
    # empirical weekly distributions from weeks <= upto
    own = {t: [T["weeks"][p][t] for p in T["weeks"] if p <= upto and t in T["weeks"][p]] for t in ids}
    pool = [v for t in ids for v in own[t]]
    if not pool:  # preseason: use every week of the season as a neutral pool (teams identical)
        pool = [v for p in T["weeks"] for v in T["weeks"][p].values()]
    pool = np.array(pool)

    def draw(t, n):
        mine = np.array(own[t]) if own[t] else pool
        k = len(own[t]); p_own = k / (k + SHRINK)
        use_own = rng.random(n) < p_own
        out = pool[rng.integers(0, len(pool), n)]
        if k: out[use_own] = mine[rng.integers(0, k, use_own.sum())]
        return out

    W = np.zeros((NSIM, nT)); G = np.zeros((NSIM, nT)); CW = np.zeros((NSIM, nT)); CG = np.zeros((NSIM, nT))
    for m in T["reg"]:
        h, a = idx[m["home"]["teamId"]], idx[m["away"]["teamId"]]
        if done(m) and m["period"] <= upto:
            w, l, t = compare(vec(m["home"]["stats"]), vec(m["away"]["stats"]))
            w, l, t = np.full(NSIM, w), np.full(NSIM, l), np.full(NSIM, t)
        else:
            w, l, t = compare(draw(m["home"]["teamId"], NSIM), draw(m["away"]["teamId"], NSIM))
        hw = np.where(w > l, 1.0, np.where(w == l, 0.5, 0.0))
        W[:, h] += hw; W[:, a] += 1 - hw; G[:, h] += 1; G[:, a] += 1
        CW[:, h] += w + 0.5 * t; CW[:, a] += l + 0.5 * t; CG[:, h] += 10; CG[:, a] += 10
    # standings are by category record (H2H each category); matchup record as tiebreak
    key = CW / np.maximum(CG, 1) + 1e-4 * W / np.maximum(G, 1) + 1e-7 * rng.random((NSIM, nT))
    order = np.argsort(-key, axis=1)  # order[:, 0] = seed 1 (team index)
    seeds_known = upto >= RS and all(t.get("seed") for t in L["teams"])
    if seeds_known:  # use ESPN's official seeding (its tiebreakers)
        off = [idx[t["id"]] for t in sorted(L["teams"], key=lambda t: t["seed"])]
        order = np.tile(off, (NSIM, 1))

    actual = {}
    for m in L["matchups"]:
        if m["tier"] == "WINNERS_BRACKET" and done(m) and m["period"] <= upto:
            h, a = m["home"]["teamId"], m["away"]["teamId"]
            actual[(m["period"], frozenset((h, a)))] = h if m["winner"] == "HOME" else a

    def game(p, A, B):
        """A, B: arrays of team ids, A is the higher seed. Returns winner array."""
        def many(X):
            out = np.empty((len(X), len(CATS)))
            for t in np.unique(X):
                sel = X == t; out[sel] = draw(int(t), int(sel.sum()))
            return out
        w, l, _ = compare(many(A), many(B))
        win = np.where(w >= l, A, B)  # tie -> higher seed
        for (pp, pair), winner in actual.items():
            if pp != p: continue
            a, b = tuple(pair)
            sel = ((A == a) & (B == b)) | ((A == b) & (B == a))
            win[sel] = winner
        return win

    tid = np.array(ids)
    S = tid[order]  # team ids by seed
    p1, p2, p3 = RS + 1, RS + 2, RS + 3
    w36 = game(p1, S[:, 2], S[:, 5]); w45 = game(p1, S[:, 3], S[:, 4])
    seedof = lambda team: np.argmax(S == team[:, None], axis=1)
    lo = np.where(seedof(w36) > seedof(w45), w36, w45); hi = np.where(seedof(w36) > seedof(w45), w45, w36)
    f1 = game(p2, S[:, 0], lo); f2 = game(p2, S[:, 1], hi)
    a_hi = np.where(seedof(f1) < seedof(f2), f1, f2); a_lo = np.where(seedof(f1) < seedof(f2), f2, f1)
    champ = game(p3, a_hi, a_lo); runner = np.where(champ == a_hi, a_lo, a_hi)

    out = {}
    for t in ids:
        c = (champ == t).mean(); r = (runner == t).mean()
        s1 = (S[:, 0] == t).mean(); s2 = (S[:, 1] == t).mean()
        po = (S[:, :6] == t).any(1).mean()
        out[t] = {"playoffs": po, "bye": s1 + s2, "rs1": s1, "rs2": s2, "final": c + r, "champ": c,
                  "expCatW": float(CW[:, idx[t]].mean()),
                  "ev": PAY["champ"] * c + PAY["runner"] * r + PAY["rs1"] * s1 + PAY["rs2"] * s2 - BUYIN}
    return out


# ---------------------------------------------------------------- history
def history(seasons):
    fr = {}      # franchise id -> per-season rows
    h2h = {}     # (a, b) -> [W, L, T]
    recs = {c: [] for c in CATS + ["catW"]}
    for L, T in seasons:
        y = L["season"]
        champ = runner = None
        for m in L["matchups"]:
            if m["tier"] == "WINNERS_BRACKET" and m["period"] == T["RS"] + 3 and done(m):
                h, a = m["home"]["teamId"], m["away"]["teamId"]
                champ, runner = (h, a) if m["winner"] == "HOME" else (a, h)
        for s in T["standings"]:
            fr.setdefault(s["id"], []).append({"season": y, "name": s["name"], "W": s["W"], "L": s["L"], "T": s["T"],
                                               "rsRank": s["rank"], "luck": s["luck"],
                                               "finish": "Champion" if s["id"] == champ else ("Runner-up" if s["id"] == runner else None),
                                               "finalRank": next((t.get("finalRank") for t in L["teams"] if t["id"] == s["id"]), None)})
        for m in L["matchups"]:
            if not done(m): continue
            h, a = m["home"]["teamId"], m["away"]["teamId"]
            hv, av = vec(m["home"]["stats"]), vec(m["away"]["stats"])
            res = {"HOME": (0, 1), "AWAY": (1, 0)}.get(m["winner"])
            for x, y2, k in ((h, a, 0), (a, h, 1)):
                r = h2h.setdefault(f"{x}-{y2}", [0, 0, 0])
                if res is None: r[2] += 1
                elif res[k] == 0: r[0] += 1
                else: r[1] += 1
            w, l, t = compare(hv, av)
            for team, v, st, cw in ((h, hv, m["home"]["stats"], w), (a, av, m["away"]["stats"], l)):
                base = {"season": y, "period": m["period"], "team": team, "name": T["names"][team]}
                recs["catW"].append({**base, "value": int(cw)})
                for k, c in enumerate(CATS):
                    if c in LOW and (st.get("OUTS") or 0) < MIN_OUTS: continue
                    recs[c].append({**base, "value": float(v[k])})
    top = {}
    for c, lst in recs.items():
        lst.sort(key=lambda r: r["value"], reverse=c not in LOW)
        top[c] = {"best": lst[:5], "worst": lst[-5:][::-1]}
    latest = {}
    for L, T in seasons:
        for t in L["teams"]: latest[t["id"]] = t["name"]
    return {"franchises": fr, "h2h": h2h, "records": top, "currentNames": latest}


def main():
    seasons = []
    for f in sorted(glob.glob("data/league_*.json")):
        L = json.load(open(f)); seasons.append((L, season_tables(L)))
    site = {"cats": CATS, "low": sorted(LOW), "payouts": PAY, "buyIn": BUYIN, "seasons": {}}
    for L, T in seasons:
        RS = T["RS"]
        played_all = [m["period"] for m in L["matchups"] if done(m)]
        last_all = max(played_all, default=0)
        steps = list(range(0, min(T["last"], RS) + 1)) + [p for p in (RS + 1, RS + 2, RS + 3) if p <= last_all]
        timeline = {}
        for k in steps:
            timeline[k] = simulate(L, T, k)
            print(L["season"], "odds after period", k)
        cur = steps[-1]
        site["seasons"][L["season"]] = {
            "name": L["name"], "RS": RS, "lastPeriod": T["last"], "lastAny": last_all,
            "teams": [{"id": i, "name": T["names"][i]} for i in T["ids"]],
            "standings": T["standings"], "weekly": T["weekly"],
            "odds": timeline[cur], "oddsAsOf": cur,
            "timeline": {k: {t: {m: round(x, 4) for m, x in v.items()} for t, v in o.items()} for k, o in timeline.items()},
            # a finished season's "current" odds are just the outcome; default the table to the eve of the playoffs
            "oddsDefault": RS if last_all > RS else cur,
        }
    site["history"] = history(seasons)
    site["latest"] = max(site["seasons"])
    import datetime
    site["built"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    os.makedirs("docs/data", exist_ok=True)
    json.dump(site, open("docs/data/site.json", "w"), default=float, separators=(",", ":"))
    print("wrote docs/data/site.json")


if __name__ == "__main__":
    main()
