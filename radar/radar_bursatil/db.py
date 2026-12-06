"""Base de datos historica (SQLite). Se guarda en el repositorio para conservar el historial."""
import datetime as dt
import json
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS precios (
  ticker TEXT, precio REAL, moneda TEXT, as_of TEXT, fuente TEXT, obtenido TEXT,
  PRIMARY KEY (ticker, as_of));
CREATE TABLE IF NOT EXISTS fundamentales (
  ticker TEXT, datos TEXT, fuente TEXT, obtenido TEXT, PRIMARY KEY (ticker, obtenido));
CREATE TABLE IF NOT EXISTS noticias (
  id TEXT PRIMARY KEY, ticker TEXT, titulo TEXT, medio TEXT, publicado TEXT, url TEXT, visto TEXT);
CREATE TABLE IF NOT EXISTS investigaciones (
  id INTEGER PRIMARY KEY AUTOINCREMENT, tipo TEXT, alcance TEXT, inicio TEXT, fin TEXT,
  modo TEXT, modelo TEXT, huella TEXT, llamadas_ia INTEGER DEFAULT 0, tokens INTEGER DEFAULT 0,
  estado TEXT, nota TEXT);
CREATE TABLE IF NOT EXISTS hallazgos (
  investigacion INTEGER, ticker TEXT, agente TEXT, categoria TEXT, tipo TEXT, texto TEXT,
  fuentes TEXT, valido INTEGER, motivo TEXT);
CREATE TABLE IF NOT EXISTS analisis (
  ticker TEXT, huella TEXT, investigacion INTEGER, creado TEXT, datos TEXT,
  PRIMARY KEY (ticker, huella));
CREATE TABLE IF NOT EXISTS alertas (
  id TEXT PRIMARY KEY, ticker TEXT, tipo TEXT, texto TEXT, creada TEXT);
CREATE TABLE IF NOT EXISTS uso_ia (
  dia TEXT, proveedor TEXT, modelo TEXT, llamadas INTEGER, tokens INTEGER,
  PRIMARY KEY (dia, proveedor, modelo));
"""


def now_iso():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


class DB:
    def __init__(self, path):
        self.c = sqlite3.connect(path)
        self.c.executescript(SCHEMA)

    def close(self):
        self.c.commit()
        self.c.close()

    # ---- datos ----
    def save_price(self, ticker, m, chart):
        self.c.execute("INSERT OR REPLACE INTO precios VALUES (?,?,?,?,?,?)",
                       (ticker, m["precio"], m["moneda"], chart["as_of"], chart["source"], now_iso()))

    def save_fundamentals(self, ticker, f):
        self.c.execute("INSERT OR REPLACE INTO fundamentales VALUES (?,?,?,?)",
                       (ticker, json.dumps(f, ensure_ascii=False), f.get("source"), now_iso()))

    def save_news(self, ticker, items):
        """Guarda los titulares y devuelve solo los que no se habian visto antes."""
        nuevos = []
        for n in items:
            cur = self.c.execute("INSERT OR IGNORE INTO noticias VALUES (?,?,?,?,?,?,?)",
                                 (n["id"], ticker, n["titulo"], n["medio"], n["publicado"], n["url"], now_iso()))
            if cur.rowcount == 1:
                nuevos.append(n)
        return nuevos

    def has_history(self, ticker):
        return self.c.execute("SELECT 1 FROM precios WHERE ticker=? LIMIT 1", (ticker,)).fetchone() is not None

    # ---- investigaciones ----
    def start(self, tipo, alcance, huella):
        cur = self.c.execute(
            "INSERT INTO investigaciones (tipo, alcance, inicio, huella, estado) VALUES (?,?,?,?,?)",
            (tipo, alcance, now_iso(), huella, "en curso"))
        self.c.commit()
        return cur.lastrowid

    def finish(self, inv, modo, modelo, llamadas, tokens, estado, nota=""):
        self.c.execute("UPDATE investigaciones SET fin=?, modo=?, modelo=?, llamadas_ia=?, tokens=?, estado=?, nota=? WHERE id=?",
                       (now_iso(), modo, modelo, llamadas, tokens, estado, nota, inv))
        self.c.commit()

    def save_finding(self, inv, ticker, agente, categoria, item, valido, motivo=""):
        self.c.execute("INSERT INTO hallazgos VALUES (?,?,?,?,?,?,?,?,?)",
                       (inv, ticker, agente, categoria, item.get("tipo"), item.get("texto"),
                        json.dumps(item.get("fuentes", [])), 1 if valido else 0, motivo))

    def cached_analysis(self, ticker, huella, max_hours):
        r = self.c.execute("SELECT creado, datos FROM analisis WHERE ticker=? AND huella=?", (ticker, huella)).fetchone()
        if not r:
            return None
        creado = dt.datetime.fromisoformat(r[0])
        if (dt.datetime.now(dt.timezone.utc) - creado).total_seconds() > max_hours * 3600:
            return None
        return json.loads(r[1])

    def save_analysis(self, ticker, huella, inv, datos):
        self.c.execute("INSERT OR REPLACE INTO analisis VALUES (?,?,?,?,?)",
                       (ticker, huella, inv, now_iso(), json.dumps(datos, ensure_ascii=False)))

    def last_investigation(self, ticker):
        r = self.c.execute("SELECT MAX(creado) FROM analisis WHERE ticker=?", (ticker,)).fetchone()
        return r[0] if r else None

    # ---- alertas ----
    def new_alert(self, a):
        cur = self.c.execute("INSERT OR IGNORE INTO alertas VALUES (?,?,?,?,?)",
                             (a["id"], a["ticker"], a["tipo"], a["texto"], now_iso()))
        return cur.rowcount == 1

    # ---- limites de IA ----
    def ia_calls_today(self):
        dia = dt.date.today().isoformat()
        r = self.c.execute("SELECT COALESCE(SUM(llamadas),0) FROM uso_ia WHERE dia=?", (dia,)).fetchone()
        return r[0]

    def add_ia_usage(self, proveedor, modelo, tokens):
        dia = dt.date.today().isoformat()
        self.c.execute("INSERT INTO uso_ia VALUES (?,?,?,1,?) ON CONFLICT(dia,proveedor,modelo) "
                       "DO UPDATE SET llamadas=llamadas+1, tokens=tokens+excluded.tokens",
                       (dia, proveedor, modelo, tokens))
        self.c.commit()
