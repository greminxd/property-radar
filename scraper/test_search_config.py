import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from app.search_config import SearchValidationError, read_search_config, build_scan_config, record_matches_search, validate_search
from app.cloud_db import CloudDB
from main import stale_search_match_urls


class SearchConfigTests(unittest.TestCase):
    def setUp(self):
        catalog = json.loads((Path(__file__).resolve().parent / 'config.json').read_text(encoding='utf-8'))
        self.sources = {item['name'] for item in catalog['sources']}
        self.legacy = catalog

    def test_fixed_search_keeps_source_catalogue(self):
        search = read_search_config(self.sources)
        cfg = build_scan_config(self.legacy, search)
        self.assertEqual({source['name'] for source in cfg['sources']}, set(search['sources']))
        self.assertEqual({source['http_retries'] for source in cfg['sources']}, {3})
        otodom = next(item for item in cfg['sources'] if item['name']=='Otodom')
        self.assertTrue(otodom['generate_search_urls'] is False)
        self.assertEqual(otodom['search_urls'], next(item for item in self.legacy['sources'] if item['name']=='Otodom')['search_urls'])

    def test_olx_discovery_is_fixed_target_only_and_html_first(self):
        olx = next(item for item in self.legacy['sources'] if item['name'] == 'OLX')
        expected = {'Zakliczyn', 'Kończyska', 'Zdonia', 'Bieśnik', 'Słona', 'Wesołów', 'Lusławice', 'Faściszowa', 'Stróże', 'Roztoka', 'Olszowa', 'Siemiechów'}
        self.assertEqual(set(olx['api_queries']), expected)
        self.assertEqual(set(self.legacy['area']['discovery_localities']), expected)
        self.assertTrue(olx['html_first'])
        self.assertFalse(olx['browser_first'])
        self.assertTrue(olx['html_supplement'])
        self.assertEqual(olx['api_category_id'], 24)
        self.assertGreaterEqual(olx['api_pages'], 2)
        self.assertEqual(olx['api_location_by_query']['Zakliczyn'], {'city_id': 20429, 'region_id': 4})

    def test_target_and_absolute_exclusion_catalogues_stay_in_sync(self):
        """The seed profile, discovery config and registry have one exact scope."""
        targets = {'Zakliczyn', 'Kończyska', 'Zdonia', 'Bieśnik', 'Słona', 'Wesołów', 'Lusławice', 'Faściszowa', 'Stróże', 'Roztoka', 'Olszowa', 'Siemiechów'}
        excluded = {'Milówka', 'Złota', 'Jastrzębia', 'Gromnik', 'Wojnicz', 'Czchów', 'Domosławice'}
        root = Path(__file__).resolve().parents[1]
        seed = (root / 'search-config.json').read_text(encoding='utf-8')
        registry = json.loads((Path(__file__).resolve().parent / 'data' / 'localities_zakliczyn.json').read_text(encoding='utf-8'))
        area = self.legacy['area']
        self.assertEqual(set(area['discovery_localities']), targets)
        self.assertEqual(set(area['primary_localities'] + area['nearby_localities']), targets)
        self.assertEqual(set(area['known_outside_localities']), excluded)
        self.assertTrue(all(name in seed for name in targets | excluded))
        self.assertEqual({item['name'] for item in registry['localities'] if item['target_scope'] in {'primary', 'nearby'}}, targets)
        self.assertEqual({item['name'] for item in registry['outside_guards']}, excluded)

    def test_in_area_listing_matches_fixed_search(self):
        search=read_search_config(self.sources)
        record={'category':'plot','price':150000,'area_m2':1200,'price_m2':125,'lat':49.82625,'lon':20.8099,'title':'Działka','description':'','location':'Bieśnik'}
        self.assertTrue(record_matches_search(record,search))

    def test_invalid_ranges_have_readable_error(self):
        profile = read_search_config(self.sources)
        profile['filters']['min_price'] = 10
        profile['filters']['max_price'] = 1
        with self.assertRaisesRegex(SearchValidationError, 'minimalna cena'):
            validate_search(profile, self.sources)

    def test_excluded_area_overrides_radius_match(self):
        profile = read_search_config(self.sources)
        profile['locations']['excluded_areas'] = ['Zakaz']
        record = {'category': 'plot', 'title': 'Działka Zakaz', 'description': '', 'location': 'Zakaz', 'lat': 49.82625, 'lon': 20.8099}
        self.assertFalse(record_matches_search(record, profile))

    def test_nonmatching_record_is_outside_fixed_area(self):
        profile = read_search_config(self.sources)
        record = {'category': 'plot', 'title': 'Działka daleko', 'description': '', 'location': 'Daleko', 'lat': 50.8, 'lon': 21.8}
        self.assertFalse(record_matches_search(record, profile))

    def test_matching_duplicate_is_not_archived(self):
        url = 'https://example.test/oferta-1'
        self.assertEqual(
            stale_search_match_urls(
                [{'canonical_url': url}],
                [{'url': url, 'reason': 'no-search-match'}, {'url': 'https://example.test/oferta-2', 'reason': 'no-search-match'}],
            ),
            ['https://example.test/oferta-2'],
        )

