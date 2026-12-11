"""Dane przykladowe (DEMO): symuluje odpowiedzi odds-api.io i ESPN i przepuszcza je
przez ten sam pipeline co prawdziwe dane. Wszystkie druzyny i zawodnicy sa zmyslone."""
import json
import math
import os
import random
import shutil
import tempfile
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

BOOKS = ["STS PL", "Superbet PL", "Betclic PL", "eFortuna PL"]

LEAGUES = {
    "eng.1": ("England - Premier League", "england-premier-league",
              [("Northbridge FC", "Northbridge"), ("Redhaven Athletic", "Redhaven"), ("Lakeside Rovers", "Lakeside Rovers FC"),
               ("Kingsford City", "Kingsford"), ("Ashgate United", "Ashgate Utd"), ("Elmstead Town", "Elmstead")]),
    "esp.1": ("Spain - LaLiga", "spain-laliga",
              [("Real Costaverde", "Costaverde"), ("Atlético Sierra", "Atletico Sierra"), ("CD Puerto Alto", "Puerto Alto"),
               ("Deportivo Lumbre", "Dep. Lumbre"), ("UD Valdemar", "Valdemar"), ("Racing Olivo", "Racing Olivo")]),
    None: ("Poland - Ekstraklasa", "poland-ekstraklasa",
           [("Fikcja Gdańsk", "Fikcja Gdansk"), ("Przykład Kraków", "Przyklad Krakow"), ("Testowo Łódź", "Testowo Lodz"),
            ("Demo Poznań", "Demo Poznan")]),
}

FIRST = ["Jan", "Mateo", "Luca", "Oskar", "Noah", "Iker", "Kacper", "Théo", "Emil", "Dario", "Hugo", "Filip",
         "Marek", "Álvaro", "Jonas", "Rafael", "Bruno", "Szymon", "Pietro", "Lars"]
LAST = ["Kowalczyk", "Moreno", "Hartley", "Øster", "Brennan", "Lindqvist", "Santoro", "Zieliński", "Duarte",
        "Fairclough", "Ibáñez", "Novak", "Whitmore", "Castell", "Ferreira", "Kessler", "Marchetti", "Wójcik",
        "Okafor", "Delgado", "Ashby", "Rinaldi", "Sørensen", "Calloway", "Prieto", "Mazur", "Vance", "Galli"]

# srednie na mecz: strzaly, celne, faule, faulowany, spalone, obrony
POS_MEAN = {"G": (0, 0, 0.1, 0.2, 0, 3.0), "D": (0.6, 0.15, 1.1, 0.7, 0.05, 0), "M": (1.3, 0.45, 1.2, 1.3, 0.1, 0),
            "F": (2.4, 0.95, 0.9, 1.5, 0.6, 0)}
ESPN_KEYS = ["totalShots", "shotsOnTarget", "foulsCommitted", "foulsSuffered", "offsides", "saves"]


def poisson(rng, lam):
    if lam <= 0:
        return 0
    L, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= rng.random()
        if p < L:
            return k
        k += 1


def season_of(d):
    return d.year if d.month >= 7 else d.year - 1


def p_over(lam, line):
    k = int(math.floor(line))
    return 1 - sum(math.exp(-lam) * lam ** i / math.factorial(i) for i in range(k + 1))


class World:
    def __init__(self, now, seed=7):
        self.rng = rng = random.Random(seed)
        self.now = now
        self.teams = {}      # espn team id -> dict
        self.events = {}     # espn event id -> dict
        self.odds_events = []
        tid, pid, eid = 100, 1000, 500000
        for lg, (lname, slug, teams) in LEAGUES.items():
            ids = []
            for espn_name, odds_name in teams:
                tid += 1
                roster = []
                for pos, n in (("G", 1), ("D", 5), ("M", 6), ("F", 4)):
                    for _ in range(n):
                        pid += 1
                        base = POS_MEAN[pos]
                        f = rng.uniform(0.55, 1.7)
                        roster.append({"id": str(pid), "name": f"{rng.choice(FIRST)} {rng.choice(LAST)}", "pos": pos,
                                       "mean": [b * f for b in base], "reg": rng.random() < 0.8})
                self.teams[str(tid)] = {"id": str(tid), "name": espn_name, "odds": odds_name, "abbr": espn_name[:3].upper(),
                                        "lg": lg, "slug": slug, "lname": lname, "roster": roster}
                ids.append(str(tid))
            # przeszle mecze: 30 kolejek poprzedniego sezonu + 12 biezacego
            prev_end = datetime(season_of(now), 5, 25, 15, tzinfo=timezone.utc)
            dates = [prev_end - timedelta(days=7 * r) for r in range(29, -1, -1)]
            dates += [now - timedelta(days=7 * r - rng.randint(0, 2), hours=rng.randint(0, 6)) for r in range(12, 0, -1)]
            for d in dates:
                rng.shuffle(ids)
                for i in range(0, len(ids) - 1, 2):
                    eid += 1
                    self.events[str(eid)] = self.make_game(str(eid), lg, ids[i], ids[i + 1], d, True)
            # nadchodzace
            rng.shuffle(ids)
            for i in range(0, len(ids) - 1, 2):
                eid += 1
                d = now + timedelta(hours=rng.choice([20, 26, 30, 44]))
                d = d.replace(minute=rng.choice([0, 30]), second=0)
                ev = self.make_game(str(eid), lg, ids[i], ids[i + 1], d, False)
                self.events[str(eid)] = ev
                self.odds_events.append({"id": 9000000 + eid, "home": self.teams[ids[i]]["odds"],
                                         "away": self.teams[ids[i + 1]]["odds"], "date": d.strftime("%Y-%m-%dT%H:%M:%SZ"),
                                         "status": "pending", "sport": {"name": "Football", "slug": "football"},
                                         "league": {"name": lname, "slug": slug}, "_espn": str(eid)})

    def make_game(self, eid, lg, h, a, d, completed):
        rng = self.rng
        g = {"id": eid, "lg": lg, "home": h, "away": a, "date": d.strftime("%Y-%m-%dT%H:%MZ"), "completed": completed,
             "lines": {}}
        if completed:
            for t in (h, a):
                roster = self.teams[t]["roster"]
                gk = [p for p in roster if p["pos"] == "G"]
                out = [p for p in roster if p["pos"] != "G"]
                regs = [p for p in out if p["reg"]]
                others = [p for p in out if not p["reg"]]
                rng.shuffle(regs)
                rng.shuffle(others)
                starters = (regs + others)[:10]
                bench = [p for p in out if p not in starters]
                subs = rng.sample(bench, min(3, len(bench)))
                lines = []
                for p in gk + starters + bench:
                    st = p in gk or p in starters
                    sin = p in subs
                    played = st or sin
                    mins = 90 if st else (rng.randint(15, 35) if sin else 0)
                    vals = [poisson(rng, m * mins / 90) if played else 0 for m in p["mean"]]
                    lines.append({"p": p, "starter": st, "subIn": sin, "mins": mins, "vals": vals,
                                  "subOut": st and rng.random() < 0.25})
                g["lines"][t] = lines
        return g

    # ---------------------------------------------------------------- ESPN
    def espn_event_json(self, ev):
        comps = []
        for side, t in (("home", ev["home"]), ("away", ev["away"])):
            tm = self.teams[t]
            comps.append({"id": t, "homeAway": side, "score": str(self.rng.randint(0, 3)) if ev["completed"] else None,
                          "team": {"id": t, "displayName": tm["name"], "shortDisplayName": tm["name"].split()[0],
                                   "name": tm["name"], "abbreviation": tm["abbr"], "location": tm["name"]}})
        return {"id": ev["id"], "date": ev["date"], "name": "x",
                "competitions": [{"date": ev["date"], "status": {"type": {"completed": ev["completed"],
                                                                        "name": "STATUS_FULL_TIME" if ev["completed"] else "STATUS_SCHEDULED"}},
                                  "competitors": comps}]}

    def espn(self, url, params=None):
        path = urlparse(url).path
        parts = path.split("/")
        lg = parts[parts.index("soccer") + 1]
        if path.endswith("/scoreboard"):
            day = params["dates"]
            evs = [self.espn_event_json(e) for e in self.events.values()
                   if e["lg"] == lg and e["date"][:10].replace("-", "") == day]
            return {"events": evs}, {}
        if path.endswith("/schedule"):
            tid = parts[-2]
            season = int((params or {}).get("season") or season_of(self.now))
            evs = [self.espn_event_json(e) for e in self.events.values()
                   if e["lg"] == lg and tid in (e["home"], e["away"]) and e["completed"]
                   and season_of(datetime.strptime(e["date"], "%Y-%m-%dT%H:%MZ")) == season]
            return {"events": evs}, {}
        if path.endswith("/summary"):
            ev = self.events[str(params["event"])]
            ej = self.espn_event_json(ev)
            rosters = []
            for t in (ev["home"], ev["away"]):
                roster = []
                for ln in ev["lines"].get(t, []):
                    p = ln["p"]
                    plays = []
                    if ln["subIn"]:
                        plays.append({"substitution": True, "clock": {"displayValue": f"{90 - ln['mins']}'"}})
                    if ln["subOut"]:
                        plays.append({"substitution": True, "clock": {"displayValue": f"{self.rng.randint(60, 85)}'"}})
                    stats = [{"name": k, "value": v} for k, v in zip(ESPN_KEYS, ln["vals"]) if k != "saves" or p["pos"] == "G"]
                    roster.append({"starter": ln["starter"], "subbedIn": ln["subIn"], "subbedOut": ln["subOut"],
                                   "athlete": {"id": p["id"], "displayName": p["name"],
                                               "shortName": f"{p['name'][0]}. {p['name'].split()[-1]}"},
                                   "position": {"abbreviation": p["pos"]}, "plays": plays, "stats": stats})
                rosters.append({"team": {"id": t, "displayName": self.teams[t]["name"]}, "roster": roster})
            return {"header": {"competitions": ej["competitions"]}, "rosters": rosters}, {}
        raise ValueError(path)

    # ---------------------------------------------------------------- odds-api.io
    def label_for(self, name, style):
        first, last = name.split()[0], name.split()[-1]
        return {0: name, 1: f"{first[0]}. {last}", 2: f"{last}, {first}"}[style]

    def odds(self, url, params=None):
        path = urlparse(url).path.replace("/v3", "")
        h = {"x-ratelimit-remaining": "4987"}
        if path == "/bookmakers/selected":
            return [{"name": b} for b in BOOKS], h
        if path == "/leagues":
            return [{"name": v[0], "slug": v[1], "eventsCount": 30} for v in LEAGUES.values()], h
        if path == "/events":
            return [{k: v for k, v in e.items() if k != "_espn"} for e in self.odds_events
                    if e["league"]["slug"] == params["league"]], h
        if path == "/odds/multi":
            ids = params["eventIds"].split(",")
            return [self.odds_for(e) for e in self.odds_events if str(e["id"]) in ids], h
        raise ValueError(path)

    def emp_mean(self, p, idx):
        if not hasattr(self, "_emp"):
            self._emp = {}
        k = (p["id"], idx)
        if k not in self._emp:
            vals = [ln["vals"][idx] * 90 / max(ln["mins"], 1) for e in self.events.values() if e["completed"]
                    for side in e["lines"].values() for ln in side if ln["p"] is p and ln["mins"] >= 45]
            self._emp[k] = sum(vals) / len(vals) if vals else None
        return self._emp[k]

    def odds_for(self, oe):
        rng = random.Random(oe["id"])
        ev = self.events[oe["_espn"]]
        out = {k: v for k, v in oe.items() if k != "_espn"}
        out["bookmakers"] = {}
        markets_def = [("Player Shots", 0, [0.5, 1.5, 2.5], "MF"), ("Player Shots on Target", 1, [0.5, 1.5], "MF"),
                       ("Player Fouls", 2, [0.5, 1.5], "DMF"), ("Player To Be Fouled", 3, [0.5, 1.5], "MF"),
                       ("Player Tackles", None, [0.5, 1.5], "DM"), ("Goalkeeper Saves", 5, [1.5, 2.5, 3.5], "G")]
        for bi, book in enumerate(BOOKS):
            mk = []
            style = bi % 3
            for mname, idx, lines, poss in markets_def:
                if rng.random() < 0.15:
                    continue
                name = mname + (" incl. Substitute" if (book == "Betclic PL" and mname.startswith("Player Shots")) else "")
                entries = []
                for t in (ev["home"], ev["away"]):
                    for p in self.teams[t]["roster"]:
                        if p["pos"] not in poss or not p["reg"]:
                            continue
                        lam = p["mean"][idx] if idx is not None else (1.6 if p["pos"] == "D" else 1.1)
                        if idx is not None:
                            emp = self.emp_mean(p, idx)
                            lam = 0.35 * lam + 0.65 * emp if emp is not None else lam
                            lam *= rng.uniform(0.92, 1.08)
                        for line in lines:
                            if line > lam * 2.2 + 0.5:
                                continue
                            po = min(max(p_over(lam, line), 0.04), 0.96)
                            noise = rng.uniform(0.9, 1.1)
                            o = round(max(1.02, 1 / (po * 1.08) * noise), 2)
                            u = round(max(1.02, 1 / ((1 - po) * 1.08) / noise), 2)
                            lab = self.label_for(p["name"], style)
                            if book == "eFortuna PL":
                                entries.append({"label": f"{lab} Over {line}", "odds": f"{o:.2f}"})
                            else:
                                entries.append({"label": lab, "hdp": line, "over": f"{o:.2f}", "under": f"{u:.2f}"})
                mk.append({"name": name, "updatedAt": "2026-12-11T10:00:00Z", "odds": entries})
            mk.append({"name": "ML", "odds": [{"home": "2.10", "draw": "3.40", "away": "3.20"}]})
            out["bookmakers"][book] = mk
        return out


def build_demo(cfg, out_dir, now=None):
    import update
    now = now or datetime.now(timezone.utc).replace(microsecond=0)
    w = World(now)
    cfg = dict(cfg)
    cfg["leagues"] = [
        {"name": "Premier League", "odds_slug": "england-premier-league", "match": "^england-premier-league\\b", "espn": "eng.1"},
        {"name": "LaLiga", "odds_slug": "spain-laliga", "match": "^spain-la-?liga\\b", "espn": "esp.1"},
        {"name": "Ekstraklasa", "odds_slug": "poland-ekstraklasa", "match": "ekstraklasa", "espn": None},
    ]
    cfg["bookmakers"] = []
    tmp = tempfile.mkdtemp()
    try:
        os.makedirs(out_dir, exist_ok=True)
        picks_path = os.path.join(out_dir, "picks.json")
        if os.path.exists(picks_path):
            os.remove(picks_path)
        latest, picks = update.run(cfg, "demo", now=now, odds_fetch=w.odds, espn_fetch=w.espn,
                                   out_dir=out_dir, cache_dir=os.path.join(tmp, "espn"), pause=0)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    latest["demo"] = True
    # zmyslona historia typow do podgladu archiwum
    rng = random.Random(3)
    hist = []
    stats = ["shots", "sot", "fouls", "fouled", "saves"]
    for i in range(46):
        d = now - timedelta(days=rng.randint(1, 40), hours=rng.randint(0, 10))
        odds = round(rng.uniform(1.55, 3.2), 2)
        st = rng.choices(["won", "lost", "void"], [0.47, 0.49, 0.04])[0]
        stat = rng.choice(stats)
        line = rng.choice([0.5, 1.5, 2.5])
        hist.append({"key": f"demo{i}", "created": d.strftime("%Y-%m-%dT%H:%M:%SZ"),
                     "kickoff": (d + timedelta(hours=20)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                     "league": rng.choice(["Premier League", "LaLiga"]), "match": "Northbridge FC - Kingsford City",
                     "player": f"{rng.choice(FIRST)} {rng.choice(LAST)}", "stat": stat, "line": line,
                     "side": rng.choice(["o", "o", "u"]), "book": rng.choice(BOOKS), "odds": odds,
                     "p": round(1 / odds + 0.07, 3), "ev": round(rng.uniform(0.08, 0.3), 3),
                     "cov5": [rng.randint(3, 5), 5], "cov10": [rng.randint(6, 10), 10], "status": st,
                     "result": float(line + (0.5 if st == "won" else -0.5))})
    from logic import picks_summary
    picks["picks"] = hist + picks["picks"]
    picks["summary"] = picks_summary(picks["picks"], cfg.get("tax", 0.12))
    for name, data in (("latest.json", latest), ("picks.json", picks)):
        with open(os.path.join(out_dir, name), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    print("DEMO gotowe")
    return latest, picks
