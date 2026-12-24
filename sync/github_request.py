"""GitHub credentials belong on the initial trusted HTTPS request only."""
from urllib.parse import urlsplit
from urllib.request import Request


def github_request(url, *args, **kwargs):
    req = Request(url, *args, **kwargs)
    auth = req.get_header('Authorization')
    if auth:
        req.remove_header('Authorization')
        p = urlsplit(url)
        if p.scheme != 'https' or p.netloc not in ('api.github.com', 'uploads.github.com'):
            raise ValueError('untrusted authenticated request')
        req.add_unredirected_header('Authorization', auth)
    return req
