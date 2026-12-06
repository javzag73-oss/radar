"""Linea de comandos del Radar Bursatil.

  python -m radar_bursatil daily                 reporte diario de toda la lista
  python -m radar_bursatil investigate GMEXICOB  investigacion bajo demanda (ticker BMV o de EE. UU.)
  opciones: --no-llm (sin IA), --force (ignora el analisis reciente), --db, --out, --config
"""
import argparse
import hashlib
import json
import os
import sys

from . import agents, metrics, report, sources
from .db import DB
from .llm import LLM
from .net import FetchError

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_cfg(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _fx():
    try:
        return sources.fx_usdmxn(os.environ.get("BANXICO_TOKEN", "").strip() or None)
    except (FetchError, KeyError, ValueError):
        return None


def _adhoc(cfg, ticker):
    t = ticker.strip().upper()
    for em in cfg["emisoras"]:
        if t in (em["ticker"].upper(), em["yahoo"].upper()):
            return em
    if not all(c.isalnum() or c in ".-*&^=" for c in t) or len(t) > 20:
        raise SystemExit("Ticker no valido: " + ticker)
    sym = t.replace("*", "")
    if "." not in sym and "=" not in sym and "^" not in sym:
        # sin sufijo: primero BMV (.MX), si no existe, EE. UU.
        try:
            sources.yahoo_chart(sym + ".MX", "5d")
            sym += ".MX"
        except FetchError:
            pass
    return {"ticker": t, "yahoo": sym, "nombre": None, "tipo": "Acción",
            "mercado": "BMV" if sym.endswith(".MX") else "EE. UU.", "sector": "Sin clasificar"}


def run(args):
    cfg = load_cfg(args.config)
    db = DB(args.db)
    if args.cmd == "investigate":
        emisoras = [_adhoc(cfg, args.ticker)]
        tipo, alcance = "bajo demanda", emisoras[0]["ticker"]
    else:
        emisoras = cfg["emisoras"]
        tipo, alcance = "diaria", "lista completa"
    huella = hashlib.sha256((tipo + alcance + str(len(emisoras))).encode()).hexdigest()[:16]
    inv = db.start(tipo, alcance, huella)
    llm = None if args.no_llm else LLM(cfg, db, cfg["limites"]["llamadas_ia_por_corrida"])
    estado = "error"
    try:
        fx = _fx()
        entries, pares = agents.collect(cfg, db, emisoras, fx)
        resumen, notas = agents.run_ai(llm, entries, inv, db, cfg, force=args.force)
        todas, nuevas = agents.build_alerts(entries, cfg, db)
        finales = [agents.finalize(e, cfg, db) for e in entries]
        usados = sorted(llm.models_used) if llm else []
        modo = "con IA" if usados else ("IA reutilizada" if any(e.get("reutilizado") for e in entries) else "sin IA")
        if args.cmd == "investigate":
            report.merge_one(args.out, finales[0], todas)
        else:
            conc = metrics.concentration([e for e in finales if not e.get("error")], "sector")
            rep = report.build(finales, todas, pares, fx, resumen, modo, ", ".join(usados) or None, notas, inv, conc)
            report.save(args.out, rep)
        estado = "ok"
        ok = sum(1 for e in finales if not e.get("error"))
        print("Radar: " + str(ok) + "/" + str(len(finales)) + " emisoras, " + str(len(nuevas)) + " alertas nuevas, modo "
              + modo + (", " + str(llm.calls) + " llamadas de IA" if llm else "") + ".")
        for n in notas:
            print(" - " + n)
        for e in finales:
            if e.get("error"):
                print(" ! " + e["ticker"] + ": " + e["error"])
        return 0 if ok else 2
    finally:
        db.finish(inv, "ia" if llm and llm.calls else "sin ia",
                  ", ".join(sorted(llm.models_used)) if llm else None,
                  llm.calls if llm else 0, llm.tokens if llm else 0, estado)
        db.close()


def main(argv=None):
    p = argparse.ArgumentParser(prog="radar_bursatil", description="Radar Bursatil de Mis FIBRAs")
    p.add_argument("cmd", choices=["daily", "investigate"])
    p.add_argument("ticker", nargs="?")
    p.add_argument("--no-llm", action="store_true", help="no usar IA")
    p.add_argument("--force", action="store_true", help="repetir el analisis aunque sea reciente")
    p.add_argument("--config", default=os.path.join(HERE, "config.json"))
    p.add_argument("--db", default=os.path.join(HERE, "data", "radar.sqlite"))
    p.add_argument("--out", default=os.path.join(os.path.dirname(HERE), "docs"))
    a = p.parse_args(argv)
    if a.cmd == "investigate" and not a.ticker:
        p.error("falta el ticker, por ejemplo: investigate GMEXICOB")
    os.makedirs(os.path.dirname(a.db), exist_ok=True)
    return run(a)


if __name__ == "__main__":
    sys.exit(main())
