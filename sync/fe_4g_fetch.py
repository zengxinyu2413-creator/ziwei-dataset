"""One authenticated API origin; one optional credential-free CDN hop; no fallback."""
from contextlib import contextmanager
from http.client import HTTPSConnection
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit

from fe_4g_audit import HERE, manifest, require

API = 'api.github.com'
CDN = {'release-assets.githubusercontent.com', 'objects.githubusercontent.com'}


@contextmanager
def get(host, target, headers):
    conn = HTTPSConnection(host, timeout=120)
    try:
        conn.request('GET', target, headers={'User-Agent':'fe-4g', **headers})
        yield conn.getresponse()
    finally:
        conn.close()


def copy(response, path, size):
    require(response.status == 200)
    n = 0
    with path.open('xb') as f:
        while chunk := response.read(1 << 20):
            n += len(chunk)
            require(n <= size)
            f.write(chunk)
    require(n == size)


def fetch(path):
    require(sys.platform == 'linux' and os.environ.get('GITHUB_ACTIONS') == 'true'
            and path.resolve().is_relative_to(Path(os.environ['RUNNER_TEMP']).resolve()))
    repo, row, _ = manifest(HERE/'state/final-edition.json','00')
    require(repo == os.environ['GITHUB_REPOSITORY'])
    base = '/repos/'+repo+'/releases/'
    auth = {'Authorization':'Bearer '+os.environ['GH_TOKEN']}
    with get(API,base+'488800568/assets?per_page=100',auth) as r:
        require(r.status == 200 and 'rel="next"' not in (r.getheader('Link') or ''))
        assets=json.loads(r.read(1<<20))
    asset, = [a for a in assets if a['id']==row['target_asset_id']]
    require(asset['name']==row['filename'] and asset['size']==row['target_size'] and asset['state']=='uploaded')
    with get(API,base+'assets/'+str(asset['id']),{**auth,'Accept':'application/octet-stream'}) as r:
        if r.status == 200:
            return copy(r,path,asset['size'])
        require(r.status in (302,307))
        u = urlsplit(r.getheader('Location'))
        require(u.scheme=='https' and u.netloc in CDN and not u.fragment)
    with get(u.netloc,u.path+'?'+u.query,{}) as r:
        copy(r,path,asset['size'])


if __name__=='__main__':
    try:
        fetch(Path(sys.argv[1]))
    except Exception:
        sys.exit('FE_4G_FETCH_FAILED')
