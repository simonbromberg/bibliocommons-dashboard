import json
import urllib.request
import urllib.error
import urllib.parse
import http.cookiejar
from email.message import Message


class Response:
    def __init__(self, status, headers, body, url):
        self.status_code = status
        self.headers = headers
        self.content = body
        self.url = url

        msg = Message()
        msg["content-type"] = headers.get("Content-Type", "text/plain")
        charset = msg.get_content_charset() or "utf-8"
        self.text = body.decode(charset, errors="replace")

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(
                f"HTTP {self.status_code} for {self.url}: {self.text[:300]}"
            )

    def json(self):
        return json.loads(self.text)


class CookieStore:
    def __init__(self):
        self.jar = http.cookiejar.CookieJar()

    def clear(self):
        self.jar.clear()


class HTTPClient:
    def __init__(self, headers=None, follow_redirects=True, timeout=30):
        self.headers = headers or {}
        self.timeout = timeout
        self.cookies = CookieStore()

        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.cookies.jar)
        )

    def request(self, method, url, params=None, data=None, json=None,
                headers=None):
        if params:
            query = urllib.parse.urlencode(params, doseq=True)
            url += ("&" if "?" in url else "?") + query

        request_headers = dict(self.headers)
        request_headers.update(headers or {})

        body = None

        if json is not None:
            body = __import__("json").dumps(json).encode("utf-8")
            if not any(k.lower() == "content-type" for k in request_headers):
                request_headers["Content-Type"] = "application/json"

        elif data is not None:
            body = urllib.parse.urlencode(data).encode("utf-8")
            if not any(k.lower() == "content-type" for k in request_headers):
                request_headers["Content-Type"] = (
                    "application/x-www-form-urlencoded"
                )

        req = urllib.request.Request(
            url,
            data=body,
            headers=request_headers,
            method=method.upper()
        )

        try:
            with self.opener.open(req, timeout=self.timeout) as r:
                return Response(
                    r.status, r.headers, r.read(), r.url
                )
        except urllib.error.HTTPError as e:
            return Response(
                e.code, e.headers, e.read(), e.url
            )

    def get(self, url, params=None, headers=None):
        return self.request("GET", url, params=params, headers=headers)

    def post(self, url, params=None, data=None, headers=None):
        return self.request(
            "POST", url, params=params, data=data, headers=headers
        )
