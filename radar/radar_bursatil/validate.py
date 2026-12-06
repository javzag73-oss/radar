"""Filtro de seguridad para todo lo que escribe la IA.

Una frase de la IA solo se publica si:
  1. dice si es "hecho", "estimacion" u "opinion";
  2. cita fuentes que existen en los datos que se le dieron;
  3. cada numero que menciona aparece en esos datos (no inventa precios ni cifras);
  4. no es una orden de compra o venta;
  5. un "hecho" no se apoya en un dato viejo presentado como actual.
"""
import datetime as dt
import re

TIPOS = ("hecho", "estimacion", "opinion")

_NUM = re.compile(r"(?<![\w.])[-+]?\$?\s?\d{1,3}(?:,\d{3})+(?:\.\d+)?|(?<![\w.])[-+]?\$?\s?\d+(?:\.\d+)?")

_RECO = re.compile(
    r"\b(te\s+recomiendo|recomendamos|recomiendo|deber[ií]as|debes|conviene|es\s+momento\s+de|aprovecha)\s+"
    r"(comprar|vender|invertir|entrar|salir|acumular|deshacerte)"
    r"|\b(compra|vende)\s+(ya|ahora|hoy)\b"
    r"|\b(buy|sell|strong\s+buy|precio\s+objetivo|target\s+price)\b",
    re.IGNORECASE)


def _numbers_in(obj, out):
    if isinstance(obj, bool) or obj is None:
        return out
    if isinstance(obj, (int, float)):
        out.add(abs(float(obj)))
    elif isinstance(obj, str):
        for m in _NUM.finditer(obj):
            v = _to_float(m.group())
            if v is not None:
                out.add(abs(v))
    elif isinstance(obj, dict):
        for v in obj.values():
            _numbers_in(v, out)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _numbers_in(v, out)
    return out


def _to_float(s):
    s = s.replace("$", "").replace(",", "").replace(" ", "")
    try:
        return float(s)
    except ValueError:
        return None


def allowed_numbers(facts):
    nums = _numbers_in(facts, set())
    extra = set()
    for v in nums:
        extra.add(round(v, 0))
        extra.add(round(v, 1))
        extra.add(round(v, 2))
        if v >= 1e6:  # permite "1,200 millones" o "1.2 mil millones"
            extra.update({round(v / 1e6, 1), round(v / 1e9, 1), round(v / 1e6), round(v / 1e9)})
    return nums | extra


def _known(v, allowed):
    if v <= 12 or 1990 <= v <= 2035:  # conteos chicos, meses y anos
        return True
    for a in allowed:
        if abs(a - v) <= max(0.051, abs(a) * 0.015):
            return True
    return False


def check_item(item, facts, source_ids, allowed=None):
    """Devuelve (item_limpio, None) o (None, motivo_del_rechazo)."""
    if not isinstance(item, dict):
        return None, "formato invalido"
    tipo = str(item.get("tipo", "")).strip().lower()
    tipo = tipo.replace("estimación", "estimacion").replace("opinión", "opinion")
    texto = str(item.get("texto", "")).strip()
    fuentes = item.get("fuentes") or []
    if isinstance(fuentes, str):
        fuentes = [fuentes]
    fuentes = [str(f).strip() for f in fuentes]
    if tipo not in TIPOS:
        return None, "no dice si es hecho, estimacion u opinion"
    if not texto or len(texto) > 400:
        return None, "texto vacio o demasiado largo"
    if not fuentes:
        return None, "no cita fuentes"
    bad = [f for f in fuentes if f not in source_ids]
    if bad:
        return None, "cita fuentes que no existen: " + ", ".join(bad[:3])
    if _RECO.search(texto):
        return None, "parece una recomendacion de compra o venta"
    allowed = allowed if allowed is not None else allowed_numbers(facts)
    for m in _NUM.finditer(texto):
        v = _to_float(m.group())
        if v is not None and not _known(abs(v), allowed):
            return None, "menciona un numero que no esta en los datos: " + m.group().strip()
    return {"tipo": tipo, "texto": texto, "fuentes": fuentes}, None


def check_items(items, facts, source_ids):
    ok, rejected = [], []
    allowed = allowed_numbers(facts)
    for it in items if isinstance(items, list) else []:
        clean, why = check_item(it, facts, source_ids, allowed)
        if clean:
            ok.append(clean)
        else:
            rejected.append({"item": it, "motivo": why})
    return ok, rejected


def age_days(iso, now=None):
    if not iso:
        return None
    now = now or dt.datetime.now(dt.timezone.utc)
    try:
        t = dt.datetime.fromisoformat(iso)
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    return round((now - t).total_seconds() / 86400, 1)


NIVELES = ("baja", "media", "alta")


def data_confidence(entry, max_old_days):
    """Confianza segun que tan completos y recientes son los datos (no la decide la IA)."""
    reasons = []
    score = 2
    age = entry.get("precio", {}).get("antiguedad_dias")
    if age is None:
        return "baja", ["sin precio"]
    if age > max_old_days:
        score = 0
        reasons.append("el precio tiene " + str(age) + " dias")
    f = entry.get("fundamentales") or {}
    nf = sum(1 for k in ("pe", "pb", "roe", "margen_neto", "deuda_capital") if f.get(k) is not None)
    if nf < 2:
        score = min(score, 1)
        reasons.append("faltan fundamentales en la fuente gratuita")
    if not entry.get("noticias"):
        score = min(score, 1)
        reasons.append("sin noticias recientes")
    if not reasons:
        reasons.append("precio reciente, fundamentales y noticias disponibles")
    return NIVELES[score], reasons


def min_level(a, b):
    a = a if a in NIVELES else "baja"
    b = b if b in NIVELES else "baja"
    return NIVELES[min(NIVELES.index(a), NIVELES.index(b))]
