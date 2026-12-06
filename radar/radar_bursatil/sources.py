"""Fuentes de datos gratuitas. Cada dato devuelto lleva su fuente y su fecha.

- Yahoo Finance (no oficial): precios, volumen, dividendos y fundamentales.
- Banxico SIE (oficial, token gratis): tipo de cambio FIX USD/MXN.
- Google News RSS: titulares con medio y fecha de publicacion.
"""
import datetime as dt
import email.utils
import hashlib
import urllib.parse
import xml.etree.ElementTree as ET

from .net import FetchError, fetch, fetch_json

UTC = dt.timezone.utc
YAHOO = "Yahoo Finance (no oficial)"


def _iso(ts):
    return dt.datetime.fromtimestamp(ts, UTC).isoformat(timespec="seconds")


def yahoo_chart(symbol, rango="1y"):
    """Historial diario, ultimo precio y dividendos."""
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/" + urllib.parse.quote(symbol)
           + "?range=" + rango + "&interval=1d&events=div")
    j = fetch_json(url)
    res = (j.get("chart") or {}).get("result")
    if not res:
        raise FetchError("Yahoo no devolvio datos para " + symbol)
    r = res[0]
    m = r["meta"]
    q = r["indicators"]["quote"][0]
    rows = []
    for t, c, v in zip(r.get("timestamp") or [], q.get("close") or [], q.get("volume") or []):
        if c is not None:
            rows.append({"t": t, "close": float(c), "volume": float(v or 0)})
    divs = sorted(({"t": int(d["date"]), "amount": float(d["amount"])}
                   for d in (r.get("events") or {}).get("dividends", {}).values()), key=lambda d: d["t"])
    if m.get("regularMarketPrice") is None or not rows:
        raise FetchError("Yahoo sin precio para " + symbol)
    return {
        "price": float(m["regularMarketPrice"]),
        "currency": m.get("currency"),
        "name": m.get("longName") or m.get("shortName"),
        "as_of": _iso(m.get("regularMarketTime") or rows[-1]["t"]),
        "rows": rows,
        "dividends": divs,
        "source": YAHOO,
        "url": "https://finance.yahoo.com/quote/" + urllib.parse.quote(symbol),
    }


_crumb = None


def _yahoo_crumb():
    global _crumb
    if _crumb is None:
        try:
            fetch("https://fc.yahoo.com", retries=0, timeout=8)
        except FetchError:
            pass  # solo sirve para recibir la cookie (responde 404)
        try:
            _, b = fetch("https://query1.finance.yahoo.com/v1/test/getcrumb", retries=1, timeout=10)
            _crumb = b.decode().strip() or False
        except FetchError:
            _crumb = False  # no se reintenta con cada emisora
    if not _crumb:
        raise FetchError("Yahoo no dio acceso a fundamentales en esta corrida")
    return _crumb


def _raw(d, k):
    v = (d or {}).get(k)
    if isinstance(v, dict):
        v = v.get("raw")
    return float(v) if isinstance(v, (int, float)) else None


def yahoo_fundamentals(symbol):
    """P/E, P/B, ROE, margenes, deuda y flujo. Puede faltar para emisoras de la BMV."""
    mods = "summaryDetail,financialData,defaultKeyStatistics"
    url = ("https://query2.finance.yahoo.com/v10/finance/quoteSummary/" + urllib.parse.quote(symbol)
           + "?modules=" + mods + "&crumb=" + urllib.parse.quote(_yahoo_crumb()))
    j = fetch_json(url)
    r = ((j.get("quoteSummary") or {}).get("result") or [None])[0] or {}
    sd, fd, ks = r.get("summaryDetail"), r.get("financialData"), r.get("defaultKeyStatistics")
    out = {
        "pe": _raw(sd, "trailingPE"),
        "pe_futuro": _raw(sd, "forwardPE"),
        "pb": _raw(ks, "priceToBook"),
        "roe": _raw(fd, "returnOnEquity"),
        "margen_neto": _raw(fd, "profitMargins"),
        "margen_operativo": _raw(fd, "operatingMargins"),
        "crecimiento_ingresos": _raw(fd, "revenueGrowth"),
        "deuda_capital": _raw(fd, "debtToEquity"),
        "flujo_libre": _raw(fd, "freeCashflow"),
        "ingresos": _raw(fd, "totalRevenue"),
        "beta": _raw(sd, "beta"),
    }
    for k in ("roe", "margen_neto", "margen_operativo", "crecimiento_ingresos"):
        if out[k] is not None:
            out[k] = out[k] * 100  # Yahoo los da como fraccion
    out = {k: (round(v, 2) if isinstance(v, float) else v) for k, v in out.items()}
    out["source"] = YAHOO
    out["fetched_at"] = dt.datetime.now(UTC).isoformat(timespec="seconds")
    return out


def banxico_fix(token):
    """Tipo de cambio FIX (serie SF43718). Oficial; requiere token gratuito de Banxico."""
    url = "https://www.banxico.org.mx/SieAPIRest/service/v1/series/SF43718/datos/oportuno"
    j = fetch_json(url, headers={"Bmx-Token": token, "Accept": "application/json"})
    d = j["bmx"]["series"][0]["datos"][0]
    fecha = dt.datetime.strptime(d["fecha"], "%d/%m/%Y").date().isoformat()
    return {"valor": float(d["dato"].replace(",", "")), "as_of": fecha,
            "source": "Banxico SIE (FIX, serie SF43718)", "url": "https://www.banxico.org.mx/SieInternet/"}


def fx_usdmxn(banxico_token=None):
    if banxico_token:
        try:
            return banxico_fix(banxico_token)
        except (FetchError, KeyError, ValueError, IndexError):
            pass
    c = yahoo_chart("MXN=X", "1mo")
    return {"valor": round(c["price"], 4), "as_of": c["as_of"], "source": YAHOO + " (MXN=X)", "url": c["url"]}


def news(query, limit=5, max_age_days=10):
    """Titulares de Google News (RSS) en espanol de Mexico, mas recientes primero."""
    url = ("https://news.google.com/rss/search?q=" + urllib.parse.quote(query)
           + "&hl=es-419&gl=MX&ceid=MX:es-419")
    _, b = fetch(url)
    root = ET.fromstring(b)
    now = dt.datetime.now(UTC)
    items = []
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        link = (it.findtext("link") or "").strip()
        src = it.find("source")
        medio = (src.text or "").strip() if src is not None else ""
        try:
            pub = email.utils.parsedate_to_datetime(it.findtext("pubDate")).astimezone(UTC)
        except (TypeError, ValueError):
            continue
        if (now - pub).days > max_age_days or not link.startswith("https://"):
            continue
        if medio and title.endswith(" - " + medio):
            title = title[: -len(medio) - 3]
        nid = "N" + hashlib.sha1(link.encode()).hexdigest()[:10]
        items.append({"id": nid, "titulo": title, "medio": medio or "desconocido",
                      "publicado": pub.isoformat(timespec="seconds"), "url": link,
                      "source": "Google News RSS"})
    items.sort(key=lambda x: x["publicado"], reverse=True)
    return items[:limit]
