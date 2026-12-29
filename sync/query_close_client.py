"""Single synthetic lookup, fresh read-only client, no payload on stdout."""
import hashlib
from http.client import HTTPSConnection
import json
import os
import secrets
import sys
from urllib.parse import urlsplit
import zstandard
from query_reaudit import API, BASE, CDN, batch, require
from query_chart import _extract_chart_key_from_record


def read(asset, span=None):
    host = API
    path = BASE + '/releases/assets/' + str(asset['id'])
    size = asset['size']
    first, last = span or (0, size - 1)
    length = last - first + 1
    require(0 <= first <= last < size and 0 < length <= 8 << 20)
    for hop in range(2):
        headers = {'User-Agent': 'query-client', 'Accept': 'application/octet-stream'}
        if hop == 0:
            headers['Authorization'] = 'Bearer ' + os.environ['GH_TOKEN']
        if span:
            headers['Range'] = f'bytes={first}-{last}'
        conn = HTTPSConnection(host, timeout=60)
        try:
            conn.request('GET', path, headers=headers)
            r = conn.getresponse()
            if not hop and r.status in (302, 307):
                u = urlsplit(r.getheader('Location')); require(u.scheme == 'https' and u.netloc in CDN and not u.fragment)
                host, path = u.netloc, u.path + '?' + u.query
                continue
            if r.status != (206 if span else 200):
                sys.exit(f'CLIENT_NOT_VERIFIED mode=contents-read stage={"frame" if span else "index"} http={r.status} body_read=0')
            require(int(r.getheader('Content-Length')) == length)
            if span:
                require(r.getheader('Content-Range') == f'bytes {first}-{last}/{size}')
            data = r.read(length+1); require(len(data) == length)
            return data
        finally:
            conn.close()
    raise ValueError()


def main():
    # Frozen shard + first row of its digest-pinned index: reproducible synthetic selector.
    assets = batch()['30']['draft']['assets']
    idx, = [a for a in assets if a['name'].endswith('.jsonl')]
    data = read(idx); sha = lambda b: hashlib.sha256(b).hexdigest()
    require('sha256:'+sha(data) == idx['digest'])
    rows = [json.loads(line) for line in data.splitlines()]; require(len(rows)==8640)
    by_key = {r['chart_key']: r for r in rows}
    require(len(by_key) == len(rows))
    for key in (rows[0]['chart_key'], secrets.choice(rows[1:])['chart_key']):
        row = by_key[key]
        pack, = [a for a in assets if a['name']==row['pack_name']]
        start, n = row['offset'], row['compressed_length']; frame = read(pack, (start,start+n-1))
        require(sha(frame)==row['compressed_sha256'])
        require(0 < row['uncompressed_length'] <= 8 << 20)
        require(zstandard.frame_content_size(frame) in (-1, zstandard.CONTENTSIZE_UNKNOWN, row['uncompressed_length']))
        raw = zstandard.ZstdDecompressor().decompress(frame, max_output_size=row['uncompressed_length'], allow_extra_data=False)
        require(len(raw)==row['uncompressed_length'] and sha(raw)==row['record_sha256'] and _extract_chart_key_from_record(json.loads(raw))==key)
    print(f'CLIENT_VERIFIED mode=contents-read samples=2 ranges=2 http=206 index_bytes={len(data)}')


if __name__ == '__main__':
    try:
        main()
    except Exception:
        sys.exit('CLIENT_NOT_VERIFIED validation or transport failure')
