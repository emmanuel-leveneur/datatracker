"""
Extrait les zones protégées de La Réunion depuis le WFS INPN / OFB et les enregistre
en GeoJSON dans app/static/geo/inpn/, affichés par la carte (app/static/js/map_overlays.js).

Usage (depuis la racine du projet) :
    python scripts/import_zones_protegees.py

À relancer pour actualiser les périmètres, puis committer les fichiers modifiés.
Bibliothèque standard uniquement. Traitements appliqués :
  - reprojection EPSG:3857 → WGS84 (le service ignore SRSNAME et renvoie du 3857) ;
  - simplification des contours (Douglas-Peucker, tolérance TOLERANCE_M mètres) ;
  - correction des textes encodés deux fois en UTF-8 par le service (« RÃ©union ») ;
  - liens vers les fiches INPN en https ; seuls les attributs utiles sont gardés.
"""

import argparse
import json
import math
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

WFS_URL = "http://ws.carmencarto.fr/WMS/119/reu_inpn"
OUT_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "geo" / "inpn"

# Couches WFS exportées → nom du fichier produit (sans extension)
LAYERS = {
    "Parcs_nationaux": "parcs_nationaux",
    "Reserves_naturelles_nationales": "reserves_naturelles_nationales",
    "Reserves_biologiques": "reserves_biologiques",
    "Arretes_de_protection_de_biotope": "arretes_protection_biotope",
    "Terrains_du_Conservatoire_du_Littoral": "conservatoire_littoral",
    "Biens_du_patrimoine_mondial_de_l_UNESCO": "patrimoine_mondial_unesco",
    "reu_znieff1": "znieff1",
    "reu_znieff2": "znieff2",
    "reu_znieff1_mer": "znieff1_mer",
    "reu_znieff2_mer": "znieff2_mer",
}

# Attributs conservés (les autres alourdiraient les fichiers sans servir à la carte)
KEEP_PROPERTIES = ("NOM", "URL", "ZONE")

TOLERANCE_M = 2.0      # écart maximal introduit par la simplification, en mètres
DECIMALS = 6           # ~0,1 m en latitude/longitude
TIMEOUT_S = 180

NS = {"gml": "http://www.opengis.net/gml", "ms": "http://mapserver.gis.umn.edu/mapserver"}
EARTH_R = 6378137.0


def fetch_gml(type_name: str) -> bytes:
    url = (f"{WFS_URL}?SERVICE=WFS&VERSION=1.0.0&REQUEST=GetFeature"
           f"&TYPENAME={type_name}")
    with urllib.request.urlopen(url, timeout=TIMEOUT_S) as resp:
        return resp.read()


def fix_text(value: str) -> str:
    """Répare « RÃ©union » → « Réunion » ; un texte déjà correct est laissé tel quel."""
    for codec in ("latin-1", "cp1252"):
        try:
            repaired = value.encode(codec).decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            continue
        return repaired
    return value


def to_lonlat(x: float, y: float) -> list[float]:
    lon = math.degrees(x / EARTH_R)
    lat = math.degrees(2 * math.atan(math.exp(y / EARTH_R)) - math.pi / 2)
    return [round(lon, DECIMALS), round(lat, DECIMALS)]


def _seg_dist(p, a, b) -> float:
    (px, py), (ax, ay), (bx, by) = p, a, b
    dx, dy = bx - ax, by - ay
    if dx == 0 and dy == 0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - ax - t * dx, py - ay - t * dy)


def _simplify_line(points: list, tol: float) -> list:
    """Douglas-Peucker itératif (pas de récursion : certains contours ont des milliers de points)."""
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        i, j = stack.pop()
        best, idx = 0.0, None
        for k in range(i + 1, j):
            d = _seg_dist(points[k], points[i], points[j])
            if d > best:
                best, idx = d, k
        if idx is not None and best > tol:
            keep[idx] = True
            stack.extend([(i, idx), (idx, j)])
    return [p for p, k in zip(points, keep) if k]


def simplify_ring(ring: list, tol: float) -> list | None:
    """Anneau fermé simplifié, ou None s'il disparaît (plus petit que la tolérance)."""
    if len(ring) < 4:
        return None
    # Le premier et le dernier point sont identiques : on coupe au point le plus éloigné
    far = max(range(len(ring)), key=lambda k: math.dist(ring[0], ring[k]))
    if far == 0:
        return None
    out = _simplify_line(ring[: far + 1], tol)[:-1] + _simplify_line(ring[far:], tol)
    return out if len(out) >= 4 else None


def parse_ring(ring_el) -> list:
    text = ring_el.find("gml:coordinates", NS).text.strip()
    return [tuple(float(v) for v in pair.split(",")[:2]) for pair in text.split()]


def parse_polygon(poly_el, tol: float) -> list | None:
    outer = simplify_ring(parse_ring(poly_el.find("gml:outerBoundaryIs/gml:LinearRing", NS)), tol)
    if outer is None:
        return None
    rings = [outer]
    for inner_el in poly_el.findall("gml:innerBoundaryIs/gml:LinearRing", NS):
        inner = simplify_ring(parse_ring(inner_el), tol)
        if inner is not None:
            rings.append(inner)
    return [[to_lonlat(x, y) for x, y in ring] for ring in rings]


def parse_geometry(geom_el, tol: float) -> dict | None:
    polygons = [p for p in (parse_polygon(el, tol) for el in geom_el.iter(f"{{{NS['gml']}}}Polygon")) if p]
    if not polygons:
        return None
    if len(polygons) == 1:
        return {"type": "Polygon", "coordinates": polygons[0]}
    return {"type": "MultiPolygon", "coordinates": polygons}


def parse_properties(feature_el) -> dict:
    props = {}
    for name in KEEP_PROPERTIES:
        el = feature_el.find(f"ms:{name}", NS)
        if el is None or not (el.text or "").strip():
            continue
        value = fix_text(el.text.strip())
        if name == "URL":
            if not re.match(r"^https?://inpn\.mnhn\.fr/", value):
                continue
            value = re.sub(r"^http://", "https://", value)
        props[name.lower()] = value
    return props


def convert(type_name: str, gml: bytes, tol: float) -> dict:
    root = ET.fromstring(gml)
    if root.tag.endswith("ExceptionReport") or root.tag.endswith("ServiceExceptionReport"):
        raise RuntimeError(f"{type_name} : le service a renvoyé une erreur : {gml[:300]!r}")
    features = []
    for member in root.findall("gml:featureMember", NS):
        feature_el = member[0]
        geom_el = feature_el.find("ms:msGeometry", NS)
        geometry = parse_geometry(geom_el, tol) if geom_el is not None else None
        if geometry:
            features.append({"type": "Feature", "properties": parse_properties(feature_el),
                             "geometry": geometry})
    if not features:
        raise RuntimeError(f"{type_name} : aucune zone reçue, fichier existant conservé")
    return {
        "type": "FeatureCollection",
        "source": f"INPN / OFB — WFS {WFS_URL} — couche {type_name}",
        "extracted_at": date.today().isoformat(),
        "features": features,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Extrait les zones protégées INPN en GeoJSON.")
    parser.add_argument("--tolerance", type=float, default=TOLERANCE_M,
                        help=f"Simplification des contours, en mètres (défaut {TOLERANCE_M})")
    args = parser.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    failures = 0
    for type_name, file_name in LAYERS.items():
        target = OUT_DIR / f"{file_name}.geojson"
        try:
            data = convert(type_name, fetch_gml(type_name), args.tolerance)
        except Exception as exc:  # une couche en échec ne doit pas bloquer les autres
            print(f"ÉCHEC  {type_name} : {exc}", file=sys.stderr)
            failures += 1
            continue
        target.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")),
                          encoding="utf-8")
        print(f"OK     {target.name:38} {len(data['features']):4} zones  "
              f"{target.stat().st_size / 1024:8.0f} Ko")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
