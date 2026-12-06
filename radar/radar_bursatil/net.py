"""Peticiones HTTP con reintentos, tiempo máximo y cookies (solo biblioteca estándar)."""
import http.cookiejar
import json
import time
import urllib.error
import urllib.request

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) RadarBursatil/1.0"
_jar = http.cookiejar.CookieJar()
_opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(_jar))


class FetchError(Exception):
    pass


def fetch(url, headers=None, data=None, timeout=25, retries=2, method=None):
    """Devuelve (status, bytes). Reintenta en errores de red y 429/5xx."""
    h = {"User-Agent": UA, "Accept": "*/*"}
    h.update(headers or {})
    body = None
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        h.setdefault("Content-Type", "application/json")
    last = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, data=body, headers=h, method=method)
            with _opener.open(req, timeout=timeout) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            last = e
            if e.code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(2 * (attempt + 1))
                continue
            detail = ""
            try:
                detail = e.read()[:300].decode("utf-8", "replace")
            except Exception:
                pass
            raise FetchError(f"HTTP {e.code} en {_safe(url)} {detail}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            last = e
            if attempt < retries:
                time.sleep(2 * (attempt + 1))
                continue
    raise FetchError(f"Sin respuesta de {_safe(url)}: {last}")


def fetch_json(url, **kw):
    _, b = fetch(url, **kw)
    return json.loads(b.decode("utf-8"))


def _safe(url):
    """Quita claves de la URL antes de escribirla en un error o en el log."""
    import re
    return re.sub(r"(key|token|crumb)=[^&]+", r"\1=***", url)
