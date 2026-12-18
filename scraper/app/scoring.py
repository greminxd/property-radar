from __future__ import annotations
from statistics import median, mean
from bisect import bisect_left


def size_bucket(a):
    if not a: return 'unknown'
    if a < 1000: return '<1000'
    if a < 2000: return '1000-1999'
    if a < 5000: return '2000-4999'
    if a < 10000: return '5000-9999'
    return '10000+'


def planning_bucket(v: str | None) -> str:
    v=v or ''
    if v in {'MPZP','wydane WZ'}: return 'confirmed-build'
    if v in {'brak WZ','brak MPZP / WZ nieustalone'}: return 'no-confirmed-build'
    if v=='WZ w trakcie': return 'pending'
    return 'unknown'


def _valid_plot(x):
    return x.get('category')=='plot' and x.get('price_m2') and 1 <= float(x['price_m2']) <= 5000


def comparable_stats(target, active, minimum=3):
    if not target.get('price_m2') or target.get('category') != 'plot': return None,None,0,'brak'
    pool=[x for x in active if _valid_plot(x) and x.get('canonical_url')!=target.get('canonical_url')]
    tb=size_bucket(target.get('area_m2')); tp=target.get('plot_type') or 'nieustalona'; tplan=planning_bucket(target.get('planning_status'))

    # Do not call an agricultural/unknown plot a comparable for a service/building
    # plot merely to reach n=3. That produced impressive-looking but meaningless
    # percentages. For a known plot type we stay within that type; if there are too
    # few records, the honest answer is "za mało danych".
    if tp not in {'nieustalona','n/d',''}:
        same=[x for x in pool if (x.get('plot_type') or 'nieustalona')==tp]
        levels=[
            ('wysoka',[x for x in same if size_bucket(x.get('area_m2'))==tb and planning_bucket(x.get('planning_status'))==tplan]),
            ('dobra',[x for x in same if size_bucket(x.get('area_m2'))==tb]),
            ('orientacyjna',same),
        ]
    else:
        levels=[
            ('dobra',[x for x in pool if size_bucket(x.get('area_m2'))==tb and planning_bucket(x.get('planning_status'))==tplan]),
            ('orientacyjna',[x for x in pool if size_bucket(x.get('area_m2'))==tb]),
        ]
    for quality,rows in levels:
        vals=[float(x['price_m2']) for x in rows]
        if len(vals)>=minimum: return median(vals),mean(vals),len(vals),quality
    return None,None,0,'za mało danych'


def deal_label(ppm, med, n, minimum=3, thresholds=None):
    if not ppm or not med or n < minimum: return 'za mało porównań'
    t=thresholds or {'mega':.65,'deal':.8,'good':.95,'market':1.10,'expensive':1.40}
    r=float(ppm)/float(med)
    if r < t['mega']: return 'bardzo tanio vs ogłoszenia'
    if r < t['deal']: return 'tanio vs ogłoszenia'
    if r < t['good']: return 'lekko poniżej rynku ofertowego'
    if r <= t['market']: return 'rynkowa cena ofertowa'
    if r <= t['expensive']: return 'drogo vs ogłoszenia'
    return 'bardzo drogo vs ogłoszenia'


def enrich_scores(rec, active, cfg):
    if rec.get('category')=='plot':
        rec['privacy_score']=None; rec['privacy_reasons']=''
        minimum=int(cfg['scoring'].get('minimum_comparables_for_deal_score',3))
        med,avg,n,quality=comparable_stats(rec,active,minimum)
        rec['median_comparable']=med; rec['market_mean_comparable']=avg
        rec['comparable_count']=n; rec['comparison_quality']=quality
        rec['deal_label']=deal_label(rec.get('price_m2'),med,n,minimum,cfg['scoring']['deal_thresholds'])
    else:
        rec['privacy_score']=None; rec['privacy_reasons']=''; rec['median_comparable']=None; rec['market_mean_comparable']=None
        rec['comparable_count']=0; rec['comparison_quality']='n/d'; rec['deal_label']='n/d'
    return rec


def _group_key(record, level):
    plot_type=record.get('plot_type') or 'nieustalona'
    size=size_bucket(record.get('area_m2'))
    plan=planning_bucket(record.get('planning_status'))
    if level=='typed-full': return ('typed-full',plot_type,size,plan)
    if level=='typed-size': return ('typed-size',plot_type,size)
    if level=='typed': return ('typed',plot_type)
    if level=='any-full': return ('any-full',size,plan)
    return ('any-size',size)


def _build_comparable_index(active):
    groups={}
    for row in active:
        if not _valid_plot(row): continue
        ppm=float(row['price_m2'])
        for level in ('typed-full','typed-size','typed','any-full','any-size'):
            groups.setdefault(_group_key(row,level),[]).append((ppm,row.get('canonical_url')))
    return {key:([value for value,_ in sorted(values)],sum(value for value,_ in values),{url for _,url in values}) for key,values in groups.items()}


def _without_target(group, target_ppm, target_url):
    """Exact mean/median after removing the current listing from a sorted group."""
    if not group: return None,None,0
    values,total,urls=group
    if target_url not in urls:
        n=len(values)
        if n <= 0:return None,None,0
        mid=n//2
        med=values[mid] if n%2 else (values[mid-1]+values[mid])/2
        return med,total/n,n
    n=len(values)-1
    if n <= 0: return None,None,0
    at=bisect_left(values,float(target_ppm))
    if at >= len(values): return None,None,0
    kept_n=n
    if kept_n % 2:
        mid=kept_n//2
        median_value=values[mid if mid < at else mid+1]
    else:
        right=kept_n//2
        left=right-1
        def value_at(index): return values[index if index < at else index+1]
        median_value=(value_at(left)+value_at(right))/2
    return median_value,(total-float(target_ppm))/n,n


def enrich_scores_bulk(active, cfg, comparables=None):
    """Score all active rows in O(n log n), preserving comparable_stats semantics."""
    index=_build_comparable_index(comparables if comparables is not None else active)
    minimum=int(cfg['scoring'].get('minimum_comparables_for_deal_score',3))
    thresholds=cfg['scoring']['deal_thresholds']
    for rec in active:
        if rec.get('category')!='plot':
            enrich_scores(rec,[],cfg); continue
        rec['privacy_score']=None;rec['privacy_reasons']=''
        if not _valid_plot(rec):
            rec['median_comparable']=None;rec['market_mean_comparable']=None;rec['comparable_count']=0;rec['comparison_quality']='brak';rec['deal_label']='za mało porównań';continue
        plot_type=rec.get('plot_type') or 'nieustalona'
        levels=(('wysoka','typed-full'),('dobra','typed-size'),('orientacyjna','typed')) if plot_type not in {'nieustalona','n/d',''} else (('dobra','any-full'),('orientacyjna','any-size'))
        med=avg=None;n=0;quality='za mało danych'
        for candidate_quality,level in levels:
            med,avg,n=_without_target(index.get(_group_key(rec,level)),rec['price_m2'],rec.get('canonical_url'))
            if n>=minimum:
                quality=candidate_quality;break
        if n<minimum: med=avg=None;n=0
        rec['median_comparable']=med;rec['market_mean_comparable']=avg;rec['comparable_count']=n;rec['comparison_quality']=quality
        rec['deal_label']=deal_label(rec.get('price_m2'),med,n,minimum,thresholds)
    return active
