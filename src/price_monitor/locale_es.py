"""Spanish for every text people read: the dashboard, the Telegram bot, its alerts and
notices. Looked up by the English text (see i18n.py); placeholders like {name} must stay
the same."""

ES: dict[str, str] = {
    # Shell
    "Skip to content": "Saltar al contenido",
    "Navigation": "Navegación",
    "Main": "Principal",
    "Overview": "Resumen",
    "Add product": "Agregar producto",
    "Admin": "Administración",
    "Admin sections": "Secciones de administración",
    "Users": "Usuarios",
    "Products": "Productos",
    "Subscriptions": "Suscripciones",
    "Alerts": "Alertas",
    "Invites": "Invitaciones",
    "(paused)": "(en pausa)",
    "Administrator": "Admin",
    "Member": "Miembro",
    "Sign out": "Cerrar sesión",
    "Local mode · single user": "Modo local · un solo usuario",
    "Open navigation": "Abrir navegación",
    "Price Monitor home": "Inicio de Price Monitor",
    "Breadcrumb": "Ruta de navegación",
    "Prices are checked on a schedule · times in UTC": (
        "Los precios se revisan periódicamente · horas en UTC"
    ),
    "Language": "Idioma",
    "Dismiss": "Cerrar",
    "Done": "Listo",
    "Heads up": "Atención",
    "Copied": "Copiado",
    "Copy": "Copiar",
    # Overview
    "Your products": "Tus productos",
    "Prices compared with each product's usual price, so only real discounts and drops are "
    "flagged.": (
        "Precios comparados con el precio habitual de cada producto, para marcar solo "
        "descuentos y bajadas reales."
    ),
    "Track prices and get told about real discounts.": (
        "Sigue precios y entérate de los descuentos reales."
    ),
    "Summary": "Resumen",
    "Tracked products": "Productos seguidos",
    "{active} active · {paused} paused": "{active} activos · {paused} en pausa",
    "Real discounts": "Descuentos reales",
    "Below their usual price": "Por debajo de su precio habitual",
    "At your target": "En tu precio objetivo",
    "Of {count} with a target set": "De {count} con precio objetivo",
    "Failing checks": "Revisiones con error",
    "Need attention": "Requieren atención",
    "All checks healthy": "Todas las revisiones sin errores",
    "All products": "Todos los productos",
    "{count} product": "{count} producto",
    "{count} products": "{count} productos",
    "{shown} of {total}": "{shown} de {total}",
    "Show": "Mostrar",
    "All": "Todos",
    "At target": "En tu objetivo",
    "Needs attention": "Requiere atención",
    "Filter products": "Filtrar productos",
    "Search products…": "Buscar productos…",
    "Product": "Producto",
    "Photo": "Foto",
    "Verdict": "Veredicto",
    "Current": "Actual",
    "vs usual": "vs habitual",
    "Usual": "Habitual",
    "Last 30 days": "Últimos 30 días",
    "Status": "Estado",
    "target {price}": "objetivo {price}",
    "No price yet": "Sin precio aún",
    "No products match these filters.": "Ningún producto coincide con estos filtros.",
    "No products yet": "Aún no hay productos",
    "Add your first product to start tracking its price": (
        "Agrega tu primer producto para empezar a seguir su precio"
    ),
    "or send {command} to the bot": "o envía {command} al bot",
    "Add one with the bot or the CLI.": "Agrega uno con el bot o la CLI.",
    "Sign in faster next time": "Inicia sesión más rápido la próxima vez",
    "Add a sign-in to this account, so you don't need a /login link from the bot.": (
        "Agrega un inicio de sesión a esta cuenta para no necesitar un enlace /login del bot."
    ),
    "Add {provider} sign-in": "Agregar inicio de sesión con {provider}",
    # Add product page
    "Paste the address of a product page from any store": (
        "Pega la dirección de la página de un producto de cualquier tienda"
    ),
    "Reading the page…": "Leyendo la página…",
    "Product page URL": "URL de la página del producto",
    "Name": "Nombre",
    "optional": "opcional",
    "Defaults to the page title": "Por defecto, el título de la página",
    "Target price": "Precio objetivo",
    "e.g. 1299.90": "p. ej. 1299.90",
    "You'll get an alert when the price reaches it.": (
        "Recibirás una alerta cuando el precio llegue a ese monto."
    ),
    "Advanced options": "Opciones avanzadas",
    "CSS selector of the price": "Selector CSS del precio",
    "Only for stores without structured data": "Solo para tiendas sin datos estructurados",
    "Always read it with a headless browser": "Leerlo siempre con un navegador sin interfaz",
    "Save without reading the page first": "Guardar sin leer la página primero",
    "The page is read first, so a wrong URL or selector is caught now. That can take a few "
    "seconds.": (
        "Primero se lee la página, para detectar ahora una URL o selector incorrectos. Puede "
        "tardar unos segundos."
    ),
    "Your product links": "Enlaces de tus productos",
    "The products you already track: copy a link, or check before adding one twice.": (
        "Los productos que ya sigues: copia un enlace o revisa antes de agregar uno repetido."
    ),
    "Link of {name}": "Enlace de {name}",
    "Link copied: {name}": "Enlace copiado: {name}",
    "Could not copy: the link is selected, press Ctrl+C.": (
        "No se pudo copiar: el enlace está seleccionado, presiona Ctrl+C."
    ),
    "Open in a new tab": "Abrir en una pestaña nueva",
    "Search by name or link…": "Buscar por nombre o enlace…",
    "Filter links": "Filtrar enlaces",
    "Copy link": "Copiar enlace",
    "Copy link of {name}": "Copiar enlace de {name}",
    "Open the store page of {name} (new tab)": (
        "Abrir la página de la tienda de {name} (pestaña nueva)"
    ),
    "Details": "Detalles",
    "No products match this search.": "Ningún producto coincide con esta búsqueda.",
    "The links of the products you track show up here, ready to copy.": (
        "Aquí aparecen los enlaces de los productos que sigues, listos para copiar."
    ),
    "Paused": "En pausa",
    "Failing": "Con error",
    "OK": "OK",
    # Product page
    "Switch product": "Cambiar de producto",
    "Go": "Ir",
    "(opens the product page)": "(abre la página del producto)",
    "Open product page": "Abrir página del producto",
    "Last check failed.": "La última revisión falló.",
    "Prices": "Precios",
    "Current price": "Precio actual",
    "Latest check": "Última revisión",
    "Median daily price over the last {days} days": (
        "Mediana del precio diario de los últimos {days} días"
    ),
    "Usual price": "Precio habitual",
    "Median of {days} days": "Mediana de {days} días",
    "Lowest recorded": "Mínimo registrado",
    "At its lowest": "En su mínimo",
    "All-time low": "Mínimo histórico",
    "Your target": "Tu precio objetivo",
    "Reached": "Alcanzado",
    "{amount} to go": "Faltan {amount}",
    "Set a target": "Fijar un objetivo",
    "No target": "Sin objetivo",
    "Price history": "Historial de precios",
    "Legend": "Leyenda",
    "Price": "Precio",
    "Target": "Objetivo",
    "Period": "Periodo",
    "30 days": "30 días",
    "90 days": "90 días",
    "1 year": "1 año",
    "No prices recorded in this period.": "No hay precios registrados en este periodo.",
    "Every check in this period (table view)": "Cada revisión de este periodo (tabla)",
    "Checked": "Revisado",
    "Currency": "Moneda",
    "Price changes": "Cambios de precio",
    "Newest first": "Más recientes primero",
    "Date (UTC)": "Fecha (UTC)",
    "Change": "Cambio",
    "first price": "primer precio",
    "No changes in this period.": "No hay cambios en este periodo.",
    "Store": "Tienda",
    "Checking": "Monitoreo",
    "Read from": "Se lee de",
    "Headless browser": "Navegador sin interfaz",
    "Page HTML": "HTML de la página",
    "Checks in period": "Revisiones en el periodo",
    "Alerts sent": "Alertas enviadas",
    "Delivered": "Entregada",
    "Gave up": "No entregada",
    "Pending": "Pendiente",
    "No alerts for this product yet.": "Aún no hay alertas para este producto.",
    "Manage this product": "Administrar este producto",
    "Changes apply to your subscription only.": "Los cambios se aplican solo a tu suscripción.",
    "Changes apply to your subscription only, except how it is read.": (
        "Los cambios se aplican solo a tu suscripción, excepto cómo se lee."
    ),
    "Get an alert when it costs this or less. Leave empty to clear it.": (
        "Recibe una alerta cuando cueste esto o menos. Déjalo vacío para quitarlo."
    ),
    "Empty clears it": "Déjalo vacío para quitarlo",
    "Save target": "Guardar objetivo",
    "Being checked.": "Se está monitoreando.",
    "Paused: its history is kept but it is not checked.": (
        "En pausa: se conserva su historial pero no se revisa."
    ),
    "Pause checking": "Pausar monitoreo",
    "Resume checking": "Reanudar monitoreo",
    "How it is read": "Cómo se lee",
    "Read with a headless browser.": "Se lee con un navegador sin interfaz.",
    "Read from the downloaded HTML (the browser only if the HTML has no price).": (
        "Se lee del HTML descargado (el navegador solo si el HTML no tiene precio)."
    ),
    "Read from the HTML": "Leer del HTML",
    "Always use the browser": "Usar siempre el navegador",
    "Stop tracking": "Dejar de seguir",
    "Stop tracking this product, with my target and alerts": (
        "Dejar de seguir este producto, con mi objetivo y alertas"
    ),
    # Verdicts, statuses and alert reasons
    "Real discount": "Descuento real",
    "Fake discount": "Descuento falso",
    "Learning prices": "Aprendiendo precios",
    "Suspicious price": "Precio sospechoso",
    "Target reached": "Objetivo alcanzado",
    "Price drop": "Bajada de precio",
    "Lowest ever": "El más bajo",
    "{percent}% below its usual price of {usual}.": (
        "{percent}% por debajo de su precio habitual de {usual}."
    ),
    "The store raised it to {peak} on {when} and it is now back near its usual {usual}. The "
    '"discount" only undoes that increase.': (
        "La tienda lo subió a {peak} el {when} y ahora volvió cerca de su habitual {usual}. El "
        '"descuento" solo deshace esa subida.'
    ),
    "Around its usual price of {usual} ({change}).": (
        "Cerca de su precio habitual de {usual} ({change})."
    ),
    "It takes {days} days of history to learn the usual price. Until then, alerts compare only "
    "with the previous check.": (
        "Se necesitan {days} días de historial para conocer el precio habitual. Mientras tanto, "
        "las alertas solo comparan con la revisión anterior."
    ),
    "Far below its usual {usual}; probably a scraping error.": (
        "Muy por debajo de su habitual {usual}; probablemente un error de lectura."
    ),
    "Far above its usual {usual}; probably a scraping error.": (
        "Muy por encima de su habitual {usual}; probablemente un error de lectura."
    ),
    "Price over time, {currency}": "Precio en el tiempo, {currency}",
    # Notices after an action
    "It is already at or below that: you'll get the alert on the next check.": (
        "Ya está en ese precio o por debajo: recibirás la alerta en la próxima revisión."
    ),
    "Tracking {name}.": "Ahora sigues {name}.",
    " Current price: {price}.": " Precio actual: {price}.",
    " Current price: {price}, read after rendering the page in a browser.": (
        " Precio actual: {price}, leído tras mostrar la página en un navegador."
    ),
    "{error}. Fix the URL or selector, or tick “Save without reading the page first” to add it "
    "anyway.": (
        "{error}. Corrige la URL o el selector, o marca “Guardar sin leer la página primero” "
        "para agregarlo de todos modos."
    ),
    "That product no longer exists.": "Ese producto ya no existe.",
    "Target cleared for {name}.": "Objetivo quitado de {name}.",
    "Target for {name} set to {price}.": "Objetivo de {name} fijado en {price}.",
    "{name} paused.": "Se pausó {name}.",
    "{name} resumed.": "Se reanudó {name}.",
    "{name} will be read with a browser.": "{name} se leerá con un navegador.",
    "{name} will be read from the downloaded HTML.": "{name} se leerá del HTML descargado.",
    "Tick the box to confirm.": "Marca la casilla para confirmar.",
    "Stopped tracking {name}.": "Dejaste de seguir {name}.",
    "You can now sign in with {provider}.": "Ya puedes iniciar sesión con {provider}.",
    "This form expired. Reload the page and try again.": (
        "Este formulario expiró. Recarga la página e inténtalo de nuevo."
    ),
    "This dashboard is read-only.": "Este panel es de solo lectura.",
    "Only admins switch how a product is read.": (
        "Solo los administradores cambian cómo se lee un producto."
    ),
    # Error pages
    "Not allowed": "No permitido",
    "Page not found": "Página no encontrada",
    "Something went wrong": "Algo salió mal",
    "Something went wrong.": "Algo salió mal.",
    "There is nothing at this address.": "No hay nada en esta dirección.",
    "Back to the dashboard": "Volver al panel",
    "Product not found": "Producto no encontrado",
    "You don't track that product (any more).": "No sigues ese producto (o ya no).",
    "Account blocked": "Cuenta bloqueada",
    "This account can't use Price Monitor. Ask an admin if that's a mistake.": (
        "Esta cuenta no puede usar Price Monitor. Pregunta a un administrador si es un error."
    ),
    # Sign in
    "Sign in": "Iniciar sesión",
    "Price intelligence": "Inteligencia de precios",
    "Know when a discount is real.": "Descubre cuándo un descuento es real.",
    "Every price compared with its usual price over {days} days": (
        "Cada precio comparado con su precio habitual de {days} días"
    ),
    "Fake discounts flagged before you buy": "Descuentos falsos marcados antes de comprar",
    "Telegram alerts at your target or the lowest price": (
        "Alertas por Telegram en tu objetivo o en el precio más bajo"
    ),
    "Welcome back": "Hola de nuevo",
    "Sign in to see your tracked prices and real discounts.": (
        "Inicia sesión para ver tus precios seguidos y los descuentos reales."
    ),
    "Sign in with {provider}": "Iniciar sesión con {provider}",
    "New here? Signing in creates your account; the next step connects Telegram, where your "
    "price alerts arrive.": (
        "¿Primera vez aquí? Al iniciar sesión se crea tu cuenta; el siguiente paso conecta "
        "Telegram, donde llegan tus alertas de precio."
    ),
    "An admin approves new accounts.": "Un administrador aprueba las cuentas nuevas.",
    "or": "o",
    "Already use the Telegram bot? Send {command} to it and open the link it replies with. The "
    "link works once, for a few minutes.": (
        "¿Ya usas el bot de Telegram? Envíale {command} y abre el enlace con el que responde. "
        "El enlace funciona una vez, durante unos minutos."
    ),
    "Send {command} to the Telegram bot and open the link it replies with. The link works "
    "once, for a few minutes.": (
        "Envía {command} al bot de Telegram y abre el enlace con el que responde. El enlace "
        "funciona una vez, durante unos minutos."
    ),
    "That sign-in link was already used or has expired.": (
        "Ese enlace de inicio de sesión ya se usó o expiró."
    ),
    "Continue to the dashboard": "Continuar al panel",
    "This sign-in link works once. Only continue if you asked for it.": (
        "Este enlace de inicio de sesión funciona una sola vez. Continúa solo si tú lo pediste."
    ),
    "Your session has ended.": "Tu sesión terminó.",
    "The sign-in was cancelled.": "Se canceló el inicio de sesión.",
    "That sign-in expired or was started in another tab. Please try again.": (
        "Ese inicio de sesión expiró o se inició en otra pestaña. Inténtalo de nuevo."
    ),
    "The sign-in could not be completed. Please try again.": (
        "No se pudo completar el inicio de sesión. Inténtalo de nuevo."
    ),
    "The sign-in provider did not say who you are. Please try again.": (
        "El proveedor de inicio de sesión no indicó quién eres. Inténtalo de nuevo."
    ),
    # Waiting and connecting
    "Waiting for approval": "Esperando aprobación",
    "Almost there": "Ya casi",
    "Your account is waiting for an admin's approval. The bot will tell you in Telegram when "
    "it's ready, and this page opens by itself.": (
        "Tu cuenta espera la aprobación de un administrador. El bot te avisará por Telegram "
        "cuando esté lista, y esta página se abrirá sola."
    ),
    "Watching for approval…": "Esperando la aprobación…",
    "Check again": "Revisar de nuevo",
    "Connect Telegram": "Conectar Telegram",
    "Install Telegram": "Instala Telegram",
    "On your phone or computer, if you don't have it.": (
        "En tu teléfono o computadora, si no lo tienes."
    ),
    "Get Telegram": "Obtener Telegram",
    "Open the Price Monitor bot": "Abre el bot de Price Monitor",
    "With one of these buttons.": "Con uno de estos botones.",
    "Open in Telegram Web": "Abrir en Telegram Web",
    "On a computer? Scan this with your phone's camera instead": (
        "¿En una computadora? Escanea esto con la cámara de tu teléfono"
    ),
    "Press Start": "Toca Iniciar",
    "Find the Price Monitor bot": "Busca el bot de Price Monitor",
    "In Telegram, and send it this message:": "En Telegram, y envíale este mensaje:",
    # Telegram alerts page
    "Telegram alerts": "Avisos de Telegram",
    "Price Monitor tells you in Telegram when a price drops, reaches your target or a "
    "discount is real.": (
        "Price Monitor te avisa por Telegram cuando un precio baja, llega a tu objetivo o un "
        "descuento es real."
    ),
    "Until you connect it you can use the dashboard as usual, but no alert reaches you.": (
        "Mientras no lo conectes puedes usar el panel con normalidad, pero no te llegará ningún "
        "aviso."
    ),
    "In the chat that opens. If you already had a chat with the bot and nothing happens, "
    "send it this message:": (
        "En el chat que se abre. Si ya tenías un chat con el bot y no pasa nada, envíale este "
        "mensaje:"
    ),
    "Waiting for Telegram… This page updates by itself when the bot answers.": (
        "Esperando a Telegram… Esta página se actualiza sola cuando el bot responda."
    ),
    "Already use the bot? Do the same from your usual chat: this sign-in joins your existing "
    "account, with its products. The code works once, for {minutes} minutes.": (
        "¿Ya usas el bot? Haz lo mismo desde tu chat de siempre: esta sesión se une a tu cuenta "
        "existente, con sus productos. El código funciona una vez, durante {minutes} minutos."
    ),
    "Your alerts arrive in your chat with {bot}.": "Tus avisos llegan a tu chat con {bot}.",
    "Your alerts arrive in your chat with the bot.": "Tus avisos llegan a tu chat con el bot.",
    "Open the chat": "Abrir el chat",
    "Send a test message": "Enviar un mensaje de prueba",
    "Test message sent. Check your chat with the bot.": (
        "Mensaje de prueba enviado. Revisa tu chat con el bot."
    ),
    "Telegram did not take the message. If you blocked the bot, unblock it in Telegram and "
    "try again.": (
        "Telegram no aceptó el mensaje. Si bloqueaste el bot, desbloquéalo en Telegram e "
        "inténtalo de nuevo."
    ),
    "✅ Test from Price Monitor: your price alerts arrive in this chat.": (
        "✅ Prueba de Price Monitor: tus avisos de precios llegan a este chat."
    ),
    "The bot is not answering: it runs with the price monitor, which is stopped. Start it "
    "with {command}.": (
        "El bot no responde: funciona junto con el monitor de precios, que está detenido. "
        "Inícialo con {command}."
    ),
    "The bot is not answering right now, so connecting may take a while. Try again later.": (
        "El bot no responde en este momento, así que conectar puede tardar. Inténtalo más tarde."
    ),
    "Connect Telegram to get your price alerts.": (
        "Conecta Telegram para recibir tus avisos de precios."
    ),
    "Connect Telegram while you wait": "Conectar Telegram mientras esperas",
    "Your account is waiting for an admin's approval. This page opens by itself when it's ready.": (
        "Tu cuenta espera la aprobación de un administrador. Esta página se abre sola cuando "
        "esté lista."
    ),
    # Admin pages
    "Advanced panel": "Panel avanzado",
    "Edit any field of these records in the advanced panel (English).": (
        "Edita cualquier campo de estos registros en el panel avanzado (en inglés)."
    ),
    "Search": "Buscar",
    "Search…": "Buscar…",
    "Nothing matches this search.": "Nada coincide con esta búsqueda.",
    "Everyone with an account: approve sign-ups and block or unblock people.": (
        "Todas las personas con cuenta: aprueba registros y bloquea o desbloquea usuarios."
    ),
    "Every product anyone tracks, shared by everyone who tracks the same page.": (
        "Todos los productos que alguien sigue, compartidos por quienes siguen la misma página."
    ),
    "Who tracks which product, with their target.": "Quién sigue qué producto, con su objetivo.",
    "Price alerts sent by Telegram, newest first.": (
        "Alertas de precio enviadas por Telegram, las más recientes primero."
    ),
    "Invite links let someone sign up when sign-ups need an invite.": (
        "Los enlaces de invitación permiten registrarse cuando el registro requiere invitación."
    ),
    "{count} user": "{count} usuario",
    "{count} users": "{count} usuarios",
    "User": "Usuario",
    "Sign-in": "Acceso con",
    "Created": "Creación",
    "Actions": "Acciones",
    "You": "Tú",
    "Connected": "Conectado",
    "Not connected": "Sin conectar",
    "Blocked account": "Cuenta bloqueada",
    "Active account": "Cuenta activa",
    "Approve {name}": "Aprobar a {name}",
    "Reject {name}": "Rechazar a {name}",
    "Block {name}": "Bloquear a {name}",
    "Unblock {name}": "Desbloquear a {name}",
    "Reject {name}? Their account is blocked until you unblock it.": (
        "¿Rechazar a {name}? Su cuenta queda bloqueada hasta que la desbloquees."
    ),
    "Block {name}? They are signed out everywhere until you unblock them.": (
        "¿Bloquear a {name}? Se cerrarán todas sus sesiones hasta que desbloquees su cuenta."
    ),
    "Telegram did not take the message, so tell them yourself.": (
        "Telegram no aceptó el mensaje; avísale tú."
    ),
    "My products": "Mis productos",
    "{count} sign-up waiting": "{count} registro pendiente",
    "{count} sign-ups waiting": "{count} registros pendientes",
    "Advanced panel (English)": "Panel avanzado (en inglés)",
    "The newest {count} of {total}": "Los {count} más recientes de {total}",
    "Monitoring": "Monitoreo",
    "On": "Encendido",
    "Invite": "Invitación",
    "Revoke invite #{id}": "Revocar invitación #{id}",
    "Revoke invite #{id}? Its link stops working.": (
        "¿Revocar la invitación #{id}? Su enlace dejará de funcionar."
    ),
    "That invite was already used or no longer exists.": (
        "Esa invitación ya se usó o ya no existe."
    ),
    "Approve": "Aprobar",
    "Reject": "Rechazar",
    "Block": "Bloquear",
    "Unblock": "Desbloquear",
    "{name} can now use Price Monitor.": "{name} ya puede usar Price Monitor.",
    "{name} was turned down.": "Se rechazó a {name}.",
    "{name} was blocked.": "Se bloqueó a {name}.",
    "{name} was unblocked.": "Se desbloqueó a {name}.",
    "Only admins can open this page.": "Solo los administradores pueden abrir esta página.",
    "Admins cannot be blocked": "No se puede bloquear a un administrador",
    "Followers": "Lo siguen",
    "Last check": "Última revisión",
    "Link": "Enlace",
    "Nobody tracks a product yet.": "Nadie sigue productos todavía.",
    "{count} subscription": "{count} suscripción",
    "{count} subscriptions": "{count} suscripciones",
    "The target alert was sent": "Se envió la alerta del objetivo",
    "No subscriptions yet.": "Aún no hay suscripciones.",
    "{count} alert": "{count} alerta",
    "{count} alerts": "{count} alertas",
    "newest {count}": "las {count} más recientes",
    "Reasons": "Motivos",
    "Delivery": "Entrega",
    "No alerts sent yet.": "Aún no se han enviado alertas.",
    "Invite created.": "Invitación creada.",
    "Send this link to the person you invite. It is shown only now, works once and expires in "
    "{days} days.": (
        "Envía este enlace a la persona que invitas. Solo se muestra ahora, funciona una vez y "
        "vence en {days} días."
    ),
    "Invite link": "Enlace de invitación",
    "{count} invite": "{count} invitación",
    "{count} invites": "{count} invitaciones",
    "New invite": "Nueva invitación",
    "Created by": "Creada por",
    "Expires": "Vence",
    "Used by {name}": "Usada por {name}",
    "Expired": "Vencida",
    "Not used yet": "Sin usar",
    "Revoke": "Revocar",
    "Invite revoked.": "Invitación revocada.",
    "No invites yet.": "Aún no hay invitaciones.",
    # Errors from the services (their templates; see UserFacingError)
    "The URL must start with http:// or https://": "La URL debe empezar con http:// o https://",
    "The target price must be greater than zero": "El precio objetivo debe ser mayor que cero",
    "That account already signs in to another Price Monitor account.": (
        "Esa cuenta ya inicia sesión en otra cuenta de Price Monitor."
    ),
    "That account is already connected to another Telegram chat.": (
        "Esa cuenta ya está conectada a otro chat de Telegram."
    ),
    "This account is blocked.": "Esta cuenta está bloqueada.",
    "That invite link is not valid: it was already used or it expired. Ask for a new one.": (
        "Ese enlace de invitación no es válido: ya se usó o venció. Pide uno nuevo."
    ),
    "This bot is private. Ask its owner for an invite link.": (
        "Este bot es privado. Pide a su dueño un enlace de invitación."
    ),
    "That link has expired or was already used. Open the dashboard again for a new one.": (
        "Ese enlace venció o ya se usó. Vuelve a abrir el panel para obtener uno nuevo."
    ),
    "That dashboard account is an admin, so it cannot be joined to this one. Ask an admin "
    "for help.": (
        "Esa cuenta del panel es de administrador, así que no se puede unir a esta. Pide ayuda "
        "a un administrador."
    ),
    "Browser rendering is not available": "El navegador para mostrar páginas no está disponible",
    "The browser is busy; try again later": (
        "El navegador está ocupado; vuelve a intentarlo más tarde"
    ),
    "Price Monitor is shutting down; try again later": (
        "Price Monitor se está apagando; vuelve a intentarlo más tarde"
    ),
    "The browser service is busy; try again later": (
        "El servicio del navegador está ocupado; vuelve a intentarlo más tarde"
    ),
    "The browser service took too long to render the page": (
        "El servicio del navegador tardó demasiado en mostrar la página"
    ),
    "{url} is not a valid URL": "{url} no es una URL válida",
    "{text} is not a valid amount; use a plain number like 1299.99": (
        "{text} no es una cantidad válida; usa un número simple como 1299.99"
    ),
    "The target price can be at most {max}": "El precio objetivo puede ser como máximo {max}",
    "You are adding products too fast; wait a minute and try again.": (
        "Estás agregando productos demasiado rápido; espera un minuto y vuelve a intentarlo."
    ),
    "You can track at most {count} products; remove one first": (
        "Puedes seguir como máximo {count} productos; quita uno primero"
    ),
    "A CSS selector needs the page to be checked when it is added": (
        "Un selector CSS requiere revisar la página al agregar el producto"
    ),
    "Already tracking {url}": "Ya sigues {url}",
    "You already track #{id} {name}": "Ya sigues #{id} {name}",
    "No product with id {id}": "No existe el producto #{id}",
    "No user with id {id}": "No existe el usuario #{id}",
    "User #{id} is not waiting for approval": "El usuario #{id} no está esperando aprobación",
    "You already sign in with {who}; an account can have one sign-in.": (
        "Ya inicias sesión con {who}; una cuenta puede tener un solo inicio de sesión."
    ),
    "Your account already signs in with {where}. Sign out of the dashboard and sign in with "
    "that one.": (
        "Tu cuenta ya inicia sesión con {where}. Cierra sesión en el panel e inicia sesión con esa."
    ),
    # The add page's store window and the "Add to Price Monitor" bookmark.
    "Browse a store": "Explorar una tienda",
    "Don't have the link yet?": "¿Aún no tienes el enlace?",
    "Open a store in a new tab and send the product back with your bookmark.": (
        "Abre una tienda en otra pestaña y regresa el producto con tu marcador."
    ),
    "The store opens in a new tab; the product's link comes back here by itself.": (
        "La tienda se abre en otra pestaña; el enlace del producto regresa aquí solo."
    ),
    "Waiting for a product from {host}…": "Esperando un producto de {host}…",
    "The store tab was closed. Open it again to keep looking.": (
        "Se cerró la pestaña de la tienda. Ábrela de nuevo para seguir buscando."
    ),
    "The browser blocked the new tab: allow pop-ups for this site and try again.": (
        "El navegador bloqueó la nueva pestaña: permite las ventanas emergentes de este sitio y "
        "vuelve a intentarlo."
    ),
    "Type the store's full address, e.g. amazon.com.mx": (
        "Escribe la dirección completa de la tienda, p. ej. amazon.com.mx"
    ),
    "Enter an address that starts with http:// or https://": (
        "Escribe una dirección que empiece con http:// o https://"
    ),
    "Could not read the clipboard: paste the link with Ctrl+V.": (
        "No se pudo leer el portapapeles: pega el enlace con Ctrl+V."
    ),
    "Product link added to the form.": "Enlace del producto agregado al formulario.",
    "Close the store window": "Cerrar la ventana de la tienda",
    "Close": "Cerrar",
    "Store address": "Dirección de la tienda",
    "Store address, e.g. https://www.store.example": (
        "Dirección de la tienda, p. ej. https://www.tienda.example"
    ),
    "Open store": "Abrir tienda",
    "Stores you already track": "Tiendas que ya sigues",
    "Open the store": "Abre la tienda",
    "Type its address above or pick one you already track. It opens in a new tab.": (
        "Escribe su dirección arriba o elige una que ya sigues. Se abre en otra pestaña."
    ),
    "Go to the product": "Ve al producto",
    "Search the store as usual until you are on the product's page.": (
        "Busca en la tienda como siempre hasta llegar a la página del producto."
    ),
    "Click your “Add to Price Monitor” bookmark": (
        "Da clic en tu marcador “Agregar a Price Monitor”"
    ),
    "The store tab closes and the link appears in the form. Don't have the bookmark yet? Add "
    "it first:": (
        "La pestaña de la tienda se cierra y el enlace aparece en el formulario. ¿Aún no tienes "
        "el marcador? Agrégalo primero:"
    ),
    "Go to the store tab": "Ir a la pestaña de la tienda",
    "Your browser doesn't let this page switch tabs: click the {host} tab at the top of the "
    "window.": (
        "Tu navegador no deja que esta página cambie de pestaña: haz clic en la pestaña de {host} "
        "en la parte de arriba de la ventana."
    ),
    "No bookmark? Paste the link instead": "¿Sin marcador? Pega el enlace",
    "Product link": "Enlace del producto",
    "Drop or paste the product link here": "Suelta o pega aquí el enlace del producto",
    "Paste": "Pegar",
    "Use this product": "Usar este producto",
    "Copy the product's address from the store tab, or drag its link onto this bar.": (
        "Copia la dirección del producto en la pestaña de la tienda, o arrastra su enlace a esta "
        "barra."
    ),
    "Link sent": "Enlace enviado",
    "The product's link is now in the form of your other Price Monitor tab. You can close this "
    "tab.": (
        "El enlace del producto ya está en el formulario de tu otra pestaña de Price Monitor. "
        "Puedes cerrar esta pestaña."
    ),
    "Add from any store in one click": "Agrega desde cualquier tienda con un clic",
    "Put this button in your bookmarks bar. On a product page, click the bookmark: this form "
    "opens with the product's link filled in. It works in every store.": (
        "Pon este botón en tu barra de marcadores. En la página de un producto, haz clic en el "
        "marcador: este formulario se abre con el enlace del producto ya escrito. Funciona en "
        "todas las tiendas."
    ),
    "Drag this button to your bookmarks bar; it works from a store's page.": (
        "Arrastra este botón a tu barra de marcadores; funciona desde la página de una tienda."
    ),
    "How to add it to your bookmarks": "Cómo agregarlo a tus marcadores",
    "Show the bookmarks bar with {keys}.": "Muestra la barra de marcadores con {keys}.",
    "Hold this button, drag it and drop it on the bar.": (
        "Mantén presionado este botón, arrástralo y suéltalo en la barra."
    ),
    "On a product's page, click the bookmark.": (
        "En la página de un producto, da clic en el marcador."
    ),
    "Drag it, don't click it.": "Arrástralo, no le des clic.",
    "Can't see the bookmarks bar? Press {keys}.": (
        "¿No ves la barra de marcadores? Presiona {keys}."
    ),
    "Add to Price Monitor": "Agregar a Price Monitor",
    # The Telegram bot: its command menu and /help.
    "Your products and their prices": "Tus productos y sus precios",
    "Track a product: /add URL [target]": "Seguir un producto: /add URL [objetivo]",
    "Recent prices of a product: /history ID": "Precios recientes de un producto: /history ID",
    "Set or clear a target: /target ID 1299 | off": (
        "Poner o quitar un objetivo: /target ID 1299 | quitar"
    ),
    "Check your prices now: /check [ID]": "Revisar tus precios ahora: /check [ID]",
    "Stop checking a product: /pause ID": "Dejar de revisar un producto: /pause ID",
    "Resume checking a product: /resume ID": "Volver a revisar un producto: /resume ID",
    "Stop tracking a product: /remove ID": "Dejar de seguir un producto: /remove ID",
    "Sign in to the dashboard": "Entrar al panel",
    "Sign out of the dashboard everywhere": "Cerrar sesión del panel en todos lados",
    "What I can do": "Lo que puedo hacer",
    "One-time link for someone to register": "Enlace de un solo uso para que alguien se registre",
    "Everyone with an account": "Todas las personas con cuenta",
    "Block a user: /block USER_ID": "Bloquear a alguien: /block USER_ID",
    "Unblock a user: /unblock USER_ID": "Desbloquear a alguien: /unblock USER_ID",
    "Let a sign-up request in: /approve USER_ID": "Aceptar una solicitud: /approve USER_ID",
    "Turn a sign-up request down: /reject USER_ID": "Rechazar una solicitud: /reject USER_ID",
    "For a CSS selector, use the dashboard (/login).": (
        "Para usar un selector CSS, entra al panel (/login)."
    ),
    # The bot: registration and connecting the chat.
    "Your account is waiting for an admin's approval. I'll tell you here when it's ready.": (
        "Tu cuenta está esperando la aprobación de un admin. Te aviso aquí cuando esté lista."
    ),
    "Send /help to see what I can do.": "Envía /help para ver lo que puedo hacer.",
    "Unknown command /{name}. Send /help.": "No conozco el comando /{name}. Envía /help.",
    "To get an account, start me in a private chat.": (
        "Para tener una cuenta, inícianos en un chat privado."
    ),
    "👋 Welcome, {name}! Your account is ready.": "👋 ¡Hola, {name}! Tu cuenta está lista.",
    "Send /start to create your account.": "Envía /start para crear tu cuenta.",
    "Send /start to ask for an account.": "Envía /start para pedir una cuenta.",
    "To connect your account, start me in a private chat.": (
        "Para conectar tu cuenta, inícianos en un chat privado."
    ),
    "✅ {who} now signs in to your account. Go back to the dashboard: it opens by itself.": (
        "✅ {who} ahora entra a tu cuenta. Vuelve al panel: se abre solo."
    ),
    (
        "⚠️ This connects this chat to the dashboard account {who}: its alerts come here, and "
        "this chat can change its products. Only do it if that account is yours: someone may "
        "have sent you this link. To confirm, send:\n<code>/start {code} yes</code>"
    ): (
        "⚠️ Esto conecta este chat a la cuenta del panel {who}: sus alertas llegarán aquí y "
        "desde este chat se podrán cambiar sus productos. Hazlo solo si esa cuenta es tuya: "
        "alguien pudo haberte enviado este enlace. Para confirmar, envía:\n"
        "<code>/start {code} sí</code>"
    ),
    (
        "⚠️ This connects this chat to the {provider} account “{who}”: its alerts come here, "
        "and this chat can change its products. Its email was not confirmed, so anyone could "
        "have that name. Only do it if that account is yours: someone may have sent you this "
        "link. To confirm, send:\n<code>/start {code} yes</code>"
    ): (
        "⚠️ Esto conecta este chat a la cuenta de {provider} “{who}”: sus alertas llegarán "
        "aquí y desde este chat se podrán cambiar sus productos. Su email no fue confirmado, "
        "así que cualquiera podría tener ese nombre. Hazlo solo si esa cuenta es tuya: alguien "
        "pudo haberte enviado este enlace. Para confirmar, envía:\n"
        "<code>/start {code} sí</code>"
    ),
    (
        "⚠️ This lets {who} sign in to your account, see your products and change them. Only "
        "do it if that is you: someone may have sent you this link. To confirm, send:\n"
        "<code>/start {code} yes</code>"
    ): (
        "⚠️ Esto permite que {who} entre a tu cuenta, vea tus productos y los cambie. Hazlo "
        "solo si eres tú: alguien pudo haberte enviado este enlace. Para confirmar, envía:\n"
        "<code>/start {code} sí</code>"
    ),
    (
        "⚠️ This lets the {provider} account “{who}” sign in to your account, see your products "
        "and change them. Its email was not confirmed, so anyone could have that name. Only do "
        "it if that is you: someone may have sent you this link. To confirm, send:\n"
        "<code>/start {code} yes</code>"
    ): (
        "⚠️ Esto permite que la cuenta de {provider} «{who}» entre a tu cuenta, vea tus "
        "productos y los cambie. Su correo no está confirmado, así que cualquiera podría tener "
        "ese nombre. Hazlo solo si eres tú: alguien pudo haberte enviado este enlace. Para "
        "confirmar, envía:\n<code>/start {code} sí</code>"
    ),
    "An admin account can only be joined to a Google sign-in.": (
        "Una cuenta de admin solo se puede unir a un inicio de sesión con Google."
    ),
    "For your safety, send me commands in a private chat.": (
        "Por tu seguridad, envíame los comandos en un chat privado."
    ),
    "✅ Telegram is connected to your account ({who}).": (
        "✅ Telegram quedó conectado a tu cuenta ({who})."
    ),
    "Go back to the dashboard: it opens by itself. Here, send /help.": (
        "Vuelve al panel: se abre solo. Aquí, envía /help."
    ),
    "🕓 An admin has to approve your account before you can use it. I'll tell you here when "
    "they do.": (
        "🕓 Un admin tiene que aprobar tu cuenta antes de que puedas usarla. Te aviso aquí "
        "cuando lo haga."
    ),
    "🆕 <b>Sign-up request</b>: #{id} {who}\n"
    "Let them in with /approve {id} or turn it down with /reject {id}.": (
        "🆕 <b>Solicitud de cuenta</b>: #{id} {who}\n"
        "Acéptala con /approve {id} o recházala con /reject {id}."
    ),
    "✅ Your account was approved! Send /help to see what I can do, or go back to the dashboard.": (
        "✅ ¡Tu cuenta fue aprobada! Envía /help para ver lo que puedo hacer, o vuelve al panel."
    ),
    "Sorry, your request for an account was turned down.": (
        "Lo sentimos, tu solicitud de cuenta fue rechazada."
    ),
    # The bot: products.
    "No products yet. Add one with /add URL [target].": (
        "Aún no tienes productos. Agrega uno con /add URL [objetivo]."
    ),
    "lowest {price}": "mínimo {price}",
    "⏸ paused": "⏸ en pausa",
    "❗ failing x{count}": "❗ falla x{count}",
    "browser": "navegador",
    "no price yet": "sin precio aún",
    "Send it as /add URL, or /add URL 1299 to set a target price": (
        "Envíalo como /add URL, o /add URL 1299 para poner un precio objetivo"
    ),
    "Reading the product page...": "Leyendo la página del producto...",
    "✅ Tracking <b>#{id}</b> {name}": "✅ Siguiendo <b>#{id}</b> {name}",
    ", with a browser": ", con un navegador",
    "Current price: <b>{price}</b> (found via {via})": (
        "Precio actual: <b>{price}</b> (encontrado con {via})"
    ),
    "I'll tell you when it reaches {price}.": "Te aviso cuando llegue a {price}.",
    "Usual price {usual}, now {change}%: {verdict}": (
        "Precio habitual {usual}, ahora {change}%: {verdict}"
    ),
    "No prices recorded yet.": "Aún no hay precios registrados.",
    "❗ Last error: {error}": "❗ Último error: {error}",
    "Times are UTC.": "Horas en UTC.",
    "Send it as /target ID 1299, or /target ID off to clear it": (
        "Envíalo como /target ID 1299, o /target ID quitar para quitarlo"
    ),
    "Target cleared for #{id} {name}.": "Objetivo quitado para #{id} {name}.",
    "Target for #{id} {name} set to {price}.": "Objetivo de #{id} {name}: {price}.",
    "A check is already running; I'll start yours when it ends.": (
        "Ya hay una revisión en curso; empiezo la tuya cuando termine."
    ),
    "You checked everything a moment ago; try again in {minutes} min, or check one product "
    "with /check ID.": (
        "Revisaste todo hace un momento; intenta de nuevo en {minutes} min, o revisa un "
        "producto con /check ID."
    ),
    "Checking your active products...": "Revisando tus productos activos...",
    "No active products to check.": "No hay productos activos para revisar.",
    "Checked {count}: {alerts} with alerts, {failed} failed.": (
        "Revisados {count}: {alerts} con alertas, {failed} con fallas."
    ),
    "⏸ Paused {name}. Its history is kept; /resume to continue.": (
        "⏸ {name} en pausa. Su historial se conserva; /resume para continuar."
    ),
    "▶️ Resumed {name}.": "▶️ {name} reanudado.",
    "This stops tracking <b>{name}</b> and deletes your target and alerts for it. To confirm, "
    "send /remove {id} yes": (
        "Esto deja de seguir <b>{name}</b> y borra tu objetivo y sus alertas. Para confirmar, "
        "envía /remove {id} si"
    ),
    "🗑 Stopped tracking #{id} {name}.": "🗑 Dejaste de seguir #{id} {name}.",
    '🔐 <a href="{link}">Open the dashboard</a>\n'
    "The link works once, for {minutes} minutes. Don't share it: it signs in as you.": (
        '🔐 <a href="{link}">Abrir el panel</a>\n'
        "El enlace sirve una vez, durante {minutes} minutos. No lo compartas: entra como tú."
    ),
    "Signed out of the dashboard ({count} session ended).": (
        "Sesión cerrada en el panel ({count} sesión terminada)."
    ),
    "Signed out of the dashboard ({count} sessions ended).": (
        "Sesión cerrada en el panel ({count} sesiones terminadas)."
    ),
    "Send it as /{command} ID, with the ID from /list": (
        "Envíalo como /{command} ID, con el ID de /list"
    ),
    "🔔 {name}: {price} ({reasons}; alert sent)": "🔔 {name}: {price} ({reasons}; alerta enviada)",
    "{name}: {price}, nothing worth an alert": "{name}: {price}, nada que amerite alerta",
    "target reached": "objetivo alcanzado",
    "price drop": "bajada de precio",
    "lowest ever": "precio más bajo",
    "fake discount": "descuento falso",
    "✅ real discount": "✅ descuento real",
    "⚠️ fake discount": "⚠️ descuento falso",
    "usual price": "precio habitual",
    "⏳ still learning its prices": "⏳ aún conociendo sus precios",
    "❗ suspicious price": "❗ precio sospechoso",
    # The bot: admins.
    "Send this to the person you're inviting. It works once, for {days} days:\n{link}": (
        "Envía esto a la persona que invitas. Sirve una vez, durante {days} días:\n{link}"
    ),
    "admin": "admin",
    "no Telegram yet": "sin Telegram aún",
    "🕓 waiting for approval": "🕓 esperando aprobación",
    "⛔ blocked": "⛔ bloqueado",
    "Let someone in with /approve ID, or turn them down with /reject ID.": (
        "Acepta a alguien con /approve ID, o recházalo con /reject ID."
    ),
    "You can't block yourself": "No puedes bloquearte a ti mismo",
    "Send it as /{command} USER_ID, with the ID from /users": (
        "Envíalo como /{command} USER_ID, con el ID de /users"
    ),
    "⛔ Blocked #{id} {name}: no alerts, commands or dashboard.": (
        "⛔ #{id} {name} bloqueado: sin alertas, comandos ni panel."
    ),
    "Unblocked #{id} {name}.": "#{id} {name} desbloqueado.",
    "✅ Approved #{id} {name}.": "✅ #{id} {name} aprobado.",
    "They haven't connected Telegram yet; the dashboard will ask them to.": (
        "Aún no conecta Telegram; el panel se lo pedirá."
    ),
    "Turned down #{id} {name}. /unblock {id} lets them in after all.": (
        "#{id} {name} rechazado. /unblock {id} lo deja entrar después de todo."
    ),
    # The bot: housekeeping.
    "Skipped <code>{command}</code>: it was sent {ago} ago, while the monitor was offline. "
    "Send it again if you still want it.": (
        "Omití <code>{command}</code>: se envió hace {ago}, mientras el monitor estaba "
        "apagado. Envíalo otra vez si aún lo quieres."
    ),
    "I'm still busy with your previous commands; send it again in a moment.": (
        "Sigo ocupado con tus comandos anteriores; envíalo otra vez en un momento."
    ),
    "Something went wrong running that command; the details are in the log.": (
        "Algo salió mal con ese comando; los detalles están en el registro."
    ),
    # Price alerts.
    "Now: <b>{price}</b>": "Ahora: <b>{price}</b>",
    "(was {price}, {change}%)": "(antes {price}, {change}%)",
    "🎯 Reached your target of {price}": "🎯 Llegó a tu objetivo de {price}",
    "📉 Price dropped since the last check": "📉 Bajó de precio desde la última revisión",
    "🏆 Lowest price seen so far": "🏆 El precio más bajo visto hasta ahora",
    "📊 {percent}% below its usual price of {price}": (
        "📊 {percent}% abajo de su precio habitual de {price}"
    ),
    "⚠️ Not a real discount: the price is back to its usual level": (
        "⚠️ No es un descuento real: el precio volvió a su nivel habitual"
    ),
    "⚠️ Not a real discount: it was raised to {peak} on {day} and is now back near its usual "
    "{usual}": (
        "⚠️ No es un descuento real: lo subieron a {peak} el {day} y ahora volvió cerca de su "
        "precio habitual de {usual}"
    ),
    "Open product": "Ver producto",
    # Notices about a product: changes from the dashboard and the checker's findings.
    "Now tracking {name}": "Ahora sigues {name}",
    "Current price: <b>{price}</b>": "Precio actual: <b>{price}</b>",
    "Current price: {price}": "Precio actual: {price}",
    "The price is read on the next check.": "El precio se lee en la próxima revisión.",
    "🎯 Target: {price}": "🎯 Objetivo: {price}",
    "It is already at or below your target.": "Ya está en tu objetivo o más abajo.",
    "New target for {name}": "Nuevo objetivo para {name}",
    "Target: <b>{price}</b>": "Objetivo: <b>{price}</b>",
    "Target cleared for {name}": "Objetivo quitado para {name}",
    "You still get alerts for price drops and record lows.": (
        "Te siguen llegando alertas de bajadas y de precios mínimos."
    ),
    "Paused {name}": "{name} en pausa",
    "No checks and no alerts until you resume it.": (
        "Sin revisiones ni alertas hasta que lo reanudes."
    ),
    "Resumed {name}": "{name} reanudado",
    "Its price is checked again on the schedule.": "Su precio se vuelve a revisar con el horario.",
    "Changed how we read {name}": "Cambió cómo se lee {name}",
    "It is read with a headless browser now.": "Ahora se lee con un navegador sin ventana.",
    "It is read from the downloaded HTML now.": "Ahora se lee del HTML descargado.",
    "Can't read the price of {name}": "No se puede leer el precio de {name}",
    "The last {count} checks failed: {error}": "Las últimas {count} revisiones fallaron: {error}",
    "No alerts until it works again. The store page may have changed: open it, and if the "
    "product is still there, check its address or selector in the dashboard.": (
        "No habrá alertas hasta que vuelva a funcionar. Puede que la página de la tienda haya "
        "cambiado: ábrela y, si el producto sigue ahí, revisa su dirección o su selector en el "
        "panel."
    ),
    "The price can be read again for {name}": "Ya se puede leer otra vez el precio de {name}",
    "Stopped tracking {name}": "Dejaste de seguir {name}",
    "You won't get alerts for it anymore.": "Ya no te llegarán alertas de este producto.",
    "New price for {name}": "Nuevo precio para {name}",
    "It has been <b>{price}</b> for a day, far from its usual {usual}: too steady to be a "
    "misread, so alerts compare with this price from now on. If it looks wrong, open the "
    "page and check it.": (
        "Lleva un día en <b>{price}</b>, lejos de su precio habitual de {usual}: es demasiado "
        "estable para ser un error de lectura, así que desde ahora las alertas se comparan con "
        "este precio. Si te parece incorrecto, abre la página y revísala."
    ),
    "Its price could not be read for {days} days, so it is no longer checked. Once the page "
    "works again, resume it in the dashboard or with /resume.": (
        "Su precio no se pudo leer durante {days} días, así que ya no se revisa. Cuando la "
        "página vuelva a funcionar, reanúdalo en el panel o con /resume."
    ),
    "<b>The price monitor stopped</b>": "<b>El monitor de precios se detuvo</b>",
    "Its last round of checks was at {when} UTC. No prices are checked and no alerts are "
    "sent until it runs again: restart it (price-monitor run, or the monitor container).": (
        "Su última ronda de revisiones fue el {when} UTC. No se revisan precios ni se envían "
        "alertas hasta que vuelva a correr: reinícialo (price-monitor run, o el contenedor "
        "monitor)."
    ),
    "<b>The price monitor is running again</b>": (
        "<b>El monitor de precios volvió a funcionar</b>"
    ),
    "Its last round of checks was at {when} UTC.": (
        "Su última ronda de revisiones fue el {when} UTC."
    ),
    "The price monitor stopped: its last round of checks was at {when} UTC. No prices are "
    "checked and no alerts are sent until you restart it.": (
        "El monitor de precios se detuvo: su última ronda de revisiones fue el {when} UTC. No "
        "se revisan precios ni se envían alertas hasta que lo reinicies."
    ),
    "The database backups are failing: the last one is from {when}. The monitor's log says why.": (
        "Los respaldos de la base de datos están fallando: el último es del {when}. El "
        "registro del monitor dice por qué."
    ),
    "The database backups are failing: none has been made yet. The monitor's log says why.": (
        "Los respaldos de la base de datos están fallando: todavía no se ha hecho "
        "ninguno. El registro del monitor dice por qué."
    ),
    "Only the main admin can change roles": (
        "Solo la cuenta administradora principal puede cambiar roles"
    ),
    "You can't change your own role": "No puedes cambiar tu propio rol",
    "Approve or unblock {name} before making them an admin": (
        "Aprueba o desbloquea a {name} antes de darle el rol de administrador"
    ),
    "{name} is the owner set in PM_TELEGRAM_CHAT_ID and stays an admin": (
        "{name} es la cuenta dueña (PM_TELEGRAM_CHAT_ID) y conserva el rol de administrador"
    ),
    "{name} is now an admin.": "{name} ahora tiene el rol de administrador.",
    "{name} is now a regular user.": "{name} ahora tiene el rol de usuario normal.",
    "Main admin": "Administrador principal",
    "Make regular user": "Quitar rol de administrador",
    "Make admin": "Dar rol de administrador",
    "Make {name} a regular user? They keep their products.": (
        "¿Quitar el rol de administrador a {name}? Conserva sus productos."
    ),
    "Make {name} an admin? Admins approve, block and invite people and see every product.": (
        "¿Dar el rol de administrador a {name}? Podrá aprobar, bloquear e invitar personas y "
        "ver todos los productos."
    ),
    "Change the role of {name}": "Cambiar el rol de {name}",
    "As the main admin, you also give and take the admin role.": (
        "Como administrador principal, también das y quitas el rol de administrador."
    ),
    # Account menu and profile
    "Account menu": "Menú de la cuenta",
    "Dark mode": "Modo oscuro",
    "Edit profile": "Editar perfil",
    "Email": "Correo",
    "Profile": "Perfil",
    "Profile saved.": "Perfil guardado.",
    "Regular user": "Usuario normal",
    "Telegram link": "Enlace de Telegram",
    "Save": "Guardar",
    "Role": "Rol",
    "Shown in the dashboard and to the admins.": "Se muestra en el panel y a los administradores.",
    "Your name, how you sign in and your role.": "Tu nombre, cómo inicias sesión y tu rol.",
    "Write a name": "Escribe un nombre",
    "Use at most {count} characters": "Usa como máximo {count} caracteres",
    "Hide sidebar": "Ocultar barra lateral",
    "Show sidebar": "Mostrar barra lateral",
    "Settings": "Ajustes",
    "Theme and language": "Tema e idioma",
    # Admin: making and editing users, and the downloadable reports.
    (
        "A one-time link to sign in as {name}, for someone who can't sign in otherwise. Send it "
        "only to them."
    ): (
        "Un enlace de un solo uso para entrar como {name}, para quien no puede entrar de otra "
        "forma. Envíaselo solo a esa persona."
    ),
    "Account": "Cuenta",
    "Active": "Activo",
    "At or below the target": "En o bajo el precio objetivo",
    "By user": "Por usuario",
    "Cancel": "Cancelar",
    "Changes saved.": "Cambios guardados.",
    "Checked at (UTC)": "Revisado (UTC)",
    "Comes from their {provider} sign-in.": "Viene de su inicio de sesión con {provider}.",
    "Create a sign-in link for {name}": "Crear un enlace de acceso para {name}",
    "Create sign-in link": "Crear enlace de acceso",
    "Create user": "Crear usuario",
    "Every product each user tracks": "Cada producto que sigue cada usuario",
    (
        "Everyone with an account: create and edit accounts, approve sign-ups, block or unblock "
        "people and download their reports."
    ): (
        "Todas las personas con cuenta: crea y edita cuentas, aprueba registros, bloquea o "
        "desbloquea y descarga sus reportes."
    ),
    "Fake discounts now": "Descuentos falsos ahora",
    "For your reference only: it doesn't sign them in or send them anything.": (
        "Solo como referencia: no sirve para entrar ni se le envía nada."
    ),
    "Generated {when} UTC": "Generado el {when} UTC",
    "Highest": "Más alto",
    (
        "It is shown only now, works once and expires in {days} days. Once in, they can connect "
        "Telegram to get their alerts."
    ): (
        "Se muestra solo ahora, funciona una vez y vence en {days} días. Ya dentro, puede conectar "
        "Telegram para recibir sus alertas."
    ),
    "Last problem: {error}": "Último problema: {error}",
    "Lowest": "Más bajo",
    (
        "Make an account for someone. They start as a regular user, already approved, and sign in "
        "with a one-time link you send them."
    ): (
        "Crea una cuenta para alguien. Empieza como usuario normal, ya aprobado, y entra con un "
        "enlace de un solo uso que tú le envías."
    ),
    "Member since": "Miembro desde",
    "New user": "Nuevo usuario",
    "No": "No",
    "Nothing to show yet.": "Aún no hay nada que mostrar.",
    "Only the main admin can edit other admins.": (
        "Solo el administrador principal puede editar a otros administradores."
    ),
    "Page {page} of {pages}": "Página {page} de {pages}",
    "Price ({currency})": "Precio ({currency})",
    "Price changes ({shown} latest of {total})": (
        "Cambios de precio ({shown} más recientes de {total})"
    ),
    "Price changes since {when} UTC ({shown} latest of {total})": (
        "Cambios de precio desde el {when} UTC ({shown} más recientes de {total})"
    ),
    "Price checks recorded": "Revisiones de precio registradas",
    "Price history shown": "Historial de precios incluido",
    "The newest {count} checks, since {when} UTC": (
        "Las {count} revisiones más recientes, desde el {when} UTC"
    ),
    "Problem": "Problema",
    "Product ID": "ID del producto",
    "Products tracked": "Productos seguidos",
    "Real discounts now": "Descuentos reales ahora",
    "Send them the sign-in link below.": "Envíale el enlace de acceso de abajo.",
    "Sent at (UTC)": "Enviada (UTC)",
    "Sign-in link": "Enlace de acceso",
    "Sign-in link for {name}": "Enlace de acceso para {name}",
    "Subscriptions report": "Reporte de suscripciones",
    "The dashboard is read-only.": "El panel es de solo lectura.",
    "Tracked since": "Seguido desde",
    "Unblock {name} before sending them a sign-in link.": (
        "Desbloquea a {name} antes de enviarle un enlace de acceso."
    ),
    "User created.": "Usuario creado.",
    "User report": "Reporte de usuario",
    "Where each price stands. The reports add the full price history and the alerts.": (
        "Dónde está cada precio. Los reportes agregan el historial completo de precios y las "
        "alertas."
    ),
    (
        "Who tracks which product, with their target. Download the full report, with every price "
        "change, as PDF or Excel."
    ): (
        "Quién sigue qué producto y con qué objetivo. Descarga el reporte completo, con cada "
        "cambio de precio, en PDF o Excel."
    ),
    "With a target price": "Con precio objetivo",
    "Yes": "Sí",
    "{name} doesn't track any product yet.": "{name} aún no sigue ningún producto.",
    # Errors from the account services.
    "Only the main admin can edit other admins": (
        "Solo el administrador principal puede editar a otros administradores"
    ),
    "{email} is not a valid email address": "{email} no es un correo electrónico válido",
}
