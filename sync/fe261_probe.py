"""Bounded baseline replay. Emit closed aggregate counters only; never author conclusions from a chart."""
import itertools,json,os,random,re,sys
from collections import Counter
from pathlib import Path
import fe26_run as v
import fe26_blind as blind
from fe_4g_audit import require


def model():
    rows=[v.r.annual({'taisuiSihua':x},v.r.v23.STARS) for x in v.ROWS]
    require(len(set(rows))==10 and all(len(x)==4 for x in rows)); c=Counter(); windows=pairs=0
    for year,start,delta in itertools.product(range(60),range(12),(-1,1)):
        h={}; windows+=1
        for a in range(10): v.variables((start+a*delta)%12,(year+a)%12,rows[(year+a)%10],0,1,h,c)
        pairs+=45
    require(not c and (windows,pairs)==(1440,64800)); h={}
    for m,t,o in ((0,1,1),(2,1,1),(2,3,2)): v.variables(m,t,rows[0],0,o,h,c)
    require(c=={'minor_only_same':1,'taisui_only_different':1});return dict(windows=windows,pairs=pairs,eligible=0,control=c)


def chart(rec,c,seq,previous):
    r=v.r; probe=r.rv.detect_schema(rec); slot,_,_=r.old.inspect_record(rec,probe,r.TOPICS,'01'); dx=r.old.indexed(rec,probe,'daxian','step'); ys=r.old.indexed(rec,probe,'liunian','age'); by={p['branch']:p for p in r.native(rec) or ()}
    for raw in rec['flow12']:
        if raw['b'] in by:
            for k in ('sha','lucky'): by[raw['b']][k]=v.star_group(raw.get(k))
    m={k:rec[k] for k in ('engine','jz','jzName','refSolar') if k in rec};m['verified_stems']=v.verified_stems(y for _,y in ys.values()); hist={};pairs={};rng=random.Random(seq*1009+1)
    for age,(_,y) in sorted(ys.items()):
        step=y['dxStep']; stem=y.get('taisuiStem');c['years']+=1;c['stem_age_mismatch']+=stem!=(rec['jz']+age-1)%10;c['branch_age_mismatch']+=y.get('taisuiBranch')!=(rec['jz']+age-1)%12;c['row_mismatch']+=not(type(stem) is int and 0<=stem<10 and v.ROWS[stem]==y.get('taisuiSihua') and v.STEMS[stem]==y.get('taisuiStemName'))
        pairs[age]=blind.structure(m,by,dx,age,y)
        if v.period(dx,y) is not None: v.variables(v.palace(y,by),v.palace(y,by,'taisuiBranch','taisuiPalace'),r.annual(y,r.v23.STARS),step,1,hist,c)
    for age,(body,y) in ys.items():
        p=pairs[age]; ages=sorted(a for a in pairs if ys[a][1]['dxStep']==y['dxStep'] and pairs[a].reason=='ok'); other=pairs[ages[(ages.index(age)+1)%len(ages)]] if age in ages and len(ages)>1 else None
        wrong=previous.get((age,y['dxStep'])); swapped=blind.Pair('ok',p.groups[::-1],p.maps[::-1],p.landings[::-1]) if p.reason=='ok' else p
        for text in body.values():
            reading=blind.extract(text);require(all(not a[0] for a in reading.atoms))
            for arm,donor in [('masked',p),('swap',swapped),('wrong_year',other),('wrong_chart',wrong)]:
                label=blind.compare(donor,reading)[0] if donor and (arm in ('masked','swap') or donor!=p and p.reason=='ok') else 'unavailable';c[arm+'_'+label]+=1
    for layer,items in [('natal',[(r.rv._natal_topics(rec,probe['natal_key']),None)]),('daxian',dx.values())]:
        for body,lim in items:
            for topic,text in body.items():
                t=Counter();v.evaluate(m,by,layer,topic,text,lim,None,t,frozenset());units=[s for s in re.split('[。；！？\\n]',text) if s.strip()];rand=rng.randrange(32)==0;ex=bool(re.search('除非|例外|除外',text));
                for group in ['all']+(['random'] if rand else [])+(['exception'] if ex else []):
                    pre=layer+'_'+group+'_';c[pre+'segments']+=1;c[pre+'units']+=len(units)
                    for tag,rx in [('if','如果|若|倘'),('necessary','只有|才会'),('except','除非|例外|除外'),('contrast','但是|不过'),('advice','建议|宜|应当'),('modal','容易|可能|往往')]: c[pre+'lex_'+tag]+=sum(bool(re.search(rx,u)) for u in units)
                    for k in ('claims','chart_comparable_claims','bound'):c[pre+k]+=t[layer+'_'+k]
    return slot,{(age,y['dxStep']):pairs[age] for age,(_,y) in ys.items()}


def main():
    require(sys.platform=='linux' and os.environ['GITHUB_REPOSITORY']==v.v25.REPO and os.environ['SHARD']=='01' and os.environ['GITHUB_REF']=='refs/heads/main'); path=Path(os.environ['RUNNER_TEMP'])/'fe26/01.zst';repo,row,_=v.r.old.manifest(v.r.old.HERE/'state/final-edition.json','01');require(repo==v.v25.REPO and path.is_file() and not path.is_symlink() and not (path.stat().st_mode&0o077) and path.stat().st_size==row['target_size'] and v.r.old.digest(path)==row['target_sha256']); seen=set();stream=v.r.lines(path);seq=0
    print('MATH261 '+json.dumps(model()),flush=True)
    for n,role in [(16,'dev'),(16,'review'),(64,'dev'),(64,'review')]:
        c=Counter();prev={}
        for _ in range(n):
            rec=json.loads(next(stream),object_pairs_hook=v.r.old.unique);seq+=1;slot,prev=chart(rec,c,seq,prev);require(slot not in seen);seen.add(slot)
        print('DIAG261 '+json.dumps(dict(last=seq,n=n,role=role,counts=c)),flush=True)
    require(len(seen)==160)

if __name__=='__main__':
    try:main()
    except Exception:sys.exit('FE261_DIAGNOSTIC_FAILED')
