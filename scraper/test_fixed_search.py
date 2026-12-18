import json
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import patch
from app.cloud_db import CloudDB
import main

ROOT = Path(__file__).resolve().parents[1]

class FixedSearchTests(unittest.TestCase):
    def test_one_fixed_config_independent_of_d1_and_profile_ids(self):
        with patch.dict('os.environ',{'PROFILE_IDS':'does-not-exist'}):
            loader=getattr(main,'load_fixed_search',None)
            self.assertTrue(callable(loader),'fixed configuration loader is missing')
            cfg=loader()
        self.assertEqual(cfg['center'],{'name':'Bieśnik / Zakliczyn','lat':49.84,'lon':20.808,'radius_km':4.5})
        self.assertEqual(len([s for s in cfg['sources'] if s.get('enabled',True)]),11)
        olx=next(s for s in cfg['sources'] if s['name']=='OLX')
        self.assertEqual(olx['olx_geo_routes'][0]['distance'],10)

    def test_new_schema_needs_no_profile_tables(self):
        with sqlite3.connect(':memory:') as db:
            db.executescript((ROOT/'schema.sql').read_text())
            tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertIn('listings',tables)
        self.assertIn('price_history',tables)
        self.assertNotIn('search_profiles',tables)
        self.assertNotIn('listing_profile_matches',tables)

    def test_blacklist_does_not_destroy_listing_or_history(self):
        with sqlite3.connect(':memory:') as conn:
            conn.row_factory=sqlite3.Row
            conn.executescript((ROOT/'schema.sql').read_text())
            url='https://example.test/invalid'
            conn.execute("INSERT INTO listings(canonical_url,source,title,first_seen,last_seen,active) VALUES(?,?,?,?,?,1)",(url,'OLX','example','2026-12-01','2026-12-01'))
            lid=conn.execute('SELECT id FROM listings').fetchone()[0]
            conn.execute('INSERT INTO price_history(listing_id,price,seen_at) VALUES(?,?,?)',(lid,100000,'2026-12-01'))
            db=CloudDB.__new__(CloudDB)
            db.now=lambda:'2026-12-18T00:00:00Z'
            db.query=lambda sql,params=None:[dict(r) for r in conn.execute(sql,params or [])]
            db.execute=lambda sql,params=None:conn.execute(sql,params or [])
            db.blacklist_url(url,'example-invalid')
            row=conn.execute('SELECT active FROM listings WHERE id=?',(lid,)).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row[0],0)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM price_history WHERE listing_id=?',(lid,)).fetchone()[0],1)

    def test_geocode_query_uses_url_admin_context(self):
        from app.geocode import geocode_query
        q1 = geocode_query({'location':'Słona','canonical_url':'https://adresowo.pl/o/dzialka-budowlana-zakliczyn-slona-1-639-m2-f3f7p2','title':'Działka','description':''})
        self.assertIn('gmina zakliczyn', q1.lower())
        q2 = geocode_query({'location':'Bieśnik','canonical_url':'https://gratka.pl/nieruchomosci/dzialka-tarnowski-zakliczyn/ob/47235995','title':'Działka','description':''})
        self.assertIn('powiat tarnowski', q2.lower())
