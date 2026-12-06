"""Coordinador y 4 especialistas del Radar Bursatil.

  1. Market Scanner      -> movimientos, volumen, rango de 52 semanas (reglas, sin IA)
  2. Fundamental Analyst -> valuacion, dividendos, deuda (datos + IA)
  3. News Intelligence   -> noticias con medio y fecha (datos + IA)
  4. Risk Manager        -> volatilidad, caidas, liquidez, tipo de cambio, correlaciones (datos + IA)
  Coordinador            -> razones de interes, confianza y resumen del dia (IA, validada)

Lo que calcula el codigo se publica siempre como "hecho" con su fuente. Lo que escribe la IA
pasa por validate.check_items: si menciona un numero que no esta en los datos, se descarta.
Cada especialista se llama UNA vez por corrida con todas las emisoras juntas (ahorra llamadas).
"""
import datetime as dt
import hashlib
import json
import os
import time

from . import alerts as alert_rules
from . import metrics, sources, validate
from .llm import LLMUnavailable
from .net import FetchError

AVISO = ("Informacion educativa generada automaticamente con datos publicos gratuitos. "
         "No es una recomendacion de compra o venta ni asesoria de inversion. "
         "Los precios pueden tener retraso; verifica en tu casa de bolsa antes de operar.")

REGLAS = """Reglas obligatorias:
- Usa SOLO los datos del JSON que te doy. No inventes numeros, precios, fechas, eventos ni nombres.
- Si un dato falta o es null, dilo; no lo supongas.
- Cada frase es un objeto {"tipo": ..., "texto": ..., "fuentes": [...]}.
  tipo = "hecho" (dato tal cual de las fuentes), "estimacion" (calculo o proyeccion basada en los datos)
  u "opinion" (interpretacion tuya). Se honesto con la etiqueta.
- "fuentes" son ids del campo "fuentes" de ESA emisora (por ejemplo "P", "D", "F", "FX" o ids de noticia "N...").
- Copia los numeros exactamente como vienen en los datos. No calcules cifras nuevas.
- Si "antiguedad_dias" del precio es mayor a 4, avisa que el dato es viejo.
- Prohibido recomendar comprar, vender o mantener, y prohibido dar precios objetivo.
- Espanol de Mexico, sencillo, para principiantes. Maximo 35 palabras por frase.
Responde SOLO un JSON."""

ROLES = {
    "fundamental": ("Analista Fundamental",
                    "Para cada emisora escribe de 1 a 3 frases sobre valuacion (P/U, P/VL), rentabilidad (ROE, margenes), "
                    "deuda y sostenibilidad del dividendo. En FIBRAs, recuerda que la distribucion puede incluir "
                    "reembolso de capital y que Yahoo puede no traer sus fundamentales."),
    "noticias": ("Analista de Noticias",
                 "Para cada emisora que tenga noticias, escribe de 1 a 3 frases sobre lo que podrian significar, "
                 "citando el id de la noticia y mencionando el medio y la fecha. Si las noticias no parecen "
                 "relacionadas con la empresa, dilo. Diferencia lo que dice la nota (hecho) de tu lectura (opinion)."),
    "riesgos": ("Gestor de Riesgos",
                "Para cada emisora escribe de 1 a 3 frases sobre riesgos: volatilidad, caida maxima, liquidez "
                "(importe promedio negociado), exposicion al tipo de cambio si cotiza en USD, correlaciones altas "
                "con otras emisoras y un escenario negativo plausible. Nada de recomendaciones."),
}

FORMA = '{"emisoras": {"TICKER": [{"tipo": "hecho|estimacion|opinion", "texto": "...", "fuentes": ["P"]}]}}'

FORMA_COORD = ('{"resumen": [{"tipo": "...", "texto": "...", "fuentes": ["TICKER:P"]}], '
               '"emisoras": {"TICKER": {"razones": [{"tipo": "...", "texto": "...", "fuentes": ["P"]}], '
               '"confianza": "alta|media|baja"}}}')


def _now():
    return dt.datetime.now(dt.timezone.utc)


def _iso(t=None):
    return (t or _now()).isoformat(timespec="seconds")


def _fact(texto, fuentes, agente):
    return {"tipo": "hecho", "texto": texto, "fuentes": fuentes, "origen": "datos", "agente": agente}


def _fmt(v, dec=2):
    if v is None:
        return "s/d"
    if abs(v) >= 1000:
        return "{:,.0f}".format(v)
    return ("{:." + str(dec) + "f}").format(v).rstrip("0").rstrip(".") if dec else str(round(v))


# ---------------------------------------------------------------- recoleccion
def gather(em, cfg, db, fx, first_run):
    """Descarga y calcula todo para una emisora. Devuelve (entrada, chart) o (entrada_con_error, None)."""
    e = {k: em.get(k) for k in ("ticker", "nombre", "tipo", "mercado", "sector")}
    e["yahoo"] = em["yahoo"]
    e["errores"] = []
    e["fuentes"] = []
    try:
        chart = sources.yahoo_chart(em["yahoo"])
    except FetchError as ex:
        e["errores"].append("precio: " + str(ex))
        e["precio"] = None
        return e, None
    m = metrics.price_metrics(chart)
    m.pop("dias_desde_precio", None)
    age = validate.age_days(chart["as_of"])
    e["nombre"] = e.get("nombre") or chart.get("name") or em["ticker"]
    e["precio"] = {"valor": m["precio"], "moneda": m["moneda"], "as_of": chart["as_of"],
                   "antiguedad_dias": age, "fuente": chart["source"], "url": chart["url"]}
    e["metricas"] = m
    e["fuentes"].append({"id": "P", "nombre": chart["source"] + ": precio e historial diario de 1 ano",
                         "url": chart["url"], "fecha": chart["as_of"]})
    if chart["dividends"]:
        last = chart["dividends"][-1]
        e["dias_desde_dividendo"] = round((time.time() - last["t"]) / 86400)
        e["fuentes"].append({"id": "D", "nombre": chart["source"] + ": historial de dividendos/distribuciones",
                             "url": chart["url"], "fecha": time.strftime("%Y-%m-%d", time.gmtime(last["t"]))})
    db.save_price(em["ticker"], m, chart)

    try:
        f = sources.yahoo_fundamentals(em["yahoo"])
        if any(f.get(k) is not None for k in ("pe", "pb", "roe", "margen_neto", "deuda_capital", "beta")):
            e["fundamentales"] = {k: v for k, v in f.items() if k not in ("source", "fetched_at")}
            e["fuentes"].append({"id": "F", "nombre": f["source"] + ": estadisticas y estados financieros resumidos",
                                 "url": chart["url"], "fecha": f["fetched_at"]})
            db.save_fundamentals(em["ticker"], f)
        else:
            e["fundamentales"] = None
    except (FetchError, KeyError, ValueError) as ex:
        e["fundamentales"] = None
        e["errores"].append("fundamentales: " + str(ex)[:120])

    q = em.get("busqueda") or ('"' + e["nombre"] + '"')
    try:
        items = sources.news(q, cfg["limites"]["noticias_por_emisora"], max_age_days=10)
    except (FetchError, ValueError) as ex:  # ValueError incluye XML mal formado
        items = []
        e["errores"].append("noticias: " + str(ex)[:120])
    nuevos = db.save_news(em["ticker"], items)
    e["noticias"] = [{k: n[k] for k in ("id", "titulo", "medio", "publicado", "url")} for n in items]
    horas = cfg["alertas"]["noticias_horas"]
    e["noticias_nuevas"] = [] if first_run else [
        n for n in nuevos if (validate.age_days(n["publicado"]) or 99) * 24 <= horas]
    for n in items:
        e["fuentes"].append({"id": n["id"], "nombre": n["medio"] + " (via Google News)",
                             "url": n["url"], "fecha": n["publicado"]})

    if m.get("moneda") == "USD" and fx:
        e["tipo_cambio"] = {"usd_mxn": fx["valor"], "as_of": fx["as_of"], "fuente": fx["source"]}
        e["fuentes"].append({"id": "FX", "nombre": fx["source"], "url": fx["url"], "fecha": fx["as_of"]})
    return e, chart


def add_correlations(entries, charts, umbral=0.7):
    rets = {t: metrics.daily_returns(c) for t, c in charts.items() if c}
    pares = []
    ts = sorted(rets)
    for i, a in enumerate(ts):
        for b in ts[i + 1:]:
            r = metrics.correlation(rets[a], rets[b])
            if r is not None and abs(r) >= umbral:
                pares.append({"a": a, "b": b, "correlacion": r})
    for e in entries:
        e["correlaciones_altas"] = {(p["b"] if p["a"] == e["ticker"] else p["a"]): p["correlacion"]
                                    for p in pares if e["ticker"] in (p["a"], p["b"])}
    return sorted(pares, key=lambda p: -abs(p["correlacion"]))


# ---------------------------------------------------------------- hallazgos sin IA
def deterministic(e, cfg):
    m = e.get("metricas") or {}
    p = e["precio"]
    cur = p["moneda"] or ""
    sec = {"mercado": [], "fundamental": [], "noticias": [], "riesgos": []}
    lim = []
    if p["antiguedad_dias"] is not None and p["antiguedad_dias"] > cfg["alertas"]["dias_max_dato_viejo"]:
        lim.append("El precio es del " + p["as_of"][:10] + " (" + str(p["antiguedad_dias"]) + " dias): no es un dato actual.")
    txt = "Precio " + _fmt(p["valor"]) + " " + cur + " al cierre/consulta del " + p["as_of"][:10] + "."
    if m.get("cambio_1d_pct") is not None:
        txt += " Cambio del dia: " + _fmt(m["cambio_1d_pct"]) + "%."
    sec["mercado"].append(_fact(txt, ["P"], "scanner"))
    if m.get("cambio_1m_pct") is not None:
        sec["mercado"].append(_fact("Cambio en 1 mes: " + _fmt(m["cambio_1m_pct"]) + "%; en 1 ano: "
                                    + _fmt(m.get("cambio_1a_pct")) + "%.", ["P"], "scanner"))
    if m.get("posicion_rango_52s_pct") is not None:
        sec["mercado"].append(_fact("Rango de 52 semanas: " + _fmt(m["min_52s"]) + " a " + _fmt(m["max_52s"]) + " "
                                    + cur + "; hoy esta al " + _fmt(m["posicion_rango_52s_pct"], 1)
                                    + "% de ese rango.", ["P"], "scanner"))
    if m.get("volumen_relativo") is not None:
        sec["mercado"].append(_fact("Volumen de hoy: " + _fmt(m["volumen_relativo"]) + " veces su promedio de 20 dias.",
                                    ["P"], "scanner"))

    if m.get("pagos_12m"):
        sec["fundamental"].append(_fact(
            "Pago " + _fmt(m["dividendos_12m"], 4) + " " + cur + " en " + str(m["pagos_12m"])
            + " pagos en 12 meses: rendimiento de " + _fmt(m["rend_div_12m_pct"]) + "% sobre el precio actual.",
            ["D", "P"], "fundamental"))
    elif "D" not in [s["id"] for s in e["fuentes"]]:
        lim.append("La fuente gratuita no muestra dividendos/distribuciones de los ultimos 12 meses.")
    f = e.get("fundamentales")
    if f:
        parts = []
        for k, lab, suf in (("pe", "P/U", ""), ("pb", "P/VL", ""), ("roe", "ROE", "%"),
                            ("margen_neto", "margen neto", "%"), ("deuda_capital", "deuda/capital", "%")):
            if f.get(k) is not None:
                parts.append(lab + " " + _fmt(f[k]) + suf)
        if parts:
            sec["fundamental"].append(_fact("; ".join(parts) + ".", ["F"], "fundamental"))
    else:
        lim.append("Yahoo no publica fundamentales para esta emisora; revisa su reporte trimestral en la BMV o en su sitio.")
    if str(e.get("tipo", "")).lower() in ("fibra", "reit"):
        lim.append("En FIBRAs parte de la distribucion puede ser reembolso de capital; el rendimiento real puede variar.")

    for n in e.get("noticias", [])[:3]:
        sec["noticias"].append(_fact(n["medio"] + " (" + n["publicado"][:10] + "): " + n["titulo"], [n["id"]], "noticias"))
    if not e.get("noticias"):
        lim.append("Sin noticias en los ultimos 10 dias en Google News.")

    if m.get("volatilidad_anual_pct") is not None:
        sec["riesgos"].append(_fact("Volatilidad anual: " + _fmt(m["volatilidad_anual_pct"], 1)
                                    + "%. Caida maxima en 1 ano: " + _fmt(m.get("caida_maxima_1a_pct"), 1) + "%.",
                                    ["P"], "riesgos"))
    if m.get("importe_promedio_20d") is not None:
        sec["riesgos"].append(_fact("Liquidez: se negocian en promedio " + _fmt(m["importe_promedio_20d"]) + " " + cur
                                    + " al dia (20 dias).", ["P"], "riesgos"))
    if e.get("tipo_cambio"):
        sec["riesgos"].append(_fact("Cotiza en USD: su valor en pesos cambia con el tipo de cambio ("
                                    + _fmt(e["tipo_cambio"]["usd_mxn"], 4) + " MXN por dolar al "
                                    + e["tipo_cambio"]["as_of"][:10] + ").", ["FX"], "riesgos"))
    if e.get("correlaciones_altas"):
        pares = ", ".join(t + " (" + _fmt(r) + ")" for t, r in sorted(e["correlaciones_altas"].items(), key=lambda x: -abs(x[1])))
        sec["riesgos"].append(_fact("Se mueve muy parecido a: " + pares + " (correlacion de 120 dias). Tener varias juntas "
                                    "no diversifica tanto.", ["P"], "riesgos"))
    return sec, lim


# ---------------------------------------------------------------- IA
def facts_for_llm(e):
    keep = ("ticker", "nombre", "tipo", "mercado", "sector", "precio", "metricas", "fundamentales",
            "tipo_cambio", "correlaciones_altas")
    d = {k: e.get(k) for k in keep if e.get(k) is not None}
    d["precio"] = {k: v for k, v in e["precio"].items() if k != "url"}
    d["noticias"] = [{k: n[k] for k in ("id", "titulo", "medio", "publicado")} for n in e.get("noticias", [])]
    d["fuentes"] = [s["id"] for s in e["fuentes"]]
    return d


def fingerprint(e, model_tag):
    m = e.get("metricas") or {}
    key = {
        "p": round(e["precio"]["valor"], 2), "d": e["precio"]["as_of"][:10],
        "f": e.get("fundamentales"), "n": sorted(n["id"] for n in e.get("noticias", [])),
        "div": m.get("dividendos_12m"), "c": e.get("correlaciones_altas"), "m": model_tag, "v": 2,
    }
    return hashlib.sha256(json.dumps(key, sort_keys=True, default=str).encode()).hexdigest()[:24]


def _specialist(llm, rol, facts_by_ticker):
    nombre, instr = ROLES[rol]
    system = "Eres el " + nombre + " de un radar bursatil educativo.\n" + instr + "\n" + REGLAS + "\nForma: " + FORMA
    user = json.dumps({"emisoras": list(facts_by_ticker.values())}, ensure_ascii=False)
    out = llm.ask_json(system, user)
    return out.get("emisoras") or {}


def _coordinator(llm, facts_by_ticker, partial):
    system = ("Eres el Coordinador de un radar bursatil educativo. Recibes los datos y lo que ya validaron los "
              "especialistas. Para cada emisora da de 1 a 3 'razones' por las que podria ser interesante estudiarla "
              "(o por las que no), y tu nivel de 'confianza' en el analisis segun la calidad de los datos. "
              "Luego un 'resumen' del dia de 2 a 5 frases sobre lo mas relevante del grupo; en el resumen las "
              "fuentes se escriben como 'TICKER:ID' (por ejemplo 'FUNO11:P').\n" + REGLAS + "\nForma: " + FORMA_COORD)
    payload = {"emisoras": [dict(facts_by_ticker[t], especialistas=partial.get(t, {})) for t in facts_by_ticker]}
    return llm.ask_json(system, json.dumps(payload, ensure_ascii=False))


def run_ai(llm, entries, inv, db, cfg, force=False):
    """Analisis con IA de las emisoras que lo necesiten. Devuelve resumen del dia y notas."""
    notas = []
    model_tag = "ia-v1"
    max_h = cfg["limites"]["horas_para_reusar_analisis"]
    todo = {}
    for e in entries:
        if not e.get("precio"):
            continue
        e["huella"] = fingerprint(e, model_tag)
        cached = None if force else db.cached_analysis(e["ticker"], e["huella"], max_h)
        if cached:
            e["ia"] = cached
            e["reutilizado"] = True
        else:
            todo[e["ticker"]] = e
    if not todo:
        notas.append("Sin cambios en los datos: se reutilizo el analisis anterior (no se gasto IA).")
        return None, notas
    if not llm or not llm.available:
        notas.append("Modo sin IA: solo datos y reglas (no hay clave de Gemini ni de Groq).")
        return None, notas

    facts = {t: facts_for_llm(e) for t, e in todo.items()}
    validated = {t: {} for t in todo}
    for rol in ("fundamental", "noticias", "riesgos"):
        try:
            res = _specialist(llm, rol, facts)
        except LLMUnavailable as ex:
            notas.append("IA (" + rol + ") no disponible: " + str(ex)[:160])
            continue
        for t, e in todo.items():
            ids = {s["id"] for s in e["fuentes"]}
            ok, bad = validate.check_items(res.get(t) or [], facts[t], ids)
            validated[t][rol] = ok
            for it in ok:
                db.save_finding(inv, t, rol, rol, it, True)
            for b in bad:
                db.save_finding(inv, t, rol, rol, b["item"] if isinstance(b["item"], dict) else {}, False, b["motivo"])
            e.setdefault("descartados", []).extend({"agente": rol, "motivo": b["motivo"]} for b in bad)

    resumen = None
    coord = {}
    try:
        out = _coordinator(llm, facts, validated)
        coord = out.get("emisoras") or {}
        # resumen: fuentes "TICKER:ID"
        all_ids = {t + ":" + s["id"] for t, e in todo.items() for s in e["fuentes"]}
        resumen, bad = validate.check_items(out.get("resumen") or [], facts, all_ids)
        for b in bad:
            db.save_finding(inv, "*", "coordinador", "resumen", b["item"] if isinstance(b["item"], dict) else {},
                            False, b["motivo"])
    except LLMUnavailable as ex:
        notas.append("IA (coordinador) no disponible: " + str(ex)[:160])

    for t, e in todo.items():
        ids = {s["id"] for s in e["fuentes"]}
        c = coord.get(t) or {}
        razones, bad = validate.check_items(c.get("razones") or [], facts[t], ids)
        e.setdefault("descartados", []).extend({"agente": "coordinador", "motivo": b["motivo"]} for b in bad)
        conf = str(c.get("confianza", "")).lower()
        e["ia"] = {"secciones": validated[t], "razones": razones,
                   "confianza": conf if conf in validate.NIVELES else None,
                   "creado": _iso(), "modelo": ", ".join(sorted(llm.models_used))}
        if any(validated[t].values()) or razones:
            db.save_analysis(t, e["huella"], inv, e["ia"])
        e["reutilizado"] = False
    db.c.commit()
    return resumen, notas


# ---------------------------------------------------------------- armado final
def finalize(e, cfg, db):
    if not e.get("precio"):
        return {"ticker": e["ticker"], "nombre": e.get("nombre"), "tipo": e.get("tipo"), "mercado": e.get("mercado"),
                "sector": e.get("sector"), "error": "; ".join(e["errores"]) or "sin datos",
                "investigado": _iso(), "ultima_investigacion": db.last_investigation(e["ticker"])}
    sec, lim = deterministic(e, cfg)
    ia = e.get("ia") or {}
    for rol, items in (ia.get("secciones") or {}).items():
        sec.setdefault(rol, []).extend(dict(it, origen="ia", agente=rol) for it in items)
    razones = [dict(it, origen="ia", agente="coordinador") for it in ia.get("razones") or []]
    if not razones:
        razones = _rule_reasons(e)
    nivel_datos, motivos = validate.data_confidence(e, cfg["alertas"]["dias_max_dato_viejo"])
    nivel = validate.min_level(ia["confianza"], nivel_datos) if ia.get("confianza") else nivel_datos
    if not ia:
        nivel = validate.min_level(nivel, "media")
        motivos = motivos + ["sin analisis de IA en esta corrida"]
    return {
        "ticker": e["ticker"], "nombre": e["nombre"], "tipo": e["tipo"], "mercado": e["mercado"], "sector": e["sector"],
        "yahoo": e.get("yahoo"), "precio": e["precio"], "metricas": e["metricas"], "fundamentales": e.get("fundamentales"),
        "noticias": e.get("noticias", []), "tipo_cambio": e.get("tipo_cambio"),
        "secciones": sec, "razones": razones,
        "confianza": {"nivel": nivel, "motivos": motivos, "ia": ia.get("confianza")},
        "limitaciones": lim, "fuentes": e["fuentes"], "errores": e["errores"],
        "descartados_ia": len(e.get("descartados", [])),
        "investigado": _iso(),
        "analisis_ia": ia.get("creado"), "modelo_ia": ia.get("modelo"), "reutilizado": bool(e.get("reutilizado")),
        "ultima_investigacion": db.last_investigation(e["ticker"]) or ia.get("creado"),
    }


def _rule_reasons(e):
    """Razones de interes sin IA: solo hechos medibles."""
    m = e.get("metricas") or {}
    out = []
    if (m.get("rend_div_12m_pct") or 0) >= 5:
        out.append(_fact("Rendimiento por dividendo de 12 meses de " + _fmt(m["rend_div_12m_pct"]) + "%, por encima de 5%.",
                         ["D", "P"], "coordinador"))
    pos = m.get("posicion_rango_52s_pct")
    if pos is not None and pos <= 20:
        out.append(_fact("Cotiza en la parte baja de su rango de 52 semanas (" + _fmt(pos, 1) + "%).", ["P"], "coordinador"))
    if abs(m.get("cambio_1d_pct") or 0) >= 4:
        out.append(_fact("Movimiento fuerte hoy: " + _fmt(m["cambio_1d_pct"]) + "%.", ["P"], "coordinador"))
    if e.get("noticias_nuevas"):
        out.append(_fact("Tiene " + str(len(e["noticias_nuevas"])) + " noticia(s) nueva(s).",
                         [e["noticias_nuevas"][0]["id"]], "coordinador"))
    return out


def collect(cfg, db, emisoras, fx):
    first = {em["ticker"]: not db.has_history(em["ticker"]) for em in emisoras}
    entries, charts = [], {}
    for em in emisoras:
        e, chart = gather(em, cfg, db, fx, first[em["ticker"]])
        entries.append(e)
        charts[em["ticker"]] = chart
        time.sleep(float(os.environ.get("RADAR_PAUSA", "0.6")))  # trato amable a las fuentes gratis
    pares = add_correlations([e for e in entries if e.get("precio")], charts)
    db.c.commit()
    return entries, pares


def build_alerts(entries, cfg, db):
    nuevas, todas = [], []
    for e in entries:
        if not e.get("precio"):
            continue
        for a in alert_rules.for_entry(e, cfg):
            a["nueva"] = db.new_alert(a)
            todas.append(a)
            if a["nueva"]:
                nuevas.append(a)
    db.c.commit()
    return todas, nuevas
