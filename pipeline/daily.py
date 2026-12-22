"""Daily world-mood calculation.

today = starting score (yearly Gallup survey, or estimate)  +  today's effects

Effects (each capped, all small: life evaluations move slowly):
  news       How positive or negative the news about events in the country was in the last
             24 hours, compared with its own last weeks (GDELT, 66 languages).
  disasters  Earthquakes, floods, cyclones, volcanoes, droughts and wildfires with
             orange or red alerts in the last 3 weeks (GDACS, UN + European Commission).
  outbreak   Disease outbreak reported by the WHO in the last 30 days.
  holiday    Public holiday today (Nager.Date).
  currency   Local currency lost value against the US dollar over the last 30 days
             (open.er-api.com, compared with a dated public copy) - a sign of price rises.

Each country also gets:
  u   today compared with its own normal: the sum of today's effects (0 = a normal day)
  q   how sure we are of its level: A surveyed in the last 3 years, B older survey,
      C model estimate, D no fair model exists (closed or occupied)

The effect sizes are starting values chosen to be cautious. They are written here,
in one place (WEIGHTS), and are meant to be re-fitted once a year against each new
World Happiness Report, using the daily archive this script keeps (docs/archive/).

Run:  python daily.py            (live, needs internet)
      python daily.py --offline  (no network: starting scores only, for the app's built-in copy)
"""
import datetime as dt
import csv, io, json, math, os, re, sys, unicodedata, zipfile
from concurrent.futures import ThreadPoolExecutor
import urllib.error, urllib.request, urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
DOCS = os.path.join(HERE, "..", "docs")
CACHE = os.path.join(DATA, "cache")

WEIGHTS = {
    "news_per_sd": 0.05,        # points per standard deviation of news tone
    "news_cap": 0.15,
    "disaster": {"Red": -0.30, "Orange": -0.10},
    "disaster_halflife_days": 5,
    "drought_factor": 0.3,      # slow, long droughts weigh less per day
    "disaster_cap": -0.40,
    "outbreak": -0.06,          # a WHO outbreak report about this country
    "outbreak_halflife_days": 10,
    "holiday": 0.03,
    "fx_per_10pct_drop": -0.05,
    "fx_cap": -0.15,
    "total_cap": 0.50,
    "model_sd": 0.15,           # extra uncertainty for the daily part
}
CONTINENTS = ["Africa", "Asia", "Europe", "North America", "South America", "Oceania"]
UA = {"User-Agent": "WorldMood/1.0 (daily happiness estimate; contact via GitHub repository)"}


def log(*a):
    print(*a, flush=True)


def get(url, timeout=60):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def get_bytes(url, timeout=30):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read()


def get_json(url, timeout=60):
    return json.loads(get(url, timeout))


def norm(name):
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z]", "", s)


# ---------------------------------------------------------------- country codes
def load_baseline():
    """code -> starting score and facts, from data/baseline.csv (made by build_baseline.py)."""
    num = lambda x: float(x) if x != "" else None
    out = {}
    for r in csv.DictReader(open(os.path.join(DATA, "baseline.csv"), encoding="utf-8")):
        v = dict(name=r["name"], continent=r["continent"], code2=r["code2"], pop=int(r["pop"]), baseline=float(r["baseline"]),
                 kind=r["kind"], year=int(r["year"]) if r["year"] else None, se=float(r["se"]), last_score=num(r["last_score"]),
                 in_totals=r["in_totals"] == "1", rank=int(r["rank"]) if r["rank"] else None)
        out[r["code"]] = v
    return out


def load_codes(base):
    """iso3 -> iso2, and simplified name -> iso3."""
    a2 = {c: v["code2"] for c, v in base.items()}
    names = {norm(v["name"]): c for c, v in base.items()}
    aliases = {"usa": "USA", "unitedstatesofamerica": "USA", "uk": "GBR", "russianfederation": "RUS",
               "southkorea": "KOR", "republicofkorea": "KOR", "northkorea": "PRK", "drc": "COD",
               "democraticrepublicofthecongo": "COD", "congo": "COG", "ivorycoast": "CIV", "cotedivoire": "CIV",
               "czechrepublic": "CZE", "turkiye": "TUR", "vietnam": "VNM", "laos": "LAO", "syria": "SYR",
               "iran": "IRN", "bosniaherzegovina": "BIH", "therepublicofnorthmacedonia": "MKD",
               "eswatini": "SWZ", "swaziland": "SWZ", "myanmar": "MMR", "burma": "MMR", "palestine": "PSE",
               "unitedkingdomofgreatbritainandnorthernireland": "GBR", "syrianarabrepublic": "SYR",
               "iranislamicrepublicof": "IRN", "unitedrepublicoftanzania": "TZA", "kingdomofsaudiarabia": "SAU",
               "laopeoplesdemocraticrepublic": "LAO", "republicofmoldova": "MDA", "boliviaplurinationalstateof": "BOL",
               "venezuelabolivarianrepublicof": "VEN", "statusofpalestine": "PSE", "caboverde": "CPV",
               "timorleste": "TLS", "easttimor": "TLS", "taiwan": "TWN", "hongkong": "HKG"}
    names.update(aliases)
    names.update({"centralafricanrepublic": "CAF", "equatorialguinea": "GNQ", "solomonislands": "SLB", "westernsahara": "ESH",
                  "bosniaandherzegovina": "BIH", "dominicanrepublic": "DOM", "republicofthecongo": "COG", "northmacedonia": "MKD",
                  "democraticpeoplesrepublicofkorea": "PRK", "bruneidarussalam": "BRN", "thegambia": "GMB", "czechia": "CZE",
                  "kingdomofthenetherlands": "NLD", "netherlandskingdomofthe": "NLD", "islamicrepublicofiran": "IRN", "stateofpalestine": "PSE"})
    return a2, names


# ---------------------------------------------------------------- signals
# GDELT marks places with old US government (FIPS) codes: 2 letters, then our 3-letter code.
FIPS = {x[:2]: x[2:] for x in (
    "ACATG AEARE AFAFG AGDZA AJAZE ALALB AMARM ANAND AOAGO ARARG ASAUS AUAUT BABHR BBBRB BCBWA BEBEL BFBHS BGBGD BHBLZ "
    "BKBIH BLBOL BMMMR BNBEN BOBLR BPSLB BRBRA BTBTN BUBGR BXBRN BYBDI CACAN CBKHM CDTCD CELKA CFCOG CGCOD CHCHN CICHL "
    "CMCMR CNCOM COCOL CSCRI CTCAF CUCUB CVCPV CYCYP DADNK DJDJI DODMA DRDOM ECECU EGEGY EIIRL EKGNQ ENEST ERERI ESSLV "
    "ETETH EZCZE FIFIN FJFJI FMFSM FRFRA GAGMB GBGAB GGGEO GHGHA GJGRD GLGRL GMDEU GRGRC GTGTM GVGIN GYGUY GZPSE HAHTI "
    "HKHKG HOHND HRHRV HUHUN ICISL IDIDN ININD IRIRN ISISR ITITA IVCIV IZIRQ JAJPN JMJAM JOJOR KEKEN KGKGZ KNPRK KRKIR "
    "KSKOR KUKWT KVXKX KZKAZ LALAO LELBN LGLVA LHLTU LILBR LOSVK LSLIE LTLSO LULUX LYLBY MAMDG MCMAC MDMDA MGMNG MIMWI "
    "MJMNE MKMKD MLMLI MNMCO MOMAR MPMUS MRMRT MTMLT MUOMN MVMDV MXMEX MYMYS MZMOZ NCNCL NGNER NHVUT NINGA NLNLD NONOR "
    "NPNPL NRNRU NSSUR NUNIC NZNZL ODSSD PAPRY PEPER PKPAK PLPOL PMPAN POPRT PPPNG PSPLW PUGNB QAQAT RBSRB RISRB RMMHL "
    "ROROU RPPHL RQPRI RSRUS RWRWA SASAU SCKNA SESYC SFZAF SGSEN SISVN SLSLE SMSMR SNSGP SOSOM SPESP STLCA SUSDN SWSWE "
    "SYSYR SZCHE TDTTO THTHA TITJK TNTON TOTGO TPSTP TSTUN TTTLS TUTUR TVTUV TWTWN TXTKM TZTZA UGUGA UKGBR UPUKR USUSA "
    "UVBFA UYURY UZUZB VCVCT VEVEN VMVNM WANAM WEPSE WIESH WSWSM WZSWZ YISRB YMYEM ZAZMB ZIZWE ").split()}
NEWS_URL = "http://data.gdeltproject.org/gdeltv2/"


def read_news(stamp):
    """One 15-minute GDELT file -> {country: {article address: tone}}. Missing files are normal: skipped."""
    out = {}
    for kind in ("export", "translation.export"):       # English, and 65 other languages
        try:
            z = zipfile.ZipFile(io.BytesIO(get_bytes(f"{NEWS_URL}{stamp}.{kind}.CSV.zip")))
            lines = z.read(z.namelist()[0]).decode("utf-8", "replace").splitlines()
        except Exception:
            continue
        for line in lines:
            f = line.split("\t")
            c = FIPS.get(f[53]) if len(f) > 60 else None     # 53 = where it happened, 34 = tone, 60 = article
            if c:
                try:
                    out.setdefault(c, {})[f[60]] = float(f[34])
                except ValueError:
                    pass
    return out


def news_tone(stamps):
    """Average tone per country over many files, each article counted once -> {country: [articles, tone]}."""
    all_, files = {}, 0
    with ThreadPoolExecutor(16) as pool:
        for part in pool.map(read_news, stamps):
            files += bool(part)
            for c, arts in part.items():
                all_.setdefault(c, {}).update(arts)
    return {c: [len(a), round(sum(a.values()) / len(a), 3)] for c, a in all_.items()}, files


def news_effects(countries, now):
    """News about each country in the last 24 hours, compared with its own last weeks.

    Uses GDELT's raw files (no limit on requests). Daily averages are kept in docs/archive/tone.json,
    so only the first run has to read a month of history.
    """
    path = os.path.join(DOCS, "archive", "tone.json")
    past = json.load(open(path)) if os.path.exists(path) else {}
    now = now.replace(minute=0, second=0, microsecond=0) - dt.timedelta(hours=1)
    for back in range(30, 0, -1):                           # fill in any missing finished day
        day = (now - dt.timedelta(days=back)).date().isoformat()
        if day not in past:
            tone, files = news_tone([f"{day.replace('-', '')}{h:02d}0000" for h in range(0, 24, 2)])
            if files >= 4:
                past[day] = tone
    past = {d: past[d] for d in sorted(past)[-90:]}
    os.makedirs(os.path.dirname(path), exist_ok=True)
    json.dump(past, open(path, "w"), separators=(",", ":"))

    today, files = news_tone([(now - dt.timedelta(minutes=30 * i)).strftime("%Y%m%d%H%M%S") for i in range(48)])
    log(f"news: {files} files today, {len(past)} days of history")
    if files < 12 or len(past) < 14:
        return {}, "failed"
    out = {}
    for c in countries:
        n, tone = today.get(c, (0, 0))
        old = [d[c][1] for d in past.values() if c in d and d[c][0] >= 3]
        if n < 5 or len(old) < 10:                          # too little news to say anything
            continue
        m = sum(old) / len(old)
        sd = max(0.3, math.sqrt(sum((x - m) ** 2 for x in old) / (len(old) - 1)))
        z = (tone - m) / sd * n / (n + 8)                   # few articles: trust it less
        eff = max(-WEIGHTS["news_cap"], min(WEIGHTS["news_cap"], WEIGHTS["news_per_sd"] * z))
        out[c] = [{"t": "news", "v": round(eff, 3), "z": round(z, 2), "n": n}]
    return out, "ok" if len(out) >= 0.75 * len(countries) else "partial"


def outbreak_effects(today, names):
    """WHO Disease Outbreak News of the last 30 days that name particular countries."""
    q = urllib.parse.urlencode({"$select": "Title,PublicationDateAndTime,DonId", "$orderby": "PublicationDateAndTime desc", "$top": "40"},
                               quote_via=urllib.parse.quote)
    j = get_json("https://www.who.int/api/news/diseaseoutbreaknews?" + q)
    out = {}
    for it in j.get("value", []):
        day = dt.date.fromisoformat(it["PublicationDateAndTime"][:10])
        age = (today - day).days
        if age < 0 or age > 30:
            continue
        disease, isos = split_outbreak(it["Title"], names)
        for iso in isos:
            if any(e["x"] == disease for e in out.get(iso, [])):
                continue                  # newest report of the same outbreak is enough
            v = WEIGHTS["outbreak"] * 0.5 ** (age / WEIGHTS["outbreak_halflife_days"])
            out.setdefault(iso, []).append({"t": "outbreak", "v": round(v, 3), "x": disease, "from": day.isoformat()})
    return out


def split_outbreak(title, names):
    """'Nipah virus infection-India' -> ('Nipah virus infection', ['IND'])."""
    text = re.sub(r"[\u2010-\u2015]", "-", title).strip()
    # Try every dash or comma as the border between disease and place; keep the first that names a country.
    for m in re.finditer(r"\s*[-,]\s*", text):
        head, tail = text[:m.start()], text[m.end():]
        isos = []
        for part in re.split(r",|&|\band\b", tail):
            iso = names.get(norm(re.sub(r"^\s*the\s+", "", part.strip(), flags=re.I)))
            if iso and iso not in isos:
                isos.append(iso)
        if isos:
            return head.strip(), isos
    return text, []


def disaster_effects(today, names):
    frm = (today - dt.timedelta(days=21)).isoformat()
    # One query per alert level: GDACS only reads the first level of "Orange;Red",
    # so the combined form silently misses every Red alert.
    feats, seen = [], set()
    for level in WEIGHTS["disaster"]:
        txt = get("https://www.gdacs.org/gdacsapi/api/events/geteventlist/SEARCH?"
                  f"alertlevel={level}&fromDate={frm}&toDate={today.isoformat()}")
        for f in (json.loads(txt).get("features") or []) if txt.strip() else []:   # nothing found = empty answer
            key = (f["properties"].get("eventtype"), f["properties"].get("eventid"))
            if key not in seen:
                seen.add(key)
                feats.append(f)
    out = {}
    hl = WEIGHTS["disaster_halflife_days"]
    for f in feats:
        p = f["properties"]
        lvl = p.get("alertlevel")
        if lvl not in WEIGHTS["disaster"]:
            continue
        isos = {a.get("iso3") for a in (p.get("affectedcountries") or []) if a.get("iso3")}
        if not isos:
            for nm in (p.get("country") or "").split(","):
                iso = names.get(norm(nm))
                if iso:
                    isos.add(iso)
        if not isos and p.get("iso3"):
            isos.add(p["iso3"])
        kind = p.get("eventtype", "")
        start = dt.date.fromisoformat(p["fromdate"][:10])
        end = dt.date.fromisoformat(p["todate"][:10])
        if kind == "DR":   # drought: ongoing, small daily weight
            age = 0 if end >= today - dt.timedelta(days=7) else (today - end).days
            w = WEIGHTS["disaster"][lvl] * WEIGHTS["drought_factor"] * 0.5 ** (age / 30)
        else:
            age = max(0, (today - start).days)
            w = WEIGHTS["disaster"][lvl] * 0.5 ** (age / hl)
        sev = (p.get("severitydata") or {}).get("severitytext", "")
        for iso in isos:
            out.setdefault(iso, []).append({"t": kind, "v": round(w, 3), "lvl": lvl, "x": sev[:60],
                                            "from": start.isoformat()})
    for iso, effs in out.items():   # cap the disaster total per country
        tot = sum(e["v"] for e in effs)
        if tot < WEIGHTS["disaster_cap"]:
            k = WEIGHTS["disaster_cap"] / tot
            for e in effs:
                e["v"] = round(e["v"] * k, 3)
    return out


def local_holiday(iso2, today):
    """National holiday from the `holidays` package (works without internet, covers most countries)."""
    try:
        import holidays
        return holidays.country_holidays(iso2, years=today.year, language="en_US").get(today)
    except Exception:
        return None               # country not covered


def holiday_effects(today, a2):
    """Nager.Date first; the `holidays` package fills in countries it lacks, such as Uzbekistan."""
    os.makedirs(CACHE, exist_ok=True)
    out, ok, misses = {}, 0, 0
    for iso3, iso2 in a2.items():
        path = os.path.join(CACHE, f"hol_{today.year}_{iso2}.json")
        hol = None
        try:
            if os.path.exists(path):
                hol = json.load(open(path))
            elif misses < 5:              # stop asking a service that is down
                txt = get(f"https://date.nager.at/api/v3/PublicHolidays/{today.year}/{iso2}", timeout=20)
                hol = json.loads(txt) if txt.strip() else []
                json.dump(hol, open(path, "w"))
                misses = 0
            ok += hol is not None
        except urllib.error.HTTPError:    # country unknown to the service
            pass
        except Exception:
            misses += 1
        name = next((h.get("name") or h.get("localName") for h in hol or [] if h.get("date") == today.isoformat() and h.get("global", True)), None)
        if not hol:
            name = local_holiday(iso2, today)
        if name:
            out[iso3] = [{"t": "holiday", "v": WEIGHTS["holiday"], "x": name}]
    return out, "ok" if ok else "partial"


def currency_effects(today, a2):
    from babel.numbers import get_territory_currencies
    j = get_json("https://open.er-api.com/v6/latest/USD")
    rates = j["rates"]
    fx_path = os.path.join(DOCS, "archive", "fx.json")
    hist = json.load(open(fx_path)) if os.path.exists(fx_path) else {}
    hist[today.isoformat()] = rates
    keep = sorted(hist)[-60:]
    hist = {k: hist[k] for k in keep}
    os.makedirs(os.path.dirname(fx_path), exist_ok=True)
    json.dump(hist, open(fx_path, "w"))
    old_day = (today - dt.timedelta(days=30)).isoformat()
    olds = [k for k in hist if k <= old_day]
    if olds:
        old = hist[max(olds)]
    else:                                 # first month: use a dated public copy of the rates
        j = get_json(f"https://cdn.jsdelivr.net/npm/@fawazahmed0/currency-api@{old_day}/v1/currencies/usd.min.json")
        old = {k.upper(): v for k, v in j["usd"].items()}
    out = {}
    for iso3, iso2 in a2.items():
        try:
            cur = get_territory_currencies(iso2, start_date=today)[0]
        except Exception:
            continue
        if cur == "USD" or cur not in rates or cur not in old:
            continue
        drop = (rates[cur] / old[cur] - 1) * 100      # more units per dollar = currency lost value
        if drop > 3:
            eff = max(WEIGHTS["fx_cap"], WEIGHTS["fx_per_10pct_drop"] * drop / 10)
            out[iso3] = [{"t": "fx", "v": round(eff, 3), "x": round(drop, 1), "cur": cur}]
    return out, "ok"


# ---------------------------------------------------------------- combine
def combine(base, effects, today, prev):
    countries, rows = [], []
    sd_model = WEIGHTS["model_sd"]
    for c, b in base.items():
        effs = []
        for src in effects:
            effs += src.get(c, [])
        adj = sum(e["v"] for e in effs)
        adj = max(-WEIGHTS["total_cap"], min(WEIGHTS["total_cap"], adj))
        s = min(10, max(0, b["baseline"] + adj))
        half = 1.645 * math.sqrt(b["se"] ** 2 + sd_model ** 2)
        p = prev.get(c)
        row = {"c": c, "n": b["name"], "k": b["continent"], "p": b["pop"], "b": b["baseline"], "bk": b["kind"],
               "by": b.get("year"), "s": round(s, 2), "lo": round(max(0, s - half), 2),
               "hi": round(min(10, s + half), 2), "d": None if p is None else round(s - p, 2),
               "u": round(adj, 3), "q": {"survey": "A", "last_survey": "B"}.get(b["kind"], "C" if b.get("in_totals") else "D"),
               "t": b.get("in_totals", True), "e": sorted(effs, key=lambda e: e["v"])}
        if b.get("rank"):
            row["r"] = b["rank"]
        if b.get("last_score") is not None:
            row["ls"] = b["last_score"]
        countries.append(row)

    def agg(rs):
        rs = [r for r in rs if r["t"] and r["p"]]
        w = sum(r["p"] for r in rs)
        s = sum(r["s"] * r["p"] for r in rs) / w
        # spread of the total: country errors partly cancel, so use a weighted root-sum
        var = sum((r["p"] / w) ** 2 * ((r["hi"] - r["lo"]) / 3.29) ** 2 for r in rs)
        half = 1.645 * math.sqrt(var + sd_model ** 2 / 4)
        return {"s": round(s, 3), "lo": round(s - half, 2), "hi": round(s + half, 2), "n": len(rs), "pop": w,
                "u": round(sum(r["u"] * r["p"] for r in rs) / w, 3)}

    world = agg(countries)
    conts = [dict(k=k, **agg([r for r in countries if r["k"] == k])) for k in CONTINENTS]
    for x in [world] + conts:
        key = "WORLD" if x is world else "@" + x["k"]
        x["d"] = None if prev.get(key) is None else round(x["s"] - prev[key], 3)
    return world, conts, countries


def main(offline=False):
    today = dt.datetime.now(dt.timezone.utc).date()
    base = load_baseline()
    a2, names = load_codes(base)
    os.makedirs(os.path.join(DOCS, "archive"), exist_ok=True)
    hist_path = os.path.join(DOCS, "history.json")
    history = json.load(open(hist_path)) if os.path.exists(hist_path) else {"dates": [], "world": [], "cont": {}, "c": {}}
    prev = {}
    if history["dates"]:
        i = -1 if history["dates"][-1] != today.isoformat() else -2
        if len(history["dates"]) >= -i:
            prev["WORLD"] = history["world"][i]
            for k, v in history["cont"].items():
                prev["@" + k] = v[i]
            for k, v in history["c"].items():
                if v[i] is not None:
                    prev[k] = v[i]

    effects, status = [], {}
    steps = [] if offline else [
        ("disasters", lambda: (disaster_effects(today, names), "ok")),
        ("outbreaks", lambda: (outbreak_effects(today, names), "ok")),
        ("holidays", lambda: holiday_effects(today, a2)),
        ("currency", lambda: currency_effects(today, a2)),
        ("news", lambda: news_effects(base, dt.datetime.now(dt.timezone.utc))),
    ]
    for name, fn in steps:
        try:
            eff, st = fn()
            if isinstance(eff, tuple):      # disasters returns (dict, "ok") wrapped once more
                eff, st = eff
            effects.append(eff)
            status[name] = st
            log(name, st, len(eff), "countries affected")
        except Exception as e:
            status[name] = "failed"
            log(name, "FAILED", type(e).__name__, str(e)[:200])
    if offline:
        status = {k: "off" for k in ("news", "disasters", "outbreaks", "holidays", "currency")}

    world, conts, countries = combine(base, effects, today, prev)
    for r in countries:
        if r["c"] in a2:
            r["a2"] = a2[r["c"]]
    latest = {"v": 1, "date": today.isoformat(), "generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
              "sources": status, "world": world, "continents": conts, "countries": countries}
    out_path = os.path.join(DOCS, "latest.json") if not offline else os.path.join(DATA, "offline_latest.json")
    json.dump(latest, open(out_path, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))

    if not offline:
        json.dump(latest, open(os.path.join(DOCS, "archive", today.isoformat() + ".json"), "w", encoding="utf-8"),
                  ensure_ascii=False, separators=(",", ":"))
        d = today.isoformat()
        if history["dates"] and history["dates"][-1] == d:   # re-run on the same day replaces it
            history["dates"].pop(); history["world"].pop()
            for v in history["cont"].values(): v.pop()
            for v in history["c"].values(): v.pop()
        n = len(history["dates"])
        history["dates"].append(d)
        history["world"].append(world["s"])
        for x in conts:
            history["cont"].setdefault(x["k"], [None] * n).append(x["s"])
        for r in countries:
            history["c"].setdefault(r["c"], [None] * n).append(r["s"])
        for v in list(history["cont"].values()) + list(history["c"].values()):
            while len(v) < n + 1:
                v.insert(0, None)
        keep = 90
        history["dates"] = history["dates"][-keep:]
        history["world"] = history["world"][-keep:]
        history["cont"] = {k: v[-keep:] for k, v in history["cont"].items()}
        history["c"] = {k: v[-keep:] for k, v in history["c"].items()}
        json.dump(history, open(hist_path, "w"), separators=(",", ":"))
    log("world", world, "\nsources", status)


if __name__ == "__main__":
    main(offline="--offline" in sys.argv)
