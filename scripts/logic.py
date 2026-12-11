"""Logika Pitch Lab: dopasowanie nazw, parsowanie propsow, pokrycia, value, archiwum."""
import re
import unicodedata
from datetime import datetime, timezone
from difflib import SequenceMatcher

# --------------------------------------------------------------------------- rynki

# statystyka -> (nazwa po polsku, klucz statystyki ESPN albo None gdy brak zrodla)
STATS = {
    "shots": ("Strzały", "totalShots"),
    "sot": ("Celne strzały", "shotsOnTarget"),
    "fouls": ("Faule", "foulsCommitted"),
    "fouled": ("Faulowany", "foulsSuffered"),
    "offsides": ("Spalone", "offsides"),
    "saves": ("Obrony bramkarza", "saves"),
    "tackles": ("Odbiory", None),
    "passes": ("Podania", None),
}

MARKET_MAP = [
    (re.compile(r"^player shots on target( incl\.? substitutes?)?$", re.I), "sot"),
    (re.compile(r"^player shots( incl\.? substitutes?)?$", re.I), "shots"),
    (re.compile(r"^player fouls( committed)?$", re.I), "fouls"),
    (re.compile(r"^player to be fouled$", re.I), "fouled"),
    (re.compile(r"^player tackles$", re.I), "tackles"),
    (re.compile(r"^player passes$", re.I), "passes"),
    (re.compile(r"^player offsides$", re.I), "offsides"),
    (re.compile(r"^goalkeeper saves$", re.I), "saves"),
]


def market_stat(name):
    """'Player Shots incl. Substitute' -> ('shots', 'sub'); nieobslugiwany -> (None, None)."""
    n = (name or "").strip()
    for rx, stat in MARKET_MAP:
        if rx.match(n):
            return stat, ("sub" if "substitut" in n.lower() else "")
    return None, None


def fnum(x):
    try:
        v = float(str(x).replace(",", ".").strip())
        return v if v > 1.0 else None
    except Exception:
        return None


SIDE_RX = re.compile(r"\s*[-:]?\s*\b(over|under|o|u|powyżej|poniżej|ponizej|powyzej)\s*(\d+(?:[.,]\d+)?)\s*$", re.I)
PLUS_RX = re.compile(r"\s*[-:]?\s*(\d+)\s*\+\s*$")
PAREN_RX = re.compile(r"\s*\([^)]*\)\s*")


def parse_prop_entry(e):
    """Wpis z rynku 'labelled' -> dict(player, line, over, under) albo None.

    Obsluguje kilka mozliwych ksztaltow, bo dokumentacja nie pokazuje przykladu
    dla propsow pilkarskich:
      {"label": "Jan Kowalski", "hdp": 1.5, "over": "1.90", "under": "1.85"}
      {"label": "Jan Kowalski Over 1.5", "odds": "1.90"}
      {"label": "Jan Kowalski 2+", "odds": "1.90"}
      {"label": "Jan Kowalski", "hdp": 0.5, "yes": "1.40"}
    """
    if not isinstance(e, dict):
        return None
    label = str(e.get("label") or e.get("name") or e.get("player") or "").strip()
    hdp = e.get("hdp", e.get("line"))
    over, under = fnum(e.get("over")), fnum(e.get("under"))
    if over is None and under is None:
        if e.get("yes") is not None or e.get("no") is not None:
            over, under = fnum(e.get("yes")), fnum(e.get("no"))
        elif e.get("odds") is not None or e.get("price") is not None:
            price = fnum(e.get("odds", e.get("price")))
            lab = PAREN_RX.sub(" ", label).strip()
            m = SIDE_RX.search(lab)
            m2 = PLUS_RX.search(lab)
            if m:
                side = m.group(1).lower()
                if hdp is None:
                    hdp = float(m.group(2).replace(",", "."))
                if side in ("under", "u", "poniżej", "ponizej"):
                    under = price
                else:
                    over = price
            elif m2:
                if hdp is None:
                    hdp = int(m2.group(1)) - 0.5
                over = price
            else:
                over = price
    label = PAREN_RX.sub(" ", label)
    label = SIDE_RX.sub("", label)
    label = PLUS_RX.sub("", label).strip(" -:,")
    try:
        line = float(str(hdp).replace(",", "."))
    except Exception:
        return None
    if not label or (over is None and under is None):
        return None
    return {"player": label, "line": line, "over": over, "under": under}


# --------------------------------------------------------------------------- nazwy

SPECIAL = str.maketrans({"ø": "o", "Ø": "o", "ł": "l", "Ł": "l", "ß": "ss", "æ": "ae", "Æ": "ae",
                         "đ": "d", "Đ": "d", "ı": "i", "œ": "oe", "þ": "th", "ð": "d"})


def norm(s):
    s = (s or "").translate(SPECIAL)
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.lower().replace("&", " and ")
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


TEAM_STOP = {"fc", "afc", "cf", "sc", "ac", "as", "ss", "ssc", "us", "fk", "sk", "club", "de", "cd",
             "ud", "rcd", "sv", "vfb", "vfl", "tsg", "fsv", "1", "rc", "ogc", "the", "calcio", "cfc",
             "hotspur", "and", "albion", "kv", "ks", "olympique", "stade", "sport", "sporting"}
TEAM_ALIAS = {
    "man utd": "manchester united", "man united": "manchester united", "man city": "manchester city",
    "spurs": "tottenham", "wolves": "wolverhampton wanderers", "nottm forest": "nottingham forest",
    "notts forest": "nottingham forest", "inter": "internazionale", "inter milan": "internazionale",
    "psg": "paris saint germain", "paris sg": "paris saint germain", "atletico": "atletico madrid",
    "athletic bilbao": "athletic club", "bayern munchen": "bayern munich", "gladbach": "monchengladbach",
    "koln": "cologne", "1 fc koln": "cologne", "fc koln": "cologne", "leverkusen": "bayer leverkusen",
    "betis": "real betis", "sociedad": "real sociedad", "celta vigo": "celta", "alaves": "deportivo alaves",
    "napoli": "napoli", "roma": "as roma", "milan": "ac milan", "hellas verona": "verona",
}


def team_tokens(name):
    n = norm(name)
    n = TEAM_ALIAS.get(n, n)
    toks = [t for t in n.split() if t not in TEAM_STOP]
    return toks or n.split()


def team_sim(a, b):
    ta, tb = team_tokens(a), team_tokens(b)
    if not ta or not tb:
        return 0.0
    sa, sb = set(ta), set(tb)
    if sa == sb:
        return 1.0
    if sa <= sb or sb <= sa:
        return 0.9
    # "Lyonnais" ~ "Lyon": wszystkie slowa krotszej nazwy sa poczatkami slow dluzszej
    short, long_ = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    if all(any(len(x) >= 4 and (y.startswith(x) or x.startswith(y)) for y in long_) for x in short):
        return 0.85
    return SequenceMatcher(None, " ".join(ta), " ".join(tb)).ratio() * 0.9


def team_sim_any(name, variants):
    return max((team_sim(name, v) for v in variants if v), default=0.0)


def parse_dt(s):
    if not s:
        return None
    s = str(s).replace("Z", "+00:00")
    try:
        d = datetime.fromisoformat(s)
    except Exception:
        try:
            d = datetime.strptime(s[:16], "%Y-%m-%dT%H:%M")
        except Exception:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d


def match_events(odds_events, espn_events, max_hours=36):
    """Paruje mecze z odds-api.io z meczami ESPN (data + podobienstwo nazw druzyn).

    espn_events: [{id, date, home:{id, names:[...]}, away:{...}}]
    Zwraca {odds_event_id: espn_event}.
    """
    pairs = []
    for oe in odds_events:
        od = parse_dt(oe.get("date"))
        for ee in espn_events:
            ed = parse_dt(ee.get("date"))
            if od and ed and abs((od - ed).total_seconds()) > max_hours * 3600:
                continue
            sh = team_sim_any(oe.get("home", ""), ee["home"]["names"])
            sa = team_sim_any(oe.get("away", ""), ee["away"]["names"])
            score = sh + sa
            if min(sh, sa) >= 0.45 and score >= 1.2:
                pairs.append((score, str(oe.get("id")), ee))
    pairs.sort(key=lambda x: -x[0])
    used_o, used_e, out = set(), set(), {}
    for score, oid, ee in pairs:
        if oid in used_o or ee["id"] in used_e:
            continue
        used_o.add(oid)
        used_e.add(ee["id"])
        out[oid] = ee
    return out


def person_tokens(name):
    n = norm(name)
    return [t for t in n.split() if t not in {"jr", "junior", "da", "de", "dos", "van", "der", "von", "di", "el", "al"}] or n.split()


def person_key(label):
    """Klucz do laczenia tego samego zawodnika u roznych bukmacherow: nazwisko + inicjal."""
    lab = label.strip()
    if "," in lab:
        a, b = [x.strip() for x in lab.split(",", 1)]
        lab = f"{b} {a}"
    t = norm(lab.replace(".", ". ")).split()
    if not t:
        return norm(label)
    return f"{t[-1]}|{t[0][0]}" if len(t) > 1 else t[0]


def match_player(label, candidates):
    """label z bukmachera -> id zawodnika ESPN albo None.

    candidates: [{id, name, short}]
    """
    lab = label.strip()
    # "Kowalski, Jan" -> "Jan Kowalski"
    if "," in lab:
        a, b = [x.strip() for x in lab.split(",", 1)]
        lab = f"{b} {a}"
    ln = norm(lab)
    lt = person_tokens(lab)
    if not lt:
        return None
    by_full = [c for c in candidates if norm(c["name"]) == ln or norm(c.get("short", "")) == ln]
    if len(by_full) == 1:
        return by_full[0]["id"]
    sl = set(lt)
    by_set = [c for c in candidates if set(person_tokens(c["name"])) == sl]
    if len(by_set) == 1:
        return by_set[0]["id"]
    # nazwisko + inicjal: "R. Lewandowski", "Lewandowski R."
    initials = [t for t in norm(label.replace(".", " ")).split() if len(t) == 1]
    longs = [t for t in lt if len(t) > 1]
    if longs:
        cands = []
        for c in candidates:
            ct = person_tokens(c["name"])
            if not ct:
                continue
            if all(t in ct for t in longs):
                if initials and not any(x[0] == initials[0] for x in ct if x not in longs):
                    continue
                cands.append(c)
        if len(cands) == 1:
            return cands[0]["id"]
    # podobienstwo napisow
    best, second, best_c = 0.0, 0.0, None
    for c in candidates:
        r = max(SequenceMatcher(None, ln, norm(c["name"])).ratio(),
                SequenceMatcher(None, " ".join(sorted(lt)), " ".join(sorted(person_tokens(c["name"])))).ratio())
        if r > best:
            best, second, best_c = r, best, c
        elif r > second:
            second = r
    if best_c and best >= 0.86 and best - second >= 0.06:
        return best_c["id"]
    return None


# --------------------------------------------------------------------------- pokrycia i value

def hit(v, line, side):
    return v > line if side == "o" else v < line


def coverage(values, line, side, n):
    vals = values[:n]
    return [sum(1 for v in vals if hit(v, line, side)), len(vals)]


HIST_K = 12  # im wiekszy, tym mocniej ufamy rynkowi zamiast historii


def market_p(offers, side):
    """Prawdopodobienstwo wg rynku bez marzy (srednia z bukmacherow z obiema stronami)."""
    fair = []
    for o in offers.values():
        if o.get("o") and o.get("u"):
            io, iu = 1 / o["o"], 1 / o["u"]
            fair.append((io if side == "o" else iu) / (io + iu))
    if fair:
        return sum(fair) / len(fair)
    one = [1 / o[side] for o in offers.values() if o.get(side)]
    return min(0.97, sum(one) / len(one) / 1.07) if one else None


def estimate_p(values, line, side, p_mkt=None):
    """Szacunek prawdopodobienstwa: historia zawodnika (wygladzony odsetek trafien z ostatnich
    5 i 10 wystepow, a gdy jest dluzsza historia - takze ze wszystkich zapisanych meczow)
    zmieszana z cena rynkowa bez marzy. Przy 10 meczach historia ma ok. 45% wagi.
    To NIE jest model - tylko uczciwy punkt odniesienia do sortowania."""
    if len(values) < 3:
        return None

    def smooth(h, n):
        # wygladzenie w strone ceny rynkowej (a nie 50%), zeby 0/10 przy linii 4.5 nie dawalo 8%
        return (h + 2 * p_mkt) / (n + 2) if p_mkt is not None else (h + 1) / (n + 2)

    h5, n5 = coverage(values, line, side, 5)
    h10, n10 = coverage(values, line, side, 10)
    p5, p10 = smooth(h5, n5), smooth(h10, n10)
    if len(values) > n10:
        ha, na = coverage(values, line, side, len(values))
        p_hist = 0.3 * p5 + 0.4 * p10 + 0.3 * smooth(ha, na)
    else:
        p_hist = 0.4 * p5 + 0.6 * p10
    if p_mkt is None:
        return round(p_hist, 4)
    w = n10 / (n10 + HIST_K)
    return round(w * p_hist + (1 - w) * p_mkt, 4)


def build_prop_stats(prop, values):
    """Dodaje do propa (offers w formie {book: {o,u,v}}) pokrycia, p i EV dla obu stron."""
    line = prop["line"]
    prop["cov"], prop["p"], prop["ev"], prop["pm"] = {}, {}, {}, {}
    for side in ("o", "u"):
        prop["cov"][side] = {"l5": coverage(values, line, side, 5), "l10": coverage(values, line, side, 10)}
        pm = market_p(prop["offers"], side)
        p = estimate_p(values, line, side, pm)
        best = prop["best"].get(side)
        prop["pm"][side] = round(pm, 4) if pm is not None else None
        prop["p"][side] = p
        prop["ev"][side] = round(p * best[1] - 1, 4) if (p is not None and best) else None
    return prop


def best_and_avg(offers):
    best, avg = {}, {}
    for side in ("o", "u"):
        prices = [(b, o[side]) for b, o in offers.items() if o.get(side)]
        if prices:
            b = max(prices, key=lambda x: x[1])
            best[side] = [b[0], b[1]]
            avg[side] = round(sum(p for _, p in prices) / len(prices), 3)
    return best, avg


# --------------------------------------------------------------------------- archiwum typow

def settle_value(v, line, side):
    if v is None:
        return "void"
    if v == line:
        return "void"
    return "won" if hit(v, line, side) else "lost"


def pick_profit(p, tax):
    if p["status"] == "won":
        return round(p["odds"] * (1 - tax) - 1, 4)
    if p["status"] == "lost":
        return -1.0
    return 0.0


def picks_summary(picks, tax):
    settled = [p for p in picks if p["status"] in ("won", "lost")]
    won = sum(1 for p in settled if p["status"] == "won")
    profit = sum(pick_profit(p, tax) for p in settled)
    by_stat = {}
    for p in settled:
        s = by_stat.setdefault(p["stat"], {"n": 0, "won": 0, "profit": 0.0})
        s["n"] += 1
        s["won"] += p["status"] == "won"
        s["profit"] += pick_profit(p, tax)
    for s in by_stat.values():
        s["profit"] = round(s["profit"], 2)
    return {
        "total": len(picks),
        "open": sum(1 for p in picks if p["status"] == "open"),
        "settled": len(settled),
        "won": won,
        "void": sum(1 for p in picks if p["status"] == "void"),
        "hit": round(won / len(settled), 4) if settled else None,
        "profit": round(profit, 2),
        "roi": round(profit / len(settled), 4) if settled else None,
        "avg_odds": round(sum(p["odds"] for p in settled) / len(settled), 3) if settled else None,
        "by_stat": by_stat,
    }
