"""Bounded live collection test; no credentials, D1 writes or notifications."""
import argparse
import asyncio
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scraper'))
from app.scraper import Scraper
from main import load_fixed_search


async def run(args):
    config = load_fixed_search()
    semaphore = asyncio.Semaphore(3)
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True)
        async def check(original):
            async with semaphore:
                source = dict(original)
                source.update(search_urls=source['search_urls'][:args.search_urls],
                              max_search_pages=args.pages, max_detail_pages=args.sample,
                              source_timeout_s=100, discovery_budget_s=40, detail_budget_s=45,
                              parallel_details=2, api_limit=args.sample, api_pages=1,
                              api_queries=source.get('api_queries',[])[:1],
                              query_from_area_registry=False, browser_fallback_detail_pages=args.sample,
                              fallback_detail_pages=args.sample,
                              max_state_records=args.sample, state_max_pages=args.pages)
                start = time.monotonic()
                records, errors, diagnostics = await Scraper(config).collect_source(browser, source)
                summary = {
                    'source': source['name'],
                    'elapsed_seconds': round(time.monotonic()-start,1),
                    'discovered_links': diagnostics.get('discovered_links',0),
                    'records': len(records),
                    'with_price': sum(r.get('price') is not None for r in records),
                    'with_area': sum(r.get('area_m2') is not None for r in records),
                    'with_location': sum(bool(r.get('location')) for r in records),
                    'with_image_url': sum(bool(r.get('image_url')) for r in records),
                    'sample_success': bool(records),
                    'errors': errors,
                    'methods': diagnostics.get('discovery_methods',[]),
                    'sample': [{k:r.get(k) for k in ('canonical_url','title','price','area_m2','location','image_url')} for r in records[:args.sample]],
                }
                print(f"{summary['source']}: {summary['records']} ofert, {summary['with_image_url']} z adresem zdjęcia",flush=True)
                return summary
        try:
            selected = [source for source in config['sources'] if not args.source or source['name'] in args.source]
            reports = await asyncio.gather(*(check(source) for source in selected))
        finally:
            await browser.close()
    report = {
        'tested_at_utc':datetime.now(timezone.utc).isoformat(),
        'kind':'bounded-live-test-not-full-scan',
        'sample_limit_per_source':args.sample,
        'search_urls_per_source':args.search_urls,
        'pages_per_search_url':args.pages,
        'sources_tested':len(reports),
        'sources_with_records':sum(r['sample_success'] for r in reports),
        'sources':reports,
    }
    path = Path(args.output)
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(f"Źródła zwracające rekordy: {report['sources_with_records']}/{report['sources_tested']}. Raport: {path}",flush=True)
    return 0 if all(r['sample_success'] for r in reports) else 1


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sample',type=int,default=2,choices=range(1,11))
    parser.add_argument('--search-urls',type=int,default=1,choices=range(1,4))
    parser.add_argument('--pages',type=int,default=1,choices=range(1,4))
    parser.add_argument('--source',action='append',choices=[s['name'] for s in json.loads((ROOT/'scraper/config.json').read_text())['sources']])
    parser.add_argument('--output',default=str(ROOT/'logs'/'live-source-check.json'))
    raise SystemExit(asyncio.run(run(parser.parse_args())))
