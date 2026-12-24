"""4E.3: GET pinned, completed producer outputs; no discovery or recovery writes."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

from fe_4g_audit import HERE, manifest, require
from fe_4g_fetch import API, CDN, get

REPO = 'zengxinyu2413-creator/ziwei-dataset'
BASE = '/repos/' + REPO
SHA = '88ae5e1883616e34885d54123ae50ecea8f9ff7c'
BATCH_SHA = '8368f2c808fd66a39b0512e67e02d71f6454a42328d742cf11730f4d9ff08cf7'


def batch():
    data = (HERE/'state/query_4e3_batch.json').read_bytes()
    require(hashlib.sha256(data).hexdigest() == BATCH_SHA)
    return json.loads(data)


VERIFIER = 'ada924c2a3f1d3f44412e93aa8f05d49416a3f3ae695734053b2ff11cc67b51f'


def ready(shard, job):
    require((job['id'], job['name']) == (batch()[shard]['job'], f'rest ({shard}) / full') and job['head_sha'] == SHA
            and job['run_id'] == 51483568488 and job['run_attempt'] == 1
            and job['status'] == 'completed' and job['conclusion'] == 'success')


def metadata(endpoint, auth):
    with get(API, BASE + endpoint, auth) as r:
        require(r.status == 200)
        data = r.read((2 << 20) + 1)
        require(len(data) <= 2 << 20)
        return json.loads(data)


def bind(receipt, live):
    require(live['draft'] is True and live['id'] == receipt['id']
            and live['tag_name'] == receipt['tag_name'])
    keys = ('id', 'name', 'state', 'size', 'digest')
    def rows(assets):
        return sorted(tuple(a[k] for k in keys) for a in assets)
    require(rows(live['assets']) == rows(receipt['assets']))


def copy_verified(response, path, asset):
    require(response.status == 200)
    h = hashlib.sha256()
    count = 0
    with path.open('xb') as f:
        while chunk := response.read(1 << 20):
            count += len(chunk)
            require(count <= asset['size'])
            h.update(chunk)
            f.write(chunk)
    require(count == asset['size'] and 'sha256:' + h.hexdigest() == asset['digest'])


def download(asset, path, auth):
    url = BASE + '/releases/assets/' + str(asset['id'])
    with get(API, url, {**auth, 'Accept': 'application/octet-stream'}) as r:
        if r.status == 200:
            return copy_verified(r, path, asset)
        require(r.status in (302, 307))
        u = urlsplit(r.getheader('Location'))
        require(u.scheme == 'https' and u.netloc in CDN and not u.fragment)
    with get(u.netloc, u.path + '?' + u.query, {}) as r:
        copy_verified(r, path, asset)


def audit(shard, root):
    verifier = HERE/'verify_full_shard.py'
    require(hashlib.sha256(verifier.read_bytes()).hexdigest() == VERIFIER)
    auth = {'Authorization': 'Bearer ' + os.environ['GH_TOKEN']}
    frozen = batch()[shard]
    ready(shard, metadata('/actions/jobs/' + str(frozen['job']), auth))
    repo, row, _ = manifest(HERE/'state/final-edition.json', shard)
    require(repo == REPO)
    name = row['filename']
    stem = name.split('.')[0]
    receipt = frozen['draft']
    require(receipt['tag_name'] == f'query-full-{shard}-{SHA[:12]}')
    def release(release_id):
        endpoint = '/releases/' + str(release_id)
        live = metadata(endpoint, auth)
        assets = metadata(endpoint + '/assets?per_page=100', auth)
        require(isinstance(assets, list) and len(assets) < 100)  # fail closed on overflow
        return {**live, 'assets': assets}
    bind(receipt, release(receipt['id']))
    src = release(488800568)
    require(src['draft'] is True and src['id'] == 488800568 and src['tag_name'] == 'final-edition-original')
    source, = [a for a in src['assets'] if a['id'] == row['target_asset_id']]
    require(all(source[k] == v for k, v in frozen['source'].items()) and
            source['name'] == name and source['size'] == row['target_size'] and
            source['state'] == 'uploaded' and source['digest'] == 'sha256:' + row['source_sha256'])
    with tempfile.TemporaryDirectory(dir=root, prefix='shard-') as scratch:
        d = Path(scratch)
        for filename in [stem + '.query.v1.pack', 'query_index_' + stem + '.jsonl']:
            asset, = [a for a in receipt['assets'] if a['name'] == filename and a['state'] == 'uploaded']
            download(asset, d/filename, auth)
        download(source, d/name, auth)
        subprocess.run([sys.executable, '-B', verifier, '--asset', name, '--shard', shard,
                        '--src', d/name, '--pack-dir', d, '--out', d/'verified.json'], check=True,
                       env={'PATH': os.defpath}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print('VERIFIED shard=' + shard, flush=True)


if __name__ == '__main__':
    try:
        require(sys.platform == 'linux' and os.environ['GITHUB_ACTIONS'] == 'true'
                and os.environ['GITHUB_REPOSITORY'] == REPO and os.environ['RUNNER_ENVIRONMENT'] == 'github-hosted')
        shard = sys.argv[1]
        require(shard in batch())
        audit(shard, Path(os.environ['RUNNER_TEMP'])/'query-4e3')
    except Exception:
        sys.exit('AUDIT_NOT_VERIFIED (gate, read or verifier failure; no data emitted)')
