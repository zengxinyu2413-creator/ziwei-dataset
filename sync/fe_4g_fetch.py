"""Pinned target only. No automatic redirects, alternate credential or source."""
from contextlib import contextmanager
from http.client import HTTPSConnection
import json
import os
from pathlib import Path
import sys
import time
from urllib.parse import urlsplit

from fe_4g_audit import HERE, manifest, require
from fe_4g_status import Progress

API = 'api.github.com'
CDN = {'release-assets.githubusercontent.com', 'objects.githubusercontent.com'}


@contextmanager
def get(host, target, headers):
    require(host == API or (host in CDN and not headers))
    require(target.startswith('/') and not target.startswith('//'))
    conn = HTTPSConnection(host, timeout=120)
    try:
        conn.request('GET', target, headers={'User-Agent':'fe-4g', **headers})
        yield conn.getresponse()
    finally:
        conn.close()


def copy(response, path, size, progress, deadline):
    require(response.status == 200)
    progress.stage = 'FETCH_BYTES'
    with path.open('xb') as f:
        while chunk := response.read(1 << 20):
            progress.bytes += len(chunk)
            require(progress.bytes <= size and time.monotonic() < deadline)
            f.write(chunk)
    require(progress.bytes == size)


def fetch(path, progress=None):
    progress = progress or Progress('FETCH_ENV')
    deadline = time.monotonic()+600
    require(sys.platform == 'linux' and os.environ.get('GITHUB_ACTIONS') == 'true'
            and path.resolve().is_relative_to(Path(os.environ['RUNNER_TEMP']).resolve()))
    progress.stage = 'FETCH_MANIFEST'
    repo, row, _ = manifest(HERE/'state/final-edition.json',os.environ['SHARD'])
    require(repo == os.environ['GITHUB_REPOSITORY'])
    base = '/repos/'+repo+'/releases/'
    auth = {'Authorization':'Bearer '+os.environ['GH_TOKEN']}
    progress.stage = 'FETCH_ASSET_LIST'
    with get(API,base+'488800568/assets?per_page=100',auth) as r:
        progress.http = r.status
        require(r.status == 200 and 'rel="next"' not in (r.getheader('Link') or ''))
        data = r.read((1<<20)+1)
        require(len(data)<=1<<20)
        assets=json.loads(data)
    progress.stage = 'FETCH_BINDING'
    asset, = [a for a in assets if a['id']==row['target_asset_id']]
    require(asset['name']==row['filename'] and asset['size']==row['target_size'] and asset['state']=='uploaded')
    progress.stage, progress.http = 'FETCH_API', 0
    with get(API,base+'assets/'+str(asset['id']),{**auth,'Accept':'application/octet-stream'}) as r:
        progress.http = r.status
        if r.status == 200:
            return copy(r,path,asset['size'],progress,deadline)
        require(r.status in (302,307))
        progress.stage = 'FETCH_REDIRECT'
        u = urlsplit(r.getheader('Location'))
        require(u.scheme=='https' and u.netloc in CDN and not u.fragment)
    progress.stage, progress.http = 'FETCH_CDN', 0
    with get(u.netloc,u.path+'?'+u.query,{}) as r:
        progress.http = r.status
        copy(r,path,asset['size'],progress,deadline)


if __name__=='__main__':
    progress = Progress('FETCH_ENV')
    try:
        fetch(Path(sys.argv[1]),progress)
    except Exception:
        sys.exit(progress.message())
    print('FE_4G_FETCH_OK bytes_read='+str(progress.bytes))
