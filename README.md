# Stock & ETF Screener (Dashboard Local Modular y Portable)

Dashboard local de escritorio en modo oscuro para filtrar acciones subyacentes del mercado estadounidense y explorar de forma jerárquica (**Padre → Hijos**) sus **ETFs asociados** (*Single-Stock* apalancados/inversos, *Sector* e *Index*), con control obligatorio de liquidez, **Monitor RSI(14) Multi-Temporalidad (`1H · 4H · 1D · 1W`)** y comparativa de **Volatility Decay** (1D, 1W, 1M).

---

## Instalación y Uso Rápido (3 Pasos — sin conocimientos técnicos)

### Opción recomendada: Carpeta portable con `uv`
No necesitas instalar Python manualmente ni configurar variables de entorno.

1. **Descarga y descomprime** la carpeta `stock-etf-screener` en cualquier ubicación de tu computadora (por ejemplo, `Documentos`).
2. **Haz doble clic** en el lanzador de tu sistema operativo:
   * **Windows:** `scripts\Iniciar_Screener.bat`
   * **macOS:** `scripts/Iniciar_Screener.command` *(la primera vez, si macOS lo bloquea, haz clic derecho → **Abrir** o ejecuta `chmod +x scripts/Iniciar_Screener.command` en Terminal)*.
3. **Espera unos segundos la primera vez:** el lanzador instalará `uv` si no está presente, preparará el entorno aislado y abrirá automáticamente el dashboard en tu navegador (`http://localhost:8501`).

> Los siguientes arranques serán casi instantáneos y todos los filtros operan en milisegundos contra la caché SQLite local.

---

## Configurar API Key Gratuita de Finnhub (Opcional)

El screener funciona **sin ninguna API key** usando la consulta en lote de TradingView Scanner para precios, cambios intradía/pre-market, RVOL, volumen en dólares, beta y rendimientos (1D, 1W, 1M).

Si además deseas ver la **próxima fecha de *earnings***, el **EPS estimado** y las **noticias recientes** de cada acción:

1. Crea una cuenta gratuita en [finnhub.io](https://finnhub.io/) y copia tu **API Key** personal del panel de usuario.
2. En el dashboard, abre la pestaña **Configuración y Catálogo**.
3. Pega tu clave en **API Key personal de Finnhub**, haz clic en **Guardar API Key** y luego en **Probar conexión Finnhub**.
4. Haz clic en **Actualizar datos de mercado** para enriquecer las acciones.

> **Seguridad:** Tu clave se guarda **únicamente en tu computadora** dentro de `config/user_settings.json`, un archivo ignorado por `.gitignore`. Nunca se incluye en el código fuente.

---

## Catálogo Remoto y Tickers Personalizados

* **Catálogo base:** `data/catalog_etfs.json` contiene el mapa inicial Acción ↔ ETFs (NVDA, TSLA, AMD, MU, MSTR, COIN, AAPL, MSFT, META, AMZN, GOOGL, PLTR y sus ETFs vinculados).
* **Sincronización remota con respaldo offline:** En la pestaña **Configuración y Catálogo** puedes pegar la URL pública (*raw* de GitHub) de un `catalog_etfs.json`. Al iniciar o pulsar **Sincronizar catálogo ahora**, el sistema descarga y valida el esquema (timeout 5 s). Si falla la red o el archivo es inválido, utiliza automáticamente el respaldo local sin bloquear el arranque.
* **Tickers propios:** Puedes añadir tickers mediante el formulario rápido o el editor/importador JSON. Se guardan en `config/custom_catalog.json` y se fusionan con el catálogo base sin sobrescribirse al actualizar.

---

## Cómo Actualizar el Dashboard (sin perder tu configuración)

* **Actualizaciones del catálogo (acciones, ETFs, sub-segmentos):** son automáticas en cada inicio desde la URL remota de GitHub.
* **Actualizaciones del código (instalación portable desde ZIP):** tienes 3 formas seguras que **nunca tocan `config/` ni `market_cache.db`**:
  1. **Desde el propio dashboard (sin tokens):** descarga el nuevo ZIP en GitHub (*Code → Download ZIP*), abre **Configuración y Catálogo → 5. Actualización de la Aplicación → Actualizar desde archivo ZIP**, selecciona el `.zip` y pulsa **Aplicar actualización desde ZIP**.
  2. **Arrastrar y soltar en Windows:** arrastra el `.zip` descargado encima de `scripts\Actualizar_desde_ZIP.bat` (o guárdalo como `update.zip` en la raíz del proyecto y abre `Iniciar_Screener.bat`).
  3. **Directo desde GitHub en 1 clic:** en **Configuración y Catálogo → Actualización directa desde GitHub**, ingresa opcionalmente un token de solo lectura (si el repo es privado) y pulsa **Descargar y actualizar ahora**. *(Si clonaste con `git clone`, `Iniciar_Screener.bat` / `.command` ejecuta `git pull --ff-only` automáticamente).*

---

## Empaquetado como Instalador Tradicional de Windows (`.exe`)

Para distribuir un instalador clásico de Windows con accesos directos en Escritorio y Menú Inicio:

1. En Windows, abre PowerShell en la raíz del proyecto y ejecuta:
   ```powershell
   .\build\build_windows.ps1
   ```
   Esto genera `dist\StockETFScreener\StockETFScreener.exe` usando PyInstaller en modo `--onedir` con todos los recursos de Streamlit, `data/` y `.streamlit/`.
2. Abre `build\installer.iss` con [Inno Setup](https://jrsoftware.org/isinfo.php) y compílalo para generar el instalador en `build\output\StockETFScreener_Setup_1.0.0.exe`.

> **Nota sobre Windows SmartScreen:** Si distribuyes el instalador `.exe` sin un certificado comercial de firma de código (*Code Signing*), Windows Defender SmartScreen puede mostrar la pantalla *"Windows protegió su PC"* la primera vez. El usuario solo debe hacer clic en **Más información → Ejecutar de todas formas** (o usar la vía portable con `Iniciar_Screener.bat`, que no dispara falsos positivos de antivirus).

---

## Arquitectura para Desarrolladores

El motor de negocio (`core/`) está **100% desacoplado de Streamlit** (`ui/`), de modo que exactamente la misma lógica puede reutilizarse en bots de Telegram/Discord o en una API web (FastAPI + React):

```text
stock-etf-screener/
├── core/                  # Motor headless (cero dependencias de UI)
│   ├── models.py          # Esquemas Pydantic y resolución de rutas (PyInstaller/portable)
│   ├── catalog.py         # Carga, validación, sync remoto con fallback offline y fusión local
│   ├── cache.py           # Caché SQLite (snapshots + histórico corto + earnings)
│   ├── fetcher.py         # Cliente en lote TradingView Scanner + cliente opcional Finnhub
│   ├── screener.py        # Filtros cuantitativos, liquidez de ETFs y cálculo de volatility decay
│   └── exporter.py        # Exportación a CSV y Markdown
├── ui/                    # Frontend local en Streamlit (modo oscuro)
├── data/                  # Catálogo relacional base (catalog_etfs.json)
├── scripts/               # Lanzadores portables (.bat y .command)
├── build/                 # Scripts de PyInstaller e Inno Setup
└── tests/                 # Pruebas unitarias del motor core/
```

### Comandos útiles
```bash
# Instalar dependencias con uv
uv sync

# Ejecutar pruebas unitarias del motor core/
uv run pytest -v

# Iniciar la aplicación localmente
uv run python run_app.py
```
