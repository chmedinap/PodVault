"""
Browser-facing hardening that applies with or without the login:

- Cross-site form posts are refused (CSRF). The login's SameSite=Lax cookie
  only protects when the login is on; without it, any web page you visit
  could submit PodVault's forms. Modern browsers say where a request came
  from in `Sec-Fetch-Site`; older ones are checked through `Origin`.
  Requests with neither header (curl, scripts) are not browsers and pass.
- Every response gets `X-Frame-Options: DENY` (no framing → no clickjacking)
  and `X-Content-Type-Options: nosniff`.
- Content-Security-Policy: scripts run only if they carry this response's
  nonce (templates use `csp_nonce()`), so a script injected into a page
  (an XSS, or a proxy such as Cloudflare adding its own) doesn't run.
  Styles may be inline (style="" is everywhere); covers come from any
  http(s) host, as feeds point to them; everything else is same-origin.
- Requests for a host name PodVault doesn't answer to are refused (DNS
  rebinding: an attacker's domain re-resolved to your PodVault would make
  its page "same-origin" and pass the cross-site check). Rebinding needs a
  public domain name, so IP addresses and local-only names always pass;
  anything else must be in PODVAULT_ALLOWED_HOSTS or PODVAULT_BASE_URL.

- CSRF tokens: every browser gets a signed random token in an HttpOnly,
  SameSite=Lax cookie (the middleware below issues it), templates put the
  same value in each form (`csrf_field()`) and in a <meta> tag for fetch()
  (`X-CSRF-Token` header), and `csrf_protect` (an app-wide dependency)
  refuses a browser's non-GET request unless both match and the signature
  is ours. Scripts and curl (no cookie, no browser headers) aren't subject
  to CSRF and don't need a token. This covers what the header checks
  can't: plain-HTTP LAN addresses, where browsers don't send Sec-Fetch-Site.
"""

import hashlib
import hmac
import ipaddress
import re
import secrets
from urllib.parse import urlsplit

from fastapi import Request

from podvault import config
from podvault.web.auth import _from_browser, _header, scope_is_https

# Names that never resolve on the public internet, so an attacker can't own them for DNS rebinding
_LOCAL_SUFFIXES = ('.local', '.lan', '.home.arpa', '.internal', '.localhost')

_SAFE_METHODS = ('GET', 'HEAD', 'OPTIONS')
_SECURITY_HEADERS = [(b'x-frame-options', b'DENY'), (b'x-content-type-options', b'nosniff')]
# FastAPI's own API pages load Swagger/ReDoc from a CDN; they hold no data, so they keep working without the CSP
_CSP_EXEMPT_PATHS = ('/docs', '/docs/oauth2-redirect', '/redoc')


def content_security_policy(nonce: str) -> str:
    return (f"default-src 'self'; script-src 'nonce-{nonce}'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' https: http: data:; media-src 'self'; font-src 'self'; connect-src 'self'; "
            "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")


# Demo: audio plays in the web player only; the own feeds' audio would make the demo a podcast host
_DEMO_REFUSED_PATH = re.compile(r'^/podcasts/[^/]+/feed/audio/?$')
_DEMO_REFUSAL = (b'This is a read-only demo of PodVault: nothing can be changed here.\n'
                 b'Install your own to try it for real: https://podvault.dev\n')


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


def host_allowed(host_header: str) -> bool:
    """Whether PodVault should answer a request sent to `host_header` (the Host header, port included or not)."""
    if not host_header or '*' in config.ALLOWED_HOSTS:
        return True  # no Host header: not a browser (rebinding always sends one)
    try:
        host = (urlsplit('//' + host_header).hostname or '').rstrip('.')  # lowercases, drops port and [ ]
    except ValueError:
        return False
    if not host:
        return False
    try:
        ipaddress.ip_address(host)
        return True  # typed as an IP: no domain name for an attacker to re-resolve
    except ValueError:
        pass
    if host == 'localhost' or '.' not in host or host.endswith(_LOCAL_SUFFIXES):
        return True
    base_host = urlsplit(config.BASE_URL).hostname if config.BASE_URL else None
    return host in config.ALLOWED_HOSTS or host == base_host


# --- CSRF tokens ---

CSRF_COOKIE = 'podvault_csrf'
CSRF_FIELD = 'csrf_token'
CSRF_HEADER = 'x-csrf-token'
# shortcut: a per-process key, so tokens die on restart (a page left open asks to be reloaded);
# persist the key if PodVault ever runs several worker processes.
_CSRF_KEY = secrets.token_bytes(32)


class CSRFError(Exception):
    """Raised by csrf_protect; app.py turns it into a plain-text 403."""


def _sign(nonce: str) -> str:
    return hmac.new(_CSRF_KEY, nonce.encode('utf-8'), hashlib.sha256).hexdigest()


def new_csrf_token() -> str:
    nonce = secrets.token_urlsafe(18)
    return f"{nonce}.{_sign(nonce)}"


def csrf_token_valid(token: str) -> bool:
    """Signed by this process (a token another app on this host planted in the cookie isn't)."""
    nonce, _, signature = (token or '').partition('.')
    return bool(nonce and signature) and hmac.compare_digest(signature, _sign(nonce))


def _cookie(scope, name: str) -> str:
    for part in _header(scope, b'cookie').split(';'):
        key, _, value = part.strip().partition('=')
        if key == name:
            return value
    return ''


def _is_browser(scope) -> bool:
    return _from_browser(scope) or bool(_header(scope, b'origin')) or bool(_cookie(scope, CSRF_COOKIE))


async def csrf_protect(request: Request) -> None:
    """App-wide dependency: a browser's non-GET request must carry the token from its CSRF cookie."""
    if request.method in _SAFE_METHODS or not _is_browser(request.scope):
        return
    supplied = request.headers.get(CSRF_HEADER)
    if not supplied and request.headers.get('content-type', '').startswith(
            ('application/x-www-form-urlencoded', 'multipart/form-data')):
        supplied = (await request.form()).get(CSRF_FIELD)  # cached: the route still gets its fields
    cookie = request.cookies.get(CSRF_COOKIE, '')
    if not (isinstance(supplied, str) and cookie and hmac.compare_digest(supplied, cookie)
            and csrf_token_valid(cookie)):
        raise CSRFError()


async def _refuse(send, status: int, body: bytes) -> None:
    await send({'type': 'http.response.start', 'status': status, 'headers': [
        (b'content-type', b'text/plain; charset=utf-8'), (b'content-length', str(len(body)).encode()),
    ]})
    await send({'type': 'http.response.body', 'body': body})


class SecurityMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            await self.app(scope, receive, send)
            return

        # The token templates render; a new one (and its cookie) when the browser has none we signed
        csrf_token = _cookie(scope, CSRF_COOKIE)
        issue_cookie = not csrf_token_valid(csrf_token)
        if issue_cookie:
            csrf_token = new_csrf_token()
        scope.setdefault('state', {})['csrf_token'] = csrf_token
        csp_nonce = secrets.token_urlsafe(16)
        scope['state']['csp_nonce'] = csp_nonce
        csp = None if scope.get('path') in _CSP_EXEMPT_PATHS else content_security_policy(csp_nonce)

        async def send_with_headers(message):
            if message['type'] == 'http.response.start':
                present = {key.lower() for key, _ in message.get('headers', [])}
                message['headers'] = list(message.get('headers', [])) + [
                    header for header in _SECURITY_HEADERS if header[0] not in present
                ]
                if csp and b'content-security-policy' not in present:  # archived transcripts bring their own (sandbox)
                    message['headers'].append((b'content-security-policy', csp.encode()))
                if config.DEMO:
                    message['headers'].append((b'x-robots-tag', b'noindex, nofollow'))
                if issue_cookie:
                    cookie = f"{CSRF_COOKIE}={csrf_token}; Path=/; HttpOnly; SameSite=Lax"
                    message['headers'].append((b'set-cookie', (cookie + ('; Secure' if scope_is_https(scope) else '')).encode()))
            await send(message)

        host = _header(scope, b'host')
        if not host_allowed(host):
            await _refuse(send_with_headers, 400, (
                f"PodVault doesn't answer to the address '{host}'.\n"
                "If this is how you reach PodVault (a reverse proxy or your own domain), add the name to "
                "PODVAULT_ALLOWED_HOSTS (comma-separated) and restart. Addresses like 192.168.1.10, "
                "localhost, nas or nas.local always work.\n"
            ).encode('utf-8'))
            return

        # Demo: an allowlist of methods, not a blocklist of routes, so a new POST route is covered too
        if config.DEMO and (scope.get('method') not in ('GET', 'HEAD')
                            or _DEMO_REFUSED_PATH.match(scope.get('path', ''))):
            await _refuse(send_with_headers, 403, _DEMO_REFUSAL)
            return

        if scope.get('method') not in _SAFE_METHODS and is_cross_site(scope):
            await _refuse(send_with_headers, 403, b'Blocked: this request came from another website.\n')
            return

        await self.app(scope, receive, send_with_headers)
