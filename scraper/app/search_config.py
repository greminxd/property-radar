"""Validate a single fixed search area and build its portal crawl plan."""
from __future__ import annotations

import copy
import re
import json
import math
from math import asin, cos, radians, sin, sqrt
from pathlib import Path
from urllib.parse import urlencode

from .utils import asciifold
from .area import clean_gmina_gromnik_evidence, effective_radius_km, locality_aliases
from .olx_state import geographic_routes

ROOT = Path(__file__).resolve().parents[2]
ALLOWED_TYPES = {"plot"}


class SearchValidationError(ValueError):
    pass


def _error(path, message):
    raise SearchValidationError(f"{path}: {message}")


def _words(value, path):
    if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
        _error(path, "podaj listę niepustych tekstów")
    return list(dict.fromkeys(item.strip()[:120] for item in value))


def _number(value, path, minimum=0):
    if value is None:
        return None
    if isinstance(value, bool):
        _error(path, "musi być liczbą")
    try:
        number = float(value)
    except (TypeError, ValueError):
        _error(path, "musi być liczbą")
    if not math.isfinite(number) or number < minimum:
        _error(path, f"musi być ≥ {minimum}")
    return number


def validate_search(raw, known_sources=None):
    if not isinstance(raw, dict):
        _error("obszar", "musi być obiektem")
    if raw.get("version") != 1:
        _error("search-config.json", "wymagany jest version: 1")
    search = copy.deepcopy(raw)
    name = str(search.get("name") or "").strip()
    if not name:
        _error("name", "podaj nazwę obszaru")
    search["name"] = name
    locations = search.get("locations") or {}
    center = locations.get("center") or {}
    lat = _number(center.get("lat"), "locations.center.lat", -90)
    lon = _number(center.get("lon"), "locations.center.lon", -180)
    radius = _number(center.get("radius_km"), "locations.center.radius_km", 0.1)
    if lat is None or lat > 90 or lon is None or lon > 180 or radius is None or radius > 200:
        _error("locations.center", "współrzędne lub promień są poza zakresem")
    localities = _words(locations.get("localities") or [], "locations.localities")
    excluded = _words(locations.get("excluded_areas") or [], "locations.excluded_areas")
    raw_overrides = locations.get("locality_radius_overrides") or {}
    if not isinstance(raw_overrides, dict):
        _error("locations.locality_radius_overrides", "musi być obiektem")
    overrides = {}
    for key, val in raw_overrides.items():
        name = str(key or "").strip()
        if not name:
            _error("locations.locality_radius_overrides", "nazwa miejscowości nie może być pusta")
        r_val = _number(val, f"locations.locality_radius_overrides.{name}", 0.1)
        if r_val is None or r_val > 200:
            _error(f"locations.locality_radius_overrides.{name}", "podaj poprawny promień (0.1–200)")
        overrides[name] = r_val
    search["locations"] = {"localities": localities, "excluded_areas": excluded, "locality_radius_overrides": overrides,
        "center": {"name": str(center.get("name") or name)[:100], "lat": lat, "lon": lon, "radius_km": radius}}
    filters = search.get("filters") or {}
    normalized = {key: _number(filters.get(key), f"filters.{key}") for key in ("min_price", "max_price", "min_area_m2", "max_area_m2", "max_price_m2")}
    if normalized["min_price"] is not None and normalized["max_price"] is not None and normalized["min_price"] > normalized["max_price"]:
        _error("filters", "minimalna cena jest większa od maksymalnej")
    if normalized["min_area_m2"] is not None and normalized["max_area_m2"] is not None and normalized["min_area_m2"] > normalized["max_area_m2"]:
        _error("filters", "minimalna powierzchnia jest większa od maksymalnej")
    types = _words(filters.get("property_types") or ["plot"], "filters.property_types")
    if any(value not in ALLOWED_TYPES for value in types):
        _error("filters.property_types", "zawiera nieobsługiwany typ nieruchomości")
    normalized.update({"property_types": types, "required_keywords": _words(filters.get("required_keywords") or [], "filters.required_keywords"), "excluded_keywords": _words(filters.get("excluded_keywords") or [], "filters.excluded_keywords")})
    search["filters"] = normalized
    sources = _words(search.get("sources") or [], "sources")
    if not sources:
        _error("sources", "wybierz przynajmniej jedno źródło")
    if known_sources and any(source not in known_sources for source in sources):
        _error("sources", "wybrano nieznane źródło")
    search["sources"] = sources
    schedule = search.get("schedule") or {}
    times = _words(schedule.get("times") or [], "schedule.times")
    if any(not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", item) for item in times):
        _error("schedule.times", "podaj godziny w formacie HH:MM")
    search["schedule"] = {"enabled": bool(schedule.get("enabled", True)), "timezone": "Europe/Warsaw", "times": times}
    scraper = search.get("scraper") or {}
    search["scraper"] = {"cache_ttl_s": _number(scraper.get("cache_ttl_s", 86400), "scraper.cache_ttl_s", 0), "timeout_s": _number(scraper.get("timeout_s", 300), "scraper.timeout_s", 1), "retries": int(_number(scraper.get("retries", 3), "scraper.retries", 0))}
    notifications = search.get("notifications") or {}
    price_change = notifications.get("price_change_alert") or {}
    search["notifications"] = {"enabled": bool(notifications.get("enabled", True)), "new_alert_max_age_days": _number(notifications.get("new_alert_max_age_days", 3), "notifications.new_alert_max_age_days", 0), "notify_price_changes": bool(notifications.get("notify_price_changes", False)), "price_change_alert": {"min_absolute_pln": _number(price_change.get("min_absolute_pln", 5000), "notifications.price_change_alert.min_absolute_pln", 0), "min_percent": _number(price_change.get("min_percent", 3), "notifications.price_change_alert.min_percent", 0), "minimum_any_pln": _number(price_change.get("minimum_any_pln", 1000), "notifications.price_change_alert.minimum_any_pln", 0)}}
    return search


def read_search_config(known_sources=None):
    raw = json.loads((ROOT / "search-config.json").read_text(encoding="utf-8"))
    return validate_search(raw, known_sources)


def record_matches_search(record, search):
    filters = search["filters"]
    if str(record.get("category") or "plot") not in filters["property_types"]:
        return False
    for field, lower, upper in (("price", "min_price", "max_price"), ("area_m2", "min_area_m2", "max_area_m2")):
        value = record.get(field)
        if value is not None and filters[lower] is not None and float(value) < filters[lower]: return False
        if value is not None and filters[upper] is not None and float(value) > filters[upper]: return False
    if record.get("price_m2") is not None and filters["max_price_m2"] is not None and float(record["price_m2"]) > filters["max_price_m2"]: return False
    text = " ".join(str(record.get(key) or "") for key in ("title", "description", "location", "plot_type")).lower()
    if any(word.lower() not in text for word in filters["required_keywords"]): return False
    if any(word.lower() in text for word in filters["excluded_keywords"]): return False
    # A description may give driving directions to an excluded town. Only listing
    # location/title (including declensions) establish its actual locality.
    location_text=asciifold(clean_gmina_gromnik_evidence(
        record.get('location'), record.get('title'), record.get('_structured_location'), search["locations"]["localities"]
    ))
    if any(re.search(r'(?<![a-z0-9])'+re.escape(alias)+r'(?![a-z0-9])',location_text)
           for area in search["locations"]["excluded_areas"] for alias in locality_aliases(area)):
        return False
    center = search["locations"]["center"]
    overrides = search["locations"].get("locality_radius_overrides") or {}
    max_radius = effective_radius_km(record, center["radius_km"], overrides)
    lat, lon = record.get("lat"), record.get("lon")
    if lat is not None and lon is not None:
        dlat=radians(float(lat)-center["lat"]);dlon=radians(float(lon)-center["lon"])
        a=sin(dlat/2)**2+cos(radians(center["lat"]))*cos(radians(float(lat)))*sin(dlon/2)**2
        if 6371.0*2*asin(sqrt(a)) > max_radius: return False
    elif not any(locality.lower() in text for locality in search["locations"]["localities"]):
        return False
    return True


def build_scan_config(legacy, search):
    """Build the same conservative portal plan for one fixed location."""
    cfg=copy.deepcopy(legacy)
    cfg["search"]=copy.deepcopy(search)
    selected=set(search["sources"])
    cfg["sources"]=[source for source in cfg.get("sources",[]) if source.get("name") in selected]
    cfg.setdefault("filters",{})["categories"]=list(search["filters"]["property_types"])
    localities=search["locations"]["localities"]
    excluded=search["locations"]["excluded_areas"]
    cfg["center"]=copy.deepcopy(search["locations"]["center"])
    configured_outside=list(cfg.get("area",{}).get("known_outside_localities") or [])
    cfg.setdefault("area",{}).update({"mode":"radius_verified","fallback_radius_km":cfg["center"]["radius_km"],
        "locality_radius_overrides":dict(search["locations"].get("locality_radius_overrides") or {}),
        "primary_localities":localities,"nearby_localities":localities,"discovery_localities":localities,
        "known_gmina_localities":list(dict.fromkeys((cfg.get("area",{}).get("known_gmina_localities") or [])+localities)),
        "known_outside_localities":list(dict.fromkeys(configured_outside+excluded)),"reject_unknown_location":True})
    cfg.setdefault("browser",{})["source_timeout_s"]=float(search["scraper"]["timeout_s"])
    retries=int(search["scraper"]["retries"])
    for source in cfg["sources"]:
        source["http_retries"]=retries
        if source.get("name")=="OLX":
            if source.get("query_from_area_registry",True):
                source["api_queries"]=localities
            if source.get("state_first"):
                source["olx_geo_routes"],source["olx_uncovered_areas"] = geographic_routes(
                    source.get("olx_geo_anchors",[]),
                    cfg["center"])
        # Every target locality contributes a portal-specific search URL.
        # Some portals use opaque, location-specific route identifiers.  Their
        # curated URLs are reliable, while guessed ASCII slugs produce 404s and
        # make an otherwise successful scan look unhealthy.
        if not source.get("generate_search_urls", True):
            continue
        generated=[]
        for locality in localities:
            slug=re.sub(r'[^a-z0-9]+','-',asciifold(locality)).strip('-')
            templates={
                'Otodom':f'https://www.otodom.pl/pl/wyniki/sprzedaz/dzialka/malopolskie/tarnowski/{slug}',
                'OLX':f'https://www.olx.pl/nieruchomosci/dzialki/sprzedaz/q-{slug}/',
                'Morizon':f'https://www.morizon.pl/dzialki/tarnowski/gmina-zakliczyn/{slug}/',
                'Gratka':f'https://gratka.pl/nieruchomosci/dzialki-grunty/gmina-{slug}',
                'Nieruchomosci-online':f'https://{slug}.nieruchomosci-online.pl/dzialki,sprzedaz/',
                'Adresowo':f'https://adresowo.pl/dzialki/gmina-{slug}/',
                'Domiporta':f'https://www.domiporta.pl/dzialka/sprzedam/malopolskie/{slug}',
                'Sprzedajemy':f'https://sprzedajemy.pl/{slug}/nieruchomosci/grunty-i-dzialki/sprzedaz',
                'Lento':f'https://{slug}.lento.pl/nieruchomosci/dzialki-i-grunty.html',
                'Oferty.net':'https://m.oferty.net/oferty?'+urlencode({'ps[transaction]':1,'ps[sort_key]':'rank','ps[sort_order]':'desc','ps[page]':1,'ps[location]':locality,'ps[type]':3,'ps[offerer]':-1}),
                'Tabelaofert':f'https://tabelaofert.pl/sprzedaz/dzialki/{slug}',
            }
            if source.get('name') in templates: generated.append(templates[source['name']])
        source['search_urls']=list(dict.fromkeys((source.get('search_urls') or [])+generated))
    return cfg
