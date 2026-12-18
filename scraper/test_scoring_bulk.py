from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from app.scoring import enrich_scores, enrich_scores_bulk


CFG={'scoring':{'minimum_comparables_for_deal_score':3,'deal_thresholds':{'mega':.65,'deal':.8,'good':.95,'market':1.1,'expensive':1.4}}}


def record(index, ppm, plot_type='budowlana'):
    return {'id':index,'canonical_url':f'https://example/{index}','category':'plot','price_m2':ppm,'area_m2':1500,'plot_type':plot_type,'planning_status':'MPZP'}


class BulkScoringTests(unittest.TestCase):
    def test_bulk_scores_match_reference_implementation(self):
        reference=[record(i,ppm) for i,ppm in enumerate([40,45,50,55,60],1)]
        bulk=[dict(item) for item in reference]
        for item in reference: enrich_scores(item,reference,CFG)
        enrich_scores_bulk(bulk,CFG,bulk)
        for old,new in zip(reference,bulk):
            self.assertEqual(old['comparable_count'],new['comparable_count'])
            self.assertEqual(old['comparison_quality'],new['comparison_quality'])
            self.assertAlmostEqual(old['median_comparable'],new['median_comparable'])
            self.assertAlmostEqual(old['market_mean_comparable'],new['market_mean_comparable'])

    def test_bulk_keeps_cross_portal_deduplication_semantics(self):
        target=record(99,35)
        canonical=[record(i,ppm) for i,ppm in enumerate([40,45,50,55],1)]
        duplicate=dict(canonical[0], canonical_url='https://another-portal/1')
        enrich_scores_bulk([target],CFG,canonical)
        self.assertEqual(target['comparable_count'],4)

