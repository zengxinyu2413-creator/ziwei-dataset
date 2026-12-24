"""Issue a shard receipt only after checking the runner's measured evidence."""
import json
import os
from pathlib import Path
from bench_remote_range import require_report


def accept(env):
    asset, shard, tag = (env[k] for k in ('ASSET', 'SHARD', 'QUERY_TAG'))
    n = int(env['SAMPLE_N'])
    tmp = Path(env['RUNNER_TEMP'])
    load = lambda p: json.loads(p.read_text())
    structure = load(tmp / 'structure.json')
    draft = load(tmp / 'stage6.json')
    bench = Path('sync/bench')
    probe = load(bench / f'range_probe_{asset}.json')
    report = load(bench / f'bench_remote_{asset}.json')
    rid = int(env['QUERY_RELEASE_ID'])
    if not (tag == f"query-full-{shard}-{env['GITHUB_SHA'][:12]}" and
            draft['tag'] == report['tag'] == tag and draft['status'] == 'DRAFT_OK' and
            draft['release_id'] == report['release_id'] == rid and rid > 0 and
            structure['structure_ok'] is True and structure['shard'] == shard and
            structure['asset'] == asset and structure['segments_per_chart'] == 1729 and
            structure['segments'] == 8640 * 1729 and structure['index_unique_keys_match'] is True and
            structure['index']['first_frame_zero_offset_ok'] is True and
            structure['charts'] == structure['unique_keys'] == structure['index']['unique_keys'] == 8640 and
            probe['asset'] == asset.split('.')[0] + '.query.v1.pack' and probe['status'] == 206 and
            probe['range_supported'] is True and probe['bytes_read'] == 1024 and
            report['sample_n'] == n and n >= (100 if shard == '00' else 10 if shard in ('01','59') else 5)):
        raise ValueError('shard evidence mismatch')
    require_report(report, asset, 8640, n)
    print(f'FULL_VERIFIED shard={shard} keys=8640 segments/chart=1729 first={n} repeat={n} draft={rid}')


if __name__ == '__main__':
    accept(os.environ)
