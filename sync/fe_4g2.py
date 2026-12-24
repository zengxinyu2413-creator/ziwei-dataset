"""FE 4G.2 v1: conservative compositional clause grammar. Private tuples never leave RAM."""
from collections import Counter, defaultdict
from itertools import islice
import json, os, re, sys, time, resource
from pathlib import Path
from fe_4g_audit import HERE, DIMS, digest, manifest, inspect_record, require, rv

# Whole-sentence grammar. Ambiguous coordination, extra clauses and embedded
# negation are abstentions, not affirmative evidence. Object is identity-bearing.
verbs = {'得到':'receive','获得':'receive','遇到':'encounter','遇上':'encounter','出现':'emerge','发生':'occur','增加':'increase','减少':'decrease','改善':'improve','提升':'raise','避免':'avoid','从事':'engage','适合':'suit','有':'possess'}
subjects = {'你':'addressee','您':'addressee','命主':'native','自己':'self','事业':'career','财运':'wealth','夫妻':'couple','父母':'parents','子女':'children'}
mods = {'易':'tendency','容易':'tendency','可能':'possible','会':'will','往往':'often','宜':'advice','能':'ability','可':'can','':'assert'}
han = '[一-鿿]'
clause = re.compile(r'(?:(?:如果|若是|若|当)(?P<cond>'+han+r'{1,32}?)(?:时)?[，,](?:则|就)?)?(?P<who>'+'|'.join(subjects)+r')?(?P<neg>不会|不易|不能|不宜|没有|不)?(?P<mod>容易|可能|往往|会|易|宜|能|可)?(?P<v>'+'|'.join(verbs)+r')(?P<obj>'+han+r'{1,22})(?:[，,]除非(?P<except>'+han+r'{1,32}))?')
unsafe = re.compile('但|除非|否则|然而|而且|并且|或者|如果|不|未|没有|并非|而非')

def condition(s):
    if not s: return ('implicit_section',)
    m=re.fullmatch(r'(?:逢|遇|遇到|见)([一-鿿]{1,12})',s)
    return ('encounter',m[1]) if m else ('literal_guard',s)

def parse(s):
    m=clause.fullmatch(s.strip())
    if not m or unsafe.search(m['obj']) or (m['cond'] and unsafe.search(m['cond'])): return
    n=m['neg'] or ''; modal=m['mod'] or ''
    if n and modal: return
    # No free recovery of elided verbs (e.g. 没有收入 is not 没有+有+收入).
    negmod={'不会':'会','不能':'能','不易':'易','不宜':'宜','不':'','':''}
    if n not in negmod: return
    key=(condition(m['cond']),subjects.get(m['who'],'implicit'),mods[modal or negmod[n]],verbs[m['v']],m['obj'],condition(m['except']) if m['except'] else ())
    return key,int(bool(n))

# v1.1: a predicate can be embedded in an enumerated or coordinated FE
# sentence. Keep both flanks as restrictive context; never promote an embedded
# predicate to an unconditional chart rule. Only the first parsed clause votes.
def scoped(s):
    direct=parse(s)
    if direct: return direct
    parts=re.split(r'[，,；;：:]',s.strip())
    for i,part in enumerate(parts):
        a=parse(part)
        if a:
            key,neg=a
            if len(parts)==1: continue
            return ((('context_bound',tuple(parts[:i]),key[0]),*key[1:-1],('unresolved_scope',tuple(parts[i+1:]),key[-1])),neg)
    # Explicit modal + predicate at the right edge of a subclause. Its left
    # flank is not discarded or interpreted as an established chart fact.
    for i,part in enumerate(parts):
        m=re.search(r'(不会|不能|不宜|不易|容易|可能|往往|会)(得到|获得|遇到|出现|发生|增加|减少|改善|提升|避免|从事|有)([一-鿿]{1,22})$',part)
        if not m or (m.start() and part[m.start()-1] in '不未无非难没否'): continue
        a=parse(m[0]);
        if a:
            key,neg=a
            return ((('context_bound',tuple(parts[:i]),part[:m.start()]),*key[1:-1],('unresolved_scope',tuple(parts[i+1:]))),neg)
    return None

def run(path):
    require(sys.platform=='linux' and os.getenv('GITHUB_ACTIONS')=='true' and os.environ['SHARD']=='00')
    _,row,_=manifest(HERE/'state/final-edition.json','00'); require(path.stat().st_size==row['target_size'] and digest(path)==row['target_sha256'])
    dims=set(json.loads(DIMS.read_text())); seen=set(); start=time.monotonic(); probe=None
    for phase,limit in [('pilot',4),('extension',12)]:
        cells=defaultdict(Counter); templates=defaultdict(set); cards=defaultdict(Counter)
        if phase=='pilot': lines=rv.stream_lines_local(path)
        by_template=defaultdict(dict)
        for line in islice(lines,limit):
            r=json.loads(line); probe=probe or rv.detect_schema(r); slot,_,_=inspect_record(r,probe,dims,'00'); require(slot not in seen); seen.add(slot)
            def sections():
                yield 'natal',0,rv._natal_topics(r,probe['natal_key'])
                for layer,idfield in [('daxian','step'),('liunian','age')]:
                    for _,it in rv._seq_items(r[probe[layer+'_key']])[0]:
                        body,meta=rv._unwrap_step(it); yield layer,meta[idfield],body
            groups=defaultdict(set)
            for layer,period,body in sections():
                for theme,text in body.items():
                    cell=layer+':'+theme; c=cells[cell]; c['segments']+=1; hit=False
                    require(isinstance(text,str));
                    for s in re.split(r'[。！？!?\n]+',text):
                        if not s.strip(): continue
                        c['units']+=1; prop=scoped(s)
                        if prop is None: continue
                        hit=True; key,neg=prop; c['parsed']+=1; c['negated']+=neg; c['context_bound']+=key[0][0]=='context_bound'; c['conditional']+=key[0][0] not in ('implicit_section','context_bound'); c['exception']+=bool(key[-1]) and key[-1][0]!='unresolved_scope'; templates[cell].add(prop); groups[cell,period,key].add(neg)
                    c['covered_segments']+=hit
            for (cell,period,key),signs in groups.items():
                label='mixed' if len(signs)>1 else ('negated_only' if 1 in signs else 'affirmed_only'); cells[cell][label]+=1
                cards[cell,key[3],key[2]][label]+=1
                by_template[cell,period,key][slot]=label
        # Output one anonymous candidate per cell, prioritising reversals. Scope
        # is exact period, not three-layer pooling. Silence is not refutation.
        for cell in sorted(cells):
            opts=[(Counter(v.values()),k) for k,v in by_template.items() if k[0]==cell]
            if not opts: continue
            tally,(_,period,key)=max(opts,key=lambda x:(x[0]['mixed']+x[0]['negated_only'],sum(x[0].values())))
            print('REVISION',cell,period,key[0][0],key[1],key[2],key[3],int(bool(key[-1])),json.dumps(dict(tally,unobserved=limit-sum(tally.values()))),'REVIEW_ONLY')
        require(len(seen)==(4 if phase=='pilot' else 16) and len(cells)==39)
        print('PHASE',phase,'charts',limit,'shard_population',8640,flush=True)
        for cell,c in sorted(cells.items()): print('CELL',cell,json.dumps(dict(c,distinct_signed_templates=len(templates[cell])),sort_keys=True))
        for k,v in sorted(cards.items()): print('CARD_FAMILY',*k,json.dumps(v,sort_keys=True))
        print('TOTAL',phase,json.dumps(dict(sum(cells.values(),Counter())),sort_keys=True),flush=True)
        require(all(sum(c['parsed'] for k,c in cells.items() if k.startswith(layer+':'))>0 for layer in ('natal','daxian','liunian')) and time.monotonic()-start<300 and resource.getrusage(resource.RUSAGE_SELF).ru_maxrss<1000000)

if __name__=='__main__':
    try: run(Path(sys.argv[1]))
    except Exception: sys.exit('FE_4G2_GATE_FAILED')
