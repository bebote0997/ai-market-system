# Agent Changelog

## 2027-01-01 — logs SWING_EVAL y detalle de HISTORY_BACKFILL

- La cuenta 2 emite `SWING_EVAL` (INFO, `ai_floor.cuenta2`) en la primera evaluación, cuando cambia el estado o la señal, y ante falta de datos o fallo silencioso. No se repite en ciclos idénticos de 30 s. Cubre flag off, wait, rollover, `no_setup` (incluye `reason=short_bars` si hay menos de 100 barras), entrada, salida, serie vacía, parseo y símbolo no permitido. `daily_bars` sigue devolviendo lo mismo; la fuente `cache|fetch|none` queda en el broker.
- `refresh_cycle_deals` anota `cycle_deals_unread` con `error_type`, `error` sanitizado (sin URL, host, token ni id de cuenta) y `account=cuenta1|cuenta2`. El resto de líneas `HISTORY_BACKFILL` también llevan la cuenta. Un filtro añade `account=` a combo, protección y frenos cuando falta.
- Sin merge, sin deploy, sin cambio de `render.yaml`, flags, env, estrategia, riesgo, sizing, órdenes ni `runtime/paper_contracts.py`.

## 2026-12-29 — el replace de SL/TP no deja la posición sin stop

- Si el SL del libro ya es el previsto y solo cambia el TP a 2R, el Fix no reemplaza la protección. El TP enviado en la orden de mercado sigue siendo 2R del SL. El SL, el riesgo y el tamaño no cambian.
- `replace_protection` no cancela el `sltp` anterior salvo que una lectura fresca muestre un `sltp` nuevo con otro order id. El `operation_id` del ACK no cuenta como ese id. Si el nuevo no aparece, el anterior se queda.
- Tras un replace, el reintento del mismo paso solo ocurre si la lectura trae `orders` y no hay ningún `sltp` ligado a la posición. Si falta `orders`, no se reintenta.
- Los ids del `sltp` anterior se guardan en el flag store. En un manage posterior, cuando aparece un order id nuevo, se cancelan los anteriores y queda exactamente un `sltp`.
- Los logs de protección llevan ticket, cuenta (`cuenta1`/`cuenta2`) y precio del stop, y separan `ack=` de `verified=yes|no`. Los nombres de evento se mantienen.
- Sin merge, sin deploy, sin cambio de `render.yaml` ni de `runtime/paper_contracts.py`. Sin cambio de flags, env, estrategia, riesgo ni tamaños.

## 2026-12-22 — límites REST en paralelo y falso «Sin conexión» de la cuenta 2

- El swing CADJPY reconstruía 160 sesiones D1 desde M5 en cada sondeo (~53 GET de velas). Esas barras cerradas no cambian hasta las 17:00 NY; ahora se reutilizan hasta ese corte. Un fallo no se guarda.
- Tras un HTTP 429 el cliente bloqueaba 1 s y el siguiente GET (cuenta o velas) salía `rate_limited:local_block:…` sin enviarse: `MANAGE_DEGRADED` y `D1_GAP CADJPY`. Un GET espera ese bloqueo corto y manda una lectura nueva. La petición que recibió 429 no se reintenta. Una orden sigue `REJECTED` / `rate_limited` sin esperar.
- La cuenta 2 no tenía el refresco de enlace del tick de 30 s de la cuenta 1. Cada sondeo reescribe `exness_link_at` con las cotizaciones ya en memoria, sin GET. Esa reescritura usa la hora del reloj al terminar el ciclo, no la hora capturada al empezarlo: un ciclo de más de 2 s dejaba los ticks en vivo «en el futuro» y marcaba `exness_link=0`.
- El panel acepta un enlace de hasta 180 s. `exness_link == "0"` sigue siendo «Sin conexión» al momento. El latido sigue en 90 s.
- Sin merge, sin deploy, sin cambio de `render.yaml` ni de `runtime/paper_contracts.py`. Sin cambio de estrategia ni de ejecución de órdenes.

## 2026-12-21 — CADJPY D1 del swing de la cuenta 2

- `daily_bars("CADJPY")` parsea las velas M5 de Exness y arma las sesiones 17:00 NY. `M5Bar` acepta CADJPY; `PIP` sigue en USDJPY, EURUSD y GBPUSD, así el session combo no cambia.
- Un símbolo fuera de esa lista sigue levantando `ValueError('symbol')`. La cuenta 1, sin el swing, no pide CADJPY.
- Sin merge, sin deploy, sin cambio de `render.yaml` ni de `runtime/paper_contracts.py`.

## 2026-12-21 — reinicio de lanzamiento de la cuenta 2

- `AI_FLOOR_LAUNCH_RESET_TOKEN_2` vacío no hace nada. El hijo de la cuenta 2 no recibe el token de la cuenta 1. Con un token nuevo, el arranque de la cuenta 2 lee el equity vivo y, solo si es positivo, copia únicamente su propio fichero de estado.
- El mismo token no se repite. Un halt dejado por equity 0 o por una base no positiva se levanta. Un halt de pérdida diaria o de drawdown con base positiva se queda. Equity ≤ 0 no guarda el token.
- Sin merge, sin deploy, sin cambio de `render.yaml` ni de `runtime/paper_contracts.py`.

## 2026-12-19 — el refresco vivo no pisa un P/L de ciclo incompleto

- Si `AI_FLOOR_CYCLE_PNL_FROM_DEALS` está en `1` y la lectura de deals está incompleta, `apply_panel_state` y `panel_payload` dejan el P/L total en «sin datos». No lo sustituyen por equity − inicio.
- Cuando el respaldo equity − inicio sí aplica, resta las transferencias del ciclo.
- En Posiciones, el P/L flotante pone USC en la cifra y USD debajo, una sola vez.
- En móvil, Estadísticas clave deja `n` y «muestra pequeña» en una línea compacta.
- Sin merge, sin deploy, sin cambio de `render.yaml` ni de `runtime/paper_contracts.py`.

## 2026-12-19 — pulido visual del panel Streamlit

- Contraste explícito en claro y oscuro para tarjetas, botones, cifras KPI, pestañas y fechas. Los títulos del panel usan Inter, no la serif de `theme.css`.
- Balance, Equity y P/L muestran USC y el USD una sola vez. El refresco vivo no vuelve a pegar el USD en la cifra grande.
- Si falta `cycle_pl` pero hay equity y `brake_start`, o deals cerrados, el P/L total deja de decir «sin datos». La base del día sola no inventa ese P/L.
- Desde / Hasta arrancan en el inicio del ciclo (o del mes) y hoy en hora de Nueva York.
- El selector Cuenta 1 / Cuenta 2 queda en la cabecera. Cuenta 2 muestra CADJPY D1 Swing y los topes de cartera cuando esas claves valen `1`. No se duplican las tarjetas KPI.
- En móvil, el contenido deja hueco para la barra inferior y el área segura.

## 2026-12-19 — LIVE_HISTORY y el rango de deals de Exness

- `LIVE_HISTORY` pedía `from` = 14 días antes del 18 nov (4 nov) y `to` = ahora + 1 h. El sábado 19 dic ese intervalo pasa de 45 días y Exness responde `400:3004:REQUEST_INVALID_TIME_RANGE`.
- El GET compartido de deals lee `history_range_days` y `history_age_days` de `getDealsHistory`, recorta `to` a ahora, adelanta un `from` fuera de edad y parte un rango largo. Si el GET de limits falla, parte a 30 días. El mismo recorte vale para el P/L del ciclo y el backfill.
- Sin merge, sin deploy, sin cambio de `render.yaml` ni de `runtime/paper_contracts.py`.

## 2026-12-19 — reauditoría HQ del borrador #142

- Un `open_market` `REJECTED` no guarda el estado ni la semana NY del swing. Una entrada válida posterior en esa semana sigue permitida.
- `swing_ticket` se actualiza al ticket real de la posición CADJPY en el libro, también con comentario vacío. El `operation_id` no se guarda como ticket.
- Un `Date` del servidor a más de 30 segundos del reloj local se ignora y no desplaza `EXN-TIMESTAMP`.
- Sin merge, sin deploy, sin cambio de `render.yaml` ni de `runtime/paper_contracts.py`.

## 2026-12-19 — auditoría HQ del borrador #142

- `PROTECTION_REPLACE` en `UNKNOWN` sin stop ya no vuelve antes de guardar `protection_after`. El seguimiento reintenta y, si el stop sigue ausente, cierra por `protection_missing`.
- La firma Exness alinea `EXN-TIMESTAMP` con el `Date` de la respuesta, no repite ni atrasa el timestamp, y el transporte manda `EXN-API-KEY` y el resto sin retitular. El socket de ticks firma justo antes de conectar. La query firmada es la misma que viaja en la URL.
- Swing CADJPY: RSI(2) de Wilder, EMA(100), salida por EMA(5) o 10 velas D1, stop 3×ATR(20), riesgo 0,25%, una entrada por semana NY, nada entre 16:55 y 18:00 NY. Los topes 2% y 1,5% pasan contrato y profit rate. Un CADJPY con comentario vacío no se aplana ni entra como huérfano.
- `EXNESS_ACK_ADOPTED` solo cuando la pata venía de `ack_unconfirmed`. El cierre de respaldo del Fix exige el volumen guardado.
- Sin merge, sin deploy, sin cambio de `render.yaml` ni de `runtime/paper_contracts.py`. Los módulos PAPER/OANDA siguen en el repo.

## 2026-12-19 — paquete del fin de semana sobre el borrador #142

- Un `ack_unconfirmed` con ticket vivo y comentario vacío se liga con `ACK_ADOPTED` y alerta `EXNESS_ACK_ADOPTED`. El Fix tiene respaldo de libro, como Londres. `PROTECTION_REPLACE` en `UNKNOWN` relee el stop en el libro.
- El Historial pinta lotes y entrada del deal de apertura cuando ese deal está en la caché.
- Cuenta 2: swing CADJPY y topes de cartera detrás de `AI_FLOOR_ACCOUNT_2_SWING` y `AI_FLOOR_ACCOUNT_2_PORTFOLIO`, las dos exactas `1` y apagadas. La cuenta 1 no cambia.
- Con `AI_FLOOR_BROKER=exness` el preflight ya no exige Twelve Data, OpenAI, macro ni los símbolos PAPER. El ciclo Exness vuelve antes de `load_snapshot`. El panel no llama a OpenAI para traducir.
- `AI_FLOOR_LIVE_CHART` exacto `1` abre `/chart/<PAR>.sse` desde el libro de ticks. Apagado, esa ruta es 404. Un fallo del gráfico no entra en órdenes ni frenos.
- Un timeout de `manage` queda `MANAGE_DEGRADED` y no borra el estado. La firma se hace justo antes del envío.
- Sin merge, sin deploy, sin cambio de `render.yaml` ni de `runtime/paper_contracts.py`.

## 2026-12-12 — v3 del borrador: el día nuevo no hereda el bucket de ayer

- Con las dos claves en `1`, `DAY_TRANSFERS` del día es el total reconstruido de hoy. El valor guardado de ayer no se reutiliza aunque `note_balance` haya corrido antes del primer `evaluate`.
- Cada deal de caja que `evaluate` ve por primera vez suma su importe al bucket del ciclo, igual que `record_transfer`, sin volver a tocar el bucket del día. Si ese id ya estaba en `DEAL_IDS`, no se suma otra vez. El marca del balance avanza cuando no es posterior.
- Un retiro de 200 con los frenos en % no aplana por drawdown. Una pérdida real de 150, con tope 100, sí aplana por pérdida diaria aunque ayer el bucket fuera −300.
- Sin merge, sin deploy, sin cambio de `render.yaml` ni de `runtime/paper_contracts.py`.


## 2026-12-12 — v2 del borrador: el mismo depósito no cuenta dos veces

- Con `AI_FLOOR_TRANSFER_DETECT` y `AI_FLOOR_EXNESS_DAILY_BASE` las dos en `1`, la base del día guarda los ids de los deals de caja y deja el marca del balance en esa lectura. `note_balance` no vuelve a sumar ese mismo deal, ni si corre antes ni si corre después. Un +100 no dispara la pérdida diaria. Un −200 con una pérdida real de 250 sí aplana cuando el tope diario es 100.
- `AI_FLOOR_TRANSFER_DETECT`, `AI_FLOOR_ACCOUNT_2_ENABLED` y `AI_FLOOR_SESSION_COMBO_2` comparan con `== "1"`. Un `1 ` con espacio queda apagado. La cuenta 2 sigue aceptando `exits` exacto.
- Sin merge, sin deploy, sin cambio de `render.yaml` ni de `runtime/paper_contracts.py`.


## 2026-12-12 — borrador único para el 16/17, con las claves apagadas

- Integra #137 `3f2a647`, #139 `0c31618`, #141 `3203e4e`, #135 `015971c`, #136 `6a995b6`, #138 `ec882a7` y #140 `3aea1b6`.
- Cada clave nueva sigue apagada si no es exactamente `1`. Apagada, el camino es el de antes: sin GET ni escritura extra.
- `runtime/paper_contracts.py` no cambia respecto de `main`.
- Si la instantánea borra el SL o el TP (`null`), `aifApplyLevels` pinta «—» en la tabla y en la tarjeta, sin recargar. Una foto que no trae esa clave no pisa el valor.
- Sin merge, sin deploy, sin cambio de `render.yaml`.


## 2026-12-12 — A-7 v2: paper_contracts intacto, pausa compartida, preflight Exness

- `runtime/paper_contracts.py` vuelve a ser byte-idéntico a `main`. `runtime/instruments.py` es una copia aparte de `paper_instruments` para el runner Exness. `test_phase8_p4b.py` deja de ver un diff de ese archivo desde `979e1e6`.
- `runtime/symbol_pause.py` queda como helper vivo (scheduler, ciclo, panel). No se puede borrar.
- Con `AI_FLOOR_BROKER=exness` el preflight de `runtime/cloud.py` no exige una fila en `paper_accounts`. Sin esa clave el resume sigue bloqueado.
- Un ciclo `COMPLETED` / `EXNESS` entra en el resumen diario y el panel lo muestra como «Exness», sin marcarlo fallido.
- Sin merge, sin deploy, sin cambio de `render.yaml`, env, estrategia ni frenos.

## 2026-12-12 — inventario A-7 y el ciclo Exness ya no carga el motor PAPER

- Con `AI_FLOOR_BROKER=exness`, importar `runtime.cloud` y `runtime.service`, construir `OperationalRuntime` y dar un tick no carga `execution.paper_broker`, `runtime.paper_contracts`, `execution.pending_order_gate` ni `execution.position_catch_up`. El tick sigue en sesión, reclama el slot y llama a `on_cycle` → `manage`. La instantánea del escritorio se guarda sin pasar por el broker simulado.
- El arranque Exness no crea cuenta PAPER ni importa `opposite_policy` (esa cadena carga `PaperBroker`). Si el broker no es Exness, el arranque y el ciclo PAPER quedan igual.
- `paper_instruments()` pasa a `runtime/instruments.py`. `runtime/paper_contracts.py` lo reexporta. `runtime/cloud_runner.py` importa el módulo nuevo.
- Se borra `execution/paper_broker_adapter.py` y `test_broker_paper_adapter.py`. Nadie del runtime lo importaba. `test_broker_wiring.py` sigue prohibiendo el nombre.
- `render.yaml` no cambia: el servicio sigue llamándose `ai-market-system-paper` y el disco `paper-state`. Sin merge, sin deploy, sin cambio de env, estrategia, frenos ni órdenes Exness.
- Inventario: `docs/a7_paper_removal_inventory.md`. Prueba: `test_a7_paper_removed.py`.

## 2026-12-12 — base diaria, P/L del ciclo y libro de madrugada (v2)

- `AI_FLOOR_EXNESS_DAILY_BASE=1` (apagado por defecto). Si el estado del día está vacío, la base sale del balance real en el corte de las 17:00 ET: balance actual menos el P/L neto de los deals cerrados (profit, commission y swap) menos las transferencias confirmadas desde ese corte. Un reinicio a mitad del día no copia el equity de ese momento. Si la lectura falla, queda truncada a 8 páginas o está en espera de 60 s, no se escribe la base. La caída máxima se evalúa igual contra el equity y aplana si se cruza. Con la flag apagada el freno sigue usando el equity de la primera evaluación y no pide deals.
- `AI_FLOOR_CYCLE_PNL_FROM_DEALS=1` (apagado por defecto). El P/L del ciclo del panel es la suma de los cierres de Exness más el flotante abierto. Un depósito o un retiro no entra. Un cierre sin profit, o una lectura marcada incompleta, deja «sin datos» en lugar de `equity - brake_start`. El caché se refresca en el ciclo, aparte del backfill que se apaga al primer `pending == 0`, como mucho un GET cada 60 s, y deja la hora de esa lectura. Un cierre posterior entra sin reiniciar el proceso. Commission y swap se guardan en la copia cuando el deal los trae. Con la flag apagada no hay ese GET y el número sigue siendo `equity - brake_start`.
- `AI_FLOOR_OVERNIGHT_BOOK_POLL=1` (apagado por defecto). Entre las 17:00 y las 03:00 ET el scheduler pide el libro que el ciclo ya sabe leer, y el panel usa esa copia si es más nueva que la foto de las 16:45. Una posición abierta a las 02:30 ET se lista con el equity de esa lectura. Con la flag apagada no hay esa llamada ni esa escritura.
- El match por ticket no entra en este PR: ya está en #134.
- Sin cambio de estrategia, de env de producción, de frenos por defecto, de órdenes ni de secretos. Sin merge y sin deploy.

## 2026-12-12 — la lectura viva no pisa un historial bueno y nace apagada

- Una página mal formada, un `items` que no es lista, o el tope de 8 páginas con `has_more` todavía en verdadero no se publica. El snapshot anterior de `exness_live_deals` se queda. Se anota `malformed` o `truncated`, sin cuenta ni host.
- `AI_FLOOR_LIVE_HISTORY` exacto `1` enciende la lectura. Sin esa clave no hay GET, no hay escritura y el Historial no añade Diario ni P/L mensual. Con la clave, tres lecturas iguales escriben una sola vez: el sello `at` no cuenta como cambio.
- Un ticket que sigue en el libro no se pinta como operación cerrada aunque haya un deal de cierre parcial.
- La cuenta del saldo usa solo deals posteriores a `exness_launch_start`, suma comisión y swap sin `position_id`, y tolera 0.05 USC. Sin esa hora el texto es «sin verificar», no «no cuadra».


## 2026-12-12 — el cierre manual huérfano entra sin el cache del backfill

- El historial salía de las flags `combo_*` y del cache `exness_closed_deals`, y ese cache solo lo escribe el backfill. Si el GET del cache falla, o si `pending` llega a 0, el ciclo deja de pedirlo. Un cierre hecho a mano en Exness, sin flag, no entraba en el historial, el diario ni el P/L del mes, y el saldo de Exness se separaba del panel.
- Hay una lectura propia, `GET /v1/history/accounts/{id}/deals`, en el ciclo y al arrancar. No lee ese cache y no espera al backfill. Como mucho un pedido por minuto. Si Exness no responde, se anota el tipo de error, sin cuenta ni host, y el ciclo sigue. El panel usa lo último que esa lectura publicó.
- Los deals de caja (sin `position_id`) no se agrupan como operación. Una transferencia con importe legible suma en la cuenta: P/L cerrado + flotante + transferencias confirmadas = cambio de equity desde `exness_brake_start`. Un cierre de operación cuyo ticket no está en `combo_*` entra con origen «manual/huérfana». Si el ticket ya está, no se duplica. No hay un caso fijo para un ticket.
- Sin cambio de env, estrategia, frenos, órdenes ni `render.yaml`.

## 2026-12-12 — el cierre manual de la Cuenta 1 sale en cada tick y en el sondeo

- El buzón de la Cuenta 1 se vacía en cada tick del scheduler y en cada sondeo de 5 s, también un jueves a las 12:00 ET, fuera de las ventanas de entrada. Sigue apagado si `AI_FLOOR_CUENTA1_MANUAL_CLOSE` no es exactamente `1`.
- Con esa clave en `1`, la vista de la Cuenta 1 pinta «Cerrar ahora». Apagada, el HTML queda igual que antes. El clic hace POST a `/cuentas/cuenta1/cierres`.
- La prueba de Chrome añade `--disable-dev-shm-usage` y reintenta una vez si el volcado no trae el precio (el DOM vacío de CI).
- Sin merge y sin deploy.


## 2026-12-12 — la Cuenta 1 lee las flags en os.environ y drena su propio cierre

- `AI_FLOOR_ORPHAN_RECONCILE` y `AI_FLOOR_ORPHAN_AUTOCLOSE` se leen de un mapping, incluido `os.environ`, que es lo que usa la Cuenta 1. Con el cierre automático encendido y la adopción apagada, una pata ya `filled` no arrastra un trade manual del mismo volumen.
- `AI_FLOOR_CUENTA1_MANUAL_CLOSE` apagado (si no es exactamente `1`) responde 404 y el ciclo no cierra nada. Encendido, el POST de la Cuenta 1 se drena en el ciclo de esa cuenta y cierra solo ese ticket. El botón pide `/cuentas/cuenta1/cierres` o `/cuentas/cuenta2/cierres` según la cuenta en pantalla.
- Sin merge y sin deploy.


## 2026-12-12 — el libro publicado entra al HTTP, y el cierre huérfano queda apagado

- Cada cuenta copia sus tickets abiertos a `exness_open_tickets` solo cuando el conjunto cambia. El POST de cierre lee esa copia, sin un broker en el panel. Cuenta 1 y cuenta 2 usan cada una su fichero. Un ticket que no está publicado responde 404. El cierre es solo el ticket pedido.
- `AI_FLOOR_ORPHAN_RECONCILE` y `AI_FLOOR_ORPHAN_AUTOCLOSE` están apagados salvo que valgan exactamente `1`. Apagados no hay cierre automático de huérfanas. Encendido, hace falta el mismo volumen (medio paso de lote): un 0.10 no se toca si la pata es 0.96. Dos candidatos iguales avisan y no cierran ninguno. Un comentario `combo-f` / `combo-fi` no se trata como ajeno. El cierre automático para a los tres intentos.
- Sin merge y sin deploy.


## 2026-12-12 — el libro de Exness adopta la posición huérfana y «Cerrar ahora» la ve

- Cada ciclo lee el libro abierto de Exness. Una posición se liga a la pata por símbolo, lado, volumen y hora, aunque no haya comentario y aunque la pata haya quedado `submitted` (`ack_unconfirmed`), `done`, `skipped` o `cancelled` dentro de su ventana. `submitted` no cierra la salida. La cuenta 2 (`enter_shared`) usa el mismo camino.
- Si esa posición no se puede ligar al intento sin confirmar, se cierra ese ticket y se avisa `EXNESS_ORPHAN_POSITION`. Un comentario que no es del combo (`desk-note`, `manual`, `other-desk`) no se toca.
- «Cerrar ahora» lista los tickets de ese mismo libro, no solo las flags `combo_*`, y el cierre es solo de ese ticket.
- Sin cambio de estrategia, frenos, PAPER, variables de entorno ni acceso al panel. Sin deploy.

## 2026-12-12 — pulido de la semana 3, apagado por defecto

- `AI_FLOOR_UNIFIED_DAY_CLOCK=1` cuenta el día del ciclo en el corte de las 17:00 ET. Sin la clave sigue el calendario de medianoche.
- `AI_FLOOR_PANEL_POLISH=1` (exacto): el panel no hace GET a Exness y anota el fallo de la foto; la instantánea no lleva velas; el sondeo del gráfico sigue escribiendo `chart_view` (es lo que prioriza el par en pantalla) pero como mucho cada 30 s si el par no cambia; un tick de más de 12 s en un símbolo abierto dice «sin cotización» aunque otro símbolo esté fresco; el libro vacío (0.00) no se confunde con «Sin conexión con Exness»; la versión es el commit corto. Con la instantánea encendida, un cambio de SL/TP en el mismo ticket se pinta sin recargar. La cuenta 2 reanuda con `RESUME_EXNESS_2` también desde `exness_check --resume`. Las rutas de la cuenta se resuelven. El P/L del programa sigue siendo la salida prevista (SL, TP o ese precio), no una copia del P/L manual. El backfill no repite el GET en 15 min.
- Sin las claves, el panel no añade esas frases ni esos GET. `panel.js` y `live.js` llevan funciones de ayuda, así que el script no es byte a byte el de la base; el HTML pintado sin las claves no añade el texto del pulido. Sin merge, sin deploy, sin cambio de estrategia, de PAPER ni de env de producción.

## 2026-12-12 — el retiro del ciclo también cuenta con el ancla en porcentaje

- `record_transfer` suma el bucket del ciclo si existe `exness_brake_start` o `exness_brake_pct_start`. Con los frenos en porcentaje y el disco limpio, un retiro de 3,200 USC sobre 31,000 ya no aplana por drawdown. Apagado, el bucket sigue pidiendo solo `exness_brake_start`.


## 2026-12-12 — frenos en porcentaje y un solo tamaño de lote, sobre A-3

- `AI_FLOOR_PCT_BRAKES` exacto `1` mete los topes en el mismo `evaluate` que resta transferencias. Un retiro de 700 USC no dispara la pérdida diaria ni aplana. La base del porcentaje es `AI_FLOOR_EXNESS_START_BALANCE` (obligatoria en el broker) o un depósito confirmado, y se guarda en `exness_brake_pct_start`. No reescribe `exness_brake_start`.
- Sin esa base, las entradas quedan bloqueadas (`start_base_unconfirmed`), hay un aviso `BRAKE_BLOCK` y el panel dice bloqueado. No aplana.
- El diario admite como mucho 20 % y el drawdown como mucho 50 %, y el diario no puede superar el drawdown. Fuera de eso `from_env` devuelve None. Defaults pendientes del CEO: 2 y 10. En 31,000 USC el estado publicado y el panel muestran 620 y 3,100.
- `AI_FLOOR_UNIFIED_SIZING` exacto `1` hace que todos los caminos de lote usen el tope de riesgo y `volume_min` / `volume_max` / `volume_step`. Apagado, `size_lots` y `capped_lots` quedan como en A-3.
- Sin merge, sin deploy, sin cambio de `render.yaml`.


## 2026-12-12 — la cuenta 2 y la instantánea comparten un solo reloj

- Integración de la cuenta 2 con `panel_state`. `snapshot={}` no lee la base de la cuenta 1. `GET /panel/snapshot.json?cuenta=cuenta2` con la cuenta 2 apagada responde 404.
- La cuenta 2 arranca un solo reloj, `start_numbers_loop`. Con `AI_FLOOR_PANEL_STATE=1` ese reloj de 20 s no arranca. Apagado, arranca uno. La cuenta 1, con las banderas apagadas, sigue el fragmento de 20 s.
- Sin merge, sin deploy, sin cambio de estrategia, frenos, PAPER, env ni autenticación.
- La prueba de Chrome del cierre reintenta una vez si el proceso no devuelve el DOM.
- `GET /chart/<par>.json?cuenta=cuenta2` con la cuenta 2 apagada responde 404. El gráfico pide esa cuenta y, con la instantánea encendida, borra Entrada/SL/TP si esa cuenta no tiene la posición.


## 2026-12-10 — un solo chip de frescura y cifras de ejemplo coherentes

- El encabezado lleva un solo «Actualizado hh:mm:ss ET · hace N s», con la fecha de la foto. Las tarjetas ya no repiten el chip: solo marcan `stale` o «desincronizado» si se apartan de esa foto.
- «Día N de 30» y el USC de P/L de hoy no se cortan. La tabla de posiciones es más ancha, los números no parten, y el P/L flotante es una píldora de una línea con el USD debajo en gris.
- El texto «Solo lectura…» de los frenos queda en un tooltip. Queda una insignia de estado, no las dos frases a la vez.
- El ejemplo del 10 dic cumple equity = balance + flotante, y el P/L de hoy sale de esa equity menos la base del día.


## 2026-12-10 — transferencias reales, panel idéntico con el flag apagado, cuenta 2

- La detección de transferencias solo corre con `AI_FLOOR_TRANSFER_DETECT=1`. Apagada, no se llama y no escribe. Encendida, solo un deal de caja es una transferencia. Un salto sin ese deal se queda en el P/L, avisa y bloquea entradas nuevas; no cierra ni mueve SL/TP. Si el deal de caja llega después, se concilia. Si llega el deal de la operación (no de caja) que explica el salto, el aviso se borra y el P/L sigue siendo de trading. Si no llega, el operador limpia el aviso con `scripts/clear_unreconciled_balance.py --confirm` (nunca un agente; antes una copia de la BD y después LIBRO_AJUSTES). Un −700 sin deal sigue aplanando.
- Si la bandera de transferencias no se puede leer, el freno usa 0 y evalúa igual que antes, incluido el cierre. No sale `equity_unavailable` sin aplanar.
- Con `AI_FLOOR_PANEL_STATE` apagado, `apply_chart_feed` vuelve a ser el de main: casa por símbolo y reescribe solo el P/L, también si falta el ticket o la marca está vieja. El casamiento por ticket y el rechazo de marcas viejas corren solo con el flag en `1`.
- `GET /panel/snapshot.json?cuenta=cuenta2` lee el libro de esa cuenta. `snapshot={}` no cae en la base de la cuenta 1. El bucle de 20 s no arranca mientras la instantánea sondea.
- Un libro de más de 60 s no entra en el delta de equity, y `book_at` vacío no se sustituye por `at`. El cliente añade y quita filas, cambia el tono del signo, y en un 304 mide la edad con el reloj local. La cotización fresca aguanta 12 s. Las cotizaciones incluyen pares sin posición.
- Sin merge, sin deploy, sin cambio de env, de estrategia, de PAPER ni de secretos.


## 2026-12-10 — pulido visual del panel (tipografía, frescura, curva, frenos)

- Inter autoalojada (OFL), cifras tabulares, signo explícito y decimales fijos (JPY 3, FX 5, dinero 2). El verde `#16A34A` solo pinta el punto de frescura; el texto de P/L es más oscuro y lleva ▲/▼.
- Cada tarjeta, con la instantánea encendida, muestra `hh:mm:ss ET · hace N s` (ámbar a los 15 s, gris a los 60 s) y «desincronizado» si el precio de la tarjeta y el del gráfico se separan más de 1 pip.
- La curva tiene rejilla, base del ciclo, zona de drawdown y rótulos que siguen legibles en 414 px. El gráfico en vivo rotula Entrada, SL y TP a la derecha.
- Las barras de freno muestran el % y el estado en una insignia. El historial muestra tasa de acierto, profit factor, expectativa en R y «muestra pequeña» si n < 30. Solo presentación.
- Sin cambio de estrategia, de la lógica de frenos, de PAPER, de autenticación ni de env.


## 2026-12-10 — instantánea del panel, ticket, frenos sin transferencias, iconos

- `panel_state` es un objeto con un solo `at`. Se publica en el sondeo que ya existe (sin un GET nuevo al broker) solo si `AI_FLOOR_PANEL_STATE` es exactamente `1`. Apagado, no se escribe y el panel de 20 s sigue igual. Encendido, el primer HTML y el bucle de 5 s leen esa foto; se ve la edad y una insignia si va atrasada.
- Con `AI_FLOOR_PANEL_STATE=1`, `apply_chart_feed` y el gráfico casan por ticket. Una marca `stale` o sin hora no pisa la fila, y el precio que se pinta es el de ese P/L. Apagado, el panel sigue el camino de main.
- Los frenos de Exness y el P/L de hoy y del ciclo usan `trading_pnl` (`nav - base - transfers`). Un retiro de 250 USC y un depósito de 5,000 USC no mueven el freno ni el P/L. Los importes siguen 200/1000 USC y 10/50 USD.
- Un solo camino de tamaño (`_one_path`) si `AI_FLOOR_UNIFIED_SIZING=1`. Apagado, `capped_lots(10000, 10000, 1.10000, 1.09700)` sigue `0.33`. Encendido, con `volume_max` 0.10 ese mismo caso da `0.10`.
- Navegación con cinco SVG de línea (Lucide, ISC), iguales en el lateral y en la barra inferior. Tipografía y botones un poco más firmes; el número sigue `30,948.81`. Sin botón nuevo, sin tocar la contraseña, Exportar CSV ni el modo oscuro.
- Sin merge, sin deploy, sin cambio de env en Render, de estrategia, de PAPER ni de `AI_FLOOR_GIT_COMMIT`.


## 2026-12-10 — con la parada y sin aplanar, la cuenta 2 sigue cerrando

- Si `cuenta2_stop.request` está y `AI_FLOOR_ACCOUNT_2_FLATTEN_ON_STOP=0`, el bucle no se sale: sigue en salidas (cierre manual, 11:00 ET, 30 min) y no abre. Tras un reinicio el supervisor vuelve a lanzar ese proceso, solo en salidas, y lo relanza si se cae. Con el aplanado permitido el supervisor no lo lanza.
- Para volver a operar: borrar `cuenta2_stop.request` y reiniciar el servicio en Render.
- `AI_FLOOR_EXNESS_RISK_CAP_2` se deja vacío. El hijo usa `AI_FLOOR_EXNESS_RISK_CAP` de la Cuenta 1. No se documenta un número de producción.
- Con `AI_FLOOR_ACCOUNT_2_MODE=exits`, `main()` no abre aunque la señal de la Cuenta 1 esté fresca.


## 2026-12-09 — la parada de la cuenta 2 no se relanza

- `cuenta2_stop.request` se queda después de aplanar. El supervisor no vuelve a arrancar mientras el archivo exista, y un arranque con el archivo presente no opera ni aplana. Un SIGTERM de deploy no aplana y no crea el archivo. El archivo no es un enlace, y se crea con modo 0600.
- `AI_FLOOR_EXNESS_RISK_CAP_2` se deja vacío. El hijo hereda `AI_FLOOR_EXNESS_RISK_CAP` de la Cuenta 1. No se escribe un número de producción.
- Sin deploy y sin botón nuevo de parada.


## 2026-12-09 — la cuenta 2 abre la señal compartida y se para con un archivo

- `main()` dimensiona la señal de la cuenta 1 con el mismo 1 % sobre el equity de la cuenta 2 y la manda como pata del combo, con SL/TP. La salida de Londres es a las 11:00 ET y la del Fix a los 30 min.
- El modo `exits` sigue en bucle: cierra a mano y por tiempo, y no abre entradas.
- La parada explícita es el archivo `cuenta2_stop.request` junto a la base de la cuenta 2. El bucle aplana, borra el archivo y se detiene. Un arranque normal y un SIGTERM no aplanan. El panel no gana un botón.
- Comparar usa la base y la curva que devuelve `load()`. Sin ruta `_2`, `?cuenta=cuenta2` no sirve el gráfico de la cuenta 1.
- Sin deploy y sin encender la bandera.


## 2026-12-09 — la cuenta 2 usa la señal de la cuenta 1

- La cuenta 2 no calcula su combo. Consume la señal que publica la cuenta 1, descarta la vieja (más de 5 min) y no repite un `signal_id`. El sondeo de 5 s queda en las ventanas de Londres y del Fix; fuera, 30 s. El gráfico de `?cuenta=cuenta2` se refresca en ese bucle.
- «Cerrar ahora» lee la respuesta y el estado, pinta precio y P/L o el error, y vuelve a habilitar el botón si el cierre no salió. Sin recarga.
- Un arranque normal borra una marca vieja y no aplana. La parada del operador es el cambio de `AI_FLOOR_ACCOUNT_2_ENABLED` a `exits` o a apagada mientras el proceso ya corre: aplana, avisa con `cuenta=cuenta2` y borra la marca. Un SIGTERM no aplana. El freno y el límite diario siguen en el fichero de la cuenta 2.
- Comparar muestra dos columnas, el % sobre la base de cada una y las dos curvas. Sin fichero `_2`, la vista de la cuenta 2 queda cerrada, sin botones y sin leer la base de la cuenta 1.
- `tests/` entra en `unittest discover` mediante `tests/__init__.py`. Sin deploy y sin encender la bandera.


## 2026-12-08 — cuenta 2 detrás de la bandera, sin tocar la cuenta 1

- `AI_FLOOR_ACCOUNT_2_ENABLED` apagada por defecto. Solo `1` o `exits` construyen el proceso. Las claves van en `EXN_API_KEY_2`, `EXN_PRIVATE_KEY_2`, `EXN_ACCOUNT_ID_2` y el resto de nombres `_2`, leídos del entorno. El proceso hijo no hereda las cuatro `EXN_*` de la cuenta 1.
- Con la bandera apagada no se publica señal, no hay selector ni botón, y el POST de cierre responde 404. La ruta de la cuenta 1 responde 403 sin abrir su base.
- La cuenta 2 pinta Balance, Equity, P/L de hoy, Día del ciclo y Operaciones, y además MODO Manual. «Cerrar ahora» queda desactivado en vuelo y luego muestra precio y P/L, o el error del bróker. El historial añade Motivo (`sl`, `tp`, `time`, `manual`). La comparación cuenta los cierres `manual` y su P/L frente al que sale de escalar ese P/L al precio del cierre del programa, si ese precio existe.
- Al parar la cuenta 2, la posición abierta se aplana solo si el operador marcó `cuenta2_operator_stop`. Un SIGTERM de deploy no aplana. `AI_FLOOR_ACCOUNT_2_FLATTEN_ON_STOP=0` lo impide igual. El hijo usa su propia sesión y su propio fichero. No hay deploy y no se enciende antes del 16 dic 2026.

## 2026-12-08 — el Fix lleno no se desarma y el cierre manual entra al historial

- Si el broker ya muestra la posición, `_commit` la deja `filled` con `position_id` y `exit_at` (fix: apertura + 30 min). No vuelve a `armed` ni borra la salida. Un fallo al anotar el fill no deshace eso. Cada `False` deja `COMMIT_ABORTED` con el motivo.
- En cada ciclo, una posición abierta con comentario `combo-fix-` o `combo-lon-` que ya pasó su hora (30 min, o 11:00 ET) se cierra por el cierre que ya existía, aunque el flag no esté `filled` ni `submitted`. Alerta HIGH `EXNESS_COMBO_OVERDUE`. No abre nada y no toca otras posiciones.
- Si esa posición ya no está en el libro, el ciclo lee el deal de cierre y completa la pata, el historial y el panel (precio, hora, P/L). El motivo sale del deal: `sl`, `tp`, `time` si el cierre es nuestro, si no `manual`. Es idempotente.
- El ticket 686858, cerrado a mano el 8 dic 2026, queda con el texto «cierre manual por orden del CEO (fallo del time-exit Fix)». Entrada, salida y P/L salen de los deals, no de una cifra fija. Sin id de cuenta, sin cambio de env, estrategia, frenos ni `render.yaml`.
- Un GET con 401 `AUTH_INVALID_SIGNATURE` se reintenta una vez, igual que la clave. POST y DELETE de firma no se reintentan.
- Un fallo de red se anota como `URLError(ConnectionResetError)` (la clase de la causa), sin host, URL ni clave.
- El escritorio del gráfico se refresca como mucho cada 30 s desde la reconciliación y el sondeo. Si el ciclo ya leyó el libro, no pide otro snapshot. El cliente sigue el límite de 2/s.
- Entre las 16:58 y las 17:15 ET, con el libro vacío, no sale `EXNESS_DISCONNECTED` / `quote_stale`. Con una posición o una orden, sí. El horario es America/New_York, con DST.
- El motivo del cierre sale primero del precio contra el SL/TP (10 pips del símbolo). El campo del deal es respaldo. `time` solo si el Floor pidió el cierre. Una pata `armed` sin id, par ni client id no pide deals, y el pedido espera 60 s. `FIX_ENTRY` se anota una sola vez.
- `EXNESS_COMBO_OVERDUE` llega a Slack/Gmail, con un texto por motivo (incluido el CRITICAL). Tras tres fallos se avisa una vez y se sigue intentando cada 5 min; esa espera no se guarda, así que un reinicio cierra en el siguiente ciclo. Si la pata ya está `done` y el broker aún tiene la posición, una sola alerta. `exit_unknown` no se repite en cada ciclo.


## 2026-12-02 — entrada y salida del Historial según el par

- En Detalle de operaciones el precio se pintaba con el flotante crudo (`160.88899999999998`). La tabla de escritorio, la tarjeta del móvil, los atributos que copia «Exportar CSV» y las últimas operaciones de Inicio ahora muestran 3 decimales si el símbolo contiene JPY (`160.889`) y 5 en el resto (`1.30193` sigue `1.30193`). Medio hacia arriba. Lotes, motivo y resultado no se redondean.
- El valor de la flag y el de la fila del modelo siguen igual. Sin cambio de env, estrategia, frenos, órdenes ni secretos.


## 2026-12-01 — el gráfico vuelve a pintar el historial y no congela los otros pares

- Causa 1: tras el #126 el gráfico se crea una sola vez. `autoSize: true` ignora `resize()` y, si la pestaña estaba oculta (o el hueco medía 0), el canvas se quedaba en 0×0. `setVisibleRange` solo enseñaba las últimas 130 velas y, con ancho 0, no se veía el historial. El GET de 5 s ya trae las 150 velas (`setData`, no un append). El servidor seguía logueando `candles=150`.
- El canvas se mide con el ancho real (`autoSize: false` y `chart.resize`). Al mostrar Posiciones, y en cada sondeo, el rango visible va de la primera vela a la última. Cambiar de par o de temporalidad sigue pidiendo el JSON completo.
- Causa 2: el sondeo de 5 s deja la vista «fresca» para siempre (`VIEW_FRESH_SECONDS`). `_pull` le daba el único GET de 30 s a ese par, así que EURUSD y GBPUSD dejaban de salir en `CHART_CACHE`. Antes el HTML se destruía cada 20 s y la vista caducaba, y el turno volvía a recorrer los tres.
- El par en pantalla sigue llevándose un GET de cada dos (M1 solo si está en pantalla). El otro GET recorre el M5 de los demás. Sigue siendo un pedido cada 30 s.
- Sin cambio de env, estrategia, frenos, órdenes ni secretos.


## 2026-12-01 — el refresco del panel ya no borra el par ni la pestaña

- Causa: `st.fragment(run_every="20s")` volvía a pintar todo el HTML, incluido el gráfico. El par y la temporalidad solo vivían en el DOM; el servidor siempre devolvía USDJPY y M5. Cada 20 s la página parecía recargarse y el gráfico volvía al par por defecto. `panel.js` sí guardaba la pestaña y el scroll, no el gráfico.
- El cascarón se pinta una vez. El fragmento de 20 s solo publica los números (`aif-live-slot`) y el navegador los escribe en su sitio. Si se abre o se cierra una posición, se sustituye solo esa lista. El par, la temporalidad, la pestaña y el rango quedan en `sessionStorage` y en la URL (`replaceState`, sin recargar). Un reload del navegador los recupera, también en Safari. El P/G flotante del #125 sigue llegando por el sondeo del gráfico.
- Sin cambio de env, estrategia, frenos, órdenes ni secretos.


## 2026-12-01 — el P/G flotante del gráfico se mueve con el bid/ask

- Tras el #124 el flotante llegaba a `/chart`, pero solo se recalculaba dentro de `manage`. Fuera de la ventana de entrada eso ocurre cada ~15 min, y el sondeo de ~5 s reutilizaba el escritorio viejo.
- Cada refresco del gráfico marca la posición abierta con `floating_pnl` y la cotización que ya está en memoria (LONG al bid, SHORT al ask). Sin cotización fresca se conserva el profit del escritorio. El fragmento de 20 s del panel lee ese mismo valor de `chart_feed`. Sin un GET nuevo y sin llamar a `manage` fuera de su ventana.
- Sin cambio de env, estrategia, frenos, órdenes ni secretos.


## 2026-11-30 — el P/G flotante del gráfico sale del snapshot

- Causa: la línea bajo el gráfico (`chart.js` `money()`) pintaba «0.00 USC». `Position` no tenía `profit` y `desk_from_book` no lo copiaba, así que `position_from_desk` recibía `None`.
- El snapshot que el ciclo ya pide se parsea con las mismas claves que el panel (`profit`, `unrealized_pnl`, `floating_pnl`). El valor viaja en el escritorio y en `GET /chart`. Equity y el P/G de hoy ya salían de ese snapshot; el P/G flotante de las tarjetas usa el mismo campo y el fragmento de 20 s lo vuelve a leer. Sin un GET nuevo.
- Sin cambio de env, estrategia, frenos, órdenes ni secretos.


## 2026-11-29 — el domingo el gráfico vuelve a mostrar el viernes

- Causa: el GET de M5 pedía solo `CLOSED_BARS` (150 × 5 min = 12,5 h) hasta el momento de la lectura. El domingo esa ventana cae entera en el hueco del fin de semana, Exness responde 0 velas y la caché se publica vacía (`candles=0`, `stale=True`). El panel pinta «sin datos».
- El pedido de M5 ahora cubre `MAX_CANDLE_BARS` (900 velas, 75 h) y la caché sigue guardando solo las 150 más recientes. M15 y H1, que se arman con esas M5, vuelven con ellas. M1 pide como mucho 900 minutos.
- Sin cambio de env, estrategia, frenos, secretos ni operaciones.


## 2026-11-29 — el gráfico en vivo añade GBPUSD y la temporalidad

- Los pares salen de `LONDON_SYMBOL` y `FIX_SYMBOLS`: USDJPY, GBPUSD, EURUSD. No hay una segunda lista fija en la gráfica.
- Selector M1 / M5 / M15 / H1, con M5 por defecto. `GET /chart/<PAR>.json?timeframe=` acepta esas cuatro; un valor desconocido queda en M5. M15 y H1 se arman con las velas M5 cerradas. M1 es un GET aparte, y solo mientras ese par está en pantalla.
- Sigue un pedido como mucho cada 30 s, por el mismo cliente. Si la ventana de 2/s ya está llena, no envía. En [02:00, 05:00) ET y en los primeros 5 min del fix de las 16:00 de Londres no compite con las velas del combo.
- El rótulo de mercado cerrado y el eje en ET se quedan. `chart.js` sigue pidiéndose con el hash de `asset_src`.
- Sin cambio de env, estrategia, frenos, secretos ni operaciones.


## 2026-11-28 — la gráfica G3 versiona chart.js para no servir el script en caché

- Causa confirmada: `GET /liquid-assets/chart.js` ya devolvía el JS de G3 (mismo hash que el repo, con «mercado cerrado» y el formateo ET), pero el HTML lo pedía en una URL sin versión y el middleware lo enviaba con `Cache-Control: public, max-age=86400`. Recargar la página no cambia esa URL, así que el navegador seguía con el script de G2 («sin datos · última lectura 00:54» y el eje en UTC). El CSS va en línea, por eso el layout a 414 px sí se actualizó. El JSON no faltaba: las velas se pintaban con los mismos campos.
- El panel ahora carga `/liquid-assets/chart.js?v=<hash>` y `/liquid-assets/lightweight-charts.js?v=<hash>`, con el SHA-256 del archivo. El GET sigue sin cookie. Sin cambio de env, estrategia, frenos, secretos ni operaciones.


## 2026-11-28 — gráfica G3: estado real, eje en ET y TP visible a 414 px

- El rótulo sigue el estado real: con velas y mercado cerrado, «mercado cerrado · última vela [hora] ET»; con mercado abierto y el socket caído, «sin conexión · última vela [hora] ET»; «sin datos» solo si no hay velas. El cierre es viernes 17:00 ET hasta domingo 17:00 ET, con DST, el mismo horario de `friday_window`.
- El eje de tiempo y la hora de lectura se muestran en America/New_York (4:50 PM ET, no 21:50 UTC).
- En 414 px el gráfico es más bajo y deja margen inferior para que la barra no cubra la línea de TP. La posición de prueba es solo local, no se abre una operación en vivo.
- Sin cambio de env, estrategia, frenos, secretos ni operaciones.



## 2026-11-28 — la gráfica de Posiciones carga las velas M5 cerradas aunque no haya ticks

- Causa: `ChartCache._pull` no pedía velas cerradas si el libro de cotizaciones estaba en stale. Tras el deploy del sábado, el socket caía (`STREAM_DROP`, `EXNESS_DISCONNECTED reason=quote_stale`) y no había un flag `chart_feed` previo. El publicaba un vacío; `GET /chart/USDJPY.json` devolvía velas `[]` y `last_update` nulo. El panel pintaba el canvas sin velas y «sin datos · última lectura --:--».
- El GET de velas M5 cerradas (USDJPY / EURUSD, cada 30 s) sigue saliendo aunque el socket esté caído, para mostrar el último viernes. Si no había `last_update`, se guarda la hora de esa lectura. `stale` sigue en verdadero. Sin cambio de env, estrategia, frenos ni secretos.



## 2026-11-28 — gráfica en vivo, fase G2 (pestaña Posiciones)

- La pestaña Posiciones muestra un gráfico M5 de solo lectura (USDJPY / EURUSD). La librería es lightweight-charts 5.3, vendida en el repo (Apache-2.0, atribución TradingView). El panel pide `GET /chart/<SYMBOL>.json` cada 5 s; el navegador no llama a Exness. Las líneas de entrada, SL y TP salen de la foto del ciclo (`sltp`), no de datos del navegador. Sin posición: «Sin posición · 0.00 USC». Si el feed está viejo: «sin datos · última lectura HH:MM» y las velas se quedan congeladas.
- El HTML entra por `st.html(..., unsafe_allow_javascript=True)`. Los scripts se cargan con `src` en `/liquid-assets/`, que sobrevive al perfil html de Streamlit 1.65; no se usa SVG en línea. Siguen cinco pestañas. No hay botones de operar ni de cantidad.
- Incluye la fase G1 reaplicada sobre `main` (`264b08e`): caché del ciclo y el mismo GET. `AI_FLOOR_CHART_CACHE` no se añade en Render (si no está, la caché queda encendida).
- Sin cambio de estrategia, frenos, secretos ni operaciones.



## 2026-11-27 — gráfica en vivo, fase G1 (solo lectura, sin UI)

- Caché en el servicio (`execution/chart_cache.py`, enganchada desde `ExnessSession.refresh_chart` y `OperationalRuntime.refresh_chart_cache`). Hasta 150 velas M5 cerradas por USDJPY y EURUSD. Un GET `/v1/market-data/accounts/{id}/candles` cada 30 s (`timeframe=M5`, `price_type=bid`), por el mismo cliente que el ciclo: si la ventana de 2/s ya está llena, no envía. La vela en curso se arma con el bid del libro de cotizaciones. La posición copia entrada, lado y P/L flotante de la foto del ciclo; SL y TP salen solo de la orden `sltp`.
- `GET /chart/USDJPY.json` y `GET /chart/EURUSD.json` (`ui/liquid/chart_feed.py`), con la cookie `aif_remember` del panel. POST, PUT, PATCH y DELETE responden 405. El cuerpo no lleva llave, id de cuenta ni host. El navegador no llama a Exness.
- `AI_FLOOR_CHART_CACHE=0` apaga esos GET. Si la variable no está, la caché queda encendida y `manage` no cambia.
- Sin merge, sin deploy, sin cambio de Render ni de órdenes.

## 2026-11-28 — la curva de Rendimiento usa el P/L realizado en cada cierre

- Causa: `desk_from_book` (`execution/exness_desk.py`) guarda el equity actual a la hora del ciclo; `attach_desk` lo añade a `ui_snapshots.curve`. `build_dashboard` prefería esa serie si tenía dos o más puntos, y no usaba `_history_curve`. En vivo eran 9 puntos en 30,644.60, eje 27/11→27/11.
- La curva pasa a ser el balance de inicio (30086) más el P/L anterior al Historial (−0.07 del 17 nov) y, en cada hora de cierre, el P/L acumulado. El último punto es 30,644.60, igual que el saldo y la tarjeta de P/L total. El eje muestra las fechas reales de cierre (18/11→27/11). El 17 nov no entra en la tabla.
- Borrador, luego merge y deploy autorizados.

## 2026-11-28 — nota del P/L total, logs del panel y la curva como imagen

- Bajo la tarjeta P/L total, una nota calcula el P/L de los cierres anteriores al inicio del Historial (18 nov). Con los datos actuales: «Incluye −0.07 USC del 17 nov (EURUSD), anterior al historial». Si esa suma es 0, la nota no sale. Esa operación no entra en la tabla.
- El cache de deals arranca 14 días antes del 18 nov, para que la nota tenga esos cierres. El backfill no los pinta como fila.
- El proceso Streamlit entra un handler de stdout en el logger `ai_floor.session_combo` si no lo tiene, una sola vez. `HISTORY_VIEW` añade el número de puntos de cada rango (30, 90, 365, todo).
- Streamlit 1.65 `st.html` limpia el HTML con DOMPurify `USE_PROFILES: { html: true }`, también con `unsafe_allow_javascript=True`. Ese perfil quita `svg`, `polyline`, `polygon`, `defs` y el resto de SVG. La curva de Rendimiento pasa a un `img` con data-URI (claro y oscuro).
- Borrador. Sin merge y sin deploy.

## 2026-11-28 — la 440549 entra desde los deals, y la curva tiene alto

- El Historial sigue saliendo de las flags. Un cierre del cache `exness_closed_deals` cuyo ticket no está en una fila visible se añade. No se duplica. La 440549, confirmada por HQ, queda `hq_manual` («cierre manual HQ»). Si no hay motivo de ese día, el texto es «cierre manual».
- Al arrancar, el backfill deja una línea del flag `combo_lon_2026-11-25` (sin importes) y refresca el cache de deals. El panel escribe una vez `HISTORY_VIEW` y `HISTORY_DEALS_MERGE`.
- El SVG de Rendimiento lleva ancho y alto. Sin eso, `height:auto` lo dejaba en cero dentro del panel. Si no hay puntos, el texto sigue siendo «sin datos».
- Sin merge y sin deploy.

## 2026-11-28 — Historial por hora de cierre, y precios que no se borran

- Las filas se ordenan por la hora de cierre, la más reciente primero, en todas las páginas. Si dos cierran a la vez, queda arriba el ticket mayor.
- Si hay ticket y falta entrada, salida, lado, lotes o la hora de cierre, el backfill los toma del deal. Un valor ya guardado no se sustituye por un blanco ni por otro número.
- La vista previa usa los nueve deals con sus precios reales. La curva arranca en 30086. La tarjeta de arriba sigue en equity 30644.6 y P/L total +558.60.
- Sin merge y sin deploy.

## 2026-11-28 — cruce del 25 nov con lado distinto, y curva desde el historial

- Un `combo_lon_` terminal sin ticket acepta el único cierre USDJPY de ese día ET aunque el lado o el par guardados no coincidan. El lado se corrige con el deal y queda un aviso con el valor viejo y el nuevo. Cero o dos cierres: no se escribe nada.
- Un Fix `skipped`, o una pata que no llegó a abrirse, ya no cuenta como `pending`. Cada clave que sigue pendiente deja una línea: clave, status guardado (`flag`), salida, lado, par, si hay ticket, si hay P/L y `opened_at`. Sin importes.
- Si no hay serie de equity, o tiene menos de dos puntos, Rendimiento suma el P/L realizado por hora de cierre, anclado al balance de inicio del ciclo. Siguen los botones; al abrir se ve 30 días. La vista previa ya no inyecta una curva.
- La tarjeta de arriba («Operaciones», «P/L total») sigue siendo la del ciclo, no la suma de la tabla.
- Sin cambio de órdenes, frenos, variables ni Render. Sin merge y sin deploy.

## 2026-11-28 — backfill sin ticket, un Rendimiento, menos en el USD

- Una pata terminal sin `position_id` (el `combo_lon_2026-11-25` en vivo) entra al mismo cruce que una `waiting`: deals del día, y en `combo_lon_` sin par se asume USDJPY. El deal 440549 rellena lado, lotes, entrada, salida, P/L y `hq_manual`. Sin ticket resuelto el flag no se vuelve a marcar `done` y `pending` sigue por encima de cero.
- El Historial tiene un solo `<h2>Rendimiento</h2>`. Al abrir solo se ve la gráfica de 30 días.
- Una pérdida pinta el menos en el USC y en el USD (`−139.89 USC · −1.40 USD`). Los topes y las ganancias no cambian.
- Sin cambio de órdenes, frenos, variables de entorno ni Render. Sin merge y sin deploy.

## 2026-11-27 — historial y libro vacío cuadran

- La tabla y el resumen del Historial salen de las mismas patas cerradas. La del 25 nov (sigue `filled`, sin ticket, P/L como importe del deal) entra y suma. Un Fix sin par ni P/L no se pinta. Una pata abierta tampoco.
- Si el cierre tuvo varias partes, el backfill guarda la suma de los P/L, no solo el último.
- Posiciones: un libro vacío que el ciclo ya publicó (`exness_live_marks`) muestra 0.00 USC y «Sin posiciones abiertas». Sin esa lectura, con el enlace caído o con la marca vieja, sigue «sin datos». No se inventa un flotante.
- Lotes, entrada, salida y motivo se copian del flag. `london_1100` se lee «cierre 11:00 ET» y `hq_manual` «cierre manual HQ». La posición real del 25 nov es 440549 (USDJPY venta, 1.19 lotes, 159.092 → 159.119, −20.19 USC), cierre manual. Si el flag guardó `london_1100` para ese ticket, el motivo conocido lo sustituye. El 425111 no existe.
- Sin cambio de órdenes, frenos, variables de entorno ni Render. Sin merge y sin deploy.

## 2026-11-27 — encabezado del panel y menú a 414 px

- El encabezado, en móvil y en escritorio, ya no muestra «Exness Standard Cent (USC)». Las cifras en USC (saldos, frenos, historial) siguen. El distintivo «Ejecución real activa» (y el de desactivada) queda a la derecha, en la misma fila que el logo. En móvil la fila es ☰, logo y distintivo. El logo de esa fila es un 28 % más alto en móvil (41 px) y un 30 % en escritorio (52 px).
- El fondo `.aif-backdrop` arranca oculto. Con el menú cerrado no recibe toques. Se cierra con Escape, al tocar el fondo y al cambiar de pestaña. En el panel Liquid el fondo del menú de Streamlit no tapa la página.
- El contenido deja debajo el alto de la barra (98 px) más `env(safe-area-inset-bottom)`, con un respaldo si el navegador no entiende `env()`.
- En Riesgo hay 14 px entre «Estrategia de hoy» y «Frenos de riesgo».
- Cambiar de pestaña vuelve arriba. El refresco de 20 s sigue restaurando la pestaña y el scroll.
- Sin merge, sin deploy, sin cambio de variables ni de Render.

## 2026-11-27 — panel fase 3: diseño, logo y seis lecturas reales

- Mismo Liquid Glass, con la jerarquía aprobada el 25 nov. El logo 1 va en el lateral y en la cabecera móvil (blanco sobre azul, transparente sobre claro). El tema está en el lateral en escritorio y en Configuración > Sistema en el móvil. La barra inferior no tapa el contenido.
- Un Fix omitido se guarda como `skipped` con motivo (`window_closed` o `below_threshold`). El historial no pinta patas sin par y sin P/L. En Estado por par dice Omitida.
- Cada tick del planificador (30 s) renueva el enlace con las cotizaciones ya en memoria. El umbral sigue en 90 s.
- «Último despliegue» usa `RENDER_GIT_COMMIT` si viene, y si no `RENDER_INSTANCE_ID`. No se toca la variable del freeze.
- Se quitan Servidor, Conexión, Ping y Tiempo activo: no había de dónde leerlos.
- Libro leído y vacío: P/L flotante 0.00. El consumo del tope por operación es 0.00; si hay posiciones y no se puede medir el riesgo, no se muestra «sin datos».
- Sin merge, sin deploy, sin cambio de Render ni de órdenes (salvo cómo se anota el Fix omitido).

## 2026-11-27 — panel: refresco, P/L vivo, resumen Exness, TP del Fix, conexión y freno

- El panel Liquid se vuelve a pintar cada 20 s. La pestaña y el scroll se guardan en el navegador.
- Precio y P/L flotante de las abiertas: marcas que el ciclo ya leyó, o un solo GET del snapshot como mucho cada 30 s. Con el mercado cerrado no hay GET. Sin botones que operen.
- El resumen de las 17:00 y el de las 21:15 registran `source=EXNESS` y el texto dice Exness.
- El TP del Fix es 2R de la distancia real del SL de esa operación. Si el SL cambia, el TP se mueve con él. No es un número fijo de 60 pips.
- «Conexión Exness» usa el enlace guardado y el latido. BRAKE_STATE se escribe en el log y en una bandera, y el panel muestra equity, límite diario y si el freno está activo.
- Sin cambio de `AI_FLOOR_GIT_COMMIT`, de Render ni de otras órdenes. Sin merge y sin deploy.

## 2026-11-27 — pata Londres cerrada a mano ya no se queda en filled

- El backfill del ciclo también mira las patas `filled` que siguen sin salida. Si el libro ya no tiene esa posición (cierre manual o por SL/TP), la marca `exited`, guarda `position_id` cuando hay un solo deal que cruza, y anota el P/L. Así entra en el Historial y desaparece «En curso». No hay SQL suelto ni script de un solo uso.
- `london_book_count` trata un `open_time` vacío o ausente como sin hora (no cuenta de más ni revienta). Sin hora, el respaldo es el enlace `sltp`. La alerta `EXNESS_LONDON_BOOK` / `london_book_count` no se repite en cada ciclo para la misma pata.
- Sin cambio de órdenes, frenos, `AI_FLOOR_GIT_COMMIT` ni Render. Sin merge y sin deploy.

## 2026-11-21 — historial: estadísticas solo con P/L real

- El resumen y las estadísticas del Historial (ganadoras, neto, profit factor y demás) se calculan solo con las filas que tienen P/L. Las filas sin deal siguen visibles y no cuentan. Si ninguna fila tiene P/L, se muestra «sin datos».
- Sin cambio de órdenes, frenos, variables ni Render. Sin merge y sin deploy.

## 2026-11-21 — historial: deals de Exness y precio/P-L en patas nuevas

- Un backfill de solo lectura (GET `/v1/history/accounts/{id}/deals`) rellena entrada, salida y resultado de las patas combo ya cerradas que no los guardaron. Cruza `position_id` con el ticket. No pisa valores que ya existen. Si Exness no responde, las banderas quedan igual y la sesión sigue. No hay `mutate`. Corre al arrancar la sesión Exness y, si aún falta algo, en el ciclo de lectura.
- El motivo de las cuatro operaciones conocidas sale de los logs del Floor: `london_1100` para 341984, 357063 y 375978; `hq_manual` (cierre manual HQ) para 382026. Un Fix sin deal no se inventa. En el panel, `hq_manual` se muestra como «cierre manual HQ».
- Las salidas nuevas guardan `exit_price` y `pnl` en `_FIELDS` de session_combo, además de `entry` y `exit_reason`.
- Sin cambio de la lógica de órdenes, de los frenos, de `AI_FLOOR_GIT_COMMIT`, de flags de armado ni de Render. Sin merge y sin deploy.

## 2026-11-21 — salida de Londres por el libro del broker

- A las 11:00 ET, si el día no está hecho, `_close_london_by_book` cierra el único USDJPY cuyo lado coincide con la bandera, cuya apertura está entre 02:00 y 05:00 ET, y que está a menos de dos minutos de la bandera o ligado por `sltp`. Cero coincidencias o más de una: alerta HIGH y no cierra. Un día ya hecho no cierra nada. Usa `sltp_ids` de #98, pares `(order_id, position_id)`.
- El primer HTTP 202 no dispara una alerta HIGH. La alerta sale si el cierre es `REJECTED`, si hay una excepción, o si en un tick posterior, al menos 2 minutos después de la salida, el ticket sigue abierto. Si ese ticket ya no está en el libro, no se cierra otra posición y no hay alerta: el tick siguiente marca el día hecho.
- Un cierre `REJECTED` no se queda cacheado: se vuelve a enviar. Un `UNKNOWN` relee el libro antes de reenviar; si el ticket ya no está, no se manda otro cierre.
- Sin cambio de `AI_FLOOR_GIT_COMMIT`, flags, frenos ni Render. Sin merge y sin deploy.

## 2026-11-21 — panel con el mercado cerrado (solo lectura)

- Balance y equity salen de la última lectura que el arranque ya hizo (`exness_last_*`) o, si no está, de la base del día. No hay otra llamada a Exness. Si guardar esa lectura falla, el arranque sigue. El P/L y el consumo salen de esa equity y de las bases ya guardadas. Si no hay lectura y el mercado está cerrado, dice «mercado cerrado».
- El historial muestra la entrada y el motivo solo si la pata los guardó. Sin motivo, «sin datos». El precio de salida y el resultado siguen en «sin datos» si nunca se guardaron.
- «Último despliegue» es `RENDER_GIT_COMMIT`. Con el mercado cerrado, un libro viejo no deja la salud en «Degradado». Un latido viejo o un proveedor sin configurar sí.
- Sin merge y sin deploy.

## 2026-11-21 — revisión HQ del panel Liquid Glass (solo presentación)

- De 900px hacia abajo las tablas pasan a tarjetas y la estrategia de Riesgo queda en una columna.
- El ciclo guarda en `ui_snapshots` la cuenta, las posiciones, las órdenes `sltp` y el punto de equity que ya leyó. No hay otra llamada al broker ni cambio de órdenes. El panel abre esa base con `AI_FLOOR_DB_PATH` del proceso (no solo si el entorno es un `dict`). Si esa lectura no está, sigue en «sin datos». Si copiar ese libro falla, el caché de la cuenta se apaga igual.
- El distintivo «Ejecución real activa» usa fondo verde opaco y texto blanco. En las páginas Liquid Glass el panel ocupa el ancho y no queda dentro de la barra antigua.
- Sin merge y sin deploy.

## 2026-11-20 — panel Liquid Glass (solo presentación)

- El panel Riesgo muestra los topes activos del entorno (`AI_FLOOR_EXNESS_RISK_CAP`, pérdida diaria y caída máxima). Si la variable falta, queda el mismo respaldo que usa el runtime. No se pinta el defecto del código cuando la variable está puesta.
- Cifras solo de las lecturas que ya existían. Si una no está, dice «sin datos». El SL/TP de una posición sale de la orden `sltp` con el mismo `position_id` (bug #95); los campos de la posición no se usan.
- No escribe flags, frenos, órdenes ni `AI_FLOOR_GIT_COMMIT`. Sin merge y sin deploy.

## 2026-11-20 — copia y purga paper, y el ciclo Exness ya no escribe paper

- `python -m runtime.exness_purge` en seco no copia ni borra. `--apply` solo actúa con `AI_FLOOR_PURGE_CONFIRM=EXNESS_PURGE_AUTHORIZED`. La copia usa el backup en línea de SQLite (incluye el WAL). Si el espacio libre es menor que el doble del tamaño de la base, no borra nada. Después exporta las tablas paper, las vacía y hace `VACUUM`. Hay que parar el servicio antes, o reiniciarlo justo después. No está en el arranque, en el scheduler ni en el deploy.
- El catch-up y `_guarded_paper_write` siguen escribiendo paper. Saltarlos quedó fuera de alcance. `--apply` no se ejecuta sin orden del CEO y no está en el arranque ni en el deploy.
- El session combo no llama a `save_paper` ni a OANDA. Los módulos de paper y de OANDA siguen: los usan la suite y un proceso que no es Exness. Borrarles el código rompería esa suite. La purga limpia las filas, no el programa.
- Sin cambio de `AI_FLOOR_GIT_COMMIT`, flags, frenos ni Render. Sin merge y sin deploy.

## 2026-11-20 — endurecimiento de operación (alertas, disco, etiqueta, reintento, adopt)

- Un `PROVIDER_FAILURE` de xAI con resultado `TIMEOUT`, y un fallo del proveedor fxmacro/fxmacrodata, no se envían como HIGH. Siguen en el diario y en el conteo del resumen. `RUN_FAILED` y `TICK_FAILED` siguen en HIGH.
- `database or disk is full` no tumba el proceso: `recover` al arrancar lo anota y sigue, el tick del runner lo anota y sigue, y `RexStore.save_paper` devuelve falso. `storage/database.py` no se toca (su hash sigue fijado). La poda de filas REX corre dentro del gate de arranque y no corre si `AI_FLOOR_V2_SEALED_GENESIS` está activo. Los archivos viejos de `archive/` se borran menos el más nuevo. A partir del 80 % de disco hay un aviso `DISK_USAGE_WARNING`.
- El resumen diario sigue saliendo por el mismo correo que hoy. La etiqueta del panel sigue diciendo `EXNESS` cuando el broker es Exness. `--adopt` sin un libro de posiciones queda anotado para más adelante; no cambia.
- Si `recover` al arrancar falla porque el disco está lleno, se manda una alerta HIGH.
- Exness no usa un token con caducidad. La firma es `EXN-API-KEY` + `EXN-TIMESTAMP` + HMAC. El 401 `AUTH_INVALID_API_KEY` del 19 de noviembre (~17:02 ET, recuperado hacia las 17:10 sin cambiar la clave) encaja con un rechazo transitorio o un access point cacheado. Hay un solo reintento tras olvidar ese access point. No se rota ninguna clave.
- `python -m execution.combo_admin` lista las patas. `--adopt` escribe `combo_lon` solo con `AI_FLOOR_COMBO_ADOPT_CONFIRM=COMBO_ADOPT_AUTHORIZED`, si el ticket está abierto en Exness con el mismo símbolo y lado, y si la pata no está ya `filled` con otro id ni cerrada. Deja una fila de auditoría. No hay botón en el panel.
- Un latido hasta 2 s por delante del reloj del watchdog es sano. Antes, `int` de una edad negativa daba `heartbeat_age_s=0` y `SCHEDULER_STALE`.
- Sin cambio de `AI_FLOOR_GIT_COMMIT`, flags, frenos ni Render. Sin merge y sin deploy.

## 2026-11-20 — seguimientos del session combo (sobre #97)

- `_await_held` espera 0,2 s, 0,4 s, 0,8 s y 1,6 s entre lecturas. La primera es inmediata.
- Un cierre que vuelve `UNKNOWN` (HTTP 202) se anota `closed` cuando la relectura ya no ve el ticket. Si la relectura falla, sigue `UNKNOWN` y la pata no se marca hecha. Así el cierre real de Londres del 18 de noviembre no queda como desconocido.
- El aviso de `sltp` ya enviado se guarda en la pata y en `sltp_sent_<ticket>`. Un reinicio no lo repite.
- `replace_protection` redondea al `point_digits` y rechaza un stop (o un target) del lado que no pierde.
- Una orden `sltp` que quedó suelta no cuenta como orden pendiente en `_position_open`.
- Si el libro no se puede leer antes de enviar, el resultado es `UNKNOWN` / `book_unread` y el día sigue armado. No es `SIZE_SKIP`.
- El chequeo de #96 entra aquí: en un manage posterior al envío, un solo replace si falta el stop. El cierre `protection_missing` espera dos lecturas seguidas sin stop y con el campo `orders` presente. Si el snapshot no trae `orders`, no cierra. El replace manda la `sltp` nueva primero y después cancela las anteriores. Si la nueva es `REJECTED`, las anteriores se quedan y sale una alerta HIGH. La que se conserva es la id de la orden nueva, no la última del snapshot.
- Si el cierre por falta de stop no cierra, no se marca `protection_close_done`. El tick siguiente lo reintenta y sale una alerta HIGH.
- Un stop en el precio de entrada (breakeven) no pasa la comprobación de lado (`stop` estrictamente por debajo del fill en LONG, por encima en SHORT). Esa regla se deja así: es una limitación conocida.
- La pata Fix (GBPUSD y luego EURUSD) usa el mismo ack que Londres: un HTTP 200/202 queda `UNKNOWN` y no se anota `SIZE_SKIP`. La pata sigue `submitted` hasta que la relectura ve la posición.
- Sin cambio de `AI_FLOOR_GIT_COMMIT`, flags, frenos ni Render. Sin merge y sin deploy.

## 2026-11-20 — fill Exness tras ACK, SL/TP y salida de las 11:00

- Un HTTP 200/202 de Exness sigue siendo `UNKNOWN` en el transporte. El session combo lo trata como ack: relee la posición y solo entonces la marca `filled`. No anota `SIZE_SKIP` ni unfilled mientras esa lectura no confirme que no está. Si no aparece, la pata sigue `submitted` y no se reenvía.
- Si la posición queda abierta sin SL, o sin TP cuando la pata lo tiene, se coloca la orden `sltp` aunque adoptar el id falle.
- `read_state` toma el SL/TP de la orden `sltp` ligada por `position_id`. El objeto Position del snapshot no trae esos precios (issue #95).
- A las 11:00 ET el cierre de Londres usa el ticket de la posición en Exness, también cuando `combo_lon` no guardó el id.
- Sin cambio de `AI_FLOOR_GIT_COMMIT`, flags, frenos, disco, dashboard, OANDA ni #96. Sin merge y sin deploy.

## 2026-11-15 — insignias de ejecución y pares del session combo (solo presentación)

- Con el broker Exness, las insignias «sin dinero real · ejecución real desactivada» y «Solo observación · no envía órdenes reales» leen `real_execution_armed` sin cambiarlo. Las dos claves exactas muestran «Ejecución real activa · Exness». Cualquier otra combinación deja el texto de apagado.
- El selector «Mercado» y «Activos en el experimento» no se muestran. En su lugar aparecen los pares del session combo, en el orden de `LONDON_SYMBOL` y `FIX_SYMBOLS`.

## 2026-11-15 — panel Exness: rótulos y contador (solo presentación)

- Con `AI_FLOOR_BROKER=exness` el dashboard y el resumen en español dejan de decir OANDA y muestran «Exness Standard Cent (USC)».
- Saldo y equity salen de la lectura de cuenta que ya existía (dos GET, sin crear el almacén de frenos). El equivalente es USC/100. El panel de frenos relee el tope, la pérdida diaria, la caída máxima y el estado guardado (`brake_start`, `day_base`, `halt`, `halt_reason`). No escribe.
- El día 1 y el número de operaciones salen de la primera orden o fill de Exness guardado después del corte de lanzamiento. Antes de esa orden: «Esperando primera operación real», día 0 y 0 operaciones. No se usan los contadores guardados en 0.
- Lo que sigue siendo de la práctica OANDA queda en un bloque plegado, «Histórico OANDA práctica».
- Sin cambio de ejecución, tamaño, frenos, flags reales, `AI_FLOOR_GIT_COMMIT`, preflight, fingerprint ni `launch_reset`. Sin merge y sin deploy.

## 2026-11-14 — registro de frenos Exness al arrancar (solo lectura)

- Al cargar los frenos del camino Exness, una línea INFO `BRAKE_STATE` anota el equity vivo (o `none`) y los valores ya guardados: inicio, base del día, día, freno y motivo. No escribe flags ni cambia órdenes, riesgo ni claves. Si la lectura del equity falla, el arranque sigue. Sin merge, sin deploy, sin Render.

## 2026-11-14 — DEC-EXNESS-LAUNCH-1: tope por trade configurable y reinicio de lanzamiento, apagados

- `AI_FLOOR_EXNESS_RISK_CAP` vacío deja el tope en 100 USC o 5 USD. Un decimal positivo finito, en la divisa de la cuenta, sustituye ese tope. El tamaño sigue siendo el menor entre el 1 % del equity, el 1 % del balance y ese tope. El lote se trunca al `volume_step` y no se sube a `volume_min`. Si el lote mínimo pasa el tope, no hay orden. Un valor inválido se anota y se deja el tope de serie.
- `AI_FLOOR_LAUNCH_RESET_TOKEN` vacío no hace nada. Con un token nuevo, el arranque lee el equity vivo. Si no puede, no copia y no guarda el token. Si puede, copia primero las bases de trading, del broker y de Exness. Si la copia falla, no guarda el token. Si guardar el token falla, el siguiente arranque reutiliza esa copia. Si sale bien, archiva por fecha de corte (las filas siguen en el fichero), pone `exness_brake_start` y la base del día en ese equity, levanta un freno dejado por equity 0 o por una base inservible, pone el día de sesión y el contador de trades en 0, y guarda el token. El panel y el resumen diario no leen esos dos contadores: usan el corte.
- Una pata del session combo con 0 velas no se cierra mientras la ventana siga abierta. La lectura vacía se reintenta a 0,1 s, 0,2 s y 0,4 s, por encima del hueco de 100 ms. El rango asiático pide al menos la mitad de las velas, no solo la primera y la última.
- Los frenos diarios y de drawdown siguen en sus variables. Las dos claves reales, `AI_FLOOR_BROKER` y `REAL_EXECUTION_ENABLED` no se tocan. Sin merge, sin deploy, sin Render.

## 2026-11-12 — DEC-EXNESS-PACE-1: hueco, reconexión y cadencia del combo, apagado

- El hueco de 100 ms espera. Una ráfaga de GET ya no sale `floor_min_interval` ni `BrokerUnavailable`. Un HTTP 429 sigue sin reintento. Un `manage` reutiliza una sola lectura de cuenta; la orden sigue leyendo dos veces.
- El contador del socket ya no se pone a cero al aceptar la conexión. Solo se pone a cero cuando ha llegado un tick y el socket lleva 5 s abierto. Un cierre inmediato espera 1, 2, 4, 8, 16 y 30 s. No firma un handshake cada segundo.
- De 02:00 a 03:00 ET el combo recibe el reloj real, no el inicio del bloque de 15 minutos. De 03:00 a 05:00 ET, y en los 5 minutos del fix, `manage` corre como mucho cada 30 s (el tick y el sondeo de 5 s comparten esa espera). No hay una petición por sondeo.
- `candles()` queda cubierto por el camino real: `ExnessClient.get_json` y `candle_request_path`.
- Frenos USC 200/1000 y tope 100 sin cambios. USD sigue en 5/10/50. Las dos claves reales, `AI_FLOOR_BROKER` y `AI_FLOOR_EXNESS_M5_FEED` no se tocan. Sin merge, sin deploy, sin Render.

## 2026-11-12 — DEC-EXNESS-STREAM-1: socket, velas M5 y candado del motor, apagado

- Con `AI_FLOOR_BROKER=exness` el proceso abre y mantiene el WebSocket de ticks (GET firmado, subscribe, silencio de 15 s, reintento). Sin ese socket cada entrada o cierre salía `quote_stale`. Un transporte de prueba no abre red.
- `ExnessBroker.candles()` hace `GET /v1/market-data/accounts/{id}/candles` (`instrument`, `timeframe=M5`, `price_type=bid`, `from`, `to`) y devuelve velas `{time, open, high, low, close, volume}`. El session combo las usa para el rango asiático aunque `AI_FLOOR_EXNESS_M5_FEED` siga apagado. La bandera del feed no cambia.
- `cryptography==50.0.2` está en `requirements.txt` y en `requirements-ci.txt`, que es lo que instala Render. `websockets==17.2` queda como dependencia directa; el lock ya lo traía.
- `ExnessSession.on_cycle` sigue llamando a `manage()` (ahí opera el session combo) y después rechaza cualquier plan del motor con `session_combo_only`. No llama a `submit_plan`. EMA-only sigue en la cuenta practice de OANDA. Las dos claves reales y `REAL_EXECUTION_ENABLED` no cambian. Frenos USC 200/1000 y tope 100 tampoco. Sin merge, sin deploy, sin Render.

## 2026-11-12 — DEC-EXNESS-USC-1: cuenta centavo USC

- La divisa sale de `settings.currency`. El saldo del snapshot ya no queda vacío por falta de `account.currency`.
- El contrato es `contract_size`. No hay `profitRate`: USD en cuenta USC vale 100; JPY en cuenta USC vale `100 / USDJPY` solo con ese precio ya en el libro.
- Sobre 10,000 USC, los frenos por defecto son 200 USC al día y 1000 USC desde el inicio. El tope de riesgo es 100 USC. USD sigue en 10, 50 y 5.
- Posiciones usan `direction` y `position_id`. Órdenes usan `type`. El SL/TP de una posición es `type=sltp`. El tick acepta `timestamp` y números. La vela usa `time`.
- `POST /positions` manda `comment` con el client id. Un host de discovery sin esquema recibe `https://`. La comprobación de solo lectura no arma ni frena.

## 2026-11-11 — DEC-EXNESS-M5-1: velas M5 de Exness, apagadas

- `AI_FLOOR_EXNESS_M5_FEED` exacto `1` y solo con `AI_FLOOR_BROKER=exness`. No toca las dos claves de ejecución real.
- Libro de precios por símbolo. Velas M5 de bid alineadas a 5 minutos UTC. Al cerrar el reloj, la vela de las 01:55 existe para la decisión de las 02:00.
- Caída del socket: tick viejo al momento, reintento 1, 2, 4, 8, 16, 30 s, y relleno con `GET .../candles` si el JSON encaja con el fixture. Si no, hueco y el combo puede saltar el día.
- El frame del tick y el objeto de la vela no están publicados. El parseo vive en `execution/exness_m5.py`. No hay librería WebSocket pinada, así que el socket real no se abre.

## 2026-11-11 — DEC-SESSION-COMBO-1: rango de Londres y fade del fix, apagado

- `AI_FLOOR_SESSION_COMBO` exacto `1` y solo con `AI_FLOOR_BROKER=exness`. La bandera no envía órdenes: siguen las dos claves de ejecución real.
- USDJPY: rango M5 19:00–02:00 Nueva York, stops emulados (el campo JSON de la orden stop no está documentado), salto si una vela cruza los dos lados, cancelación a las 05:00, SL al otro lado, TP 2R, salida a las 11:00.
- GBPUSD y después EURUSD: movimiento 15:45–16:00 Londres, entrada en contra si hay 15 pips, SL 30, sin TP, salida a los 30 minutos. Una sola posición.
- Riesgo el menor entre 1 % y 5 USD; el lote mínimo que pase el tope se salta. Frenos de 10/50 USD y tick viejo sin cambios.
- La entrada de Londres solo vive en `[02:00, 05:00)` ET y solo con la vela M5 abierta en ese instante. A las 05:00 se cancela aunque haya cruces viejos. El fix solo entra en los primeros 5 minutos de las 16:00 Londres.
- El rango incompleto se reintenta hasta las 02:00; si falta, `range_incomplete` y ese día no se reabre. GBPUSD y EURUSD usan cada uno sus velas.
- SL/TP y el tope de 5 USD salen del fill real (ask/bid), no del nivel del rango. TP = 2 veces esa distancia.
- El estado del día queda en el almacén de flags (`combo_lon_*`, `combo_fix_*`). Un reinicio, un stop o la salida por tiempo no reenvían el mismo trade.
- La salida por tiempo cierra el id de posición devuelto en el fill. Sin ese id, busca símbolo, lado, volumen y hora. No da el día por cerrado mientras la posición siga abierta. El cuerpo de la orden de mercado no lleva client id: la página oficial no lo publica.
- Si la segunda lectura del precio rompe el tope de 1 % o 5 USD, `open_market` reduce el lote o no envía.

## 2026-11-11 — DEC-EXNESS-1: adaptador Exness API, apagado

- El broker por defecto sigue siendo OANDA. `AI_FLOOR_BROKER=exness` construye `ExnessBroker` y no el router de práctica.
- REST firmado (`EXN-*`, Ed25519) y libro de ticks. Sin tick fresco no hay orden nueva y salta la alerta existente.
- Tamaño con `contractSize` y `ProfitRate` de la página de fórmulas; por debajo de `volume_min` no se manda. Frenos 10 USD / 50 USD hasta `RESUME_EXNESS`.
- Las dos claves de ejecución real vienen apagadas. `REAL_EXECUTION_ENABLED` no cambia. Sin merge, sin deploy, sin Render.
- Huecos de la documentación oficial listados en `docs/exness_api.md`.

## 2026-11-11 — DEC-EMA-ONLY-1: solo EMA en practice, apagado por defecto

- `AI_FLOOR_EMA_ONLY` exacto `1` (cuenta OANDA practice, leído en cada ciclo): la ruta del motor en el router demo no envía ni la LIMIT de retroceso ni la orden de mercado. El diario anota `NOT_ROUTED` con motivo `ema_only`.
- Si el libro tiene una LIMIT de retroceso sin fill, se cancela una vez por `_cancel_limit` (motivo `EMA_ONLY`) y se vuelven a leer operaciones, posiciones y órdenes pendientes. También con `AI_FLOOR_LIMIT_MANAGEMENT_V2` apagado. Si la cancelación dejó un fill, se anota y se deja abierto. Una posición ya llena y una operación EMA no se cancelan.
- Al arrancar, `LIMIT_FLAGS` incluye `ema_only=0|1` y una línea `EMA_ONLY_ON` o `EMA_ONLY_OFF`. Un broker que no sea practice, o `REAL_EXECUTION_ENABLED`, no puede encender el flag. Sin la clave, o con cualquier otro valor, el ciclo queda como hoy.
- EMA, conciliación, duración, viernes, límite de pérdida diaria y cierre de emergencia no cambian. El flag no enciende EMA: sigue haciendo falta `AI_FLOOR_EMA_CROSS=1`. Sin merge, sin deploy, sin cambio de `render.yaml`. REAL sigue bloqueado.

## 2026-11-11 — xAI HTTP 429: reintento serializado, apagado por defecto (DEC-XAI-429-1)

- El ciclo llama a los especialistas uno tras otro. No hay un pool de hilos. El fallo visto es una ráfaga, y `Retry-After` por encima de 15 s no espera: la llamada se corta. Sin cabecera, la espera es ~0,4 s y luego ~0,8 s (`XAI_RETRIES=2`).
- `XAI_RATE_LIMIT_V2` exacto `1`: un candado de proceso, backoff 1-2-4-8-16 s con jitter, la cabecera `Retry-After` se respeta hasta 60 s. El tiempo de HTTP y las esperas comparten 90 s por llamada y 180 s por ciclo (el watchdog es 300 s y en producción no hay deadline). Si no cabe otro intento más el timeout, `RATE_LIMITED` y ningún otro proveedor. Una espera que falla devuelve el tiempo reservado. Cada espera real se anota con agente, intento y segundos.
- Sin la variable, o con cualquier otro valor, el bucle anterior queda igual. No entra en el fingerprint. 5xx, timeout y cuota no cambian. Sin cambios de estrategia, riesgo, órdenes, cadencia, `render.yaml` ni Render. REAL sigue bloqueado.

## 2026-11-08 — Panel, salud e historial: lo guardado y lo configurado se leen aparte

- El control separa la solicitud en curso (pendiente, anotada o rechazada, con su hora) del último paso inmutable. La bandera de valla solo sale de `provider_transition_fence`: `1` activa, `0` no activa, y si falta o no se puede leer queda UNKNOWN. Un cálculo sobre los pasos se rotula aparte y no es esa bandera.
- La salud, si no hay observaciones de componentes fechadas, dice que esa ausencia no demuestra que no haya un fallo. Un error guardado se muestra aunque el calendario esté cerrado. «Sin datos» es «sin comprobación guardada», no un «no es un fallo». La tabla de servicios sigue mostrando el token guardado (`DISABLED`, `NO_DATA`, `ERROR`); la antigüedad se añade solo a las marcas de tiempo.
- La lectura de banderas del control abre la base del broker en `mode=ro` y usa los mismos nombres que el runner, sin importar símbolos de más ni leer el entorno desde esa vista. El ejemplo de Streamlit no pinta nada al importarse.
- En pantallas estrechas el historial sigue mostrando todas las filas de la página (ciclos, setups, órdenes, informes, diario) y la tabla ancha no se oculta. El contenido deja libre el carril de 56 px. La leyenda del Floor se lee en horizontal. Una ficha de agente con hora y sin estado lo dice así, sin inventar la causa.

## 2026-11-11 — DEC-LIMIT-MGMT-1: límite de práctica con interruptor (A+B, apagado)

- `AI_FLOOR_LIMIT_MANAGEMENT_V2=1` (cuenta OANDA practice): la LIMIT dura 4 h, se cancela si el precio se aleja 15 pips a favor sin llenarse, un `PLAN_READY` del mismo lado la reemplaza, y una entrada EMA 10/21 la cancela y sigue. El lado opuesto no reemplaza. Una posición ya llena sigue bloqueando.
- Tras esa cancelación aceptada se vuelven a leer operaciones abiertas, posiciones y órdenes pendientes. Solo se envía si el instrumento está plano. Si la cancelación dejó un fill, o el resultado es 404 o desconocido, no se envía en ese ciclo y queda anotado el motivo.
- `AI_FLOOR_ENTRY_OFFSET_MODE=5pips` coloca la LIMIT a 5 pips (SL 25 / TP 50 desde esa LIMIT). `market` reutiliza la orden de mercado con anclaje al precio. Sin valor, `legacy` u otro valor: 12,5 pips.
- Sin esas claves el ciclo queda como hoy (24 h, 12,5 pips, sin cancelar ni reemplazar) y los logs del ciclo no ganan campos nuevos. Con una clave activa, el ciclo anota el modo. Un broker que no sea practice, o `REAL_EXECUTION_ENABLED`, no puede usarlas.
- Sin merge, sin deploy, sin cambio de `render.yaml` ni de env en Render. REAL sigue bloqueado. Riesgo, 1 posición, SL, alineación, salidas EMA, xAI, scheduler y auth no cambian.

## 2026-11-08 — DEC-XAI-1: la transición mira el libro real y deja constancia

- El runner lee, bajo su candado, las operaciones abiertas y las órdenes pendientes del broker. Una lectura fallida no anota y deja la solicitud en cola. Un bloqueo, una operación o una orden pendiente rechaza la solicitud. El libro local se comprueba además.
- El panel muestra si el paso está pendiente, anotado o rechazado. Hasta que un ciclo queda guardado con la huella nueva, no entran operaciones nuevas del retroceso ni de EMA. Hasta ese ciclo el modo anterior sigue reanudando; después solo reanuda el extremo de la cadena. Volver atrás es otra fila explícita.
- Sigue apagado. Ninguna fila se escribió en la base real. REAL sigue bloqueado.

## 2026-11-08 — DEC-EMA-1: la protección de EMA se comprueba en el broker

- `ANCHORED` solo se guarda cuando una lectura nueva de la operación abierta muestra stop y target. El stop local de la cotización no cuenta como protección.
- Si el broker no trae stop o target, se reemplazan a 20/40 desde el fill del broker. Si el reemplazo falla, se cierra. Si el cierre no queda aceptado, la fila sigue abierta y el siguiente ciclo lo reintenta. Una lectura fallida no ancla y no cierra a ciegas.
- La entrada EMA sigue usando el mismo `_sized` del router que el retroceso: tope del 1%, tope de unidades y límite de pérdida diaria cuando está activo, más noticias, sesión, viernes y una sola posición. El motor de riesgo del libro de práctica interna no gobierna la cuenta de OANDA. La pausa de símbolo sigue siendo solo XAUUSD en el libro interno. El modelo de la señal no cambia.

## 2026-11-07 — DEC-XAI-1: el cambio de proveedor lo confirma el owner y lo anota el runner

- El panel de control (sesión del owner, la misma contraseña de siempre) encola una bandera. No es un endpoint de SQL ni de comandos, y no añade ninguna variable de entorno.
- El runner, en el sondeo que ya hace, vuelve a contar posiciones abiertas de práctica, órdenes de práctica no terminadas y filas vivas del broker demo (incluye límites pendientes y UNKNOWN). Solo si las tres cuentas son cero anota un paso `openai` o `xai`. El arranque no anota nada.
- Una cadena válida deja reanudar el experimento tanto en el modo de origen como en el de destino, así el reinicio de en medio no se rompe. Una fila alterada no vuelve al camino antiguo. El SHA de freeze no cambia. No se crea otro experimento.
- Sigue apagado: ninguna fila se escribió en la base real. REAL sigue bloqueado. El retroceso DEC-FX-SL-3 no se tocó.

## 2026-11-07 — DEC-XAI-1: proveedor xAI Grok preparado, apagado (sin activar)

- Inventario: la IA de consejo es OpenAI o el eco determinista; los precios son Twelve Data (o Massive); las noticias son Finnhub / híbrido oficial / FXMacroData; las órdenes de práctica son OANDA. No hay cliente de X ni de Exa.
- `AI_FLOOR_AI_PROVIDER=xai` construye `XAIProvider` (`POST https://api.x.ai/v1/responses`, modelo `grok-4.7`, `store: false`, sin tools, esquema JSON estricto, tope de tokens, reintentos solo en 429/5xx). Un fallo no llama a OpenAI. El adaptador de OpenAI queda para volver atrás.
- El modo por defecto no cambia. Sin clave `XAI_API_KEY` el preflight de cloud no queda listo si el modo ya es `xai`. La certificación en vivo es solo `--only xai`.
- No hay adaptador de X: este repo no lee posts, y un post no sustituye a Twelve Data ni a OANDA.
- Sin merge, sin deploy, sin cambio de Render ni de órdenes. REAL sigue bloqueado. `XAI_API_KEY` es un nombre nuevo: no forma parte de las 42 claves actuales, así que xAI no se puede activar sin que el owner apruebe ese alta. La llamada en vivo y el derecho de la cuenta a `grok-4.7` no se probaron.
- Esta rama está apilada sobre `cursor/ema-cross-demo-9b96` (PR #73). No está mergeada.
- Transición de proveedor: `runtime/provider_transition.py` no la aplica al arrancar. Sin fila, el fingerprint distinto sigue bloqueado. Una fila solo se añade a mano, con cuenta plana y un único campo `ai_provider_mode`. No reescribe el historial. Ninguna fila se escribió. No es una migración aprobada.

## 2026-11-07 — DEC-EMA-1: EMA 10/21 EURUSD, demo, flag OFF (preparado, sin activar)

- Autorización del owner (Jeferson, 7 nov) para preparar el PR. No merge, no deploy, no cambio de Render, no órdenes.
- Nuevo camino aditivo en `execution/ema_cross.py` y estado durable `ema_cross_signals` (solo si `AI_FLOOR_EMA_CROSS` es exactamente `1`). El retroceso DEC-FX-SL-3 sigue igual: LIMIT 12,5 pips, SL 25 / TP 50, parciales y trail solo en filas `EURUSD_H1_PULLBACK`.
- EMA: cruce M15 al cierre (shift 0), filtro de la última H1 cerrada, espera 15 minutos, mercado, sin parciales ni trail. El SL/TP salen con la cotización para que el fill no quede desnudo; cuando llega el fill real se reemplazan a 20/40 desde ese fill. Si el stop queda a más de 20,5 pips y el reemplazo falla, o si el precio ya cruzó ese stop, se cierra (`EMA_RISK_UNCORRECTED` / `EMA_PRICE_THROUGH_STOP`). Un stop más ajustado se conserva si el reemplazo falla. Ventana UTC [12, 15). Noticias, sesión y viernes 16:45 NY se mantienen (ver `docs/ema_cross.md`). `AI_FLOOR_EMA_CROSS` es un nombre nuevo: no se activa mientras el conjunto de 42 claves de Render no cambie.
- La cifra «OOS 2024–2026» del candidato es evaluación retrospectiva sobre años ya usados al elegir la variante. No es un holdout intacto ni una promesa de beneficio.
- Tests: `test_ema_cross.py` (cruce, filtro, espera, slot perdido, cruce opuesto, frontera de sesión, noticias, libro ocupado, reinicio, etiqueta, sin trail ni reversión cruzada).
- `test_phase8_p4b`: el freeze de Fase 6 sigue admitiendo solo los mismos archivos. El diff debe nombrar DEC-FX-SL-1, DEC-FX-SL-2 o DEC-FX-SL-3 (la cadena que sustituye el texto viejo). El contrato vivo queda afirmado: SL 25, TP 50, límite 12,5.

## 2026-11-03 — DEC-FX-SL-3: LIMIT EURUSD a 12,5 pips fijos, SL 25 / TP 50 pips fijos (borrador)

- Orden del owner (Jeferson, 3 nov): «Vamos a establecer la mitad fija para todos y de la misma manera que esta, desde la entrada después de pasar el atr se recalcula todo para que quede 25 sl y 50 tp». Sustituye a DEC-FX-SL-2.
- `execution/eurusd_pullback.py`: LIMIT = señal ∓ `LIMIT_OFFSET_PIPS` (12,5 pips fijos, sin env) para todos los setups; eliminados `ATR_PERIOD`, `true_ranges`, `wilder_atr` y `PullbackPlan.atr` (el ATR solo servía para la distancia de la LIMIT). EMA(200) H1 sin cambios.
- `core/fx_policy.py`: `DEFAULT_SL_MIN_PIPS = DEFAULT_SL_MAX_PIPS = 25` ⇒ SL exactamente 25 pips y TP exactamente 50 pips (2R) desde la LIMIT o desde la entrada MARKET (fill-anchor conserva 25/50). Parciales/BE/trailing en R (0,5R = 12,5 pips, 1R = 25 pips). Comprobación post-fill: SL 23–27 pips.
- `limit_through_stop`: solo si la LIMIT ya está en o más allá de la invalidación estructural (LONG: LIMIT ≤ stop estructural; SHORT: LIMIT ≥). Rechazo antes del cierre por reversión sin cambios.
- `PULLBACK_PLAN`: `atr=` sustituido por `offset_pips=12.5`. Textos de alerta Slack (`FILL_OUT_OF_POLICY`, `LIMIT_PENDING`) y comentarios actualizados.
- Tests: ejemplo del owner (LONG 1.10650 ⇒ 1.10525 / 1.10275 / 1.11025) y espejo SHORT; LIMIT fija con distinta volatilidad H1; 25/50 para cualquier distancia estructural; borde de `limit_through_stop` (en la LIMIT ⇒ descarta; 0,5 pip más allá ⇒ envía). `test_fx_sl_clamp`, `test_fill_anchor`, `test_engine_observability`, `test_reversal` a la geometría nueva.
- Revisión Codex (2 MAJOR): (1) escalado +0,5R / +1R / BE / trailing anclado al precio LIMIT (`limit_price` de la fila; `entry` como respaldo), no al fill real; `management_steps` / `trail_stop` reciben `anchor` en vez de `fill`; BE = precio LIMIT. Regresión: LONG LIMIT 1.10525 con fill 1.10500 ⇒ 0,5R en 1.10650, 1R y BE (stop 1.10525) en 1.10775; SHORT espejo; test de router a tres ticks. (2) 25/50 ya no es configurable: `core/fx_policy.py` deja de leer `AI_FLOOR_FX_SL_MIN_PIPS` / `AI_FLOOR_FX_SL_MAX_PIPS` / `AI_FLOOR_FX_TP_RR`; si alguna está presente ⇒ warning `FX_SL_OVERRIDE_IGNORED` (solo nombres) y 25/25/2,0. Regresión unitaria y en intérprete nuevo con las tres claves fijadas.
- Sin cambios en `ui/`, env, Render ni flags; REAL sigue bloqueado. Sin commit, sin push, sin merge y sin deploy.

## 2026-11-03 — DEC-FX-SL-2: SL de EURUSD 20–25 pips y SL/TP de la LIMIT medidos desde el precio límite (borrador)

- Orden del owner (Jeferson, 3 nov): SL 20–25 pips. `core/fx_policy.py`: `DEFAULT_SL_MIN_PIPS=20`, `DEFAULT_SL_MAX_PIPS=25`; `FX_TP_RR=2.0` sin cambio ⇒ TP 40–50 pips. DEC-FX-SL-1 (45–60) queda sustituida.
- LIMIT de retroceso EURUSD (`execution/eurusd_pullback.py`, `execution/broker_demo_router.py`): nuevo `limit_levels`; SL = invalidación estructural (`target_decision.structural_stop`, o el SL del motor) medida desde la LIMIT y ajustada con `fx_policy.clamp_stop`; TP = LIMIT ± 2R; comprobación explícita con `core.rr_contract` (exactamente 2R, si no `limit_rr_invalid`). El plan de retroceso se calcula (puro, sin red) antes del dimensionado: unidades, límite de pérdida diaria, `RiskApproval` y `OrderPlan` usan LIMIT/SL/TP; `risk_distance` (R de parciales/BE/trailing) = |LIMIT − SL|. `PULLBACK_PLAN` añade `stop`, `target`, `sl_clamp`, `structural_pips`, `sl_pips`, `tp_pips`. Invalidación en/tras la LIMIT ⇒ `limit_through_stop` (como antes).
- Revisión Codex (MAJOR): un plan de retroceso inválido (p. ej. `limit_through_stop`, `h1_no_data`) se rechaza ahora antes del dimensionado y del cierre por reversión: sin cierre, sin envío, evento `PULLBACK_SKIPPED` + `NOT_ROUTED` con el motivo (antes caía al dimensionado por la señal y cerraba la operación rentable antes de rechazar). Test de regresión en `test_reversal.py`.
- Ruta MARKET (DEC-FILL-ANCHOR-1/2) sin cambios de lógica; textos de alerta/comentarios con 20–25.
- Tests: `test_fx_sl_clamp`, `test_fill_anchor`, `test_broker_alerts` pasan a la geometría 20–25; `test_eurusd_pullback` añade SL/TP desde la LIMIT (LONG/SHORT, ensanchar/estrechar/bordes, TP 2R, R desde la LIMIT, unidades y aprobación, registro estructural del planificador, rechazo por invalidación tras la LIMIT).
- Sin cambios en `ui/`, env, Render ni flags; REAL sigue bloqueado. Sin commit, sin push, sin merge y sin deploy.

## 2026-11-02 — Observabilidad del motor: setup en RUN_COMPLETED, ciclo de la orden límite y detalle del proveedor (borrador)

- `event=RUN_COMPLETED` añade `setup_status=`, `side=LONG|SHORT|-` y `setup_warnings=a,b|-` (avisos del Setup Validator).
- Router OANDA demo: `LIMIT_SENT` (orden enmascarada `***NNN`, precio, vencimiento GTD en UTC), `LIMIT_FILLED` (trade enmascarado, precio de llenado), y `LIMIT_PENDING` / `LIMIT_EXPIRED` / `LIMIT_CANCELLED` con los mismos campos tras `trade_id=… reason=…`. Solo log: eventos guardados, alertas y órdenes no cambian.
- `PROVIDER_FAILURE`: proveedor (`openai`), estado HTTP y código de error del proveedor (`insufficient_quota`, `rate_limit_exceeded`) en el diario, la línea de log, la razón de la alerta (Slack / catálogo), `AI_PROVIDER_FAILED` y los `details` de SYSTEM HEALTH. Solo tokens saneados; nunca cuerpo, URL, cabecera ni clave. `storage/database.py` (hash congelado) no se toca: el detalle se añade en `runtime/notification_extras.py`.
- Sin cambios de lógica, umbrales, gates, órdenes, Render ni secretos. Sin push, sin merge y sin deploy.

## 2026-11-01 — Menú más fino, iconos centrados, sin buscador (borrador)

- La pastilla cerrada pasa de 76 px a 56 px. Cada icono queda centrado en su círculo. La flecha de abrir/cerrar ocupa el sitio de la lupa; el campo «Buscar páginas» desaparece, cerrado y abierto.
- En el teléfono (≤768 px) el panel abierto mide como máximo 78 vw y 260 px. En Inicio, «Día N de 30» sale solo en el subtítulo.
- Sin cambios de motor, órdenes, Render ni secretos. Sin merge y sin deploy.

## 2026-11-01 — Banner nuevo y paleta azul / violeta (borrador)

- `runtime/assets/floor_banner.png` es el banner del owner (2172×724, 3:1). El generador se niega a pisarlo.
- El panel deja el dorado: fondo navy, acentos azul eléctrico, cian y violeta, títulos plata. Verde y rojo siguen siendo el P&L. El modo claro usa los mismos acentos con texto oscuro.
- Sin cambios de motor, órdenes, Render ni secretos. Sin merge y sin deploy.

## 2026-11-01 — Menú en modo claro legible (borrador)

- El panel de día es un cristal blanco (75 %) con texto #1a1a1a y secundarios #555. La barra activa sigue en oro. Los títulos, pies y el buscador del resto del panel dejan de usar el gris del tema oscuro.
- Sin cambios de motor, órdenes, Render ni secretos. Sin merge y sin deploy.

## 2026-11-01 — Menú flotante de cristal (borrador)

- El botón «Menú» y el cajón de Streamlit pasan a ser una barra flotante: pastilla de iconos cerrada, panel de radio 28 px abierto. Acento oro. Buscar páginas filtra las páginas que ya existen. Grupos PRINCIPAL, MESA y DETALLE. El interruptor de modo claro y Stop quedan al pie. En el teléfono la pastilla no ensancha la página; el panel abierto tapa el contenido y se cierra al tocar fuera.
- La insignia de Trades solo aparece si la caché del demo ya tiene operaciones abiertas. No hay lectura nueva.
- Sin cambios de motor, órdenes, Render, flags ni secretos. Sin merge y sin deploy.

## 2026-11-01 — iPhone: Inicio sin scroll horizontal y el Floor deja de quedarse cargando (borrador)

- **Inicio (375–430 px, claro y oscuro).** El título «AI TRADING FLOOR» seguía a 28 px y `.18em` en el teléfono: esa regla gana a la de 640 px. Con la insignia larga de OANDA Demo el héroe, la imagen y las tarjetas se salían por la derecha. En el teléfono el título baja a 20 px / `.06em`, parte, y la insignia ocupa el ancho y hace salto de línea. El menú cerrado no reserva 300 px. `html` / el panel no se desplazan de lado.
- **Floor cargando sin fin.** No es la ruta, ni la cookie, ni CSP, ni un error del JS del iframe: el `srcdoc` mismo origen pinta (Chrome, 390 px). Al abrir el Floor, cada nota en inglés de hasta 400 decisiones esperaba su propia ventana de 1,2 s a OpenAI; al agotarse, la siguiente nota abría otra. El script no terminaba y el teléfono se quedaba en el spinner. Ahora una sola espera por render, y solo se traducen las 12 filas que muestra el historial.
- Sin cambios de motor, órdenes, Render, flags ni secretos. REAL sigue bloqueado. Sin merge y sin deploy.

## 2026-10-31 — UI del panel: botón de La mesa, velas OHLC y traducción (borrador)

- Inicio vuelve a mostrar «Abrir La mesa animada (Floor)» justo debajo del héroe, a lo ancho (también en el teléfono).
- El gráfico del setup pide velas M5 con mecha a OANDA practice (solo lectura, mid o bid/ask, 48 velas = 4 h, caché 2 min). Si no hay token o la lectura falla, se quedan las velas de cierres. Entrada, stop y objetivo no cambian. El PNG del correo sigue en línea.
- Las notas en inglés se traducen con el modelo ya configurado (`AI_FLOOR_AI_PROVIDER=openai` y `OPENAI_API_KEY`). Cada texto se traduce una vez y se recuerda. La página no espera más de 1,2 s y, si falla, enseña el original. Sin variables nuevas.
- El test del reloj de halt en Python 3.12 fallaba igual en `main`: el primer `settrace` no emite opcodes. Un trazado de calentamiento (solo en el test) lo arregla; el motor no cambia.

## 2026-10-31 — Rediseño de UI del panel (borrador, solo presentación)

- Login con cristal y «Recordar sesión»: cookie firmada (HMAC, 30 días). La contraseña no se guarda en el navegador. La sesión de 8 h se renueva al volver si la cookie sigue vigente.
- Cabecera del Floor: solo Balance, P&L y Equity, sobre cristal. Las tarjetas de Inicio ponen el Balance antes que el NAV; las siete cifras marcadas pasan a filas en una ficha como la de pérdida diaria. Esa ficha no cambia.
- Las tarjetas de agente muestran el estado corto. El texto largo va al historial de la ficha (con hora). Diego, Camila y Valentina leen el journal y las decisiones reales cuando existen; si no hay filas, sigue «sin datos».
- «Cerrar operación» también está junto al nombre de Carlos. El botón de Streamlit, los dos clics y la solicitud al router no cambian.
- Resumen de Decisiones, el detalle de ciclo, los pasos y La mesa: frase corta en español y «Ver más / Ocultar» para el texto crudo. Si no hay frase en el glosario, se ve el original.
- El gráfico del setup dibuja velas de 5 min (48 velas, 4 h). El archivo solo guarda cierres: la apertura es el cierre anterior y no hay mecha intradía. El PNG del correo sigue en línea.
- Modo claro / oscuro. Inicio con un héroe nuevo. En el teléfono el menú lateral sigue cerrado hasta tocarlo.
- Sin cambios de motor, órdenes, Render, flags ni secretos. REAL sigue bloqueado.

## 2026-10-30 — Entrada límite EURUSD en el demo OANDA practice (DEC-EURUSD-PULLBACK-1, borrador)

- El motor sigue eligiendo dirección, stop y objetivo. El filtro de noticias de alto impacto no cambia. Solo EURUSD, solo la cuenta practice. `REAL_EXECUTION_ENABLED` sigue `False`.
- Con el flag sin definir, la entrada del demo es una orden LIMIT GTD al precio de la señal retirado 1×ATR(14) de Wilder en H1 (compra por debajo, venta por encima), y solo a favor de la EMA(200) del H1 cerrado. Si faltan velas, no se opera. Stop y objetivo se quedan en los precios del plan.
- Si no se llena: se cancela a las 24 h, o antes al llegar el viernes 16:45 NY (el demo ya no admite entradas ahí).
- Con la posición abierta por esta variante: cierre de 1/3 a +0.5R, otro 1/3 a +1R con el stop en el precio de entrada, y el resto con el stop a 1R del precio favorable. La salida del viernes / máximo de una semana se mantiene.
- Rollback: `AI_FLOOR_EURUSD_LIMIT_PULLBACK=0`. Las filas ya abiertas no tienen la marca `EURUSD_H1_PULLBACK` y siguen con la gestión anterior; un deploy no las modifica.
- DEC-FILL-ANCHOR-2: las órdenes de mercado siguen con el tope de 10 pips y el re-anclaje. Un límite pendiente no se trata como fill malo; un fill en el nivel previsto (o mejor) se acepta sin mover SL/TP.
- Journal y Slack: límite pendiente, cancelación, cierre parcial, breakeven y trailing. El estado del router muestra el límite y la etapa.
- Tests: `test_eurusd_pullback.py`. Sin secretos, sin ID de cuenta, sin cambios en Render.

## 2026-10-28 — P&L del Inicio sin «sin datos» + etiqueta de Carlos y paredes del Floor en móvil (DEC-DEMO-READ-RETRY-1, DEC-FLOOR-LABELS-1, branch `fix/fill-anchor-2`)

- **Causa confirmada en vivo (P&L realizado / no realizado / hoy = «sin datos (no se pudo leer OANDA)» mientras el balance sí salía).** `GET /v3/accounts/{id}/trades?state=CLOSED&count=500` de OANDA practice se cuelga de forma intermitente 3–10 s (el resumen y `state=OPEN` responden en ~0.1 s). El cliente de producción tenía 4 s de timeout → `ReadOnlyError("timeout")` → `demo_trades` = None; `CachedDemoTrades` cacheaba ese fallo 10 s y descartaba el último valor bueno; sin reintento. El balance usa otra caché (`CachedAccountViews`) que ya conserva el último valor, por eso solo fallaron las 3 tarjetas. No hay bug de cálculo: la reproducción offline con los payloads reales da total 151 / hoy 65 (correcto, operación #40 y cierre manual incluidos).
- **DEC-DEMO-READ-RETRY-1 (solo lectura/UI).** `execution/oanda_readonly.py`: 3 intentos de 2.5 s por estado dentro del deadline de 8 s, reintento solo en errores transitorios (timeout, unavailable, 5xx); `CachedDemoTrades` conserva la última lectura buena hasta 1800 s y la sirve con `stale=True` + `as_of` original; un fallo se reintenta a los 5 s. `execution/demo_dashboard.py`: `trades_stale`. `ui/demo_refresher.py`: un resultado stale cuenta como lectura fallida (backoff) y se registra solo el código al cambiar. `ui/views/luxury.py` / `experiment.py`: las 3 tarjetas muestran el último valor con «datos de hace N min (HH:MM ET)» en vez de «sin datos»; solo sale «sin datos» si nunca hubo lectura buena. El resumen diario (`runtime/notifications.py`) trata una lectura de operaciones stale como incompleta y reintenta con lecturas frescas (nunca publica datos viejos como actuales); la lectura stale caduca también al servirse desde caché (30 min). Sin cambios en ruta de ejecución/órdenes, env, configuración ni secretos.
- **DEC-FLOOR-LABELS-1 (`ui/static/floor/floor.html`, solo UI).** (1) La etiqueta sobre Carlos (y la tarjeta del escritorio y la línea bajo la escena) ahora es «Long · +$33.00» (lado + P&L real de la posición abierta; R solo si es conocido; nunca un «—» suelto); la segunda línea (escena ancha) lista solo los valores reales de entrada / SL / TP que llegan del broker. (2) Móvil: las pantallas de pared ya no son negras: cristal teal con marco luminoso y una línea legible por pared (NAV, feed, mercado, día del demo) tomada del payload, solo si cabe; el texto largo sigue solo en escritorio.
- Tests: `test_demo_read_retry.py` (13), `test_floor_labels.py` (7) y los existentes. Docs: `docs/decisions.md`, `docs/STATUS.md`. Sin archivo de fase afectado.

## 2026-10-28 — SL/TP anclados al fill también por encima de la tolerancia + verificación posterior (DEC-FILL-ANCHOR-2, branch `fix/fill-anchor-2`)

- **Causa (operación #40, 28 oct 10:15 ET).** EURUSD LONG planificado en 1.11331 (SL 45 pips, TP 90 pips = 2R); el ask era 1.11269 (−6.2 pips). `BrokerDemoRouter._fill_anchor` devolvía los precios sin cambios cuando |delta| > 5 pips (`FILL_ANCHOR_SKIPPED delta_above_tolerance`) y el fill quedó con SL 38.8 pips y TP 96.2 pips (≈2.48R). Confirmado por el código y por la prueba nueva con esas cifras; el journal en vivo no se leyó.
- `_fill_anchor`: ahora traslada entrada/SL/TP hasta |delta| ≤ 10 pips (`FILL_ANCHOR_MAX_PIPS`; `FILL_ANCHORED wide=true` por encima de 5); por encima de 10 pips devuelve None y `_route` rechaza (`NOT_ROUTED fill_gap_too_large`, evento+alerta `FILL_ANCHOR_REFUSED`, `REVERSAL_FLAT` si ya se había revertido). Sin cotización válida: igual que antes.
- Nuevo `_verify_fill` tras `ACCEPTED`: pips reales de SL/TP y R frente al fill real; `FILL_VERIFIED` / `FILL_OUT_OF_POLICY` (log WARNING + alerta Slack) / `FILL_CHECK_UNAVAILABLE`. Solo observación. `runtime/broker_alerts.py`: textos en español de los dos eventos alertables.
- Tests: `test_fill_anchor.py` (operación #40, límite exacto 10 / 10.1, ambos sentidos, JPY, reversión + rechazo, verificación OK / fuera de política / sin precio). Sin cambios en `oanda_broker.py`, env, configuración ni REAL (sigue bloqueado). Docs: `docs/decisions.md`, `docs/STATUS.md`. Sin archivo de fase afectado (ninguno cubre el router demo).

## 2026-10-28 — Glass UI (diseño «glassy» aprobado por el owner; branch `feat/glass-ui`)

- Solo presentación. `ui/static/theme.css`: bloque nuevo `/* ===== Glass layer ===== */` (reglas anteriores intactas): fondo con 4 manchas de color estáticas (radial-gradient, sin imágenes ni animación), paneles translúcidos con `backdrop-filter` (20 px escritorio, 14 px tablet, 10 px móvil) sobre una sub-capa oscura que mantiene todo el texto ≥ 4.5:1 (WCAG AA, verificado en render real y en `test_ui_glass.py`); fallbacks `@supports not (backdrop-filter)` y `prefers-reduced-transparency` ⇒ paneles opacos (aspecto anterior), `prefers-reduced-motion` ⇒ sin animaciones. Sidebar de cristal con navegación en píldoras (icono decorativo para «Floor»; las 8 páginas ya llevan emoji en su etiqueta), separador «Legacy / Detail» sin cambios, pestañas/botones/alertas/expanders de cristal. `st.caption` pasa de opacidad 0.6 (< 4.5:1) a opacidad 1 con el tono apagado.
- Móvil: la barra de herramientas del encabezado ya no se oculta entera (contiene el botón nativo de abrir la sidebar de Streamlit 1.65, antes invisible en el móvil); botón «Menú» de cristal ≥ 44 px; sidebar como cajón; `st.set_page_config(initial_sidebar_state="auto")`. KPIs en 1 columna; sin desbordamiento horizontal a 360 px.
- Floor (`ui/views/floor_view.py`): `st.columns([1, 2.6, 1])` = tarjetas de Mateo/Sofía/Andrés/Valentina, el iframe SIN CAMBIOS (`floor.html` intacto), Lucía/Diego/Camila/Carlos. Tarjetas del payload real (`payload["agents"]`), nombres de `ui/agent_names.py`, colores espejo de `COL` de `floor.html`; agente sin datos ⇒ «Sin datos aún» + texto de espera; modo muestra ⇒ «EJEMPLO». En `<details class="gl-agents">`: abiertas en escritorio (`::details-content`, con degradación: sin soporte el resumen sigue visible y se toca), cerradas en el móvil («toca para ver»); en el móvil la escena va primero. Builders puros nuevos en `ui/components/glass.py` (todo escapado).
- «Cerrar operación»: `render_manual_close` envuelto en `st.container(key="manual-close-card")` (lógica, textos, dos pasos y request_id idénticos); botón con tinte de peligro, aviso ámbar, «Confirmar cierre» rojo sólido, «Cancelar» neutro.
- Inicio: mini-gráfico SVG en «P&L realizado» solo con una serie real de ≥ 2 puntos (curva del demo / curva PAPER; nada en NAV/Balance ni sin serie); barra «Día N de 30» en la cabecera del demo solo con día conocido (0-100 %); fondo del gráfico Plotly translúcido (datos iguales).
- Proceso: tira de los 9 pasos del ciclo seleccionado (hecho / pendiente según la misma `evidence`; sin consultas nuevas).
- Tests: nuevo `test_ui_glass.py` (31); `test_manual_close.py`: el stub del Floor gana `container` (las aserciones no cambian). Sin cambios en execution/, runtime/, agents/, ai/, core/, storage/, config, auth, cabeceras de seguridad ni env. REAL OFF.
- Refresco de pantalla con operación abierta (autorizado por el owner, mismo PR): `ui/demo_refresher.open_trade_refresh()` devuelve «30s» si la caché ya llena `_TRADES` (solo lectura vía `ui/floor_cache.peek_demo_trades`, sin llamar al broker) tiene ≥ 1 operación ABIERTA y «60s» si no (sin producer, sin caché, lectura fallida o `error`). `ui/app.py` lo usa en los dos fragmentos `run_every` (páginas luxury y Floor); como `run_every` solo se evalúa en una ejecución completa, el fragmento llama una vez a `st.rerun()` cuando el estado abierta/cerrada cambia. `FIRST_RETRY` 8 s intacto; con «Auto-refresh» apagado sigue sin refresco. TTL de la caché OANDA (10 s) y ritmo de GETs sin cambios (solo se redibuja más a menudo lo ya cacheado; latencia máx. ≈ 40 s en vez de ≈ 70 s). Sin cambios en execution/, env ni ejecución. Tests: `OpenTradeRefreshTests` (6) en `test_demo_refresher.py`; verificado en navegador real: ráfagas de refresco cada 30 s con una operación abierta.

## 2026-10-27 — Revisión del PR #60: fecha del Día 30, códigos de lectura, pruebas del anclaje (branch `fix/oct27-manual-close-floor-data`)

- Docs: DEC-DEMO-RESUME-1 «Día 1 = fecha NY de la época» (enmienda) y «Día 30 = 2026-11-23» (día 1 = 2026-10-25; antes «≈ 2026-11-24»); runbook `docs/runbooks/sunday_restart_2026-10-25.md` alineado; cabecera de `docs/STATUS.md` con la rama, el productor de cachés del Floor y DEC-AGENT-NAMES-1.
- `execution.demo_dashboard.demo_snapshot`: el `except` general ya no marca `trades="unexpected"` si la lectura de operaciones fue bien; solo pasa a `unexpected` la lectura aún `not_read` (operaciones y/o cuenta). Test en `test_daily_summary_retry.py`.
- `test_fill_anchor.py`: cotización malformada (ask < bid, bid ≤ 0, tupla de forma incorrecta) ⇒ precios sin cambios + `FILL_ANCHOR_SKIPPED pricing_malformed`; anclaje tras una reversión (unidades re-dimensionadas con el NAV posterior al cierre y luego anclaje); par JPY (USDJPY, pip 0.01, ±5 pips) conserva 60/120 pips. Sin cambios en el código del anclaje (ninguna prueba reveló un fallo).

## 2026-10-27 — Floor: nombres latinos de los personajes (DEC-AGENT-NAMES-1, branch `fix/oct27-manual-close-floor-data`)

- Solo presentación: Atlas/Nova/Orion/Vega/Sage/Arbiter/Sentinel/Echo ⇒ Mateo/Sofía/Andrés/Valentina/Lucía/Diego/Camila/Carlos. Fuente única nueva `ui/agent_names.py` (id ⇒ nombre, rol largo, rol corto; helpers puros); `ui/floor_payload.py` añade `names` al payload; `ui/static/floor/floor.html` construye `NAMES` desde `payload.names` (sin él: el id como nombre, sin error) y ya no tiene nombres fijos; nombres escapados en la ficha.
- Placas: escritorio y pared «NOMBRE · ROL» en una línea (las 8 caben sin solaparse a 1440×900 y 1920×1080); en móvil (< 600 px) o si la placa combinada se solaparía, solo el nombre (nunca se pierde la placa por el rol). El rol se ve en la ficha (subtítulo) y en la cadena de decisión («Mateo · Estructura — …»).
- `MANUAL_CLOSE_TITLE` (`ui/views/floor_actions.py`) = «🧑‍💼 Carlos · Gestor de la operación · mesa de riesgo», derivado de `ui.agent_names`.
- Ids internos (`agents.*`, DB, enums, env) sin cambios. Revisadas alertas Slack/email, La mesa, Analistas, Proceso, Setups/Decisiones: no usaban los nombres antiguos. Tests: nuevo `test_agent_names.py`. Docs: `docs/floor_view.md`, `docs/decisions.md`.

## 2026-10-27 — Cierre manual inmediato, día del demo, resumen diario, SL/TP anclados al fill (branch `fix/manual-close-sizing-day`)

- **Parte 1 — cierre manual inmediato (enmienda DEC-MANUAL-CLOSE-1).** Causa: en sesión los ticks de ~30 s dentro de un slot de 15 min ya reclamado devuelven DUPLICATE y `run_cycle` no llama a `router.on_cycle`; el cierre esperaba hasta 15 min (fuera de sesión `manage_trade_duration` sí corría cada tick). Nuevo `BrokerDemoRouter.process_operator_requests(at)` (una lectura de flags `DemoStateStore.flags`; sin `flatten_request` ni `manual_close_request` vuelve sin red; si hay, `_process_requests` + `_process_manual_close` tal cual, sin heartbeat, ciclo ni apertura), wrappers en `runtime/service.py` (halt / router ausente igual que el manage) y `runtime/demo_runner.py` (notificaciones como el manage), y el bucle de `runtime/cloud_runner.py` (`_idle`) consulta cada 5 s (excepción ⇒ solo el tipo en el log; parada honrada en ≤ 1 s; `tick()` cada ~30 s y resumen diario sin cambios). Textos del Floor/Control: «en unos segundos». Tests: `test_manual_close_poll.py`.
- **Parte 2 — «Día N de 30» desde la época en todas partes.** `execution.demo_dashboard.demo_progress` contaba desde la primera operación enrutada (la alerta del 27 oct decía «Día 1 de 30»; el pie del resumen del 26 oct, «Día sin datos» sin operación enrutada). Ahora devuelve el día de `execution.demo_epoch.demo_day_from_epoch` (día 1 = fecha NY de la época, sin tope, None solo con época desconocida o antes de ella), la misma función que reexporta `ui/demo_clock.py` para Floor/Inicio: alertas de operación, resumen diario y email cuentan igual que las pantallas (época 2026-10-25 11:30 ET ⇒ 27 oct = Día 3). `first` se sigue devolviendo. Tests: `test_demo_day_epoch.py`.
- **Parte 3 — resumen diario «sin datos» a las 17:00 ET.** Los resúmenes del 26 y 27 oct (17:00:33 ET, cambio de día de OANDA) salieron sin NAV / sin nada sin ningún log. `runtime/notifications._demo_lines` reintenta hasta 2 veces (esperas 20 s y 40 s, `sleep` inyectable) con lecturas FRESCAS sin caché (`oanda_readonly.account_view` / `demo_trades(report_errors=True)`) y para en la primera foto completa. `demo_snapshot` expone `read_codes` (estado / código de la cuenta, código de las operaciones; solo `[a-z0-9_]`); si sigue fallando, una línea `component=notifications event=DAILY_SUMMARY_READ_FAILED account=<código> trades=<código>` (sin ids, tokens ni texto de respuesta) y «sin datos» honesto por pieza (cuenta fallida ⇒ líneas de operaciones normales y viceversa). El día del demo se calcula antes, así que el pie ya no dice «Día sin datos» cuando fallan ambas lecturas. `demo_trades` sin `report_errors` no cambia (dashboard). Tests: `test_daily_summary_retry.py`; `test_demo_gates_oanda.py` / `test_demo_ops_dashboard.py` inyectan el `sleep`; `test_broker_wiring.py` admite la importación perezosa de `oanda_readonly` en `notifications.py`.
- **Revisión Codex del reintento del resumen diario.** (HIGH) `daily_summary` puede entregar hasta 5 resúmenes pendientes seguidos en el hilo del runner: la secuencia con esperas (20 s + 40 s) corre como mucho una vez cada 10 min por proceso (`SUMMARY_RETRY_COOLDOWN`, reloj monotónico inyectable); los demás resúmenes hacen un solo intento sin esperar (siguen registrando `DAILY_SUMMARY_READ_FAILED`), así el bloqueo total queda ≤ 60 s (watchdog 300 s, sondeo del cierre manual). (MEDIUM) `_summary_complete` trata una vista de cuenta `stale` (último NAV bueno tras una lectura fallida) como incompleta ⇒ reintentos frescos y log; si las lecturas frescas de cuenta siguen fallando se conserva la cifra antigua con «(dato antiguo)». Tests en `test_daily_summary_retry.py` (stale que se recupera, stale persistente, cooldown, 5 días pendientes ⇒ esperas ≤ 60 s).
- **Parte 4 — SL/TP anclados al fill (DEC-FILL-ANCHOR-1).** `BrokerDemoRouter._fill_anchor`: para FX, con cotización válida a ≤ 5 pips de la entrada planificada, entrada/SL/TP se trasladan al ask (LONG) / bid (SHORT) conservando exactamente los pips y la R de DEC-FX-SL-1; OrderPlan, RiskApproval, fila y alerta coherentes; eventos `FILL_ANCHORED` / `FILL_ANCHOR_SKIPPED`. Sin cambios en `oanda_broker.py`, la orden, el límite diario ni la reversión. Tests: `test_fill_anchor.py`.

## 2026-10-27 — Floor: productor de cachés demo, lock de la vista OANDA, primer pintado (branch `fix/floor-data-producer`)

- **Causa** (Floor sin datos reales en el móvil / pantallas apagadas; transiciones de 5-8 s): el Floor solo lee las cachés TTL de `execution.oanda_readonly` y nada las producía salvo visitar otras páginas; esas páginas bloqueaban en una lectura OANDA síncrona al vencer el TTL de 10 s, y `CachedAccountViews.get` mantenía el lock durante el GET.
- `ui/demo_refresher.py` (nuevo): `ensure_started()` idempotente arranca UN hilo daemon (lifespan de `st.App` en `ui/asgi_app.py` + llamada idempotente en `ui/app.py`) solo con resultados demo visibles, epoch conocido y credenciales practice presentes (solo presencia). Cada 2 s llama a `cached_demo_trades(epoch)` / `cached_account_view("practice")` con las mismas claves que lee el Floor; el TTL de 10 s acota los GETs (≈3 cada 10 s); try/except por iteración (solo tipo de excepción), backoff de 30 s tras 3 fallos; sin escrituras, sin endpoints ni tipos de petición nuevos.
- `CachedAccountViews.get`: sin lock durante el GET (patrón de `CachedDemoTrades`): un refresco en vuelo, los demás reciben la vista anterior al instante; primera lectura espera ≤ 4 s (si no, `ERROR` `timeout`); TTL ≥ 5 s, `stale` y nunca lanza se mantienen.
- Floor: cachés frías con el productor corriendo ⇒ «cargando…» / «Cargando datos del demo…» (no «sin datos» / «dato antiguo»); reintento del fragmento a los 8 s y vuelta a 60 s al llegar los datos. Pantalla NAV: ya no dice «sin datos aún» bajo un NAV real con < 2 puntos de curva. Contraste de texto auditado (≥ 4.5:1, WCAG AA).
- Tests: nuevo `test_demo_refresher.py`; ampliados `test_oanda_readonly.py`; actualizados `test_broker_wiring.py` (lectores permitidos del productor), `test_security_headers.py`, `test_floor_view.py`, `test_ui_polish_B.py`. Docs: `docs/floor_view.md` («Datos siempre calientes»). Solo ruta de lectura del dashboard; sin cambios en la ruta de órdenes/cierre/ejecución, env ni Render. REAL OFF.
- Revisión Codex (2 MEDIUM): (1) una lectura de operaciones fallida (auth/conexión: `CachedDemoTrades` guarda None) ya no se toma por caché fría: `ui.floor_cache.read_attempted` distingue entrada ausente de lectura fallida ⇒ «sin datos» y refresco normal de 60 s; «Cargando…» y el reintento de 8 s solo con la caché realmente fría. (2) `refresh_once` cuenta una vista `OK` con `stale=True` (última buena tras un refresco fallido) como fallo para el backoff (se sigue mostrando). Tests nuevos en `test_demo_refresher.py`.

## 2026-10-25 — UI chunk 8: inicio del fallback demo sin fecha inventada

- `luxury.demo_unavailable_api()` toma el inicio de `dashboard.demo_since()` (fail-closed) para epoch, snapshot y progreso; Inicio/Operaciones y el panel lateral usan ese valor. Inicio ilegible ⇒ «inicio desconocido» y ningún ciclo pasa el filtro.
- Regresiones del módulo demo ausente con inicio configurado/ilegible, títulos, últimos ciclos y señal de vida; solo UI/tests, sin cambios de fase ni ejecución/runtime/agentes/riesgo/broker, sin staging/commit/push.
- Validación: baseline 2573 tests OK (41 skipped, 1 expected failure); 101 tests enfocados OK; suite completa final 2576 tests OK (41 skipped, 1 expected failure). `ruff check .` y `git diff --check` PASS.

## 2026-10-25 — UI chunk 7: epoch autoritativo en Floor y contador de días

- Floor obtiene `since` de `ui.views.dashboard.demo_since()` (fail-closed), nunca del epoch de respaldo de `demo_unavailable_api()`. El mismo filtro cubre snapshots, ciclos, agentes, feed, mercado y ciclos en curso; el día del encabezado usa ese epoch.
- `luxury.demo_day()` usa el epoch autoritativo del dashboard; si no se puede leer, conserva «Esperando el primer ciclo», sin contar desde el respaldo del 18 de octubre.
- Regresiones con módulo demo no disponible y epoch configurado posterior: evidencia antigua oculta, día correcto y espera ante epoch ilegible. Solo UI/tests; sin cambios de fase, runtime, ejecución, riesgo, broker, flags, dependencias, Render, commit ni push.
- Validación: baseline 2571 tests OK (41 skipped, 1 expected failure); 62 tests enfocados OK; suite completa final (`/workspace/venv-ui/bin/python -m unittest discover -p "test_*.py"`) 2573 tests OK (41 skipped, 1 expected failure). `ruff check .` y `git diff --check` PASS.

## 2026-10-25 — UI chunk 6: tres correcciones de revisión

- Control exige resumen practice `OK` y `stale is not True` para mostrar «Conectado · activo»; el saldo antiguo muestra «datos de saldo desactualizados» con tono de advertencia, conservando la prioridad de parada de emergencia/cuenta apagada.
- La mesa, Proceso, Setups y Decisiones filtran con `dashboard.demo_since()`; el epoch fijo del fallback de `demo_unavailable_api()` ya no permite mostrar ciclos anteriores al epoch configurado. Epoch ilegible ⇒ nada pasa.
- El Floor limpia las clases temporales `on`/`done` del pie al vencer el plazo; conserva la evidencia persistida `real` y sus marcas de finalización. Regresión JavaScript con Node extendida.
- Validación: baseline 2567 tests OK; suite completa `/workspace/venv-ui/bin/python -m unittest discover -p "test_*.py"`: 2571 tests OK (41 skipped, 1 expected failure). `ruff check .` y `git diff --check` PASS. Solo UI/tests; sin cambios de fase, ejecución, runtime, agentes, riesgo, broker, flags o deploy; sin staging, commit ni push.

## 2026-10-25 — UI chunk 2: páginas Streamlit solo con datos desde el epoch, números reales del demo, español legible (branch `feat/floor-ui-fixes`)

- **Solo desde el epoch** (un único filtro, `ui.views.dashboard.since_epoch` + `demo_since` / `epoch_or_far` / `is_current`; epoch ilegible en modo demo ⇒ nada pasa): La mesa (tarjetas por símbolo y salas de agentes / motor de riesgo solo con snapshot ≥ epoch; si no, «Esperando el primer ciclo»), Proceso (ciclos ≥ epoch; un `process_run_id` anterior se ignora; sin ciclos ⇒ una sola tarjeta de espera en vez de 9 pasos vacíos), Setups, Decisiones (vacío ⇒ espera), «Último ciclo» / «Último ciclo exitoso» con la misma regla (`luxury.cycle_time`; la señal de vida sigue en vivo), eventos del enrutado en Control, y las vistas detalladas (Resumen, Setups, Decisiones, Salud, Alertas, Historial — `history(since=)` —, Errores, Mercados, Bitácora, Sistema). Los datos PAPER no se borran: solo se ocultan. En modo demo no se muestran el capital al decidir / dinero en riesgo de la cuenta PAPER ni sus totales en Sistema. Nota de archivo: «Los datos de la práctica anterior están archivados y no cuentan aquí.»
- **Números reales** (Inicio y Experimento, `luxury.demo_kpis`): NAV, balance, P&L realizado, P&L no realizado (suma de las posiciones abiertas), P&L de hoy, posiciones abiertas, operaciones cerradas, acierto / R medio / caída máxima («sin operaciones aún» con 0 operaciones; «sin datos (motivo)» si falla la lectura). Tarjeta de límite de pérdida diaria intacta. «Día N de 30» cuenta desde la fecha NY del epoch (`ui/demo_clock.py`) en Inicio y Experimento; Experimento: «PRUEBA DEMO AUTÓNOMA DE 30 DÍAS (OANDA Demo)» y «Cuenta de práctica OANDA Demo desde <epoch ET>; Día N de 30» (ya no lee `demo_progress`).
- **Español y coherencia**: etiquetas de columnas, KPI, tarjetas, motivos de cierre, límite de pérdida diaria (mismas reglas), deslizamiento, Control (sin nombres de variables de entorno: «falta configurar el acceso a OANDA…»; mensaje de «Cerrar operación» sin nombre de variable, flujo de confirmación sin cambios), códigos humanizados (`es.humanize`), ciclos como «Ciclo del 26 oct 03:00 ET · EURUSD» (UUID solo en «ID técnico»), horas en ET. Control: la fila «Broker demo (OANDA)» usa los mismos hechos que el chip de enrutado y el saldo (enrutado activo + lectura OK ⇒ «Conectado · activo»), solo presentación. XAUUSD «pausado por el planificador» (`runtime.symbol_pause.is_paused`, solo lectura) en La mesa, Proceso, Mercados, Experimento, Sistema y barra lateral. Setups: lista compacta (Hora ET, Símbolo, Lado, Estado, Entrada / SL / TP, R:R, ¿Operado?) con el gráfico del setup elegido debajo (tema oscuro + dorado); vacío ⇒ «Esperando el primer ciclo» / «Ningún setup válido desde el inicio del demo».
- Tests: nuevo `test_ui_epoch_only.py` (+28: filtro, historial, reglas de ciclo, contador de días, KPI con / sin operaciones / lectura fallida, textos, Control coherente, lista de setups, páginas demo con datos anteriores al epoch); actualizados `test_dashboard_luxury.py`, `test_ui_redesign.py`, `test_demo_ops_dashboard.py`, `test_demo_from_zero.py`, `test_results_source.py`, `test_dashboard_env_fix.py`, `test_manual_close.py`, `test_broker_wiring.py` (Experimento ya no importa `demo_dashboard`). `ruff check .` PASS. Sin deploy, sin cambios en Render. REAL OFF.
- **Revisión UI chunk 5 (cinco hallazgos)**: Control prioriza parada de emergencia > cuenta apagada/OFF > enrutado apagado/prueba > activo con saldo leído; Historial normaliza las etiquetas del lector a «práctica interna», sin excepciones de PAPER visible. El Floor incluye `running.started_at` / `deadline` (+15 min); el cliente detiene la animación al vencer y dibuja reposo, conservando el refresco periódico del iframe. Sistema filtra auditoría por run y descargas individuales/agregadas con el mismo epoch del dashboard; ciclos anteriores muestran «ese ciclo es anterior al inicio del demo y no se muestra». Las leyendas de seguridad usan la fuente efectiva (práctica interna u OANDA Demo). Regresiones: matriz de estados, lector de Historial, exportaciones/auditoría, leyendas en ambos modos y expiración JavaScript con Node. Baseline: 2559 tests OK (41 skipped, 1 expected failure). Validación final: 184 tests relacionados OK (1 skipped); `ruff check .` y `git diff --check` PASS. Solo presentación/selección de lectura; sin cambios de fase, runtime, broker, riesgo, flags, Render, commit ni push.

## 2026-10-25 — UI chunk 1: un solo tema oscuro + dorado, página de inicio estilo Floor, sin «PAPER» visible (branch `feat/floor-ui-fixes`)

- **Tema**: `.streamlit/config.toml` pasa a `base = "dark"` (fondo `#0a0a0b`, paneles `#0d1416`, texto claro, primario dorado `#d9b45a`; `showSidebarNavigation = false` se mantiene). `ui/static/theme.css` reescrito con la paleta del Floor: tarjetas, KPI, chips, tablas, métricas, avisos (`st.info/warning/error/success`), selects / botones (dorado; primario relleno dorado) / expanders / pestañas / dataframes / plotly, barra lateral (ítem activo dorado), franja `.safety` heredada, títulos en serif (Didot / Bodoni / Playfair / Georgia, solo fuentes del sistema) con espaciado, enlaces teal, P&L verde / rojo. Botones y opciones de ≥ 40 px; los KPI van en una sola rejilla CSS (3 → 2 → 1 columnas). `ui/theme.py` (tokens de los gráficos heredados y `apply`) con la misma paleta. Curva de `luxury.curve_chart`: fondo oscuro, línea dorada, marcadores teal, rejilla tenue.
- **Inicio**: la página por defecto (clave interna `Overview`, primera en `luxury.PAGES`) se titula «Inicio» (`🏠 Inicio` en la navegación) y empieza con un encabezado como el del Floor: banner `runtime/assets/floor_banner.png` (data URI, escala al ancho; sin él, la marca serif dorada), «V2.1 · OANDA Demo · Día N de 30» (sin día contado ⇒ «Esperando el primer ciclo») y la línea de seguridad; botón «Abrir La mesa animada (Floor)» (mismo mecanismo que `?page=floor`). Los KPI y tarjetas no pierden ningún número; sus subetiquetas técnicas pasan a español.
- **Sin «PAPER» visible**: pestaña «AI Trading Floor · OANDA Demo», marca lateral «OANDA Demo · V2.1», banner / franja / leyenda lateral «Cuenta de práctica OANDA Demo · sin dinero real · ejecución real desactivada», login «panel privado · OANDA Demo (práctica)», pie «Solo práctica · solo observación», «Equity · práctica interna», nota de archivo, textos de Control / Sistema. Identificadores internos, tablas, env y decisiones no cambian. Nuevo `test_ui_no_paper_label.py` (valores i18n, pantallas principales con y sin modo OANDA demo, Inicio por defecto y botón al Floor); tests de tema / etiquetas actualizados (`test_dashboard_luxury.py`, `test_ui_redesign.py`, `test_demo_from_zero.py`, `test_results_source.py`). `ruff check .` PASS. Sin deploy, sin cambios en Render. REAL OFF.

## 2026-10-25 — UI chunk 3: Floor estático en reposo, animado solo con un ciclo en marcha, datos solo desde el epoch, HUD en español (branch `feat/floor-ui-fixes`)

- **Solo datos desde el epoch** (`ui/floor_payload.py`): en modo demo OANDA el Floor toma el epoch de `demo['epoch']()` y solo muestra snapshot, runs, decisiones de agentes, evidencia del ciclo, feed del journal y líneas de mercado con hora ≥ epoch (hora ausente o ilegible ⇒ fuera; epoch ilegible ⇒ nada). Los ciclos PAPER antiguos (14–22 oct) siguen en la DB pero no se ven. Sin nada desde el epoch: agentes / ciclo / feed / mercado `None` y `waiting=True`, `waiting_text="Esperando el primer ciclo"`, `epoch_text` («25 oct 11:30 ET»). Modo PAPER sin cambios.
- **Ciclo en marcha** (`payload["running"]`): activo solo con una fila `runs` `status='RUNNING'` (la que escribe `storage.database.Store`) de EURUSD/XAUUSD, iniciada ≥ epoch y hace ≤ 15 min (una fila RUNNING más vieja es un proceso caído); `step` = primer paso del Floor sin evidencia persistida (misma lógica que `cycle_view` / `process.cycle_evidence`). SQL de solo lectura, con guard.
- **Floor estático en reposo** (`ui/static/floor/floor.html`): sin ciclo en marcha no hay bucle de 8 pasos ni `requestAnimationFrame` continuo: un solo dibujo, redibujado a demanda (carga, resize, zoom/arrastre, panel). Personajes quietos en su mesa, sin bob, sin partículas, monitores y línea del muro planos; pasos del pie en gris con ✓ + hora solo del ciclo real guardado. Con `running.active` se anima solo el paso alcanzado. Con una operación abierta solo Echo (mesa EURUSD) la refleja (lado, R, P&L del payload; indicador fijo en el monitor). `?step=N`, `?agent=`, `?detail=` siguen funcionando. Nada genera números.
- **HUD**: NAV (con Balance), P&L realizado, P&L hoy, R total, Tasa de acierto, Caída máx., Pérdida diaria (estado en español); con 0 operaciones «sin operaciones aún». Muro de equity: NAV grande + Balance; nuevo muro «Estado del demo»: «Día N de 30», P&L / hoy, pérdida diaria, operaciones. Nuevo `ui/demo_clock.py` (`demo_day_from_epoch`: día 1 = fecha NY del epoch, sin tope; >30 ⇒ «Día 30 de 30 – completo»). Cabecera nueva: `balance`, `today_pnl`, `open_positions`, `closed_trades`, `daily_loss_text`.
- **Textos**: etiquetas en español (Revisor, Motor de conflictos, Motor de riesgo, Entrada / Salida, unidades, P&L, Tasa de acierto…), códigos del motor traducidos o humanizados (`code_text`), sin ids de run, «Operación #» solo para números de broker, XAUUSD «PAUSADO por el planificador». «datos reales» solo si la lectura de NAV o el último ciclo tiene < 15 min; si no «último ciclo <fecha hora> ET (antiguo)» o «Esperando el primer ciclo». Fuente PAPER se muestra como «Práctica interna».
- **Móvil / legibilidad**: textos del canvas ≥ 10 px (líneas del muro apiladas; en teléfono se omiten las que no caben, nunca recortadas), escena completa en 390×844 (sin zoom inicial), contraste del gris de pasos / pistas subido (#6f8583, ≥ 5:1 sobre #0a0a0b), tablas y etiquetas del panel ≥ 10 px.
- Tests `test_floor_view.py` (+15): filtro por epoch y espera, filas sin hora, ciclo en marcha (fresco / 20 min / previo al epoch / paso alcanzado), contador de días, cabecera con 0 operaciones, textos en español, Floor sin bucle de animación fuera de `running`, sin `%8`, sin `AI_FLOOR_` ni códigos crudos. `ruff check .` PASS. Sin deploy, sin cambios en Render. REAL OFF.

## 2026-10-22 — Alertas v2: email y Slack como el mockup aprobado (branch `feat/fx-sl-week-hold`, chunk 10)

- **Email** (`runtime/trade_alerts.py`): diseño del mockup «EJEMPLO»: título «EURUSD SHORT abierta · +0.0R» (R coloreado al cerrar), **banner isométrico del Floor** con «AI Trading Floor» en serif dorada (`runtime/assets/floor_banner.png`, 1044×290, 256 colores, 21 KB; generador `scripts/make_floor_banner.py`), tarjeta navy con borde y esquinas redondeadas, recuadro de resumen con **rejilla de 2 columnas con divisores** (Entrada | Riesgo, SL/TP | Sesión, + Resultado | Cierre), «Por qué:» en dorado, **sparkline de línea real** (`sparkline_png`: PNG matplotlib Agg con la API `Figure`, sin pyplot; <2 valores o fallo ⇒ sin gráfico), botón dorado ancho «Abrir el Floor» y pie «OANDA Demo · Día N de 30». Ambas imágenes van **inline por CID** en el mismo mensaje (nunca remotas): `trade_email` / `daily_email` devuelven `(asunto, texto, html, imágenes)`; `GmailEmailChannel.send_rendered(..., images=())` las añade como partes `multipart/related` inline. Sin banner ⇒ título serif de texto; sin gráfico ⇒ sin `<img>`. Sustituye la sparkline de barras en tabla (`bars_html` eliminado).
- **Slack**: título «AI Trading Floor» (header), divisor, línea del evento en negrita (`rich_text`, estructurado; nunca mrkdwn), 2–3 líneas `plain_text`, pie y botones neutros «Ver en el Floor» / «Cerrar operación» (solo URL). Barra lateral de color por dirección / resultado. Los eventos de sistema y el resumen diario usan el mismo formato. Miniatura opcional del Floor: `AI_FLOOR_ALERT_IMAGE_URL` (https público `.png`, sin credenciales / query / fragmento; vacío por defecto ⇒ sin imagen, porque Slack rechaza mensajes cuya imagen no puede descargar). `.env.example` documentado (vacío).
- `scripts/render_alert_samples.py`: salida por defecto `/workspace/plans/alert_samples_v2/`; vista previa Slack con tema oscuro; resuelve los `cid:` a ficheros; `--mockup IMAGEN` genera comparaciones lado a lado (mockup | nuevo) `*.compare.email.png` / `*.compare.slack.png`.
- **Codex r10d (2 MEDIUM, corregidos)**: (1) `floor_url` / `image_url` nunca lanzan con una URL malformada (`_https_parts`: `urlsplit` + puerto dentro de try; rechaza espacios / caracteres de control / `\\`) ⇒ un valor de env roto ya no tumba el resumen diario ni el email; (2) `notifications.send_slack`: si Slack responde 400 (mensaje rechazado, nada publicado; p. ej. no pudo descargar la miniatura) se reintenta UNA vez sin imágenes; otros errores nunca se reintentan (sin duplicados).
- Tests: `test_alert_redesign.py` actualizado (+3: miniatura opcional y URLs malformadas, reintento sin imagen, sparkline PNG / imágenes CID); `test_demo_gates_oanda.py`, `test_cloud_readiness.py` ignoran la línea de título. Suite completa OK y `ruff check .` PASS. Sin merge, sin deploy, sin cambios de env en Render. REAL OFF.

## 2026-10-22 — Correcciones de la revisión Codex r10c de las alertas (branch `feat/fx-sl-week-hold`, chunk 9)

- **M1 · Entrada solo con fill de OANDA**: `trade_alert_source.trade_alert` ya no usa la entrada planificada si falta `fill_price`; entrada, pips, R:R y riesgo (importe / %) ⇒ «sin datos». Test: `test_alert_redesign.py` (+1).
- **M2 · Slack y email independientes**: `broker_alert_sink_from_env` crea el sink con Slack (webhook válido) y/o Gmail; un webhook inválido solo apaga Slack. `BrokerAlertSink._deliver` intenta cada canal una vez sin depender del otro; contadores separados (`sent` / `failed` de Slack, `email_sent` / `email_failed`). Resumen diario (`SlackNotificationSink._deliver_daily_summary`): el email OANDA sale con configuración solo-Gmail y tras un fallo de Slack (el error de Slack se relanza después, el registro de entrega sigue reflejando Slack; el email tiene su propio log); sin ningún canal no se lee OANDA. `alert_daily_email.email_configured`. Tests: `test_alert_redesign.py` (+5).
- **M3 · Macro acotado al día de trading**: `latest_macro(env, start, end)` filtra `as_of` en [17:00, 17:00) NY del día reportado (ventana del resumen, si no derivada de `date_label`; sin ventana ⇒ sin línea macro). Un resumen atrasado nunca muestra el macro de un día posterior. Test: `test_alert_redesign.py` (+1).
- **L1 · URL del Floor**: se rechazan fragmento, `?` vacío, query y credenciales; la URL se reconstruye desde las partes (`<path>/?page=floor`). Test ampliado.
- **L2 · Texto no confiable sin mrkdwn**: las líneas y el contexto de los mensajes Block Kit son `plain_text` (sin menciones, enlaces ni formato `` ` `` `*` `_` `~`); el texto se muestra literal (ya sin `&amp;`). Los mensajes de texto plano de nivel superior siguen pasando por `slack_escape`. `scripts/render_alert_samples.py` actualizado. Tests: `test_alert_redesign.py`, `test_security_hardening.py`, `test_demo_gates_oanda.py` actualizados.
- Suite completa (`/workspace/venv-ui/bin/python -m unittest discover -q`) OK y `ruff check .` PASS. Sin push, sin cambios en Render. REAL OFF.

## 2026-10-22 — Correcciones de la revisión Codex r10b (branch `feat/fx-sl-week-hold`, chunk 8)

- **1 · Solo-OANDA también en Proceso / Historial** (commit propio): con `AI_FLOOR_RESULTS_SOURCE=OANDA_DEMO`, `ui/views/dashboard.hide_paper_results` (presentación; la DB no cambia) quita filas del ledger PAPER, eventos de journal de resultados PAPER (`ORDER_*`, `POSITION_OPENED/CLOSED`, `STOP_HIT`, `TARGET_HIT`, `DAILY_SUMMARY`) y claves de P&L / fill / salida (`net_pnl`, `exit_price`, `equity`…) en Historial, Errores, Proceso (`cycle_evidence`) y el feed del Floor. En Proceso, entrada / salida / resultado final salen de las filas OANDA del mismo run (`broker_demo_state.read_run_trades`, `mode=ro`) o «Sin datos»; etiquetas «Entrada/Salida en la demo OANDA». Tests: `test_results_source.py` (+5); allow-list de `test_broker_wiring.py`.
- **2 · Cierre manual: finalización atómica + outbox durable** (commit propio): `DemoStateStore.consume_flag` borra `manual_close_request` (con guarda de valor), añade el evento de finalización (`MANUAL_CLOSE` con `request_id` / `actor`, `MANUAL_CLOSE_FAILED`, `_NOT_OPEN`, `_REFUSED`, `_DRY_RUN`) y, para tipos con alerta, una fila `broker_demo_outbox` PENDING, todo en una transacción; también en la rama «ya cerrada» (cierre resuelto por reconcile). `BrokerDemoRouter._drain_outbox` (cada tick, antes de la solicitud) reclama PENDING ⇒ CLAIMED ⇒ SENT / FAILED; un CLAIMED de más de 10 min ⇒ UNKNOWN, nunca reenviado (misma regla que el outbox del resumen diario). Un crash entre el cierre y la finalización deja la solicitud ⇒ el siguiente tick (o el proceso reiniciado) emite el evento con su atribución. Tests: `test_manual_close.py` (+4: crash antes del commit, atomicidad, crash tras el commit ⇒ una sola alerta, claim caducado ⇒ UNKNOWN).
- **3 · Runbook del domingo: nunca ciclos solo-PAPER** (commit propio): regla del owner ⇒ con la decisión de enrutado (paso 0) se ponen juntos `AI_FLOOR_SCHEDULER=1`, `AI_FLOOR_CLOUD_RUNNER=1`, `AI_FLOOR_BROKER_DEMO_ROUTING=1`, `AI_FLOOR_RESULTS_SOURCE=OANDA_DEMO`, `AI_FLOOR_DEMO_EPOCH`, `AI_FLOOR_DEMO_START_EQUITY` (+ `AI_FLOOR_DAILY_LOSS_START_EQUITY` si aplica); sin ella scheduler/runner/enrutado se quedan en `0` (solo dashboard) y solo se pone `AI_FLOOR_RESULTS_SOURCE`. Verificado en código y documentado: `scheduler_enabled` entra en `RuntimeConfig.fingerprint()`, pero `experiment_resumable` lo fuerza a `True` (la env sola no lo rompe); `runtime.cloud.serve` solo arranca con ambos `1` (runner exige scheduler) o ambos `0` (`scheduler_not_started` en `infra_ready`); un ciclo manual con el scheduler en `0` graba un fingerprint distinto en `run_metadata` y bloquea `experiment_resumable`. Tabla de recuentos coherente (39 sin decisión; 40–42 con ella según `DEMO_EPOCH` / `DAILY_LOSS_START_EQUITY` previas). `docs/STATUS.md` actualizado. Test: `test_cloud_resume.py` (+1, fija esos hechos).
- **4 · «Por qué» en una sola frase** (commit propio): `trade_alerts.why_line(facts)` ya no concatena fragmentos truncados por agente («Estructura: …· Liquidez: …»); construye UNA frase con hechos estructurados del setup (`trade_alert_source.setup_facts`: `setups.evidence` del validador determinista del run ⇒ barrida de liquidez / niveles iguales 5M, ruptura o retroceso 15M con dirección, estructura 1H), p. ej. «Barrida de liquidez 5M + ruptura bajista 15M + estructura bajista 1H». `WHY_LIMIT` 90; si no cabe se quitan partes enteras (15M, luego 5M), nunca corte a mitad de palabra ni «…»; sin evidencia ⇒ «sin datos». La línea macro del resumen diario conserva su límite de 120 (`TEXT_LIMIT`). `scripts/render_alert_samples.py` actualizado y re-ejecutado (54 ficheros en `/workspace/plans/alert_samples/`, fuera del repo). Tests: `test_alert_redesign.py` (actualizados + 1).
- Suite completa (`/workspace/venv-ui/bin/python -m unittest discover -q`) OK y `ruff check .` PASS antes de cada commit. Sin push, sin cambios en Render. REAL OFF.

## 2026-10-22 — DEC-ALERTS-REDESIGN-1: alertas estilo Floor (Slack Block Kit + email oscuro), solo demo OANDA (branch `feat/fx-sl-week-hold`, chunk 7)

- Nuevo `runtime/trade_alerts.py` (constructores puros, sin I/O): `TradeAlert` (abierta / cerrada por TP, SL, salida por tiempo, tiempo máximo, manual, reversión…), `DailyAlert`, `system_slack_payload`. Slack: adjunto con barra de color (LONG verde / SHORT rojo; cerrada: ganadora verde, perdedora roja, breakeven gris), cabecera «🔴 EURUSD SHORT abierta · OANDA Demo», líneas «Entrada · SL (pips) · TP (1:2)», «Riesgo 0.5% ($500) · Sesión Nueva York», «Por qué: …» (resúmenes de Estructura / Liquidez / Macro, ≤120 caracteres, reparto por agente) y botones solo-URL «Ver en el Floor» / «Cerrar operación» (sin interactividad; el cierre se confirma en el Floor). Email: plantilla HTML oscura (tablas + CSS inline, apta para Gmail; sin SVG, `<style>`, scripts ni imágenes remotas): banner «AI Trading Floor» (serif dorada), título «EURUSD SHORT abierta · +0.0R», rejilla de 2 columnas, «Por qué», sparkline de barras en tabla, botón dorado «Abrir el Floor», pie «OANDA Demo · Día N de 30»; alternativa de texto plano. Valores ausentes ⇒ «sin datos»; pips solo en FX (nada inventado para metales).
- Nuevo `runtime/trade_alert_source.py` (solo lectura, nunca lanza): fila del router `broker_demo_trades` (`mode=ro`), NAV de la cuenta practice (riesgo % = |fill − SL original| × unidades / NAV), trades cerrados de OANDA (P&L realizado + financiación, R vía `demo_metrics.realized_r`; `SL_TP_OR_EXTERNAL` ⇒ TP/SL según el precio de cierre), contador de días del demo, caché de velas y los textos de los agentes del run (DB del experimento, `mode=ro`; nunca cifras PAPER). Enlace del Floor: `AI_FLOOR_PUBLIC_URL`, si no `RENDER_EXTERNAL_URL` (https sin credenciales; sin URL ⇒ sin botones). `ui/app.py`: `?page=floor` abre la página Floor.
- Wiring: `runtime/broker_alerts.py` (alertas del router OANDA): en producción ACCEPTED / CLOSED / CLOSED_AT_BROKER se envían con el nuevo formato desde el hilo trabajador (fallo ⇒ la línea anterior) y por email si Gmail está configurado (después de Slack, una vez; un fallo de email no reenvía Slack); `MANUAL_CLOSE` se pliega en el CLOSED; deduplicación por trade id. `GmailEmailChannel.send_rendered`. `runtime/notifications.py` (sink durable): **sin JSON**: resumen diario OANDA en Block Kit (+ línea Macro con el último resumen del agente macro, + email vía `runtime/alert_daily_email.py`), resumen PAPER en líneas «clave: valor», eventos de sistema en una línea compacta; `MACRO_HIGH_*` / `AI_REVIEW_*` ya no se envían (macro plegado en «Por qué» / resumen diario); eventos de trade PAPER no se envían en modo resultados OANDA. `runtime/alert_channels.py`: Slack de Fase 9 compacto (sin volcado de campos). `runtime/alert_dispatch.py`: alertas de trade PAPER ⇒ `OANDA_ONLY` (no enviadas) con `AI_FLOOR_RESULTS_SOURCE=OANDA_DEMO` o enrutado ON.
- `scripts/render_alert_samples.py`: escribe ejemplos HTML/JSON/TXT (+ PNG con playwright, wkhtmltoimage o Chrome headless) en `/workspace/plans/alert_samples/` (fuera del repo; los PNG no se commitean). Datos ficticios, URL example.com.
- Tests: nuevo `test_alert_redesign.py` (25: bloques, colores, textos, botones URL, escape, sin JSON, sin PAPER, email Gmail-safe, sparkline, fuente con DBs temporales y lectores falsos, sinks y dispatcher); actualizados a formato compacto `test_daily_summary.py`, `test_demo_gates_oanda.py`, `test_results_source.py`, `test_cloud_readiness.py`, `test_execution_observability.py`, `test_security_hardening.py`, `test_phase9_alerts.py`; allow-list de `test_broker_wiring.py` (`trade_alert_source.py`: imports perezosos de `demo_dashboard` / `oanda_readonly`, solo lectura). `.env.example`: `AI_FLOOR_PUBLIC_URL`. Sin push, sin cambios en Render. REAL OFF.

## 2026-10-22 — «Cerrar operación» en el Floor, modo solo-OANDA y runbook del domingo (branch `feat/fx-sl-week-hold`, chunk 6)

- **A · DEC-MANUAL-CLOSE-1** (commit propio): botón «Cerrar operación» del gestor de la operación / mesa de riesgo en la página Floor (`ui/views/floor_actions.py`; `floor_view.py` sigue sin importar `execution.*`). Dos clics; habilitado solo con sesión del owner por contraseña (`ui.auth.owner_authenticated`; loopback sin contraseña no cuenta), `AI_FLOOR_BROKER_DEMO_ROUTING=1`, cuenta de práctica (`operator_actions.practice_problem`: REAL False, proveedor `oanda`, cuenta `101-`, base REST practice), fila enrutada OPEN sin acción pendiente y sin cierre ya solicitado. `operator_actions.request_manual_close` guarda una sola `manual_close_request` (`DemoStateStore.set_flag_if_absent`: flag + evento `MANUAL_CLOSE_REQUESTED` en una transacción; `duplicate` / `already_pending`). El router (`_process_manual_close`, en cada `on_cycle` / `manage`) reconcilia y cierra con `_close` (misma ruta que el flatten de emergencia), motivo `MANUAL_CLOSE`, evento + alerta Slack `MANUAL_CLOSE`; rechazo definitivo ⇒ `MANUAL_CLOSE_FAILED` (alerta) y la solicitud se descarta; UNKNOWN ⇒ espera a la reconciliación (sin segundo cierre); dry-run ⇒ `MANUAL_CLOSE_DRY_RUN`. Las filas cerradas del demo llevan el `closed_reason` del router (`demo_metrics`), así el Floor muestra «Exit · cierre manual del owner». Tests: `test_manual_close.py` (21).
- **B · DEC-OANDA-ONLY-1** (commit propio): investigación ⇒ el scheduler ya pilota el router OANDA tras cada ciclo PAPER, pero el ciclo, el planner, Risk V1/V2, reservas, conflict engine y el fingerprint dependen del motor/ledger PAPER ⇒ PAPER se queda interno. Nueva clave `AI_FLOOR_RESULTS_SOURCE=OANDA_DEMO` (`execution/results_source.py`): dashboard (Resumen/Operaciones/Decisiones, Command Center OVERVIEW/POSITIONS/HISTORY, mesas del Floor de lujo), página Floor, contador «Día N de 30» y resumen diario de Slack solo con resultados OANDA, también con el enrutado OFF. Default = comportamiento actual; `RuntimeConfig` no la lee (fingerprint sin cambios, test). Tests: `test_results_source.py` (9); allow-list de `test_broker_wiring.py`; `.env.example`.
- **C**: runbook del domingo actualizado: `AI_FLOOR_SCHEDULER=1` (exacto: entra en el fingerprint), `AI_FLOOR_CLOUD_RUNNER=1` (ambos a `0` el 2026-10-22 para frenar el gasto de tokens de IA), `AI_FLOOR_BROKER_DEMO_ROUTING=1` (orden del owner; registrar la reanudación de DEC-DEMO-PAUSE-1), `AI_FLOOR_RESULTS_SOURCE=OANDA_DEMO`, `AI_FLOOR_DEMO_EPOCH` / `AI_FLOOR_DEMO_START_EQUITY` (/ `AI_FLOOR_DAILY_LOSS_START_EQUITY`); recuento 38 ⇒ 41/42 (39 sin enrutado); post-checks 4.4b/4.4c/4.14; rollback con «Cerrar operación» y apagado del gasto de IA.
- Suite completa (`/workspace/venv-oanda/bin/python -m unittest discover -p "test_*.py"`) OK y `ruff check .` PASS antes de cada commit. Sin push, sin cambios en Render. REAL OFF.

## 2026-10-22 — Runbook del reinicio del domingo 2026-10-25 (branch `feat/fx-sl-week-hold`, chunk 5)

- Nuevo `docs/runbooks/sunday_restart_2026-10-25.md`: requisito de decisión del owner para reanudar el enrutado (DEC-DEMO-PAUSE-1), cambios de env en Render por clave (solo con el enrutado: `AI_FLOOR_BROKER_DEMO_ROUTING=1`, `AI_FLOOR_DEMO_EPOCH`, `AI_FLOOR_DEMO_START_EQUITY`, y `AI_FLOOR_DAILY_LOSS_START_EQUITY` si el límite diario está ON; sin enrutado ninguno; nunca `V2_OPPOSITE_SETUP_POLICY` ni `AI_FLOOR_GIT_COMMIT`), deploy con `POST /deploys` + `commitId` tras el merge del owner, reinicio del reloj de 30 días (época nueva, archivado por API de backup sin borrar), pre-flight/post-checks (health, cabeceras, recuento de env, flags, REAL bloqueado, scheduler solo EURUSD, XAUUSD pausado, operaciones abiertas, trade 13 intacto, solo practice, latches, Slack, preflight cloud) y rollback. Sin secretos ni ids. Sin cambios en Render.

## 2026-10-22 — Merge de `origin/feat/floor-view` (PR #54) en `feat/fx-sl-week-hold` (chunk 4)

- Merge sin conflictos textuales (vista Floor de solo lectura: `ui/floor_payload.py`, `ui/floor_cache.py`, `ui/views/floor_view.py`, `ui/static/floor/floor.html`, `ui/app.py`, `docs/floor_view.md`, tests). Revisión semántica: la vista lee R:R planificado y motivos de cierre ya guardados (`es.close_reason_text`), por lo que muestra 2R para planes FX y los motivos nuevos (`TIME_EXIT_MAX_HOLD`, `EXIT_REVERSAL_IN_PROFIT`, `REVERSAL_IN_PROFIT`) con sus textos. Suite completa 2435 OK (41 skipped, 1 expected failure) y ruff PASS (una ejecución previa bajo carga dio un timeout de 30 s en `test_phase6_conflict_concurrency`; aislado y en la repetición completa: OK).

## 2026-10-22 — DEC-REVERSAL-1: reversión con setup opuesto en beneficio (branch `feat/fx-sl-week-hold`, chunk 3)

- Hallazgo: `V2_OPPOSITE_SETUP_POLICY` (DEC-14.1) default `BLOCK`, valores `BLOCK` / `STRUCTURE_CHANGE`; el router OANDA no tenía reversión. Cualquier valor ≠ BLOCK cambia el fingerprint ⇒ con la DB actual el preflight `experiment_resumable` impediría arrancar.
- `execution/broker_demo_router.py`: reversión del demo OANDA ON por defecto con el enrutado (`reversal_flag`, `AI_FLOOR_DEMO_REVERSAL=0` ⇒ OFF; log `REVERSAL_ON/OFF`). `_reversal_row`: un solo trade enrutado OPEN del símbolo, lado opuesto, sin acción pendiente, único trade del instrumento en el broker, en beneficio con cotización válida; si no ⇒ `position_already_open` (pérdida/cero: evento `REVERSAL_SKIPPED`). El cierre (`REVERSAL_IN_PROFIT`, client id `<cid>-rev`) se hace solo después de todos los gates de entrada; luego reconcile plano y envío; cierre no confirmado ⇒ `reversal_close_*`.
- PAPER: `runtime/config.py` `OPPOSITE_SETUP_POLICIES` + `REVERSE_IN_PROFIT`; `execution/opposite_policy.py` (`assess(..., policy=)`, versión `DEC_REVERSAL_1`, salida `EXIT_REVERSAL_IN_PROFIT`, pérdida/cero ⇒ `OPPOSITE_IN_LOSS_KEPT`); `runtime/service.py` usa la ruta de setup opuesto también con `REVERSE_IN_PROFIT`. Default sigue `BLOCK` (fingerprint sin cambios). `ui/i18n_es.py`: textos de salida.
- Tests: nuevo `test_reversal.py` (PAPER: beneficio LONG→SHORT y SHORT→LONG vía Risk V2, sin BOS, pérdida/cero ⇒ conservar, misma dirección, IA bloquea, rechazo de riesgo tras el cierre ⇒ plano, config/fingerprint; router: beneficio ⇒ cierre + nueva orden SHORT, pérdida/cero ⇒ conservar, misma dirección, emergencia ⇒ nada se cierra, OFF por env, REAL bloqueado). Sin cambios en Render. REAL OFF.

## 2026-10-22 — DEC-HOLD-WEEK-1: máximo una semana, viernes 16:45 NY (branch `feat/fx-sl-week-hold`, chunk 2)

- `execution/trade_duration.py` reescrito: `hold_boundary(opened_at)` = lo primero de `friday_flatten_after` (viernes 16:45 NY) y `add_trading_days(opened_at, MAX_HOLD_TRADING_DAYS)` (lun–vie NY, festivos incluidos, misma hora NY, DST correcto); `entries_blocked(at)` (vie 16:45 → dom 17:00 NY); fill dentro de esa ventana ⇒ frontera = el propio fill. `next_boundary` / `boundary_decision` / `order_cancel_boundary` usan la regla de la semana; Day-1 (< +0.5R / breakeven) solo con `AI_FLOOR_TIME_EXIT_DAY1=1` (default OFF). Eliminados `day2_close`, `adverse_structure`, `first_adverse_structure` (cierre y salida por estructura Day-2). Nuevos `CLOSE_MAX_HOLD`, `CANCEL_MAX_HOLD`; códigos antiguos conservados para filas históricas. Config: `MAX_HOLD_TRADING_DAYS=5`, `FRIDAY_FLATTEN_NY=16:45` (override opcional por env, inválido ⇒ default + warning).
- `runtime/service.py`: `_enforce_trade_duration` sin la rama de estructura (SL/TP hasta la frontera, precio = última vela 5m cerrada ≤ frontera o, para un fill tardío, la primera posterior); pase fuera de sesión sin el chequeo Day-2 de 15m; sin entrada nueva (ni ruta de setup opuesto) con PLAN_READY en la ventana del viernes ⇒ `FRIDAY_FLATTEN_WINDOW`.
- `execution/broker_demo_router.py`: `duration_action` con la misma regla (cierre al llegar a la frontera de la semana; Day-1 solo con el flag); entradas rechazadas `friday_close_window` desde el viernes 16:45 NY aunque el pre-flatten esté OFF. `execution/friday_close.py`: ventana por defecto del pre-flatten = 15 min (desde las 16:45 NY). `ui/i18n_es.py`: textos de `TIME_EXIT_MAX_HOLD` y viernes 16:45 ET.
- Tests: nuevo `test_hold_week.py` (DST primavera/otoño, viernes antes/en 16:45, fill tardío en la ventana ⇒ cierre inmediato, 5 días de trading con fines de semana y festivos, máx. días < 5, empate, ventana de entradas, router y PAPER); actualizados `test_trade_duration.py` (Day-1 con el flag ON, viernes a las 16:45, Day-2 retirado), `test_pending_order_time_cancel.py`, `test_broker_demo_router.py`, `test_broker_action_logs.py`, `test_ops_hardening.py` (ventana 15 min). REAL OFF; sin cambios de env obligatoria, Render ni fingerprint.

## 2026-10-22 — DEC-FX-SL-1: SL FX ajustado a 45–60 pips y TP fijo 2R (branch `feat/fx-sl-week-hold`, chunk 1)

- Nuevo `core/fx_policy.py` (config central): `FX_SL_MIN_PIPS=45`, `FX_SL_MAX_PIPS=60`, `FX_TP_RR=2.0` (override opcional por env `AI_FLOOR_FX_SL_MIN_PIPS` / `_MAX_PIPS` / `AI_FLOOR_FX_TP_RR`; inválido ⇒ defaults + warning), `is_fx` (par de dos divisas fiat; XAUUSD/índices no), `pip_size` (0.0001; JPY 0.01), `clamp_stop` (WIDENED / NARROWED / UNCHANGED).
- `core/rr_contract.py`: `POLICY_FX = "V2_FX_SL_CLAMP_2R"` (LIMITS exactamente 2R, FILL_LIMITS ≥ 1.5R), `FIXED_RR_POLICIES`. `core/risk_policy.py`: `RISK_POLICY_V2_FX` registrada (`V2_P5_RISK_1_FX_2R`, factor 6/5), `risk_policy_for(plan)`, `stamp_fx_order(order, plan)`.
- `agents/target_planner.py`: `plan_fixed_3r` y el nuevo `plan_fx_fixed_rr` comparten `_plan_fixed_rr` (mismo flujo y redondeo; el FX ajusta el SL y registra `structural_stop`, `structural_sl_pips`, `sl_clamp`). `floor/orchestrator.py`: FX ⇒ `plan_fx_fixed_rr` con V1 y V2_F3.
- Gates: `riesgo.evaluar_trade_plan` (plan FX ⇒ contrato FX), `ai/provider._rr_rejected`, `execution/risk_engine_v2.evaluate` (identidad del plan = la de la política), `execution/conflict_path.candidate`, `execution/risk_reservation` (PaperBroker con el R:R de la política), `execution/opposite_policy.execute` (política FX para un plan FX). `runtime/service.py`: las órdenes PAPER de un plan FX se sellan con la política FX. `execution/paper_broker.py` sin cambios (congelado).
- `replay/rex_oracle.py`: plan FX ⇒ `UNSUPPORTED_RR_POLICY`. `test_phase12_e2e.py` mantiene EURUSD en el planner V1 (cadena del oráculo V1); `test_phase8_p4b.py` admite solo los archivos etiquetados DEC-FX-SL-1.
- Tests: `test_fx_sl_clamp.py` (bajo el mínimo ⇒ ensanchado, sobre el máximo ⇒ estrechado, en rango sin cambio, TP = 2 × SL, LONG/SHORT, V1 y V2_F3, no-FX intacto, configurable incl. TP 2.5R en un intérprete nuevo, gates de riesgo/IA/Risk V2, suelo de fill 1.5R). Sin cambios de fingerprint, env obligatoria, Render ni flags. REAL OFF.

## 2026-10-19 — DEC-SUMMARY-DAY-1: correcciones de revisión Codex (branch `feat/summary-trading-day`)

- HIGH `runtime/demo_runner.py` `daily_summary`: cada pase (sink durable únicamente) entrega también los DAILY_SUMMARY persistidos que un crash dejó sin capturar (journal sin `notification_events`) o sin reclamar (sin fila en `notification_deliveries`). Un envío reclamado sin resultado durante más de `SUMMARY_CLAIM_GRACE = 15 min` (crash a mitad del envío) no se reenvía (Slack no deduplica): estado `UNKNOWN` y una sola línea `component=notifications event=DAILY_SUMMARY_UNKNOWN date=<fecha>`. `storage/database.py` sin cambios (módulo congelado por hash).
- MED `runtime/notifications.py`: NAV, Balance, P&L desde el inicio del demo y operaciones abiertas son la foto a la hora de envío y se rotulan «(a las HH:MM ET)»; «Día N de 30» se calcula a la hora de envío (`SlackNotificationSink(clock=...)`, por defecto ahora). Los agregados del día siguen en la ventana 17:00 → 17:00 NY de su fecha (catch-up de varios días correcto).
- MED `execution/demo_metrics.window_statistics` y `storage/daily_summary.wins_day`: si una operación incluida no tiene P&L, las ganadoras son desconocidas (`None`; Slack muestra «ganadoras: —»), nunca un recuento parcial.
- Tests: `test_daily_summary.py` (crash tras captura ⇒ enviado una vez en el siguiente pase; crash tras reclamo ⇒ no reenviado, `UNKNOWN` registrado una vez; `wins_day` None), `test_demo_gates_oanda.py` (catch-up de varios días con foto a la hora de envío, «ganadoras: —»). REAL OFF.

## 2026-10-19 — Dashboard: terminología profesional de trading (branch `feat/summary-trading-day`, orden del owner 22:39 ET)

- Revierte las frases en español simple de `e672c51` a términos estándar (como antes de esa reescritura): PnL (Realized / Unrealized / Net / Today PnL), Equity, Balance, NAV, Max drawdown, Win rate, Avg R (expectancy), R realized, Open positions, Closed trades, Daily loss limit, Setup, Side, Size, Entry / Fill / Exit, Stop loss (SL), Take profit (TP), R:R, Slippage, Exit reason. Español solo donde es neutral (navegación, estados del sistema, fechas). Se mantienen «AI Trading Floor» y «Día N de 30»; el texto Slack no cambia.
- Archivos: `ui/i18n_es.py` (etiquetas, columnas, estados LONG/SHORT/setup, exit reasons, tooltips, tarjeta Daily loss limit, frases de los KPI; se elimina `times_text`, solo usado por las frases), `ui/views/luxury.py` (KPI, curva, detalle de trade, slippage, demo OANDA; la celda R muestra «+0.40R»), `ui/views/control.py`, `ui/components/panels.py`, `ui/components/setup_chart.py`, `docs/ui_glosario_es.md`. Solo texto: sin cambios de lógica, datos ni cálculos.
- Tests con textos actualizados: `test_ui_redesign.py`, `test_dashboard_luxury.py`, `test_demo_from_zero.py`, `test_demo_ops_dashboard.py`. Lista antes → después: `/workspace/oanda-task/ui_terms_changes.md` (fuera del repo). REAL OFF.

## 2026-10-19 — DEC-SUMMARY-DAY-1: resumen diario por día de trading 17:00 → 17:00 NY (branch `feat/summary-trading-day`)

- `storage/daily_summary.py`: `trading_day(at)` (fecha NY del último 17:00 NY ≤ `at`, vía `daily_loss_limit.day_key`), `summary_day(at)` (salta sábado/domingo ⇒ el viernes), `pending_summary_days(last_sent, at)` (días lun–vie pendientes tras el último enviado, del más antiguo al más reciente, máx. `MAX_CATCH_UP = 5`; sin registro ⇒ solo el último; reloj atrasado ⇒ ninguno), `summary_window(day)` ⇒ `(date_ny, start_utc, end_utc, trading_day_key)` = [día anterior 17:00, `day` 17:00) NY (23 h / 25 h con DST). `build_daily_summary(store, at, day=None)` agrega runs/órdenes/posiciones/cerradas/eventos sobre esa ventana; nuevos campos `trading_day_key`, `window_start_utc`, `wins_day`, `avg_r_day`, `avg_r_day_reason` (R como en el dashboard).
- `runtime/demo_runner.py` `daily_summary`: persiste y notifica cada día pendiente una vez (journal `daily:<fecha>` + estado `daily_summary_date`); devuelve True si persistió alguno.
- `runtime/notifications.py`: el texto OANDA añade «Día de trading: <fecha> (17:00 a 17:00 ET)» y calcula «P&L del día de trading», «Operaciones cerradas en el día (ganadoras)» y «R medio del día» sobre la misma ventana (`execution/demo_metrics.window_statistics`; cierre sin hora ⇒ «sin datos»). Se mantienen NAV, Balance, P&L desde el inicio, abiertas y los logs `DAILY_SUMMARY_SENT/FAILED`; con enrutado ON nunca cifras PAPER.
- Compatibilidad: la clave anterior (fecha NY cuyo 17:00 ya pasó) coincide con la nueva para lun–vie ⇒ sin reenvío al desplegar.
- Tests: `test_daily_summary.py` (ventana a través de 17:00 y medianoche UTC, fin de semana, DST, catch-up tras reinicio), `test_demo_gates_oanda.py` (cifras OANDA de la ventana). Sin env vars ni flags. REAL OFF.

## 2026-10-19 — Ops: holgura del watchdog, logs del router, dashboard demo, latches, resumen diario (branch `feat/ops-diag-fixes`)

- DEC-WATCHDOG-2 (`runtime/cloud.py`, `runtime/cloud_runner.py`, `runtime/scheduler.py`): `WATCHDOG_STALE_SECONDS = 300` (antes 120; default de `scheduler_health_detail`/`scheduler_healthy`, gracia de arranque y comprobación de `serve()`, cada `WATCHDOG_CHECK_SECONDS = 30`), `STALL_DUMP_SECONDS = 240` (antes 100), `SLOW_TICK_SECONDS = 90` sin cambios. Heartbeat de progreso tras cada ciclo de símbolo completado (best-effort, `PROGRESS_HEARTBEAT_FAILED`); sin hilo de heartbeat en segundo plano: un ciclo colgado sigue disparando el watchdog. Ruta del tick revisada: todas las llamadas de red ya tienen timeout ⇒ sin cambios.
- `execution/broker_demo_router.py`: cada evento CLOSED / CLOSE_UNKNOWN / CLOSE_FAILED / CLOSE_REJECTED / CLOSED_AT_BROKER / BREAKEVEN / BREAKEVEN_UNKNOWN / BREAKEVEN_REJECTED / BREAKEVEN_BLOCKED emite además una línea `component=broker_demo event=<EVENT> trade_id=<nº trade broker> reason=<motivo>` (INFO éxito, WARNING resto; tokens saneados). Todas las rutas de cierre (gestión, pérdida diaria/drawdown, viernes, emergencia) pasan por `_close`. El detalle persistido de los eventos no cambia.
- Dashboard demo (`execution/demo_metrics.py`, `execution/demo_dashboard.py`, `ui/views/luxury.py`, `ui/views/experiment.py`, `ui/i18n_es.py`): tarjeta «Límite de pérdida diaria» en el Resumen (estado OK / ACTIVADO latcheado / aún sin evaluar / no activado / sin datos, pérdida de hoy realizada + abierta = NAV OANDA − NAV de inicio del día − transferencias, % usado del límite, NAV de inicio, freno de drawdown 5 %) leída en `mode=ro` de `broker_demo_flags`; R por operación enrutada con «—» (tooltip con el motivo) si falta el stop inicial; «Día N de 30» en el Resumen, experimento y Slack (día 1 = fecha NY de la primera operación enrutada, fines de semana incluidos; > 30 ⇒ «Día 30 de 30 – completo»; `demo_progress` devuelve el día sin tope). `demo_epoch.py` sin cambios.
- DEC-LATCH-PERSIST-1: los latches de pérdida diaria / drawdown y la E0 ya persistían en `broker_demo_flags` (clave = día de trading NY 17:00); nuevos tests de reinicio de proceso real (`test_latch_persist.py`). Sin cambios de código.
- Resumen diario Slack (`runtime/notifications.py`): verificado el cableado de producción (`cloud_runner` llama `runner.daily_summary` tras cada tick; una vez por fecha UTC ⇒ ~20:00 ET en verano / 19:00 ET en invierno, una por día NY; con enrutado ON el texto es del demo OANDA). Nuevo: línea `component=notifications event=DAILY_SUMMARY_SENT source=OANDA_DEMO|PAPER date=<fecha UTC>` (y `DAILY_SUMMARY_FAILED … error_type=<código>`; nunca la URL del webhook) y línea «Balance» en el texto OANDA.
- Correcciones de revisión (Codex): (1) resumen diario por fecha NY: `storage/daily_summary.summary_window` — clave y dedupe = fecha calendario NY cuyo cierre 17:00 America/New_York ya pasó (primer tick a/tras las 17:00 ET; antes ⇒ la fecha NY anterior), agregación sobre [00:00, 24:00) NY de esa fecha (DST correcto), campos `date_ny` / `close_at_utc` (sustituyen `date_utc`); el texto OANDA se lee a `close_at_utc` (P&L de hoy (ET) = esa fecha NY); dedupe persistido sin cambios (journal `daily:<fecha>`). Las filas PAPER entre 17:00 y 24:00 NY quedan fuera del envío de esa fecha. (2) `_log_action` solo registra códigos de motivo permitidos (cierres de duración, SL_TP, DAILY_LOSS, DRAWDOWN, FRIDAY_PREFLATTEN, EMERGENCY_*, errores Broker*); `EMERGENCY:<texto>` ⇒ `EMERGENCY`, el resto ⇒ `OTHER`. (3) `daily_loss_view`: HALT de hoy ⇒ TRIGGERED; si no, E0 inválida/≤0 o sin transferencias/NAV ⇒ `NO_DATA` (antes OK).
- Tests: nuevos `test_broker_action_logs.py`, `test_latch_persist.py`, `test_demo_ops_dashboard.py`; ampliados `test_watchdog_diagnostics.py`, `test_demo_gates_oanda.py`. Sin cambios de env/flags en Render, fingerprint, preflight ni scope de catch-up. REAL OFF.

## 2026-10-19 — DEC-XAU-OFF-1: XAUUSD pausado en el motor PAPER por código (branch `feat/pause-xauusd`)

- Nuevo `runtime/symbol_pause.py`: `PAUSED_SYMBOLS = frozenset({"XAUUSD"})`, `is_paused`, `EXIT_REASON = "SYMBOL_PAUSED"`, log único por proceso `component=scheduler event=SYMBOL_PAUSED symbol=XAUUSD`. Sin env var: `RuntimeConfig`, fingerprint, preflight (local y cloud), scope de catch-up, env vars y flags sin cambios.
- `runtime/scheduler.py`: los símbolos pausados nunca ejecutan ciclo; en sesión, antes de los ciclos, llama `close_paused_symbols(slot)` (nunca lanza al scheduler; respeta el halt gate). Fuera de sesión lo hace el pase `manage_trade_duration`.
- `runtime/service.py`: `_run_cycle` devuelve `SYMBOL_PAUSED` sin claim ni escritura; `close_paused_symbols(at)` / `_close_paused(symbol, slot)`: cancela las órdenes PENDING (evento `ORDER_CANCELLED` `{"reason": "SYMBOL_PAUSED"}`) y cierra la posición abierta con `PaperBroker.close_market(..., exit_reason="SYMBOL_PAUSED", decision_run_id=<run de apertura>)` vía `_guarded_paper_write` (CAS), al cierre de la última vela 5m cerrada (`td.price_bar` sobre el snapshot normal / evidencia), tras la gestión SL/TP hasta el slot por la misma ruta de catch-up que trade duration (un stop/target anterior gana). Evento `SYMBOL_PAUSED_EXIT` + el `POSITION_CLOSED` normal (notificado). Sin snapshot / sin vela / STALE / error ⇒ warning y reintento en el siguiente tick. Idempotente; respeta `paper_enabled` y el halt gate; nunca toca el router OANDA. `manage_trade_duration` aplica lo mismo a los pausados en vez de la regla de duración.
- `runtime/demo_runner.py`: `close_paused_symbols` captura y entrega las notificaciones (como `manage_trade_duration`); `run_once` trata `SYMBOL_PAUSED` como `HALT_REFUSED` (sin run).
- `ui/i18n_es.py`: texto para el motivo de cierre `SYMBOL_PAUSED`.
- Tests: nuevo `test_pause_xauusd.py`. Los tests existentes que ejecutan ciclos XAUUSD (54 módulos) parchean `runtime.symbol_pause.PAUSED_SYMBOLS` a vacío en `setUpModule` (y en sus procesos hijo); sin otros cambios de aserciones.
- Suite completa: 2328 tests OK (41 skipped, 1 expected failure); `ruff check .` limpio. (Una primera corrida baseline en `fa690f1` dio 40 fallos transitorios en tests de procesos hijo/señales reales; re-ejecutados en `fa690f1` pasan.) REAL OFF.

## 2026-10-19 — DEC-DEMO-GATE-1: gate de drawdown y resumen diario con el demo OANDA (branch `feat/demo-gates-oanda`)

- `execution/demo_epoch.py`: `DEFAULT_DEMO_START_EQUITY = Decimal("99999.977")` (NAV practice en el inicio del demo) y `demo_start_equity(env)` con override `AI_FLOOR_DEMO_START_EQUITY` (decimal positivo; inválido ⇒ default; nunca lanza).
- `execution/risk_engine_v2.evaluate`: keyword opcional `drawdown_basis` (`{"source": "OANDA_DEMO", "current", "starting"}` o `{"source", "error"}`). None ⇒ idéntico. Con base: el gate 4 usa current/starting de la base (misma fracción 5 %, mismo `ACCOUNT_DRAWDOWN_LIMIT`) y registra `drawdown_source`/`drawdown_current_equity`/`drawdown_starting_equity`; base con error o inválida ⇒ `ACCOUNT_DRAWDOWN_UNAVAILABLE` (+ `drawdown_error`). Gates 3/5 (sizing) siguen con la cuenta PAPER.
- Plumbing: `execution/risk_reservation.py` está congelado desde P3 (`test_phase8_p4b`) y los llamadores de `submit_plan` están fijados (`test_safety_invariants`), así que la base llega a `evaluate` mediante `risk_engine_v2.drawdown_basis_scope` (context variable, por hilo/tarea, se restablece al salir; un keyword explícito gana). `execution/opposite_policy.execute(..., drawdown_basis=None)` envuelve la llamada intacta a `prepare_reservation`. En el runtime, Risk V2 solo se alcanza por esta ruta (STRUCTURE_CHANGE); la ruta V1 `run_floor`/`submit_plan` no tiene gate de drawdown y no cambia.
- `execution/broker_demo_router.BrokerDemoRouter.drawdown_basis()`: un `get_balance()` de solo lectura (timeouts del cliente) vs `demo_start_equity(env)`; nunca lanza (dict de error), nunca envía/modifica/cierra órdenes; log INFO `component=broker_demo event=PAPER_GATE_BASIS source=OANDA_DEMO drawdown_pct=<x.xx|NA> status=ok|error` (sin importes ni ids).
- `runtime/service.py`: con `broker_router` presente calcula la base una vez por ciclo antes de la etapa PAPER y la pasa a `opposite_policy.execute`; un router que lanza ⇒ base de error (fail-closed). Sin router: la llamada no cambia.
- `runtime/notifications.py`: con enrutado ON, el texto Slack de `DAILY_SUMMARY` es el resumen del demo OANDA (cabecera `AI Market System OANDA DEMO DAILY_SUMMARY`, «Día N de 30», NAV, P&L desde el inicio, cerradas/ganadoras, R medio, P&L de hoy ET, abiertas) vía `demo_dashboard.demo_snapshot/demo_progress` (import perezoso y protegido); fallo ⇒ «OANDA demo: sin datos». El payload persistido del journal no cambia. OFF ⇒ texto idéntico.
- Tests: nuevo `test_demo_gates_oanda.py`; `test_broker_wiring.py` registra el import perezoso de `execution.demo_dashboard` en `runtime/notifications.py`. Sin cambios en valores de política, fingerprint, experimento/freeze, órdenes del router, env vars de producción ni flags. REAL OFF.

## 2026-10-19 — Fixes revisión Codex de `feat/demo-from-zero`

- P1 `runtime/cloud.py` archivo pre-demo: backup por pasos (`ARCHIVE_STEP_PAGES`) con plazo total de 20 s (`ARCHIVE_DEADLINE_SECONDS`, reloj inyectable) y busy timeout de 1 s; al vencer se aborta, se borra solo el temp y se registra `PRE_DEMO_ARCHIVE_SKIPPED reason=timeout`. La fuente nunca se toca.
- P2 `ui/views/luxury.py` `demo_api()`: lee `AI_FLOOR_BROKER_DEMO_ROUTING` por su cuenta; enrutado ON + módulo demo no importable ⇒ pantallas demo con «sin datos» y filtro de Decisions con el inicio por defecto (constante inline), nunca PAPER. `experiment.py`: «Demo OANDA: sin datos».
- P2 `execution/oanda_readonly.py`: plazo total de 8 s para CLOSED+OPEN (+ 4 s del summary ⇒ ≤ 12 s), timeout de cada GET acotado al tiempo restante ⇒ `{"error": "deadline"}`; tope de páginas agotado antes del inicio ⇒ `{"error": "incomplete"}` (nunca totales parciales). `CachedDemoTrades` ya no retiene el lock durante la red: otras sesiones reciben el valor previo (stale) mientras una refresca. `demo_snapshot` expone `trades_error`; el dashboard muestra «sin datos (totales incompletos…)» / «sin datos (OANDA tardó demasiado…)».
- P2 tests: los tests de `serve()` (`test_security_audit.CloudServeTests`, `test_watchdog_diagnostics`) mockean el archivo; test guardián que ejecuta las suites de `serve()` y verifica que no se crea `data/runtime/archive` ni se archiva una DB del repo.

## 2026-10-19 — Demo OANDA «desde cero» en el dashboard; archivo del PAPER previo (branch `feat/demo-from-zero`)

- Nuevo `execution/demo_epoch.py`: inicio del demo `2026-10-18T22:25:00Z` (deploy que encendió el enrutado; override `AI_FLOOR_DEMO_EPOCH` ISO 8601 con offset, inválido/naive ⇒ default) e `is_demo_trade` (`aif-<run_id>`; excluye la orden manual `aif-test-*`).
- `execution/oanda_readonly.py`: segundo GET de solo lectura `get_trades(state)` (`/v3/accounts/{id}/trades?state=OPEN|CLOSED&count=500`, páginas `beforeID` hasta pasar el inicio o fin, tope 10 páginas), campos seguros `TRADE_FIELDS` (sin id de cuenta ni token), `cached_demo_trades` (solo practice, TTL 10 s, nunca lanza ⇒ None). El transporte por defecto solo admite esa ruta de lista con claves de query permitidas.
- Nuevo `execution/demo_metrics.py` (puro): `demo_statistics` (mismas claves que `EMPTY_STATS`; P&L = realizedPL + financing, hoy en ET, drawdown sobre realizado acumulado, R con `initial_stop`/`stop` y fill/entrada de `broker_demo_trades`), `demo_capital`, `demo_day`, `load_risk_rows` (`mode=ro`). Sin operaciones ⇒ ceros.
- Nuevo `execution/demo_dashboard.py`: única entrada (perezosa y protegida) de Overview/Trades/Decisions/experimento. Con `AI_FLOOR_BROKER_DEMO_ROUTING=1`: KPIs, curva y posiciones solo del demo OANDA («Demo OANDA (práctica) · desde 18 oct 2026 18:25 ET», nota de PAPER archivado); fallo de lectura ⇒ «sin datos», nunca números PAPER; Trades = operaciones OANDA del demo; Decisions = solo `as_of >= inicio`; experimento «Demo OANDA: Día N de 30» desde la primera operación enrutada. Enrutado OFF ⇒ pantallas idénticas (verificado byte a byte contra `main` en el fixture).
- `runtime/cloud.py` `serve()`: copia única, best-effort, de la DB de trading a `<dir>/archive/<stem>_pre_demo_20261018.db` (API backup desde fuente `mode=ro`, temp + `os.replace`, solo si falta el destino, existe la fuente, cabeceras SQLite/WAL válidas y espacio ≥ 2×tamaño + 64 MiB). Log `component=archive event=PRE_DEMO_ARCHIVED bytes=N` / `PRE_DEMO_ARCHIVE_SKIPPED reason=…`. Nunca borra ni lanza; preflight sin cambios.
- Tests: nuevo `test_demo_from_zero.py`; ajustados `test_oanda_readonly.py` (método `get_trades` permitido, sigue prohibido `/trades/`, `/orders`, `/close`, verbos de escritura) y `test_broker_wiring.py` (`execution.demo_dashboard` registrado como módulo vigilado, permitido solo de forma perezosa en `luxury.py`/`experiment.py`). Sin cambios en motor/DB PAPER, experimento/freeze/fingerprint, riesgo, órdenes del router, env vars ni `render.yaml`. REAL OFF.

## 2026-10-18 — Diagnóstico de bloqueos del watchdog/runner cloud (branch `fix/watchdog-diagnostics`)

- `runtime/cloud.py`: nuevo `scheduler_health_detail()` (`healthy`, `scheduler`, `heartbeat_age_seconds`, `error_type`); `scheduler_healthy()` delega con la misma firma y semántica. El watchdog de `serve()` reintenta hasta 3 veces (2 s) solo si la DB no se pudo leer; un heartbeat legible pero viejo o `scheduler != RUNNING` falla de inmediato. Antes de lanzar registra `component=watchdog event=SCHEDULER_STALE` (sin rutas ni secretos) por stdout.
- `runtime/cloud_runner.py`: `faulthandler.dump_traceback_later(100 s)` armado alrededor de cada `tick()` + `daily_summary` y cancelado en `finally`; `component=runner event=SLOW_TICK` (WARNING) si el tick supera 90 s. Los diagnósticos nunca lanzan; cadencia sin cambios.
- Tests: nuevo `test_watchdog_diagnostics.py`. Sin cambios de env vars, flags, execution/, ui/ ni broker.

## 2026-10-17 — BORRADOR: fixes revisión Codex ronda 3 del router demo OANDA (branch `wip/oanda-adapter`)

- `emergency_close_all` respeta dry-run: solo eventos `DRY_RUN` de vista previa, ningún PUT/POST (HIGH).
- Acción UNKNOWN (cierre/breakeven) ya no se libera porque el trade siga abierto: solo con evidencia (trade ausente / SL del broker en la entrada a 5 decimales); mientras, `blocked_reason="unresolved_action"` y sin reintentos hasta `clear_unresolved(actor, motivo)` (MED).
- Gestión de duración: toda acción exige cotización válida y `tradeable is True`; si no, nada ese tick, se reintenta y se registra `MANAGE_SKIPPED` una vez por tick (MED).
- Tests nuevos/ajustados en `test_broker_demo_router.py`; `docs/oanda_adapter.md` actualizado. Sin commit.

## 2026-10-17 — BORRADOR / flag OFF: enrutado demo OANDA practice, script de orden de prueba, vista Demo/Real (branch `wip/oanda-adapter`)

- Nuevo `execution/broker_demo_router.py` (`router_from_env` ⇒ `None` salvo `AI_FLOOR_BROKER_DEMO_ROUTING=1` exacto): deriva su env (demo ON, provider oanda, sin mutar `os.environ`), enciende `broker_demo` solo en la primera construcción (auditado `router_from_env`/`routing_flag`), solo EURUSD con `eligible` + Risk APPROVED, idempotente por `aif-<run_id>`, intent write-ahead, UNKNOWN bloquea hasta conciliar, una posición neta, sizing NAV×risk_fraction (tope 1%, `AI_FLOOR_BROKER_DEMO_MAX_UNITS`), dry-run opt-in (`AI_FLOOR_BROKER_DEMO_DRY_RUN=1`), regla de duración vía `trade_duration.py`, drift, `emergency_close_all`. Estado en `execution/broker_demo_state.py` (tablas propias en `broker_state.db`).
- `runtime/service.py`: hooks mínimos y protegidos (`broker_router=_AUTO`, `on_cycle` tras el registro del ciclo, `manage` al inicio de `manage_trade_duration`); con el flag OFF no se importa nada y paper es idéntico.
- `execution/oanda_broker.py`: lecturas públicas `open_trades()`, `get_quote()`, `trade_id_for_client()` y `openTime` en `OpenTrade`.
- Nuevo `execution/oanda_readonly.py` (solo `GET /v3/accounts/{id}/summary`, practice/live, tokens aislados) y pantalla Control: chip de enrutado, vista Demo | Real (Real solo lectura, operar bloqueado) con auto-refresco, sección «Historial (baseline)» vacía.
- Nuevo `scripts/oanda_first_test_order.py` (dry-run por defecto; envío solo con `--send --confirm I-APPROVE-PRACTICE-TEST-ORDER` + guardas; máx. 100 unidades). **No se ejecutó; ninguna orden colocada.**
- Tests: nuevos `test_broker_demo_router.py`, `test_oanda_readonly.py`, `test_oanda_first_test_order.py`, clases nuevas en `test_ui_redesign.py`; actualizados `test_broker_wiring.py` (import perezoso permitido en service.py/control.py), `test_safety_invariants.py` (`SUBMIT_PLAN_CALLERS` + router y script), bloqueo de red del saldo en `test_phase10_dashboard.py`/`test_dashboard_luxury.py`. Docs: `docs/oanda_adapter.md`, `.env.example` (solo nombres). REAL OFF, NAS100/XAUUSD nunca enrutados, `render.yaml` intacto.

## 2026-10-17 — BORRADOR / NO ACTIVADO: adaptador OANDA v20 PRACTICE, solo EURUSD (branch `wip/oanda-adapter`)

- Nuevos módulos sin cablear: `execution/oanda_client.py` (host `api-fxpractice.oanda.com/v3` fijo, live/http/userinfo/puerto/punto final rechazados, sin redirecciones, token/cuenta redactados, 429 y 5xx de lectura con backoff acotado, trading nunca reintentado) y `execution/oanda_broker.py` (`OandaBroker`, `size_units`, `client_extension_id`, `reconcile`, `unsupported_open_trades`). Ver `docs/oanda_adapter.md`.
- Compuerta previa de solo lectura (idempotencia por `@clientId`, sin hedging/netting, `tradeable`); timeout/5xx en POST ⇒ una lectura de conciliación y `UNKNOWN` si no se prueba, nunca re-post.
- `broker_config`: `AI_FLOOR_BROKER_DEMO_PROVIDER` (`dxtrade` por defecto | `oanda`); `read_control_snapshot()` añade `provider` (etiqueta DXtrade por defecto sin cambios). `.env.example` solo nombres.
- Revisión Codex (mismo día): latch en memoria de client ids con resultado `UNKNOWN` (`unresolved_client_ids()`; reintento ⇒ solo lectura `@clientId`, `previous_submission_unresolved`, nunca segundo POST); re-chequeo de interruptor/emergencia justo antes del POST/PUT; `RLock` por instancia en `submit_plan`/`modify_stop`/`close_market` (propiedad exclusiva de la cuenta, un proceso); evidencia de éxito validada (`malformed_fill_evidence`, `malformed_stop_evidence`); `tradeable` debe ser booleano (`pricing_malformed`).
- Tests: nuevos `test_broker_oanda_client.py`, `test_broker_oanda.py`; `test_broker_registry.py` (clave `provider`) y `test_broker_wiring.py` (módulos OANDA, `OANDA_` fuera de `render.yaml`). Sin red; REAL OFF; nada importado por runtime/floor/ui.

## 2026-10-15 — BORRADOR / NO ACTIVADO: esqueleto inactivo de broker (branch `wip/broker-structure`)

- Nuevos módulos aditivos, sin cablear: `execution/broker_port.py`, `paper_broker_adapter.py`, `dxtrade_client.py`, `dxtrade_broker.py`, `broker_config.py`, `account_registry.py` (DB propia `broker_state.db`, interruptores OFF por defecto, emergency stop, `read_control_snapshot()`). Ver `docs/broker_skeleton.md`.
- Ningún módulo de runtime/floor/ui/entrypoints los importa; `PaperBroker`, `render.yaml` y `docs/STATUS.md` intactos; `.env.example` solo con nombres. REAL OFF (`AI_FLOOR_BROKER_REAL_ENABLED` se ignora), NAS100 bloqueado, sin red en tests.
- Tests: `test_broker_paper_adapter.py`, `test_broker_dxtrade.py`, `test_broker_registry.py`, `test_broker_wiring.py`. `test_safety_invariants.py`: `SUBMIT_PLAN_CALLERS` incluye el adaptador (solo reenvía el floor report a `PaperBroker.submit_plan`).

## 2026-10-15 — Dashboard: tema claro, español simple, R realizada y vista Control (branch `wip/ui-redesign`)

- Solo visualización (`ui/`, `.streamlit/config.toml`): tema claro (`ui/static/theme.css` reemplaza `luxury.css`; fuentes del sistema, sin descargas), tarjetas grandes con frases simples y tooltip «¿Qué significa?», todo el texto de interfaz en español centralizado en `ui/i18n_es.py` (glosario: `docs/ui_glosario_es.md`). Valores guardados sin traducir (mapeo de presentación, original como tooltip).
- Arreglo R realizada (`ui/views/luxury.py`): stop original = `initial_stop` o, si el stop nunca se movió (`duration_stage` vacío), `stop` (igual que `execution/trade_duration.py`); razón en español si faltan datos («sin datos del stop original»). Aplica a la tabla de operaciones y al promedio R.
- Detalle de operación con plan (entrada/stop/meta) y diferencia entrada planeada vs fill (pips solo en EURUSD).
- Nueva vista «Control» (`ui/views/control.py`): solo lectura, interruptores y PARADA DE EMERGENCIA deshabilitados; lee `execution.account_registry.read_control_snapshot()` si existe, si no todo apagado.
- `build_setup_figure` (compartido con el PNG del correo) sin cambios; el dashboard aplica `light_setup_figure`.
- Tests: nuevo `test_ui_redesign.py`; actualizados asserts de textos/estilos viejos en `test_dashboard_luxury.py`, `test_phase10_dashboard.py`, `test_dashboard_readability.py`, `test_dashboard_mobile.py`, `test_security_hardening.py`. Sin cambios de runtime/estrategia/riesgo; REAL OFF, NAS100 bloqueado.

## 2026-10-14 — Evidence Store observe-only con catch-up OFF (branch `v2/evidence-observe-only`)

- `runtime/service.py`: con `AI_FLOOR_V2_POSITION_CATCH_UP=0` y `AI_FLOOR_MARKET_EVIDENCE_PATH` definido, cada ciclo encola (el más reciente por símbolo) su snapshot y `Scheduler.tick` lo escribe en `market_evidence.db` con `flush_evidence_observations` DESPUÉS de todos los ciclos del tick (trading, salidas, alertas). Acotado: store de vida corta con timeouts SQLite de 0,5 s, todas las velas en una sola transacción (`EvidenceStore.batch`), presupuesto de 2 s (no empieza más velas; lo hecho se confirma) e interrupción SQLite 0,5 s después. Ninguna escritura en la DB de trading (sin journal ni estado `evidence_observe`): cualquier Exception (MemoryError incluida) = solo WARNING en log. Nunca se lee en OFF; ON y `_observe_evidence` (P1-B) sin cambios. (Revisión Codex 2026-10-14, MEDIUM 1.)
- `storage/evidence_store.py`: `timeout` / `interrupt` opcionales en el constructor y `batch(expired)`; el store sigue sin leer reloj (predicados del llamador). Valores por defecto sin cambios.
- `runtime/config.py`: sin cambios (`catch_up_scope_checks` corta en la primera vela faltante, como antes; revisión Codex, MEDIUM 2).
- Nuevo CLI READ-ONLY `python -m replay.evidence_readiness` (ambas DB `mode=ro`, mismo criterio que el preflight): vela más reciente, velas faltantes desde el watermark de cada posición OPEN (conteo aritmético, máx. 50 listadas, consultas limitadas a la ventana), anomalías GAP/LATE (máx. 50) y READY/NOT_READY; una ventana > 14 días = NOT_READY sin enumerar.
- Sesiones: fuera de LONDON/NEW_YORK no hay ciclo ni fetch; el snapshot (500 velas 5m) rellena la noche y el fin de semana en el primer ciclo en sesión. Riesgo: el check es estricto 24/7 (fin de semana / pausa diaria de XAUUSD dentro de la ventana de una posición = NOT_READY); no se debilita.
- Tests: `test_evidence_observe_off.py` (24: diferido tras el tick, cola acotada, presupuesto, lock, MemoryError, halt, batch, CLI acotado); `test_runtime_catch_up` / `test_runtime_pending_gate` actualizados (OFF con ruta escribe evidencia solo en el flush, nunca la lee). REAL OFF, NAS100 bloqueado, sin Render ni push.

## 2026-10-14 — Fase 13 iniciada (docs-only)

- Fase 13 (demo PAPER 30 días) iniciada 2026-10-14 08:29 ET bajo DEC-13.1 (opción B: DB actual, sin DB nueva/sealed genesis; catch-up 0; macro fxmacrodata).
- Actualizados `docs/STATUS.md` (main `1c9118c`, merge PR #41; baseline DEC-8.20 dejado de lado por DEC-13.1), `docs/phases/phase-13.md` y el estado de `docs/phases/phase-13-runbook.md`.
- Solo documentación: sin cambios de env, runtime ni deploy. REAL OFF, NAS100 bloqueado.

## 2026-10-13 — Repo cleanup (organizational only)

- Owner-assigned task on `v2/repo-cleanup`; draft PR only, no merge/Render/env/runtime/economics change. REAL execution OFF, NAS100 blocked (unchanged).
- Deleted unused files: `PROGRESO.md` (empty), `runtime/provider.py`, `runtime/certify_finnhub.py`, `runtime/certify_official_macro.py` (no imports/refs).
- `git mv` of the 40 historical root docs (`AUDIT_*`, `V2_PHASE*`, `*_SPEC`, `V1_POSTMORTEM`, `EXPERIMENT_FREEZE`, etc.) into `docs/archive/`; root keeps `AGENTS.md`, `CLAUDE.md`, `CHANGELOG_AGENT.md`. Updated references in AGENTS.md, docs/decisions.md, docs/phases/phase-06/08, pyproject.toml, runtime/system_health.py docstring, test_phase7 docstring and two relative links. Older entries below keep their original root paths.
- Added `test_repo_cleanup.py` (deleted files absent, root doc set, archive present, relative md links and `docs/archive/` refs resolve).
## 2026-10-13 — Pre-demo fixes: cancelación de órdenes pendientes por tiempo + Setup ID (branch `v2/pre-demo-fixes`, PR #39)

- Órdenes PENDING se cancelan en el primer cierre NY (17:00 America/New_York) que sea viernes o el cierre Day-2 tras
  su envío (`order.as_of`), lo que ocurra antes (`trade_duration.order_cancel_boundary`). Razones claras:
  `TIME_CANCEL_FRIDAY_NY_CLOSE` / `TIME_CANCEL_DAY2_NY_CLOSE` en el evento `ORDER_CANCELLED` (con `boundary_utc`,
  timestamp = la frontera) y en el log. Actúa en el pase fuera de sesión del Scheduler (no necesita datos de mercado)
  y en cada ciclo antes de evaluar el fill (un pase perdido no deja que la orden se llene después). Escritura CAS
  guardada (`order_time_cancel`); sin escritura ni admisión R-HALT si no hay nada que cancelar. `paper_broker.py` intacto.
- Setup ID en alertas (ruta de setup original/V1, orden sin `setup_id`): se toma del run que envió la orden
  (`execution.setup_id` de ese run si corresponde a esa orden; si no, `setup.setup_id` de su explicación), nunca del
  run que emite la alerta (p. ej. un cierre por otro run). Sin registro sigue `NO_DATA`.
- Tests: `test_pending_order_time_cancel.py` (fronteras, DST, viernes Day-1/Day-2, pase fuera de sesión sin
  proveedor, idempotencia, ciclo retrasado, orden Day-1 intacta, resolución de Setup ID); `test_alert_trade_fields.py`
  ahora exige Setup ID real en ORDER SUBMITTED / POSITION OPENED.
- REAL OFF, NAS100 bloqueado, sin Render. pytest: baseline 1631 passed, 1 skipped, 1 xfailed; final 1640 passed, 1 skipped, 1 xfailed.

## 2026-10-13 — Pre-demo fixes: revisión independiente Codex (branch `v2/pre-demo-fixes`, draft PR)

- HIGH: la salida Day-2 por estructura se decide en orden temporal con SL/TP (`trade_duration.first_adverse_structure`
  + `_enforce_trade_duration`): SL/TP se gestiona solo hasta el momento en que el BOS adverso se conoce; un stop
  posterior ya no sustituye la salida, y un stop anterior sigue ganando. El pase fuera de sesión revisa también la
  salida por estructura en cada cierre 15m (posiciones Day 2). Tests: ciclo retrasado (ambos órdenes) y nocturno.
- MED: la escritura de duración revalida la frontera dentro del CAS (`MOVED` si otro runner ya movió el stop) y
  relee la posición; ya no cierra en la frontera Day-1 como "Day-2 close". Test de runner concurrente.
- MED: con catch-up de evidencia ON, el precio de la regla (y el 15m de estructura) sale de la evidencia
  comprometida, no del snapshot crudo; una revisión del proveedor no cambia la decisión +0.5R ni el PnL. Test.
- MED: alertas de posición muestran el stop de la posición (stop movido a entrada); R:R/Risk% siguen sobre el stop
  original de la orden. Test de alerta de cierre tras break-even.
- REAL OFF, NAS100 bloqueado. Baseline pytest 1624 passed, 1 skipped, 1 xfailed; final 1631 passed, 1 skipped,
  1 xfailed; ruff PASS.

## 2026-10-13 — Pre-demo fixes (branch `v2/pre-demo-fixes`, draft PR; no merge/deploy/Render)

- Tarea asignada por el owner. REAL execution OFF, NAS100 bloqueado, sin cambios en Render/env remoto.
- 1) Regla de duración de trade (`execution/trade_duration.py`): cierre NY 17:00 America/New_York (zoneinfo,
  DST correcto, solo días hábiles). Day-1: < +0.5R cierra (`TIME_EXIT_DAY1_BELOW_0_5R`), si no stop a entrada
  (`STOP_MOVED_TO_ENTRY`, `initial_stop` conservado). Day 2: BOS 15m confirmado en contra tras el cierre Day-1
  cierra (`TIME_EXIT_DAY2_STRUCTURE_CHANGE`); cierre Day-2 fuerza salida (`TIME_EXIT_DAY2_NY_CLOSE`); viernes
  17:00 ET cierra todo (`TIME_EXIT_FRIDAY_NY_CLOSE`). SL/TP se gestionan hasta el cierre NY antes de la regla.
  Pase fuera de sesión en el Scheduler para actuar a las 17:00 ET (sin claim de slot). Sin entrada nueva en el
  ciclo que cerró por tiempo. `PaperPosition.initial_stop/duration_stage` opcionales (bytes legacy intactos).
- 2) Macro NO_DATA cuando importa (PLAN_READY o pending): `AI_REVIEW_UNHEALTHY: macro=NO_DATA` en log+journal,
  alerta en la transición (SYSTEM_DEGRADED; RECOVERY al recuperar), un reintento en el mismo ciclo (rerun del
  floor determinista; rerun IA solo si el macro trae evidencia). Sigue NO_DATA => sin trade
  (`execution_reason=AI_REVIEW_UNHEALTHY`).
- 3) Trade Reviewer `NOT_REQUIRED` (no MISSING) sin TradePlan: no más PARTIAL_AI_FAILURE falso en WATCH.
- 4) Alertas ORDER SUBMITTED / POSITION OPENED / CLOSED con Entry/SL/TP/Quantity/R:R/Risk%/tiempos desde el
  estado PAPER durable (`runtime/notification_extras.py`; `storage/database.py` sigue byte-congelado).
- 5) `runtime/candle_cache.py`: cierres 5m por ciclo, SQLite junto a la DB, 288 barras/símbolo; el gráfico de
  alerta lo lee en solo lectura (Evidence Store como respaldo). Nueva env opcional `AI_FLOOR_CANDLE_CACHE_PATH`.
- Limitación conocida: el oráculo REX (solo V1) no modela la regla de duración; los runs donde actúa salen
  INVALID en `replay.rex_chain` (G14/NON_ECONOMIC_EVENT_IN_WRITE). El ciclo funciona con REX/R-HALT ON.
- Baseline pytest: 1590 passed, 1 skipped, 1 xfailed. Final: ver docs/STATUS.md.
## 2026-10-13 — Security audit fixes (branch `v2/security-fixes`, draft PR)

- Owner-assigned fix of the read-only security audit of `main@8b11da0` (M-1, L-1..L-7, I-1..I-5). No Render/env change, no activation, REAL execution stays OFF, NAS100 stays blocked.
- M-1/L-1/L-3 `ui/auth.py`: bytes `hmac.compare_digest` (non-ASCII safe); per-session lockout (5 failures → 300 s) plus process-wide budget (20 failures/15 min → 900 s lockout); 1 s delay and a log line per failure without the input; session expiry (`AI_FLOOR_DASHBOARD_SESSION_TTL_SECONDS`, default 8 h); password ≥ 12 chars (UI gate, cloud preflight `dashboard_auth` and `runtime.cloud.serve`); no-password access only when Streamlit is bound to loopback. Cloud Streamlit starts with `--client.showErrorDetails=none`.
- L-2: `ui/pages/` renamed to `ui/views/` so Streamlit no longer auto-routes unauthenticated page URLs.
- L-4: direct deps pinned exactly (Streamlit 1.65.0); `requirements-ci.txt` (installed by CI and Render) is now a uv-compiled lock with sha256 hashes. I-4: GitHub Actions pinned to commit SHAs.
- L-5: review export redaction list derived from `runtime/env.py:NAMES` (+ `GMAIL_APP_PASSWORD`, `EODHD_API_KEY`).
- L-6: Twelve Data key sent as `Authorization: apikey …` header, never in the URL; undecodable bodies map to `INVALID_RESPONSE`.
- L-7/I-3: Slack text escapes `& < >`; the real transport only opens `https://hooks.slack.com/` URLs (`INVALID_WEBHOOK_URL`, non-retryable).
- I-1: no hardcoded alert email; `AI_FLOOR_ALERT_EMAIL_FROM`/`_TO` required, else `NOT_CONFIGURED` (`runtime.alert_test` prints missing setting names only).
- I-2: `replay/safe_pickle.py` restricted unpickler for `lab_*.pkl` in fill_audit/risk_audit/lab_report.
- I-5: dashboard never lists a blocked symbol (NAS100) as enabled.
- Tests: new `test_security_hardening.py`; fixtures updated for the 12-char password, explicit email addresses and the `ui.views` rename.
- Codex review MED: Streamlit's default `server.address` is unset, so the documented `streamlit run ui/app.py` hit the no-password loopback gate. Launch docs (`UI_SPEC.md`, `OPERATIONAL_RUNTIME_SPEC.md`, `ui/app.py`) and the gate message now use `--server.address=127.0.0.1`; `DocumentedLaunchTests` parses each documented command through Streamlit's own CLI/config and asserts the gate opens (bare launch still refused).

## 2026-10-11 — DEC-14.2: planner policy runtime flag

- Owner Jeferson Tejeda approved 2026-10-11 11:33 ET; local feature branch only, no activation/Render/push/merge.
- Added `V2_PLANNER_POLICY=V1|V2_F3` (default V1; unknown → V1 + warning). V1 fingerprint and floor call/broker behavior preserved.
- F3 selects the existing fixed-3R planner, matching Risk geometry policy (preserving custom risk limits), and broker fill floor 2.50R in legacy and catch-up pending-order paths; SL/TP unchanged. Policy D remains forbidden in runtime.
- REX records effective broker policy; its V1-only oracle explicitly rejects F3 as unsupported.
- Added durable runtime cycle tests: 3R plans; 2.6R fills accepted and 2.4R rejected under F3, V1 rejects below 3R; both fill paths. Config/env/warning/fingerprint tests and minimal Phase 4 static gate updates.
- Baseline: 1517 unittest tests OK (1 expected failure), 196.961 s. Final: ruff PASS; diff-check PASS; full unittest 1520 tests OK (1 expected failure), 165.530 s.
- Requested full pytest: 1514 passed, 1 xfailed, 1100 subtests passed; 5 pre-existing failures in Phase 8 signal/startup AnnotateFailures.run (pytest passes TestCaseFunction, which has no failures/errors). Those two test files are unchanged; scope extension requested for a minimal harness compatibility fix. No local commit while pytest remains failing (AGENTS.md).
## 2026-10-11 — DEC-14.1 review fixes (PR #34, local only)

- Owner-authorized review fixes on `v2/opposite-setup-policy`; commit requested locally only.
  No push, merge, Render/render.yaml, activation, dependency or economic-policy change.
- Removed POLICY_V2_F3 switch and planner_options entirely from runtime/service.py;
  run_floor call byte-identical to origin/main. Restored both Phase 4 test files exactly with
  `git checkout origin/main -- test_phase4_fixed_3r.py test_phase4_target_planner.py`.
- STRUCTURE_CHANGE execute only for an OPEN same-symbol position with no same-symbol pending;
  flat uses the existing certified submit unchanged, including PAPER_ORDER_SUBMITTED. Tests compare
  full journals, durable account/orders/fills and execution records against BLOCK (fixed UUID only),
  plus pending gates both flat and with an open position. No alternate planner authorization inferred:
  legacy runtime V1 plans fail closed as not_a_fixed_3r_plan before closing; candidate/Risk untouched.
- Same setup requires same direction and entry difference <= 0.25 * original entry-stop distance.
  Original stop is read from the originating order, never substituted by current position SL;
  absent origin returns NO_DATA for similarity. Tests cover both inclusive boundaries, just inside/
  outside, moved SL, missing origin and opposite direction with matching setup_id.
- Phase 8 historical compatibility gate now admits only the exact already-authorized close_market
  addition, while comparing every other broker byte to P3 (979e1e6); other historical gates retained.
- Replay tooling/fixtures/builders and historical instructions investigated: historical source DB,
  lab PKL and raw OHLC exports absent. Original git-ignored replay_twelve_data_12m.db was acquired
  from Twelve Data Basic (no payment), 2025-10-06 through 2026-10-06. lab_run can rebuild PKL from
  that DB, but acquisition needs network/API key. Synthetic fixtures cannot restore the corpus.
  Ran `.venv/bin/python -m replay.opposite_policy_impact`; saved NO_DATA and exact provenance/reason
  in docs/replay/dec14_impact.txt. No invented impact counts.
- Baseline WORKFLOW unittest: 1540 tests, 6 failures (5 dashboard subtests + historical broker gate),
  1 expected ISSUE-012 failure. Focused review/Phase 4/storage/Phase 8: 115 passed,
  135 subtests passed. `ruff check .`: PASS. Full `.venv/bin/python -m pytest -q`: 1541 passed,
  5 failed (the same dashboard fixture failures), 1 xfailed (ISSUE-012), 1100 subtests passed
  in 175.10 s. No remaining non-dashboard failure. Local commit follows the owner’s explicit
  instruction allowing the separately fixed dashboard failures; no dashboard changes in this task.

Excepción del fingerprint de `storage/database.py` en `test_system_health.py`: además de
las exclusiones B2.1 existentes, se normaliza únicamente el fragmento
`"POSITION_CLOSED", "STRUCTURE_REVERSE_SUBMITTED", "DAILY_SUMMARY",` a
`"POSITION_CLOSED", "DAILY_SUMMARY",` y se eliminan exactamente estas cuatro líneas:

```python
                if row["event_type"] == "STRUCTURE_REVERSE_SUBMITTED":
                    execution = json.loads(row["payload"])
                elif row["event_type"] == "POSITION_CLOSED" and json.loads(row["payload"]).get("exit_reason"):
                    execution = json.loads(row["payload"])
```

Cada fragmento debe aparecer exactamente una vez. Permite seleccionar la alerta reverse y
entregar geometría/exit_reason al mapper Phase 9, sin cambiar schema ni escrituras económicas.
Todo otro byte LF-normalizado sigue fijado al SHA256 frozen V1
`80f8c9ae037bb27dbcd45403ea33655b07dfed3983f3cb6637d8704e5ef4ebde`.


## 2026-10-11 — DEC-14.1 opposite setup policy (local, owner approved 10:00 ET)

- Branch `v2/opposite-setup-policy`; PAPER only, NAS100 OFF, no Render/render.yaml/push/activation.
- Flag env BLOCK (default, unchanged fingerprint/legacy path) / STRUCTURE_CHANGE; invalid values
  fail closed with log/journal warning and DEGRADED policy-health state.
- Deterministic 15m BOS/closed original bar beyond held SL; existing validator/freshness/1H structure,
  conservative similar-zone ±one price increment, no pyramiding and no pending cancellation.
- Existing fixed-3R planner and Phase 6 candidate validation/immutable claim; both saves use runtime
  slot lock, whole-state CAS and halt/REX guards. PAPER close accounts costs once and MTM equity;
  fresh Risk V2 reservation after durable close, rejected reverse stays flat.
- Close/reverse alerts through Phase 9; terminal decisions and atomic close marker journal every
  outcome. Safe restart choice: REVERSE_ABANDONED_AFTER_RESTART, no re-close or resumed old open.
  Recovery excludes active runs of other writers; same-run/candidate reruns do not duplicate exposure.
- New `test_dec14_opposite_policy.py`: validator/broker/Risk/SQLite, full runtime integration,
  duplicates/same-direction/no-BOS/profit/loss/rejection/stale/AI/lock/pending/crash/rerun/fill/alerts.
- Baseline command from WORKFLOW using `.venv/bin/python` (bare `python` absent): 1517 tests,
  5 preexisting dashboard assertion failures (static 12:00 UTC fixture becomes STALE_DATA),
  1 expected ISSUE-012 failure. Target policy+safety: 30 passed, 16 subtests passed.
- Replay CLI reuses Phase 6 Cohort, chronological calendar, closed-bar reconstruction and production
  broker/Risk V2. Ran it; saved `docs/replay/dec14_impact.txt`: NO_DATA for both policies because
  original replay DB/lab_*.pkl are absent. No fabricated counts; corpus replay remains pending.
- Updated Phase 4 static gates for owner-authorized opt-in fixed-3R (Policy D still forbidden),
  pinned frozen storage bytes after stripping only the exact new alert selection/payload addition,
  and made Phase 8 signal-test annotation adapters work under both unittest and pytest.
- Final full `.venv/bin/python -m pytest -q`: 1537 passed, 5 failed, 1 xfailed (ISSUE-012),
  1091 subtests passed (174.27 s). All five failures reproduce the baseline dashboard clock fixture.
  Policy tests: 23 passed, 4 subtests passed; compatibility/signal/health group: 89 passed,
  109 subtests passed. Final policy/alerts/E2E/safety: 94 passed, 77 subtests passed (14.75 s).
  `git diff --check` clean. No implementation failures remain.
- Local commit withheld by AGENTS.md / WORKFLOW no-failing-tests gate. Requested owner permission
  for a minimal deterministic dashboard-fixture clock fix; no response yet. Original corpus paths
  also requested; no corpus found. No staging, commit, push or Render actions performed.


## 2026-10-11 — Phase 12 End-to-End (issue #30) — IN PROGRESS

- Owner-authorized offline work on existing `v2/phase12-e2e`; baseline before edits:
  1505 tests OK, 1 pre-existing expected failure (180.571 s).
- Added `test_phase12_e2e.py`: five tests, synthetic 5m fixture replay with closed 15m/1h
  aggregates and `replay.engine.snapshot_at`; real DemoRunner over eight cycles on temporary
  SQLite DBs. Reuses F11 structured scout injection, P8 deterministic UUID stream, production
  setup/planner/deterministic AI/risk/PaperBroker/TradeManager and PAPER instrument contracts.
- Covers XAUUSD LONG TP and EURUSD SHORT SL, orders/fills/positions linked, 3R and <=1% risk,
  five validated AI decisions with evidence references, existing-position execution block,
  WATCH after exit, exact full journal event order and duplicate-slot nonmutation.
  Expected equity: 10000 / 10000 / 10095.45 / 10209.10; realized PnL 209.10; quantities 10 / 9090.
  Gross/cost/net and mark-to-market formulas checked; current PAPER cost rate is zero.
- Asserts review reports update opening runs with closed trades, durable notifications retain
  opening-run identity, Gmail adapter delivers two close alerts through fake SMTP with DELIVERED
  ledger, and read-only UI projects persisted account/filled orders/flat positions without writes.
- Two fresh independent DBs yield byte-identical canonical journals and identical SHA-256.
  IDs generated deterministically before hashing; only REX observer wall timestamps normalized;
  every row/ID/payload/digest and all runtime/market timestamps retained. REX verification requires
  eight covered runs, ten economic events, G14 PASS, unchanged source and SQLITE_CHECKS_PASS /
  NOT VERIFIED. REX OFF yields identical economic state; runtime defaults remain OFF.
- Missing market data, macro failure, absent multiplier and AI failure block orders with explicit
  journal/review evidence and unchanged economic state. NAS100 fails configuration and run admission
  before data or writes. Socket connections forbidden in harness; no network, real email or secrets.
- Updated STATUS and phase-12 with F12-T01…T17 mapping and scope/gate limitations. No production
  bugs found, production changes, new dependencies, issues or expected failures. No certification,
  staging, commit, push, runtime activation, merge, deploy or Render changes.
- Focused suite: 5 tests PASS (2.786 s). Ruff full repository PASS (existing malformed-noqa warning
  in runtime/genesis.py:209). Final required unittest discovery: 1510 tests OK in 177.788 s,
  1 pre-existing expected failure; `PYTHONDONTWRITEBYTECODE=1 AI_FLOOR_MARKET_PROVIDER=none
  AI_FLOOR_AI_PROVIDER=deterministic /workspace/repo/.venv/bin/python -m unittest discover -q`.
  `/workspace/repo/.venv/bin/ruff check .` PASS; `git diff --check` PASS.
## 2026-10-11 — Owner-authorized Phase 9/10 small fixes (local, no commit)

- Read existing closed 5m evidence sidecar via mode=ro; last 48 symbol closes whose bar end is at or before the alert event. Worker prepares new and recovered events. Missing evidence yields NO_DATA.
- Replace plotly/kaleido chart PNG with matplotlib Agg; inline related PNG/CID email, SVG fallback on import/render failure. Pin matplotlib==3.10.7 in requirements.txt, included by requirements-ci.txt. Pip installation in /workspace/repo/.venv failed due to package-index DNS/network unavailability; real installation not verified.
- Periodic stale-SENDING recovery: 60 s constant, test-configurable interval.
- Chart reader uses only standard-library SQLite/JSON/datetime; no engine or trading/storage imports. Updated the existing evidence-consumer safety allowlist for this authorized read-only chart, retaining alert import isolation tests.
- Dashboard OPEN/PENDING/failed-run/error-severity SQL filters precede LIMIT; add mock SQL/render coverage and T10 DB-read-error → DASHBOARD_ERROR.
- Baseline: 1488 tests OK (1 expected failure), 167.408 s. Final requested suite: 1495 tests OK (1 expected failure), 176.371 s; Ruff and git diff --check PASS. No commit, push, deploy, activation or risk/economic changes.

## 2026-10-11 — Phase 11 Chaos / Failure Testing (issue #28) — IN PROGRESS

- Owner-authorized offline implementation on `v2/phase11-chaos`; baseline before edits: 1475 tests OK
  (1 pre-existing expected failure).
- Added `test_phase11_chaos.py`: exactly 17 `test_chaos_F11_T01_...` through T17 methods, in the exact F11
  checklist order from `/workspace/libro.txt`. Reuses existing DemoRunner/OperationalRuntime fakes and
  conflict/Risk V2 fixtures; mutable deterministic clock, temporary SQLite, socket connections forbidden.
- Covers AI quota/unavailability/invalid contract, unavailable/stale market and macro, SMTP failure,
  actual SQLite trigger abort, repeated transactional ENOSPC, UI read failure, scheduler/process restarts,
  existing/multiple positions, deterministically interleaved concurrent candidates, opposite setup and drawdown.
- Asserts authoritative execution/journal/ledger outcomes and durable economic state; recovery, replay
  idempotence, rollback, unchanged position geometry, normal TP closure and single fill/cost accounting.
  SMTP failure during a real cycle preserves the sole policy-authorized order. SQLite failure that also
  prevents failure bookkeeping keeps the lock until durable recovery; no fabricated journal is expected.
- IA total failure retains analytical PLAN_READY but execution is POLICY_REVIEW_UNAVAILABLE (no order);
  macro failure is NO_SETUP. Tests characterize these existing policies; no production fixes, new issues,
  new expected failures, trading-semantics changes or dependencies.
- Updated `docs/STATUS.md` and `docs/phases/phase-11.md`: IN PROGRESS, full scenario mapping and limitations.
  Certification still needs predecessor gate, independent review and owner approval.
- Targeted suite: 17 tests PASS. Full required unittest discovery: 1492 tests OK in 155.521 s
  (1 pre-existing expected failure); PYTHONDONTWRITEBYTECODE=1, market=none, AI=deterministic.
  `/workspace/repo/.venv/bin/ruff check .` PASS; `git diff --check` PASS.
- No network, commit, staging, push, merge, deploy, Render changes or runtime activation.

## 2026-10-11 — Phase 9 Codex review fixes (PR #21, M1–M3) + T12 chart + post-cycle wiring — IN PROGRESS
## 2026-10-11 — Phase 10 / issue #22 — Command Center read-only

- Owner-authorized local extension of the existing `ui/` package on `v2/phase10-command-center`.
  Added persisted Overview (equity/realized/unrealized PnL), all-symbol positions/pending orders,
  latest setups, AI/risk decisions, System Health sidecar + provider/API/scheduler observations,
  notification delivery alerts, exact run/setup history search, and errors. Existing snapshot pages remain.
- SQLite URI `mode=ro` only, no migrations or missing-DB creation. Missing delivery tables/rows yield
  `NO_DATA`. IDs come from persisted fields/payloads; account values are not recomputed.
- Reused `ui/auth.py` password gate; configured local passwords now also gate access. Mobile CSS stacks
  columns at ≤640px. No dependencies, trading/risk/broker changes, runtime activation or deploy.
- Added `test_phase10_dashboard.py`: real AppTest navigation on populated/empty fixture DBs, exact values,
  run/setup searches and AND/no-match behavior, missing delivery table/DB, authentication before SQLite,
  write rejection, and unchanged trading/health DB hashes. Responsive rule checked; physical-device visual
  review remains pending. Updated STATUS and phase document to IN PROGRESS with F10-T01…T22 test map.
- Baseline: 1426 tests PASS, 1 expected failure (170.858s). Focused Phase 10: 7 tests PASS (2.373s).
  Final required unittest discovery: 1433 tests PASS, 1 expected failure (169.791s), with
  `PYTHONDONTWRITEBYTECODE=1 AI_FLOOR_MARKET_PROVIDER=none AI_FLOOR_AI_PROVIDER=deterministic`
  and `/workspace/repo/.venv/bin/python`. `/workspace/repo/.venv/bin/ruff check .` PASS;
  `git diff --check` PASS.
- No git add, commit, push, merge, deploy or activation.

## 2026-10-10 — FreezeAmendmentTests / git init environment diagnosis

- Preserved all pre-existing changes on `v2/phase8-p4b`, HEAD `720f4b4`. No test or production-code edits.
- Minimal sandbox probe reproduced Git exit 128: `fatal: cannot change to '.../git-init-probe-llpwl2a6':
  Permission denied`. The identical Git command on that SAME directory outside the sandbox returned 0;
  the probe was then removed. Sandbox tempfile access also raised WinError 5 before test setup reached Git.
- All five FreezeAmendmentTests pass outside the sandbox. After full-suite discovery/imports, the affected module
  runs 26 tests: 25 PASS, 1 skip (symlink privilege). Discovery leaves the Git environment unchanged.
- This is demonstrated executor/temporary-directory permission failure locally, not evidence for a code patch.
  Copilot's precise stderr and eight skipped-test IDs were not supplied; their exact environment cannot be inferred.
  Use a test executor authorized to create/access temporary repositories; do not suppress failures or add skips.
- Single full run (standard unittest discovery, diagnostic result logger): 1376 total, 1370 PASS, 0 errors/failures,
  6 skipped, 188.550s. Git environment delta was empty before each of the five affected tests in full-suite order.
  Skips: `A2ToolTests.test_nc5_symlink_component` (symlink privilege), all 3 `RealSignalTests` in
  `test_phase8_rhalt_signals`, both `RealSignalDuringStartupTests` in `test_phase8_rhalt_startup` (POSIX required).
  Copilot's 1376/5 errors/8 skips implies 1363 PASS, not a different suite size; its 2 additional skips remain
  unattributed without their IDs/reasons. `git diff --check` PASS; no commit, push, merge, deploy or activation.

## 2026-10-10 — HIGH-8.1 local correction (Owner amendment to DEC-8.1)

- Owner authorization received after the preflight below. Exact scope and economic comparability are recorded in
  `HIGH81_OWNER_DECISION.md`; historical DEC-8.1 and `EXPERIMENT_FREEZE.md` remain intact.
- `runtime/service.py` feeds the OFF route's normalized 5m snapshot for EURUSD/XAUUSD into the existing
  `execution/position_catch_up.py`. The core accepts observed bars without adding data/provider dependencies,
  preserving its per-bar durable watermark, CAS, slot ownership, halt checks and stop/target precedence.
- ON Evidence Store semantics and explicit partial scopes remain unchanged. OFF creates no market sidecar.
  Pending fills remain on the current gated bar. No strategy, sizing, Risk Engine, Paper Broker or TradeManager edits.
- `replay/rex_oracle.py` recognizes the explicit snapshot-management identity, with historical record compatibility.
- Six new runtime test methods cover both symbols and LONG/SHORT, intermediate SL/TP, gaps/priority, ordering,
  no lookahead, malformed bars, restart before/after commit, duplicate cycles and pending-fill idempotence.
  Existing expectations for the old omission were updated. Historical missed-touch tests now seed the old durable
  watermark directly. REX/demo/halt fixtures use actually closed bars; halt injection targets per-bar admission.
- Focused regression: 201 tests PASS; historical preview/simulation after the shared fixture adjustment: 12 PASS
  (6 overlap the focused group). Earlier focused failures exposed obsolete expectations and test fixtures;
  the core isolation test also caught a data-layer import, which was removed rather than weakening the test.
- First full run: 1376 tests, 4 failures / 1 error / 6 skips. All five concerned additional legacy runtime fixtures
  (bars starting at the current slot) or the former ERROR outcome rather than the catch-up's explicit
  STALE_PAPER_STATE event. Corrected fixtures/expectations in `test_phase1_isolation.py`,
  `test_phase6_conflict_characterization.py`, `test_stale_safe_writers.py`; their 33 tests PASS, preserving
  concurrency, bounded retry, zero lost updates and zero stale management writes. These concrete failures justify
  a second full run; no further executable-code changes were needed.
- Final full regression: `python -m unittest discover -q` — 1376 tests, OK (6 skipped), 192.520s:
  1370 passed, 6 skipped. `git diff --check` PASS. Existing CI command verified locally; remote CI not triggered.
  HIGH-8.1 fixed locally for the authorized default OFF EURUSD/XAUUSD route; READY FOR COPILOT REVIEW.
- Economic effect: first observed intermediate touch may change exits/PnL/equity and downstream decisions.
  No historical repair; no mixing with the frozen baseline. Missing provider history is not reconstructed.
- A2/G-8.INT remain separate and inactive. PAPER ONLY / REAL OFF / NAS100 OFF. No operational DB, deployed flag,
  Libro Maestro or freeze changes. No git add, commit, push, merge or deploy. Not Phase 8 certification.

## 2026-10-10 — HIGH-8.1 focused preflight (Owner decision required)

- Baseline inspected: `v2/phase8-p4b`, `720f4b4d410e19c723dcaaefaad34aab337f3fe5`.
  Pre-existing untracked `V2_PHASE8_OWNER_READINESS_PACKAGE.md` preserved.
- Reproduced the default/OFF intermediate SL/TP omission using the existing runtime tests. The ON path already
  calls `catch_up_position` over committed chronological evidence, with durable per-bar saves and recovery.
  No additional catch-up implementation is missing from `runtime/service.py` for an in-scope symbol.
- DEC-8.1 in `V2_PHASE8_EXECUTION.md` explicitly preserves the OFF runtime; changing that path changes realized
  exits/PnL versus the frozen baseline. Requested the exact Owner decision to replace the default path locally
  and record supersession of DEC-8.1. No approval inferred for operational activation or a new baseline.
- Focused baseline: 68 tests PASS (`test_runtime_catch_up`, `test_position_catch_up`,
  `test_position_catch_up_concurrency`, `test_phase8_catch_up_certification`, `test_phase8_catch_up_scope`).
  Initial sandbox run hit Windows temporary-directory access errors; rerun outside the sandbox passed.
- Full baseline executed once: `python -m unittest discover -q`, 1370 tests, OK (6 skipped), 188.423s.
  `git diff --check` PASS. CI workflow exists but remote CI was not run. These are baseline results, not fix evidence.
- A2 and G-8.INT remain separate operational follow-ups, neither activated nor prerequisites for running local
  tests. This entry does not close HIGH-8.1 or certify Phase 8. No executable code, flags, operational databases,
  freeze or Libro Maestro changed; PAPER only, REAL OFF, NAS100 OFF. No commit, merge or deploy.

## 2026-10-10 — V2 Phase 8 P4b audit fix (Copilot REQUEST CHANGES on 7c82cf3)

- MEDIUM-1 (reproduced on 7c82cf3: `--out` equal to the source destroyed the P1 DB; equal to `--archive` overwrote
  the archive with JSON; an existing file was overwritten): `replay/archive_anchor.py` validates `--out` BEFORE any
  work (canonical realpath vs the source, its `-wal`/`-shm`, the archive and its sidecars; any existing path refused,
  hardlinks and symlinks included) and writes it with `O_CREAT | O_EXCL` (+ `O_NOFOLLOW` where available).
- LOW-1: `replay/a2_readiness.py` genesis-only = EDG equal to the expected genesis (no order, fill, position, closed
  trade or account change), one GENESIS_PREPARED, no economic event, run or E0; only the non-economic rows of a sealed
  start stopped before E0 are allowed. Findings listed.
- LOW-2: `replay/freeze_amendment.py` requires full 40-hex SHAs and checks each resolves to itself.
- LOW-3: `replay/g8int.py` G2 from a section 6.7 rehearsal record (PASS only bound to the deployed commit, no STOP);
  G3 / G4 classifiers tested at their exact thresholds. LOW-4: CI annotations list every skipped test; NC5 emits a
  nominal notice when it executes.
- No A2, E0, Owner signature, deploy, PR or merge. Phase 8 BLOCKED.

## 2026-10-09 — V2 Phase 8 P4b preparation (tools, validators, G-8.INT; no A2 created)

- Agent: Claude. Branch `v2/phase8-p4b` from the certified P2b `fd29dc7`.
- P2b LOW-1: `runtime/genesis.py` `SealedStore` opens the sealed DB with URI `mode=rw` (never creates it); used by the
  sealed constructor and the sealed preflights. A file removed after steps 1-4 → refusal, no residual file or account.
- P2b LOW-2: I-G18 kept as specified (design 5.1.3.2): a start without a PASS seal check → NOT VERIFIED; a FAIL check →
  INVALID; regression test added.
- Finding (fixed): the P2b `SEALED_BASELINE_SHA` constant in `runtime/genesis.py` would have forced `Y_P2` to touch a
  third file (violating I-C6). X_P2 is now read from `runtime.cloud_runner.EXPERIMENT_BASELINE_SHA` (the only pin);
  while it is still the P1 baseline no sealed start can pass.
- New read-only tools: `replay/archive_anchor.py` (P1 archive, flat proof, unsigned OAR-A), `replay/a2_readiness.py`
  (3.11.1 items 2/5, I-C5/I-C7, genesis-only first start), `replay/freeze_amendment.py` (I-C6, NC10),
  `replay/g8int.py` (G1-G15 + 10 integration points; PASS / FAIL / NOT VERIFIED / BLOCKED; global BLOCKED).
- Docs: `V2_PHASE8_CERTIFICATION_CHECKLIST.md`. Tests: `test_phase8_p4b.py` (synthetic, ephemeral keys).
- No A2, E0, Owner signature, deploy, PR or merge. HIGH-8.1 OPEN; M-5 OPEN; B-STRICT PROVISIONAL; Phase 8 BLOCKED.

## 2026-10-09 — V2 Phase 8 P2b Sealed Genesis (DEC-8.22-i; Owner D-1..D-4; implementation only)

- Agent: Claude. Branch `v2/phase8-p2b` from the P4a closure `ce0ebe1`.
- New: `runtime/genesis.py` (SEALED_RUNTIME: `verify_startup_context` = steps 1-4 before any SQLite open, signature via
  `ssh-keygen -Y`, canonical OAR-G, X_P2 pinned at the P4b cut (`SEALED_BASELINE_SHA = None` until then), Y_P2 =
  `AI_FLOOR_GIT_COMMIT`, file identity; `seal_check` = steps 2-5 with the REX chain head after E0; preflight checks),
  `runtime/genesis_prepare.py` (the only creator: signed authorization, create-exclusive, account 10000 and
  `GENESIS_PREPARED` in one transaction), `replay/genesis_anchor.py` (G2 checks and the unsigned OAR-G body; never
  signs), `replay/genesis_verifier.py` (GEN-1/2, I-G18, NG40/41; integrated in G15 via `replay/rex_chain.py`).
- Changed: `runtime/config.py` (`AI_FLOOR_V2_SEALED_GENESIS`, OFF, requires REX ON), `runtime/service.py` (sealed
  context required; identity re-check after open; seal check as a P4a STARTUP site; no creation path when sealed),
  `runtime/demo_runner.py` / `runtime/cloud.py` (preflights never create the DB when sealed; rolled-back probe kept,
  D-3), `runtime/cloud_runner.py` (sealed order: lock, steps 1-4, then any DB open).
- Test compatibility: `test_phase8_economic_digest.py` inventory superseded again (genesis modules use the P2a
  library). New tests: `test_phase8_genesis.py` (ephemeral keys; no Owner signature).
- Flags OFF; SEALED_RUNTIME is not the only mode yet (P4b cut). No A2, E0, deploy, PR or merge. Phase 8 BLOCKED;
  HIGH-8.1 OPEN; M-5 OPEN; B-STRICT PROVISIONAL.

## 2026-10-09 — V2 Phase 8 P4a closure (documentation only)

- Agent: Claude. Branch `v2/phase8-p4a`; certified SHA `d21ce66` (CI `37998764069` SUCCESS; Copilot CERTIFY subject
  to LOW-4).
- Recorded: Owner approval of the DEC-8.17b amendment (STARTUP deferral of `T_h`; restricted category R); LOW-4
  resolved documentarily; LOW-1…LOW-3 accepted as residual risks; P4a CERTIFIED — COMPONENT LEVEL.
- Files: `V2_PHASE8_P86_HANDOFF.md` (DEC-8.17b row, new section 2b), `V2_PHASE8_P86_DESIGN.md` (3.8 note),
  `V2_PHASE8_EXECUTION.md` (P4a closure).
- No functional code changed. Libro Maestro not updated. M-5 OPEN; HIGH-8.1 OPEN; B-STRICT PROVISIONAL; Phase 8
  BLOCKED.

## 2026-10-09 — V2 Phase 8 P4a R-HALT, correction of Copilot MEDIUM-1 and restricted R

- Agent: Claude. Branch `v2/phase8-p4a`, audited SHA `3b311e3` (REQUEST CHANGES).
- MEDIUM-1 (reproduced: 23 post-T_h writes on a new DB, 28 on an existing one): `runtime/halt.py` `startup_write`
  guards every startup write in `OperationalRuntime` (`Store` open, `recover`, startup events, account creation,
  startup state, heartbeat), `DemoRunner` (preflight probe, runner state, `EXPERIMENT_STARTED`, notifications) and
  `cloud_runner` (cloud preflight); after T_h the constructor stops without writing (now 0 post-T_h writes). A halt
  requested during a startup check + write is deferred by the handler to the end of that section (CI showed that
  OS-level signal masking did not defer the handler; replaced by this OS-independent deferral).
- R restricted (Owner ratification, conditioned): `HaltGate.allow_evidence` validates run, process, event type,
  admitted write and duplicates at REX write time; REX_FAILURE is never written after T_h; REX_RUN carries
  `process_id`; `replay/halt_verifier.py` checks the post-halt REX_RUN (one, halted run, same process).
- Found and fixed while testing: `runtime/rex.py` `rule_identity` cache ignored its arguments (a bare recorder could
  drop the gate constants from later runtime identities).
- Design §3.8: P4a implementation note (D-1, restricted R, STARTUP). New tests: `test_phase8_rhalt_startup.py`.
- Flags OFF; no activation. M-5 OPEN. Phase 8 BLOCKED; HIGH-8.1 OPEN.

## 2026-10-09 — V2 Phase 8 P4a R-HALT (DEC-8.17b Alternative 1, D-1; implementation only)

- Agent: Claude. Branch `v2/phase8-p4a` from the certified P3 `979e1e6`.
- Pre-correction (separate commit `8c4d249`, CI success): `replay/rex_chain.py` classifies malformed input
  (economic JSON, missing fields, unexpected types, malformed REX records, non-UTF-8 text, an unprocessable copy,
  snapshot cleanup) as CERTIFICATION_INVALID with a code and a structured `context`; criteria unchanged.
- New `runtime/halt.py`: `HaltGate` (`request` = the signal handler's single assignment; `admit` = L(W);
  `pre_save` = read 2; `allow`), `HaltRefused`, `HaltPending`, `PERSISTENCE_SITES` (I-R14),
  `halt_bookkeeping` (one H transaction: the halted run's status fields, the release of THAT run's symbol lock —
  D-1, a documented exception to the original I-R1c allowlist — and one HALT_OBSERVED row; a failure rolls back and
  the halt is not confirmed), `startup_halt_check` (read-only, before any write; the resume token must equal the
  latest HALT_OBSERVED journal id; no automatic resume; no resume write).
- New `replay/halt_verifier.py` (I-R1b, I-R9, I-R13, post-halt allowlist, missing evidence, residual measurement),
  integrated in G15; never VERIFIED.
- Changed: `runtime/config.py` (`AI_FLOOR_V2_RHALT`, OFF by default, requires REX ON; legacy fingerprint unchanged),
  `runtime/service.py` (admission per attempt incl. every STALE retry, read 2 before `save_paper`, every persistence
  site guarded, HALTED / HALT_REFUSED / HALT_UNCONFIRMED), `execution/position_catch_up.py` and
  `execution/pending_order_gate.py` (`halt_gate=None`), `runtime/scheduler.py` (no claim after T_h),
  `runtime/demo_runner.py` (S suppressed; process-level HALT_OBSERVED at close; P keys only),
  `runtime/cloud_runner.py` (handler sets T_h; startup barrier), `runtime/rex.py` (REX_WRITE `admission`:
  process id, seq, L(W), read2, T_stop), `replay/rex_oracle.py` (HALTED runs).
- Post-T_h allowlist: H, P and R (REX evidence of admitted writes and of the halted run, required by DEC-8.17b (b)).
- Not changed: `storage/database.py`, `storage/economic_digest.py`, risk, adapter, broker, AI models and prompts.
- Tests: `test_phase8_rex_chain_malformed.py`, `test_phase8_rhalt_gate.py`, `test_phase8_rhalt_runtime.py`,
  `test_phase8_rhalt_signals.py` (real POSIX SIGTERM in child processes: CI only; crash/restart everywhere).
- Flags OFF; no activation, deploy, PR or merge. M-5 OPEN (independent review required). Phase 8 BLOCKED;
  HIGH-8.1 OPEN.

## 2026-10-09 — V2 Phase 8 P3 REX, G14 oracle and G15 chain verifier (DEC-8.22-d; implementation only)

- Agent: Claude. Branch `v2/phase8-p3` from the certified P2a-lib `f707b32` (`v2/phase8-execution` fast-forwarded
  `a43d10e..f707b32`, no merge commit; `main` unchanged). Owner decisions O-1…O-7 (2026-10-09).
- New:
  - `runtime/rex.py`: `rex_encode` (typed, unambiguous), `RexRecorder` (stages ST0–ST10, write evidence,
    `rex_digest = H("V2REX/1", cj(...))`, payload limit, failure isolation), `RexStore` (`save_paper` forwarded
    unchanged), `RexProviderProbe` (AI request identity). Journal rows `source='rex'` (REX_WRITE / REX_RUN /
    REX_FAILURE); no schema change. EDG / psh only in a read transaction opened on a connection without one;
    `data_version` + `total_changes` + CAS read-back as integrity evidence, with their limits documented.
  - `replay/rex_oracle.py`: independent G14 oracle (standard library only): F1, ST4 V1 sizing (`float.hex`), F1b,
    V-P1…V-P3, A1–A4, H1, P1, legacy and gated pending eligibility, the V1 fill gate clause by clause, ST8, ST9,
    ST2 management; every write reproduced from its pre-state; reconstructed values labelled.
  - `replay/rex_chain.py`: read-only G15 verifier on a backup-API copy; best result `SQLITE_CHECKS_PASS / NOT VERIFIED`.
  - Tests: `test_phase8_rex_writer.py`, `test_phase8_rex_inertness.py`, `test_phase8_rex_oracle.py`,
    `test_phase8_rex_chain.py`.
- Changed: `runtime/config.py` (`AI_FLOOR_V2_REX`, OFF by default, legacy fingerprint unchanged when OFF);
  `runtime/service.py` (REX stages, RexStore / observer / probe only when ON; flag OFF path call-identical);
  `execution/position_catch_up.py`, `execution/pending_order_gate.py` (`observer=None` hooks, failures ignored);
  `test_phase8_economic_digest.py` (explicit supersession, Owner authorization 2026-10-09: `runtime/rex.py` is now
  the only runtime importer of the P2a library).
- Not changed: `storage/database.py` (hash-pinned), `storage/economic_digest.py`, risk, adapter, broker, AI, floor.
- Inertness: twin ON/OFF runs byte-identical in the five PAPER tables, runs and non-REX journal, also under injected
  failures at every REX point.
- AI observability correction (Owner decision 2026-10-09): `ai/runtime.py` gains a passive request observer
  (`observe_requests`, a ContextVar, OFF by default; observer failures swallowed; no extra provider call, no change to
  requests, responses, audit or order). Every request `call_agent` handles is observed from the real `AIRequest`
  object, emitted or skipped, with the exact `evidence_fingerprint` material. The G14 oracle distinguishes
  EMITTED_OBSERVED, LEGITIMATE_OMISSION (verified independently: fingerprint recomputed, skip rule re-evaluated) and
  insufficient / contradictory evidence (FAIL); no request is ever synthesized. New test module
  `test_phase8_rex_ai_observability.py`; EURUSD runs whose macro agent has no news now pass G14 legitimately.
- Flag OFF; no activation, deploy, PR or merge. B-STRICT not certified; DEC-8.18 PENDING. Phase 8 BLOCKED;
  HIGH-8.1 OPEN; M-5 OPEN.

## 2026-10-08 — V2 Phase 8 P8.6 Owner decisions and implementation handoff (documentation only)

- Agent: Claude. Branch `v2/phase8-execution`; baseline `f2f87be`.
- Recorded:
  - DEC-8.13, 8.14, 8.15, 8.16, 8.17 (G-8.INT measurement policy; an earlier "emergency stop" label corrected),
    8.17b (halt stop policy, Alternative 1), 8.20 (A2) and 8.21 APPROVED POLICY;
  - DEC-8.21b PROVISIONAL;
  - DEC-8.18 / 8.19 PENDING;
  - DEC-8.22-a…j and OP NOT AUTHORIZED;
  - the package plan approved for planning only; P1 split into P1-A (LOW-1) and P1-B (catch-up); DEC-8.15 added to
    the P1 gate; the Libro Maestro deferred by the Owner.
- New: `V2_PHASE8_P86_HANDOFF.md` (register, packages P1–P4, sequence, P1 prompt not executed, blockers).
- Appended: a P8.6 section in `V2_PHASE8_EXECUTION.md`; §8.4 in the design.
- Libro Maestro: latest accessible v1.7 (Phase 5 checkpoint) predates Phases 6–8, so the current version is not
  verifiable and it was not edited.
- No code, tests, config or DB changed; not committed. Phase 8 BLOCKED; HIGH-8.1 OPEN; M-5 OPEN.

## 2026-10-08 — V2 Phase 8 P8.6F10 (closing the P8.6R10 HIGH; documentation only)

- Agent: Claude. Branch `v2/phase8-execution`; baseline `f2f87be`. Complete P8.6R10 read; findings checked against the
  code (also: `Store(path)` creates a missing DB).
- `V2_PHASE8_P86_DESIGN.md`:
  - start-mode contract: GENESIS_PREPARATION only through a separate tool with an Owner-signed authorization and
    create-exclusive; SEALED_RUNTIME hard-wired with no creation branch;
  - the default is refusal;
  - configuration and DB identity verified before any DB open;
  - start-mode failure policy;
  - R-GEN-1a…e requirements;
  - NG54–NG61.
- Not committed; no code, DB, config or deploy change. Phase 8 BLOCKED; HIGH-8.1 OPEN; M-5 OPEN.

## 2026-10-08 — V2 Phase 8 P8.6F9 (final targeted correction of P8.6R9; documentation only)

- Agent: Claude. Branch `v2/phase8-execution`; baseline `f2f87be`. Complete P8.6R9 read; findings checked against the
  code.
- `V2_PHASE8_P86_DESIGN.md`:
  - sealed-genesis mode (OAR-G by external configuration): no account creation after sealing;
  - a gate inside the constructor before any economic write;
  - failure policy before and after `E0`;
  - `GENESIS_SEAL_CHECK` evidence per process start;
  - the restoration-detection overclaim withdrawn;
  - R-HALT terminology unified (Alternative 1 / 2, "second check before invoking `save_paper`").
- Not committed; no code, DB, config or deploy change. Phase 8 BLOCKED; HIGH-8.1 OPEN; M-5 OPEN.

## 2026-10-08 — V2 Phase 8 P8.6F8 (closing P8.6R8 findings; documentation only)

- Agent: Claude. Branch `v2/phase8-execution`; baseline `f2f87be`. Complete P8.6R8 read; findings checked against the
  code.
- `V2_PHASE8_P86_DESIGN.md`:
  - account genesis before the period (G0–G5, OAR-G, `edg_start = edg_genesis`); no account reconstruction after `E0`
    is certifiable; R-GEN-1 as a future requirement;
  - the stop policy corrected (Alternative 1 admission contract recommended; the residual may open a transaction after
    `T_h`; Alternative 2 needs a pinned-module authorization);
  - chain-head anchors per UTC day, gaps ≤ 26 h, independent of counting;
  - G14 scoped to deterministic rule replay.
- DEC-8.17b and DEC-8.21b PENDING; M-5 OPEN. Not committed; no code, DB, config or deploy change.

## 2026-10-08 — V2 Phase 8 P8.6F7 (closing P8.6R7 findings; documentation only)

- Agent: Claude. Branch `v2/phase8-execution`; baseline `f2f87be`. Complete P8.6R7 read; every finding checked
  against the code.
- `V2_PHASE8_P86_DESIGN.md`:
  - EDG complete economic digest (all rows of the five PAPER tables, including closed positions; startup
    reconciliation covered);
  - trust root and the INVALID / NOT VERIFIED / VERIFIED classification, with the limitation stated (reverted
    alterations are not detectable);
  - halt Policies A / B (recommend B, pre-begin abort at the caller, no change to `storage/database.py`), with no
    "zero effect" claim;
  - adapter stage F1b and AI provenance V-P1…V-P3;
  - post-halt persistence policy by category (allowlist: the HALTED bookkeeping plus `heartbeat`, `scheduler`,
    `runner`).
- DEC-8.17b and DEC-8.21b PENDING; M-5 OPEN. Not committed; no code, DB, config or deploy change.

## 2026-10-08 — V2 Phase 8 P8.6F6 (closing P8.6R6 findings; documentation only)

- Agent: Claude. Branch `v2/phase8-execution`; baseline `f2f87be`. Complete P8.6R6 read; every finding checked
  against the code.
- `V2_PHASE8_P86_DESIGN.md`:
  - REX AI / floor reproduction (F1, A1–A4 from recommendations, base status and warnings; P1 / H1; rule versions;
    missing-value rules) and full pending-order inputs;
  - B-STRICT evidence-gap rule (any unevidenced economic write invalidates the whole period; day exclusion never
    applies to writes; no backfill), with B-QUARANTINE assessed;
  - R-HALT linearization (T_sig / T_h / T_ack; single-read admit point as the write start; per-operation coverage;
    race tests);
  - I-R1 replaced by I-R1a–d.
- M-5 OPEN. Not committed; no code, DB, config or deploy change. Phase 8 BLOCKED; HIGH-8.1 OPEN.

## 2026-10-08 — V2 Phase 8 P8.6F5 (closing P8.6R5 findings; documentation only)

- Agent: Claude. Branch `v2/phase8-execution`; baseline `f2f87be`. Complete P8.6R5 read; every finding checked
  against the code.
- `V2_PHASE8_P86_DESIGN.md`:
  - V1 fill gate (`current_equity` and `equity_at_submission` at 1 %) added to the coupling; the "sizing only" claim
    withdrawn;
  - REX completed (inputs → decisions → effects → evidence; AI statuses, `ai_healthy`, `paper_policy`, fill-gate and
    `submit_plan` inputs; not-evaluated paths);
  - atomicity alternatives A vs B (recommend B, PENDING);
  - `psh` defined over the `paper_state` tuple, stages ST0–ST10, G15 stage replay;
  - R-HALT CP1–CP9, bookkeeping, verifier-level recovery, I-R1 restated (M-5 OPEN);
  - A2 contract (X_P2/Y_P2 baseline, pinned DB path, backup-API archive, OAR-A, inode/nlink/symlink checks, flat
    proof);
  - decisions split into policy / implementation / operational levels (acyclic); R3-5 and R-21 corrected.
- No code, DB, config or deploy change; not committed. Phase 8 BLOCKED; HIGH-8.1 OPEN.

## 2026-10-08 — V2 Phase 8 P8.6F4 (closing P8.6R4 findings; documentation only)

- Agent: Claude. Branch `v2/phase8-execution`; baseline `f2f87be`. Complete P8.6R4 read.
- Grounding correction: the runtime sizes with V1 `riesgo.evaluar_trade_plan` (V2 `reserve_and_submit` is not
  wired); §1.9 corrected.
- `V2_PHASE8_P86_DESIGN.md`:
  - G14/G15 evidence contract (REX, a future observability-only runtime addition), covering not-evaluated runs;
    oracle and sequence replay;
  - T14 as a full 8-column row, an id partition with no gaps, explicit transition ids with `seq = MAX` checks;
  - multi-symbol sequential semantics documented unchanged;
  - continuity A1 / A2 / B comparison (recommend A2: new DB, fresh 10000 account);
  - exact post-halt activity, R-HALT-1…5 requirements; M-5 kept OPEN (partial);
  - M1–M10 table restored (dropped by P8.6F3); DEC-8.13…8.22 all PENDING.
- Not committed. Phase 8 BLOCKED; HIGH-8.1 OPEN; not certified.

## 2026-10-08 — V2 Phase 8 P8.6F3 (design correction after the complete P8.6R3; documentation only)

- Agent: Claude. Branch `v2/phase8-execution`; baseline `f2f87be`. All four audit reports (P8.5R2, P8.6R, P8.6R2,
  P8.6R3) received and reconciled. `V2_PHASE8_P86_DESIGN.md`:
  - H-1: closing-event attribution (E1–E7), origin run identity kept, `run_id` uniqueness; review_reports removed from
    the digest, with a frozen snapshot.
  - H-2: self-hash exclusion rule and a non-circular DAG; Owner-retained SSH-signed anchors; a digest-stability
    argument and the encoding invariant I-H6.
  - Shared equity (new HIGH): A vs B comparison; mixed-path segments TECHNICAL_ONLY; G1/G14.
  - Halt: control-plane procedure H1–H7.
  - Decisions DEC-8.13…8.22 all PENDING; traceability, invariants and re-audit readiness added.
- No code, DB, flag or deployment change; not committed. Phase 8 BLOCKED; HIGH-8.1 OPEN; not certified.

## 2026-10-08 — V2 Phase 8 P8.6F2 (targeted design remediation after P8.6R2; documentation only)

- Agent: Claude. Branch `v2/phase8-execution`; baseline `f2f87be`. `V2_PHASE8_P86_DESIGN.md`: H-1 history mapping
  by journal id (M1–M10, PRE_START quarantine, fail-closed), H-2 deterministic integrity (canonical JSON, SHA-256,
  membership T1–T13, PREPARE→SIGN→COMMIT→ANCHOR, crash recovery, verification V1–V6, stated limits), M-2 evidence
  completeness (STRICT/CALENDAR), M-5 operator table, experiment status axes FS/EX/PD/RS, G-8.INT counting rules;
  invariants and negative tests; items for independent validation. P8.6R2 report not attached. Not committed.

## 2026-10-08 — V2 Phase 8 P8.6F (design correction after P8.6R; documentation only)

- Agent: Claude. Branch `v2/phase8-execution`; baseline `f2f87be`. `V2_PHASE8_P86_DESIGN.md` revised: H-1/H-2
  (immutable hash-chained segments, per-segment full historical validation, separate opening/closing equity, external
  anchor, freeze amendments, per-segment 14-day counter), M-1…M-7, read-only experiment-state classification
  (NOT_STARTED/STARTED/ACTIVE/ENDED/INCONSISTENT), risk matrix, DEC-8.13…8.22 as proposals. The P8.6R report was not
  attached. No code, DB, flag or deployment change; not committed. Phase 8 BLOCKED; not certified.

## 2026-10-08 — V2 Phase 8 P8.6 (design only: per-symbol catch-up, experiment continuity, LOW-1)

- Agent: Claude. Branch `v2/phase8-execution`; baseline `f2f87be`. Design document `V2_PHASE8_P86_DESIGN.md` only;
  no code, config, flag, DB or deployment change; not committed (no commit authorization in P8.6).
- LOW-1 reproduced on temporary copies (unknown review decision -> gate CLEAR); fix proposed, not implemented.
- Owner decisions DEC-8.13 … DEC-8.22 requested. HIGH-8.1 OPEN for the runtime; Phase 8 BLOCKED; not certified.

## 2026-10-08 — V2 Phase 8 P8.4G (fixes for the two P8.5R HIGH findings)

- Agent: Claude. Branch `v2/phase8-execution`; baseline `b5a8c3c`; final SHA = the commit that adds this entry.
- FIX A `1dc82c8` (DEC-8.11): `persistent_write_probe` (BEGIN IMMEDIATE + main table + ROLLBACK, schema/version
  unchanged, OS write access) replaces the TEMP probes of `cloud_preflight` and `demo_runner.preflight`; read-only,
  permission or SQLite errors -> NOT_READY. `test_phase8_trading_db_preflight.py` (5).
- FIX B `87dfd62` (DEC-8.12): only ACCEPTED_FIRST_COMMITTED is final; effectively ESCALATED anomalies block the gate;
  append-only auditable review rows. `EscalationTests` (6); three earlier expectations explicitly superseded.
- Full suite 1080. No activation; HIGH-8.1 OPEN for the runtime; Phase 8 BLOCKED; not certified.

## 2026-10-08 — V2 Phase 8 P8.4F (fixes for the P8.5 independent review blockers)

- Agent: Claude. Branch `v2/phase8-execution`; baseline `0f67527`; final SHA = the commit that adds this entry.
- FIX1 `70ff008` (R2 HIGH): Evidence Store preflight uses a persistent write probe (BEGIN IMMEDIATE + main table +
  ROLLBACK, no residue) instead of a TEMP table; a read-only store fails closed.
- FIX2 `3d59ecc` (R3 MEDIUM): activation preview reports a pending gate bar only if it starts strictly after the
  order's as_of (`expected_status`), as the runtime does.
- FIX3 `e2ab0c5` (R4 HIGH): revision gate requires the Evidence DB and full coverage by `anomaly_id` (records carry
  the evidence anomaly id; dedup/review by id; BLOCKED on missing DB, unclassified, orphan or material unreviewed).
  P8.4 flag-OFF CLEAR assertion explicitly superseded.
- Tests +7 (FIX1 1, FIX2 1, FIX3 5; one assertion superseded). Full suite 1069. Same-class TEMP probe on the trading DB preflight reported,
  not changed. Per-symbol catch-up proposal documented, not implemented. Nothing activated; HIGH-8.1 OPEN for the
  runtime; Phase 8 BLOCKED; not certified.

## 2026-10-08 — V2 Phase 8 P8.4 Batch 3 (R4 REVISION visibility + pre-DEMO gate)

- Agent: Claude. Branch `v2/phase8-execution`; previous SHA `fc5f8b6`; final SHA = the commit that adds this entry.
- `runtime/revision_review.py` (classification MATERIAL/non-material, deduplicated EVIDENCE_REVISION journal rows,
  system_state summary, Owner review, read-only pre-DEMO gate + CLI); `runtime/service.py` (flag-ON-only hook via
  _audit_safely). P8.1B scenario 17 assertion explicitly superseded (LOW-8.6 resolved by R4).
- `test_phase8_revision_review.py` (6). Full suite 1062. No activation; HIGH-8.1 OPEN for the default runtime;
  Phase 8 BLOCKED. Open risks and the copied-DB simulation procedure documented.

## 2026-10-08 — V2 Phase 8 P8.4 Batch 2 (R3 read-only activation preview)

- Agent: Claude. Branch `v2/phase8-execution`; previous SHA `4fe10bd`; final SHA = the commit that adds this entry.
- `replay/activation_preview.py` (offline, read-only: backup-API copies, source hashes, independent Decimal oracle;
  watermarks, historic missed SL/TP report-only, catch-up bars, expected closes/PnL, pending gate bars, REVISIONs,
  risks) and `test_phase8_activation_preview.py` (5: prediction equals a real flag-ON cycle on a separate copy).
  Full suite 1056. No runtime change; no activation.

## 2026-10-08 — V2 Phase 8 P8.4 Batch 1 (R1 activation route + R2 evidence preflight; flag OFF)

- Agent: Claude. Branch `v2/phase8-execution`; previous SHA `8d8f98e`; final SHA = the commit that adds this entry.
- `runtime/config.py`: `from_env` enables catch-up only for `AI_FLOOR_V2_POSITION_CATCH_UP="1"` + a separate evidence path;
  ambiguous values fail closed; `catch_up_storage_checks` (fail-closed Evidence Store preflight, ON only).
  `runtime/cloud.py` / `runtime/demo_runner.py`: preflights include those checks (OFF reports unchanged).
- `test_phase8_activation_route.py` (10). Full suite 1051. P8.2 independent verdict recorded; author skip-count
  statement corrected (CI: 1 environmental skip). No activation; HIGH-8.1 OPEN for the default runtime.

## 2026-10-08 — V2 Phase 8 P8.3 (HIGH-8.1 closure preparation; no activation)

- Agent: Claude. Branch `v2/phase8-execution`; previous SHA `0744868`; final SHA = the commit that adds this entry.
  Tests and docs only; no production code changed; no flag activated; no operational DB touched.
- `test_phase8_activation_simulation.py` (6): first-activation simulation on temporary DBs. Missed touches before
  activation are NOT retroactively corrected (watermark); touches since the last flag-OFF cycle close at the true
  bar; pending orders, REVISION detection, P&L reconciliation and rollback.
- Doc P8.3: diagnosis (A), minimal plan R1-R5 (B), activation risks (C), isolated simulation procedure (D), REVISION
  handling (E), certification conditions (F), DEC-8.6..8.10 (G). Recommendation: activation NO-GO now; Phase 8
  BLOCKED; P8.2 report not available to the agent.

## 2026-10-07 — V2 Phase 8 P8.1B (isolated certification of the chronological SL/TP catch-up)

- Agent: Claude. Branch `v2/phase8-execution`; previous SHA `0bb6927` (P8.1A); final SHA = the commit that adds
  this entry. Tests only; `v2_position_catch_up` ON only inside temporary test databases; runtime defaults unchanged.
- `test_phase8_catch_up_certification.py` (14 methods: 11 deterministic intermediate-touch/gap/same-bar cases vs an
  independent Decimal oracle, flag-OFF contrast, cadence jump, repeated cycle, pending interplay, evidence failure,
  AI failure, 40 randomized oracle sequences, full traceability chain, provider revision, and real-process crash
  before/after the close commit and a two-process race).
- HIGH-8.1: evidence supports closure for the flag-ON path (pending P8.2 independent confirmation); it remains OPEN
  for the default flag-OFF runtime. New LOW-8.6 (revisions visible only in evidence anomalies). Activation gate
  documented, nothing activated.

## 2026-10-07 — V2 Phase 8 P8.1A (adversarial execution tests, tests only)

- Agent: Claude. Branch `v2/phase8-execution`; previous SHA `c5ba9d5` (P8.0); final SHA = the commit that adds this
  entry. No production code changed; all flags OFF.
- `test_phase8_adversarial.py` (12: SQLite failure matrix, fill transitions, scheduler/locks, conflicts, PAPER
  safety, rollback fail-closed + restore idempotency) and `test_phase8_process_races.py` (4 real-process: crash
  after/before submit commit, same-slot race, live-run recovered by another process).
- Results: no phantom or duplicate order in any scenario. DEC-8.3 investigation documented (fail-stop accepted;
  optional truthfulness tweak needs authorization); LOW-8.5 Store not closed on fail-closed startup. Rollback
  procedure (DEC-8.4) and certification separation (DEC-8.5) documented. HIGH-8.1 remains OPEN for the default runtime.

## 2026-10-07 — V2 Phase 8 P8.0 (Execution / Fill / Trade Manager: audit and certification plan)

- Agent: Claude. Branch `v2/phase8-execution` from `main` `2753130d22abc33e12caf766e8ed5dfba17a8b70`; final SHA = the
  commit that adds this entry. Audit only; no production code changed; no runtime activation.
- `V2_PHASE8_EXECUTION.md` (architecture map, F08-T01..T17 matrix, findings, P8.1 batches, P8.2 gate, rollback,
  DEC-8.1..8.5); `test_phase8_execution_characterization.py` (4 tests: finish() DB-failure fail-stop + recovery,
  startup orphan / quantity-mismatch refusal, pending without time-in-force).
- HIGH-8.1: the default runtime evaluates SL/TP only on the newest 5m bar per cycle (the certified catch-up is OFF).
  Status: **READY FOR OWNER DECISIONS**.

## 2026-10-07 — V2 Phase 7 P7.1F (P7.2 FAIL correction: late AI response after the cycle budget)

- Agent: Claude (author; not the reviewer). Branch `v2/phase7-ai-agent-floor`; failed P7.2 candidate
  `564a4276698d2229fd1afda6cb91d784cba358a8`; final SHA = the commit that adds this entry.
- P7.2 independent certification: **FAIL** (HIGH: a valid response completing after the 120 s AI cycle budget was
  accepted and left `paper_policy` True).
- `ai/resilience.py`: post-call deadline re-check; late responses fail closed as `AI_TIME_BUDGET_EXHAUSTED`
  (`late_response_rejected`), boundary `remaining <= 0` = exhausted. `ai/runtime.py` / `ai/call_audit.py`: late-response
  fields and truthfully consumed usage in the audit record.
- New `test_phase7_ai_budget_boundary.py` (9; 5 fail on 564a427). Full suite 1001/1001. Fail-closed removal of
  eligibility only; no authority, economic, schema or runtime-activation change. Status: **READY FOR P7.2
  RE-CERTIFICATION**.

## 2026-10-07 — V2 Phase 7 P7.1 Batch C (resilience, health/recovery, alerts OFF)

- Agent: Claude. Branch `v2/phase7-ai-agent-floor`; previous SHA `41d7f92` (Batch B); final SHA = the commit that
  adds this entry.
- `ai/provider_health.py` (READY/DEGRADED/FAILED/UNKNOWN, recovery events), `ai/resilience.py` (per-cycle
  non-transient short-circuit + AI time budget; fail-closed only), `ai/alerts.py` (typed, deduplicated, OFF by
  default), `ai/openai_provider.py` (optional deadline caps attempts/retries), `runtime/config.py` +
  `runtime/service.py` (`v2_ai_resilience` flag, OFF, health events via `_audit_safely`).
- Tests: `test_phase7_ai_resilience.py` (12). Full suite 992/992. Economic behavior, AI authority, schema and runtime
  activation unchanged. Status: **P7.1 READY FOR P7.2 INDEPENDENT REVIEW**.

## 2026-10-07 — V2 Phase 7 P7.1 Batch B (durable AI_CALL observability)

- Agent: Claude. Branch `v2/phase7-ai-agent-floor`; previous SHA `2ab5e79` (Batch A).
- `ai/call_audit.py` (AI_CALL records, evidence fingerprint, estimated cost, observational soft budgets),
  `ai/openai_provider.py` (sanitized per-call attempts/response id), `ai/runtime.py` (call timing + fingerprint),
  `runtime/review.py` (provider-reported usage per agent), `runtime/config.py` + `runtime/service.py`
  (`v2_ai_call_audit` flag, OFF, observability-only hook).
- Tests: `test_phase7_ai_call_audit.py` (11). Full suite 980/980. No economic or authority change.

## 2026-10-07 — V2 Phase 7 P7.1 Batch A (typed AI outcomes + ai_availability)

- Agent: Claude. Branch `v2/phase7-ai-agent-floor`; starting SHA `6f4f68c929df28fa5863d0a689bb5e38d6e6967b`.
- `ai/outcomes.py` (typed taxonomy, non-authoritative availability); `ai/runtime.py` (typed `ai_outcome:` warning
  appended, AuditLog outcome/error_kind/http_status); `ai/contracts.py` + `ai/orchestrator.py` (`ai_availability`);
  `runtime/review.py` (agent outcome + availability in the review). No gate reads any of it; final_status unchanged.
- Tests: `test_phase7_ai_outcomes.py` (9); two P7.0 characterization assertions explicitly superseded (DEC-7.1).
  Full suite 969/969.

## 2026-10-07 — V2 Phase 7 P7.0 (AI Agent Floor: audit, characterization, design gate)

- Agent: Claude. Branch `v2/phase7-ai-agent-floor` from `main` `405df6a8b18172cd94da23b9e48380a4405ba8cd`;
  final SHA = the commit that adds this entry. Audit only; no production code changed; no runtime activation.
- `V2_PHASE7_AI_AGENT_FLOOR.md` (architecture, agent contracts, provider taxonomy, authority matrix, fail-closed,
  retries, token/cost observability, health state machine, incident mapping, DEC-7.1..7.11, P7.1 plan, P7.2 gates);
  `test_phase7_ai_characterization.py` (15 tests, no live provider calls). Legacy V1 Phase 7 artifacts untouched.
- Key finding (HIGH, operational): typed provider failure kinds (quota vs rate limit vs auth vs timeout) are not
  persisted. No AI authority violation found. Status: **READY FOR OWNER DECISIONS**.

## 2026-10-07 — V2 Phase 6 P6.1E (same-run candidate identity: immutable run claim)

- Agent: Claude (author; not the reviewer). Branch `v2/phase6-multi-setup-conflict`; starting SHA
  `6bcf7cc0b732c39c5096d1bddeea5ae14a0a252e` (failed review); final SHA = the commit that adds this entry.
- New `execution/candidate_identity.py`: canonical fingerprint `V2_P6_CANDIDATE_1` and the immutable, non-economic
  `RUN_CANDIDATE_CLAIM` (one BEGIN IMMEDIATE, schema 3, no DDL). `execution/conflict_path.py`: claim before any
  decision; mismatch → `RUN_ID_CANDIDATE_MISMATCH`; pre-claim history → `RUN_ID_IDENTITY_UNKNOWN`; claim re-verified
  in decision transactions; reconciliation refuses non-matching orders/decisions; P6.1D pre-save re-read removed.
- New `test_phase6_candidate_identity.py`, `test_phase6_candidate_race.py` (real processes; fails on 6bcf7cc,
  passes now). Runtime, storage, Phase 5 unchanged; REAL DISABLED; NAS100 OFF. Rollback MEDIUM still pending.
  Status: **READY FOR INDEPENDENT DELTA REVIEW**.

## 2026-10-06 — V2 Phase 6 P6.1D (P6-STALE-01 correction: journal-safe stale outcomes)

- Agent: Claude (author; not the reviewer). Branch `v2/phase6-multi-setup-conflict`; starting SHA
  `7648eb9c52ab123a38f256a845d3661772df317b` (failed P6.2); final SHA = the commit that adds this entry.
- `execution/conflict_path.py`: after a double stale the durable same-run outcome (order / decisive decision) wins
  (`DUPLICATE_RUN`, nothing appended); otherwise ≤ 1 sanitized non-decisive `CONFLICT_ATTEMPT_STALE` row per run
  (no provisional order_id). `commit_decision_rows` also refuses when the run already has an order; `DUPLICATE`
  reconciles to the durable outcome.
- New `test_phase6_stale_regression.py` (5 real-process tests; fails 5/5 on 7648eb9, passes after the fix).
- Runtime, storage, Phase 5 unchanged; schema 3; REAL DISABLED; NAS100 OFF. Status: **READY FOR INDEPENDENT DELTA
  REVIEW**.

## 2026-10-06 — V2 Phase 6 P6.1 (conflict engine, durable setup_id, atomic conflict + Risk V2 path)

- Agent: Claude (author; not the reviewer). Branch `v2/phase6-multi-setup-conflict`; starting SHA
  `f83b63c70bfc6ba35e7ecf4afc1c977272b5d97c`; final SHA = the commit that adds this entry.
- New: `execution/conflict_engine.py` (pure classification, `V2_P6_CONFLICT_1`), `execution/conflict_path.py`
  (conflict + Risk V2 + reservation in one guarded save; `CONFLICT_DECISION` rows), `test_phase6_conflict_engine.py`,
  `test_phase6_conflict_concurrency.py` (real multi-process A–L).
- Changed: optional `setup_id` on `PaperOrder`/`PaperPosition` (omitted when None; schema 3), broker fill inherits it,
  `storage/codec.py` optional-identity omission, `execution/risk_reservation.py` extracts `prepare_reservation`
  (Phase 5 behavior identical), `replay/conflict_audit.py` uses the engine, one P6.0 characterization assertion
  explicitly superseded by DEC-6.1, `V2_PHASE6_MULTI_SETUP_CONFLICT.md` P6.1 section.
- Replay reproduces P6.0 exactly (21 / 1,020 / 882 / 17 / pending 0). Runtime unchanged; no flag; REAL DISABLED;
  NAS100 OFF. Status: **READY FOR INDEPENDENT REVIEW**.

## 2026-10-06 — V2 Phase 6 P6.0 (multi-setup / position conflict: audit, characterization, owner decisions)

- Agent: Claude. Branch `v2/phase6-multi-setup-conflict` from `main` `b3e93dfcff06233a7f0d22748d626e9a4b8d57bf`;
  final SHA = the commit that adds this entry. Audit only; no production code changed; no runtime behavior changed.
- `V2_PHASE6_MULTI_SETUP_CONFLICT.md` (behavior map, data model, setup_id, taxonomy, Risk V2 integration,
  concurrency, observability, replay, DEC-6.1..6.11, P6.1 plan); `test_phase6_conflict_characterization.py`
  (12 tests); `replay/conflict_audit.py` (offline, observational).
- Findings: same-symbol multi-position structurally unsafe (latent HIGH); pending progression coupled to the
  current-cycle analysis (HIGH design constraint); setup_id is opportunity identity, not thesis identity.
- REAL DISABLED; NAS100 OFF; schema 3; runtime OFF. Status: **READY FOR OWNER DECISIONS**.

## 2026-10-06 — V2 Phase 5 P5.1C (certification-blocker correction: durable pending-risk policy identity)

- Agent: Claude (author; not the reviewer). Branch `v2/phase5-risk-engine`; starting SHA
  `a71688ee4279f2257a72d921a8231290a8782b21`; final SHA = the commit that adds this entry.
- HIGH fixed: pending reservations no longer assume 8/7. `PaperOrder.risk_policy_version` (additive, omitted when
  None; schema 3), registry in `core/risk_policy.py`, stamping in `execution/risk_reservation.py`, identity-bound
  reservation and `UNKNOWN_PENDING_RISK_POLICY` in `execution/risk_engine_v2.py`, stamped-order fill binding in
  `execution/paper_broker.py`, codec omission in `storage/codec.py`, audit stamping in `replay/risk_audit.py`.
- Docs: open risk renamed entry-basis loss to stop (no "never understates" claim); P5.1C section C1–C8.
- Tests: reviewer HIGH regression on the real 2.30% cap, restart/reload identity, unknown legacy, fixed-3R happy
  path (1.00/0.75/0.63/0.25%), fill binding, 4 new multi-process cases.
- REAL DISABLED; NAS100 OFF; schema 3; runtime not wired/activated. Status: **READY FOR INDEPENDENT DELTA REVIEW**.

## 2026-10-06 — V2 Phase 5 P5.1 (Risk Engine V2 implementation, DEC-5.1 → DEC-5.8)

- Agent: Claude (author; not the reviewer). Branch `v2/phase5-risk-engine`; starting SHA
  `9c9e9817deaeb1c17f7cf946f5c20b535c8a7113`; final SHA = the commit that adds this entry.
- New: `core/risk_policy.py` (versioned policy `V2_P5_RISK_1`, derived 8/7), `execution/risk_engine_v2.py` (pure
  portfolio-aware Risk: conservative equity, 1% / 100% notional sizing, open + pending + proposed ≤ 2.30%, one per
  symbol, 5% drawdown gate, traceability record), `execution/risk_reservation.py` (atomic reservation = PENDING
  order via B2.3A CAS, run_id idempotency), `replay/risk_audit.py`, `test_phase5_risk_engine.py`,
  `test_phase5_risk_concurrency.py` (real multi-process cases A–E).
- Changed: `execution/paper_broker.py` DEC-5.7 fill money rule for fixed 3R (V1 and policy D unchanged);
  `test_phase5_risk_characterization.py` H1 assertion explicitly superseded; `V2_PHASE5_RISK_ENGINE.md` P5.1 section.
- Replay: the old 1% cap rejected 523/1,940 fills; DEC-5.7 rejects 0 money fills; R:R ≥ 2.50 vs 8/7 disagreements 0.
- REAL DISABLED; NAS100 OFF; schema 3; runtime not wired/activated. Status: **READY FOR INDEPENDENT REVIEW**.

## 2026-10-06 — V2 Phase 5 P5.0 (Risk Engine V2 audit & owner-decision package)

- Agent: Claude. Branch `v2/phase5-risk-engine` from `main` `3edb64804cfc4b1432dbc79aa7ed3d810be4e558`; final SHA
  = the commit that adds this entry. Audit/design only; no production code changed.
- `V2_PHASE5_RISK_ENGINE.md` (authority map, F05 gap matrix, sizing, portfolio, drawdown, correlation, invalid
  geometry, abnormal market, concurrency, architecture); `test_phase5_risk_characterization.py` (8 tests).
- Finding: the broker's hard-coded 1% money-at-risk cap rejects 27.4% of DEC-4.7-accepted fills in replay.
- REAL DISABLED; NAS100 OFF; schema 3; runtime OFF. Status: **READY FOR OWNER DECISIONS**.

## 2026-10-06 — V2 Phase 4 DEC-4.7 (fixed-3R fill execution floor 2.50R)

- Agent: Claude. Branch `v2/phase4-trade-planner`; starting SHA `de24ccd771dd28a8506fc7be3808ca9ca6bef45a`;
  final SHA = the commit that adds this entry.
- `core/rr_contract.py`: `FILL_LIMITS[POLICY_V2_F3] = 2.50` (execution tolerance; planning stays exactly 3R).
  `execution/paper_broker.py`: V2 fill check with explicit reasons (`fill_rr_below_minimum`,
  `fill_invalid_geometry`) and full fill telemetry; V1 fill gate byte-identical. `replay/fill_audit.py`: strict vs
  DEC-4.7 comparison (vectorized). `test_phase4_fixed_3r.py`: DEC-4.7 boundary matrix (LONG/SHORT, exact 2.50).
- Replay: fill rejection 47.37% -> 1.55% (runtime NEXT_CYCLE model). REAL DISABLED; NAS100 OFF; Phase 4 runtime
  OFF; schema 3; Phase 3 unchanged. Status: **READY FOR INDEPENDENT PHASE 4 REVIEW** (not certified).

## 2026-10-06 — V2 Phase 4 DEC-4.6 (fixed 3R policy) and fill-geometry audit

- Agent: Claude. Branch `v2/phase4-trade-planner`; starting SHA `944f29f40329788a554b8cbe4f781bd4e20d5d56`;
  final SHA = the commit that adds this entry. P4.1B superseded (stopped, not committed).
- `core/rr_contract.py` (`POLICY_V2_F3`, provisional `FILL_LIMITS`), `agents/target_planner.py`
  (`plan_fixed_3r`), `floor/orchestrator.py` (opt-in policy), `riesgo.py` (`crear_configuracion_riesgo_fixed_3r`),
  `ai/provider.py` (contract gate), `execution/paper_broker.py` (fill-geometry trace; V1 unchanged),
  `replay/engine.py` (fill limits), new `replay/fill_audit.py`, `test_phase4_fixed_3r.py`.
- Fill audit: ~47% fill rejection is sign-driven (every adverse tick) under both fill models; DEC-4.7 required.
- REAL DISABLED; NAS100 OFF; Phase 4 runtime OFF; schema 3. Phase 3 not reopened. Status: **DEC-4.7 REQUIRED**.

## 2026-10-06 — V2 Phase 4 P4.1A (Target Policy Lab, offline, DEC-4.5 option a)

- Agent: Claude. Branch `v2/phase4-trade-planner`; starting SHA `36d7fc5da1d15149b9be1de2570c2bb4a643f32d`;
  final SHA = the commit that adds this entry. Offline only; no production code changed.
- New `replay/lab.py` (pre-registered variants D0–D4, split, selection rule; sha256 `81e30c9c…c114`),
  `replay/lab_run.py` (15-minute resumable runner), `replay/lab_report.py` (protocol-ordered report),
  `test_phase4_lab.py` (lookahead and invariant tests).
- Result: D0 0, D1 7, D2 53, D3 5 tradeable of 1,941 valid setups (12 months, 15-minute cadence); D2 selected on
  discovery (32) and confirmed frequency on holdout (21); observational outcomes stop-dominated. Status:
  **READY FOR OWNER DECISION**. REAL DISABLED; NAS100 OFF; Phase 4 runtime OFF; schema 3.

## 2026-10-06 — V2 Phase 4 P4.1 (Policy D, single R:R contract, replay foundation)

- Agent: Claude. Branch `v2/phase4-trade-planner`; starting SHA `f862176d6660b81a8574d8ba8007fb1504b7e402`
  (P4.0); final SHA = the commit that adds this entry. Owner decisions DEC-4.1..4.4 recorded.
- New `core/rr_contract.py` (single R:R authority), `agents/target_planner.py` (Policy D, explicit opt-in),
  `replay/` (separate Replay Store, acquisition, lookahead-free engine, comparison). Changed: `riesgo.py`
  (recompute R:R for every plan; Phase 4 config), `floor/orchestrator.py` (`planner_policy`, default V1),
  `ai/provider.py` + `ai/agents/trade_reviewer_ai.py` (policy-aware deterministic gate; V1 unchanged),
  `execution/paper_broker.py` (`rr_policy`, default V1 expression), `core/contracts.py` and `runtime/review.py`
  (additive fields), `.gitignore` (`data/replay/`). Runtime cannot select Policy D.
- Fixed: Risk declared-R:R trust (DEC-4.2). Tests: new Phase 4 suites 28/28; oracle updated for DEC-4.2;
  mutations 12/12 killed. 12-month real-data replay: Policy D 0 plans (HIGH finding, owner decision).
- REAL DISABLED; NAS100 OFF; schema 3; System Health inactive. Status: **READY FOR INDEPENDENT REVIEW**;
  Phase 4 NOT certified.

## 2026-10-06 — V2 Phase 4 P4.0 (Trade Planner + Target/R:R design & owner decision package)

- Agent: Claude. Branch `v2/phase4-trade-planner` from `main` `b8b7493d91b37156e653d8ce7a8850a9abd82fb0`;
  final SHA = the commit that adds this entry. Design/audit only: no production code changed.
- `V2_PHASE4_TRADE_PLANNER.md`: V1 audit, evidence classification, invalidation-first design, policies
  0/A/B/C/D, bands, scenarios, fail-closed matrix, replay/metrics/certification plans, 4 owner decisions.
- `test_phase4_v1_planner_oracle.py`: frozen V1 planner/Risk/PAPER/AI/fill-gate outputs (6 tests).
- Full suite once 783 pass / 0 fail / 0 skip. REAL DISABLED; NAS100 OFF; V2 runtime not authorized;
  System Health inactive; schema 3. Status: **READY FOR OWNER DECISION**; P4.1 NOT STARTED.

## 2026-10-05 — V2 Phase 3 P3.2 (final regression, E2E, certification candidate)

- Agent: Claude. Branch `v2/phase3-setup-validator`; starting SHA
  `55e1585e9259d3dd456777d08ec31b64e482302a` (P3.1 accepted); final SHA = the commit that adds this entry.
- LOW fix (metadata only): evidence references are VALID only for lineage-valid reports whose bar is
  aligned to its timeframe and closed by as_of; otherwise UNAVAILABLE/INVALID with a reason, no bar.
- F03-T09: `test_setup_validator_regression.py` (verbatim V1 oracle, 17 cases, real Planner/Risk/AI).
  New `test_phase3_e2e.py` (real runtime). P3.1 `test_13` fixed (it compared None == None).
- Skip explained: the git-dependent V1 rollback test (environmental). Carry-forward: same-setup re-entry
  (owner policy), invalidation-window aging (pre-existing).
- Focused 29/29; Phase 2 targeted 143/143; mutations 10/10 killed. REAL DISABLED; NAS100 OFF; flag OFF;
  System Health inactive; schema 3. Status: **READY FOR INDEPENDENT CERTIFICATION** (Phase 3).

## 2026-10-05 — V2 Phase 3 P3.1 (Setup Validator V2 core)

- Agent: Claude. Branch `v2/phase3-setup-validator` from certified `main`
  `c7aaafb4ff0fe35c6985d7089d8ea85a144b2121`; final SHA = the commit that adds this entry.
- `agents/setup_validator.py`: frozen V1 decision (byte-identical) + structured explanation (checks,
  details, evidence refs, setup identity); `core/contracts.py`: optional `SetupAssessment.explanation`;
  `runtime/observability.py`: setup_id delegates to the validator (same values); `runtime/review.py`:
  review report carries the explanation. No schema change; `storage/database.py` untouched.
- Confidence not implemented (no defensible methodology). F03-T09/T11 not started.
- Tests: new `test_setup_validator_v2.py` 15/15; mutations 5/5 killed; full suite 767 pass / 0 fail /
  0 skip. REAL DISABLED; NAS100 OFF; V2 runtime activation not authorized; System Health inactive.
- Status: **READY FOR INDEPENDENT REVIEW**.

## 2026-10-05 — V2 Phase 2 B2.3D regression preservation (test-only)

- Agent: Claude. Branch `v2/phase2-market-evidence`; starting SHA
  `05afa4e0c64d5731d4f3a8fcfd31b7b237d9526c`; final SHA = the commit that adds this entry.
- New permanent `test_phase2_e2e.py`: the B2.3D deterministic end-to-end scenario, assertions
  unchanged from the certification run. No production code change.
- B2.3D PASS. H02 CLOSED (owner-accepted) for the V2 implementation under P1. Runtime activation NOT
  AUTHORIZED; flag OFF by default. Schema 3; REAL DISABLED; NAS100 OFF; System Health inactive.
- Status: **READY FOR FINAL INDEPENDENT PHASE 2 CERTIFICATION**.

## 2026-10-05 — V2 Phase 2 B2.3C (runtime pending orders via CurrentCycleGate, flag OFF)

- Agent: Claude. Branch `v2/phase2-market-evidence`; starting SHA
  `a5b1ce51a1fc109c1a43df4189f207c66f69012a`; final SHA = the commit that adds this entry.
- `runtime/service.py`: with the flag ON, pending orders progress only through B2.2
  `gate_pending_orders` with a `CurrentCycleGate` built from this cycle's real V1 values and the
  committed current Evidence bar; missing bar / evidence error / persistent STALE fail closed. The
  V1 session check is computed once into `session_open` (same expression). Flag OFF unchanged.
- Tests: new `test_runtime_pending_gate.py` 14/14 (real-process crash and contention); isolation
  tests updated. Mutations 6/6 killed; flag-OFF old/new byte-identical; full suite once 751 pass /
  0 fail / 0 skip.
- Schema 3; REAL DISABLED; NAS100 OFF; System Health inactive; H02 PARTIAL; B2.3D NOT STARTED.
  Status: **READY FOR INDEPENDENT REVIEW**.

## 2026-10-05 — V2 Phase 2 B2.3B (Evidence + position catch-up runtime wiring, flag OFF)

- Agent: Claude. Branch `v2/phase2-market-evidence`; starting SHA
  `5258e125f03eed7dda711ad9af090858cc5c0a83`; final SHA = the commit that adds this entry.
- `runtime/config.py`: `v2_position_catch_up` (default False, never from env) + `market_evidence_path`.
- `runtime/service.py`: with the flag ON, snapshot ingestion into the Evidence Store, then B2.1
  catch-up replaces the newest-bar TradeManager step; evidence failure / persistent STALE fails
  closed for PAPER economics (no fallback, no pending progress, no submission).
- Tests: new `test_runtime_catch_up.py` 15/15 (real-process crash and contention); isolation tests in
  `test_market_evidence.py`, `test_position_catch_up.py`, `test_stale_safe_writers.py` updated to the
  authorized flag-gated wiring. Mutations 6/6 killed; flag-OFF old/new byte-identical; full suite once
  737 pass / 0 fail / 0 skip.
- Schema 3; REAL DISABLED; NAS100 OFF; System Health inactive; H02 PARTIAL; B2.3C NOT STARTED.
  Status: **READY FOR INDEPENDENT REVIEW**.

## 2026-10-05 — V2 Phase 2 B2.3A (stale-safe runtime PAPER writers)

- Agent: Claude. Branch `v2/phase2-market-evidence`; starting SHA
  `a261f62aea8b52e4edb1c905c920693ecd35d30a`; final SHA = the commit that adds this entry.
- `runtime/service.py`: all runtime PAPER writers (bootstrap, legacy TradeManager, legacy pending,
  submit) use the B2.1 `expected_state` guard via `_guarded_paper_write`; one fresh recompute on
  STALE; submit fails closed as `STALE_PAPER_STATE` on changed eligibility/equity; later decisions
  never use a stale broker. Fixes a V1 cross-process lost update (XAU/EUR sharing one account).
- New `test_stale_safe_writers.py` 12/12 (pre-fix fails 9/12); mutations 4/4 killed; single-writer
  old/new equivalence byte-identical; full suite once 722 pass / 0 fail / 0 skip.
- No Evidence/catch-up/gate wiring; no flag; schema 3; System Health inactive; REAL DISABLED;
  NAS100 OFF; H02 PARTIAL. Status: **READY FOR INDEPENDENT REVIEW**.

## 2026-10-05 — V2 Phase 2 B2.2 F1 fix (fail closed on missing AI final status)

- Agent: Claude. Branch `v2/phase2-market-evidence`; starting SHA
  `4c7c956478acd24b5c26ccfa2acf8636c811d5e4`; final SHA = the commit that adds this entry.
- F1: `CurrentCycleGate.passed()` now requires a non-empty `str` `ai_final_status` before the
  unchanged V1 deny-list; None/empty/non-str never authorize evaluation. Tests `test_7b`/`test_7c`.
- Focused 26/26; B2.1 28/28; mutations 2/2 killed; full suite once 710 pass / 0 fail / 0 skip.
- No other changes. REAL DISABLED; NAS100 OFF; schema 3; H02 PARTIAL; B2.3 NOT STARTED.
- Status: **READY FOR F1-ONLY INDEPENDENT RE-REVIEW**. Phase 2 IN PROGRESS / NOT CERTIFIED.

## 2026-10-05 — V2 Phase 2 B2.2 (cycle-gated pending orders, isolated)

- Agent: Claude. Branch `v2/phase2-market-evidence`; starting SHA
  `8e880bfa09bb724c75eb5cd82de0534fc46fab63`; final SHA = the commit that adds this entry.
- Owner decision P1 APPROVED: no current cycle gate = no pending-order evaluation.
- Scope: new `execution/pending_order_gate.py` (`CurrentCycleGate`, `gate_pending_orders`), new
  `test_pending_order_gate.py`, Phase 2 doc section. Not wired into the runtime. No schema change.
- Intermediate bars journaled idempotently as `PENDING_NOT_EVALUATED` / `NO_CURRENT_CYCLE_GATE` in
  the existing journal; only the current gate's own bar reaches unchanged `process_next_bar`, only
  after `order.as_of`; stale gates are not current; evaluation persisted via B2.1 guarded save.
- Tests: focused 24/24; B2.1 28/28; mutations 4/4 killed; full suite once 708 pass / 0 fail / 0 skip.
- Trading semantics unchanged (fill/stop/target/quantity/economics/gates). REAL DISABLED; NAS100 OFF;
  H02 PARTIAL; B2.3 NOT STARTED (opt-in stale guard recorded as B2.3 activation gate).
- Status: **READY FOR INDEPENDENT REVIEW**, not accepted. Phase 2 IN PROGRESS / NOT CERTIFIED.

## 2026-10-05 — V2 Phase 2 B2.1 P1 concurrency correction

- Agent: Codex. Branch `v2/phase2-market-evidence`; clean/fetched starting SHA
  `8c99d7dfd1b726443c85b4ebc5ccb0004dec7579`; final SHA = this corrective commit.
- Reproduced A-computes / B-commits / A-resumes before production edits: two closed trades and
  POSITION_CLOSED events; account realized -10 versus persisted trade sum -20.
- Fix: immutable pre-computation PAPER snapshot compared with durable state inside the existing
  `save_paper` BEGIN IMMEDIATE. Mismatch returns False before writes; catch-up discards the computed
  transition and returns STALE. Whole-account/object comparison also excludes cross-symbol lost
  updates. SQLite serializes processes; no Python-only lock or Evidence Store transaction coupling.
- Files: `execution/position_catch_up.py`, narrow schema-neutral `storage/database.py` opt-in guard,
  new `test_position_catch_up_concurrency.py`, narrow `test_system_health.py` compatibility assertion,
  this changelog and `V2_PHASE2_MARKET_EVIDENCE.md`. Original B2.1 tests unchanged.
- Focused 28/28; includes two independent processes, progress/close, crash holding write transaction,
  repeated restarts, PnL reconciliation, other-symbol progress and bidirectional transaction isolation.
  Exactly 3 scratch mutants detected: no revalidation, stale watermark accepted, duplicate close path.
- Full local suite once: 683 pass / 1 failure / 0 skipped, 684 total. Only failure was the historical
  whole-file frozen hash gate. Updated it to permit only the authorized opt-in addition while keeping
  the original hash for every remaining byte; targeted compatibility rerun 2/2 PASS. No production
  edits after full run and no full rerun. Actual frozen V1 code also opens a guarded-close DB read-only
  and read-write, schema 3, one close/event, PnL -10 and equity 9990. Final-SHA Linux push CI pending.
- Windows sandbox temp-permission adjustment confined to external launcher; no skipped tests.
- Comparability: unchanged single-writer SL/TP/economics; removes invalid duplicate concurrent effects.
  No historical data repair. TradeManager, Paper Broker/pending orders, Risk, AI, Planner, providers,
  freshness, strategy, config and runtime unchanged; schema 3 preserved. REAL DISABLED; NAS100 OFF;
  H02 PARTIAL; B2.2/B2.3 NOT STARTED. No PR/merge/deploy. Phase 2 IN PROGRESS / NOT CERTIFIED.
- Status: **READY FOR INDEPENDENT RE-REVIEW**, not accepted/certified.

## 2026-10-05 — V2 Phase 2 B2.1 (position catch-up core, isolated)

- Agent: Claude. Branch `v2/phase2-market-evidence`; starting SHA
  `e12797701eb4184c47837bbe0c83388a86db60c2`; final SHA = the commit that adds this entry.
- Scope: `execution/position_catch_up.py` (`catch_up_position`), `test_position_catch_up.py`
  (19 tests), Phase 2 doc section. Not wired into the runtime.
- Invariant: per (position, closed 5m bar) either no effect commits and the bar stays eligible, or
  all effects plus `last_processed_at` commit in one existing `Store.save_paper` transaction.
  Watermark from the trading DB only; evidence read-only; fail closed on evidence failure.
- Tests: focused 19/19 (A–R incl. real-process crash before/inside/after a bar transaction and
  repeated crashes). Scratch mutations 5/5 detected (newest-bar-only, reversed ordering, watermark
  check removed, duplicate bar allowed, latest-bar fallback on evidence failure).
- Unchanged: `storage/database.py`, `execution/trade_manager.py`, `execution/paper_broker.py`,
  runtime, Risk, AI, Setup, Planner, providers, pending-order eligibility; trading DB schema 3.
- Safety: REAL EXECUTION = DISABLED; NAS100 = OFF. H02 PARTIAL. B2.2 and B2.3 not started.
  No PR, no merge, no deploy. Phase 2 IN PROGRESS / NOT CERTIFIED.

## 2026-10-05 — V2 Phase 2 Batch 1 final store hardening (M1 URI alias, M2 effective schema)

- Agent: Claude. Branch `v2/phase2-market-evidence`; starting SHA
  `dd9459f137b06589e869e847387afed1e12ada35`; final SHA = the commit that adds this entry.
  Independent re-review of `dd9459f`: M3 closed; M1 and M2 reopened (MEDIUM).
- M1: reproduced `trading_floor.db#evidence` initializing an empty protected `trading_floor.db`
  (raw path interpolated into a SQLite URI). `EvidenceStore` now resolves the path once, validates
  that target and opens exactly it: plain filename for read-write, `Path.as_uri()` (percent-encoded)
  for read-only; SQLite's `PRAGMA database_list` must report the same target before any write.
- M2: the schema contract now also refuses partial/extra UNIQUE indexes, partial or expression
  indexes, hidden/generated columns, foreign keys, affinity changes and (by a literal/comment-free
  keyword scan of the table definitions) CHECK, ON CONFLICT, non-BINARY COLLATE, STRICT,
  WITHOUT ROWID, AUTOINCREMENT. Harmless syntactic variants still open.
- Tests: focused 47/47 (was 43). Full suite 656/656 pass, 0 failed, 0 errors, 0 skipped. Scratch
  mutation checks 12/12 detected (raw URI, fragment bypass, partial indexes, CHECK, extra UNIQUE,
  triggers, collation, ON CONFLICT, generated columns, unsafe non-unique indexes, foreign keys,
  affinity).
- Unchanged: M3 crash tests, owner decisions A–E, Batch 2 trading-side idempotency gate (HIGH,
  OPEN; pending-order gate reason reconfirmed), H02 **PARTIAL**. `storage/database.py` unchanged,
  trading DB schema 3, no runtime wiring, no trading/risk/Paper Broker/provider/freshness/session/
  cadence change. REAL EXECUTION = DISABLED; NAS100 = OFF. No deploy, no merge, no PR, Batch 2 not
  started. Status: **PHASE 2 — IN PROGRESS / NOT CERTIFIED**.

## 2026-10-05 — V2 Phase 2 Batch 1 review fixes (M1–M3, decisions A–E)

- Agent: Claude. Branch `v2/phase2-market-evidence`; starting SHA
  `817a35947b305de6524b593c008d1c5fecc03c4a`; final SHA = the commit that adds this entry.
- M1: `EvidenceStore` refuses the trading DB by name (case-insensitive, after link/`..`
  resolution, Windows trailing dot/space and stream suffix ignored) and by identity (same file as a
  sibling trading DB; initialized trading DB under any name), before any connection or write,
  including an existing empty `trading_floor.db` / `TRADING_FLOOR.DB`.
- M2: an existing sidecar must match the schema contract read from SQLite metadata (columns, types,
  NOT NULL, primary-key membership, exact UNIQUE/PRIMARY KEY column sets with BINARY collation, no
  triggers); otherwise it is refused on open and left unchanged. Equivalent schemas are accepted.
- M3: the old pre-commit crash test actually crashed in the duplicate-T0 transaction; renamed to
  what it proves. New real-process test crashes after a genuine INSERT and before COMMIT (first
  and middle new bar); restart commits the bar exactly once, nothing lost or duplicated.
- `V2_PHASE2_MARKET_EVIDENCE.md`: owner-approved decisions A–E replace the open questions; Batch 2
  trading-side idempotency recorded as an OPEN HIGH gate (pending orders have no durable per-bar
  progress); V1 defect and `contiguous` (ingestion continuity != market-history completeness)
  stated precisely. H02 remains **PARTIAL**.
- Tests: focused 43/43 (was 39). Full suite 652/652 pass, 0 failed, 0 errors, 0 skipped. Scratch
  mutation checks: 8/8 detected (case-insensitive refusal, empty trading DB initialization, column
  validation, uniqueness validation, defective crash test, trigger check, hard-link identity,
  collation).
- Safety: only `storage/evidence_store.py`, its test and the Phase 2 doc changed (plus this entry).
  `storage/database.py` unchanged, trading DB schema 3, no runtime wiring, no trading, risk, Paper
  Broker, provider, freshness, session or cadence change. REAL EXECUTION = DISABLED; NAS100 = OFF.
  No deploy, no merge, no PR, Batch 2 not started. Status: **PHASE 2 — IN PROGRESS / NOT CERTIFIED**.

## 2026-10-05 — V2 Phase 2 Batch 1 (Market Evidence Engine foundation + H02 evidence processing)

- Agent: Claude. Branch `v2/phase2-market-evidence` (worktree `ai-market-system-phase2-evidence`);
  starting `main` SHA `1f3362f47cf2439f7d1c6df844a2a9f7656dee1b`; final SHA = the commit that adds
  this entry.
- Scope: isolated V2 market-evidence foundation. `data/market_evidence.py` (`MarketBar` contract,
  V1-frame adapter, `MarketEvidenceEngine`), `storage/evidence_store.py` (isolated MARKET EVIDENCE
  SQLite sidecar, application_id "V2ME", schema 1), `test_market_evidence.py` (39 tests),
  `V2_PHASE2_MARKET_EVIDENCE.md` (V1 path audit, design, limitations, owner decisions).
- H02 status: **PARTIAL**. Evidence processing complete and proven: every new closed bar, per
  stream, chronological, idempotent across overlap/retry/duplicate slot/restart, one bar per
  transaction, real-process crash/restart tests, gaps/late/revised bars recorded and never
  fabricated or overwritten. Not done: applying intermediate bars to 5m position management,
  SL/TP, pending orders and fills (runtime integration; owner decisions in the Phase 2 doc).
- Persistence decision: isolated sidecar; `trading_floor.db` not migrated (schema 3, byte-identical
  in tests).
- Tests: baseline 609/609 pass, 0 skipped. Focused 39/39. Full suite 648/648 pass, 0 failed,
  0 errors, 0 skipped. Scratch mutation testing (no file modified): newest-bar-only, reversed
  chronology, duplicate processing, in-memory-only recovery, skipped middle bar, duplicate commit
  after restart and forming-bar commit are all caught.
- Safety: no runtime wiring; no change to runtime, providers, config, freshness, sessions, cadence,
  setup/AI/prompts, risk, Paper Broker, execution, PnL or existing tests. SYSTEM HEALTH untouched
  and inactive. REAL EXECUTION = DISABLED; NAS100 = OFF. No deploy, no merge, no PR.
  Status: **PHASE 2 — IN PROGRESS / NOT CERTIFIED**.

## 2026-10-05 — V2 Phase 1 final PR polish (documentation + test only)

- Agent: Claude. Branch `v2/phase1-system-health`; starting SHA
  `0b6b6936965d704c9a6a9579664726345ee4d588`; final SHA = the commit that adds this entry.
- From the final independent re-review; no production code changed.
  1. `V2_PHASE1_SYSTEM_HEALTH.md`: H04 corrected to **PARTIALLY SATISFIED BY PHASE 1**
     (liveness/progress separation satisfied; bounded supervisor/recovery/shutdown behavior still
     open, mandatory, carried forward). AI-provider timeout observation consistency recorded as a
     second blocker before SYSTEM HEALTH runtime activation, next to synchronous SQLite latency.
  2. `test_phase1_hardening.py`: one regression test pins the existing timeout retry behavior
     (3 attempts at `retries=2`, configured timeout, unchanged backoff, final `CONNECTION_ERROR`)
     for every health-sink mode, closing the reviewer's surviving `timed_out` retry mutation.
  3. This changelog: Phase 1 Batch 1–3 history added from git evidence.
- Safety: REAL EXECUTION = DISABLED; NAS100 = OFF; trading DB schema 3. No deploy, no merge,
  Phase 2 not started, Phase 1 not certified.

## 2026-10-05 — V2 Phase 1 final hardening (SYSTEM HEALTH semantics)

- Agent: Claude. Branch `v2/phase1-system-health`; starting SHA
  `0a9687b9a78b8466903f29a667dcefc130d3116b`; final SHA = the commit that adds this entry.
- Purpose: three authorized observability fixes before final independent re-review.
  1. An explicitly `NOT_ALIVE` heartbeat never projects `HEALTHY` (H04: liveness != progress).
  2. A real OpenAI transport timeout is classified `TIMEOUT`, not `CONNECTION_ERROR`
     (`OpenAIProviderError.timed_out` evidence; provider kind, retries and exceptions unchanged).
  3. `NOT_CONFIGURED` is recorded as an `UNKNOWN` configuration state, never `HEALTHY` and never
     `UNKNOWN_PROVIDER_FAILURE`.
- Tests: `test_phase1_hardening.py` (22 focused tests: liveness A–E, timeout/connection/rate/
  billing/model/unknown classification, `NOT_CONFIGURED`, observer-failure isolation). Full suite
  608/608 pass, 0 skipped.
- Owner decisions recorded in `V2_PHASE1_SYSTEM_HEALTH.md`: H04 → Phase 1 (code/test evidence);
  H02 → mandatory Phase 2; H15 and deploy/build/config/run traceability → mandatory transversal V2;
  F01-T13 → Phase 1 representation only, Email Notification Engine → Phase 9; synchronous health
  SQLite persistence → blocker before SYSTEM HEALTH runtime activation.
- Safety: REAL EXECUTION = DISABLED; NAS100 = OFF; `storage/database.py` and trading DB schema 3
  unchanged; no trading, risk, execution or runtime behavior changed. No deploy, no merge,
  Phase 2 not started. Status: IMPLEMENTATION COMPLETE — PENDING FINAL CERTIFICATION.

## 2026-10-04 — V2 Phase 1 Batches 1–3 (history recorded 2026-10-05 from git)

Branch `v2/phase1-system-health` from `main` @ `2075e7f`. Test counts are Phase 1 test methods in
`test_system_health.py`, `test_health_probes.py` and `test_phase1_isolation.py` at each commit.

- `894def6` — Batch 1, SYSTEM HEALTH core (F01-T11 foundation, F01-T15..T19): per-component
  status, last success/error/check, consecutive errors, latency, heartbeat kept separate from
  progress, typed provider errors with legacy-name normalization, sanitized reasons. Initially an
  additive trading DB migration v3 → v4 (superseded by `43fdfc6`). 25 tests.
- `fbb883a` — Batch 1 review fix: `MODEL_UNAVAILABLE` and `CONNECTION_ERROR` kept as canonical
  error classes instead of `UNKNOWN_PROVIDER_FAILURE`. 27 tests.
- `43fdfc6` — Batch 1 owner decision: health persistence moved to an isolated sidecar
  (`storage/health_store.py`, application_id `V2HS`, schema 1) that refuses the trading DB;
  v3 → v4 migration reverted, `storage/database.py` byte-identical to the frozen V1 baseline
  (schema 3); frozen V1 code proven to open the trading DB after sidecar use. 30 tests.
- `a07ee5a` — Batch 2, component probes (F01-T01..T13, F01-T14 projection prep): read-only probes
  of trading DB evidence recorded only to the sidecar; email reported as `NOT_IMPLEMENTED`;
  exception-isolated observers not wired into the runtime; `record_state` for non-error
  conditions. 53 tests.
- `0a9687b` — Batch 3: passive no-op-by-default hooks (`runtime/health_hooks.py`) after the
  existing market-data verdict (F01-T02) and around `OpenAIProvider.generate` (F01-T04, result
  and exception unchanged); `ComponentErrorType`; read-only dashboard projection; F01-T20 PAPER
  scenario identical across six health modes. 62 tests.
- Safety throughout: REAL EXECUTION = DISABLED; NAS100 = OFF; no trading, risk, provider or
  execution behavior change; health sink never installed in the runtime; no deploy, no merge.

## 2026-10-02 — ISSUE-001/005 test contract and governance

- Reproduction: the full 523-test baseline suite had two failures because the
  cloud-runner test fixtures omitted `AI_FLOOR_GIT_COMMIT`; the runner rejected
  startup before the intended assertions.
- Change: cloud-runner fixtures now supply the full SHA of the commit that
  introduced the official freeze document. Added regression coverage that
  missing or malformed freeze identity remains fail-closed. No runtime code or
  CI workflow behavior changed.
- Governance: documented required `main` branch rules, independent review,
  successful `unit` CI, and PR/SHA/CI/deploy evidence. Added a PR template.
  GitHub branch protection remains an administrator setting and must be enabled
  before ISSUE-005 can be considered closed; no Render or production settings
  were changed.
- Comparability: test fixtures and governance documentation only; no trading,
  risk, execution, provider, prompt, or runtime behavior changed.

## 2026-09-25 — Authorized PAPER restart repair during Slack routing

- Reproduction: after a configuration-only redeploy of frozen commit 4428fc20,
  cloud startup rejected the existing experiment because experiment_not_started
  was required on every boot. User explicitly authorized this startup-only fix.
- Change: runtime/cloud.py accepts an existing experiment only when its freeze
  identity, account and durable run metadata match the active configuration.
  All other infrastructure/provider checks and the exclusive runner lock remain.
- Preservation: no trading logic, strategy, prompts, sizing, providers, sessions,
  cadence, freshness, economics or SQLite records are manually modified. The
  original freeze identity and start timestamp remain unchanged. The new commit
  is an operational repair, not a new trading baseline; record its deploy SHA
  separately from AI_FLOOR_GIT_COMMIT (the original experiment identity).
- Validation: baseline 509 tests pass with the required freeze environment;
  regression reproduces the rejected resume, then 513 tests pass. Existing
  Windows temporary-directory cleanup warnings occur after the successful suite.
  New tests cover unchanged durable state, identity/configuration drift and
  missing account/credentials. Production table hashes are compared after deploy.
- Comparability: no decision/execution rule changes. Restart resets process caches;
  repair is performed outside trading sessions. Any downtime crossing a scheduled
  slot must be recorded rather than backfilled. Do not clear experiment_started.

## 2026-09-19 — Experiment lifecycle

- `agent`: GitHub Copilot
- `task`: Añadir lifecycle durable e idempotente para el primer arranque autorizado del cloud runner.
- `lifecycle`: preflight es read-only; la marca se realiza solo tras adquirir el slot exclusivo y conserva `experiment_started_at_utc`, baseline SHA y freeze SHA.
- `safety`: no se modificaron estrategia, riesgo, prompts, proveedores, sesiones, cadence, freshness ni economía; no se añadió configuración que active Render, runner o scheduler.

## 2026-09-19 — Freeze oficial del experimento PAPER

- `status`: EXPERIMENT_FROZEN; baseline f5032baeb87766ad74905093c1b4195117995092.
- `economics`: USD, equity 10000, comisión/spread adicional/swap 0; fill al Open
  siguiente barra elegible y gaps actuales, aprobados expresamente por el usuario.
- `policy`: Solo fixes técnicos que invaliden experimento/integridad; cambios con
  impacto económico o decisional requieren evaluar nueva baseline y reinicio.
- `validation`: 507 tests OK; diff check y secret scan PASS. Este commit es
  exclusivamente documental y no cambia el ejecutable probado.
- `activation`: Runner/scheduler apagados; experimento no iniciado; Render sin
  desplegar la nueva baseline. Ver EXPERIMENT_FREEZE.md para pasos pendientes.

## 2026-09-19 — Auditoría final y preparación de freeze PAPER

- `agent`: Codex.
- `base`: f9ae6ce79deb9baaa0dab0faa0271e462599d843.
- `bugs`: Frescura/sesión solo por slot, ausencia de contratos en cloud,
  recuperación incompleta tras reinicio rápido, awareness FXMacroData omitido,
  y SESSION_SKIPPED contado por DAILY_SUMMARY. Reproducidos con fixtures offline.
- `fixes`: Doble gate temporal con reloj real; recuperación reciente solo bajo
  lock cloud exclusivo; awareness y conteo corregidos. Contratos PAPER aprobados
  con multiplier=1 y quantity grid inferior, sin modificar Risk Engine ni precios.
- `validation`: 489 tests baseline; 507 tests finales OK (18 nuevos);
  ver AUDIT_FREEZE.md y PAPER_EXECUTION_SPEC.md.
- `economics`: Usuario confirmó USD, equity 10000, comisión/spread adicional/swap
  0, fill al Open de siguiente barra elegible y gaps SL/TP existentes.
- `state`: Preparado para freeze oficial de código; sin activar runner/scheduler/
  experimento. Render sigue desplegado en f3af0c3; no se despliega en esta misión.

## 2026-09-19 — DAILY_SUMMARY y validación de notificaciones

- `agent`: Codex.
- `task`: Resumen del día UTC anterior completo desde SQLite: ciclos/símbolo,
  setups/riesgo, órdenes/posiciones PAPER, PnL/equity, problemas de proveedor,
  macro HIGH y estado operativo persistido. Contrato y ejemplo en DAILY_SUMMARY.md.
- `delivery`: Snapshot confirmado antes de Slack; deduplicación por día durable,
  incluso concurrente y tras reinicio; transporte fallido aislado del trading.
- `scope`: Solo supervisión y tests; sin cambios en estrategia, agentes/prompts,
  riesgo, gates, providers, sesiones ni ejecución PAPER. Sin activar experimento.
- `validation`: Baseline aislada 480 tests; final 489 tests OK, con 9 nuevos
  tests offline; Slack falso; git diff --check y secret scan por patrones.
- `workspace`: Cambios previos no committed de proveedores excluidos del commit.

## 2026-09-19 — Cloud preflight para FXMacroData certificado

- `agent`: Codex.
- `task`: Reconocer `fxmacrodata` como proveedor macro certificado cuando su clave existe, manteniendo `none` solo para infraestructura sin readiness de experimento.
- `safety`: PAPER only; runner/scheduler y experimento siguen apagados; ningún otro gate se relajó.
- `tests`: añadidos casos de FXMacroData con y sin credencial y preservado el caso `none`.

## 2026-09-19 — FXMacroData macro provider

- `agent`: Codex.
- `task`: Integrar y certificar calendario USD/EUR, announcements, predictions, changes y research/panel con caché, errores explícitos y no-lookahead por fetch/publicación/vintage.
- `decision`: `FXMACRODATA_CERTIFIED` live; adapter configurable y todavía no activo. El Blueprint conserva macro `none`.
- `safety`: runner/scheduler `0`, PAPER only; sin experimento, commit ni push.
- `tests_after`: 485 OK; certificación live PASS; `git diff --check` y secret scan OK.

## 2026-09-18 — Infraestructura cloud con macro diferido

- `agent`: Codex.
- `task`: Separar readiness de infraestructura y experimento, fijar macro efectivo `none`/`NO_DATA`, reforzar el gate del supervisor/runner, conservar una sola autoridad PAPER, redacción y límite de exportaciones, y retirar Finnhub de las variables del Blueprint activo.
- `decision`: INFRA_READY para despliegue controlado con montaje/entorno simulados; EXPERIMENT_READY=false por MACRO_PROVIDER_NOT_CERTIFIED. EODHD Free HTTP 403, sin adapter nuevo ni más consultas macro.
- `safety`: scheduler y runner apagados, real execution deshabilitada, sin despliegue, experimento, commit ni push.
- `tests_after`: 470 OK; `git diff --check` y secret scan OK; preflight simulado INFRA_READY/experiment_ready=false. Ver `AUDIT_POST_PHASE7.md`.

## 2026-09-18 — Evaluación del híbrido macro oficial

- `agent`: Codex.
- `task`: Implementar `OfficialMacroProvider` sobre calendarios ICS BLS/BEA/Eurostat y RSS Fed/BCE, con procedencia, precisión temporal, caché, aislamiento de fallos y evidencia en `ReviewReport`.
- `decision`: OFFICIAL_MACRO_INSUFFICIENT. BEA, Eurostat, Fed y BCE accesibles; BLS Access Denied. Los RSS monetarios no ofrecen agenda futura FOMC/BCE; Eurostat observado publica solo fecha. USD y EUR siguen PARTIAL.
- `safety`: Finnhub y FRED inactivos; macro `none` en Blueprint, scheduler apagado; sin despliegue, experimento, commit ni push.
- `tests_after`: 467 OK; `git diff --check` y secret scan OK; preflight NOT_READY por gate macro y entorno local. Ver `AUDIT_POST_PHASE7.md`.

## 2026-09-17 — Preparación cloud posterior a Fase 7

- `agent`: Codex.
- `task`: Preparar Render, persistencia durable, dashboard privado, Slack, evidencias compartidas y Finnhub Economic Calendar sin activar el experimento.
- `tests_before`: 447 OK.
- `tests_after`: 455 OK offline.
- `status`: READY_FOR_CLOUD_SETUP; Finnhub live sin certificar por HTTP 403 con la clave presente.
- `safety`: PAPER, scheduler y runner apagados; sin despliegue, mensajes Slack reales, commit ni push.

## 2026-09-17 — Evaluación FRED/ALFRED

- `agent`: Codex.
- `task`: Evaluar oficialmente FRED/ALFRED como fuente macro única para XAUUSD/EURUSD y endurecer el gate temporal.
- `decision`: FRED_INSUFFICIENT; calendario futuro solo por fecha, sin hora/zona, consenso ni importancia; FOMC/ECB no acreditados como cobertura completa. No se creó adapter activo ni se solicitó clave.
- `status`: Finnhub SUPPORTED/NOT_ACTIVE, macro provider `none`, sin despliegue, scheduler, experimento, commit ni push.
- `tests_after`: 459 OK; `git diff --check` y secret scan OK.

## 2026-09-17 — Fase 6D: Twelve Data activo

- `agent`: Codex
- `task`: Añadir Twelve Data como MarketDataProvider activo para la demo PAPER, con XAU/USD y EUR/USD en 5m/15m/1h; conservar Massive configurable/NOT_ACTIVE y NAS100 soportado/NOT_ENABLED.
- `tests_before`: 427 OK.
- `tests_after`: 435 OK en la suite final de cierre.
- `safety`: barras cerradas UTC, ticker exacto, validación OHLC, caché únicamente de datos actuales, freshness gate intacto, 429/5xx con reintentos acotados y sin exposición de credenciales. Scheduler y experimento de 14 días siguen apagados.
- `certification`: PASS de OpenAI `gpt-5.6-terra` y Twelve Data XAUUSD/EURUSD en 5m/15m/1h, 17 de septiembre de 2026. Ver `PROVIDER_CERTIFICATION.md` y `AUDIT_PHASE6D.md`.

## 2026-09-16 — Fase 6C

- `agent`: Codex
- `task`: Implementar runtime PAPER durable con SQLite, scheduler, recovery, health y compuerta final de ejecución.
- `tests_before`: 389 OK.
- `tests_after`: 405 OK.
- `files_created`: `storage/`, `runtime/`, `test_runtime.py`, `OPERATIONAL_RUNTIME_SPEC.md`, `AUDIT_PHASE6C.md`.
- `files_modified`: `.gitignore`, `ui/adapters.py`, `ui/state.py`, `ui/app.py`, `ui/pages/journal.py`, `ui/pages/system.py`, `ARCHITECTURE.md`, `ROADMAP.md`, `UI_SPEC.md`, `CHANGELOG_AGENT.md`.
- `safety`: PAPER only; `AI_CAUTION` bloquea progresión incluso con riesgo APPROVED; datos stale, barras abiertas y fallos bloquean nuevos paper orders.
- `next_phase`: preparación Fase 7, no implementada.

## 2026-09-16 — Fase 6B

- `agent`: Codex
- `task`: Implementar Hybrid Trading Floor UI en Streamlit y Plotly, preservando `app.py` legacy.
- `tests_before`: 381 OK.
- `tests_after`: 389 OK.
- `files_created`: `ui/`, `test_ui.py`, `requirements-ui.txt`, `UI_SPEC.md`, `AUDIT_PHASE6B.md`.
- `files_modified`: `ROADMAP.md`, `CHANGELOG_AGENT.md`.
- `integration`: `FloorRunReport → AIFloorReport → FloorViewModel`; renderers de solo lectura.
- `safety`: PAPER MODE, REAL EXECUTION DISABLED, RiskDecision como única autoridad, SAMPLE / DEMO aislado.
- `next_phase`: Fase 6C, no implementada.

## 2026-09-16

- `timestamp`: 2026-09-16
- `agent`: GitHub Copilot
- `phase`: Fase 6A — AI Agent Runtime
- `task`: Construir el motor de agentes IA advisory sobre el Trading Floor determinista existente, sin reemplazarlo.
- `tests_before`: 315 tests OK.
- `tests_after`: 381 tests OK.
- `files_created`: `ai/__init__.py`, `ai/contracts.py`, `ai/provider.py`, `ai/runtime.py`, `ai/prompts.py`, `ai/orchestrator.py`, `ai/agents/__init__.py`, `ai/agents/structure_ai.py`, `ai/agents/liquidity_ai.py`, `ai/agents/macro_ai.py`, `ai/agents/setup_reviewer_ai.py`, `ai/agents/trade_reviewer_ai.py`, `test_ai_contracts.py`, `test_ai_provider.py`, `test_ai_runtime.py`, `test_ai_agents.py`, `test_ai_reviewers.py`, `test_ai_orchestrator.py`, `AI_RUNTIME_SPEC.md`, `AUDIT_PHASE6A.md`.
- `files_modified`: `ARCHITECTURE.md`, `TRADING_FLOOR_SPEC.md`, `ROADMAP.md`, `CHANGELOG_AGENT.md`.
- `provider_abstraction`: `AIProvider.generate(request) -> AIResponse`; `DeterministicAIProvider` es el proveedor por defecto (sin red, sin API keys) y `FakeAIProvider` es el doble de prueba; un proveedor LLM real puede añadirse después sin tocar Risk Engine, Paper Broker ni scouts.
- `grounding_policy`: `validate_ai_response` rechaza cualquier respuesta con `run_id`, `symbol`, `agent_name`, `as_of`, `bias`, `recommendation` o `confidence` fuera de lo esperado, o que cite un `evidence_id` no presente en el `AIRequest`.
- `failure_isolation`: una excepción del proveedor se captura y se convierte en `AIResponse(status="ERROR")` local; el resto del run determinista continúa.
- `cost_control`: si no hay evidencia determinista utilizable, no se invoca al proveedor y se retorna `NO_DATA` directamente.
- `authority_policy`: `ai/orchestrator.py` compone sobre un `FloorRunReport` ya calculado por `floor/orchestrator.py` (no lo modifica); `NO_SETUP`, `WATCH` y `RISK_REJECTED` deterministas nunca se convierten en un estado ejecutable; un `PLAN_READY` con revisión IA adversa (`DISAGREE`/`REJECT_RECOMMENDATION`) se reporta como `AI_CAUTION` sin alterar el `RiskDecision` original.
- `immutability`: `MarketBar`, `TradePlan`, `RiskDecision` e `InstrumentSpec` son dataclasses frozen (cualquier intento de escritura lanza `FrozenInstanceError`); `PaperAccount` solo se expone a la capa IA mediante `ai.runtime.snapshot_account`, una copia profunda de solo lectura.
- `audit_log`: estructura en memoria con `run_id`, agente, versión de prompt, IDs de evidencia, respuesta, resultado de validación y metadata del proveedor; sin API keys ni credenciales. Persistencia durable diferida a Fase 6C.
- `real_execution_check`: REAL_EXECUTION = DISABLED; `ai/` no importa `execution.paper_broker` ni `execution.trade_manager`.
- `warnings`: warnings legacy de Streamlit/pandas preexistentes; sin red, broker ni dinero real.
- `known_debt`: sin proveedor LLM real conectado (deliberado), sin scheduler, sin persistencia durable del audit log.
- `next_phase`: Fase 6B — Floor Assistant y Trading Floor UI.

## 2026-09-16

- `timestamp`: 2026-09-16
- `agent`: GitHub Copilot
- `task`: Crear protocolo persistente y documentación base para AI Trading Floor V2.
- `files_changed`: `AGENTS.md`, `TRADING_FLOOR_SPEC.md`, `ARCHITECTURE.md`, `ROADMAP.md`, `CHANGELOG_AGENT.md`.
- `tests_before`: 230 tests OK.
- `tests_after`: No se ejecutaron cambios de código; baseline confirmado con 230 tests OK.
- `decisions`: Fase 0 marcada como completada; Fase 1 marcada como siguiente. Se conserva el prototipo legacy y se separan contratos, datos, agentes y motores deterministas en el diseño futuro.
- `warnings`: `git` no estaba disponible en el PATH de la terminal; no se modificó código Python.
- `next_step`: Diseñar e implementar Fase 1 solo con autorización explícita.

## Estado inicial conocido

- Baseline actual: `230 tests OK`.
- Checkpoint previo: Risk Engine V1 existente.
- No se ha autorizado todavía la implementación de Fase 1.

## 2026-09-16

- `timestamp`: 2026-09-16
- `agent`: GitHub Copilot
- `task`: Implementar el vertical slice determinista de Fase 1: contratos, InstrumentSpec, timeframes y Risk Engine LONG/SHORT con simulación explícita.
- `files_changed`: `core/contracts.py`, `core/timeframes.py`, `core/__init__.py`, `data/instruments.py`, `data/__init__.py`, `riesgo.py`, `simulador.py`, `estrategia.py`, `metricas_estrategia.py`, `evaluacion_estrategia.py`, `test_core_contracts.py`, `test_risk_v2.py`, `test_simulador.py`, `test_metricas_estrategia.py`, `test_evaluacion_estrategia.py`, `ROADMAP.md`.
- `tests_before`: 230 tests OK.
- `tests_after`: 237 tests OK.
- `decisions`: Mantener las APIs legacy; añadir una ruta V2 explícita. Rechazar instrumentos sin multiplicador contractual conocido. Mantener UTC y timeframes 1h/15m/5m. Usar APPROVED/REJECTED determinista y soportar LONG/SHORT.
- `warnings`: Warnings existentes de Streamlit y pandas durante la suite; no se conectó red ni broker.
- `next_step`: Fase 2: Structure Agent y Liquidity Agent deterministas.

## 2026-09-16

- `timestamp`: 2026-09-16
- `agent`: GitHub Copilot
- `phase`: Fase 2
- `task`: Implementar Structure Agent y Liquidity Agent deterministas con contrato AgentMessage versionado.
- `tests_before`: 237 tests OK.
- `tests_after`: 248 tests OK.
- `files_created`: `agents/__init__.py`, `agents/structure_agent.py`, `agents/liquidity_agent.py`, `test_structure_agent.py`, `test_liquidity_agent.py`.
- `files_modified`: `core/contracts.py`, `ROADMAP.md`, `CHANGELOG_AGENT.md`.
- `definitions_used`: swings confirmados con una barra cerrada posterior; HH/HL/LH/LL por comparación de swings; soporte/resistencia como extremos de swings; displacement como cuerpo/rango >= 0.6; equal levels con tolerancia relativa 0.1%; sweep high/low por ruptura del extremo previo y cierre de vuelta dentro.
- `heuristics`: displacement y equal-level detection están marcados `HEURISTIC`; order blocks no se implementaron.
- `warnings`: warnings preexistentes de Streamlit y pandas durante tests; sin red ni broker.
- `next_phase`: Fase 3 — Macro/News Agent.

## 2026-09-16

- `timestamp`: 2026-09-16
- `agent`: GitHub Copilot
- `phase`: Fase 4
- `task`: Implementar Setup Validator, Trade Planner y Orchestrator deterministas.
- `tests_before`: 266 tests OK.
- `tests_after`: 278 tests OK.
- `files_created`: `agents/setup_validator.py`, `agents/trade_planner.py`, `floor/__init__.py`, `floor/orchestrator.py`, `test_setup_validator.py`, `test_trade_planner.py`, `test_orchestrator.py`.
- `files_modified`: `core/contracts.py`, `agents/structure_agent.py`, `agents/liquidity_agent.py`, `agents/trade_planner.py`, `ROADMAP.md`, `CHANGELOG_AGENT.md`, `AUDIT_PRE_PHASE4.md`.
- `setup_policy`: requiere los tres timeframes explícitos; estructura compatible; evidencia 15m y liquidez 5m; macro HIGH ACTIVE_WINDOW bloquea; estados NO_SETUP/WATCH/VALID_SETUP.
- `multi_timeframe_policy`: 1h contexto, 15m setup, 5m confirmación; faltantes fallan cerrado.
- `liquidity_policy`: utiliza únicamente sweeps y pools/equal levels existentes; order blocks no implementados.
- `macro_filter_policy`: macro actúa como filtro de contexto; no genera dirección ni orden.
- `entry_policy`: último Close cerrado del timeframe 5m hasta `as_of`.
- `stop_policy`: invalidación estructural del SetupAssessment; no se inventa fallback.
- `target_policy`: target matemático mínimo R:R 3.0.
- `risk_handoff`: todo TradePlan se entrega al Risk Engine; Orchestrator nunca convierte VALID_SETUP directamente en APPROVED.
- `orchestrator_flow`: scouts -> SetupAssessment -> TradePlan -> RiskDecision -> FloorRunReport; no ejecución.
- `run_id_policy`: un UUID por run se propaga a scouts y reporte.
- `as_of_policy`: un instante lógico compartido por todos los scouts y planner.
- `fail_closed_policy`: datos faltantes, errores o evidencia insuficiente producen NO_SETUP/WATCH/RISK_REJECTED.
- `warnings`: warnings legacy de Streamlit/pandas; sin broker ni dinero real.
- `next_phase`: Fase 5 — Paper Execution y Trade Manager.

## 2026-09-16

- `timestamp`: 2026-09-16
- `agent`: GitHub Copilot
- `phase`: Fase 5
- `task`: Implementar Paper Broker y Trade Manager locales, deterministas y sin ejecución real.
- `tests_before`: 282 tests OK.
- `tests_after`: 284 tests OK.
- `files_created`: `execution/__init__.py`, `execution/contracts.py`, `execution/paper_broker.py`, `execution/trade_manager.py`, `test_execution.py`.
- `files_modified`: `ROADMAP.md`, `CHANGELOG_AGENT.md`.
- `paper_account_model`: equity = starting_equity + realized_pnl + unrealized_pnl; una posición abierta por símbolo.
- `order_state_machine`: PENDING -> FILLED/CANCELLED; validación fail-closed.
- `position_state_machine`: OPEN -> CLOSED; no reapertura.
- `fill_policy`: próxima barra elegible, Open real, sin sustitución por planned entry.
- `stale_plan_policy`: orden local idempotente por run_id; no se persigue una orden duplicada.
- `gap_policy`: manager evalúa gaps antes de niveles intrabar y conserva stop-first.
- `post_fill_risk_policy`: Paper Broker valida orden aprobada; no hay broker ni dinero real.
- `RR_policy`: RiskDecision debe llegar APPROVED desde el Risk Engine.
- `PnL_policy`: PnL LONG/SHORT determinista, costes paper y journal de transiciones.
- `equity_policy`: mark-to-market sobre posiciones abiertas y PnL realizado al cerrar.
- `journal_policy`: eventos estructurados con timestamp, run_id, símbolo y entity_id.
- `idempotency_policy`: segundo submit del mismo run devuelve la orden existente.
- `no_lookahead_check`: tests de fill en próxima barra y gestión secuencial.
- `real_execution_check`: REAL_EXECUTION = DISABLED.
- `known_debt`: expiración avanzada, partial fills, persistencia y reconciliación quedan para evolución posterior.
- `next_phase`: Fase 6 — Floor Assistant y Trading Floor UI.

## 2026-09-16

- `timestamp`: 2026-09-16
- `agent`: GitHub Copilot
- `phase`: Fase 5.1 hardening
- `task`: Auditar y endurecer Paper Broker/Trade Manager antes de Fase 6.
- `tests_before`: 284 tests OK.
- `tests_after`: 286 tests OK.
- `files_created`: `AUDIT_PHASE5.md`.
- `files_modified`: `execution/contracts.py`, `execution/paper_broker.py`, `execution/trade_manager.py`, `test_execution.py`, `ROADMAP.md`, `CHANGELOG_AGENT.md`.
- `decisions`: InstrumentSpec/multiplier requerido para ejecución; primera barra cerrada posterior a as_of; post-fill risk/RR/geometry fail-closed; símbolo y timestamp aislados; costes explícitos y journal estructurado.
- `warnings`: sin broker, red, credenciales ni dinero real.
- `next_phase`: Fase 6 — Floor Assistant y Trading Floor UI.

## 2026-09-16

- `timestamp`: 2026-09-16
- `agent`: GitHub Copilot
- `phase`: Fase 5.2 final execution safety gate
- `task`: Cerrar invariantes de Paper Execution con pruebas aisladas y flujo end-to-end real.
- `tests_before`: 286 tests OK.
- `tests_after`: 315 tests OK.
- `files_modified`: `execution/contracts.py`, `execution/paper_broker.py`, `execution/trade_manager.py`, `core/contracts.py`, `riesgo.py`, `test_execution.py`, `AUDIT_PHASE5.md`, `ROADMAP.md`, `CHANGELOG_AGENT.md`.
- `decisions`: eliminar fallback económico del multiplier; exigir timestamps aware, símbolo exacto, OHLC completo y vela cerrada; proteger opened_at/current equity; alinear LONG/SHORT en Risk Engine; propagar metadata y costes.
- `warnings`: el fixture sintético actual del Orchestrator sigue produciendo NO_SETUP; no se declara PLAN_READY sin evidencia.
- `next_phase`: Fase 6 — Floor Assistant y Trading Floor UI.

## 2026-09-16

- `timestamp`: 2026-09-16
- `agent`: GitHub Copilot
- `phase`: Fase 4.1 hardening
- `task`: Eliminar equity hardcodeada, exigir barras cerradas en Trade Planner, validar lineage/run_id, symbol, timeframe y as_of, y conservar PLAN_UNAVAILABLE.
- `tests_before`: 278 tests OK.
- `tests_after`: 282 tests OK.
- `files_created`: ninguno.
- `files_modified`: `core/timeframes.py`, `agents/structure_agent.py`, `agents/liquidity_agent.py`, `agents/trade_planner.py`, `agents/setup_validator.py`, `floor/orchestrator.py`, `core/contracts.py`, `test_trade_planner.py`, `test_setup_validator.py`, `test_orchestrator.py`, `CHANGELOG_AGENT.md`.
- `decisions`: equity ahora es argumento explícito del Orchestrator; equity inválida falla cerrado. Barras forming no pueden ser planned entry. Lineage y timestamps inconsistentes producen NO_SETUP. VALID_SETUP sin plan produce PLAN_UNAVAILABLE.
- `warnings`: warnings legacy de Streamlit/pandas; sin broker, scheduler ni ejecución real.
- `next_phase`: Fase 5 — Paper Execution y Trade Manager.

## 2026-09-16

- `timestamp`: 2026-09-16
- `agent`: GitHub Copilot
- `phase`: Pre-Phase-4 Audit
- `task`: Auditoría integral y hardening de la base Fase 0-3.
- `tests_before`: 253 tests OK.
- `tests_after`: 268 tests OK.
- `files_created`: `AUDIT_PRE_PHASE4.md`.
- `files_modified`: `agents/structure_agent.py`, `agents/liquidity_agent.py`, `agents/macro_news_agent.py`, `core/contracts.py`, `validacion_historica.py`, `test_structure_agent.py`, `test_liquidity_agent.py`, `test_macro_news.py`, `ROADMAP.md`, `CHANGELOG_AGENT.md`.
- `defects_fixed`: selección temporal incorrecta de BOS; equal highs/lows basados en barras no estructurales; Macro/News sin known_at/result_timestamp; deduplicación sin namespace de source; warning pandas de parsing temporal ambiguo.
- `known_non_blocking_debt`: dataclasses frozen con contenedores internos mutables; especificaciones contractuales desconocidas; limitaciones intradía de yfinance; warnings ScriptRunContext de Streamlit.
- `warnings`: no se encontraron secrets; no se conectó red, broker ni dinero real.
- `next_phase`: Fase 4 — Setup Validator, Trade Planner y Orchestrator.

## 2026-09-16

- `timestamp`: 2026-09-16
- `agent`: GitHub Copilot
- `phase`: Fase 3
- `task`: Implementar Macro/News Agent determinista con proveedor normalizado, freshness, relevancia y deduplicación.
- `tests_before`: 253 tests OK.
- `tests_after`: 266 tests OK.
- `files_created`: `data/macro_news.py`, `agents/macro_news_agent.py`, `test_macro_news.py`.
- `files_modified`: `core/contracts.py`, `ROADMAP.md`, `CHANGELOG_AGENT.md`.
- `provider_contract`: `MacroNewsProvider` con `macro_events()` y `news_items()`; `InMemoryMacroNewsProvider` para tests sin red.
- `timestamp_policy`: fuente/evento/publicación/recepción separados; timestamps timezone-aware normalizados a UTC; datos futuros rechazados.
- `no_lookahead_policy`: solo se aceptan datos cuyo `received_at` sea <= `as_of`; actuals sobre eventos futuros se rechazan.
- `freshness_policy`: ventanas explícitas UPCOMING 24h, ACTIVE_WINDOW 1h, RECENT 24h y STALE posterior.
- `dedup_policy`: IDs de proveedor cuando existen; fallback estable con campos disponibles.
- `relevance_policy`: categorías macro explícitas y relevancia USD/EUR/símbolo; sin causalidad ni dirección de precio.
- `warnings`: warnings legacy de Streamlit y mensajes esperados de tests; sin red ni claves API.
- `next_phase`: Fase 4 — Setup Validator, Trade Planner y Orchestrator.

## 2026-09-16

- `timestamp`: 2026-09-16
- `agent`: GitHub Copilot
- `phase`: Fase 2.1 closure gate
- `task`: Formalizar Break of Structure, retracement y parsing temporal sin warning ambiguo.
- `tests_before`: 248 tests OK.
- `tests_after`: 253 tests OK.
- `files_created`: ninguno.
- `files_modified`: `agents/structure_agent.py`, `agents/liquidity_agent.py`, `validacion_historica.py`, `test_structure_agent.py`, `test_liquidity_agent.py`, `ROADMAP.md` sin cambio de estado, `CHANGELOG_AGENT.md`.
- `BOS_definition`: Ruptura bullish/bearish por cierre de vela cerrada sobre el último swing confirmado; el swing requiere una vela cerrada posterior de confirmación y se registra evidencia completa.
- `retracement_definition`: Tras impulso confirmado y pivote protegido, el cierre actual queda entre ambos niveles sin invalidar el pivote; resultado marcado `HEURISTIC`.
- `no_lookahead_tests`: BOS y retracement usan `as_of`; barras futuras no cambian los reportes históricos.
- `pandas_warning_fix`: `pd.to_datetime(..., format="mixed")` elimina la inferencia ambigua sin silenciar warnings.
- `warnings_remaining`: warnings legítimos de ScriptRunContext de Streamlit y mensajes legacy esperados; warning temporal ambiguo de pandas eliminado.
- `next_phase`: Fase 3 — Macro/News Agent.
# Fase 6D — integración de proveedores

- Añadidos adapters Massive y OpenAI tras contratos existentes, con timeouts, reintentos acotados, salidas estructuradas, validación de barras cerradas y estados de error explícitos.
- Configuración local segura, modos de proveedor, certificador sin trading y CI de Python 3.13.
- Baseline 405 tests OK; suite ampliada 415 tests OK. Certificación en vivo pendiente de MASSIVE_API_KEY y confirmación de proyecto OpenAI. El conector Massive muestra NOT_ENTITLED para I:NDX reciente y RATE_LIMIT tras consultas adicionales; no se inicia la demo.
- Decisión posterior: enabled_symbols predeterminado XAUUSD,EURUSD; NAS100 soportado mediante I:NDX pero NOT_ENABLED/NOT_CERTIFIED. Runtime, scheduler, certificador y UI distinguen selección habilitada del catálogo. La clave OpenAI de Default project fue aceptada; 419 tests offline OK; la certificación live espera MASSIVE_API_KEY.
- Certificación live solicitada: MASSIVE_API_KEY no aparece en el .env.local indicado ni en el entorno; Massive no se consultó. OpenAI devolvió HTTP 429 RATE_LIMITED para gpt-5.6-terra. Se añadió clasificación segura de cuota agotada y prueba; 420 tests offline OK. Fase 6D sigue PARTIAL y sin commit/push.
- Reintento posterior con MASSIVE_API_KEY presente: XAUUSD referencia y tres intervalos PASS, pero STALE_DATA; EURUSD referencia PASS, pero RATE_LIMITED antes de certificar barras. NAS100 no se consultó. Massive permanece PARTIAL; OpenAI no se reintentó en esta pasada; no se hace commit/push.

# Fase 7 — Demo Runner PAPER

- Demo Runner durable por slot, preflight local READY/NOT_READY, modo diagnóstico sin órdenes y certificador offline/live.
- SQLite schema 2 agrega revisiones y notificaciones versionadas; migración desde schema 1, recuperación de ciclos interrumpidos y lectura de UI sin escritura.
- Tests E2E sintéticos cubren setup LONG/SHORT, riesgo, IA adversa, datos inválidos, fallos de proveedores, duplicados y reinicio/cierre de posición.
- Proveedores activos de la demo: Twelve Data y OpenAI; Massive soportado/no activo; NAS100 soportado/no habilitado. El experimento no se inicia.
- Certificación final local: 447 tests OK; preflight READY; diagnóstico live XAUUSD/EURUSD PASS con barras actuales, IA contractual y cero órdenes.

# 2026-09-29 — PAPER execution observability (PR only)

- Reproduced a `PLAN_READY`/risk `APPROVED` cycle with no order because an
  existing position or pending order owns the symbol. The audit result is now
  persisted in the review and journal and sent as a separate final Slack
  `EXECUTION_DECISION`. No new field participates in the PAPER policy gate.
- Added an advisory `setup_id` from existing 15m structural evidence. It is
  never used for deduplication, sizing, risk, or order submission.
- SYSTEM can look up a persisted review and journal by run ID. Its bulk export
  shrinks to the newest records when the 1 MB bound is reached, avoiding a
  page-wide exception; a single oversized review yields an explicit warning.
- Comparability: trading signals, risk decisions, order/fill economics, and
  exit logic are unchanged. Additional journal/notification records and review
  metadata affect observability only. The deployed commit remains untouched.
- Tests: 512 passed on the main-based PR with a valid `AI_FLOOR_GIT_COMMIT`
  supplied to the existing cloud-runner test harness. Without that variable, two pre-existing baseline
  tests fail before this change because cloud_runner requires a commit SHA.
- No deploy, merge, production database mutation, or REAL execution activation.

## 2026-09-29 — Slack signal policy and isolated PAPER audit (PR #2 follow-up)

- Reproduced redundant cycle alerts and injected setup ID, audit transaction,
  analysis journal, post-persist order journal, dashboard snapshot, notification capture and Slack
  failures. PAPER decisions and saved orders survive these audit failures.
- Capture immediate SUBMITTED, first VALID_SETUP blocked outcome or changed
  blocker/reason, RISK_REJECTED, AI_CAUTION, position transitions and operational
  failures. WATCH/NO_SETUP and repeated identical blockers remain in journal and
  review; SETUP_VALID_SETUP and duplicate order alert no longer add Slack noise.
- The run export enforces its byte bound even when compact evidence is oversized.
  Capture and delivery errors log only the exception type, never credentials.
- The operational restart repair is separately proposed in PR #3. Revalidate
  the combined tree before either merge; keep the original freeze identity.

## 2026-10-10 — M-5 R-HALT race certification (design 3.8 "Race tests", checklist I5; no commit)

- New `test_phase8_rhalt_races.py`: one injector fires the halt at every 3.8 point, both in process (the handler
  body) and with a REAL `os.kill(os.getpid(), SIGTERM)` (plus one `SIGINT`) in isolated child processes using the
  production handler `HaltGate.request`. The points: (a) just before L(W), (b) after L(W) before the load,
  (c) between the load and BEGIN (the computation; c2 is the read2 -> BEGIN residual), (d) inside the save
  transaction at its first economic statement, (e) after the commit before the next admission, (f) between
  catch-up bars (f2: a computed bar refused at read2), (g) between symbols.
- Randomized property test (in process, plus a real-SIGTERM sample): one draw per injection-event type plus uniform
  draws over the 4-cycle period. For every draw it checks: `L(W) < T_h` and `read2 < T_h`; at most one residual;
  every `save_paper` call admitted; the post-T_h allowlist (H / P / R plus the single in-flight save); the halted
  economic state equals the reference state after some committed write (prefix property); a clean verifier and G14.
- Verifier boundary tests: `L(W) == T_h` -> `ADMITTED_AFTER_HALT`, `read2 == T_h` -> `READ2_AFTER_HALT`,
  `T_ACK_BEFORE_T_STOP`, `HALT_RECORD_CONTRADICTION`, and missing read2 / T_stop.
- Defect found and fixed (coarse clock): halt instants came from raw `time.monotonic_ns()`. With ~15.6 ms
  resolution (Windows), `read2 == T_h` refused the residual write's REX_WRITE, which left orphan economic events and
  a `FINAL_EDG_MISMATCH`. `T_stop == T_h` also hid the residual. Fix: `HaltGate.now_ns()` is a strictly increasing
  gate clock (assignments only, so the handler may call it). It is used for L(W), read2, T_h and T_ack
  (`runtime/halt.py`) and for T_stop (`runtime/rex.py` `RexStore._t_stop_ns`, raw clock when there is no gate).
  On Linux, ns resolution makes the values effectively identical.
- Defect found and fixed (oracle false positive): a catch-up bar refused at read2 is observed (ST2C) before its
  computation and never saved, so G14 reported `CATCH_UP_BAR_COVERAGE`. `replay/rex_oracle.py` now accepts exactly
  one unwritten observed bar, and only when the run's `EXIT_HALT` is `catch_up_bar` refused at `read2`.
- `test_phase8_rhalt_gate.py`: the handler-minimality test now allows `now_ns` and asserts it calls only
  `monotonic_ns`.
- Not changed: strategy, risk, sizing, SL/TP, broker, flag defaults (`AI_FLOOR_V2_RHALT` stays OFF),
  `storage/database.py`, Render / deploy. Flag OFF path unchanged.
- Tests: baseline 1376 OK; after 1389 OK (13 new). M-5 closure still needs the independent certification (I5).

### 2026-10-10 — M-5 follow-up: Codex review fixes (HIGH clock reentrancy, MEDIUM G14 ordering; no commit)

- HIGH, fixed (`runtime/halt.py`): `HaltGate.now_ns()` was not reentrant with respect to the signal handler. The
  handler called `now_ns()` between an interrupted call's compute and its store of `_last_ns`. That store then
  rewound the clock below T_h. On a frozen clock this gave T_stop < T_h (residual hidden) or a later instant equal to
  T_h (old code, 5 bytecode positions: `T_ack == T_h == 1002`). Fix:
  - The handler no longer writes the clock. It reads it once: `T_h = max(monotonic_ns(), _last_ns + 1)`, still a
    single assignment.
  - `now_ns()` stores its value BEFORE reading `requested_at` and moves the value above T_h if T_h is set.
  - Result: T_h is above every instant already returned, every instant is != T_h, and every later instant is > T_h.
  - An instant that overlaps T_h is ordered after it. A T_stop overlapping T_h is reported as a residual
    (over-reported, never hidden). An admission or read2 overlapping T_h is refused, because it checks
    `requested_at` after its clock read.
- MEDIUM, fixed (`replay/rex_oracle.py`): the G14 catch-up read2 exception only checked cardinality. It now does
  ordered observation -> write matching: write i's context must equal observed bar i (new code
  `CATCH_UP_BAR_ORDER`). This proves the single unmatched observation is the final, refused bar.
- New tests in `test_phase8_rhalt_races.py`:
  - `ClockReentrancyTests` fires the handler at EVERY bytecode of an interrupted `now_ns` (`sys.settrace` opcode
    events, frozen clock) for T_stop, admission and read2. It also covers the handler running during the clock
    read, checks that `request` stores only `requested_at` / `deferred_signal`, and sends a REAL SIGTERM from inside
    `now_ns` in an isolated child (POSIX).
  - `CatchUpOracleOrderTests`: a real halted catch-up has 3 observed bars and 2 writes, and the third bar is refused
    at read2; it passes. A doctored record with an earlier write missing (cardinality still balances) fails with
    `CATCH_UP_BAR_ORDER` and no `CATCH_UP_BAR_COVERAGE`. Reordered writes also fail.
  - Mutation check: against the previous `halt.py` / `rex_oracle.py`, the new clock test fails at the store-window
    bytecodes and the negative oracle tests fail.
- `test_phase8_rhalt_gate.py`: the handler-minimality allowlist is now `{max, monotonic_ns, _utc_now}`.
- No trading semantics changed. The flag OFF path is unchanged.
- Tests: full suite 1397 OK (8 new).
## 2026-10-10 — DEC-8.18a read-only status verifier and offline G-8.INT

- Added `replay/status_verifier.py`: Owner-made SQLite copies opened with
  `mode=ro`; SHA-256 before/after for trading and optional evidence inputs;
  JSON Q1–Q8, independent FS/EX/PD/RS, integrity overlay and STOP findings.
  Reports formal-start contradictions, schema/integrity failures, outstanding
  RUNNING rows for recovery, period boundary exclusions, M1–M10 history mapping
  and E1–E7 economic links, quarantine counts and the existing REVISION gate.
- DEC-8.18a removes H5 SSH execution signatures. EX is a DB observation, always
  marked `EX_UNATTESTED (DEC-8.18a: live verification in Phase 13)`; STOPPED
  requires the stopped runner key and stale recorded activity. Missing, future
  or contradictory activity stays UNKNOWN. No recovery is performed.
- Segment histories requiring external anchored section 3.3.6 verification
  fail closed with `SEGMENT_CHAIN_NOT_VERIFIED`; this command accepts no trust
  root and does not infer trusted anchors from DB-local records. Results remain
  UNCERTIFIED. Missing copy_time cannot establish STARTED or fresh execution.
- Added 14 deterministic status tests and one offline G-8.INT CLI test using
  schema-3 Store fixtures and the existing real runtime/REX scenario helpers.
  Covers fresh/consistent/duplicate starts, UTC/SHA contracts, schema/corruption,
  execution observations, recovery listing, unchanged hashes, output-path
  protection, orphan/missing history, duplicate closes and the 14-day boundary.
- Offline G1–G15: G1 PASS; G2 BLOCKED; G3 BLOCKED; G4 BLOCKED; G5 BLOCKED;
  G6 PASS; G7 PASS; G8 NOT VERIFIED; G9 PASS; G10 PASS; G11 BLOCKED;
  G12 PASS; G13 BLOCKED; G14 PASS; G15 NOT VERIFIED. No criterion or integration
  check reports FAIL. G8 records the sparse fixture's GAPs, without fabricating
  explanations. No formal genesis/live session period, rehearsal, external
  anchors or independent review is supplied, so the overall verdict is BLOCKED.
- Comparability: observability and temporary test fixtures only; no trading,
  risk, strategy, provider, prompt, schema or economic implementation changed.
  No production DB access, runner/scheduler activation, commit, staging or push.
- Validation: baseline suite passed; 15 focused tests passed. Full-suite final
  result recorded below.
- Final requested command: **1391 tests OK** (15 new; focused suite 15 OK),
  with `PYTHONDONTWRITEBYTECODE=1 AI_FLOOR_MARKET_PROVIDER=none
  AI_FLOOR_AI_PROVIDER=deterministic /workspace/repo/.venv/bin/python -m
  unittest discover -q`. `git diff --check` and whitespace checks on all three
  new files: PASS. Offline input SHA-256 values equal before/after.
## 2026-10-10 — Process safety: ruff (F) lint and safety invariants (v2/process-safety, not committed)

- Added `pyproject.toml` with `[tool.ruff.lint] select = ["F"]` only, pinned `ruff==0.17.0` in the new
  `requirements-dev.txt`, and a `lint` job in `.github/workflows/ci.yml` running `ruff check .`. No reformatting.
- Fixed the pyflakes findings (86): 74 unused imports removed; unused variables removed in `replay/rex_oracle.py`,
  `replay/risk_audit.py` and three test files. F821: lambdas inside `except ... as exc` in `runtime/service.py` and
  `runtime/rex.py` now bind `exc` as a default argument (same value, called synchronously; no behaviour change).
  `ejecutar_estrategia.py` (legacy V1) had a real bug: `detalle` was always `None` because the exception name is
  unbound after the `except` block; it now carries `str(error)`. `execution/risk_engine_v2.py` (frozen Risk Engine)
  is left byte-identical via a per-file `F841` ignore for its dead `stop` binding.
- NAS100 hard block: `runtime.config.BLOCKED_SYMBOLS = ("NAS100",)`; `RuntimeConfig` rejects it in
  `enabled_symbols`, including via `AI_FLOOR_ENABLED_SYMBOLS`; `python -m runtime --once` no longer offers NAS100.
  NAS100 data/instrument/UI definitions are untouched; no existing test needed adjustment.
- New `test_safety_invariants.py` (13 tests): REAL_EXECUTION_ENABLED is a single literal `False` with no env read;
  no source imports a real broker SDK (AST); NAS100 block in config/env/CLI; `PaperOrder` is built only in
  `PaperBroker.submit_plan`, whose callers are an explicit allowlist, and `submit_plan` is never reached without an
  APPROVED Risk decision (unit, Risk V2 reservation and full runtime cycle with a spy). Mutation-checked.
- Comparability: strategy, signals, risk, R:R, sizing, fills, prompts, providers and economics unchanged. The NAS100
  block matches the frozen config (NAS100 not enabled). Tests: 1389 OK; `ruff check .` passes.

## 2026-10-10 — Phase 8 owner decisions DEC-8.18 / DEC-8.19 (documentation only)

- DEC-8.18 APPROVED as-is (status-verification procedure, axes, H5). DEC-8.19 APPROVED, option (a): flat precondition under A2.
- Updated: `V2_PHASE8_CERTIFICATION_CHECKLIST.md`, `V2_PHASE8_P86_DESIGN.md` (§8.5), `V2_PHASE8_P86_HANDOFF.md`. Historical entries unchanged.
- No code, flags, deploy or merge. Phase 8 NOT CERTIFIED. PAPER only; REAL OFF; NAS100 OFF.

## 2026-10-10 — DEC-8.23 (documentation only)

- Owner decision: live-session G-8.INT gates re-scoped to offline/replay evidence for Phase 8; live validation moves to the 30-day demo after Phase 13. Checklist §0, design §8.5, handoff updated. No code/flags/deploy.

## 2026-10-10 — M-5 CLOSED, DEC-8.18a, offline G-8.INT summary (docs only)

- Checklist §0 updated: DEC-8.18a amendment, M-5 CLOSED (PR #16), offline G-8.INT results (PR #18), ISSUE-012/013.

## 2026-10-11 — PR #23 MEDIUM/LOW review fixes (Phase 10, uncommitted)

- Preserved main's Phase 9 STATUS; updated only Phase 10 row/next steps after Grok Bot REQUEST_CHANGES.
- ALERTS reads the optional Phase 9 alert_deliveries ledger directly with SQLite mode=ro, plus V1 deliveries; missing/empty sources show NO_DATA without creating files or importing dispatcher at runtime.
- Bounded dashboard queries (200, deterministic ORDER BY); SQL exact identity filters before LIMIT and per-table history pagination. No invented IDs; parent runs remain resolvable outside the recent page.
- Missing system_state falls back to DEFAULT; removed unused legacy positions page. Six regression tests cover these fixes, immutable ledger, missing data, nested IDs, old matches and pagination.
- Baseline requested suite exited 0; focused Phase 10: 13 tests PASS. Full requested suite: 1481 tests OK, 1 expected failure (183.177s). `/workspace/repo/.venv/bin/ruff check .` and `git diff --check`: PASS.
- PAPER only; flags, execution, risk, economy and Render unchanged. No staging/commit/push.
## 2026-10-11 — Phase 9 issues #24 / #25 (local, no commit)

- `AlertHook` only admits events via a bounded queue (default 1000); full queues drop and log. A single daemon worker owns mapping, persistence, sends and retry/backoff. Added bounded `flush(timeout)` / `close(timeout)`; runner shutdown signals the hook without waiting for delivery. Alerts remain OFF unless `AI_FLOOR_ALERTS_ENABLED=1`.
- Durable ledger now stores complete immutable alert snapshots before channel delivery. Enabled hook startup replays unclaimed events and stale SENDING claims using existing atomic CAS / `AMBIGUOUS_RETRY`; terminal outcomes do not resend. Idle/active worker revisits fresh claims once per second so they recover after expiry. Legacy claims without snapshots explicitly log `RECOVERY_NO_DATA`.
- Gmail SMTP default timeout reduced from 15 s to 10 s; SMTP/Slack reject timeouts outside `(0, 10]`. Added mock-only tests covering 5-second sends with hook latency <50 ms, overflow, bounded shutdown, worker-only retries, timeout bounds, durable restart and delayed stale recovery. Queue admission is not durable until the worker persists it; overflow / pre-persistence crashes can lose alerts.
- Updated phase 9 and status documentation; no strategy, risk, economics, Render, activation, dependency, staging, commit or push changes. Baseline: 1468 tests OK (one expected failure). Final validation recorded below.
- Final validation: requested offline full-suite command **1475 tests OK (one expected failure)**; focused alert suite **49 tests OK**. `/workspace/repo/.venv/bin/ruff check .` PASS; `git diff --check` PASS. Seven new regression tests, mocks only.

## 2026-10-11: certificación ligera de las fases 9-12 y runbook de la Fase 13 (Grok Bot)
- Checklists en docs/phases/phase-09..12.md con enlaces a PRs, CI y revisiones; STATUS a 13/14.
- Nuevo docs/phases/phase-13-runbook.md (no se ejecuta nada).

## 2026-10-13 — PR #37 dashboard readability, bounded memory and candle-cache charts

Owner-authorized work on `v2/dashboard-luxury`: fetched origin and ran `git merge origin/main`;
latest main `8b11da0` already an ancestor, result **Already up to date**, no conflicts.
Inspected `origin/v2/pre-demo-fixes:runtime/candle_cache.py` without merging that branch.

- JSON: identities/outcomes first, escaped indented collapsible details; legacy dataframe JSON
  detail limited to 20 displayed records, native JSON collapsed. Scalar ET/number/NO_DATA formatting retained.
- Mobile: single-column Streamlit columns and luxury grids through 768px. Computed Chromium CSS
  checks at 375/640/768/1024px, including long identities/no page overflow.
- Memory: tables capped at 200; Process/validated Setups queries bounded (validation filters before
  LIMIT), one selected setup chart; old exact-run Process links preserved. Overview metrics stream
  scalar full-ledger fields with only 200 curve points retained. Legacy view loads account totals,
  OPEN positions and latest 200 orders (pending prioritized), without reconstructing full fills/closed-trade ledgers.
- Read-only stdlib cache adapter for exact pre-demo `candles(symbol,bar_start,close) WITHOUT ROWID`
  schema. `AI_FLOOR_CANDLE_CACHE_PATH`, default `candle_cache.db` beside `AI_FLOOR_DB_PATH`.
  Last 48 closed 5m prices at setup `as_of`, chronological, symbol scoped; no future/open bars,
  file creation, provider calls or synthetic OHLC. Missing/invalid cache falls back to exact-cycle
  persisted 15m OHLC or explicit unavailable state. UI `st.cache_data(ttl=30,max_entries=32)`.
- Setup email stays OFF by default; cache prices saved with event for retries/restart. Existing
  worker/dedup path retained, reconciliation paged. Real PNG generated via existing matplotlib Agg,
  plan levels and multiplier-aware labels shared with dashboard; no Chrome/Kaleido requirement.
  Removed unused Kaleido requirement. Render errors preserve text delivery; SMTP tests mocked.
- Validation: repo venv baseline 1614 tests OK (1 skipped, 1 expected failure); system Python lacked
  optional dependencies. Focused dashboard/readability/legacy/replay tests: 58 PASS. Chromium CSS: PASS.
  Ruff and `git diff --check`: PASS. Closing full suite: 1629 tests OK (2 skipped, 1 expected failure), 190.416s.
  The optional Chromium test passes separately in the existing Playwright environment; the other skip is preexisting.
  Running authenticated app: Overview columns PASS at 375/640/768/1024px; Setups cache chart PASS at 375px.
  First closing run detected legacy FILLED-order compatibility; fixed with bounded pending-first order history,
  and the replay regression plus final full suite pass.

PAPER/DEMO only; no risk/strategy/runtime activation, NAS100 enablement, Render changes, main merge or deploy.

## 2026-10-13 — PR #37 History evidence pagination review fix (P2)

- History renders each already-paginated record type in its own bounded table, so
  200 runs no longer discard setups, reviews, orders, fills, positions, trades or journal.
- In-memory regression covers 201 records per type, two complete/non-overlapping
  pages, exact combined ID filters and empty pages. It fails against the original
  rendering (one table instead of eight); focused Phase 10 suite: 17 tests PASS.
- Baseline: 1629 tests, two preexisting errors caused by missing matplotlib
  (PNG rendering and SMTP attachment), 2 skipped, 1 expected failure.
- Local changes only on `v2/dashboard-luxury`; no commit, push, runtime or deploy.

Validación final del fix History: 1630 tests en 190.121 s; mismos dos errores
preexistentes por matplotlib ausente, 2 skipped, 1 expected failure; sin fallos nuevos.
Suite enfocada: 17 PASS; git diff --check PASS. Ruff no disponible en el entorno.

## 2026-10-13 — PR #39: cancellation block and originating signal time (local)

- Snapshot position catch-up still runs, but cannot overwrite an earlier PAPER block. Two failed cancellation
  CAS writes retain `STALE_PAPER_STATE`, blocking pending fills and new submissions for the cycle.
- Trade alerts use the originating order's `as_of`, falling back only to its submitting review. A later closing
  run cannot supply the signal timestamp; absent original evidence remains NO_DATA.
- Two regression tests failed on the original implementation (expired order FILLED; later signal timestamp)
  and pass after the fixes. Coverage includes successful catch-up following both stale writes, order timestamp
  priority, submitting-review fallback and missing timestamps.
- Baseline: unittest 1642 tests OK (1 skipped, 1 expected failure). Focused suite: 39 tests OK.
- Final full offline unittest suite: 1644 tests OK (1 skipped, 1 expected failure), 205.346 s.
  `ruff check .` and `git diff --check`: PASS. PAPER only; no flags, dependencies, activation, merge or deploy.
  No staging, commit or push.

## 2026-10-13 — PR #39: owner-approved gold options 1 and 4 ONLY (local)

- FXMacroData keeps exactly the previous and current snapshots, selecting the newest event-ID vintage
  fetched by the slot. Refreshed received_at/known_at/fetched_at use fetch completion, never slot backdating.
  Cold starts still return NO_DATA for slots preceding the first fetch. Two snapshots are retained,
  not an unbounded historical archive; provider-error behavior remains unchanged.
- Lightweight cycle summaries in `<trading-db-stem>.cycles.db` beside the trading database: symbol/UTC slot,
  run ID, existing setup/operational gate results, each TF's structure state, setup/rejection,
  AI statuses (including NOT_REQUIRED/NOT_EVALUATED), execution reason and risk reason.
  One short connection per claimed cycle, 100 ms SQLite lock timeout, 30-day global retention measured
  from newest slot and hard cap 10 000 rows. No candles/raw prompts or review prose copied.
  Duplicate slots keep their original record; observability errors only log, and R-HALT suppresses writes.
  In-memory test databases have no persistent sidecar. This audit is best effort, not a certified ledger.
- cloud_runner configures INFO logging to stdout, including existing-handler startup, for RUN_COMPLETED.
- Baseline with system python3: missing existing streamlit/yfinance/plotly dependencies (8 errors).
  Existing repo venv baseline: 1644 tests OK (1 skipped, 1 expected failure), 200.247 s; no installs.
- Final offline unittest suite: 1657 tests OK (1 skipped, 1 expected failure), 205.739 s.
  Focused suite: 21 tests OK. `ruff check .` and `git diff --check`: PASS. All three new macro regressions
  fail against the original HEAD provider, then pass with the fix. Deterministic refresh, fetch-completion,
  alignment, success/stale/error/session cycles, duplicate slots, pruning/restart, disk/lock failures,
  halt and stdout logging tests added.
- No timeframe-alignment or strategy/risk/economy changes, dependencies, trading-DB schema changes,
  flags, Render, activation, merge or deploy. No staging, commit or push.

## Integración de main en dashboard luxury (2026-10-13)

Merge autorizado por el owner en `v2/dashboard-luxury`: dashboard luxury, Process y Setups
conservados bajo `ui/views`; imports de aplicación, email y tests migrados. Se conserva
el hardening de auth (rate limit, lockout y TTL), Twelve Data por cabecera, email con
remitente/destinatario explícitos, candle cache y cycle records de main. Plotly==7.1.0
y Streamlit==1.65.0 coinciden con requirements-ci.txt y sus hashes; PNG usa
matplotlib==3.10.7/Agg, sin requisito Kaleido. Fixture de email actualizado para el
contrato env-required. Ambas historias de CHANGELOG/STATUS/fase 09 preservadas.
REAL OFF, NAS100 bloqueado; sin activación, deploy ni merge del PR.

Validación del merge: `TMPDIR=/tmp /workspace/venv/bin/python -m pytest -q` →
1721 passed, 2 skipped, 1 xfailed, 1181 subtests passed (222.50 s).
`git diff --check` PASS; conflictos resueltos. Ruff no instalado en el entorno.

## 2026-10-13 — owner-authorized halt/shutdown and dashboard fixes

Branch: v2/halt-shutdown-dashboard-fixes. Scope: normal SIGTERM -> CLEAN_SHUTDOWN; all other causes
retain exact-token safety barrier. Atomic bookkeeping, economic write gates, residual REX verification
and startup fail-closed behavior preserved. Existing safety fixtures now inject SIGINT; new real SIGTERM
restart tests require no token and show that CLEAN_SHUTDOWN cannot clear a prior safety halt.

Luxury: close reason and realized R from exact persisted position/original stop; full-ledger Avg R via
streamed indexed join, bounded trade rows, open-position MTM from stored marks; exact-run snapshot
fallback for missing agent fields and batched parent lookup. Overview axis margins fixed. Setups cache
path already implemented: added read-only bounded render regression. Legacy views retained following
inspection. EURUSD historical trade absent; tests characterize adverse bar-open gap after moving the
stop to entry, intrabar stop at entry and one cost charge; no economic execution change.

Baseline: prescribed unittest suite ran 1729 tests (2 skipped, 1 expected failure), one preexisting failure
from ignored ui/pages/__pycache__ only. Moved stale directory to /tmp/halt-dashboard-stale-pages-cache;
no source page removed. Interpreter: /workspace/venv/bin/python (python absent from initial PATH).
Final validation: python -m pytest -q via PATH=/workspace/venv/bin:$PATH, offline deterministic
providers and PYTHONDONTWRITEBYTECODE=1: 1736 passed, 2 skipped, 1 xfailed, 1197 subtests passed
(211.83 s). Prior full run also green (215.31 s). Focused UI/startup: 46 passed, 16 subtests;
final luxury labels: 26 passed, 7 subtests. git diff --check PASS; Ruff unavailable.
No dependencies/env/Render/AI_FLOOR_GIT_COMMIT/freeze checks changed.

Commit attempt after green validation blocked by environment: .git is read-only; git add and git commit
cannot create .git/index.lock. No files staged, no commit/push/merge/deploy performed.

## 2026-10-13 — review fixes: signal priority and original trade risk

Owner-authorized corrections on the current branch: deferred startup requests retain safety priority;
non-SIGTERM requests upgrade pending SIGTERM before bookkeeping is recorded, preserving the original
T_h. Later SIGTERM cannot downgrade a safety request. Regression tests cover both signal orders inside
startup_write and before bookkeeping, plus immutable committed shutdown classification.
Luxury realized R requires persisted initial_stop and uses the trade's stored quantity, including the
streamed full-ledger calculation; missing original risk remains NO_DATA. Tests cover moved/missing
stops, trade/position quantity differences and invalid stored quantities.
Baseline: prescribed unittest suite PASS, 1739 tests (2 skipped, 1 expected failure).
Final validation: `/workspace/venv/bin/python -m pytest -q` PASS: 1739 passed, 2 skipped,
1 xfailed, 1201 subtests passed in 215.78 s. Focused gate/dashboard suite: 45 passed,
18 subtests passed. `git diff --check` PASS.
No staging/commit/push/deploy or AI_FLOOR_GIT_COMMIT/freeze changes.

## 2026-10-17 · Security headers via ASGI middleware (OANDA draft branch)
`ui/security_headers.py` (HSTS, CSP, X-Frame-Options DENY, nosniff, Referrer-Policy, Permissions-Policy, COOP) wrapped by
`ui/asgi_app.py` (`st.App`); `runtime/cloud.py` starts `ui/asgi_app.py` (rollback: `AI_FLOOR_SECURITY_HEADERS=0` -> `ui/app.py`).
Tests: `test_security_headers.py`; login, navigation and the Control view verified in headless Chrome with zero CSP violations.
No Render/env change; no deploy.

## 2026-10-18 · Hardening para el arranque del demo OANDA (rama release/oct18-hardening; todo OFF salvo el botón de emergencia)
- Límite de pérdida diaria 2 % (equity NAV, día 17:00 NY, flatten ON, gate de drawdown 5 %, transferencias vía consulta de solo lectura `TRANSFER_FUNDS`, latches persistentes): `execution/daily_loss_limit.py`, flag `AI_FLOOR_DAILY_LOSS_LIMIT=1` (OFF por defecto). DEC-5.5a.
- Botón de parada de emergencia cableado al kill switch (confirmación escrita `PARAR TODO`, auditoría, solicitud de flatten consumida por el router, router close-only tras reinicio); drift-clear verificado por episodio (`AI_FLOOR_DRIFT_CLEAR_BUTTON=1`, OFF); cierre previo del viernes (`AI_FLOOR_FRIDAY_PREFLATTEN=1`, OFF); alertas Slack del broker (usa `AI_FLOOR_ALERTS_ENABLED` + webhook existentes).
- Historial (referencia V1/PAPER, separado de OANDA) y textos 30 días en la UI. Sin cambios de entorno de Render; enrutado OFF.

## 2026-10-22 · Codex review fixes on feat/fx-sl-week-hold (demo router reversal, Floor cache)
- HIGH `execution/broker_demo_router.py`: in dry-run a DEC-REVERSAL-1 reversal never closes nor sends; it logs `REVERSAL_DRY_RUN` and returns (no intent row). Sizing + daily-loss gate moved into `_sized()`.
- MEDIUM same file: after the reversal close + reconcile, NAV is re-read, units re-computed and the daily-loss/risk gates re-run; a refusal stays flat with a `REVERSAL_FLAT` event.
- MEDIUM `ui/floor_cache.py`: peeked demo trades carry `observed_at` (read `as_of`, else cache store time); `demo_snapshot` exposes `trades_as_of`; the Floor header gets `trades_stale`/`trades_as_of` (same 120 s rule as the NAV) and the page shows "(dato antiguo · HH:MM ET)" on PnL, R, win rate, drawdown, curve, trades and hit rate. Still peek-only, no extra network call.
- LOW `ui/floor_payload.py`: breakeven trades (PnL 0) are neutral and excluded from the agents' hit rate.
Tests: `test_reversal.py` (+3), `test_floor_view.py` (+3). Baseline 2435 tests OK; final `/workspace/venv-oanda/bin/python -m unittest discover -p "test_*.py"`: 2441 tests OK (41 skipped, 1 expected failure). `ruff check .` PASS. REAL stays off; no push, no Render change.

## 2026-10-25 · Floor visual polish (feat/floor-ui-fixes, chunk 4)
- `ui/static/floor/floor.html` HUD: cells wrap to a second row (min/max widths) instead of colliding or being cut at the right edge (360–1600 px); with 0 trades R total / tasa de acierto show a muted two-line "sin operaciones"; "Balance $x" under the NAV (HUD and equity wall) only when it differs from the NAV.
- Narrow stage (< 600 px, `body.mob`): the scene fits the rooms + wall screens bounding box (not the empty floor corners); no wall-screen text or room names; the EURUSD/XAUUSD status boxes become an HTML legend strip under the canvas (EURUSD opens the trade drawer when live); name plates that would overlap another text box are skipped, and bubbles avoid the plates.
- Step bar: tighter letter-spacing below 1280 px so labels stay within two lines. Idle stays static; `?step=` / `?agent=` / `?detail=` and sample mode unchanged.
- Docs `docs/floor_view.md`; tests `test_floor_view.py` (+1). Checked with a Node stub-canvas harness at 360/390/1100/1600 px (idle, sample, `?step=`, `?agent=`, `?detail`): no JS errors, no overlapping text boxes. `test_floor_view` OK; `test_results_source` has 1 failure from the concurrent luxury/dashboard edits ("Equity (NAV) · OANDA demo"), not from this chunk.

- Chunk B (2026-10-25): Floor con antigüedad contextual, aviso único, panel NAV ajustado y layout móvil; baseline 38 PASS, regresiones y análisis de rendimiento locales.

- A1 (2026-10-25): Salud/Sistema/Alertas/Bitácora filtran evidencia anterior a la época demo; estado Bien antes del primer ciclo, ERROR/CRITICAL actuales conservados; baseline 44 y validación enfocada 51 tests OK, Ruff OK.

- A2 (2026-10-25): Detalle/Control/Mesa con estados en español, horas ET y resúmenes sin UUIDs/JSON vacío; evidencia y descargas intactas; 144 tests relevantes OK (1 omitido), A2 4 OK, Ruff y diff-check OK.
- A3 (2026-10-25): Detalle elige el primer símbolo habilitado no pausado (EURUSD), muestra reloj/gráficos y etiquetas en ET, unifica títulos y avisos oscuros con borde dorado; baseline 37 OK, validación enfocada 70 OK, Ruff y diff-check OK; sin commit/push.

- polish_fix1: conserva evidencia cruda en tablas ocultas, restaura marcas y textos, mantiene fallos operativos actuales y muestra horas NAV/operaciones; regresiones UI verificadas.
- polish_fix2 (2026-10-25): alertas oscuras en stAlertContainer, KPI vacíos compactos y pérdida diaria en fila móvil propia, salud recuperada tras último éxito sin borrar errores históricos y etiquetas españolas de ejecución/riesgo/notificaciones; 203 tests dirigidos PASS, Ruff y diff-check PASS; sin commit/push.
- polish_fix3 (2026-10-25): Detalle usa empty_market ante snapshots UI incompatibles sin ocultar otros errores; ui/state.py y test_ui_polish_A3.py, baseline 14 y validación 17 tests OK, Ruff OK; sin commit/push.
- Fix4: etiquetas españolas en Proceso y detalles, recuperación de Estado por componente y tablas con números ordenables; regresiones de presentación añadidas, sin cambios de ejecución ni commit/push.

- Polish fix5: demo_health solo resuelve fallos de runs/RUN_FAILED con un éxito estrictamente posterior; otros errores de época y salud operativa se conservan; 73 tests relevantes OK, ruff OK.

- Fix6: etiquetas y estados de Sistema/Salud en español; métricas de detalle sin elipsis; regresiones de traducción y CSS.
