import json
from urllib.parse import parse_qs, urlparse

import requests


class FakeSession(requests.Session):
    """Session that hands prepared requests to a handler instead of sending them."""

    def __init__(self, handler):
        super().__init__()
        self._handler = handler

    def request(self, method, url, **kwargs):
        timeout = kwargs.pop("timeout", None)
        allow_redirects = kwargs.pop("allow_redirects", None)
        prepared = requests.Request(method, url, **kwargs).prepare()
        prepared.timeout = timeout
        prepared.allow_redirects = allow_redirects
        return self._handler(prepared)


def make_response(status=200, json_body=None, text="", url="https://test/"):
    response = requests.Response()
    response.status_code = status
    response.url = url
    response.encoding = "utf-8"
    if json_body is not None:
        response._content = json.dumps(json_body).encode("utf-8")
        response.headers["Content-Type"] = "application/json"
    else:
        response._content = text.encode("utf-8")
    return response


def path_of(request):
    return urlparse(request.url).path


def query_of(request, name):
    values = parse_qs(urlparse(request.url).query).get(name)
    return values[0] if values else None


def json_body(request):
    return json.loads(request.body)
