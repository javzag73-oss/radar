"""Escribe el reporte publico (docs/radar.json) y su historial diario.

El reporte es PUBLICO (GitHub Pages): solo lleva datos de mercado, nunca tu portafolio.
"""
import datetime as dt
import json
import os

from .agents import AVISO

VERSION_FORMATO = 1


def _write(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def build(emisoras, alertas, pares, fx, resumen, modo, modelo, notas, inv_id, concentracion):
    now = dt.datetime.now(dt.timezone.utc)
    return {
        "formato": VERSION_FORMATO,
        "generado": now.isoformat(timespec="seconds"),
        "investigacion": inv_id,
        "modo": modo,
        "modelo_ia": modelo,
        "aviso": AVISO,
        "notas": notas,
        "tipo_cambio": fx,
        "resumen": [dict(r, origen="ia") for r in (resumen or [])],
        "alertas": alertas,
        "riesgo_lista": {
            "concentracion_sector": concentracion,
            "correlaciones_altas": pares,
            "nota": "Calculado sobre la lista de vigilancia publica. La app calcula tu concentracion real en tu telefono.",
        },
        "emisoras": emisoras,
    }


def save(out_dir, report, keep_days=60):
    _write(os.path.join(out_dir, "radar.json"), report)
    day = report["generado"][:10]
    hist = os.path.join(out_dir, "historial")
    _write(os.path.join(hist, day + ".json"), report)
    files = sorted(f for f in os.listdir(hist) if f.endswith(".json") and f != "index.json")
    for old in files[:-keep_days]:
        os.remove(os.path.join(hist, old))
    _write(os.path.join(hist, "index.json"), sorted((f[:-5] for f in files[-keep_days:]), reverse=True))


def merge_one(out_dir, entry, alerts):
    """Investigacion bajo demanda: agrega o reemplaza una emisora en el reporte vigente."""
    path = os.path.join(out_dir, "radar.json")
    rep = load(path) or build([], [], [], None, [], "bajo demanda", None, [], None, [])
    entry["bajo_demanda"] = True
    rep["emisoras"] = [e for e in rep.get("emisoras", []) if e.get("ticker") != entry["ticker"]] + [entry]
    ids = {a["id"] for a in rep.get("alertas", [])}
    rep["alertas"] = rep.get("alertas", []) + [a for a in alerts if a["id"] not in ids]
    rep["actualizado"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    _write(path, rep)
    _write(os.path.join(out_dir, "investigaciones", entry["ticker"].replace("/", "_") + ".json"), entry)
    return rep
