"""Calculos deterministas (sin IA) a partir de los datos de las fuentes.

Todo lo que calcula este modulo es reproducible: mismo dato de entrada, mismo resultado.
"""
import math
import time

DAY = 86400


def _ret(a, b):
    return (b / a - 1) * 100 if a else None


def price_metrics(chart):
    rows = chart["rows"]
    closes = [r["close"] for r in rows]
    vols = [r["volume"] for r in rows]
    last = chart["price"]
    out = {"precio": round(last, 4), "moneda": chart["currency"]}
    if len(closes) >= 2:
        out["cambio_1d_pct"] = round(_ret(closes[-2], last), 2)
    if len(closes) >= 22:
        out["cambio_1m_pct"] = round(_ret(closes[-22], last), 2)
    if len(closes) >= 2:
        out["cambio_1a_pct"] = round(_ret(closes[0], last), 2)
    out["max_52s"] = round(max(closes), 4)
    out["min_52s"] = round(min(closes), 4)
    rng = out["max_52s"] - out["min_52s"]
    out["posicion_rango_52s_pct"] = round((last - out["min_52s"]) / rng * 100, 1) if rng else None
    # volumen de hoy contra el promedio de los 20 dias anteriores
    if len(vols) >= 21 and sum(vols[-21:-1]) > 0:
        prom = sum(vols[-21:-1]) / 20
        out["volumen_relativo"] = round(vols[-1] / prom, 2) if prom else None
        out["volumen_promedio_20d"] = round(prom)
        # liquidez aproximada: importe promedio negociado al dia
        out["importe_promedio_20d"] = round(prom * last)
    # volatilidad anualizada y caida maxima
    lr = [math.log(b / a) for a, b in zip(closes, closes[1:]) if a > 0 and b > 0]
    if len(lr) >= 20:
        mean = sum(lr) / len(lr)
        sd = math.sqrt(sum((x - mean) ** 2 for x in lr) / (len(lr) - 1))
        out["volatilidad_anual_pct"] = round(sd * math.sqrt(252) * 100, 1)
    peak, mdd = closes[0], 0.0
    for c in closes:
        peak = max(peak, c)
        mdd = min(mdd, c / peak - 1)
    out["caida_maxima_1a_pct"] = round(mdd * 100, 1)
    # dividendos de los ultimos 12 meses
    now = time.time()
    ttm = [d for d in chart["dividends"] if now - d["t"] <= 365 * DAY]
    out["dividendos_12m"] = round(sum(d["amount"] for d in ttm), 4)
    out["pagos_12m"] = len(ttm)
    out["rend_div_12m_pct"] = round(out["dividendos_12m"] / last * 100, 2) if last else None
    if chart["dividends"]:
        out["ultimo_dividendo"] = round(chart["dividends"][-1]["amount"], 4)
        out["ultimo_dividendo_fecha"] = time.strftime("%Y-%m-%d", time.gmtime(chart["dividends"][-1]["t"]))
    out["dias_desde_precio"] = None
    return out


def daily_returns(chart):
    """{dia: rendimiento} para calcular correlaciones."""
    rows = chart["rows"]
    out = {}
    for a, b in zip(rows, rows[1:]):
        if a["close"] > 0:
            out[time.strftime("%Y-%m-%d", time.gmtime(b["t"]))] = b["close"] / a["close"] - 1
    return out


def correlation(ra, rb, min_days=60):
    days = sorted(set(ra) & set(rb))[-120:]
    if len(days) < min_days:
        return None
    xa = [ra[d] for d in days]
    xb = [rb[d] for d in days]
    ma, mb = sum(xa) / len(xa), sum(xb) / len(xb)
    cov = sum((a - ma) * (b - mb) for a, b in zip(xa, xb))
    va = math.sqrt(sum((a - ma) ** 2 for a in xa))
    vb = math.sqrt(sum((b - mb) ** 2 for b in xb))
    return round(cov / (va * vb), 2) if va and vb else None


def concentration(items, key):
    """Porcentaje de emisoras por sector o mercado (lista de vigilancia, no tu portafolio)."""
    tot = len(items) or 1
    c = {}
    for it in items:
        c[it[key]] = c.get(it[key], 0) + 1
    return sorted(({"grupo": k, "emisoras": v, "pct": round(v / tot * 100, 1)} for k, v in c.items()),
                  key=lambda x: -x["emisoras"])
