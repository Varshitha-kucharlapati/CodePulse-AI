import logging
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from urllib.parse import urljoin

import httpx

API = "https://api.github.com"
API_VERSION = "2022-11-28"
MAX_JSON = 8 * 1024 * 1024
MAX_ARTIFACT = 12 * 1024 * 1024
ALLOWED_ARTIFACT_SUFFIXES = (
    ".blob.core.windows.net",
    ".actions.githubusercontent.com",
    ".githubusercontent.com",
)


class GitHubError(Exception):
    def __init__(self, code: str, status: int | None = None, retry_after: int | None = None):
        super().__init__(code)
        self.code = code
        self.status = status
        self.retry_after = retry_after


@dataclass(frozen=True)
class CachedPage:
    etag: str
    data: bytes
    next_url: str | None


class PageCache:
    def __init__(self, limit: int = 128):
        self.pages: OrderedDict[tuple, CachedPage] = OrderedDict()
        self.lock = threading.Lock()
        self.limit = limit

    def get(self, key):
        with self.lock:
            value = self.pages.get(key)
            if value is not None:
                self.pages.move_to_end(key)
            return value

    def put(self, key, value):
        if len(value.data) > 256 * 1024:
            return
        with self.lock:
            self.pages[key] = value
            self.pages.move_to_end(key)
            while len(self.pages) > self.limit:
                self.pages.popitem(last=False)


CACHE = PageCache()


class GitHubClient:
    def __init__(
        self, http: httpx.Client, namespace: tuple, *, token=None, budget=120, sleep=time.sleep
    ):
        self.http = http
        self.namespace = namespace
        self.token = token
        self.budget = budget
        self.sleep = sleep
        self.requests = 0
        self.cache_hits = 0
        self.blocked = None
        self.deadline = time.monotonic() + 75

    @staticmethod
    def api_url(path):
        url = httpx.URL(urljoin(API + "/", str(path)))
        if (
            url.scheme != "https"
            or url.host != "api.github.com"
            or url.port not in (None, 443)
            or url.userinfo
        ):
            raise GitHubError("unsafe_api_redirect")
        return url

    @staticmethod
    def read(response, limit):
        if response.headers.get("content-encoding", "identity").lower() != "identity":
            raise GitHubError("unsupported_content_encoding")
        data = bytearray()
        for chunk in response.iter_bytes(chunk_size=65536):
            if len(data) + len(chunk) > limit:
                raise GitHubError("response_too_large")
            data.extend(chunk)
        return bytes(data)

    @staticmethod
    def delay(headers):
        retry = headers.get("retry-after", "")
        reset = headers.get("x-ratelimit-reset", "")
        if retry.isdigit():
            return max(1, int(retry))
        if headers.get("x-ratelimit-remaining") == "0" and reset.isdigit():
            return max(1, int(reset) - int(time.time()) + 1)
        return 60

    def spend(self):
        if self.blocked:
            raise self.blocked
        if self.requests >= self.budget:
            raise GitHubError("request_budget")
        if time.monotonic() >= self.deadline:
            raise GitHubError("time_budget")
        self.requests += 1

    def request(self, method, path, *, params=None, payload=None, cache=True, redirect=False):
        url = self.api_url(path)
        if params:
            url = url.copy_merge_params(params)
        original = (self.namespace, str(url))
        cached = CACHE.get(original) if cache and method == "GET" and not redirect else None
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": API_VERSION}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if cached:
            headers["If-None-Match"] = cached.etag
        attempts, redirects = 0, 0
        while True:
            self.spend()
            try:
                with self.http.stream(
                    method, url, headers=headers, json=payload, follow_redirects=False
                ) as response:
                    status = response.status_code
                    if status == 304 and cached:
                        self.cache_hits += 1
                        return httpx.Response(200, content=cached.data).json(), cached.next_url
                    if status in (301, 302, 303, 307, 308):
                        location = response.headers.get("location")
                        if redirect and location:
                            return location, None
                        if method != "GET" or not location or redirects >= 3:
                            raise GitHubError("unexpected_redirect", status)
                        url = self.api_url(url.join(location))
                        redirects += 1
                        continue
                    if 200 <= status < 300:
                        body = self.read(response, MAX_JSON)
                        next_url = response.links.get("next", {}).get("url")
                        if next_url:
                            next_url = str(self.api_url(url.join(next_url)))
                        etag = response.headers.get("etag")
                        if cache and method == "GET" and etag:
                            CACHE.put(original, CachedPage(etag, body, next_url))
                        return httpx.Response(200, content=body).json(), next_url
                    limited = status == 429 or (
                        status == 403
                        and (
                            "retry-after" in response.headers
                            or response.headers.get("x-ratelimit-remaining") == "0"
                            or b"rate limit" in self.read(response, 16384).lower()
                        )
                    )
                    if limited:
                        wait = self.delay(response.headers)
                        failure = GitHubError("rate_limited", status, wait)
                    elif status in (500, 502, 503, 504):
                        wait = 2**attempts
                        failure = GitHubError("temporary_upstream", status)
                    else:
                        raise GitHubError("unavailable", status)
            except (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError):
                wait = 2**attempts
                failure = GitHubError("temporary_upstream")
            except ValueError:
                raise GitHubError("invalid_upstream_response") from None
            if attempts >= 2 or wait > 3 or method != "GET":
                if failure.code == "rate_limited":
                    self.blocked = failure
                raise failure
            attempts += 1
            self.sleep(wait)

    def get(self, path, **params):
        return self.request("GET", path, params=params)[0]

    def pages(self, path, *, key=None, **params):
        url = path
        options = {"per_page": 100, **params}
        visited = set()
        while url:
            absolute = self.api_url(url)
            if options:
                absolute = absolute.copy_merge_params(options)
            if absolute in visited:
                raise GitHubError("pagination_cycle")
            visited.add(absolute)
            payload, url = self.request("GET", absolute)
            options = {}
            items = payload
            if key is not None:
                items = payload.get(key) if isinstance(payload, dict) else None
            if not isinstance(items, list):
                raise GitHubError("invalid_upstream_response")
            yield from items

    def artifact(self, path):
        destination, _ = self.request("GET", path, cache=False, redirect=True)
        if not isinstance(destination, str):
            raise GitHubError("invalid_artifact_redirect")
        try:
            url = httpx.URL(destination)
        except httpx.InvalidURL:
            raise GitHubError("unsafe_artifact_redirect") from None
        if (
            url.scheme != "https"
            or not url.host.endswith(ALLOWED_ARTIFACT_SUFFIXES)
            or url.port not in (None, 443)
            or url.userinfo
        ):
            raise GitHubError("unsafe_artifact_redirect")
        self.spend()
        request = self.http.build_request("GET", url)
        for name in ("authorization", "cookie", "proxy-authorization"):
            request.headers.pop(name, None)
        try:
            response = self.http.send(request, stream=True, auth=None, follow_redirects=False)
            try:
                if response.status_code != 200:
                    raise GitHubError("artifact_unavailable", response.status_code)
                return self.read(response, MAX_ARTIFACT)
            finally:
                response.close()
        except (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError):
            raise GitHubError("artifact_unavailable") from None


def make_http():
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    return httpx.Client(
        timeout=httpx.Timeout(12.0, connect=5.0),
        trust_env=False,
        headers={
            "User-Agent": "CodePulse-AI",
            "Accept-Encoding": "identity",
        },
    )
