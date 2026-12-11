"""Klienci zrodel danych: odds-api.io (kursy) i ESPN (statystyki zawodnikow).

Tylko biblioteka standardowa Pythona - nic nie trzeba instalowac.
Klucz API nigdy nie trafia do logow ani komunikatow bledow.
"""
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

UA = "Mozilla/5.0 (compatible; PitchLab/1.0)"


class HttpError(Exception):
    def __init__(self, msg, code=None):
        super().__init__(msg)
        self.code = code


def http_json(url, params=None, timeout=40, retries=2):
    """GET -> (json, naglowki z kluczami malymi literami)."""
    if params:
        url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    last = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read().decode("utf-8")
                headers = {k.lower(): v for k, v in r.headers.items()}
                return json.loads(body), headers
        except urllib.error.HTTPError as e:
            msg = e.read().decode("utf-8", "replace")[:300]
            last = HttpError(f"HTTP {e.code}: {msg}", e.code)
            if e.code in (400, 401, 402, 403, 404):
                break
            if e.code == 429:
                time.sleep(8)
        except Exception as e:  # siec, timeout, zly JSON
            last = HttpError(f"{type(e).__name__}: {e}")
        time.sleep(1.5 * (attempt + 1))
    raise last


def as_list(data, *keys):
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for k in keys + ("data", "items", "results"):
            if isinstance(data.get(k), list):
                return data[k]
    return []


def name_of(x):
    if isinstance(x, str):
        return x
    if isinstance(x, dict):
        return x.get("name") or x.get("bookmaker") or ""
    return ""


# --------------------------------------------------------------------------- odds-api.io

class OddsAPI:
    BASE = "https://api.odds-api.io/v3"

    def __init__(self, key, fetch=http_json):
        self.key = key
        self.fetch = fetch
        self.calls = 0
        self.remaining = None

    def get(self, path, params=None, auth=True):
        p = dict(params or {})
        if auth:
            p["apiKey"] = self.key
        data, headers = self.fetch(self.BASE + path, p)
        self.calls += 1
        rem = headers.get("x-ratelimit-remaining") if headers else None
        if rem is not None:
            self.remaining = rem
        return data

    def selected_bookmakers(self):
        data = self.get("/bookmakers/selected")
        names = [name_of(x) for x in as_list(data, "selected", "bookmakers")]
        if not names and isinstance(data, dict):
            # inne mozliwe ksztalty odpowiedzi
            for v in data.values():
                if isinstance(v, list) and all(isinstance(i, str) for i in v):
                    names = v
                    break
        return [n for n in names if n]

    def leagues(self):
        return as_list(self.get("/leagues", {"sport": "football"}), "leagues")

    def events(self, league_slug, frm, to):
        data = self.get("/events", {"sport": "football", "league": league_slug,
                                    "status": "pending", "from": frm, "to": to})
        return as_list(data, "events")

    def odds_multi(self, event_ids, bookmakers):
        data = self.get("/odds/multi", {"eventIds": ",".join(str(i) for i in event_ids),
                                        "bookmakers": ",".join(bookmakers)})
        return as_list(data, "events")


# --------------------------------------------------------------------------- ESPN

STAT_KEYS = ["totalShots", "shotsOnTarget", "foulsCommitted", "foulsSuffered", "offsides", "saves"]


def _minute(txt):
    try:
        return int(str(txt).split("'")[0].split("+")[0])
    except Exception:
        return None


def trim_summary(s, event_id):
    """Zostawia z ogromnej odpowiedzi ESPN tylko to, czego potrzebujemy."""
    comp = ((s.get("header") or {}).get("competitions") or [{}])[0]
    st = (comp.get("status") or {}).get("type") or {}
    out = {
        "id": str(event_id),
        "date": comp.get("date"),
        "completed": bool(st.get("completed")),
        "status": st.get("name"),
        "teams": [],
        "players": [],
    }
    for c in comp.get("competitors") or []:
        t = c.get("team") or {}
        out["teams"].append({
            "id": str(c.get("id") or t.get("id")),
            "name": t.get("displayName") or t.get("name"),
            "abbr": t.get("abbreviation"),
            "homeAway": c.get("homeAway"),
            "score": c.get("score"),
        })
    for r in s.get("rosters") or []:
        tid = str((r.get("team") or {}).get("id"))
        for p in r.get("roster") or []:
            a = p.get("athlete") or {}
            stats = {x.get("name"): x.get("value") for x in (p.get("stats") or []) if x.get("name")}
            subs = [_minute((pl.get("clock") or {}).get("displayValue"))
                    for pl in (p.get("plays") or []) if pl.get("substitution")]
            subs = [m for m in subs if m is not None]
            starter = bool(p.get("starter"))
            sub_in = bool(p.get("subbedIn"))
            sub_out = bool(p.get("subbedOut"))
            mins = 0
            if starter:
                mins = subs[0] if (sub_out and subs) else 90
            elif sub_in:
                start = subs[0] if subs else 70
                end = subs[1] if (sub_out and len(subs) > 1) else 90
                mins = max(1, end - start)
            out["players"].append({
                "id": str(a.get("id")),
                "name": a.get("displayName") or a.get("fullName") or "",
                "short": a.get("shortName") or "",
                "team": tid,
                "pos": (p.get("position") or {}).get("abbreviation") or "",
                "starter": starter,
                "subIn": sub_in,
                "mins": mins,
                "st": {k: stats.get(k) for k in STAT_KEYS if stats.get(k) is not None},
            })
    return out


class ESPN:
    BASE = "https://site.api.espn.com/apis/site/v2/sports/soccer"

    def __init__(self, cache_dir, fetch=http_json, pause=0.25):
        self.cache_dir = cache_dir
        self.fetch = fetch
        self.pause = pause
        self.calls = 0
        self.cached_hits = 0
        os.makedirs(cache_dir, exist_ok=True)

    def _get(self, url, params=None):
        data, _ = self.fetch(url, params)
        self.calls += 1
        if self.pause:
            time.sleep(self.pause)
        return data

    def scoreboard(self, league, yyyymmdd):
        data = self._get(f"{self.BASE}/{league}/scoreboard", {"dates": yyyymmdd})
        return data.get("events") or []

    def schedule(self, league, team_id, season=None):
        params = {"season": season} if season else None
        data = self._get(f"{self.BASE}/{league}/teams/{team_id}/schedule", params)
        return data.get("events") or []

    def summary(self, league, event_id, allow_fetch=True):
        path = os.path.join(self.cache_dir, f"{event_id}.json")
        if os.path.exists(path):
            self.cached_hits += 1
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        if not allow_fetch:
            return None
        raw = self._get(f"{self.BASE}/{league}/summary", {"event": event_id})
        t = trim_summary(raw, event_id)
        if t["completed"]:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(t, f, ensure_ascii=False, separators=(",", ":"))
        return t
