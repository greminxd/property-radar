import json
import re
import unittest
from pathlib import Path
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

from app.parser import parse_detail
from app.search_config import read_search_config, build_scan_config
from app.scraper import Scraper

CATALOG = json.loads((Path(__file__).parent / 'config.json').read_text(encoding='utf-8'))

class RouteTests(unittest.TestCase):
    def test_oferty_search_uses_public_form_and_profile_localities(self):
        cfg = build_scan_config(CATALOG, read_search_config())
        src = next(s for s in cfg['sources'] if s['name'] == 'Oferty.net')
        self.assertTrue(src['prefer_http_discovery'])
        self.assertTrue(src['prefer_http_details'])
        mobile = [urlsplit(u) for u in src['search_urls'] if 'm.oferty.net' in u]
        self.assertTrue(mobile)
        self.assertTrue(all(u.path == '/oferty' for u in mobile))
        queries = [parse_qs(u.query) for u in mobile]
        self.assertTrue(all(q['ps[type]'] == ['3'] and q['ps[transaction]'] == ['1'] for q in queries))
        self.assertIn(['Bieśnik'], [q['ps[location]'] for q in queries])
        self.assertIn(['Stróże'], [q['ps[location]'] for q in queries])

    def test_tabela_uses_live_http_detail_path(self):
        src = next(s for s in CATALOG['sources'] if s['name'] == 'Tabelaofert')
        self.assertTrue(src['prefer_http_discovery'])
        self.assertTrue(src['prefer_http_details'])

    def test_oferty_mobile_preserves_fields_and_desktop_identity(self):
        html = '''<html><title>Oferta #12345</title><div id="content" class="offer-view">
          <div class="content-title">Działka na sprzedaż</div>
          <div class="main-photo"><img src="https://img1.staticoferty.net.pl/abc/thumbnail.jpg"></div>
          <div class="main-params"><div class="param">Cena: <strong>85 000 PLN</strong></div><div class="param">Pow.: <strong>1500 m²</strong></div></div>
          <div id="location"><div id="loc-region">Tarnowski, Zakliczyn, Paleśnica</div></div>
          <div id="other-params">Powierzchnia działki: 1500 m² Typ działki: budowlana</div>
          <div id="description"><p>Działka budowlana z wydanymi WZ. Dojazd asfaltowy.</p></div>
        </div></html>'''
        rec = parse_detail(html, 'https://m.oferty.net/dzialka-na-sprzedaz-test-ba%2C12345', 'Oferty.net', 'plot')
        self.assertEqual(rec['canonical_url'],'https://www.oferty.net/dzialka-na-sprzedaz-test-ba,12345')
        self.assertIn('Paleśnica', rec['title'])
        self.assertEqual(rec['location'], 'Paleśnica')
        self.assertEqual(rec['price'], 85000)
        self.assertEqual(rec['area_m2'], 1500)
        self.assertIn('Dojazd asfaltowy',rec['description'])
        self.assertEqual(rec['image_url'],'https://img1.staticoferty.net.pl/abc/thumbnail.jpg')

    def test_tabela_uses_nested_offer_address_and_coordinates(self):
        html = """<html><title>Działka</title>
          <meta property="og:title" content="Działka na sprzedaż, 966 m², Żabno, nr 12590200">
          <script type="application/ld+json">{"@type":"Product","url":"https://tabelaofert.pl/oferta/dzialka-zabno,12590200","offers":{"@type":"Offer","price":87900,"priceCurrency":"PLN","itemOffered":{"@type":"Accommodation","address":{"addressLocality":"Żabno","addressRegion":"małopolskie"},"geo":{"latitude":"50.13","longitude":"20.89"}}}}</script>
          <h1>Działka na sprzedaż 966 m²</h1><main>LOKALIZACJA I OTOCZENIE Kompleks posiada niezwykle atrakcyjną lokalizację</main></html>"""
        rec = parse_detail(html,'https://tabelaofert.pl/oferta/dzialka-zabno,12590200','Tabelaofert','plot')
        self.assertEqual(rec['location'],'Żabno')
        self.assertEqual(rec['_structured_region'],'małopolskie')
        self.assertEqual(rec['_listing_coords'],(50.13,20.89))

    def test_lento_no_photo_does_not_use_placeholder_or_similar_offer(self):
        html = """<html><meta property="og:image" content="https://st-lento.pl/template/img/fb2.png">
          <h1>Działka na sprzedaż, 1000 m²</h1><main>Cena: 100 000 zł Chcesz zobaczyć zdjęcia? Poproś o zamieszczenie zdjęć.
          <div class="similar-thumb"><img data-src="https://st-lento.pl/adpics/thumbnail/other.jpg"></div></main></html>"""
        rec = parse_detail(html,'https://zakliczyn.lento.pl/dzialka,1234.html','Lento','plot')
        self.assertIsNone(rec['image_url'])

    def test_pagination_prefers_semantic_next_over_unrelated_dalej(self):
        base = 'https://www.olx.pl/nieruchomosci/dzialki/sprzedaz/zakliczyn/'
        html = '<a href="/pomoc">Dalej</a><a href="?page=2" data-testid="pagination-forward" aria-label="Dalej"><svg></svg></a>'
        _, next_url = Scraper._extract_links_from_html(base, html, re.compile('no-match'))
        self.assertEqual(next_url, base+'?page=2')

class StoredPhotoTests(unittest.TestCase):
    def test_upsert_clears_known_lento_placeholder_but_preserves_real_photo(self):
        import sqlite3
        from app.cloud_db import CloudDB, LISTING_COLUMNS
        database = sqlite3.connect(':memory:')
        columns = ','.join(column + (' TEXT PRIMARY KEY' if column == 'canonical_url' else ' TEXT') for column in LISTING_COLUMNS)
        database.execute('CREATE TABLE listings (' + columns + ',price_alert_reference REAL, first_seen TEXT, last_seen TEXT, active INTEGER, missing_scans INTEGER)')
        db = CloudDB.__new__(CloudDB)
        db.blacklisted_urls = lambda urls:set()
        db.now = lambda:'2026-12-18T10:00:00+00:00'
        db.existing_map = lambda urls:{}
        db.batch = lambda values:[database.execute(sql,args) for sql,args in values]
        a='https://zakliczyn.lento.pl/dzialka,1.html'
        b='https://zakliczyn.lento.pl/dzialka,2.html'
        real='https://st-lento.pl/adpics/original/sample.jpg'
        db.upsert_many([{'canonical_url':a,'image_url':'https://st-lento.pl/template/img/fb2.png'},
                        {'canonical_url':b,'image_url':real}])
        db.upsert_many([{'canonical_url':a,'image_url':None},{'canonical_url':b,'image_url':None}])
        result=dict(database.execute('SELECT canonical_url,image_url FROM listings'))
        self.assertIsNone(result[a])
        self.assertEqual(result[b],real)

class OlxRouteTests(unittest.IsolatedAsyncioTestCase):
    async def test_html_success_does_not_depend_on_api(self):
        spider = Scraper({'browser': {}})
        spider._collect_html_source = AsyncMock(return_value=([{'canonical_url':'https://www.olx.pl/d/oferta/test-CID3-ID123.html'}],[],{'healthy':True}))
        spider._collect_olx=AsyncMock()
        src={'name':'OLX','html_first':True}
        records, errors, diag = await spider.collect_source(None,src)
        self.assertEqual(len(records),1)
        self.assertTrue(diag['healthy'])
        spider._collect_olx.assert_not_awaited()

    async def test_html_denial_does_not_trigger_api(self):
        spider = Scraper({'browser': {}})
        spider._collect_html_source = AsyncMock(return_value=([],[],{'healthy':False,'http_statuses':[403]}))
        spider._collect_olx=AsyncMock()
        await spider.collect_source(None,{'name':'OLX','html_first':True})
        spider._collect_olx.assert_not_awaited()

    async def test_html_transport_failure_can_use_api(self):
        spider = Scraper({'browser': {}})
        spider._collect_html_source = AsyncMock(return_value=([],['transport'],{'healthy':False,'http_statuses':[0]}))
        spider._collect_olx=AsyncMock(return_value=([{'canonical_url':'https://www.olx.pl/d/oferta/test-CID3-ID123.html'}],[],{'healthy':True}))
        records, _, _ = await spider.collect_source(None,{'name':'OLX','html_first':True})
        self.assertEqual(len(records),1)
        spider._collect_olx.assert_awaited_once()
