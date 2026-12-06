"""IA gratuita: Google Gemini (principal) y Groq (respaldo), por su API REST.

Las claves se leen SOLO de variables de entorno (secretos de GitHub):
  GEMINI_API_KEY, GROQ_API_KEY
Si no hay ninguna clave, el Radar funciona en modo "sin IA" (solo datos y reglas).
A la IA solo se le mandan datos publicos de mercado, nunca tu portafolio.
"""
import json
import os
import re
import time

from .net import FetchError, fetch_json

GEMINI = "https://generativelanguage.googleapis.com/v1beta"
GROQ = "https://api.groq.com/openai/v1"


class LLMUnavailable(Exception):
    pass


class LLM:
    def __init__(self, cfg, db, max_calls_run):
        self.cfg = cfg
        self.db = db
        self.gkey = os.environ.get("GEMINI_API_KEY", "").strip()
        self.qkey = os.environ.get("GROQ_API_KEY", "").strip()
        self.max_day = cfg["limites"]["llamadas_ia_por_dia"]
        self.max_run = max_calls_run
        self.calls = 0
        self.tokens = 0
        self.models_used = set()
        self._gmodel = None
        self._last = 0.0

    @property
    def available(self):
        return bool(self.gkey or self.qkey)

    def _budget_ok(self):
        return self.calls < self.max_run and self.db.ia_calls_today() < self.max_day

    def _pace(self):
        # los planes gratis limitan peticiones por minuto: dejo al menos 5 s entre llamadas
        wait = 5 - (time.time() - self._last)
        if wait > 0:
            time.sleep(wait)
        self._last = time.time()

    def _gemini_model(self):
        if self._gmodel:
            return self._gmodel
        want = os.environ.get("GEMINI_MODEL") or self.cfg["ia"]["gemini_modelo"]
        try:
            j = fetch_json(GEMINI + "/models?pageSize=200", headers={"x-goog-api-key": self.gkey})
            names = [m["name"].split("/", 1)[1] for m in j.get("models", [])
                     if "generateContent" in m.get("supportedGenerationMethods", [])]
        except FetchError:
            names = []
        if not names or want in names:
            self._gmodel = want
        else:
            flash = [n for n in names if "flash" in n and not re.search(r"preview|exp|tts|image|live|audio|lite", n)]
            flash.sort(key=lambda n: [float(x) for x in re.findall(r"\d+(?:\.\d+)?", n)] or [0], reverse=True)
            self._gmodel = flash[0] if flash else names[0]
        return self._gmodel

    def _gemini(self, system, user):
        model = self._gemini_model()
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2},
        }
        j = fetch_json(GEMINI + "/models/" + model + ":generateContent",
                       headers={"x-goog-api-key": self.gkey}, data=body, timeout=200, retries=0)
        cand = (j.get("candidates") or [{}])[0]
        parts = (cand.get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts)
        if not text:
            raise FetchError("Gemini sin texto (" + str(cand.get("finishReason")) + ")")
        um = j.get("usageMetadata") or {}
        return text, int(um.get("totalTokenCount") or 0), "gemini", model

    def _groq(self, system, user):
        model = os.environ.get("GROQ_MODEL") or self.cfg["ia"]["groq_modelo"]
        body = {"model": model, "temperature": 0.2, "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        j = fetch_json(GROQ + "/chat/completions", headers={"Authorization": "Bearer " + self.qkey},
                       data=body, timeout=200, retries=0)
        text = j["choices"][0]["message"]["content"]
        return text, int((j.get("usage") or {}).get("total_tokens") or 0), "groq", model

    def ask_json(self, system, user):
        """Devuelve un dict. Lanza LLMUnavailable si no hay claves, presupuesto o respuesta valida."""
        if not self.available:
            raise LLMUnavailable("sin claves de IA")
        if not self._budget_ok():
            raise LLMUnavailable("se alcanzo el limite de llamadas de IA")
        errors = []
        for fn, ok in ((self._gemini, self.gkey), (self._groq, self.qkey)):
            if not ok:
                continue
            self._pace()
            try:
                text, toks, prov, model = fn(system, user)
            except (FetchError, KeyError, IndexError, ValueError) as e:
                errors.append(str(e)[:200])
                continue
            self.calls += 1
            self.tokens += toks
            self.models_used.add(prov + ":" + model)
            self.db.add_ia_usage(prov, model, toks)
            try:
                return _parse_json(text)
            except ValueError as e:
                errors.append(prov + ": JSON invalido " + str(e)[:80])
        raise LLMUnavailable("; ".join(errors) or "sin respuesta")


def _parse_json(text):
    t = text.strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", t)
    obj = json.loads(t)
    if not isinstance(obj, dict):
        raise ValueError("no es un objeto")
    return obj
