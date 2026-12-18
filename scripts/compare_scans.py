"""Compare two existing scan_diagnostics/dry-run reports without network/D1."""
import argparse
import json
from pathlib import Path
from urllib.parse import unquote, urlsplit, urlunsplit

def canonical_key(url):
    p=urlsplit(url)
    return urlunsplit((p.scheme.lower(),p.netloc.lower(),unquote(p.path).rstrip('/'),'',''))

def urls(source, key):
    # Missing list means historical report lacks identity data: never pretend all
    # offers disappeared merely because the older artifact only counted them.
    if key not in source:
        if key=='record_urls':
            return urls(source.get('diagnostics') or {},key) if 'record_urls' in (source.get('diagnostics') or {}) else None
        return None
    return {canonical_key(u):u for u in source[key] if isinstance(u,str) and u}

def compare(old,new):
    a={s['source']:s for s in old['sources']}
    b={s['source']:s for s in new['sources']}
    result=[]
    for name in sorted(a.keys()|b.keys()):
        before,after=a.get(name,{}),b.get(name,{})
        row={'source':name,'old_records':before.get('records',before.get('found')),
             'new_records':after.get('records',after.get('found')),
             'old_accepted':before.get('accepted'),'new_accepted':after.get('accepted'),
             'new_healthy':after.get('healthy'),'new_rejections':after.get('rejection_reasons') or {}}
        for key in ('record_urls','accepted_urls'):
            x,y=urls(before,key),urls(after,key)
            row[key]={'available':False} if x is None or y is None else {
                'available':True,'common':len(x.keys()&y.keys()),
                'only_old':[x[k] for k in sorted(x.keys()-y.keys())],
                'only_new':[y[k] for k in sorted(y.keys()-x.keys())]}
        result.append(row)
    return {'sources':result}

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('old',type=Path)
    parser.add_argument('new',type=Path)
    parser.add_argument('--output',type=Path,default=Path('scan-comparison.json'))
    args=parser.parse_args()
    result=compare(json.loads(args.old.read_text(encoding='utf-8-sig')),json.loads(args.new.read_text(encoding='utf-8-sig')))
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    for row in result['sources']:
        delta=row['record_urls']
        print(f"{row['source']:23} {str(row['old_records']):>5} -> {str(row['new_records']):>5} | tylko stare: {len(delta['only_old']) if delta['available'] else '?'} | tylko nowe: {len(delta['only_new']) if delta['available'] else '?'}")
    print(f"Raport: {args.output}")
