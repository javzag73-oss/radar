"""Servidor MCP minimo (JSON-RPC por stdio, solo biblioteca estandar).

Expone las herramientas de datos del Radar para usarlas desde Claude Desktop u otro cliente MCP:
  get_quote, get_dividends, get_fundamentals, get_news, get_fx, get_radar_report
Solo lectura de datos publicos: no opera, no compra, no vende.

Configuracion en Claude Desktop (claude_desktop_config.json):
  "mcpServers": {"radar-bursatil": {"command": "python", "args": ["-m", "radar_bursatil.mcp_server"],
                                     "cwd": "<carpeta radar>"}}
"""
import json
import os
import sys

from . import metrics, report, sources
from .net import FetchError

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROTOCOL = "2025-06-18"

_T = {"type": "object", "properties": {"symbol": {"type": "string",
      "description": "Simbolo de Yahoo, por ejemplo FUNO11.MX, WALMEX.MX o KO"}}, "required": ["symbol"]}

TOOLS = [
    {"name": "get_quote", "description": "Ultimo precio, fecha del dato, cambios, rango de 52 semanas, volumen y volatilidad.",
     "inputSchema": _T},
    {"name": "get_dividends", "description": "Historial de dividendos/distribuciones de 1 ano y rendimiento de 12 meses.",
     "inputSchema": _T},
    {"name": "get_fundamentals", "description": "P/U, P/VL, ROE, margenes, deuda/capital, flujo libre (puede faltar en la BMV).",
     "inputSchema": _T},
    {"name": "get_news", "description": "Titulares recientes de Google News con medio y fecha.",
     "inputSchema": {"type": "object", "properties": {"query": {"type": "string"},
                                                       "limit": {"type": "integer", "minimum": 1, "maximum": 10}},
                     "required": ["query"]}},
    {"name": "get_fx", "description": "Tipo de cambio USD/MXN (Banxico FIX si hay BANXICO_TOKEN; si no, Yahoo).",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "get_radar_report", "description": "Ultimo reporte del Radar (docs/radar.json) o una emisora de el.",
     "inputSchema": {"type": "object", "properties": {"ticker": {"type": "string"}}}},
]


def _quote(a):
    c = sources.yahoo_chart(a["symbol"])
    m = metrics.price_metrics(c)
    m.pop("dias_desde_precio", None)
    return {"symbol": a["symbol"], "as_of": c["as_of"], "fuente": c["source"], "url": c["url"], **m}


def _divs(a):
    c = sources.yahoo_chart(a["symbol"])
    m = metrics.price_metrics(c)
    return {"symbol": a["symbol"], "fuente": c["source"], "moneda": c["currency"],
            "pagos": [{"fecha_ex": metrics.time.strftime("%Y-%m-%d", metrics.time.gmtime(d["t"])), "monto": d["amount"]}
                      for d in c["dividends"]],
            "dividendos_12m": m["dividendos_12m"], "rend_div_12m_pct": m["rend_div_12m_pct"], "precio": m["precio"]}


def _report(a):
    rep = report.load(os.path.join(os.path.dirname(HERE), "docs", "radar.json"))
    if not rep:
        return {"error": "Todavia no hay reporte. Ejecuta: python -m radar_bursatil daily"}
    t = (a.get("ticker") or "").upper()
    if t:
        for e in rep.get("emisoras", []):
            if e.get("ticker", "").upper() == t:
                return e
        return {"error": "No esta en el reporte: " + t}
    return {k: rep[k] for k in ("generado", "modo", "aviso", "resumen", "alertas", "riesgo_lista") if k in rep}


HANDLERS = {
    "get_quote": _quote,
    "get_dividends": _divs,
    "get_fundamentals": lambda a: sources.yahoo_fundamentals(a["symbol"]),
    "get_news": lambda a: {"items": sources.news(a["query"], int(a.get("limit") or 5))},
    "get_fx": lambda a: sources.fx_usdmxn(os.environ.get("BANXICO_TOKEN") or None),
    "get_radar_report": _report,
}


def handle(msg):
    mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
    if method == "initialize":
        res = {"protocolVersion": params.get("protocolVersion") or PROTOCOL,
               "capabilities": {"tools": {}},
               "serverInfo": {"name": "radar-bursatil", "version": "1.0.0"},
               "instructions": "Datos publicos de mercado (MX y EE. UU.) con fuente y fecha. "
                               "Herramientas de solo lectura; no ejecutan operaciones."}
    elif method == "tools/list":
        res = {"tools": TOOLS}
    elif method == "tools/call":
        name = params.get("name")
        fn = HANDLERS.get(name)
        if not fn:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": "herramienta desconocida: " + str(name)}}
        try:
            data = fn(params.get("arguments") or {})
            res = {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}], "isError": False}
        except (FetchError, KeyError, ValueError, TypeError) as e:
            res = {"content": [{"type": "text", "text": "Error: " + str(e)}], "isError": True}
    elif method == "ping":
        res = {}
    elif mid is None:
        return None  # notificaciones (notifications/initialized, etc.)
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "metodo no soportado: " + str(method)}}
    return {"jsonrpc": "2.0", "id": mid, "result": res}


def main():
    for line in sys.stdin:
        line = line.strip().lstrip("﻿ï»¿")
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            out = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "JSON invalido"}}
        else:
            out = handle(msg)
        if out is not None:
            sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
