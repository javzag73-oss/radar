"""Pruebas sin internet: datos falsos y una IA falsa.  python -m unittest discover -s tests"""
import datetime as dt
import json
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from radar_bursatil import agents, alerts, mcp_server, metrics, validate  # noqa: E402
from radar_bursatil.db import DB  # noqa: E402
from radar_bursatil.llm import LLMUnavailable  # noqa: E402

CFG = json.load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config.json"),
                     encoding="utf-8"))


def fake_chart(n=260, start=30.0, jump=0.0, age_days=0):
    t0 = int(time.time()) - age_days * 86400 - n * 86400
    rows = [{"t": t0 + i * 86400, "close": start * (1 + 0.001 * ((i % 7) - 3)), "volume": 1000.0} for i in range(n)]
    rows[-1]["close"] = rows[-2]["close"] * (1 + jump)
    rows[-1]["volume"] = 4000.0
    return {"price": rows[-1]["close"], "currency": "MXN", "name": "Prueba",
            "as_of": dt.datetime.fromtimestamp(rows[-1]["t"], dt.timezone.utc).isoformat(),
            "rows": rows, "dividends": [{"t": int(time.time()) - 2 * 86400, "amount": 0.6}],
            "source": "fake", "url": "https://example.com"}


def entry_from(chart):
    m = metrics.price_metrics(chart)
    return {"ticker": "TEST1", "nombre": "Prueba", "tipo": "FIBRA", "mercado": "BMV", "sector": "X",
            "precio": {"valor": m["precio"], "moneda": "MXN", "as_of": chart["as_of"],
                       "antiguedad_dias": validate.age_days(chart["as_of"]), "fuente": "fake", "url": chart["url"]},
            "metricas": m, "fundamentales": {"pe": 8.1, "pb": 0.9, "roe": 12.0, "margen_neto": 40.0, "deuda_capital": 50.0},
            "noticias": [{"id": "N1", "titulo": "Fibra Prueba compra nave", "medio": "El Medio",
                          "publicado": dt.datetime.now(dt.timezone.utc).isoformat(), "url": "https://example.com/n"}],
            "noticias_nuevas": [], "dias_desde_dividendo": 2, "errores": [],
            "fuentes": [{"id": "P"}, {"id": "D"}, {"id": "F"}, {"id": "N1"}]}


class FakeLLM:
    available = True

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = 0
        self.tokens = 0
        self.models_used = {"fake:model"}

    def ask_json(self, system, user):
        self.calls += 1
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


class ValidateTests(unittest.TestCase):
    facts = {"precio": {"valor": 37.02}, "metricas": {"rend_div_12m_pct": 7.05, "volatilidad_anual_pct": 18.3}}
    ids = {"P", "D"}

    def test_accepts_numbers_from_data(self):
        ok, why = validate.check_item({"tipo": "hecho", "texto": "Rinde 7.05% a un precio de 37.02.", "fuentes": ["P"]},
                                      self.facts, self.ids)
        self.assertIsNotNone(ok, why)

    def test_rejects_invented_number(self):
        ok, why = validate.check_item({"tipo": "estimacion", "texto": "Podria llegar a 45.50 pesos.", "fuentes": ["P"]},
                                      self.facts, self.ids)
        self.assertIsNone(ok)
        self.assertIn("45.50", why)

    def test_rejects_recommendation(self):
        for txt in ("Te recomiendo comprar ahora.", "Compra ya antes de que suba.", "Strong buy."):
            ok, _ = validate.check_item({"tipo": "opinion", "texto": txt, "fuentes": ["P"]}, self.facts, self.ids)
            self.assertIsNone(ok, txt)

    def test_requires_label_and_sources(self):
        self.assertIsNone(validate.check_item({"texto": "Sube.", "fuentes": ["P"]}, self.facts, self.ids)[0])
        self.assertIsNone(validate.check_item({"tipo": "hecho", "texto": "Sube.", "fuentes": []}, self.facts, self.ids)[0])
        self.assertIsNone(validate.check_item({"tipo": "hecho", "texto": "Sube.", "fuentes": ["Z9"]}, self.facts, self.ids)[0])

    def test_ticker_digits_and_years_are_not_numbers(self):
        ok, why = validate.check_item({"tipo": "hecho", "texto": "FUNO11 reporto en 2026 su tercer trimestre.",
                                       "fuentes": ["P"]}, self.facts, self.ids)
        self.assertIsNotNone(ok, why)

    def test_confidence_drops_with_old_price(self):
        e = entry_from(fake_chart(age_days=10))
        self.assertEqual(validate.data_confidence(e, 4)[0], "baja")
        e = entry_from(fake_chart())
        self.assertEqual(validate.data_confidence(e, 4)[0], "alta")
        self.assertEqual(validate.min_level("alta", "media"), "media")


class AlertTests(unittest.TestCase):
    def test_big_move_volume_and_dividend(self):
        e = entry_from(fake_chart(jump=0.06))
        tipos = {a["tipo"] for a in alerts.for_entry(e, CFG)}
        self.assertTrue({"movimiento", "volumen", "dividendo"} <= tipos, tipos)

    def test_alert_rings_once(self):
        with tempfile.TemporaryDirectory() as d:
            db = DB(os.path.join(d, "x.sqlite"))
            e = entry_from(fake_chart(jump=0.06))
            a = alerts.for_entry(e, CFG)[0]
            self.assertTrue(db.new_alert(a))
            self.assertFalse(db.new_alert(a))
            db.close()


class AgentTests(unittest.TestCase):
    def _run(self, llm, force=False, db=None):
        e = entry_from(fake_chart())
        res, notas = agents.run_ai(llm, [e], 1, db, CFG, force=force)
        return e, res, notas

    def test_ai_output_is_validated_and_cached(self):
        good = {"tipo": "opinion", "texto": "El rendimiento luce atractivo frente a su historia.", "fuentes": ["D"]}
        bad = {"tipo": "hecho", "texto": "El precio objetivo es 55.", "fuentes": ["P"]}
        invented = {"tipo": "estimacion", "texto": "Subira a 48.30 pesos.", "fuentes": ["P"]}
        spec = {"emisoras": {"TEST1": [good, bad, invented]}}
        coord = {"resumen": [{"tipo": "hecho", "texto": "Dia tranquilo.", "fuentes": ["TEST1:P"]}],
                 "emisoras": {"TEST1": {"razones": [good], "confianza": "alta"}}}
        with tempfile.TemporaryDirectory() as d:
            db = DB(os.path.join(d, "x.sqlite"))
            llm = FakeLLM([spec, spec, spec, coord])
            e, resumen, _ = self._run(llm, db=db)
            self.assertEqual(llm.calls, 4)  # 3 especialistas + coordinador, todas las emisoras juntas
            self.assertEqual(len(e["ia"]["secciones"]["fundamental"]), 1)
            self.assertEqual(len(e["descartados"]), 6)
            self.assertEqual(len(resumen), 1)
            final = agents.finalize(e, CFG, db)
            self.assertEqual(final["confianza"]["nivel"], "alta")
            self.assertTrue(all(i["tipo"] in validate.TIPOS for s in final["secciones"].values() for i in s))
            # misma informacion otra vez: no se repite el analisis ni se gasta IA
            llm2 = FakeLLM([])
            e2, _, notas = self._run(llm2, db=db)
            self.assertEqual(llm2.calls, 0)
            self.assertTrue(e2["reutilizado"])
            self.assertIn("reutilizo", notas[0])
            db.close()

    def test_without_keys_or_when_ai_fails(self):
        with tempfile.TemporaryDirectory() as d:
            db = DB(os.path.join(d, "x.sqlite"))
            e, res, notas = self._run(None, db=db)
            self.assertIsNone(res)
            self.assertIn("sin IA", notas[0])
            final = agents.finalize(e, CFG, db)
            self.assertTrue(final["secciones"]["mercado"])
            self.assertEqual(final["confianza"]["nivel"], "media")
            llm = FakeLLM([LLMUnavailable("429")] * 4)
            e, res, notas = self._run(llm, db=db, force=True)
            self.assertEqual(len(notas), 4)
            db.close()


class McpTests(unittest.TestCase):
    def test_initialize_and_list(self):
        r = mcp_server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
        self.assertEqual(r["result"]["serverInfo"]["name"], "radar-bursatil")
        r = mcp_server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        self.assertIn("get_quote", [t["name"] for t in r["result"]["tools"]])
        self.assertIsNone(mcp_server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        r = mcp_server.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "comprar"}})
        self.assertIn("error", r)


if __name__ == "__main__":
    unittest.main()
