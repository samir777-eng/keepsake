from .store import load


def handler(req):
    return load(req)
