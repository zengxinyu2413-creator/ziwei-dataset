"""Private on-runner grouping. Never return a text, digest, slot or SQL exception."""
from collections import Counter
from contextlib import contextmanager, closing
from pathlib import Path
import re
import sqlite3
import tempfile

# Closed vocabulary; a hit counts a segment once per class, not a finding.
RISKS = {'absolute': ('必然', '必定', '一定'), 'health': ('患病', '手术'),
         'loss': ('破财', '纠纷'), 'attribution': ('倪师', '天纪')}
BORROW = re.compile('借对宫|借星')
NEG = re.compile('不|未|无|非|莫')
DEGREE = re.compile('可能|倾向|容易|必定|一定|必然')
# Only replace a labelled numeric slot. In particular never erase qualifiers,
# polarity, percentages, stars, or unlabelled numbers. Exact text stays separate.
SLOT = re.compile(r'(?<=虚岁)[0-9]+')
DB_BYTES = 512 << 20


@contextmanager
def private_groups(parent, limit=DB_BYTES):
    with tempfile.TemporaryDirectory(dir=parent) as tmp, closing(sqlite3.connect(Path(tmp)/'groups')) as db:
        db.execute('pragma page_size=4096')
        db.execute('pragma max_page_count=%d' % (limit//4096))
        db.execute('pragma journal_mode=off')  # disposable; never resume a partial scan
        db.execute('pragma temp_store=memory')
        db.execute('pragma cache_size=-4096')
        db.execute('create table g(layer,topic,stratum,kind,body,n integer, primary key(layer,topic,stratum,kind,body)) without rowid')
        yield Groups(db)


class Groups:
    def __init__(self, db):
        self.db = db
        self.risks = Counter()
        self.scanned = Counter()

    def add(self, layer, topic, text, outcome):
        self.scanned[layer] += 1
        for code, words in RISKS.items():
            if any(w in text for w in words):
                self.risks[layer, code] += 1
        # Support stratum: never group an unknown/conflicted chart as support.
        # Only the relevant theme with actual lexical evidence enters this table.
        if outcome != 'support' or (layer, topic) != ('natal','love') or not BORROW.search(text):
            return
        stratum = ('negation_present' if NEG.search(text) else 'no_negation_marker') + ('+degree' if DEGREE.search(text) else '')
        for kind, value in [('exact',text),('template',SLOT.sub('<age>',text))]:
            self.db.execute('insert into g values(?,?,?,?,?,1) on conflict do update set n=n+1',
                            (layer,topic,stratum,kind,value))

    def report(self):
        rows = self.db.execute('select layer,topic,stratum,kind,count(*),sum(n),max(n) from g group by layer,topic,stratum,kind')
        return dict(segments=dict(self.scanned), risk_segments={l:{k:self.risks[l,k] for k in RISKS} for l in self.scanned},
                    support_groups=[dict(layer=l,topic=t,stratum=s,kind=k,unique=u,observations=n,largest=m) for l,t,s,k,u,n,m in rows])
