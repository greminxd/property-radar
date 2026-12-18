import asyncio
import json
import re
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock

from app.area import area_accepts
from app.classify import is_rental_offer
from app.geocode import geocode_query
from app.parser import parse_detail
from app.search_config import read_search_config, build_scan_config, record_matches_search
from app.reliability import safe_to_age_source
from app.scraper import Scraper
from app.cloud_db import CloudDB

CATALOG = json.loads((Path(__file__).parent / 'config.json').read_text(encoding='utf-8'))

class RecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_source_timeout_preserves_valid_partial_results(self):
        spider = Scraper({'browser': {'source_timeout_s': 0.02}})
        url = 'https://zakliczyn.lento.pl/dzialka,1234.html'
        async def collect(browser, source, results):
            results.extend([{'canonical_url':url}, {'canonical_url':url}])
            await asyncio.sleep(10)
        spider._collect_source = collect
        records, errors, diag = await spider.collect_source(None, {'name':'Lento'})
        self.assertEqual([r['canonical_url'] for r in records], [url])
        self.assertTrue(errors)
        self.assertFalse(diag['healthy'])
        self.assertFalse(safe_to_age_source(diag))
        self.assertEqual(diag['record_urls'], [url])

    async def test_failure_after_first_record_also_preserves_it(self):
        spider=Scraper({'browser': {'source_timeout_s': 1}})
        async def collect(browser, source, results):
            results.append({'canonical_url':'https://example.test/1','image_url':'https://example.test/a.jpg'})
            raise RuntimeError('lost connection')
        spider._collect_source=collect
        records,errors,diag=await spider.collect_source(None, {'name':'Tabelaofert'})
        self.assertEqual(len(records),1)
        self.assertEqual(diag['with_images'],1)
        self.assertFalse(diag['healthy'])
        self.assertTrue(errors)

    async def test_empty_source_is_not_healthy(self):
        spider=Scraper({'browser':{}})
        spider._collect_source=AsyncMock(return_value=([],[],{'healthy':True}))
        _,errors,diag=await spider.collect_source(None,{'name':'Tabelaofert'})
        self.assertFalse(diag['healthy'])
        self.assertTrue(errors)

    async def test_http_discovery_keeps_first_page_if_next_page_times_out(self):
        spider=Scraper({'browser':{}})
        async def get(url, **kwargs):
            if 'page=2' in url:
                await asyncio.sleep(10)
            return 200,url,'<a href="/oferta/plot,123">Plot</a><a href="?page=2" rel="next">Next</a>',[200]
        spider._http_get_retry=get
        import time
        links,statuses=await spider._discover_http('https://tabelaofert.pl/sprzedaz/dzialki/test',re.compile(r'https://tabelaofert\.pl/oferta/[^,]+,\d+'),3,'Tabelaofert',deadline=time.monotonic()+0.03)
        self.assertEqual(links,['https://tabelaofert.pl/oferta/plot,123'])
        self.assertEqual(statuses,[200,0])

    async def test_olx_incomplete_later_page_is_not_marked_completed(self):
        spider=Scraper({'browser':{},'filters':{'categories':['plot']}})
        def offer(i):
            return {'title':'Działka budowlana Słona','url':f'https://www.olx.pl/d/oferta/dzialka-CID3-ID{i}.html',
                    'price':{'value':150000}, 'description':'Powierzchnia działki 1000 m²',
                    'location':{'city':{'name':'Słona'},'region':{'name':'małopolskie'}},
                    'map':{'lat':49.84,'lon':20.82},'params':[]}
        spider._http_json_get_retry=AsyncMock(side_effect=[
            (200,'https://www.olx.pl/api/v1/offers/',{'data':[offer(1)]},'', [200]),
            (503,'https://www.olx.pl/api/v1/offers/',None,'',[503])
        ])
        src={'name':'OLX','detail_regex':r'https://www\.olx\.pl/d/oferta/[^?#]+',
             'api_queries':['Słona'],'api_limit':1,'api_pages':2,'query_from_area_registry':False,
             'browser_session_fallback':False,'html_supplement':False}
        records,_,diag=await spider.collect_source(None,src)
        self.assertEqual(len(records),1)
        self.assertEqual(diag['api_unresolved_queries'],['Słona'])
        self.assertFalse(diag['healthy'])

class CatalogTests(unittest.TestCase):
    def test_all_eleven_sources_accept_their_detail_links(self):
        paths={
            'Otodom':'https://www.otodom.pl/pl/oferta/dzialka-ID123',
            'OLX':'https://www.olx.pl/d/oferta/dzialka-CID3-ID123.html',
            'Morizon':'https://www.morizon.pl/oferta/dzialka-123',
            'Gratka':'https://gratka.pl/nieruchomosci/dzialka/ob/123',
            'Nieruchomosci-online':'https://zakliczyn.nieruchomosci-online.pl/dzialka,123.html',
            'Adresowo':'https://adresowo.pl/o/dzialka-123',
            'Domiporta':'https://www.domiporta.pl/nieruchomosci/dzialka-123',
            'Sprzedajemy':'https://sprzedajemy.pl/dzialka-nr123',
            'Lento':'https://zakliczyn.lento.pl/dzialka%2C123.html',
            'Oferty.net':'https://www.oferty.net/dzialka-na-sprzedaz-123',
            'Tabelaofert':'https://tabelaofert.pl/oferta/dzialka%2C123',
        }
        self.assertEqual(set(paths),{s['name'] for s in CATALOG['sources']})
        for source in CATALOG['sources']:
            with self.subTest(source=source['name']):
                url=paths[source['name']]
                links,_=Scraper._extract_links_from_html(source['search_urls'][0],f'<a href="{url}?tracking=1">Oferta</a><a href="{url}">Oferta</a>',re.compile(source['detail_regex'],re.I))
                self.assertEqual(links,[url])

    def test_polish_letters_survive_slug_generation(self):
        cfg=build_scan_config(CATALOG,read_search_config())
        urls=next(s['search_urls'] for s in cfg['sources'] if s['name']=='Lento')
        for slug in ['slona','luslawice','wesolow']:
            self.assertTrue(any(f'https://{slug}.lento.pl/' in u for u in urls))
        self.assertFalse(any('://sona.lento.pl/' in u or '://wesow.lento.pl/' in u for u in urls))

    def test_lento_prefers_real_cards_and_ignores_dropdown_links(self):
        promo='https://marynino.lento.pl/promo,11.html'
        local='https://zakliczyn.lento.pl/plot,22.html'
        menu='https://zakliczyn.lento.pl/menu,23.html'
        html=f'<div class="tablelist-tr tablelist-tr-promo"><div class="desc-list-row"><a href="{promo}">promo</a></div></div><div class="tablelist-tr"><div class="desc-list-row"><a href="{local}">offer</a></div><ul class="dropdown-menu"><li><a href="{menu}">locality</a></li></ul></div>'
        self.assertEqual(Scraper._source_filter_discovery('Lento',html,[promo,local,menu]),[local,promo])

    def test_tabelaofert_explicit_zero_excludes_recommendations(self):
        self.assertEqual(Scraper._source_filter_discovery('Tabelaofert','<h1>Znaleziono 0 ofert</h1>',['a']),[])
        self.assertEqual(Scraper._source_filter_discovery('Tabelaofert','<h1>Znaleziono 3 oferty</h1>',['a','b','c','d']),['a','b','c','d'])

    def test_lento_actual_title_and_plot_area(self):
        record=parse_detail('<main><h1>Działki i grunty na sprzedaż Zakliczyn</h1><h2>Działka budowlana Zdonia</h2>Pow. działki: 1300 m2 Cena 195 000 zł</main>',
                            'https://zakliczyn.lento.pl/dzialka,123.html','Lento','plot')
        self.assertEqual(record['title'],'Działka budowlana Zdonia')
        self.assertEqual(record['area_m2'],1300)
        self.assertEqual(record['price'],195000)

    def test_mortgage_payment_is_not_rental_offer(self):
        self.assertFalse(is_rental_offer('Działka na sprzedaż', '199 000 zł. Rata 931 zł/mies. - sprawdź'))
        self.assertTrue(is_rental_offer('Działka na wynajem','931 zł/mies.'))
        self.assertTrue(is_rental_offer('Działka','Przedmiotem wynajmu jest działka.'))

    def test_nearby_town_in_description_is_not_actual_location(self):
        record={'category':'plot','location':'Zdonia','title':'Działka budowlana Zdonia','description':'10 km od Gromnika, 8 km do Wojnicza','lat':49.82625,'lon':20.8099}
        profile=read_search_config()
        self.assertTrue(area_accepts(record,CATALOG['area'],0)[0])
        self.assertTrue(record_matches_search(record,profile))
        record['location']='Gromnik'
        self.assertFalse(area_accepts(record,CATALOG['area'],0)[0])
        self.assertFalse(record_matches_search(record,profile))

    def test_geocode_uses_village_from_title_but_keeps_county(self):
        self.assertEqual(geocode_query({'location':'Zdonia','location_confidence':'title','_structured_location':'Zakliczyn, powiat tarnowski'}),'Zdonia, powiat tarnowski')

    def test_d1_does_not_replace_existing_thumbnail_with_missing_image(self):
        db=CloudDB.__new__(CloudDB)
        db.blacklisted_urls=lambda urls:set()
        db.now=lambda:'2026-12-18T10:00:00+00:00'
        db.existing_map=lambda urls:{}
        stmts=[]
        db.batch=lambda values:stmts.extend(values)
        db.upsert_many([{'canonical_url':'https://example.test/plot','image_url':None}])
        self.assertIn("image_url=COALESCE(NULLIF(excluded.image_url,''),CASE WHEN listings.image_url LIKE",stmts[0][0])
        self.assertIn("THEN NULL ELSE listings.image_url END)",stmts[0][0])

class ComparisonTests(unittest.TestCase):
    def test_comparison_does_not_invent_missing_identities(self):
        import sys
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
        from compare_scans import compare
        old={'sources':[{'source':'Lento','records':33}]}
        new={'sources':[{'source':'Lento','records':1,'record_urls':['https://zakliczyn.lento.pl/test,123.html']}]}
        result=compare(old,new)['sources'][0]
        self.assertFalse(result['record_urls']['available'])

    def test_comparison_recognizes_encoded_comma(self):
        import sys
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
        from compare_scans import compare
        old={'sources':[{'source':'Lento','record_urls':['https://zakliczyn.lento.pl/a%2C123.html']}]}
        new={'sources':[{'source':'Lento','record_urls':['https://zakliczyn.lento.pl/a,123.html?utm=abc']}]}
        result=compare(old,new)['sources'][0]['record_urls']
        self.assertEqual(result['common'],1)
        self.assertEqual(result['only_old'],[])
        self.assertEqual(result['only_new'],[])

if __name__=='__main__':
    unittest.main()
