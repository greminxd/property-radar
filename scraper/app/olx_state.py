"""Public OLX search-page data. No private API, challenge solving or login."""
from __future__ import annotations

import json
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .utils import haversine_km

RADII = (2, 5, 10, 15, 30, 50, 75, 100)
MARKER = re.compile(r'window\.__PRERENDERED_STATE__\s*=\s*')


def geographic_routes(anchors, center):
    """Cover the fixed search circle using a verified city and supported radius.

    The portal radius is rounded up; final filters use the original circle.
    """
    candidates = []
    if not center:
        return [], ["fixed-area"]
    for anchor in anchors:
        needed = haversine_km(float(center['lat']), float(center['lon']),
                              float(anchor['lat']), float(anchor['lon'])) + float(center['radius_km'])
        radius = next((r for r in RADII if r >= needed), None)
        if radius is not None:
            candidates.append((radius, needed, anchor['city_id'], anchor))
    if not candidates:
        return [], ["fixed-area"]
    choices = []
    for radius, _, _, anchor in sorted(candidates,key=lambda x:x[:3]):
        choices.append({'url':anchor['url']+'?'+urlencode({'search[dist]':radius}),
                        'city_id':anchor['city_id'],'region_id':anchor['region_id'],'distance':radius})
    primary, *alternatives = choices
    return [{**primary,'alternatives':alternatives[:2]}], []


def read_public_listing(html):
    """Decode JSON data serialized by the server's own public search page.

    It is data, never executed JavaScript. Only the primary result set is read;
    expansionListing is a separate, often nationwide recommendation list.
    """
    match = MARKER.search(html or '')
    if not match:
        return None
    try:
        state, _ = json.JSONDecoder().raw_decode(html, match.end())
        if isinstance(state, str):
            state = json.loads(state)
        outer = state['listing']
        listing = outer['listing']
        if not isinstance(listing,dict) or not isinstance(listing.get('ads'),list):
            return None
        return listing, outer.get('locationNames') or {}
    except (ValueError, KeyError, TypeError, RecursionError):
        return None


def page_url(first_url, page):
    """OLX uses one-based page in links and zero-based pageNumber in state."""
    parts = urlsplit(first_url)
    query = [('page',str(page))] + [(k,v) for k,v in parse_qsl(parts.query,keep_blank_values=True) if k!='page']
    return urlunsplit((parts.scheme,parts.netloc,parts.path,urlencode(query),''))


def ad_identity(offer):
    """Prefer stable portal numeric ID; slugs may change between pages."""
    identity = offer.get('id')
    if identity is not None and str(identity).strip():
        return str(identity)
    match = re.search(r'-ID([A-Za-z0-9]+)\.html(?:$|[?#])',str(offer.get('url') or ''))
    return match.group(1) if match else None
