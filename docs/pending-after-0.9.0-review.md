# Pendientes tras la revisión de la fase 0.9.0

Estado al 2026-12-02. Rama `feature/config-modules`. Nada commiteado.

## Verificación actual

Tras los pendientes resueltos el 2026-12-02 (ver más abajo):

- `ruff format --check`, `ruff check` y `mypy src` (76 archivos): sin errores.
- `pytest` (SQLite): 501 passed, 5 skipped. Migraciones contra PostgreSQL 17 desechable: 21 passed.
- `docker compose up` en un proyecto aislado (`pm-verify`, imagen `price-monitor:verify`):
  `browser`, `monitor`, `dashboard` y `db` healthy. El dashboard renderiza `example.com` a
  través de `browser`. `/render` con `text/plain` da 415. En `browser`, Chromium corre con
  sandbox (sin `--no-sandbox`) aunque el `.env` tenga `PM_BROWSER_SANDBOX=false`. El contenedor
  no tiene variables de base de datos ni de Telegram, y no resuelve `db`. En `dashboard` no
  hay procesos de Chromium, y usa el seccomp por defecto de Docker.

Verificación de la fase 0.9.0:

- `ruff format --check` y `ruff check`: sin errores.
- `mypy src`: sin errores (71 archivos).
- `pytest` (SQLite): 466 passed, 5 skipped. Los saltados son el Chromium local de Playwright y
  las migraciones contra PG sin `PM_TEST_POSTGRES_URL`.
- `pytest` con toda la suite forzada a PostgreSQL 17 (un plugin temporal que cambia la URL de
  cada fixture): 465 passed, 6 failed. Los 6 fallos se esperaban: esos tests comprueban el
  respaldo de un archivo SQLite y su WAL, que no existen en PG. Las migraciones contra PG: 21
  passed.
- `docker compose up` completo en un proyecto aislado (`pm-verify`), con:
  - `read_only`, `cap_drop: ALL`, `no-new-privileges` y el perfil seccomp;
  - `migrate` termina con 0; `monitor` y `dashboard` quedan healthy;
  - el dashboard responde 200;
  - `backup` corre como uid 70 y escribe el dump;
  - Chromium con sandbox renderiza dentro del `monitor`.
- `pip-audit`: sin vulnerabilidades conocidas. SQLAlchemy se instala desde una URL, así que
  pip-audit no la revisa.

## Corregido

| Hallazgo | Archivos |
|---|---|
| Lease del round verificado y renovado dentro de la transacción de cada guardado | `services/checker.py` (`_save`, `_LeaseLostError`) |
| Unión de cuentas: un email no verificado (Facebook) no se muestra como identidad | `services/accounts.py`, `telegram/bot.py`, `locale_es.py` |
| Una cuenta admin solo se une a un inicio de sesión con Google | `services/accounts.py` |
| Dar rol de admin revoca los enlaces sin usar | `storage/users.py` (`revoke_links`), `services/accounts.py` |
| Mensaje claro cuando falla el sandbox de Chromium | `scraping/browser.py` |
| Un fallo al compactar un producto no cancela la limpieza ni el backup | `services/maintenance.py` |
| Excel: tras el tope, filas reordenadas por producto | `web/exports/excel.py` |
| `pg_dump` usa la contraseña de la query de la URL | `services/backups.py` |
| SQLAdmin consulta la cuenta en un hilo | `web/admin.py` |
| N+1 de la página de inicio | `web/product_pages.py`, `services/reports.py` |
| **1.** Sandbox de Chromium activo en Docker con `deploy/chrome-seccomp.json`: perfil por defecto de Docker (`moby/profiles`) + `chroot`, y `clone`/`unshare` con máscara (`SCMP_CMP_MASKED_EQ`): solo namespaces de usuario, PID y red, nunca de montaje, cgroup, UTS o IPC. `PM_REGISTRATION=approval` por defecto en `config.py` y en `.env.example` | `compose.yaml`, `deploy/chrome-seccomp.json`, `config.py`, `.env.example`, `README.md` |
| **3.** "login" → "sign-in" en el código (`SIGN_IN_LINK`, `create_sign_in_link`, `SIGN_IN_LINK_LIFETIME`, `start_session(sign_in_token)`, `use_sign_in_link`, `sign_in_with`, `_sign_in` del bot, plantilla, textos, tests). Sin cambios en las rutas `/login-link`, `/login/{provider}`, `?login=`, el comando `/login` ni el valor `"login"` guardado en `auth_tokens.kind` | `storage/users.py`, `services/accounts.py`, `web/sign_in_pages.py`, `web/product_pages.py`, `telegram/bot.py`, `templates/sign_in.html`, `cli.py`, `README.md` |
| **4.** Excel: tope del historial en SQL (`nth_newest_check`, `ORDER BY observed_at DESC OFFSET n-1 LIMIT 1`) y bajado a `MAX_HISTORY_POINTS = 50_000`. Los precios se leen en lotes de 100 productos. El total de chequeos sale del resumen y no de las filas mostradas | `web/exports/data.py`, `storage/repository.py` |
| **5.** Un código de enlace que ataría un chat nuevo pide "yes" y muestra la identidad (email verificado o nombre no confirmado) | `services/accounts.py` (`ConnectedChat.new_chat`), `telegram/bot.py`, `locale_es.py` |
| **6 / 15.** Tope `max_products_per_user` contado bajo un bloqueo de la fila del usuario, en la transacción que guarda, antes del scrape y otra vez al guardar. Dos altas simultáneas de la misma URL nueva acaban suscritas a la misma, sin un falso "Already tracking". Una URL que el usuario ya sigue dice "ya la sigues" aunque esté en el tope | `services/products.py`, `storage/repository.py` (`lock_user`) |
| Una lectura con otro selector no se guarda en el producto que otro usuario guardó mientras tanto | `services/products.py` (`_save_new_product`) |
| **7.** `price_points_for`: semilla por subconsulta correlacionada `LIMIT 1` + rango. `EXPLAIN` sobre 864k filas: de 71 ms a 1,8 + 11,9 ms | `storage/repository.py` |
| **8.** Tests de `browser_sandbox` (por defecto, y que el valor llega a `chromium.launch`) | `tests/scraping/test_browser.py` |
| **9.** Descargas del admin con un helper genérico `_export` tipado, todo en `run_in_threadpool` (la lectura incluida); un usuario inexistente devuelve 404 | `web/admin_pages.py` |
| **10.** Tests: fallo al compactar un producto, tope del historial del Excel, contraseña en la query para `pg_dump`, `notify_chats` con un chat fallando. Los routers ya tenían flujos en `tests/test_web.py` (86 tests) | `tests/` |
| **11.** Límite de 6 altas por minuto por usuario (no admins), en el dashboard (429) y en el bot, contado después de validar la URL y el precio | `services/rate_limit.py`, `web/app.py`, `web/product_pages.py`, `telegram/bot.py` |
| **12.** Servicio `backup` como `70:70`, `cap_drop: ALL`, `read_only`, `no-new-privileges` (requiere `sudo chown 70:70 backups`) | `compose.yaml`, `README.md` |
| **13.** Detalles: comentario de `_deliver`, `_db` → `_run_db`, cookies arriba en `web/support.py`, comentario de `.env.example`, consulta nombrada en `ix_alerts_created_at`, `pool_size=10`/`max_overflow=30` (solo fuera de SQLite), `price_chart` fuera del event loop | varios |
| **14.** Lease renovado por una tarea de fondo (parada con un `asyncio.Event`, nunca cancelada a mitad, y serializada con un `threading.Lock` junto a los guardados). Se comprueba antes de cada reenvío de alertas pendientes. Liberarlo no compite con una renovación en curso | `services/checker.py` |
| **14.** Un `/resume` concurrente ya no se pierde: `pause_failing` solo pausa si `failing_since` sigue igual (UPDATE condicional), y `/resume` reinicia el reloj primero (también condicional). `set_active` escribe con un UPDATE explícito | `services/checker.py`, `services/products.py`, `storage/repository.py` |
| **15.** `_mark_safely`: un fallo al marcar inicio o fin no aborta la ronda | `services/checker.py` |
| Orden de bloqueos: `unsubscribe` toma primero la fila del producto (`FOR UPDATE`), como el checker | `storage/repository.py` |
| **Bug previo encontrado al probar en PG:** `StatusRepository.claim` siempre devolvía False en PostgreSQL. Con SQLAlchemy 2.1 y psycopg, un `INSERT ... ON CONFLICT` da `rowcount=-1`, así que el lease nunca se tomaba en un arranque limpio. Ahora usa `RETURNING`. Helper `_rowcount` para el resto | `storage/status.py`, `storage/repository.py` |
| **Bug previo encontrado con `docker compose up`:** con Docker 29 el tmpfs `/home/app` se montaba como `root:root 700`; `migrate`, `monitor` y `dashboard` fallaban con `PermissionError: '.env'`. Ahora se monta con `uid=10001,gid=10001` | `compose.yaml` |

## Hecho después (2026-12-02): lo que se había dejado

| Punto | Qué se hizo | Archivos |
|---|---|---|
| **2.** Rutas a `def` | `home`, `add_page`, `product_page` y `profile_page` son `def`. Las que esperan algo async (scrape, OAuth, Telegram, fotos) siguen `async`. `gate` y `_admin` quedan como una sola función síncrona cada una; desde rutas `async` se llaman con `run_in_threadpool` | `web/product_pages.py`, `web/preference_pages.py`, `web/support.py`, `web/sign_in_pages.py`, `web/admin_pages.py` |
| Clase `RoundLease` | `take`, `renew(mark_progress=)`, `transaction()`, `kept(mark_progress=)` y `release`, con su `threading.Lock`. Tests propios en `tests/services/test_round_lease.py` | `services/round_lease.py`, `services/checker.py` |
| `PM_ADDS_PER_MINUTE` | Ajuste `adds_per_minute` (por defecto `DEFAULT_ADDS_PER_MINUTE = 6`), en el dashboard y en el bot | `config.py`, `services/rate_limit.py`, `web/app.py`, `telegram/bot.py`, `services/scheduler.py`, `.env.example`, `README.md` |
| Código de enlace en la cookie | La cookie guarda `{account, nonce, at}`. El código se deriva con HMAC-SHA256 y una clave que solo tiene el servidor (`app.state.link_code_key`); en la base solo está su hash | `web/support.py`, `web/app.py`, `services/accounts.py` (`derive_link_secret`), `storage/users.py` (`create_token(secret=)`) |
| Índice para `summaries` | `ix_price_observations_summary (product_id, currency, price_cents, id)`, migración 0011. Con 864k filas: SQLite de 92 a 23 ms (índice cubriente), PostgreSQL 17 de 64 a 42 ms (Index Only Scan, 0 heap fetches) | `storage/models.py`, `migrations/versions/0011_price_summary_index.py` |
| Excel pasado de 50.000 chequeos | Se quitó `first_checked`: salía del historial recortado y no se mostraba. `ProductLine.history_from` marca dónde empieza un historial recortado (también si los chequeos viejos estaban en otra moneda). El Excel lo dice en el resumen y el PDF en "Cambios de precio desde…" | `web/exports/data.py`, `excel.py`, `pdf.py`, `locale_es.py` |
| Render en un servicio aparte | Comando `browser-service` (Starlette: `POST /render` solo JSON, 503 cuando no hay página libre a tiempo, `GET /health`). Cliente `RemoteBrowser` con `PM_BROWSER_SERVICE_URL`. En Compose, el servicio `browser` está solo en la red `browser`, sin `.env`, sin acceso a `db`, con el sandbox siempre activo y el único con el perfil seccomp de Chromium. `monitor` y `dashboard` usan el seccomp por defecto de Docker. `read_capped` pasó a `scraping/responses.py` | `scraping/browser_service.py`, `scraping/remote_browser.py`, `scraping/responses.py`, `scraping/fetcher.py`, `cli.py`, `compose.yaml`, `README.md`, `.env.example` |

### Corregido tras la revisión de esta tanda

- `history_from` se calcula con los puntos sin filtrar por moneda (revisión de calidad).
- Timeout del cliente: `4 × PM_BROWSER_TIMEOUT_SECONDS + 30 s`. El servicio espera como máximo un render completo por una página libre y, si no la consigue, responde 503 "busy". Un `ReadTimeout` ya no se presenta como "no se pudo conectar" (revisiones de calidad y de rendimiento).
- En el fetcher, el turno de la tienda se espera antes de tomar una página del navegador. Con el servicio, el ritmo por tienda lo pone el servicio (revisión de rendimiento).
- `browser` siempre corre con `PM_BROWSER_SANDBOX=true`. El mensaje de error ya no sugiere apagarlo. `/render` exige `application/json`, así una página no puede hacerle un POST sin un preflight de CORS (revisión de seguridad).
- `marks_progress` dejó de ser estado público y pasó a ser un argumento. El default del límite es una sola constante. El código de enlace va en un dict y no en una lista posicional. Se añadieron tests directos del lease (revisión de mantenibilidad).
- La función `history_from` se renombró a `earliest_history_from` para no tapar el campo (revisión de nombres).

## Dejado a propósito

- **`nth_newest_check` del Excel.** Hace un top-N heapsort: 76 ms con 50 productos y 136 ms con
  300 sobre 864k filas. Aceptable para una descarga de admin.
- **Sin token en `/render`.** El servicio solo es alcanzable desde la red `browser` (monitor y
  dashboard) y solo acepta JSON. Un token compartido añadiría configuración sin cerrar nada nuevo.
- **`browser` puede abrir conexiones a los puertos de `monitor` y `dashboard`.** Es un riesgo
  residual si Chromium escapara del sandbox; el dashboard pide sesión y CSRF. Está documentado
  en el README.
- **El servicio no cancela un render cuando el cliente se va.** Con el tope de cola (503) y el
  timeout del cliente cubriendo un render en espera más el propio, no debería pasar.
- **Índice 0011 sin `CONCURRENTLY`.** `migrate` corre antes de que arranquen `monitor` y
  `dashboard`, así que nadie escribe mientras se crea. El Index Only Scan depende del
  autovacuum, que basta para una tabla de solo inserciones y una compactación diaria.
- **Renombrar `gate`/`_admin` o acortar los docstrings de módulo.** Los nombres vienen de
  antes, y los docstrings largos siguen el estilo del proyecto.
- **Pruebas del lease a través del checker.** Ya hay tests directos; los del checker se quedan
  como pruebas de integración.

## Restricciones

- No leer `.env`, `price_monitor.db` ni `backups/`.
- No hacer commit salvo que el usuario lo pida.
