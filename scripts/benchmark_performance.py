"""Deterministic local comparison of legacy and indexed market scoring."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scraper'))
from app.scoring import enrich_scores, enrich_scores_bulk

CFG={'scoring':{'minimum_comparables_for_deal_score':3,'deal_thresholds':{'mega':.65,'deal':.8,'good':.95,'market':1.1,'expensive':1.4}}}

def rows(count):
    types=['budowlana','rolna','rolno-budowlana']
    plans=['MPZP','wydane WZ','nieustalone']
    return [{'canonical_url':f'https://benchmark/{index}','category':'plot','price_m2':30+(index%260),'area_m2':700+(index%11000),'plot_type':types[index%3],'planning_status':plans[index%3]} for index in range(count)]

def measure(function, records):
    started=time.perf_counter();function(records);return time.perf_counter()-started

results=[]
for count in (100,1000,2500):
    legacy=rows(count);bulk=rows(count)
    legacy_seconds=measure(lambda items:[enrich_scores(item,items,CFG) for item in items],legacy)
    bulk_seconds=measure(lambda items:enrich_scores_bulk(items,CFG,items),bulk)
    assert [(r['median_comparable'],r['comparable_count']) for r in legacy]==[(r['median_comparable'],r['comparable_count']) for r in bulk]
    results.append({'records':count,'legacy_scoring_s':round(legacy_seconds,4),'indexed_scoring_s':round(bulk_seconds,4),'speedup':round(legacy_seconds/max(bulk_seconds,.000001),2)})
print(json.dumps({'benchmark':'market-scoring','results':results},ensure_ascii=False))
