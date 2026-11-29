"""
Browser-facing hardening that applies with or without the login:

- Cross-site form posts are refused (CSRF). The login's SameSite=Lax cookie
  only protects when the login is on; without it, any web page you visit
  could submit PodVault's forms. Modern browsers say where a request came
  from in `Sec-Fetch-Site`; older ones are checked through `Origin`.
  Requests with neither header (curl, scripts) are not browsers and pass.
- Every response gets `X-Frame-Options: DENY` (no framing → no clickjacking)
  and `X-Content-Type-Options: nosniff`.

shortcut: this is a header check, not a CSRF token, and it does nothing
against DNS rebinding; see ROADMAP.md "Pending: definitive CSRF/login fix".
"""

from urllib.parse import urlsplit

from podvault.web.auth import _header

_SAFE_METHODS = ('GET', 'HEAD', 'OPTIONS')
_SECURITY_HEADERS = [(b'x-frame-options', b'DENY'), (b'x-content-type-options', b'nosniff')]


def is_cross_site(scope) -> bool:
    """Whether a browser sent this request from another site (or another app on this host)."""
    fetch_site = _header(scope, b'sec-fetch-site')
    if fetch_site:
        # 'none' = typed in the address bar / bookmark; 'same-site' still includes other ports on this host
        return fetch_site not in ('same-origin', 'none')
    origin = _header(scope, b'origin')
    if origin:
        return origin == 'null' or urlsplit(origin).netloc != _header(scope, b'host')
    return False


class SecurityMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message):
            if message['type'] == 'http.response.start':
                present = {key.lower() for key, _ in message.get('headers', [])}
                message['headers'] = list(message.get('headers', [])) + [
                    header for header in _SECURITY_HEADERS if header[0] not in present
                ]
            await send(message)

        if scope.get('method') not in _SAFE_METHODS and is_cross_site(scope):
            body = b'Blocked: this request came from another website.\n'
            await send_with_headers({'type': 'http.response.start', 'status': 403, 'headers': [
                (b'content-type', b'text/plain; charset=utf-8'), (b'content-length', str(len(body)).encode()),
            ]})
            await send({'type': 'http.response.body', 'body': body})
            return

        await self.app(scope, receive, send_with_headers)
