#!/usr/bin/env python3
"""Pitch Lab - codzienna aktualizacja danych.

Uruchamiane automatycznie przez GitHub Actions. Lokalnie:
    ODDS_API_KEY=... python scripts/update.py
    python scripts/update.py --demo      (dane przykladowe, bez API)
"""
import argparse
import json
import os
import sys
import traceback
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from logic import (HIST_K, STATS, best_and_avg, build_prop_stats, market_stat, match_events,  # noqa: E402
                   match_player, norm, parse_dt, parse_prop_entry, person_key, picks_summary, settle_value)
from sources import ESPN, HttpError, OddsAPI, http_json, name_of  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ESPN_STAT_ORDER = [k for k, (_, e) in STATS.items() if e]  # kolejnosc wartosci w logach zawodnikow


def iso(d):
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, data, compact=True):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        if compact:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
        else:
            json.dump(data, f, ensure_ascii=False, indent=1)


def log(msg):
    print(msg, flush=True)


# --------------------------------------------------------------------------- kroki

def resolve_leagues(cfg_leagues, odds_leagues, diag):
    slugs = {l.get("slug"): l for l in odds_leagues if isinstance(l, dict)}
    out = []
    for lg in cfg_leagues:
        slug = lg.get("odds_slug")
        if slug not in slugs and odds_leagues:
            import re
            rx = re.compile(lg.get("match", lg["name"]), re.I)
            cands = [l for l in odds_leagues if rx.search(f"{l.get('slug', '')} {l.get('name', '')}")]
            if cands:
                slug = max(cands, key=lambda l: l.get("eventsCount") or 0).get("slug")
        found = slug in slugs or not odds_leagues
        diag["leagues"].append({"name": lg["name"], "slug": slug, "found": bool(found),
                                "events_in_api": (slugs.get(slug) or {}).get("eventsCount")})
        out.append({**lg, "odds_slug": slug})  # probujemy nawet gdy slug nie wyszedl na liscie
    return out


def collect_props(odds_events_full, books, diag, debug):
    """Z odpowiedzi /odds/multi buduje: {event_id: {key: prop}}."""
    by_event = {}
    for ev in odds_events_full:
        eid = str(ev.get("id"))
        props = by_event.setdefault(eid, {})
        bm = ev.get("bookmakers") or {}
        if isinstance(bm, list):
            bm = {name_of(x): x.get("markets", []) for x in bm if isinstance(x, dict)}
        for book, markets in bm.items():
            bd = diag["bookmakers"].setdefault(book, {"events": 0, "events_with_props": 0, "entries": 0,
                                                      "unparsed": 0, "markets": {}})
            bd["events"] += 1
            had = False
            for m in markets or []:
                mname = m.get("name", "")
                stat, variant = market_stat(mname)
                is_playerish = stat or "player" in mname.lower() or "goalkeeper" in mname.lower()
                if is_playerish:
                    bd["markets"][mname] = bd["markets"].get(mname, 0) + len(m.get("odds") or [])
                    dkey = f"{book} | {mname}"
                    if dkey not in debug and m.get("odds"):
                        debug[dkey] = (m.get("odds") or [])[:3]
                if not stat:
                    continue
                for entry in m.get("odds") or []:
                    pe = parse_prop_entry(entry)
                    if not pe:
                        bd["unparsed"] += 1
                        continue
                    bd["entries"] += 1
                    had = True
                    key = f"{norm(pe['player'])}|{stat}|{pe['line']}"
                    p = props.setdefault(key, {"player": pe["player"], "stat": stat, "line": pe["line"],
                                               "offers": {}})
                    cur = p["offers"].setdefault(book, {"o": None, "u": None, "v": variant})
                    if pe["over"]:
                        cur["o"] = max(cur["o"] or 0, pe["over"])
                    if pe["under"]:
                        cur["u"] = max(cur["u"] or 0, pe["under"])
            if had:
                bd["events_with_props"] += 1
    return by_event


def espn_upcoming(espn, league, now, days_ahead, diag):
    events = {}
    for d in range(-1, days_ahead + 2):
        day = (now + timedelta(days=d)).strftime("%Y%m%d")
        try:
            for e in espn.scoreboard(league, day):
                comp = (e.get("competitions") or [{}])[0]
                if ((comp.get("status") or {}).get("type") or {}).get("completed"):
                    continue
                sides = {}
                for c in comp.get("competitors") or []:
                    t = c.get("team") or {}
                    sides[c.get("homeAway")] = {
                        "id": str(t.get("id") or c.get("id")),
                        "abbr": t.get("abbreviation"),
                        "name": t.get("displayName"),
                        "names": [t.get("displayName"), t.get("shortDisplayName"), t.get("name"),
                                  t.get("location"), t.get("abbreviation")],
                    }
                if "home" in sides and "away" in sides:
                    events[str(e["id"])] = {"id": str(e["id"]), "date": e.get("date"),
                                            "home": sides["home"], "away": sides["away"]}
        except HttpError as ex:
            diag["errors"].append(f"ESPN scoreboard {league} {day}: {ex}")
    return list(events.values())


def season_year(d):
    """Sezon ligowy w Europie zaczyna sie latem: grudzien 2026 -> sezon 2026 (2026/27)."""
    return d.year if d.month >= 7 else d.year - 1


def is_completed(e):
    return bool((((e.get("competitions") or [{}])[0].get("status") or {}).get("type") or {}).get("completed"))


def team_events(espn, league, team_id, seasons, cache, diag):
    """Ukonczone mecze ligowe druzyny z biezacego (i poprzedniego) sezonu, od najnowszego."""
    ck = f"ev:{league}:{team_id}"
    if ck in cache:
        return cache[ck]
    evs = {}
    for i, season in enumerate(seasons):
        try:
            # biezacy sezon bez parametru (domyslny w ESPN), poprzedni z ?season=
            sched = espn.schedule(league, team_id, season=None if i == 0 else season)
        except HttpError as ex:
            (diag["errors"] if i == 0 else diag["warnings"]).append(
                f"ESPN terminarz {league}/{team_id} (sezon {season}): {ex}")
            continue
        for e in sched:
            if is_completed(e) and e.get("id") is not None:
                evs.setdefault(str(e["id"]), e)
    done = sorted(evs.values(), key=lambda e: e.get("date") or "", reverse=True)
    cache[ck] = done
    return done


def prefetch_history(espn, team_ev, depth_steps, budget, diag):
    """Pobiera brakujace mecze do cache: najpierw ostatnie mecze wszystkich druzyn, potem starsze,
    zeby przy wyczerpanym limicie kazdy mial chociaz L5/L10."""
    for step, depth in enumerate(depth_steps):
        last = step == len(depth_steps) - 1
        for (league, _tid), evs in team_ev.items():
            for e in evs[:depth]:
                eid = str(e["id"])
                if os.path.exists(os.path.join(espn.cache_dir, f"{eid}.json")):
                    continue
                if budget["left"] <= 0:
                    if last:
                        diag["espn"]["skipped_budget"] += 1
                    continue
                try:
                    espn.summary(league, eid)
                except HttpError as ex:
                    diag["errors"].append(f"ESPN mecz {eid}: {ex}")
                budget["left"] -= 1


def team_logs(espn, league, team_id, evs, season_start, cache, last_n):
    """Mecze druzyny z cache -> (logi zawodnikow, kandydaci do dopasowania nazwisk).

    Kandydaci to zawodnicy z biezacego sezonu (albo z 10 ostatnich meczow, gdy sezon dopiero
    ruszyl), zeby nie mylic obecnej kadry z pilkarzami, ktorzy juz odeszli."""
    ck = f"logs:{league}:{team_id}"
    if ck in cache:
        return cache[ck]
    logs, cands = {}, {}
    for i, e in enumerate(evs[:last_n]):
        s = espn.summary(league, str(e["id"]), allow_fetch=False)
        if not s:
            continue
        d = (s.get("date") or e.get("date") or "")[:10]
        opp = next((t for t in s["teams"] if t["id"] != str(team_id)), {})
        recent = d >= season_start or i < 10
        for p in s["players"]:
            if p["team"] != str(team_id):
                continue
            if recent:
                cands.setdefault(p["id"], {"id": p["id"], "name": p["name"], "short": p["short"], "pos": p["pos"]})
            if not (p["starter"] or p["subIn"]):
                continue
            logs.setdefault(p["id"], []).append({
                "d": d,
                "opp": opp.get("abbr") or (opp.get("name") or "")[:3].upper(),
                "s": 1 if p["starter"] else 0,
                "m": p["mins"],
                "st": p["st"],
            })
    cache[ck] = (logs, list(cands.values()))
    return cache[ck]


def stat_values(log_entries, stat, min_minutes=30):
    """Wartosci statystyki z meczow, w ktorych zawodnik zagral co najmniej min_minutes."""
    key = STATS[stat][1]
    if not key:
        return []
    return [float(g["st"].get(key, 0) or 0) for g in log_entries if (g.get("m") or 0) >= min_minutes]


# --------------------------------------------------------------------------- archiwum

def update_picks(picks_doc, matches, players, espn, cfg, now, diag):
    picks = picks_doc.setdefault("picks", [])
    tax = cfg.get("tax", 0.12)
    # 1) rozliczenie
    for p in picks:
        if p["status"] != "open":
            continue
        ko = parse_dt(p["kickoff"])
        if not ko or now < ko + timedelta(hours=2, minutes=30):
            continue
        if not p.get("espn_event") or not espn:
            continue
        try:
            s = espn.summary(p["espn_league"], p["espn_event"])
        except HttpError as ex:
            diag["errors"].append(f"Rozliczenie {p['player']}: {ex}")
            continue
        if not s or not s.get("completed"):
            if now > ko + timedelta(hours=72):
                p["status"] = "void"
                p["note"] = "brak wyniku"
            continue
        pl = next((x for x in s["players"] if x["id"] == p.get("pid")), None)
        if not pl or not (pl["starter"] or pl["subIn"]):
            p["status"] = "void"
            p["note"] = "nie zagrał"
            continue
        key = STATS[p["stat"]][1]
        v = float(pl["st"].get(key, 0) or 0)
        p["result"] = v
        p["status"] = settle_value(v, p["line"], p["side"])
        p["settled"] = iso(now)
    # 2) nowe typy (paper)
    existing = {p["key"] for p in picks}
    window = timedelta(hours=cfg.get("pick_window_hours", 30))
    cands = []
    for m in matches:
        ko = parse_dt(m["date"])
        if not ko or not (now < ko <= now + window) or not m.get("espn_id"):
            continue
        for pr in m["props"]:
            if not pr.get("pid") or not STATS[pr["stat"]][1]:
                continue
            pinfo = players.get(pr["pid"], {})
            games = pinfo.get("g", [])
            starts5 = sum(g[2] for g in games[:5])
            if len(games) < cfg.get("min_games", 6) or starts5 < cfg.get("min_starts_l5", 3):
                continue
            for side in ("o", "u"):
                ev = (pr.get("ev") or {}).get(side)
                best = (pr.get("best") or {}).get(side)
                if ev is None or not best:
                    continue
                if ev < cfg.get("pick_min_ev", 0.08):
                    continue
                if pr["cov"][side]["l5"][0] < cfg.get("pick_min_cov5", 3):
                    continue
                if not (cfg.get("min_odds", 1.3) <= best[1] <= cfg.get("max_odds", 6.0)):
                    continue
                key = f"{m['id']}|{pr['pid']}|{pr['stat']}|{pr['line']}|{side}"
                if key in existing:
                    continue
                cands.append((ev, key, m, pr, side, best))
    cands.sort(key=lambda x: -x[0])
    per_match = {}
    added = 0
    for ev, key, m, pr, side, best in cands:
        if added >= cfg.get("max_new_picks", 10):
            break
        if per_match.get(m["id"], 0) >= cfg.get("max_picks_per_match", 2):
            continue
        per_match[m["id"]] = per_match.get(m["id"], 0) + 1
        picks.append({
            "key": key, "created": iso(now), "kickoff": m["date"], "league": m["league"],
            "match": f"{m['home']} - {m['away']}", "match_id": m["id"],
            "espn_event": m.get("espn_id"), "espn_league": m.get("espn_league"),
            "player": pr["player"], "pid": pr["pid"], "stat": pr["stat"], "line": pr["line"], "side": side,
            "book": best[0], "odds": best[1], "p": pr["p"][side], "ev": ev,
            "cov5": pr["cov"][side]["l5"], "cov10": pr["cov"][side]["l10"], "status": "open",
        })
        existing.add(key)
        added += 1
    picks_doc["summary"] = picks_summary(picks, tax)
    picks_doc["tax"] = tax
    picks_doc["updated"] = iso(now)
    diag["picks_added"] = added


def compact_match(m):
    """Wersja dla strony: bez pol liczonych (pokrycia/EV liczy przegladarka z logow zawodnikow)."""
    props = []
    for p in m["props"]:
        c = {"st": p["stat"], "l": p["line"],
             "of": {b: [o["o"], o["u"], o["v"]] for b, o in p["offers"].items()}}
        if p["pid"]:
            c["pid"] = p["pid"]
            c["s"] = "h" if p["side"] == "home" else "a"
        else:
            c["n"] = p["player"]
        props.append(c)
    return {k: m[k] for k in ("id", "league", "date", "home", "away", "espn_id", "stats", "books")} | {"props": props}


# --------------------------------------------------------------------------- glowny przebieg

def run(cfg, key, now=None, odds_fetch=http_json, espn_fetch=http_json, out_dir=None, cache_dir=None, pause=0.25):
    now = now or datetime.now(timezone.utc).replace(microsecond=0)
    out_dir = out_dir or os.path.join(ROOT, "site", "data")
    cache_dir = cache_dir or os.path.join(ROOT, "cache", "espn")
    diag = {"generated": iso(now), "errors": [], "warnings": [], "leagues": [], "bookmakers": {},
            "unmatched_events": [], "unmatched_players": [], "espn": {"calls": 0, "cached": 0, "skipped_budget": 0},
            "odds_api": {}}
    debug = {}
    matches = []
    players = {}
    books = []
    espn = ESPN(cache_dir, fetch=espn_fetch, pause=pause)

    try:
        if not key:
            raise RuntimeError("Brak klucza ODDS_API_KEY (GitHub: Settings → Secrets and variables → Actions).")
        odds = OddsAPI(key, fetch=odds_fetch)
        books = [b for b in cfg.get("bookmakers") or [] if b]
        if not books:
            books = odds.selected_bookmakers()
            diag["odds_api"]["bookmakers_source"] = "wybór na koncie odds-api.io"
        else:
            diag["odds_api"]["bookmakers_source"] = "config.json"
        if not books:
            raise RuntimeError("Nie znam bukmacherów: wpisz ich w config.json (pole bookmakers) "
                               "albo wybierz ich na koncie odds-api.io.")
        books = books[:30]
        log(f"Bukmacherzy: {', '.join(books)}")

        try:
            odds_leagues = odds.leagues()
        except HttpError as ex:
            odds_leagues = []
            diag["warnings"].append(f"Nie udało się pobrać listy lig ({ex}) – używam slugów z config.json.")
        leagues = resolve_leagues(cfg["leagues"], odds_leagues, diag)

        days = cfg.get("days_ahead", 2)
        frm, to = iso(now), iso(now + timedelta(days=days))
        events = []
        for lg in leagues:
            try:
                evs = odds.events(lg["odds_slug"], frm, to)
            except HttpError as ex:
                diag["errors"].append(f"Mecze {lg['name']}: {ex}")
                continue
            for e in evs:
                d = parse_dt(e.get("date"))
                if d and d > now:
                    e["_league"] = lg
                    events.append(e)
            log(f"{lg['name']}: {len(evs)} meczów")
        events = events[: cfg.get("max_events", 60)]

        full = []
        for i in range(0, len(events), 10):
            chunk = events[i:i + 10]
            try:
                full.extend(odds.odds_multi([e["id"] for e in chunk], books))
            except HttpError as ex:
                diag["errors"].append(f"Kursy (paczka {i // 10 + 1}): {ex}")
        props_by_event = collect_props(full, books, diag, debug)
        diag["odds_api"].update({"calls": odds.calls, "remaining": odds.remaining, "events": len(events)})

        # ESPN: dopasowanie meczow
        budget = {"left": cfg.get("max_new_summaries", 600)}
        tcache = {}
        espn_by_league = {}
        leagues_with_events = {e["_league"]["odds_slug"] for e in events if props_by_event.get(str(e["id"]))}
        for lg in leagues:
            if lg.get("espn") and lg["odds_slug"] in leagues_with_events:
                espn_by_league[lg["odds_slug"]] = espn_upcoming(espn, lg["espn"], now, days, diag)
        events = sorted(events, key=lambda x: x.get("date") or "")
        espn_pair, teams_needed = {}, []
        for e in events:
            lg = e["_league"]
            eid = str(e["id"])
            if not lg.get("espn"):
                continue
            ee = match_events([e], espn_by_league.get(lg["odds_slug"], [])).get(eid)
            if ee:
                espn_pair[eid] = ee
                if props_by_event.get(eid):
                    for side in ("home", "away"):
                        k = (lg["espn"], ee[side]["id"])
                        if k not in teams_needed:
                            teams_needed.append(k)

        # ESPN: historia druzyn (biezacy + poprzedni sezon), najpierw najnowsze mecze
        cur_season = season_year(now)
        season_start = f"{cur_season}-07-01"
        seasons = [cur_season, cur_season - 1] if cfg.get("history_prev_season", True) else [cur_season]
        hist_n = cfg.get("history_games", 40)
        team_ev = {k: team_events(espn, k[0], k[1], seasons, tcache, diag) for k in teams_needed}
        prefetch_history(espn, team_ev, [5, 10, hist_n], budget, diag)
        diag["espn"]["history_games"] = hist_n
        diag["espn"]["teams"] = len(team_ev)
        diag["espn"]["prev_season_games"] = len({str(x["id"]) for evs in team_ev.values() for x in evs
                                                 if (x.get("date") or "")[:10] < season_start})

        for e in events:
            lg = e["_league"]
            eid = str(e["id"])
            props = props_by_event.get(eid, {})
            m = {"id": eid, "league": lg["name"], "date": e.get("date"), "home": e.get("home"),
                 "away": e.get("away"), "espn_id": None, "espn_league": lg.get("espn"), "stats": False,
                 "props": []}
            team_ids = {}
            if lg.get("espn"):
                ee = espn_pair.get(eid)
                if ee:
                    m["espn_id"] = ee["id"]
                    team_ids = {"home": ee["home"]["id"], "away": ee["away"]["id"]}
                elif props:
                    diag["unmatched_events"].append(f"{lg['name']}: {e.get('home')} - {e.get('away')}")
            cand_by_side, logs_by_side = {}, {}
            if team_ids and props:
                for side, tid in team_ids.items():
                    lg_logs, cands = team_logs(espn, lg["espn"], tid, team_ev.get((lg["espn"], tid), []),
                                               season_start, tcache, hist_n)
                    logs_by_side[side] = lg_logs
                    cand_by_side[side] = cands
                m["stats"] = True
            all_cands = [(s, c) for s, cs in cand_by_side.items() for c in cs]
            cand_list = [c for _, c in all_cands]
            side_of = {c["id"]: s for s, c in all_cands}
            pid_cache = {}
            merged = {}
            for p in props.values():
                lab = p["player"]
                if lab not in pid_cache:
                    pid_cache[lab] = match_player(lab, cand_list) if cand_list else None
                    if cand_list and not pid_cache[lab]:
                        diag["unmatched_players"].append(f"{lab} ({e.get('home')} - {e.get('away')})")
                pid = pid_cache[lab]
                k = f"{pid or 'n:' + person_key(lab)}|{p['stat']}|{p['line']}"
                q = merged.setdefault(k, {"player": lab, "pid": pid, "side": side_of.get(pid),
                                          "stat": p["stat"], "line": p["line"], "offers": {}})
                if len(lab) > len(q["player"]):
                    q["player"] = lab
                for bk, o in p["offers"].items():
                    cur = q["offers"].setdefault(bk, {"o": None, "u": None, "v": o["v"]})
                    for sd in ("o", "u"):
                        if o[sd] and (not cur[sd] or o[sd] > cur[sd]):
                            cur[sd] = o[sd]
            for q in merged.values():
                pid, side = q["pid"], q["side"]
                q["best"], q["avg"] = best_and_avg(q["offers"])
                values = []
                if pid:
                    entries = logs_by_side.get(side, {}).get(pid, [])
                    values = stat_values(entries, q["stat"], cfg.get("min_minutes", 30))
                    cinfo = next(c for c in cand_list if c["id"] == pid)
                    q["player"] = cinfo["name"]
                    if pid not in players:
                        players[pid] = {
                            "n": cinfo["name"], "pos": cinfo.get("pos"),
                            "team": m["home"] if side == "home" else m["away"],
                            "g": [[g["d"], g["opp"], g["s"], g["m"],
                                   [g["st"].get(STATS[k][1], 0) or 0 for k in ESPN_STAT_ORDER]]
                                  for g in entries],
                        }
                build_prop_stats(q, values)
                m["props"].append(q)
            m["props"].sort(key=lambda x: (x["side"] or "z", x["player"], x["stat"], x["line"]))
            m["books"] = sorted({b for p in m["props"] for b in p["offers"]})
            matches.append(m)

        diag["espn"].update({"calls": espn.calls, "cached": espn.cached_hits})
        diag["unmatched_players"] = sorted(set(diag["unmatched_players"]))[:200]
    except Exception as ex:  # zawsze zapisz strone, nawet przy bledzie
        diag["errors"].append(f"{type(ex).__name__}: {ex}")
        log(traceback.format_exc())

    # archiwum typow
    picks_path = os.path.join(out_dir, "picks.json")
    picks_doc = load_json(picks_path, {"picks": []})
    try:
        update_picks(picks_doc, matches, players, espn, cfg, now, diag)
    except Exception as ex:
        diag["errors"].append(f"Archiwum: {type(ex).__name__}: {ex}")
        log(traceback.format_exc())

    latest = {
        "generated": iso(now),
        "demo": False,
        "bookmakers": books,
        "stats": {k: {"name": v[0], "has_data": bool(v[1])} for k, v in STATS.items()},
        "stat_order": ESPN_STAT_ORDER,
        "settings": {k: cfg.get(k) for k in ("min_games", "min_starts_l5", "min_ev", "min_odds", "max_odds", "tax",
                                             "min_minutes")} | {"hist_k": HIST_K, "min_cov5": cfg.get("pick_min_cov5", 3),
                                                                "season_start": f"{season_year(now)}-07-01",
                                                                "history_games": cfg.get("history_games", 40)},
        "matches": [compact_match(m) for m in matches],
        "players": players,
        "diag": diag,
    }
    save_json(os.path.join(out_dir, "latest.json"), latest)
    save_json(picks_path, picks_doc, compact=False)
    save_json(os.path.join(out_dir, "debug.json"), {"generated": iso(now), "samples": debug, "diag": diag},
              compact=False)
    n_props = sum(len(m["props"]) for m in matches)
    log(f"Gotowe: {len(matches)} meczów, {n_props} linii, {len(players)} zawodników, "
        f"błędy: {len(diag['errors'])}")
    return latest, picks_doc


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true", help="wygeneruj dane przykładowe (bez API)")
    args = ap.parse_args()
    cfg = load_json(os.path.join(ROOT, "config.json"), {})
    if args.demo:
        from demo import build_demo
        build_demo(cfg, os.path.join(ROOT, "site", "data"))
        return
    run(cfg, os.environ.get("ODDS_API_KEY", "").strip())


if __name__ == "__main__":
    main()
