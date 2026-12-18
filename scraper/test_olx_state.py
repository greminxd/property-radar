import json
import unittest
from pathlib import Path
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

from app.search_config import read_search_config, build_scan_config
from app.scraper import Scraper

BASE = 'https://www.olx.pl/nieruchomosci/dzialki/sprzedaz/zakliczyn/'
FIRST = BASE+'?search%5Bdist%5D=15'
SECOND = BASE+'?page=2&search%5Bdist%5D=15'
CATALOG = json.loads((Path(__file__).parent / 'config.json').read_text(encoding='utf-8'))

def ad(identifier, city='Zakliczyn', category=24, url=None):
    return {'id':identifier, 'url':url or f'https://www.olx.pl/d/oferta/dzialka-CID3-ID{identifier}.html',
            'title':'Działka budowlana', 'description':'Sprzedam działkę z warunkami zabudowy.',
            'category':{'id':category,'type':'real_estate'}, 'status':'active', 'isActive':True,
            'price':{'regularPrice':{'value':135000,'currencyCode':'PLN'},'displayValue':'135 000 zł'},
            'location':{'cityName':city,'regionName':'Małopolskie','cityId':20429,'regionId':4},
            'map':{'lat':49.82625,'lon':20.8099},
            'params':[{'key':'type','name':'Rodzaj','value':'Budowlana'}, {'key':'m','name':'Powierzchnia','value':'1 250 m²'}],
            'createdTime':'2026-12-01T10:00:00+01:00','lastRefreshTime':'2026-12-18T09:00:00+01:00',
            'photos':['https://ireland.apollo.olxcdn.com/v1/files/test/image;s=1000x800']}

def page(number, total_pages, total, ads, *, city_id=20429, distance=15, expansion=None):
    listing={'pageNumber':number,'totalPages':total_pages,'totalElements':total,
             'ads':ads,'categoryId':24,'params':{'category_id':24,'city_id':city_id,'region_id':4,'distance':distance,
                                                  'offset':number*40,'limit':40},
             'expansionListing':{'ads':expansion} if expansion else None}
    state={'listing':{'listing':listing,'locationNames':{'city':{'id':city_id},'region':{'id':4}}}}
    return '<script id="olx-init-config">window.__PRERENDERED_STATE__= '+json.dumps(json.dumps(state))+';</script>'

def source(*, pages=8, records=500):
    return {'name':'OLX','state_first':True,'html_first':True,'source_timeout_s':5,
            'state_max_pages':pages,'max_state_records':records,'search_urls':[FIRST],
            'detail_regex':r'https?://(?:www\.)?olx\.pl/d/oferta/[^?#]+',
            'olx_geo_routes':[{'url':FIRST,'city_id':20429,'region_id':4,'distance':15}]}

class OlxStateTests(unittest.TestCase):
    def test_geo_envelope_uses_verified_zakliczyn_anchor_and_sale_category(self):
        src=next(s for s in build_scan_config(CATALOG,read_search_config())['sources'] if s['name']=='OLX')
        self.assertEqual(src['api_category_id'],24)
        self.assertEqual(src['olx_geo_routes'][0]['url'], FIRST.replace('15','10'))
        self.assertEqual(src['olx_geo_routes'][0]['city_id'],20429)
        self.assertEqual(src['olx_geo_routes'][0]['distance'],10)

    def test_prerendered_ad_has_authoritative_price_dates_photo_and_coordinates(self):
        rec=Scraper._olx_record_from_api(ad(1))
        self.assertEqual(rec['price'],135000)
        self.assertEqual(rec['area_m2'],1250)
        self.assertEqual(rec['published_text'],'2026-12-01T10:00:00+01:00')
        self.assertEqual(rec['updated_text'],'2026-12-18T09:00:00+01:00')
        self.assertEqual(rec['image_url'],'https://ireland.apollo.olxcdn.com/v1/files/test/image;s=1000x800')
        self.assertEqual(rec['lat'],49.82625)
        self.assertEqual(rec['lon'],20.8099)

    def test_specific_lot_category_is_not_confused_with_cid3(self):
        self.assertIsNone(Scraper._olx_record_from_api(ad(1,category=15)))

    def test_sale_description_can_mention_nearby_or_future_rentals(self):
        from app.classify import is_rental_offer
        for description in (
            'Na sprzedaż działka 8200 m². W sąsiedztwie są domki wypoczynkowe na wynajem.',
            'Działka sprzedawana z pozwoleniem na budowę. Drugi dom można przeznaczyć na wynajem.',
        ):
            with self.subTest(description=description):
                offer=ad(1)
                offer['description']=description
                self.assertFalse(is_rental_offer(offer['title'],description))
                self.assertIsNotNone(Scraper._olx_record_from_api(offer))

    def test_real_rental_still_rejected_even_with_incidental_sale_words(self):
        from app.classify import is_rental_offer
        self.assertTrue(is_rental_offer('Działka na wynajem','W pobliżu dom na sprzedaż.'))
        self.assertTrue(is_rental_offer('Działka','Przedmiotem wynajmu jest działka. W sąsiedztwie jest działka na sprzedaż.'))

    def test_number_only_pagination_follows_second_page(self):
        import re
        html='<div data-testid="pagination-wrapper"><button aria-current="page">1</button><a href="?page=2">2</a></div>'
        _, next_url=Scraper._extract_links_from_html(BASE,html,re.compile('never-matches'))
        self.assertEqual(next_url,BASE+'?page=2')

class CollectionTests(unittest.IsolatedAsyncioTestCase):
    def make_spider(self):
        return Scraper({'browser':{},'filters':{'categories':['plot']},'center':{'name':'Bieśnik','lat':49.82625,'lon':20.8099,'radius_km':10}})

    async def test_complete_primary_pages_skip_expansion_deduplicate_and_read_hidden_ads(self):
        spider=self.make_spider()
        data={FIRST:page(0,2,3,[ad(1),ad(2)],expansion=[ad(99)]),
              SECOND:page(1,2,3,[ad(2,url='https://www.olx.pl/d/oferta/nowy-tytul-CID3-ID2.html'),ad(3)])}
        async def fetch(url,**kwargs):
            return 200,url,data[url],[200]
        spider._http_get_retry=fetch
        spider._collect_html_source=AsyncMock(side_effect=AssertionError('unexpected fallback'))
        recs,errors,diag=await spider.collect_source(None,source())
        self.assertEqual({r['canonical_url'] for r in recs},{ad(i)['url'] for i in [1,2,3]})
        self.assertEqual(errors,[])
        self.assertTrue(diag['geographic_pages_complete'])
        self.assertTrue(diag['healthy'])
        self.assertFalse(diag['coverage_complete'])

    async def test_primary_last_page_does_not_follow_expanded_results_pagination(self):
        spider=self.make_spider()
        async def fetch(url,**kwargs):
            self.assertEqual(url,FIRST)
            return 200,url,page(0,1,1,[ad(1)],expansion=[ad(99)]),[200]
        spider._http_get_retry=fetch
        spider._collect_html_source=AsyncMock(side_effect=AssertionError('unexpected fallback'))
        recs,_,diag=await spider.collect_source(None,source())
        self.assertEqual([r['canonical_url'] for r in recs],[ad(1)['url']])
        self.assertTrue(diag['geographic_pages_complete'])

    async def test_redirect_to_first_page_retains_partial_but_not_healthy(self):
        spider=self.make_spider()
        async def fetch(url,**kwargs):
            return 200,FIRST,page(0,2,3,[ad(1),ad(2)]),[200]
        spider._http_get_retry=fetch
        spider._collect_html_source=AsyncMock(side_effect=AssertionError('partial records must be retained'))
        recs,errors,diag=await spider.collect_source(None,source())
        self.assertEqual(len(recs),2)
        self.assertFalse(diag['geographic_pages_complete'])
        self.assertFalse(diag['healthy'])
        self.assertTrue(errors)

    async def test_public_next_api_reference_can_recover_failed_html_page(self):
        spider=self.make_spider()
        endpoint='https://www.olx.pl/api/v1/offers?offset=40&limit=40&category_id=24&city_id=20429&region_id=4&distance=15'
        # Build the same double-encoded state without relying on HTML string replacement.
        data={'listing':{'listing':{'pageNumber':0,'totalPages':2,'totalElements':2,
            'ads':[ad(1)],'categoryId':24,'params':{'category_id':24,'city_id':20429,'region_id':4,'distance':15,'limit':40,'offset':0},
            'links':{'next':endpoint}},'locationNames':{}}}
        first='<script>window.__PRERENDERED_STATE__= '+json.dumps(json.dumps(data))+';</script>'
        async def fetch(url,**kwargs):
            if url==FIRST: return 200,url,first,[200]
            return 0,url,'transport',[0]
        async def recover(url,**kwargs):
            self.assertEqual(url,endpoint)
            return 200,url,{'data':[ad(2)]},'', [200]
        spider._http_get_retry=fetch
        spider._http_json_get_retry=recover
        spider._collect_html_source=AsyncMock(side_effect=AssertionError('unexpected fallback'))
        recs,errors,diag=await spider.collect_source(None,source())
        self.assertEqual(len(recs),2)
        self.assertEqual(errors,[])
        self.assertTrue(diag['geographic_pages_complete'])
        self.assertTrue(diag['healthy'])

    async def test_403_stops_without_an_alternate_transport(self):
        spider=self.make_spider()
        async def fetch(url,**kwargs):
            if url==FIRST: return 200,url,page(0,2,2,[ad(1)]),[200]
            return 403,url,'Access denied',[403]
        spider._http_get_retry=fetch
        spider._collect_html_source=AsyncMock(side_effect=AssertionError('no alternate on denial'))
        recs,errors,diag=await spider.collect_source(None,source())
        self.assertEqual(len(recs),1)
        self.assertFalse(diag['healthy'])
        self.assertTrue(diag['blocked'])

    async def test_wrong_geography_is_not_accepted_as_primary_success(self):
        spider=self.make_spider()
        async def fetch(url,**kwargs):
            return 200,url,page(0,1,1,[ad(1)],city_id=24375),[200]
        spider._http_get_retry=fetch
        spider._collect_html_source=AsyncMock(return_value=([],[],{'healthy':False}))
        recs,errors,diag=await spider.collect_source(None,source())
        self.assertEqual(recs,[])
        self.assertFalse(diag['healthy'])
        self.assertTrue(errors)

    async def test_whole_area_alternate_anchor_recovers_partial_original_search(self):
        spider=self.make_spider()
        alt='https://www.olx.pl/nieruchomosci/dzialki/sprzedaz/wesolow/?search%5Bdist%5D=15'
        src=source()
        src['olx_geo_routes'][0]['alternatives']=[{'url':alt,'city_id':76173,'region_id':4,'distance':15}]
        async def fetch(url,**kwargs):
            if url==FIRST: return 200,url,page(0,2,2,[ad(1)]),[200]
            if url==SECOND: return 0,url,'transport',[0]
            if url==alt: return 200,url,page(0,1,2,[ad(1),ad(2)],city_id=76173),[200]
            raise AssertionError(url)
        spider._http_get_retry=fetch
        spider._collect_html_source=AsyncMock(side_effect=AssertionError('unexpected fallback'))
        recs,errors,diag=await spider.collect_source(None,src)
        self.assertEqual(len(recs),2)
        self.assertTrue(diag['healthy'])
        self.assertTrue(diag['geographic_pages_complete'])
        self.assertEqual(errors,[])

    async def test_cap_detected_instead_of_claiming_full_coverage(self):
        spider=self.make_spider()
        async def fetch(url,**kwargs):
            return 200,url,page(0,2,3,[ad(1),ad(2)]),[200]
        spider._http_get_retry=fetch
        spider._collect_html_source=AsyncMock(side_effect=AssertionError('unexpected fallback'))
        recs,errors,diag=await spider.collect_source(None,source(pages=1))
        self.assertEqual(len(recs),2)
        self.assertFalse(diag['geographic_pages_complete'])
        self.assertFalse(diag['healthy'])
        self.assertTrue(errors)
