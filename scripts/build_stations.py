#!/usr/bin/env python3
"""Build RailLens station data for the Western, Central and Harbour lines from Wikidata (CC0).

Writes:
  app/raillens/data/stations.json     ordered stations per line with lat/lon and km from the terminus
  grafana/geo/raillens-lines.geojson  track segments between adjacent stations, for the Grafana map

Run once and commit the output: the demo must not need the internet. Standard library only.
"""
import heapq
import json
import math
import re
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MSR = "Q3273422"  # Mumbai Suburban Railway
LINES = {"Western Line": ("Western", "Churchgate"), "Central Line": ("Central", "CSMT"),
         "Harbour line": ("Harbour", "CSMT")}
SHORT_NAMES = {"Chhatrapati Shivaji Terminus": "CSMT", "Chhatrapati Shivaji Maharaj Terminus": "CSMT",
               "Sanpada, Navi Mumbai": "Sanpada"}
# Wikidata puts Prabhadevi (Western) on the Central line; the Central stop there is Parel,
# joined to Prabhadevi by a footbridge, and Parel has no line on Wikidata. Rename on Central only.
LINE_RENAMES = {"Central": {"Prabhadevi": "Parel"}}

QUERY = f"""
SELECT ?s ?sLabel ?coord ?lineName ?adj WHERE {{
  ?s wdt:P16|wdt:P361 wd:{MSR} ; wdt:P625 ?coord ; wdt:P81 ?line .
  ?line rdfs:label ?lineName .
  FILTER(lang(?lineName) = "en" && STR(?lineName) IN ({", ".join(f'"{n}"' for n in LINES)}))
  OPTIONAL {{ ?s wdt:P197 ?adj }}
  SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en". }}
}}"""


def fetch() -> list:
    url = "https://query.wikidata.org/sparql?" + urllib.parse.urlencode({"query": QUERY})
    req = urllib.request.Request(url, headers={"Accept": "application/sparql-results+json",
                                               "User-Agent": "raillens-hackathon-demo/0.1"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)["results"]["bindings"]


def qid(uri: str) -> str:
    return uri.rsplit("/", 1)[-1]


def clean(label: str) -> str:
    name = re.sub(r"\s+(railway\s+)?station$", "", label, flags=re.I).strip()
    return SHORT_NAMES.get(name, name)


def km_between(a: dict, b: dict) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (a["lat"], a["lon"], b["lat"], b["lon"]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


def build(rows: list):
    nodes = {key: {} for key, _ in LINES.values()}
    adjacency = {key: {} for key, _ in LINES.values()}
    for b in rows:
        key, _ = LINES[b["lineName"]["value"]]
        s = qid(b["s"]["value"])
        lon, lat = map(float, re.findall(r"-?\d+\.?\d*", b["coord"]["value"]))
        name = clean(b["sLabel"]["value"])
        nodes[key][s] = {"name": LINE_RENAMES.get(key, {}).get(name, name), "lat": round(lat, 5), "lon": round(lon, 5), "qid": s}
        if "adj" in b:
            adjacency[key].setdefault(s, set()).add(qid(b["adj"]["value"]))

    lines, segments = {}, []
    for key, terminus in LINES.values():
        stations = nodes[key]
        edges = {s: set() for s in stations}
        for s, adj in adjacency[key].items():
            for other in adj & stations.keys():  # keep only links that stay on this line
                edges[s].add(other)
                edges[other].add(s)
        start = next(s for s, n in stations.items() if n["name"] == terminus)
        # Dijkstra by straight-line distance: km from the terminus, branches included.
        dist, heap = {start: 0.0}, [(0.0, start)]
        while heap:
            d, s = heapq.heappop(heap)
            if d > dist[s]:
                continue
            for o in edges[s]:
                nd = d + km_between(stations[s], stations[o])
                if nd < dist.get(o, math.inf):
                    dist[o] = nd
                    heapq.heappush(heap, (nd, o))
        missing = sorted(stations[s]["name"] for s in stations if s not in dist)
        if missing:
            raise SystemExit(f"{key}: stations not connected to {terminus}: {missing}")
        lines[key] = [{**stations[s], "km": round(dist[s], 2),
                       "adjacent": sorted(stations[o]["name"] for o in edges[s])}
                      for s in sorted(stations, key=dist.get)]
        done = set()
        for s in stations:
            for o in sorted(edges[s]):  # stable order, so rebuilds give the same file
                if (o, s) not in done:
                    done.add((s, o))
                    segments.append({"type": "Feature", "properties": {"line": key},
                                     "geometry": {"type": "LineString", "coordinates": [
                                         [stations[s]["lon"], stations[s]["lat"]], [stations[o]["lon"], stations[o]["lat"]]]}})
    return lines, segments


def main() -> None:
    lines, segments = build(fetch())
    meta = {"source": f"Wikidata, Mumbai Suburban Railway ({MSR}): stations by connecting line (P81) "
                      "and adjacent station (P197)", "license": "CC0 1.0 (Wikidata)",
            "generated": date.today().isoformat(),
            "note": "km is straight-line distance summed between adjacent stations, not track distance."}
    out = ROOT / "app/raillens/data/stations.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({**meta, "lines": lines}, indent=1, ensure_ascii=False) + "\n")
    geo = ROOT / "grafana/geo/raillens-lines.geojson"
    geo.parent.mkdir(parents=True, exist_ok=True)
    geo.write_text(json.dumps({"type": "FeatureCollection", "features": segments}) + "\n")
    for key, stations in lines.items():
        print(f"{key}: {len(stations)} stations, {stations[0]['name']} -> {stations[-1]['name']} "
              f"({stations[-1]['km']} km)")
    print(f"{len(segments)} track segments -> {geo.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
