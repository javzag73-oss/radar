# Radar Bursátil (Mis FIBRAs $100)

Agente de inteligencia de mercado **gratis**: cada día hábil revisa tus FIBRAs, acciones y ETFs de México y EE. UU., guarda el historial, genera alertas y un reporte que la app lee en la pestaña **Radar**.

- **Datos**: Yahoo Finance (precios, dividendos, fundamentales), Google News (noticias con medio y fecha), Banxico (tipo de cambio FIX, opcional).
- **IA**: Google Gemini gratis (principal) y Groq gratis (respaldo). Sin claves funciona igual, en modo "sin IA".
- **Servidor**: GitHub Actions (gratis) corre a las 4:30 p. m. (hora de Mazatlán), de lunes a viernes. GitHub Pages publica el reporte.
- **Cero operaciones**: no compra, no vende, no se conecta a tu casa de bolsa.

## Cómo trabaja

| Agente | Qué hace | Cómo |
|---|---|---|
| Market Scanner | Precio, cambio del día/mes/año, rango de 52 semanas, volumen fuera de lo normal | Reglas (sin IA) |
| Fundamental Analyst | Dividendos de 12 meses, P/U, P/VL, ROE, márgenes, deuda | Datos y lectura de la IA |
| News Intelligence | Titulares recientes con medio, fecha y enlace | Datos y lectura de la IA |
| Risk Manager | Volatilidad, caída máxima, liquidez, tipo de cambio, correlaciones y escenarios negativos | Datos y lectura de la IA |
| Coordinador | Razones de interés, nivel de confianza y resumen del día | IA validada |

**Reglas de seguridad** (en `radar_bursatil/validate.py`):

- Cada frase dice si es **hecho**, **estimación** u **opinión**, y cita sus fuentes.
- Si la IA menciona un número que no está en los datos, la frase se descarta.
- Se descartan las frases del tipo "compra ya" o "precio objetivo".
- La confianza final es la más baja de dos: la que da la IA y la que sale de qué tan completos y recientes son los datos.
- Si nada cambió desde el último análisis (menos de 20 h), se reutiliza y no se gasta IA.
- Límites: 6 llamadas de IA por corrida y 30 por día.
- Las claves viven solo en los *Secrets* de GitHub. Nunca van en la app ni en el reporte.
- Tu portafolio **no sale de tu teléfono**. El reporte es público y solo tiene datos de mercado.

## Puesta en marcha (una sola vez, unos 15 minutos)

1. Crea una cuenta gratis en <https://github.com>.
2. Crea un repositorio nuevo, por ejemplo `radar`. Ponlo **público**, porque Pages es gratis en repositorios públicos.
3. Sube **solo** estas carpetas: `radar/`, `docs/` y `.github/`. Usa **Add file → Upload files** y arrástralas. **No subas la carpeta `app/`** (tiene la llave para firmar tu APK).
4. Saca tus claves gratis:
   - **Gemini**: entra a <https://aistudio.google.com/apikey> y elige "Create API key".
   - **Groq** (respaldo, opcional): entra a <https://console.groq.com/keys>.
   - **Banxico** (opcional): pide el token en <https://www.banxico.org.mx/SieAPIRest/service/v1/token>.
5. En el repositorio entra a **Settings → Secrets and variables → Actions → New repository secret**. Crea `GEMINI_API_KEY` y, si los tienes, `GROQ_API_KEY` y `BANXICO_TOKEN`.
6. En **Settings → Pages** elige "Deploy from a branch", rama `main` y carpeta `/docs`. Guarda. Tu reporte quedará en `https://TU-USUARIO.github.io/radar/radar.json`.
7. En **Actions → Radar Bursatil → Run workflow** córrelo la primera vez.
8. En la app, abre la pestaña **Radar → Configurar** y pega `https://TU-USUARIO.github.io/radar/radar.json`.

## Investigar una emisora cuando quieras

Desde la app de GitHub o desde el navegador: **Actions → Radar Bursatil → Run workflow**. Escribe el ticker (por ejemplo `GMEXICOB`, `FIBRAPL14` o `PG`) y dale **Run**. En 2 o 3 minutos aparece en la pestaña Radar con la etiqueta "bajo demanda".

## En tu computadora (opcional)

```
cd radar
python -m radar_bursatil daily --no-llm
python -m radar_bursatil investigate WALMEX
python -m unittest discover -s tests
```

### Servidor MCP (por ejemplo, para Claude Desktop)

Expone `get_quote`, `get_dividends`, `get_fundamentals`, `get_news`, `get_fx` y `get_radar_report`. Todas son de solo lectura.

```json
"mcpServers": {
  "radar-bursatil": { "command": "python", "args": ["-m", "radar_bursatil.mcp_server"], "cwd": "C:\\ruta\\a\\radar" }
}
```

## Limitaciones honestas

- Yahoo Finance es una fuente **no oficial** y gratuita. A veces falla o trae datos con retraso. Cada dato lleva su fecha.
- En las FIBRAs, los "dividendos" de Yahoo son distribuciones que pueden incluir reembolso de capital.
- Google News encuentra notas por nombre. A veces trae notas que no tienen que ver con la empresa.
- La IA gratis puede cambiar sus límites. Si se acaban, el Radar sigue en modo "sin IA".
- Esto es información educativa, **no asesoría de inversión**.
