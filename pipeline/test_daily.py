"""Run the full daily calculation with fake answers from each source (no internet)."""
import json, os, shutil, tempfile, datetime as dt
import daily

TODAY = dt.date(2026, 12, 21)
GDACS = {"features": [
  {"properties": {"eventtype": "EQ", "alertlevel": "Orange", "country": "Turkey", "iso3": "TUR", "affectedcountries": [],
                  "fromdate": "2026-12-19T21:36:22", "todate": "2026-12-19T21:36:22", "severitydata": {"severitytext": "Magnitude 5.8M, Depth:10km"}}},
  {"properties": {"eventtype": "DR", "alertlevel": "Orange", "country": "Brunei, Indonesia, Cambodia, Laos, Malaysia, Papua New Guinea, Philippines, Singapore, Vietnam",
                  "iso3": "BRN", "affectedcountries": [], "fromdate": "2026-03-21T00:00:00", "todate": "2026-12-19T00:00:00", "severitydata": {"severitytext": "Medium impact"}}},
  {"properties": {"eventtype": "TC", "alertlevel": "Red", "country": "Philippines", "iso3": "PHL",
                  "affectedcountries": [{"iso3": "PHL"}], "fromdate": "2026-12-20T00:00:00", "todate": "2026-12-21T00:00:00", "severitydata": {"severitytext": "Category 4"}}}]}

def fake_get_json(url, timeout=60):
    if "who.int" in url: return {"value": [
        {"Title": "Nipah virus infection-India", "PublicationDateAndTime": "2026-12-19T00:00:00Z", "DonId": "x"},
        {"Title": "Ebola disease caused by Bundibugyo virus, Democratic Republic of the Congo, Kenya and Nigeria", "PublicationDateAndTime": "2026-12-04T00:00:00Z", "DonId": "x"},
        {"Title": "Influenza A(H5N1) - United States of America", "PublicationDateAndTime": "2026-11-24T00:00:00Z", "DonId": "x"},
        {"Title": "Yellow fever - WHO African Region", "PublicationDateAndTime": "2026-12-18T00:00:00Z", "DonId": "x"},
        {"Title": "Circulating vaccine-derived poliovirus type 1 \u2013 Syrian Arab Republic", "PublicationDateAndTime": "2026-11-23T00:00:00Z", "DonId": "x"},
        {"Title": "Pneumonia of undetermined etiology - the Russian Federation", "PublicationDateAndTime": "2026-12-10T00:00:00Z", "DonId": "x"}]}
    if "er-api" in url: return {"rates": {"USD": 1, "UZS": 12324.0, "TRY": 45.0, "EUR": 0.9, "ARS": 1500.0}}
    raise RuntimeError("unexpected " + url)

def fake_bytes(url, timeout=30):
    """GDELT files: every country has some news; Turkey's turned darker and Brazil's brighter in the last day."""
    import io, random, zipfile
    stamp = url.split("/")[-1][:14]
    if "translation" in url: raise RuntimeError("404")
    rnd = random.Random(stamp)
    last_day = stamp >= "20261220060000"
    rows = []
    for f, c in daily.FIPS.items():
        if c == "TUV": continue                     # no news at all about Tuvalu
        for k in range(3):
            tone = -2 + rnd.gauss(0, 0.5) + (-3 if c == "TUR" and last_day else 0) + (2 if c == "BRA" and last_day else 0)
            row = [""] * 61
            row[34], row[53], row[60] = f"{tone:.3f}", f, f"http://news/{stamp}/{f}/{k}"
            rows.append("\t".join(row))
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z: z.writestr("x.CSV", "\n".join(rows))
    return b.getvalue()

def fake_get(url, timeout=60):
    if "gdacs" in url:                       # like the real service: only the first level counts, empty answer if none
        lv = url.split("alertlevel=")[1].split("&")[0].split(";")[0]
        fs = [dict(f, properties=dict(f["properties"], eventid=i)) for i, f in enumerate(GDACS["features"]) if f["properties"]["alertlevel"] == lv]
        return json.dumps({"features": fs}) if fs else ""
    if "nager" in url:
        return json.dumps([{"date": "2026-12-21", "localName": "Test Day", "name": "Test Day", "global": True}]) if "/KZ" in url else ""
    raise RuntimeError(url)

tmp = tempfile.mkdtemp()
daily.DOCS = os.path.join(tmp, "docs"); daily.CACHE = os.path.join(tmp, "cache")
os.makedirs(os.path.join(daily.DOCS, "archive"))
# 30-day-old exchange rates so the currency signal can work
json.dump({"2026-11-20": {"USD": 1, "UZS": 12300.0, "TRY": 38.0, "EUR": 0.9, "ARS": 1490.0}}, open(os.path.join(daily.DOCS, "archive", "fx.json"), "w"))
daily.get_json, daily.get, daily.get_bytes = fake_get_json, fake_get, fake_bytes
class D(dt.datetime):
    @classmethod
    def now(cls, tz=None): return dt.datetime(2026, 12, 21, 6, 0, tzinfo=dt.timezone.utc)
daily.dt.datetime = D
daily.main()
L = json.load(open(os.path.join(daily.DOCS, "latest.json")))
by = {r["c"]: r for r in L["countries"]}
for c in ["TUR", "PHL", "BRA", "KAZ", "VNM", "FIN", "QAT", "PRK"]:
    r = by[c]; print(c, r["bk"], "base", r["b"], "today", r["s"], f"[{r['lo']}-{r['hi']}]", [(e["t"], e["v"]) for e in r["e"]])
assert by["TUR"]["s"] < by["TUR"]["b"] and by["BRA"]["s"] > by["BRA"]["b"]
assert any(e["t"] == "fx" for e in by["TUR"]["e"]), "Turkish lira fell 18% -> currency effect"
assert any(e["t"] == "holiday" for e in by["KAZ"]["e"])
assert "Independence" in (daily.local_holiday("UZ", dt.date(2026, 9, 1)) or ""), "Uzbekistan's holidays are covered"
assert any(e["t"] == "TC" and e["lvl"] == "Red" for e in by["PHL"]["e"]), "Red alerts must not be missed"
assert any(e["t"] == "DR" for e in by["VNM"]["e"])
assert not by["PRK"]["t"] and by["PRK"]["q"] == "D"
ob = {c: [e["x"] for e in r["e"] if e["t"] == "outbreak"] for c, r in by.items()}
print("outbreaks", {k: v for k, v in ob.items() if v})
assert set(k for k, v in ob.items() if v) == {"IND", "COD", "KEN", "NGA", "USA", "SYR", "RUS"}
assert ob["SYR"] == ["Circulating vaccine-derived poliovirus type 1"] and ob["KEN"] == ["Ebola disease caused by Bundibugyo virus"]
assert not any(e["t"] == "news" for e in by["TUV"]["e"]), "no news, no guess"
assert sum(any(e["t"] == "news" for e in r["e"]) for r in by.values()) == 201, "every country with news is read"
assert set(daily.FIPS.values()) == set(by), "every country has a GDELT code"
assert len(by) == 202 and all(r.get("a2") for r in by.values()), [c for c, r in by.items() if not r.get("a2")]
assert abs(by["TUR"]["u"] - (by["TUR"]["s"] - by["TUR"]["b"])) < 0.011
print("world", L["world"]); print("continents", [(c["k"], c["s"], c["n"]) for c in L["continents"]]); print("sources", L["sources"])
# second day: change vs yesterday is filled
class D2(D):
    @classmethod
    def now(cls, tz=None): return dt.datetime(2026, 12, 22, 6, 0, tzinfo=dt.timezone.utc)
daily.dt.datetime = D2
daily.main()
L2 = json.load(open(os.path.join(daily.DOCS, "latest.json"))); H = json.load(open(os.path.join(daily.DOCS, "history.json")))
print("day2 world change", L2["world"]["d"], "history days", H["dates"], "TUR", H["c"]["TUR"])
assert L2["world"]["d"] is not None and len(H["dates"]) == 2
print("ALL TESTS PASSED")
if os.environ.get('KEEP'):
    for f in ('latest.json', 'history.json'): shutil.copy(os.path.join(daily.DOCS, f), os.environ['KEEP'])
shutil.rmtree(tmp)
