"""Alertas por reglas fijas (sin IA). Cada alerta se avisa una sola vez."""
import hashlib


def _id(*parts):
    return "A" + hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:12]


def for_entry(e, cfg):
    """Lista de alertas para una emisora ya armada (ver agents.build_facts)."""
    a = cfg["alertas"]
    t = e["ticker"]
    m = e.get("metricas") or {}
    p = e.get("precio") or {}
    day = (p.get("as_of") or "")[:10]
    out = []

    ch = m.get("cambio_1d_pct")
    if ch is not None and abs(ch) >= a["movimiento_diario_pct"]:
        word = "subio" if ch > 0 else "bajo"
        out.append({"id": _id(t, "mov", day), "ticker": t, "tipo": "movimiento", "nivel": "alto",
                    "texto": t + " " + word + " " + str(abs(ch)) + "% en el dia (cierre " + day + ").",
                    "fuentes": ["P"]})

    vr = m.get("volumen_relativo")
    if vr is not None and vr >= a["volumen_relativo"]:
        out.append({"id": _id(t, "vol", day), "ticker": t, "tipo": "volumen", "nivel": "medio",
                    "texto": t + ": se negocio " + str(vr) + " veces su volumen promedio de 20 dias.",
                    "fuentes": ["P"]})

    pos = m.get("posicion_rango_52s_pct")
    if pos is not None and pos <= 3:
        out.append({"id": _id(t, "min52", day), "ticker": t, "tipo": "minimo_52s", "nivel": "medio",
                    "texto": t + " esta cerca de su minimo de 52 semanas (" + str(m.get("min_52s")) + ").",
                    "fuentes": ["P"]})

    age = p.get("antiguedad_dias")
    if age is not None and age > a["dias_max_dato_viejo"]:
        out.append({"id": _id(t, "viejo", day), "ticker": t, "tipo": "dato_viejo", "nivel": "bajo",
                    "texto": "El ultimo precio de " + t + " es del " + day + ": puede no estar cotizando o la fuente fallo.",
                    "fuentes": ["P"]})

    fd = m.get("ultimo_dividendo_fecha")
    if fd and e.get("dias_desde_dividendo", 99) <= 7:
        out.append({"id": _id(t, "div", fd), "ticker": t, "tipo": "dividendo", "nivel": "medio",
                    "texto": t + " registro un dividendo de " + str(m.get("ultimo_dividendo")) + " "
                             + str(p.get("moneda") or "") + " (fecha ex " + fd + ").",
                    "fuentes": ["D"]})

    for n in e.get("noticias_nuevas") or []:
        out.append({"id": _id(t, "news", n["id"]), "ticker": t, "tipo": "noticia", "nivel": "bajo",
                    "texto": t + ": " + n["titulo"] + " (" + n["medio"] + ", " + n["publicado"][:10] + ")",
                    "fuentes": [n["id"]]})
    return out
