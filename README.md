<div align="center">

# Price Monitor

**Sigue los precios de cualquier tienda en línea y te avisa por Telegram solo cuando un descuento es real.**

Revisa cada producto por su cuenta, guarda su historial y compara cada precio con su precio habitual
de los últimos 60 días: así distingue una bajada real de un "descuento" que solo deshace una subida.
Varios usuarios, panel web en español e inglés, reportes PDF y Excel, y un despliegue con Docker
Compose listo para un servidor.

[![CI](https://github.com/IrvinSegura/PriceMonitor/actions/workflows/ci.yml/badge.svg)](https://github.com/IrvinSegura/PriceMonitor/actions/workflows/ci.yml)
![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-panel%20web-009688?logo=fastapi&logoColor=white)
![SQLAlchemy 2 + Alembic](https://img.shields.io/badge/SQLAlchemy%202-Alembic-D71F00?logo=sqlalchemy&logoColor=white)
![PostgreSQL 17 | SQLite](https://img.shields.io/badge/PostgreSQL%2017%20%7C%20SQLite-4169E1?logo=postgresql&logoColor=white)
![Playwright](https://img.shields.io/badge/Playwright-Chromium-2EAD33?logo=playwright&logoColor=white)
![Telegram](https://img.shields.io/badge/alertas-Telegram-26A5E4?logo=telegram&logoColor=white)
![Docker Compose](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white)
![mypy](https://img.shields.io/badge/mypy-checked-2A6DB2)
![Ruff](https://img.shields.io/badge/lint-Ruff-D7FF64?logo=ruff&logoColor=black)

[Funcionalidades](#funcionalidades) ·
[La app en imágenes](#la-app-en-imágenes) ·
[Inicio rápido](#inicio-rápido) ·
[Descuentos falsos](#cómo-se-detectan-los-descuentos-falsos) ·
[Servidor](#en-un-servidor) ·
[Pruebas](#pruebas-y-revisiones)

<br>

<img src="docs/screenshots/product-fake-discount.png" alt="La página de un producto con un descuento falso: la tienda lo subió a 6,499 MXN y luego lo 'rebajó' a su precio habitual de 4,999 MXN; la gráfica muestra el pico, el precio habitual y el precio objetivo" width="100%">

<sub>Un descuento falso detectado: la tienda subió los audífonos a 6,499 MXN y luego los "rebajó" a su precio habitual. La gráfica, el veredicto y las alertas salen del mismo historial.</sub>

</div>

---

## Tabla de contenido

- [Resumen](#resumen)
- [La app en imágenes](#la-app-en-imágenes)
- [Funcionalidades](#funcionalidades)
- [Stack tecnológico](#stack-tecnológico)
- [Inicio rápido](#inicio-rápido)
  - [Con Docker Compose y PostgreSQL](#con-docker-compose-y-postgresql)
  - [Smart App Control de Windows](#smart-app-control-de-windows)
- [En un servidor](#en-un-servidor)
- [Comandos](#comandos)
- [Cómo se detectan los descuentos falsos](#cómo-se-detectan-los-descuentos-falsos)
- [El panel web](#el-panel-web)
  - [Idiomas](#idiomas)
  - [Administración y reportes](#administración-y-reportes)
- [Base de datos y migraciones](#base-de-datos-y-migraciones)
- [Configurar Telegram](#configurar-telegram)
- [Cuentas e inicio de sesión](#cuentas-e-inicio-de-sesión)
  - [Inicio de sesión con Google](#inicio-de-sesión-con-google)
  - [Inicio de sesión con Facebook](#inicio-de-sesión-con-facebook)
- [Comandos de Telegram](#comandos-de-telegram)
- [Tiendas probadas](#tiendas-probadas)
- [Cuando no se encuentra el precio](#cuando-no-se-encuentra-el-precio)
- [Estructura del proyecto](#estructura-del-proyecto)
- [Pruebas y revisiones](#pruebas-y-revisiones)
- [Uso responsable](#uso-responsable)

## Resumen

| | |
|---|---|
| **Problema** | Las tiendas suben un precio unos días antes de una venta y luego lo "rebajan" al precio de siempre. Un aviso que solo compara con la revisión anterior celebra esa rebaja como si fuera real. |
| **Solución** | Cada precio se compara con el **precio habitual** del producto (la mediana diaria de los últimos 60 días). Cada revisión recibe un veredicto (descuento real, descuento falso, precio habitual, aprendiendo precios) y solo los cambios que importan generan una alerta. |
| **Para quién** | Quien sigue productos en varias tiendas y quiere un aviso cuando de verdad conviene comprar, solo o con su familia o equipo: cada persona tiene sus productos, objetivos y alertas. |
| **Cómo se usa** | Agrega productos desde el panel web, el bot de Telegram o la línea de comandos. El monitor revisa cada N minutos y avisa por Telegram; el panel muestra el historial, el veredicto y los reportes. |

> [!NOTE]
> Las capturas usan datos de demostración: tiendas ficticias (`*.example`) y personas inventadas. Los
> precios, veredictos y alertas sí son reales: salen de correr el verificador de la app durante 120 días
> simulados.

## La app en imágenes

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/dashboard.png" alt="El resumen: cada producto con su veredicto, precio actual, precio habitual y la tendencia de 30 días"></td>
    <td width="50%"><img src="docs/screenshots/product.png" alt="Un descuento real: la cafetera bajó 15% bajo su precio habitual y llegó al precio objetivo"></td>
  </tr>
  <tr>
    <td align="center"><b>Resumen</b>: veredicto, precio actual y habitual, tendencia y filtros</td>
    <td align="center"><b>Descuento real</b>: 15% bajo su precio habitual y en el objetivo</td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/screenshots/telegram-alert.png" alt="Dos alertas del bot: un descuento falso y un descuento real que llegó al objetivo"></td>
    <td width="50%"><img src="docs/screenshots/add-product.png" alt="Agregar producto: URL, nombre, precio objetivo, la tienda por explorar y el botón para marcadores"></td>
  </tr>
  <tr>
    <td align="center"><b>Alertas en Telegram</b>: el bot dice si el descuento es real o no</td>
    <td align="center"><b>Agregar producto</b> desde cualquier tienda, con un marcador</td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/screenshots/report-pdf.png" alt="Primera página del reporte PDF: la cuenta, cifras clave y cada producto con sus precios y veredicto"></td>
    <td width="50%"><img src="docs/screenshots/report-pdf-product.png" alt="Un producto en el reporte PDF: sus precios, la gráfica de su precio y cada cambio"></td>
  </tr>
  <tr>
    <td align="center"><b>Reporte PDF</b>: resumen y productos</td>
    <td align="center"><b>Reporte PDF</b>: cada producto con su gráfica</td>
  </tr>
</table>

<details>
<summary><b>Más capturas</b>: modo oscuro, celular, inicio de sesión, administración y Excel</summary>

<br>

<table>
  <tr>
    <td width="70%"><img src="docs/screenshots/dashboard-dark.png" alt="El resumen en modo oscuro"></td>
    <td width="30%" align="center"><img src="docs/screenshots/mobile.png" alt="El resumen en un celular" width="260"></td>
  </tr>
  <tr>
    <td align="center"><b>Modo oscuro</b>: sigue al dispositivo o se elige en el menú</td>
    <td align="center"><b>En el celular</b>: todo funciona sin JavaScript</td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/screenshots/sign-in.png" alt="Inicio de sesión con Google, Facebook o un enlace del bot"></td>
    <td width="50%"><img src="docs/screenshots/admin-users.png" alt="Administración de usuarios: aprobar, rechazar, bloquear y dar el rol de administrador"></td>
  </tr>
  <tr>
    <td align="center"><b>Inicio de sesión</b> con Google, Facebook o el bot</td>
    <td align="center"><b>Usuarios</b>: aprobar, bloquear y dar el rol de administrador</td>
  </tr>
</table>

<img src="docs/screenshots/admin-alerts.png" alt="Administración de alertas: cada alerta enviada, a quién, por qué motivos y si se entregó">

<sub><b>Alertas</b>: cada alerta enviada, a quién, con sus motivos y si se entregó.</sub>

<img src="docs/screenshots/report-excel.png" alt="La hoja Suscripciones del reporte Excel: una fila por producto con su tienda, estado, precios y veredicto">

<sub><b>Reporte Excel</b>: la hoja de suscripciones, con tablas filtrables (también hay hojas de resumen, historial de precios y alertas).</sub>

</details>

## Funcionalidades

- **Detecta descuentos falsos.** Cada precio se compara con el precio habitual del producto: la mediana de su precio diario en los últimos 60 días. Si una tienda subió el precio y luego lo "rebajó" al de siempre, la alerta lo dice en vez de celebrarlo.
- **Panel web.** Una app FastAPI con una barra lateral de tus productos, un resumen con el veredicto de cada uno que se filtra y ordena, la gráfica del historial con su precio habitual y tu objetivo, y las alertas enviadas. Desde ahí también se agregan, pausan, cambian de objetivo y dejan de seguir productos.
- **Funciona en la mayoría de las tiendas sin configurar nada.** Lee el precio del JSON-LD de schema.org, las meta etiquetas de Open Graph o de producto y microdata, que las tiendas grandes publican para los buscadores, y del diseño de página de Amazon, que no tiene nada de eso. Un selector CSS cubre el resto. Ver [Tiendas probadas](#tiendas-probadas).
- **Precios hechos con JavaScript.** Cuando una página se descarga bien pero su HTML no trae el precio, se renderiza en Chromium sin interfaz (Playwright) y se vuelve a leer. El producto queda marcado como "necesita el navegador" y las siguientes revisiones se saltan la descarga inútil.
- **Alertas que importan.** Llega una alerta cuando el precio alcanza tu objetivo, baja al menos X% desde la revisión anterior o toca su mínimo registrado. La del objetivo se manda una vez cada vez que el precio llega ahí (también si pones un objetivo que el precio ya cumple), no en cada revisión.
- **Las alertas no se pierden.** Se guardan antes de enviarse. Si Telegram falla, se reintentan en las siguientes rondas durante 24 horas; después se marcan como "No entregada" en el panel y en el log, porque una alerta de precio de hace un día ya no sirve.
- **No se mezclan monedas.** Un precio solo se compara con precios en la misma moneda. Si una tienda cambia de MXN a USD, esa revisión no manda alerta y el historial empieza de nuevo en la moneda nueva.
- **Varios usuarios.** Cada persona tiene su cuenta con sus productos, objetivos y alertas, que llegan a su chat de Telegram. Los manejan desde el bot o el panel, donde inician sesión con Google, Facebook o un enlace de un solo uso que manda el bot. Quien es nuevo puede registrarse en el panel y se le guía para conectar el bot. Los administradores aprueban, bloquean e invitan personas. Por defecto un administrador aprueba cada cuenta nueva; también puede abrirse a todos o pedir invitación. Ver [Cuentas e inicio de sesión](#cuentas-e-inicio-de-sesión).
- **Se maneja desde Telegram.** Mientras `run` está corriendo, cada usuario agrega, lista, revisa, pausa y quita sus productos con comandos del bot.
- **Se queda en internet público.** Las URLs de productos vienen de los usuarios, así que cada descarga, cada salto de redirección y cada petición del navegador se revisa contra las direcciones a las que resuelve su host: nadie puede hacer que el monitor descargue tu router, el contenedor de la base de datos o un endpoint de metadatos de la nube.
- **Scraping respetuoso.** Sigue robots.txt (RFC 9309) en cada redirección y navegación del navegador, espacia las peticiones a la misma tienda, limita la concurrencia y reintenta errores temporales con espera creciente (respetando `Retry-After`).
- **Asíncrono.** Las páginas se descargan en paralelo con `httpx` + `asyncio`, y el análisis del HTML corre fuera del event loop.
- **Dinero exacto.** Los precios se guardan como centavos enteros (64 bits, así caben pesos y otras monedas de valores altos) y se manejan como `Decimal`, nunca como flotantes.
- **SQLite o PostgreSQL, con migraciones.** SQLite no necesita configuración; PostgreSQL corre con Docker Compose. Las migraciones de Alembic actualizan el esquema, incluidas las bases creadas por versiones anteriores.

## Stack tecnológico

| Capa | Tecnología |
| --- | --- |
| Lenguaje | Python 3.12+ |
| Scraping | httpx, BeautifulSoup, Playwright (opcional, Chromium sin interfaz) |
| Datos | SQLAlchemy 2 + Alembic, SQLite o PostgreSQL 17 |
| Panel web | FastAPI, Jinja2, Authlib (Google y Facebook), SQLAdmin, gráficas SVG hechas en el servidor |
| Reportes | reportlab (PDF) y openpyxl (Excel) |
| Tareas | APScheduler y un bot de Telegram con long polling |
| CLI y configuración | Typer + Rich, pydantic-settings |
| Despliegue | Docker Compose: PostgreSQL, monitor, panel, navegador aislado y respaldos diarios |
| Calidad | pytest, Ruff, mypy, GitHub Actions |

## Inicio rápido

```bash
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev,dashboard,browser]"   # Windows
# .venv/bin/python -m pip install -e ".[dev,dashboard,browser]"     # macOS / Linux
.venv\Scripts\python -m playwright install chromium               # unos 120 MB, una vez
copy .env.example .env                                      # cp en macOS / Linux
```

```bash
python -m price_monitor add "https://store.example/product/123" --target 1299
python -m price_monitor list
python -m price_monitor check
python -m price_monitor run
python -m price_monitor dashboard
```

Para empezar con productos reales, `python -m price_monitor seed` sigue un producto de cada [tienda probada](#tiendas-probadas) y lee su precio actual; se puede correr cuando sea, solo agrega lo que falta.

Con el virtualenv activado, `price-monitor` también funciona.

### Con Docker Compose y PostgreSQL

```bash
copy .env.example .env                # pon POSTGRES_PASSWORD y PM_BROWSER_SERVICE_TOKEN
docker compose up -d --build
```

Esto levanta seis servicios:

| Servicio | Qué hace |
| --- | --- |
| `db` | PostgreSQL 17. Los datos viven en el volumen `pgdata`. No se publica en el host salvo que agregues `compose.db-port.yaml` (ver abajo). |
| `migrate` | Corre `db upgrade` una vez y termina. Los demás servicios de la app lo esperan. |
| `monitor` | `run`: revisa precios en el intervalo configurado. |
| `backup` | Un `pg_dump` diario de la base en `./backups`, guardando los `PM_BACKUP_KEEP` (14) más recientes. |
| `dashboard` | El panel en http://localhost:8501. |
| `browser` | `browser-service`: Chromium sin interfaz para las tiendas que arman su precio con JavaScript. El monitor y el panel le mandan las páginas a renderizar (`PM_BROWSER_SERVICE_URL`) por un socket Unix en un volumen compartido, con `PM_BROWSER_SERVICE_TOKEN`. Está en una red propia, sin los demás servicios, y no recibe el `.env`: solo ese token y los ajustes del navegador que tengas ahí. |

La imagen incluye Chromium, que agrega unos 300 MB de descarga y 1 GB en disco. Para construirla sin él: `docker compose build --build-arg WITH_BROWSER=false`; los productos que necesitan el navegador fallan entonces con un mensaje que lo explica (el servicio `browser` sigue corriendo y también lo dice).

El panel solo se publica en `127.0.0.1`: sin Telegram configurado no pide iniciar sesión y puede agregar, editar y quitar productos. La base de datos no se publica. `POSTGRES_PASSWORD` y `PM_BROWSER_SERVICE_TOKEN` (16 caracteres o más) deben estar en `.env` antes del primer arranque (Compose no arranca sin ellos); `PM_DASHBOARD_PORT` cambia el puerto del panel en el host.

Cualquier otro comando corre en un contenedor de un solo uso:

```bash
docker compose run --rm monitor add "https://store.example/product/123" --target 1299
docker compose run --rm monitor list
docker compose run --rm monitor seed
```

Para usar la base de Compose desde la CLI del host, publícala en `127.0.0.1` con `compose.db-port.yaml` (`PM_POSTGRES_PORT` cambia su puerto, 5432):

```bash
docker compose -f compose.yaml -f compose.db-port.yaml up -d
```

Luego instala el driver con `python -m pip install -e ".[postgres]"` y define `PM_DATABASE_URL=postgresql+psycopg://price_monitor:<POSTGRES_PASSWORD>@127.0.0.1:5432/price_monitor` (tu `PM_POSTGRES_PORT` en lugar de 5432, si lo cambiaste). Usa `127.0.0.1`, no `localhost`: en Windows `localhost` intenta IPv6 primero y la conexión se queda colgada.

> [!WARNING]
> Está apagado por defecto porque Docker deja que cualquier contenedor del host llegue a un puerto
> publicado: mientras esté publicado, el servicio `browser` también llega a la base, y solo
> `POSTGRES_PASSWORD` lo detiene. Publícalo solo mientras lo necesites, con una contraseña fuerte, y
> al terminar corre un `docker compose up -d` normal, que lo vuelve a despublicar. Cualquier comando
> sin `-f compose.db-port.yaml` que arranque la base hace lo mismo, `docker compose run` incluido.

### Smart App Control de Windows

Smart App Control bloquea archivos sin firma que todavía no conoce lo suficiente. Puede bloquear:

- **Los lanzadores `.exe`** de `.venv\Scripts` (`pip.exe`, `price-monitor.exe`, `uvicorn.exe`): usa `python -m ...`, como arriba.
- **Los archivos compilados de una librería** (`DLL load failed ... Control de aplicaciones`): pasa con versiones recién publicadas de librerías con partes compiladas. Instala la versión anterior de la que nombra el error, por ejemplo `python -m pip install "pydantic-core<X.Y"`, y vuelve a intentar.

## En un servidor

El setup de Compose es el que corre en un servidor, para que los precios se revisen con tu PC apagada. Sirve cualquier VPS Linux con Docker; dale 1 GB de RAM, o 2 GB con la imagen del navegador, porque Chromium es lo que más consume.

```bash
git clone https://github.com/IrvinSegura/PriceMonitor.git price-monitor
cd price-monitor
cp .env.example .env    # pon POSTGRES_PASSWORD, PM_BROWSER_SERVICE_TOKEN y los valores de Telegram
docker compose up -d --build
```

- **Telegram no necesita puertos abiertos.** El bot le pregunta a Telegram por mensajes nuevos, así que el servidor solo hace conexiones de salida. Detén `run` en tu PC antes: dos procesos no pueden leer el mismo bot.
- **Entra al panel por SSH.** Se queda en el `127.0.0.1` del servidor. Desde tu PC, `ssh -N -L 8501:127.0.0.1:8501 usuario@servidor`, y abre http://localhost:8501.
- **Publicar el panel.** Con Telegram configurado pide a todos iniciar sesión, con Google, Facebook o un enlace del `/login` del bot. Para que los usuarios lo abran desde su celular, ponlo detrás de un proxy inverso con HTTPS (Caddy lo hace en dos líneas), define `PM_DASHBOARD_URL` con esa dirección para que los enlaces apunten ahí, agrega `https://<esa dirección>/oauth2callback` a las URIs de redirección del cliente de Google y la app de Facebook, y deja el puerto en `127.0.0.1`. Usa siempre HTTPS: la sesión viaja en una cookie, que se marca Secure cuando `PM_DASHBOARD_URL` empieza con `https://`. Sin Telegram el panel no pide iniciar sesión, así que mantenlo privado, o define `PM_DASHBOARD_READ_ONLY=true` y agrega autenticación básica en el proxy.
- **Actualiza** con `git pull && docker compose up -d --build`. El servicio `migrate` actualiza el esquema antes de que arranquen el monitor y el panel.
- **Los respaldos son automáticos.** El servicio `backup` corre `pg_dump` una vez al día en `./backups` y guarda los `PM_BACKUP_KEEP` más recientes (14 por defecto). Corre como el usuario `postgres` de la imagen (uid 70), no como root: en Linux, dale la carpeta una vez con `mkdir -p backups && sudo chown 70:70 backups`. Restaura uno con `docker compose exec -T db pg_restore -U price_monitor -d price_monitor --clean < backups/price-monitor-<fecha>.dump`. Sin Docker, el propio monitor hace el respaldo diario en `PM_BACKUP_DIR` (una copia del archivo SQLite, o `pg_dump` cuando está instalado); `price-monitor db backup` hace uno al momento. Los administradores ven un aviso en el panel cuando los respaldos dejan de funcionar.
- **Se nota un monitor detenido o colgado.** Cada ronda de revisiones deja una marca en la base. Cuando la última tiene más de dos rondas, el panel muestra un aviso a los administradores y les escribe una vez por Telegram (y otra cuando el monitor vuelve), y el contenedor `monitor` se marca como no saludable (`price-monitor health`). Con Docker Compose, una ronda colgada hace que el monitor termine tras esas mismas dos rondas (`PM_EXIT_WHEN_STUCK=true`), y `restart: unless-stopped` arranca uno nuevo; sin una política de reinicio déjalo apagado y reinícialo tú.
- **También una alerta desde fuera.** Los avisos anteriores necesitan el servidor encendido. Define `PM_HEARTBEAT_URL` con la URL de ping de un servicio "dead man's switch" (healthchecks.io, Uptime Kuma, Better Stack, ...) con un periodo un poco mayor que `PM_CHECK_INTERVAL_MINUTES`: se consulta después de cada ronda, y el servicio te avisa cuando los pings paran, aunque el servidor entero esté caído. La URL lleva un token secreto y nunca se escribe en el log.
- **Los logs no llenan el disco.** Cada contenedor guarda como mucho 5 archivos de log de 10 MB (`x-logging` en `compose.yaml`).
- **La base se cuida sola.** Una vez al día el monitor borra las revisiones de más de `PM_HISTORY_DETAIL_DAYS` (90) días que solo repiten el precio anterior, lo que no cambia ninguna gráfica ni comparación; borra enlaces de inicio de sesión, sesiones e invitaciones que ya no se pueden usar, y las alertas de más de un año. Un producto cuya página sigue fallando se revisa cada vez menos (hasta una vez al día) y se pausa tras `PM_PAUSE_FAILING_AFTER_DAYS` (30), avisando a quienes lo siguen. Correr `price-monitor check` desde cron en lugar de `run` hace el mismo mantenimiento; define `PM_CHECK_INTERVAL_MINUTES` con el intervalo de cron para que el aviso anterior sepa cuándo va tarde una ronda.

## Comandos

| Comando | Qué hace |
| --- | --- |
| `add URL [--name] [--target] [--selector] [--browser] [--skip-check]` | Empieza a seguir un producto. La página se lee primero, así una URL incorrecta se detecta al momento. `--browser` siempre la lee con el navegador. |
| `list` | Tus productos con su último precio, el mínimo, el objetivo y su estado. Los comandos de productos actúan como el dueño: el administrador ligado a `PM_TELEGRAM_CHAT_ID`. |
| `target ID PRECIO` / `target ID off` | Pone o quita el precio objetivo. |
| `history ID [--limit]` | Los precios registrados de un producto, el más reciente primero, y cómo se compara el de hoy con su precio habitual. |
| `check [--id ID]` | Revisa una vez y manda alertas. Sin `--id` también hace el mantenimiento diario cuando toca, para setups que lo corren desde cron. |
| `run` | Revisa cada `PM_CHECK_INTERVAL_MINUTES` hasta Ctrl+C, y contesta los comandos de Telegram. |
| `pause ID` / `resume ID` | Detiene o reanuda las revisiones sin perder el historial. |
| `browser ID --on/--off` | Lee el precio de un producto con el navegador, o vuelve a descargarlo (el navegador solo como respaldo). |
| `remove ID [--yes]` | Deja de seguir un producto. Su historial se borra cuando nadie más lo sigue. |
| `test-alert` | Manda un mensaje de prueba para revisar la configuración de Telegram. |
| `dashboard [--port] [--host]` | Sirve el panel; ábrelo en `PM_DASHBOARD_URL`. Solo escucha en esta computadora (`127.0.0.1`); `--host 0.0.0.0` lo muestra a toda tu red. Sin Telegram configurado no pide iniciar sesión, así que quien llegue a él también puede editar tus productos. Con los ajustes de Google o Facebook, activa "Iniciar sesión con Google" o "con Facebook". |
| `browser-service [--port] [--host] [--socket] [--ssl-certfile --ssl-keyfile]` | El navegador como servicio aparte; ver [Cuando no se encuentra el precio](#cuando-no-se-encuentra-el-precio). |
| `users list` | Todas las cuentas, su correo de inicio de sesión, cuántos productos siguen y su rol (incluido quién espera aprobación). |
| `users invite` | Un enlace de un solo uso (válido 7 días) que da una cuenta a quien lo abra en Telegram. |
| `users block ID` / `users unblock ID` | Detiene las alertas, comandos y sesiones del panel de un usuario, o lo deja volver. Sus datos se conservan. |
| `db upgrade [REVISION]` | Crea o actualiza el esquema de la base. Se puede correr más de una vez. |
| `db status` | La revisión del esquema de la base y la que necesita esta versión. |
| `db backup` | Respalda la base ahora en `PM_BACKUP_DIR` (una copia de SQLite, o `pg_dump` para PostgreSQL). |
| `health` | Falla cuando la última ronda de revisiones del monitor es demasiado vieja; es el health check de Docker del servicio `monitor`. |
| `seed [--user ID]` | Sigue un producto real de cada tienda probada, leyendo su precio actual. Se salta los que ya se siguen y las páginas que fallan hoy. |
| `--version` | Muestra la versión instalada. |

## Cómo se detectan los descuentos falsos

El **precio habitual** de cada producto es la mediana de sus precios diarios en los últimos `PM_REFERENCE_WINDOW_DAYS` (60). Los días sin revisión conservan el precio anterior, y las revisiones de hoy se dejan fuera, así el precio nuevo nunca se compara consigo mismo. La mediana ignora picos cortos: un precio inflado diez días casi no la mueve.

Cada precio nuevo recibe uno de estos veredictos:

| Veredicto | Cuándo | Efecto en las alertas |
| --- | --- | --- |
| Aprendiendo precios | Menos de `PM_MIN_HISTORY_DAYS` (7) de historial | Las alertas solo comparan con la revisión anterior. |
| Descuento real | Al menos `PM_DROP_ALERT_PERCENT` (5%) bajo el precio habitual | Salen las alertas de bajada, diciendo cuánto está bajo lo habitual. |
| Descuento falso | El precio subió `PM_INFLATION_PERCENT` (10%) sobre lo habitual en los últimos `PM_INFLATION_LOOKBACK_DAYS` (14), y ahora vuelve más o menos al precio habitual | La alerta de bajada se vuelve un aviso de que no es un descuento real. |
| Precio habitual | Nada de lo anterior | No sale alerta de bajada: volver al precio de siempre no es noticia. |
| Precio sospechoso | `PM_SUSPICIOUS_DROP_PERCENT` (80%) o más bajo lo habitual, o `PM_SUSPICIOUS_RISE_PERCENT` (300%, cuatro veces el precio) o más arriba | El precio no se guarda; casi siempre es un selector que tomó el número equivocado. Si la página muestra el mismo precio lejano durante un día, se toma como real: se guarda y el precio habitual empieza de nuevo desde él, avisando a quienes lo siguen. |

La alerta del precio objetivo siempre se manda: tú pediste ese precio, sin importar los trucos de la tienda.

La ventana es larga a propósito. Si una tienda mantiene un precio inflado más de la mitad de la ventana, más o menos, ese precio se vuelve el "habitual"; sube `PM_REFERENCE_WINDOW_DAYS` para las tiendas que hacen eso.

## El panel web

**Agregar producto**, en la barra lateral, abre una página con las mismas opciones que `add`: URL, nombre, objetivo, selector CSS y si se usa el navegador. La página se lee primero, así una URL o un selector incorrecto se reporta al momento. Junto al formulario, **Enlaces de tus productos** lista cada producto que sigues con su enlace, un buscador y un botón **Copiar enlace**, para compartir un enlace o revisar que un producto no esté ya.

Para encontrar un producto sin copiar enlaces, arrastra una vez el botón **Agregar a Price Monitor** de esa página a la barra de marcadores de tu navegador. Luego:

- **Explorar una tienda** abre la tienda que escribas, o una que ya sigues, en una pestaña nueva. Ve al producto y haz clic en el marcador: la pestaña de la tienda se cierra y el enlace del producto aparece en el formulario, listo para agregar. Una página no puede leer la dirección de la pestaña de otro sitio, por eso el marcador, que corre en la página de la tienda, es el que la manda de vuelta.
- En cualquier otra página de producto, el mismo marcador abre este formulario con el enlace ya puesto.
- Sin el marcador, pega el enlace del producto en la ventana de la tienda o directo en el formulario.

En cada producto, **Administrar este producto** pone o quita tu objetivo, pausa o reanuda sus revisiones para ti, y deja de seguirlo tras marcar una casilla de confirmación. Los administradores también ven el interruptor que lee el precio con el navegador, porque ese ajuste lo comparten todos los que siguen el producto.

Los cambios se guardan en la base al momento y el monitor los toma en su siguiente ronda. Con `PM_DASHBOARD_READ_ONLY=true` estos controles se ocultan y el panel solo muestra precios.

Todas las páginas funcionan sin JavaScript y en el celular; la gráfica de precios se dibuja en el servidor, y al pasar el mouse sobre un punto se ve el precio de esa revisión.

### Idiomas

El panel está en inglés y español. Por defecto está en español: cambia a inglés cuando el navegador lo pide (`Accept-Language`) o con el selector **EN / ES** del menú de la cuenta (el avatar arriba a la derecha), que se recuerda un año en la cookie `pm_lang`. El menú también está al fondo de la barra lateral, y el botón junto al logo de la barra la oculta (el de arriba a la izquierda la vuelve a mostrar; se recuerda en la cookie `pm_sidebar`). El mismo menú tiene **Editar perfil** (tu nombre; ahí también se ven cómo inicias sesión y tu rol), el interruptor de **Modo oscuro**, que sigue al dispositivo hasta que lo cambias y luego se recuerda en la cookie `pm_theme`, y **Cerrar sesión**. La CLI se queda en inglés; el bot de Telegram habla el idioma de `PM_BOT_LANGUAGE` (`es` por defecto, o `en`).

Los textos se buscan por su versión en inglés (`i18n.py`), así un texto sin traducción se sigue viendo en inglés. Para agregar o cambiar uno, envuélvelo en `_("...")` en la plantilla o el código Python, con marcadores `{nombre}` para los valores, y agrega la línea en español a `ES` en `locale_es.py`. Los errores que leen las personas se lanzan como `UserFacingError` con una plantilla y sus valores (`InvalidInputError("{url} is not a valid URL", url=...)`), así se traducen igual. `tests/test_i18n.py` falla cuando un texto no tiene versión en español o los marcadores no coinciden.

### Administración y reportes

Los administradores ven un grupo **Administración** en la barra lateral con una sección para cada tema, dentro del panel y en su idioma:

- **Usuarios**: todas las cuentas. Aprueba o rechaza registros (a la persona se le avisa por Telegram) y bloquea o desbloquea personas. Un contador en el grupo muestra los registros en espera.
  - **Nuevo usuario** crea una cuenta para alguien: un usuario normal, ya aprobado, con un correo opcional solo como referencia. La página muestra entonces un enlace de inicio de sesión de un solo uso, válido 7 días, para mandárselo; ya dentro, conecta Telegram para recibir alertas.
  - Cada nombre abre la página de esa persona: edita su nombre y correo (las cuentas que entran con Google o Facebook conservan el correo del proveedor), crea un nuevo enlace de inicio de sesión para quien no puede entrar de otra forma (no para personas bloqueadas ni otros administradores), y ve cada producto que sigue con su precio, precio habitual, mínimo, objetivo y veredicto. Solo el administrador principal edita a otros administradores.
  - **PDF** y **Excel** descargan el reporte de esa persona: un resumen (productos, objetivos alcanzados, descuentos reales y falsos ahora), la foto, precios y veredicto de cada producto, cada cambio de precio con una gráfica en el PDF, y las alertas enviadas. El Excel tiene una hoja para el resumen, los productos, el historial de precios y las alertas, como tablas filtrables.
- **Todos los productos**: cada producto que alguien sigue, cuántos lo siguen, cómo se lee y si sus revisiones fallan, con su enlace para copiar.
- **Suscripciones** y **Alertas**: quién sigue qué con qué objetivo, y las alertas enviadas, las más recientes primero. **PDF** y **Excel** en Suscripciones descargan el reporte de los productos de todos los usuarios, con totales por usuario y cada cambio de precio.
- **Invitaciones**: crea un enlace de invitación de un solo uso (se muestra una vez, para copiarlo) y revoca los que no se han usado.

Los reportes se hacen en el idioma del administrador, con fechas en UTC; necesitan `openpyxl` y `reportlab`, parte del extra `dashboard`. Las fotos de los productos se descargan de las tiendas al hacer el reporte, como miniaturas, y solo de direcciones públicas; una foto que la tienda ya no sirve se omite y el reporte se hace de todos modos. Rechazar, bloquear y revocar piden confirmación. Las tablas largas muestran las 500 filas más recientes.

El **panel avanzado** (SQLAdmin, en inglés) sigue en `/admin/<tabla>/list`, sin botón en el encabezado, para ediciones directas: renombrar una cuenta, renombrar un producto o cambiar su selector CSS, pausar una suscripción. Los productos se siguen agregando desde el panel o el bot, para que su página se lea primero, y las cuentas se bloquean en lugar de borrarse. Cualquier otra persona que abra una página de administración recibe "No permitido". El panel avanzado no tiene tokens de formulario propios, así que solo está disponible cuando se pide iniciar sesión (el bot está configurado) y el panel no es de solo lectura.

## Base de datos y migraciones

El esquema se maneja con Alembic; las migraciones viven en `src/price_monitor/storage/migrations/` y se distribuyen con el paquete.

- **Las actualizaciones son automáticas por defecto.** Cada comando revisa el esquema al arrancar y lo actualiza si hace falta (`PM_AUTO_MIGRATE=true`). Eso le queda a una persona con SQLite.
- **Las bases compartidas se actualizan una vez.** Con varios procesos sobre una base, define `PM_AUTO_MIGRATE=false` y corre `python -m price_monitor db upgrade` antes de arrancarlos. Así se niegan a arrancar con un esquema viejo en vez de competir por migrarlo. Docker Compose lo hace con su servicio `migrate`.
- **Las bases de 0.1 y 0.2** tienen las tablas pero no el historial de migraciones. La primera actualización las reconoce, las marca como el esquema inicial y aplica el resto, conservando todos los precios y alertas.
- **Respalda primero** con `python -m price_monitor db backup` (una copia de SQLite o un `pg_dump` en `PM_BACKUP_DIR`).

Para cambiar el esquema, edita `storage/models.py` y genera una migración con el `alembic.ini` de la raíz del proyecto (lee `PM_DATABASE_URL` igual que la app):

```bash
python -m alembic revision --autogenerate --rev-id 0012 -m "add product notes"
```

```bash
python -m alembic check
```

Revisa el archivo generado antes de hacer commit: autogenerate no detecta renombres ni cambios de datos. Las migraciones usan batch mode, así el mismo archivo funciona en SQLite.

## Configurar Telegram

1. Abre Telegram, habla con **@BotFather**, manda `/newbot` y copia el token.
2. Manda cualquier mensaje a tu bot nuevo.
3. Abre `https://api.telegram.org/bot<TOKEN>/getUpdates` y copia `message.chat.id`.
4. Pon ambos valores en `.env` como `PM_TELEGRAM_BOT_TOKEN` y `PM_TELEGRAM_CHAT_ID`, y corre `python -m price_monitor test-alert`.

Sin estos valores, las alertas se imprimen en la consola.

## Cuentas e inicio de sesión

Una cuenta tiene un chat de Telegram (a donde van sus alertas), un inicio de sesión con Google o Facebook, o ambos. El chat de `PM_TELEGRAM_CHAT_ID` es el **dueño**: un administrador, y la cuenta con la que actúa la CLI. Los productos, precios y alertas de versiones anteriores a 0.8 pasan al dueño en la primera actualización.

- **Quién obtiene una cuenta** lo define `PM_REGISTRATION`:
  - `approval` (por defecto): cualquiera puede pedirla, iniciando sesión en el panel o mandando `/start` al bot. La cuenta espera hasta que un administrador la aprueba; los administradores reciben un mensaje de Telegram con `/approve ID` y `/reject ID`, y a la persona se le avisa por Telegram cuando se decide.
  - `open`: todos los que inician el bot o entran con Google o Facebook obtienen una cuenta al momento.
  - `invite`: el bot solo deja entrar a personas con un enlace de invitación de un administrador. Los registros desde el panel esperan la aprobación de un administrador como arriba.
- **Invitar personas.** Manda `/invite` al bot (o corre `python -m price_monitor users invite`) y comparte el enlace. Abrirlo en Telegram y presionar Start crea la cuenta, ya aprobada; cada enlace funciona una vez, durante 7 días. Los desconocidos reciben una respuesta corta de vez en cuando, nada más.
- **Registrarse con Google o Facebook.** Alguien nuevo abre el panel y presiona **Iniciar sesión con Google** (o Facebook). Eso crea su cuenta y abre el panel al momento (o, cuando los registros necesitan aprobación, la nota de espera, y a los administradores se les pregunta por Telegram). Telegram no es un paso obligatorio: mientras no lo conecte usa el panel normalmente, un aviso y una marca junto a **Avisos de Telegram** en la barra lateral se lo recuerdan, y no se le manda ninguna alerta (las alertas esperan hasta un día, y salen si lo conecta en ese tiempo). En **Avisos de Telegram** instala la app, presiona **Conectar Telegram** (o **Abrir en Telegram Web** sin la app, o escanea su código QR con el celular), y presiona Start en el bot; si ya tenía un chat con el bot y no pasa nada, le manda el mensaje `/start …` que se muestra ahí. La página lo nota sola, también al volver a la pestaña, y muestra el chat como conectado, con **Enviar un mensaje de prueba** para revisar que las alertas llegan. Avisa cuando el bot no contesta porque el monitor (`price-monitor run`), que es quien lo corre, está detenido. El enlace funciona una vez, durante 30 minutos; la página crea uno nuevo cuando hace falta.
- **Agregar Google o Facebook a una cuenta existente.** Los usuarios del bot, el dueño incluido, pueden hacer lo mismo: entrar con Google o Facebook y presionar Start desde el enlace **Conectar Telegram** en el chat que ya usan. El bot agrega entonces el inicio de sesión a esa cuenta, con todos sus productos, borra la cuenta vacía que el inicio de sesión acababa de crear, y el navegador queda con la sesión de la cuenta a la que se unió. Más simple aún: desde una sesión de `/login`, **Agregar inicio de sesión con Google** (o Facebook) al fondo del panel lo agrega directo. Una cuenta tiene un inicio de sesión. Las cuentas nunca se unen por correos o nombres iguales, solo por ese enlace de un solo uso, y nunca se une una cuenta de administrador ni una que ya tiene otro inicio de sesión. Antes de unir un inicio de sesión a un chat que ya tiene cuenta, el bot pide confirmar con `/start <código> yes`, así un enlace que te mandó otra persona no puede quedarse con tu chat. El bot solo acepta comandos de chats privados. Los productos seguidos en el panel antes de conectar pasan a la cuenta unida (uno que ya sigue conserva su propio objetivo).
- **Iniciar sesión en el panel** con Google o Facebook, o con el enlace que el bot responde a `/login` (funciona una vez, durante 10 minutos, y solo con su botón **Continuar al panel**, así una vista previa del enlace o un escáner de correo que lo abra no lo gasta), te mantiene dentro `PM_DASHBOARD_SESSION_DAYS` (30) días con una cookie. La sesión se revisa contra la base en cada página, así **Cerrar sesión** en la página, `/logout` en el bot (todas las sesiones) y el bloqueo la terminan al momento. Los enlaces se arman con `PM_DASHBOARD_URL`.
- **Productos compartidos, ajustes propios.** Cuando dos personas siguen la misma URL, la página se descarga una vez por ronda y el historial de precios se comparte, pero cada quien tiene su objetivo, su pausa y sus alertas, y cada alerta va al chat de su dueño. Dejar de seguir solo quita tu parte; el producto desaparece cuando nadie lo sigue.
- **Límites.** Los usuarios normales pueden seguir hasta `PM_MAX_PRODUCTS_PER_USER` productos (50), agregar hasta `PM_ADDS_PER_MINUTE` (6) por minuto desde el panel y otros tantos desde el bot, y correr un `/check` completo una vez cada 10 minutos. Los administradores no tienen límite, y solo ellos cambian un producto al navegador.
- **Bloqueo.** `/block ID` (o `users block ID`) detiene las alertas y comandos de un usuario y termina sus sesiones del panel; `/users` lista a todos con su ID, su correo de inicio de sesión y quién espera aprobación. Los administradores no se pueden bloquear. Una solicitud rechazada es una cuenta bloqueada, así la misma persona no puede seguir pidiendo; `/unblock ID` la deja entrar después de todo.
- **Selectores CSS.** Un selector que da un usuario normal solo se guarda cuando la página no se puede leer sin él, así que la página siempre se revisa al agregar uno.
- **Direcciones privadas.** Las URLs de productos deben apuntar a sitios públicos. Cada conexión, incluidas las del navegador, va a la dirección que se acaba de revisar, así un nombre que cambia de dirección entre la revisión y la descarga no llega a la red local; los WebSockets del navegador se rechazan y las descargas se cortan a los 10 MB. En un setup de un solo usuario que sigue páginas de su propia red, `PM_ALLOW_PRIVATE_ADDRESSES=true` apaga la revisión.

### Inicio de sesión con Google

Entrar con Google o Facebook también necesita el bot de Telegram configurado, porque las alertas van ahí. Ambos usan Authlib, parte del extra `dashboard`. Configura uno o los dos; un proveedor sin sus valores simplemente no se ofrece.

1. Abre [Google Cloud Console](https://console.cloud.google.com/) y crea un proyecto (o elige uno), por ejemplo "Price Monitor".
2. Ve a **APIs & Services → OAuth consent screen** (se muestra como **Google Auth Platform**). Presiona **Get started**, escribe el nombre de la app y tu correo como correo de soporte, elige **External** como audiencia, agrega tu correo como contacto y acepta la política.
3. En **Audience**, mientras la app esté en **Testing**, agrega como **Test users** las cuentas de Google que pueden entrar (hasta 100). Presiona **Publish app** cuando cualquiera deba poder registrarse; Google puede pedir verificar la app antes de que los desconocidos la vean sin advertencia.
4. Ve a **Clients** (o **APIs & Services → Credentials → Create credentials → OAuth client ID**), elige **Web application**, ponle un nombre, y en **Authorized redirect URIs** agrega exactamente:

   ```
   http://localhost:8501/oauth2callback
   ```

   Es `PM_DASHBOARD_URL` seguido de `/oauth2callback`. Agrega también la dirección HTTPS cuando publiques el panel, por ejemplo `https://prices.example.com/oauth2callback`. No hacen falta orígenes de JavaScript.
5. Presiona **Create** y copia el **Client ID** y el **Client secret** en `.env`, junto con la dirección del panel:

   ```
   PM_GOOGLE_CLIENT_ID=1234567890-abc.apps.googleusercontent.com
   PM_GOOGLE_CLIENT_SECRET=GOCSPX-...
   PM_DASHBOARD_URL=http://localhost:8501
   ```

6. Arranca el panel (`python -m price_monitor dashboard`, o reinicia el servicio `dashboard` de Compose) y abre exactamente la dirección de `PM_DASHBOARD_URL`, aquí `http://localhost:8501`: para el navegador `127.0.0.1` es otro sitio, y su cookie de inicio de sesión no coincidiría.

El ID token de Google dice quién es la persona; un correo que Google no ha verificado no se guarda. `PM_AUTH_COOKIE_SECRET` firma la pequeña cookie de estado del panel (un inicio de sesión en curso y los tokens de formulario). Es opcional: sin él se crea uno nuevo en cada arranque, lo que solo cancela los inicios de sesión en curso; las sesiones se guardan en la base y sobreviven a los reinicios de todos modos. El panel obtiene el usuario del bot para el enlace **Conectar Telegram** preguntándole a Telegram; define `PM_TELEGRAM_BOT_USERNAME` para saltarte eso.

### Inicio de sesión con Facebook

1. Abre [Meta for Developers](https://developers.facebook.com/apps/), entra con tu cuenta de Facebook (regístrate como desarrollador si te lo pide) y presiona **Create app**.
2. Ponle nombre, por ejemplo "Price Monitor", y como caso de uso elige **Authenticate and request data from users with Facebook Login**. Sáltate el portafolio de negocio por ahora y crea la app.
3. En **Use cases → Facebook Login → Customize → Permissions**, agrega **email** (public_profile ya está).
4. En **Facebook Login → Settings**, deja encendidos **Client OAuth login** y **Web OAuth login**, y agrega la URI de redirección cuando el panel tenga una dirección HTTPS, por ejemplo `https://prices.example.com/oauth2callback`. Mientras la app está en modo desarrollo Facebook permite direcciones `http://localhost` sin listarlas, así `http://localhost:8501/oauth2callback` ya funciona.
5. En **App settings → Basic**, copia el **App ID** y el **App secret** en `.env`:

   ```
   PM_FACEBOOK_CLIENT_ID=1234567890123456
   PM_FACEBOOK_CLIENT_SECRET=...
   ```

6. Reinicia el panel. **Iniciar sesión con Facebook** aparece junto a Google.

En modo desarrollo solo las personas con un rol en la app (**App roles → Roles**, agrégalas como testers) pueden entrar. Para que cualquiera se registre, llena una URL de política de privacidad, un ícono y una categoría en **App settings → Basic**, y presiona **Publish**; Meta puede pedir antes una verificación de negocio. Las cuentas de Facebook hechas con número de teléfono no tienen correo: entran igual, y el panel muestra su nombre.

## Comandos de Telegram

Mientras `python -m price_monitor run` (o el servicio `monitor` de Compose) está corriendo, manda estos al bot. Telegram también los muestra en el menú del bot.

| Comando | Qué hace |
| --- | --- |
| `/list` | Productos con su último precio, el mínimo, el objetivo y su estado. |
| `/add URL [objetivo]` | Sigue un producto. La página se lee primero, con el navegador como respaldo si hace falta. |
| `/history ID` | Los últimos 10 precios y cómo se compara el de hoy con el precio habitual. |
| `/target ID 1299` / `/target ID off` | Pone o quita el precio objetivo. |
| `/check [ID]` | Revisa ahora. Una revisión completa responde con un resumen; las alertas llegan como siempre. |
| `/pause ID` / `/resume ID` | Detiene o reanuda las revisiones sin perder el historial. |
| `/remove ID` | Pide confirmación; `/remove ID yes` deja de seguirlo. |
| `/login` / `/logout` | Un enlace de un solo uso para entrar al panel / cerrar sesión en todos lados. |
| `/invite` | Administradores: un enlace de invitación de un solo uso para un usuario nuevo. |
| `/users` | Administradores: todas las cuentas, con su ID, su correo de inicio de sesión y quién espera aprobación. |
| `/approve ID` / `/reject ID` | Administradores: acepta o rechaza una solicitud de registro. |
| `/block ID` / `/unblock ID` | Administradores: detiene o devuelve el acceso de un usuario. |

Cómo funciona:

- **Solo personas con cuenta.** Cada chat ve y cambia solo sus propios productos. A los demás se les dice que el bot es privado, o cómo pedir una cuenta (ver [Cuentas e inicio de sesión](#cuentas-e-inicio-de-sesión)); a quienes esperan aprobación se les dice eso. Las cuentas solo se crean desde chats privados; si `PM_TELEGRAM_CHAT_ID` es un grupo, todos en él comparten la cuenta del dueño.
- **Sin dirección pública.** El bot le pide a Telegram los mensajes nuevos (long polling), así funciona detrás de un router de casa o en Docker sin abrir puertos.
- **Sin sorpresas tras una caída.** Los comandos enviados más de 10 minutos antes de que el monitor los leyera, por ejemplo mientras estaba apagado, se saltan con un mensaje en lugar de correrse.
- **Un lector por bot.** Telegram deja que solo un proceso lea los mensajes de un bot. Si `run` está corriendo en Docker y en tu PC con el mismo token, uno de los dos registra un conflicto y sigue reintentando; detén uno, o define `PM_TELEGRAM_COMMANDS=false` en él.
- **Los comandos lentos no bloquean el chat.** `/add` y `/check` descargan páginas, así que corren en segundo plano (hasta 2 por chat y 6 en total) mientras `/list` y los demás contestan al momento.
- **Las revisiones no se enciman.** Una ronda toma un lease en la base, así una ronda programada (de `run` o de cron) se salta su turno mientras otro proceso revisa, un `/check` o la revisión de un producto lo espera (hasta dos minutos, luego dice que el monitor está ocupado), y ningún producto se compara dos veces contra el mismo precio. El lease de un proceso que se cayó expira tras 10 minutos sin avance.
- Los selectores CSS tienen espacios y comillas que los mensajes de chat deforman, así que `add --selector` se queda en la línea de comandos.

## Tiendas probadas

Revisado contra páginas reales de productos en México el 2026-11-17. Las tiendas cambian sus páginas y su protección contra bots, así que esto también puede cambiar.

| Tienda | Funciona | Cómo se lee el precio |
| --- | --- | --- |
| Amazon México | Sí | El diseño de página de Amazon. La moneda no está en la página, así que los precios se muestran sin "MXN". |
| Cyberpuerta | Sí | JSON-LD |
| El Palacio de Hierro | Sí | Meta etiquetas de producto |
| Home Depot México | Sí | JSON-LD |
| LG México | Sí | JSON-LD |
| Sears México | Sí | JSON-LD |
| Liverpool | No | El HTML no tiene datos estructurados, y el navegador recibe HTTP 403. Las páginas con variantes de color o talla solo muestran un rango de precios. |
| Mercado Libre | No | Las páginas de producto piden iniciar sesión a los visitantes automáticos. |
| Walmart México, Bodega Aurrera | No | Página de verificación de bots ("Verifica tu identidad"). |

Los bloqueos y los muros de inicio de sesión no se rodean: la tienda dijo que no a los visitantes automáticos.

## Cuando no se encuentra el precio

**La tienda arma el precio con JavaScript.** El HTML descargado entonces no tiene precio, y la página se renderiza en Chromium sin interfaz:

- Solo pasa cuando la página se descarga bien pero no tiene precio. Un error HTTP (403, 429...) nunca se reintenta en el navegador: es la tienda bloqueando al monitor, y un navegador no es la forma de rodearlo.
- El navegador sigue las mismas reglas que las descargas: robots.txt, espacio entre peticiones a la misma tienda, y como mucho `PM_MAX_BROWSER_PAGES` (2) páginas a la vez. No se cargan imágenes, fuentes ni multimedia. Si robots.txt, el turno de la tienda y una página libre tardan más que un render completo (2 × `PM_BROWSER_TIMEOUT_SECONDS`), el dashboard y el servicio del navegador responden que el navegador está ocupado en lugar de esperar sin límite.
- Arranca con la primera página que lo necesita, así una ronda donde todas las tiendas publican su precio en el HTML nunca lo lanza.
- Cuando el navegador encuentra un precio que el HTML no tenía, el producto se marca `(browser)` en `list` y las siguientes revisiones van directo al navegador. Si la tienda empieza a publicar el precio en su HTML, `browser ID --off` vuelve a la descarga, mucho más barata.
- Sin Playwright instalado, o con `PM_BROWSER_FALLBACK=false`, el error dice cómo activarlo.
- Chromium corre con su propio sandbox (`PM_BROWSER_SANDBOX=true`). El perfil seccomp por defecto de Docker no lo permite, así que Docker Compose usa `deploy/chrome-seccomp.json`: el perfil por defecto de Docker más lo que necesita el sandbox: `chroot`, y `clone`/`unshare` solo para namespaces nuevos de usuario, PID y red (nunca de montaje, cgroup, UTS o IPC). El contenedor agrega sus propios límites: un usuario sin privilegios ni capacidades de Linux, sin forma de ganar privilegios, y un sistema de archivos de solo lectura. El Chromium de Playwright no está fijado a una versión, así que reconstruye la imagen seguido (`docker compose build --pull`) para tener sus correcciones de seguridad.
- Docker Compose corre Chromium en el servicio `browser`, aparte de todo lo demás: ese contenedor no tiene la contraseña de la base, el token de Telegram ni ningún secreto de inicio de sesión. Solo él recibe el perfil seccomp de arriba; el monitor y el panel se quedan con el de Docker por defecto. No comparte red con los otros servicios: lo alcanzan por su socket Unix (un volumen que montan en solo lectura), y solo renderiza para peticiones con `PM_BROWSER_SERVICE_TOKEN`. Un render cuyo cliente se rinde se detiene. Las páginas que renderiza nunca llegan a direcciones privadas (salvo con `PM_ALLOW_PRIVATE_ADDRESSES=true`). Algo que Docker todavía deja pasar: desde cualquier contenedor del host, un puerto que Compose publica contesta en la dirección de su contenedor, así que código que escapara de Chromium podría tocar el del panel, que de todos modos pide una sesión iniciada; igual con los servicios del propio host que escuchan en todas las direcciones. Por eso el puerto de la base no se publica salvo que agregues `compose.db-port.yaml`.
- Fuera de Docker, corre `price-monitor browser-service` y apunta `PM_BROWSER_SERVICE_URL` a él para tener la misma separación. Aplica él mismo robots.txt, el ritmo por tienda y las reglas de direcciones privadas. En `127.0.0.1:8502` (`http://127.0.0.1:8502`) no necesita token y solo contesta peticiones dirigidas a esta computadora. Con `--socket RUTA` (`unix://RUTA`, Linux y macOS) o cualquier otro `--host`, no arranca sin `PM_BROWSER_SERVICE_TOKEN` (16 caracteres o más), porque quien llegue a él puede hacer que renderice páginas. Entre computadoras sirve HTTPS con `--ssl-certfile` y `--ssl-keyfile` y usa `https://` en `PM_BROWSER_SERVICE_URL`: el token no debe viajar en claro, así que `http://` solo se acepta para esta computadora (`127.0.0.1`, `::1` o `localhost`). Si firmaste el certificado con una CA propia, pon su archivo en `PM_BROWSER_SERVICE_CA_FILE` del monitor y del panel: solo la conexión con el servicio confía en ella, no las descargas de las tiendas ni Telegram.

**La tienda no publica datos estructurados.** El navegador tampoco puede adivinar cuál número es el precio. Dale un selector:

1. Abre la página del producto, haz clic derecho en el precio y elige **Inspeccionar**.
2. Arma un selector CSS para ese elemento, por ejemplo `span.price-current`.
3. `python -m price_monitor add URL --selector "span.price-current"`

Con un selector, el navegador espera a que aparezca ese elemento en lugar de esperar a que la red se calme.

Si un selector deja de coincidir (la tienda cambió su HTML), el producto aparece como `failing` en `list` en lugar de seguir otro número sin avisar.

Al leer el número de un texto, el parser se salta los precios viejos tachados (`<del>`, `<s>`), porcentajes como "-25%", y prefiere el número después de palabras como "Ahora" o "Now" ("Antes $1,999 Ahora $1,499" es 1,499). Con microdata solo cuenta el producto principal de la página; los precios de productos relacionados en la misma página se ignoran, y si varios precios no coinciden y no hay producto principal para distinguirlos, no se adivina ninguno.

## Estructura del proyecto

`core` no sabe nada de bases de datos ni de la web, `storage` y `scraping` no saben nada de los servicios, y los puntos de entrada son los que conectan todo. Una excepción: `services` manda mensajes de Telegram, así que importa `telegram` (y el bot, a su vez, llama a los servicios).

```
src/price_monitor/
  config.py          ajustes de las variables PM_* y de .env
  i18n.py            búsqueda de traducciones compartida por el panel y el bot
  locale_es.py       las traducciones al español (ES)
  core/              reglas puras, sin I/O
    money.py         centavos <-> Decimal, precios plausibles, monedas, formato
    insights.py      precio habitual y detección de descuentos falsos
    alerts.py        reglas de alertas y formato de mensajes
  storage/           base de datos
    models.py        tablas de SQLAlchemy
    repository.py    acceso a datos
    users.py         acceso a datos de cuentas, tokens de inicio de sesión e invitaciones
    status.py        filas de estado del servicio: último mantenimiento, último respaldo, el lease
    database.py      engine, sesiones y actualización del esquema (SQLite en modo WAL)
    migrations/      entorno y versiones de Alembic
  scraping/          sacar un precio de una URL
    fetcher.py       descargador asíncrono: reintentos, ritmo por tienda, robots.txt, redirecciones
    browser.py       renderizador con Chromium sin interfaz (Playwright)
    browser_service.py  el navegador como pequeño servicio HTTP propio (`browser-service`)
    remote_browser.py   el cliente del monitor y del panel para ese servicio
    scraper.py       primero el HTML, el navegador si el HTML no tiene precio
    extractors.py    estrategias de JSON-LD, meta etiquetas, microdata y selector CSS
    price_parser.py  "$1,299.00" / "1.299,00" -> Decimal
  services/          casos de uso compartidos por la CLI, el bot y el panel
    checker.py       una ronda: scrapear -> guardar -> evaluar -> notificar
    round_lease.py   qué proceso revisa precios ahora mismo (el lease en la base)
    products.py      agregar, editar, pausar y quitar productos; validación de entradas
    accounts.py      registro, aprobación, invitaciones, inicio de sesión y conexión con Telegram
    reports.py       modelos de lectura para el panel, la CLI y el bot
    activity.py      mensajes de Telegram sobre cambios de productos y problemas de lectura
    notifications.py notificadores de Telegram y consola
    scheduler.py     modo continuo: rondas por intervalo más el bot
    seed.py          productos reales de las tiendas probadas
    backups.py       respaldos de la base (una copia de SQLite, o pg_dump)
    maintenance.py   el mantenimiento diario: compactación, sesiones vencidas, alertas viejas, respaldo
    watchdog.py      detecta un monitor detenido o respaldos que fallan
    heartbeat.py     el ping del dead man's switch después de cada ronda
  telegram/
    api.py           cliente mínimo de la Bot API
    bot.py           comandos del chat (long polling)
  web/               punto de entrada: el panel (FastAPI)
    app.py           la app: sus ajustes, middleware, páginas de error y /health
    sign_in_pages.py inicio de sesión (Google, Facebook, los enlaces del bot), cierre de sesión, Telegram
    product_pages.py el resumen y los productos de cada persona
    preference_pages.py  idioma, tema, barra lateral y perfil
    support.py       lo que comparten todas las páginas: quién mira, render, avisos, tokens de formulario
    admin_pages.py   las secciones de administración (usuarios, productos, suscripciones, alertas, invitaciones)
    exports/         los reportes descargables: sus datos, PDF (reportlab) y Excel (openpyxl)
    admin.py         el panel avanzado (SQLAdmin), solo para administradores
    auth.py          inicio de sesión con Google (OpenID Connect) y Facebook mediante Authlib
    i18n.py          el idioma de cada petición
    views.py         etiquetas y formato compartidos por las plantillas
    charts.py        la gráfica de precios, dibujada como SVG en el servidor
    templates/       páginas Jinja2; admin/ tiene una por sección de administración
    static/          hoja de estilos y unas cuantas líneas de JavaScript
  errors.py          UserFacingError: errores que leen las personas, traducibles en el panel
  cli.py             punto de entrada: comandos de Typer
tests/               las mismas carpetas que src, más fakes compartidos
```

## Pruebas y revisiones

```bash
python -m pytest
```

```bash
python -m ruff check src tests
```

```bash
python -m mypy
```

Las pruebas de migraciones en PostgreSQL se saltan salvo que `PM_TEST_POSTGRES_URL` apunte a una base desechable (borran sus tablas):

```bash
docker compose -f compose.yaml -f compose.db-port.yaml up -d db
docker compose exec db createdb -U price_monitor price_monitor_test
```

```bash
set PM_TEST_POSTGRES_URL=postgresql+psycopg://price_monitor:<POSTGRES_PASSWORD>@127.0.0.1:5432/price_monitor_test
python -m pytest
```

En macOS / Linux usa `export` en lugar de `set`. El puerto de la base solo se publica mientras la arranques con `compose.db-port.yaml` (ver [Con Docker Compose y PostgreSQL](#con-docker-compose-y-postgresql)); cualquier comando sin él que arranque la base (`up`, `run`) lo despublica. Mientras tanto el servicio `browser` también llega a ella, así que detén los otros servicios del stack mientras corren las pruebas o despublícala al terminar.

GitHub Actions ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) corre todo esto en cada push a `main` y en cada pull request: ruff y mypy, las pruebas en Python 3.12 y 3.13 contra un servicio PostgreSQL con la prueba del navegador real incluida, las pruebas en Windows, la validación de los archivos de Compose y la construcción de la imagen de Docker.

## Uso responsable

Revisa los términos de servicio de cada tienda antes de seguirla. Mantén un intervalo de revisión razonable; los precios rara vez cambian más de unas cuantas veces al día.
