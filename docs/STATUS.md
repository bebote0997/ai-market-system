# STATUS — AI Trading Floor V2

_Última actualización: 2027-01-01 (rama `cursor/swing-eval-history-account-bee7`, borrador, sin merge ni deploy). Observabilidad solamente: `SWING_EVAL` anota el swing CADJPY de la cuenta 2 (flag, barras, fuente cache/fetch, señal y estado, incluidos fallos silenciosos) como máximo una vez por día NY o cambio de estado. `HISTORY_BACKFILL` / `cycle_deals_unread` lleva `error_type`, `error` sanitizado y `account=cuenta1|cuenta2`. Un filtro añade `account=` a las líneas de combo, protección y frenos si aún no lo tienen. El comportamiento de trading, flags, env y `render.yaml` no cambia. `runtime/paper_contracts.py` sigue byte-idéntico a `main`.

_Anterior: 2026-12-29 (rama `cursor/fix-sltp-replace-protection-bd86`, borrador, sin merge ni deploy). El Fix no reemplaza la protección cuando el SL del libro ya es el previsto y solo el TP a 2R difiere. Un replace no cancela el `sltp` anterior hasta que una lectura fresca muestra un order id nuevo; el `operation_id` del ACK no vale como ese id. El reintento del mismo paso solo corre si `orders` está presente y no hay `sltp` ligado. Cuando el `sltp` nuevo aparece tarde, el manage siguiente cancela el anterior y deja uno solo. Los logs de protección llevan ticket, cuenta y stop, y separan ACK de verificación. `runtime/paper_contracts.py` sigue byte-idéntico a `main`. Sin cambio de `render.yaml`.

_Anterior: 2026-12-22 (rama `cursor/weekend-rate-limit-dashboard-9d07`, borrador, sin merge ni deploy). Las velas D1 cerradas de CADJPY se reutilizan hasta las 17:00 NY, así el swing no pide ~53 páginas M5 en cada sondeo. Un GET espera un bloqueo local corto tras un 429; una orden sigue rechazada sin esperar. La cuenta 2 renueva `exness_link_at` en cada sondeo con las cotizaciones en memoria y con la hora del reloj al terminar el ciclo. El panel marca «Sin conexión» a los 180 s, y sigue al momento si `exness_link` es `0`. `runtime/paper_contracts.py` sigue byte-idéntico a `main`. Sin cambio de `render.yaml`.

_Anterior: 2026-12-21 (rama `cursor/cadjpy-daily-bars-326f`, borrador, sin merge ni deploy). `daily_bars("CADJPY")` ya no levanta `ValueError` al parsear velas Exness: `M5Bar` acepta CADJPY para el swing D1 de la cuenta 2. `PIP` del session combo sigue en USDJPY, EURUSD y GBPUSD. Un símbolo no soportado sigue rechazado. `AI_FLOOR_LAUNCH_RESET_TOKEN_2` reinicia solo la cuenta 2, una vez, si el equity vivo es positivo; el token de la cuenta 1 no entra en ese proceso. `runtime/paper_contracts.py` sigue byte-idéntico a `main`. Sin cambio de `render.yaml`.

_Anterior: 2026-12-19 (rama `cursor/dashboard-visual-polish-63c2`, borrador, sin merge ni deploy). El refresco vivo no pisa «sin datos» cuando el P/L por deals está incompleto. El respaldo equity − inicio resta transferencias. El P/L flotante separa USC y USD, y Estadísticas clave no parte `n` en móvil. El panel sigue con contraste alto, sans-serif, fechas por defecto y el selector de cuentas. `runtime/paper_contracts.py` sigue byte-idéntico a `main`. Sin cambio de `render.yaml`.

_Última actualización: 2026-12-19 (rama `cursor/fix-live-history-deals-range-6127`, borrador, sin merge ni deploy). `LIVE_HISTORY` ya no pide a Exness un `from`/`to` fuera de `history_range_days` / `history_age_days`: el GET de deals recorta `to` a ahora, adelanta un `from` demasiado viejo y parte un rango largo. El sábado 19 dic el lookback desde el 4 nov más `to = ahora + 1 h` devolvía `400:3004:REQUEST_INVALID_TIME_RANGE`. `runtime/paper_contracts.py` sigue byte-idéntico a `main`. Sin cambio de `render.yaml`.

_Anterior: 2026-12-19 (rama `cursor/dec16-unified-hardening-a4de`, borrador, reauditoría HQ, sin merge ni deploy). Un `open_market` rechazado no guarda la semana del swing. `swing_ticket` pasa a ser el ticket del libro, no el `operation_id`. Un `Date` a más de 30 s no mueve la firma. `runtime/paper_contracts.py` sigue byte-idéntico a `main`. Sin cambio de `render.yaml`.

_Anterior: 2026-12-19 (misma rama, auditoría HQ). Un `PROTECTION_REPLACE` en `UNKNOWN` sin stop deja `protection_after`, así el seguimiento reintenta y cierra si el stop no aparece. La firma Exness usa la hora del `Date` del servidor, timestamps estrictamente crecientes y cabeceras `EXN-*` sin retitular. El swing CADJPY sale por EMA(5) o a las 10 velas D1, no opera entre 16:55 y 18:00 NY, y un comentario vacío no lo aplana ni lo trata como huérfano. Los topes 2% y 1,5% usan el mismo efectivo. `EXNESS_ACK_ADOPTED` solo sale de un `ack_unconfirmed`. El respaldo del Fix exige el volumen de la pata. `runtime/paper_contracts.py` sigue byte-idéntico a `main`. Sin cambio de `render.yaml`.

_Anterior: 2026-12-19 (misma rama, paquete de fin de semana). Un ack sin confirmar con ticket vivo se liga y avisa. El Fix cierra por el libro si el comentario viene vacío. El Historial toma lotes y entrada del deal de apertura. Swing CADJPY, topes de la cuenta 2 y el gráfico SSE nacen apagados (`== "1"`). Con broker Exness el arranque ya no pide Twelve Data, OpenAI ni macro. `runtime/paper_contracts.py` sigue byte-idéntico a `main`. Sin cambio de `render.yaml`.

_Anterior: 2026-12-12 (misma rama, v3). Tras las 17:00 ET el día usa el total reconstruido de hoy, no el `DAY_TRANSFERS` de ayer. Si `evaluate` ve el deal de caja antes que `note_balance`, ese importe entra en el bucket del ciclo (`START_TRANSFERS`) y no dispara un drawdown falso; si `note_balance` fue primero, no se suma otra vez. Vale con los frenos en % apagados y encendidos. `runtime/paper_contracts.py` sigue byte-idéntico a `main`. Sin cambio de `render.yaml`.

_Anterior: 2026-12-12 (misma rama, v2). Con `AI_FLOOR_TRANSFER_DETECT=1` y `AI_FLOOR_EXNESS_DAILY_BASE=1` a la vez, un depósito o un retiro entra una sola vez en el día, da igual el orden de `evaluate` y `note_balance`. Un depósito de 100 no aplana. Un retiro de 200 más una pérdida de 250, con tope 100, sí aplana. `AI_FLOOR_TRANSFER_DETECT`, `AI_FLOOR_ACCOUNT_2_ENABLED` y `AI_FLOOR_SESSION_COMBO_2` solo valen si son exactamente `1` (o `exits` en la cuenta 2).

_Anterior: 2026-12-12 (misma rama, v1). Junta #137, #139, #141, #135, #136, #138 y #140. Todas las claves nuevas siguen apagadas salvo que valgan exactamente `1`. Apagadas, no hay GET ni escritura de más. Si la instantánea pone SL o TP en `null`, el panel pinta «—» en ese momento, sin recargar. Sin cambio de estrategia, de PAPER en el camino apagado ni de env de producción.

_Anterior: 2026-12-12 (rama `cursor/a7-paper-removal-inventory-59ad`, borrador v2). Revisión HQ de A-7: `runtime/paper_contracts.py` queda byte-idéntico a `main`; los specs del runner viven en `runtime/instruments.py`. `runtime/symbol_pause.py` sigue en el ciclo Exness (no se borra). El preflight con `AI_FLOOR_BROKER=exness` no exige fila en `paper_accounts`. Un run `EXNESS` no tumba el resumen ni el panel. `render.yaml` no cambia. Sin merge y sin deploy._

_Anterior: 2026-12-12 (misma rama, v1). A-7 prepara el corte del motor PAPER para el 16 dic: inventario en `docs/a7_paper_removal_inventory.md`. Con `AI_FLOOR_BROKER=exness` el arranque y el tick no cargan `execution.paper_broker`, `runtime.paper_contracts`, el catch-up ni el gate de órdenes pendientes. El ciclo Exness sigue llamando a `manage` / `on_cycle` y guarda la instantánea del escritorio. Se elimina el adaptador sin cablear `execution/paper_broker_adapter.py`. `PaperBroker` sigue en el árbol para la suite histórica cuando el broker no es Exness. Sin cambio de env, estrategia, frenos ni órdenes Exness._

_Anterior: 2026-12-12 (rama `cursor/week2-hardening-package-2-8fc2`, borrador, v2). Tres flags, todas apagadas salvo el valor exacto `1`. `AI_FLOOR_EXNESS_DAILY_BASE`: la base del día sale del balance real de Exness en el corte de las 17:00 ET (balance actual − P/L neto de deals cerrados − transferencias confirmadas). Un reinicio a mitad del día no copia el equity de ese momento. Si los deals fallan o quedan truncados a 8 páginas, no se escribe esa base, pero la caída máxima sigue evaluándose contra el equity y aplana si se cruza. `AI_FLOOR_CYCLE_PNL_FROM_DEALS`: el P/L del ciclo es la suma de los cierres (profit + commission + swap, guardados cuando Exness los trae) más el flotante, sin depósitos ni retiros. El refresco de deals es aparte del backfill de una sola vez: un cierre posterior a `pending == 0` entra sin reiniciar el proceso. Una lectura incompleta queda marcada y no se usa como total. `AI_FLOOR_OVERNIGHT_BOOK_POLL`: entre las 17:00 y las 03:00 ET el libro ya leído se publica y el panel muestra la posición abierta y el equity de esa lectura (02:30 ET incluido). El match por ticket no está en este PR (ya vive en #134). Con las flags apagadas no hay GET ni escritura extra. Sin cambio de estrategia, de env de producción, de frenos por defecto ni de órdenes. Sin merge y sin deploy.

_Anterior: 2026-12-12 (rama `cursor/live-history-reconcile-dcf9`, revisión HQ 1). La reconciliación viva queda detrás de `AI_FLOOR_LIVE_HISTORY` exacto `1` (apagada: cero GET y cero escrituras). Una lectura incompleta o mal formada no pisa el último snapshot bueno. Un ticket que sigue abierto no entra como cierre. La cuenta del saldo mira solo lo posterior al inicio del ciclo, incluye comisión y swap, y tolera 0.05 USC; sin esa hora dice «sin verificar». Sin cambio de estrategia, frenos ni órdenes.

_Anterior: 2026-12-12 (rama `cursor/c1-c4-libro-exness-af58`, borrador v4 sobre `cursor/diseno-dos-cuentas-d1e6`, sin deploy). `AI_FLOOR_CUENTA1_MANUAL_CLOSE` sigue apagado salvo que sea exactamente `1`. Encendido, cada tick y cada sondeo de 5 s drenan el cierre de la Cuenta 1, también dentro de sesión y fuera de la ventana de entrada (jueves 12:00 ET), y cierran solo el ticket pedido. La vista de la Cuenta 1 muestra «Cerrar ahora» solo con esa clave; apagada, el HTML no cambia. El POST va a `/cuentas/cuenta1/cierres`. Sin cambio de estrategia, frenos ni PAPER. Sin merge y sin deploy.

_Anterior: 2026-12-12 (misma rama, v3). La Cuenta 1 lee `AI_FLOOR_ORPHAN_RECONCILE` y `AI_FLOOR_ORPHAN_AUTOCLOSE` desde `os.environ`. El botón usa la cuenta que está en pantalla._

_Anterior: 2026-12-12 (rama `cursor/week3-hardening-polish-9d43`, borrador, sin merge ni deploy). Pulido de la semana 3 detrás de dos claves, las dos apagadas si no son exactamente `1`. `AI_FLOOR_UNIFIED_DAY_CLOCK` alinea «Día del ciclo» con el corte de las 17:00 ET (el de medianoche no mueve el día). `AI_FLOOR_PANEL_POLISH` deja el panel en la foto del servicio (sin GET propio a Exness; un fallo de lectura se anota), quita las velas de la instantánea (menos de 3 KB) y escribe `chart_view` solo si cambia el par o pasaron 30 s. Un tick de más de 12 s en un símbolo abierto dice «sin cotización» aunque otro esté fresco. El libro vacío (0.00) no se confunde con «Sin conexión con Exness · última lectura hh:mm». El rótulo de versión es el commit corto. Con la instantánea encendida, un cambio de SL/TP en el mismo ticket se pinta sin recargar. La cuenta 2 reanuda con `RESUME_EXNESS_2`, también en `exness_check --resume`. Las rutas se canonicalizan con `.resolve()`. El P/L del programa sigue siendo su salida prevista, no el P/L manual. El backfill no repite el GET antes de 15 min. Sin las claves, el HTML no añade ese texto; los scripts llevan funciones de ayuda y no son byte a byte los de la base. Sin cambio de estrategia, de env de producción, de PAPER ni de deploy.

_Anterior: 2026-12-12 (rama `cursor/week2-pct-brakes-unified-sizing-7a3e`, borrador sobre `cursor/a3-integrate-132-134-de40`). Paquete A-4 y A-5, apagado. `AI_FLOOR_PCT_BRAKES` exacto `1` calcula la pérdida diaria y el drawdown dentro del mismo `evaluate` que resta transferencias. La base es `AI_FLOOR_EXNESS_START_BALANCE` (obligatoria en el broker) o un depósito confirmado, guardada en `exness_brake_pct_start`, sin tocar `exness_brake_start`. El bucket de transferencias del ciclo se llena si existe cualquiera de las dos anclas, así un retiro de 3,200 USC sobre 31,000 no aplana. Defaults pendientes del CEO: 2 % y 10 %, con tope 20 y 50. En 31,000 USC son 620 y 3,100, y eso es lo que publica el panel. Sin base confirmada el panel dice bloqueado y no aplana. `AI_FLOOR_UNIFIED_SIZING` exacto `1` usa una sola fórmula: el tope de riesgo y `volume_min` / `volume_max` / `volume_step`. Sin el `1`, los frenos fijos, las transferencias y las dos fórmulas de lotes quedan como en la rama A-3. Sin merge, sin deploy, sin cambio de Render.

_Anterior: 2026-12-12 (rama `cursor/a3-integrate-132-134-de40`, sin merge ni deploy). Integración de la cuenta 2 con la instantánea del panel. `snapshot={}` no lee la base de la cuenta 1. `GET /panel/snapshot.json?cuenta=cuenta2` y `GET /chart/<par>.json?cuenta=cuenta2` con la cuenta 2 apagada responden 404. Con la instantánea encendida el gráfico no deja pintada la posición de la otra cuenta. La cuenta 2 tiene un solo reloj (`start_numbers_loop`): con `AI_FLOOR_PANEL_STATE=1` el fragmento de 20 s no arranca; apagado, arranca uno. La cuenta 1, con las banderas apagadas, sigue el panel de 20 s. Sin cambio de estrategia, frenos, PAPER, env ni autenticación.

_Anterior: 2026-12-10 (rama `cursor/panel-state-ticket-brakes-ad13`, borrador, sin merge ni deploy). Pulido visual: Inter autoalojada, P/L con contraste AA y flechas, chip de edad por tarjeta, curva con base y drawdown, barras de freno en % e insignia, estadísticas del ciclo con aviso si n < 30. Una instantánea `panel_state` (un solo `at`, cada ~5 s) alimenta equity, balance, P/L de hoy, precio y P/L de las tarjetas y el gráfico cuando `AI_FLOOR_PANEL_STATE` es exactamente `1`. Sin esa clave el panel, incluido `apply_chart_feed`, sigue como en main. Con la clave, el gráfico casa por ticket y no pisa un P/L con una marca vieja. Los frenos solo buscan depósitos y retiros si `AI_FLOOR_TRANSFER_DETECT` es exactamente `1`. Apagada, no escriben y evalúan como en main. Encendida, un deal de caja se resta solo si el balance se movió en el mismo sentido; si no, queda como anomalía y no mueve el P/L. Un salto de balance sin deal de caja se queda en el P/L, avisa y bloquea entradas nuevas; no cierra ni mueve SL/TP. El deal de caja posterior lo concilia como transferencia. El deal de la operación que explica el salto solo borra el aviso. Un −700 sin deal sigue aplanando. La frescura es solo la hora de la respuesta. Los deals salen del API en vivo. Si la fuente no está fresca, o hay duda, la caída cuenta como pérdida y el freno sigue aplanando. Los topes siguen 200/1000 USC y 10/50 USD. `snapshot={}` y `?cuenta=cuenta2` no leen el libro de la cuenta 1. `size_lots` y `capped_lots` comparten un camino solo si `AI_FLOOR_UNIFIED_SIZING` es `1`; apagado, los lotes del camino vivo no cambian. Iconos de navegación en línea, misma línea, sin emoji. Un solo chip de frescura en el encabezado, con la fecha de la foto; la tarjeta marca `stale` o «desincronizado» solo si se aparta. El ejemplo del 10 dic cumple equity = balance + flotante. Sin cambio de env en Render, de estrategia, de `AI_FLOOR_GIT_COMMIT`, de PAPER ni de `render.yaml`.

_Anterior: 2026-12-08 (rama `cursor/diseno-dos-cuentas-d1e6`, sin deploy). La cuenta 2 queda detrás de `AI_FLOOR_ACCOUNT_2_ENABLED` (apagada si no es exactamente `1` o `exits`). Con la bandera apagada la cuenta 1 no cambia de estrategia, riesgo, freno, PAPER ni de acceso al panel. La cuenta 2 muestra las mismas tarjetas más MODO Manual, el botón «Cerrar ahora» se desactiva mientras el cierre va en vuelo y luego enseña precio y P/L o el error, el historial lleva Motivo (`sl`/`tp`/`time`/`manual`), la comparación cuenta los cierres manuales frente al P/L del cierre del programa. Un arranque sin `cuenta2_stop.request` no aplana. Si el archivo aparece en marcha, aplana una vez y se detiene; el archivo se queda. Con el aplanado permitido el supervisor no lo lanza; con el aplanado en `0` lo lanza solo en salidas y lo relanza si se cae. Solo una persona lo quita. `AI_FLOOR_EXNESS_RISK_CAP_2` vacío hereda el tope de la Cuenta 1. Con el archivo de parada y el aplanado en `0`, el bucle sigue solo con salidas. Para reanudar: borrar `cuenta2_stop.request` y reiniciar el servicio en Render. El modo `exits` sigue en bucle sin entradas nuevas. Un SIGTERM de deploy no aplana. `AI_FLOOR_ACCOUNT_2_FLATTEN_ON_STOP=0` lo impide igual. Nada de esto sale a producción antes del 16 dic 2026.

_Anterior: 2026-12-08 (rama `cursor/fix-overdue-combo-exit-cb3f`). La alerta `EXNESS_COMBO_OVERDUE` llega a Slack/Gmail, con un texto por motivo. Tras tres fallos se avisa una vez (CRITICAL) y se sigue intentando cada 5 min; esa espera no se guarda, así que un reinicio cierra en el siguiente ciclo. Si la pata ya está `done` y el broker aún tiene la posición, una sola alerta. `exit_unknown` no se repite. SL/TP se clasifica con 10 pips. Un GET con firma inválida se reintenta una vez; una orden no. Un fallo de red se anota por clase, sin host. El escritorio del gráfico se refresca como mucho cada 30 s. Entre las 16:58 y las 17:15 ET, con el libro vacío, no hay alerta de cotización vieja. El Fix que el broker ya llenó no vuelve a `armed` ni pierde la salida de 30 min. Cada ciclo cierra un `combo-fix-` o `combo-lon-` vencido aunque el flag no esté `filled`, y si el libro ya no lo tiene lo anota con el deal (precio, hora, P/L; motivo manual, sl, tp o time). El ticket 686858 queda en el historial con el texto del cierre manual pedido por el owner. Sin cambio de env, estrategia, frenos ni órdenes nuevas.

_Anterior: 2026-12-02 (rama `cursor/historial-price-decimals-6391`, sobre `3efe415`). En Historial → Detalle de operaciones, la entrada y la salida se pintan con 3 decimales si el par lleva JPY (160.88899999999998 → 160.889) y con 5 en el resto (EURUSD 1.30193 se queda 1.30193). Vale para la tabla, la tarjeta del móvil, el CSV y las últimas operaciones de Inicio. El valor guardado no cambia. Sin cambio de env, estrategia, frenos ni órdenes._

_Anterior: 2026-12-01 (rama `cursor/chart-history-rotation-70f5`, sobre `23c617b`). El gráfico pinta otra vez las velas que ya están en la caché: el canvas se redimensiona al salir de una pestaña oculta y el rango va de la primera vela a la última. El par en pantalla ya no se queda con todos los GET de velas; los otros pares siguen su turno de M5. Sin cambio de env, estrategia, frenos ni órdenes._

_Anterior: 2026-12-01 (rama `cursor/liquid-keep-selection-70f5`, sobre `ae71a41`, merge `23c617b`). El panel ya no reescribe todo el HTML cada 20 s. El gráfico, el par y la temporalidad se quedan; solo se actualizan los números y, si cambia el libro, la lista de posiciones. La selección también queda en sessionStorage y en la URL. Sin cambio de env, estrategia, frenos ni órdenes._

_Anterior: 2026-12-01 (rama `cursor/chart-live-floating-70f5`, sobre `54b8f0b`). El P/G flotante del gráfico se recalcula en cada refresco con el bid/ask que ya está en memoria (`floating_pnl`, LONG al bid y SHORT al ask). Si no hay cotización fresca, se queda el profit del escritorio. El panel de 20 s lee ese mismo valor de la caché. Sin un GET nuevo ni un `manage` fuera de su ventana. Sin cambio de env, estrategia, frenos ni órdenes._

_Anterior: 2026-11-30 (rama `cursor/chart-floating-profit-70f5`, sobre `9585772`). El P/G flotante bajo el gráfico salía 0.00 USC: el snapshot ya trae `profit`, pero `Position` no lo guardaba y el escritorio no lo copiaba. Ahora se lee del mismo snapshot (`profit` / `unrealized_pnl` / `floating_pnl`) y el panel lo muestra en el gráfico y en el P/G flotante, sin un GET nuevo. Sin cambio de env, estrategia, frenos ni órdenes._

_Anterior: 2026-11-29 (rama `cursor/chart-sunday-span-70f5`, sobre `bce2f4e`). El domingo el GET de M5 pedía solo 12,5 h y caía entero en el hueco del fin de semana, así que Exness devolvía 0 velas y el gráfico salía «sin datos». Ahora pide 900 velas M5 (75 h) y guarda las 150 más recientes; M15 y H1 salen de esas. M1 pide como mucho 900 minutos. Sin cambio de env, estrategia, frenos ni secretos._

_Anterior: 2026-11-29 (rama `cursor/liquid-chart-gbpusd-tf-70f5`, sobre `2db3a06`). El gráfico en vivo añade GBPUSD. La lista sale de `LONDON_SYMBOL` y `FIX_SYMBOLS` (USDJPY, GBPUSD, EURUSD), no de una lista aparte. Hay selector M1 / M5 / M15 / H1, con M5 por defecto. M15 y H1 se arman con las velas M5. M1 es un pedido propio, solo del par que está en pantalla. En Londres [02:00, 05:00) ET y en los primeros 5 min del fix de las 16:00 no se pide vela. Sigue un GET como mucho cada 30 s, y no entra si la ventana de 2/s ya está llena. El JS sigue con hash. Sin cambio de env, estrategia, frenos ni secretos._

_Anterior: 2026-11-28 (rama `fix/liquid-chart-g3-asset-cache`, sobre `93d5526`). Los scripts de la gráfica se piden con un hash de contenido para que una caché de 24 h no deje el JS viejo. Sin cambio de env, estrategia, frenos ni secretos._

_Anterior: 2026-11-28 (rama `fix/liquid-chart-g3`, sobre `ab5f1b3`). Fase G3 de la gráfica: rótulo según mercado cerrado o socket caído, eje y lecturas en ET, y en 414 px la barra inferior no cubre el TP. Sin cambio de env, estrategia, frenos ni secretos._

_Anterior: 2026-11-28 (rama `fix/liquid-chart-friday-cache`, sobre `8885024`). La caché de la gráfica pide las velas M5 cerradas aunque no haya ticks, y guarda la hora de esa lectura si no había una previa. Así el fin de semana muestra el viernes y no «--:--». Sin cambio de env, estrategia, frenos ni secretos._

_Anterior: 2026-11-28 (rama `fix/liquid-chart-g2-p1`, sobre `264b08e`). Fase G2 de la gráfica, en la pestaña Posiciones: lightweight-charts 5.3 vendida, sondeo GET cada 5 s, atribución TradingView, líneas SL/TP de solo lectura y estados vacío/sin datos. El test cubre el camino vivo de `st.html` (perfil html, script y canvas). G1 queda reaplicada sobre este main. Cinco pestañas. Sin cambio de estrategia, frenos, secretos, órdenes ni Render env._

_Anterior: 2026-11-28 (rama `cursor/historial-deals-chart-385b`, sobre `15da7c4`). El panel lee las mismas flags que el backfill escribe. Un cierre de Exness que ninguna fila visible ya muestra se añade desde la copia de deals. La 440549 sale como cierre manual HQ. La curva lleva alto propio para que no quede en cero. Sin merge, sin deploy, sin Render._

_Anterior: 2026-11-28 (rama `cursor/historial-live-curve-385b`, sobre `62188b0`). El Historial se ordena por la hora de cierre, la más reciente primero, y desempata por ticket. Si falta entrada, salida, lado o lotes y hay ticket, el backfill los rellena del deal y no borra un precio ya guardado. La curva arranca en el balance de inicio del ciclo (30086 en la vista previa). Sin merge, sin deploy, sin Render._

_Anterior: 2026-11-28 (rama `cursor/historial-live-curve-385b`, sobre `62188b0`). Un `combo_lon_` ya cerrado con el lado o el par mal guardados se cruza si ese día ET hay un solo cierre USDJPY. Un Fix que no llegó a abrirse no queda pendiente. Cada pendiente deja una línea sin importes. Sin serie guardada, Rendimiento suma el P/L realizado desde el balance de inicio del ciclo. Sin merge, sin deploy, sin Render._

_Anterior: 2026-11-28 (rama `cursor/historial-blank-chart-usd-385b`, sobre `77a4fc8`). Una pata ya `done` (o `filled` con salida) sin ticket ni P/L se cruza por el día, igual que una `waiting`. En `combo_lon_` sin par se asume USDJPY. Si no hay ticket, no se reescribe el flag y sigue pendiente. El Historial abre con un solo «Rendimiento» y solo la gráfica de 30 días. El USD de una pérdida lleva el mismo menos que el USC. Sin merge, sin deploy, sin Render._

_Anterior: 2026-11-27 (rama `cursor/historial-book-square-385b`, sobre `ea25569`). El Historial pinta la pata del 25 nov que sigue `filled` sin ticket: la tabla y el resumen usan las mismas operaciones. Lotes, entrada, salida y motivo salen del flag (`cierre 11:00 ET`, `cierre manual HQ`). Un libro vacío ya publicado muestra 0.00; sin lectura sigue «sin datos». El encabezado del #111 sigue. Sin merge, sin deploy, sin Render._

_Anterior: 2026-11-27 (rama `cursor/liquid-header-layout-42b1`, en main `ea25569`). Encabezado del panel: sin el texto «Exness Standard Cent (USC)»; el distintivo queda a la derecha del logo, en la misma fila; el logo de la cabecera es más grande. El fondo del menú arranca oculto y no tapa la página. La barra inferior no cubre el final de la pestaña. Riesgo separa las dos tarjetas. Al cambiar de pestaña la vista vuelve arriba. Sin merge, sin deploy, sin Render._
_Anterior: 2026-11-27 (rama `cursor/liquid-chart-g1-05fe`). Fase G1 de la gráfica, solo lectura y sin UI. El ciclo guarda hasta 150 velas M5 cerradas de USDJPY y EURUSD (un GET cada 30 s, `timeframe=M5`, `price_type=bid`), el bid/ask del libro de cotizaciones y la posición con SL/TP de la orden `sltp`. `GET /chart/<SYMBOL>.json` usa la misma contraseña del panel y responde 405 al resto. Si el feed cae, la hora queda congelada y `stale` es verdadero. `AI_FLOOR_CHART_CACHE=0` apaga esos GET; si no está definida, la caché sigue encendida y no cambia órdenes. Sin merge, sin deploy, sin Render._

_Anterior: 2026-11-27 (rama `cursor/fase3-panel-77ab`). Fase 3 del panel: el diseño aprobado (misma pieza de cristal, mejor jerarquía), el logo 1 y el tema en el lateral o en Configuración. Un Fix omitido queda `skipped` y no pinta una fila vacía. El enlace Exness se renueva en cada tick de 30 s. El despliegue lee `RENDER_INSTANCE_ID` si no hay commit de Render. Se quitan servidor, ping y tiempo activo. El libro vacío muestra 0.00 y el tope por operación también. Sin merge, sin deploy, sin Render._

_Anterior: 2026-11-27 (rama `cursor/liquid-panel-phase2-ef5c`). El panel se refresca cada 20 s sin perder la pestaña ni el scroll. El precio y el P/L flotante salen de un GET cacheado (como mucho uno cada 30 s) o de las marcas que el ciclo ya guardó. El resumen de las 17:00 y el de las 21:15 dicen Exness. El TP del Fix es 2R del SL real y se mueve si el SL cambia. «Conexión Exness» lee el enlace y el latido. BRAKE_STATE se registra, se guarda y se muestra. Sin merge, sin deploy, sin Render._

_Anterior: 2026-11-27 (rama `cursor/london-flag-flat-backfill-6099`). Una pata Londres `filled` cuyo ticket ya no está en el broker queda `exited` en el backfill del ciclo, con `position_id` y P/L si el deal se cruza. `london_book_count` ignora un `open_time` vacío y no repite la alerta. Sin merge, sin deploy, sin Render._

_Anterior: 2026-11-21 (rama `fix/historial-exness-backfill`, sobre `c0f37d1`). Backfill GET-only del historial con deals de Exness (entrada, salida, P/L; motivo de los logs del Floor). Las salidas nuevas guardan `exit_price` y `pnl`. Sin cambio de órdenes, frenos, `AI_FLOOR_GIT_COMMIT` ni Render. Sin merge y sin deploy._

_Anterior: 2026-11-21 (rama `cursor/liquid-closed-market-8910`, sobre `b8a843a`). Con el mercado cerrado el panel usa la última lectura ya guardada y `RENDER_GIT_COMMIT`. No llama a Exness. Solo un libro viejo pasa a «Mercado cerrado»; un latido viejo o un proveedor sin configurar siguen en Degradado. Sin merge y sin deploy._

_Anterior: 2026-11-21 (rama `cursor/london-book-exit-5ce5`, base `main`). El primer HTTP 202 no manda alerta HIGH. La alerta sale si el cierre es rechazado, si hay una excepción, o si dos minutos después el ticket sigue abierto. Si ese ticket ya no está, no se cierra otra posición. Un cierre parcial (`?volume=`) no se reenvía. Sin cambio de `AI_FLOOR_GIT_COMMIT`, flags, frenos ni Render. Sin merge y sin deploy._

_Anterior: 2026-11-21 (rama `cursor/liquid-glass-dashboard-8910`). Revisión HQ del panel Liquid Glass, sin merge. El ciclo deja en la instantánea la cuenta, posiciones y órdenes que ya leyó. De 900px hacia abajo hay tarjetas y una sola columna en Riesgo. Sin otra llamada al broker, sin cambio de órdenes, frenos, flags, `AI_FLOOR_GIT_COMMIT` ni Render. Sin deploy._

_Anterior en esta rama: 2026-11-21. Panel Liquid Glass, solo lectura. Los topes de Riesgo salen de `account_risk_cap` y `ExnessBrakes._limits`. Nombre visible «Jt Trading Floor»._

_Anterior: 2026-11-20 (rama `cursor/liquid-glass-dashboard-8910`). Panel Liquid Glass, solo lectura, sobre las lecturas Exness y de sistema que ya existían. Claro/oscuro, cinco secciones en español, sin animación. El SL/TP visible sale de la orden `sltp` ligada por `position_id`. No cambia ejecución, frenos, flags, `AI_FLOOR_GIT_COMMIT` ni Render. Sin merge, sin deploy._

_Anterior: 2026-11-20 (rama `cursor/exness-purge-paper-oanda-5ce5`, sobre #100). La purga es un comando aparte, en seco si no se confirma. La copia usa el backup en línea de SQLite e incluye el WAL; si no hay el doble de espacio libre, no borra. Después vacía las tablas paper y hace VACUUM. Hay que parar el servicio antes, o reiniciarlo justo después. No corre al desplegar y no se ejecuta sin orden del CEO. Los módulos OANDA y paper siguen en el árbol. Sin cambio de `AI_FLOOR_GIT_COMMIT`, flags, frenos ni Render. Sin merge y sin deploy._

_Anterior: 2026-11-15 (rama `cursor/exness-dashboard-labels-083e`). Las insignias de ejecución del panel leen el mismo armado que el adaptador Exness, sin cambiarlo. Con las dos claves exactas dicen «Ejecución real activa · Exness». El lateral deja el experimento y muestra los pares del session combo. Sigue sin cambio de ejecución, frenos, flags ni reinicio. Sin merge, sin deploy._

_Anterior: 2026-11-15 (rama `cursor/exness-dashboard-labels-083e`). Con `AI_FLOOR_BROKER=exness` el panel y el resumen en español dicen Exness Standard Cent (USC), muestran saldo y equity (USC y USD = USC/100) y los frenos guardados, en solo lectura. El día 1 y el contador de operaciones empiezan en la primera orden real de Exness posterior al corte; antes, «Esperando primera operación real», día 0 y 0 operaciones. Lo de OANDA práctica queda en «Histórico OANDA práctica». No cambia ejecución, frenos, flags ni el reinicio. Sin merge, sin deploy._

_Anterior: 2026-11-14 (rama `cursor/exness-brake-state-log-ca6d`). Al arrancar el camino Exness, después del reinicio de lanzamiento, una línea INFO lee el equity vivo y el estado guardado de los frenos. No escribe. Sin merge, sin deploy, sin cambio de flags ni de Render._

_Anterior: 2026-11-14 (rama `cursor/exness-risk-cap-launch-reset-12c0`, apilada sobre el ritmo de entrada). El tope por trade lee `AI_FLOOR_EXNESS_RISK_CAP` si es un decimal positivo en la divisa de la cuenta; si falta o no vale, sigue en 100 USC o 5 USD. `AI_FLOOR_LAUNCH_RESET_TOKEN` vacío no hace nada. Con un token, el arranque lee el equity vivo y, solo si puede, copia las bases y deja un corte de fecha; no borra filas. El panel usa ese corte, no los contadores guardados en 0. El mismo token no se repite. Las claves reales no cambian. Sin merge, sin deploy, sin cambio de Render. Ver `docs/exness_api.md`._

_Anterior: 2026-11-12 (rama `cursor/exness-entry-pace-4ecf`, apilada sobre la preparación en vivo). El hueco mínimo de Exness espera en vez de rechazar. El socket no reabre cada segundo si el servidor acepta y cierra. El session combo, de 02:00 a 05:00 ET, usa el reloj real y como mucho un `manage` cada 30 s. Frenos USC 200/1000 y tope 100 sin cambios. Todo sigue apagado. Sin merge, sin deploy, sin cambio de Render. Ver `docs/exness_api.md`._

_Anterior: 2026-11-12 (rama `cursor/exness-live-prep-f50a`, apilada sobre la cuenta USC). Con el broker Exness el proceso abre el socket de ticks y `candles()` pide velas M5. Un plan del motor no puede salir como orden Exness: solo el session combo. `cryptography` queda en el lock que instala Render. Todo sigue apagado. Sin merge, sin deploy, sin cambio de Render. Ver `docs/exness_api.md`._

_Anterior: 2026-11-12 (rama `cursor/exness-usc-account-76d4`, apilada sobre el feed M5). Cuenta centavo USC de 10,000: frenos 200/1000 USC, tope 100 USC, campos vivos de cuenta, contrato, velas y ticks. La ejecución real sigue apagada. Ver `docs/exness_api.md`._

_Anterior: 2026-11-11 (rama `cursor/exness-m5-feed-76d4`, apilada sobre el session combo). Feed M5 de Exness apagado: `AI_FLOOR_EXNESS_M5_FEED` exacto `1` y `AI_FLOOR_BROKER=exness`. No arma la ejecución real. Ver `docs/exness_m5.md`._

_Anterior: 2026-11-11 (rama `cursor/session-combo-exness-76d4`, apilada sobre el adaptador Exness). Estrategia London/NY preparada y apagada: `AI_FLOOR_SESSION_COMBO` exacto `1` y `AI_FLOOR_BROKER=exness`. Entradas solo en la ventana viva, tamaño con el fill real, estado del día en el almacén de flags. La bandera sola no envía órdenes. Siguen haciendo falta las dos claves de ejecución real. Sin merge, sin deploy, sin Render. Ver `docs/session_combo.md`._

_Anterior: 2026-11-11 (rama `cursor/exness-api-broker-76d4`). Adaptador Exness Trader API preparado y apagado (`AI_FLOOR_BROKER=oanda` por defecto). Órdenes reales solo con `AI_FLOOR_EXNESS_REAL_EXECUTION=1` y `AI_FLOOR_EXNESS_REAL_CONFIRM=EXNESS_REAL_AUTHORIZED`. Sin merge, sin deploy, sin cambio de Render. `REAL_EXECUTION_ENABLED` sigue False. Ver `docs/exness_api.md`._

_Anterior: 2026-11-11 (rama `cursor/ema-only-flag-92df`, DEC-EMA-ONLY-1, preparado y apagado). `AI_FLOOR_EMA_ONLY` exacto `1` en OANDA practice: el router no envía órdenes del motor (ni LIMIT de retroceso ni mercado) y anota `NOT_ROUTED` / `ema_only`. Una LIMIT de retroceso sin fill se cancela una vez (`EMA_ONLY`) y se relee el libro, aunque `AI_FLOOR_LIMIT_MANAGEMENT_V2` esté apagado. Una posición llena y una operación EMA no se cancelan. EMA, conciliación y la gestión siguen igual. Sin la clave, el ciclo no cambia. Sin merge, sin deploy, sin cambio de `render.yaml`. REAL sigue bloqueado._

_Anterior: 2026-11-11 (rama `cursor/xai-rate-limit-v2-923d`). Reintentos de xAI ante HTTP 429 detrás de `XAI_RATE_LIMIT_V2`, apagado por defecto: el ciclo actual no cambia. Exacto `1` serializa las llamadas y espera con backoff, respetando `Retry-After` hasta 60 s, con tope de reloj de 90 s por llamada y 180 s por ciclo (HTTP incluido; el watchdog es 300 s); después sigue el fallo cerrado, sin otro proveedor. Sin merge, sin deploy, sin cambio de Render, de estrategia ni de órdenes. REAL sigue bloqueado. Ver `docs/provider_migration.md`._

_Anterior: 2026-11-07 (America/New_York; rama `cursor/xai-provider-migration-9b96` apilada sobre `cursor/ema-cross-demo-9b96`). xAI preparado y apagado; el cambio de proveedor solo lo anota el runner después de una confirmación del owner en el panel, con la cuenta plana, y no al arrancar. EMA 10/21 preparado y apagado. Ninguno está mergeado ni desplegado. REAL sigue bloqueado. Ver `docs/provider_migration.md` y `docs/ema_cross.md`._

_Anterior en esta pila: 2026-11-07 (DEC-EMA-1). Estrategia EMA 10/21 EURUSD, flag `AI_FLOOR_EMA_CROSS` apagado. DEC-FX-SL-3 (LIMIT 12,5 pips, SL 25 / TP 50, parciales y trail) no cambia._

_Anterior: 2026-11-03 (America/New_York; rama `feat/fx-sl-fixed-25`, DEC-FX-SL-3 aprobada por el owner (sustituye a DEC-FX-SL-2): LIMIT de retroceso EURUSD a 12,5 pips fijos de la señal (sin ATR); SL fijo 25 pips y TP fijo 50 pips (2R) desde la LIMIT/entrada; `limit_through_stop` solo si la LIMIT queda en/tras la invalidación estructural. Sin commit, sin merge, sin deploy; sin cambios de UI, env ni Render. REAL sigue bloqueado. Ver `CHANGELOG_AGENT.md`)._

_2026-11-11 (`cursor/limit-management-v2-c632`, DEC-LIMIT-MGMT-1, preparado y apagado). A+B solo en OANDA practice. Sin las claves: LIMIT 24 h y 12,5 pips, sin cancelar ni reemplazar. Con `AI_FLOOR_LIMIT_MANAGEMENT_V2=1`, tras una cancelación aceptada se vuelve a leer el libro del broker y no se envía si queda una operación o una orden. REAL sigue bloqueado. Sin merge, sin deploy, sin cambio de `render.yaml`. Ver `CHANGELOG_AGENT.md`._

_Anterior: 2026-11-03 (America/New_York; rama `feat/fx-sl-20-25`, DEC-FX-SL-2 aprobada por el owner: SL FX/EURUSD 20–25 pips, TP 2R (40–50); la LIMIT de retroceso EURUSD mide SL/TP y R desde el precio límite. Sin commit, sin merge, sin deploy; sin cambios de UI, env ni Render. REAL sigue bloqueado. Ver `CHANGELOG_AGENT.md`)._

_Anterior: 2026-11-01 (America/New_York; rama `cursor/menu-home-layout-cc4c`, borrador solo de UI: pastilla del menú más fina, iconos centrados, sin buscador, «Día N de 30» una sola vez, panel abierto más estrecho en el teléfono. Sin merge, sin deploy, sin cambios de motor, órdenes, Render ni secretos. REAL sigue bloqueado. Antes: menú de cristal y paleta en `main` `667f967`. Ver `CHANGELOG_AGENT.md`)._

_Anterior: 2026-10-22 (America/New_York; rama `feat/fx-sl-week-hold`: DEC-FX-SL-1, DEC-HOLD-WEEK-1, DEC-REVERSAL-1, runbook del reinicio 2026-10-25. Anterior: 2026-10-18; ver `CHANGELOG_AGENT.md` — hardening OANDA demo: límite diario, botón de emergencia, drift-clear, cierre del viernes, Historial; todo OFF salvo el botón)._

_Estado anterior: 2026-10-14 (America/New_York). Esta es la única fuente de estado; cualquier PR que cambie el estado debe actualizar este archivo._

**Entorno:** PAPER / DEMO únicamente · `REAL_EXECUTION_ENABLED = False` · NAS100 OFF · runtime V2 y SYSTEM HEALTH INACTIVE · sin deploy V2.
**main:** `1c9118c` (merge PR #41).

## Fases
| Fase | Nombre | Estado | PR | SHA (merge) |
|---|---|---|---|---|
| 0 | V1 Baseline / V2 Freeze | CERTIFIED | #4 | `1ab735ec` |
| 1 | Observability & Health | CERTIFIED | #6 | `1f3362f4` |
| 2 | Market Evidence | CERTIFIED | #7 | `c7aaafb4` |
| 3 | Setup Validator | CERTIFIED | #8 | `b8b7493d` |
| 4 | Trade Planner 3R | CERTIFIED | #9 | `3edb6480` |
| 5 | Risk Engine V2 | CERTIFIED | #10 | `b3e93dfc` |
| 6 | Multi-Setup / Conflict | CERTIFIED | #11 | `405df6a8` |
| 7 | AI Agent Floor | CERTIFIED | #12 | `2753130d` |
| 8 | Execution / Fill / Trade Manager | **CERTIFIED** (2026-10-10, control delegado; revisión cruzada Codex/Claude) | [#13](https://github.com/bebote0997/ai-market-system/pull/13) | `4974408e` |
| 9 | Email + Slack alerts | **CERTIFIED** (ligera, 2026-10-11; F09-T18 diferido al pre-flight de la Fase 13) | #21, #27, #31 | `7acf384` |
| 10 | Command Center / Display V2 | **CERTIFIED** (ligera, 2026-10-11; capturas móviles diferidas a la Fase 13) | #23, #31 | `7acf384` |
| 11 | Chaos / Failure Testing | **CERTIFIED** (ligera, 2026-10-11) | #29 | `d6c8ebe` |
| 12 | E2E replay determinista | **CERTIFIED** (ligera, 2026-10-11; NOT VERIFIED del verificador es por diseño) | #32 | `22af2e9` |
| 13 | Demo PAPER 30 días | **STARTED** 2026-10-14 08:29 ET (GO del owner; día 1/30, opción B, ver DEC-13.1) | — | main `1c9118c` |

Progreso certificado: 13/14 (92.86 %). Las fases 9-12 tienen certificación ligera bajo control delegado a Grok Bot, pendiente de confirmación del owner. Detalle: `docs/phases/`.

## Demo de broker OANDA (2026-10-17, borrador → PR)
- Conector OANDA practice (solo EURUSD) + `BrokerDemoRouter` detrás de `AI_FLOOR_BROKER_DEMO_ROUTING` (**apagado por defecto**; dry-run opt-in, script de una sola orden de prueba con confirmación explícita). `REAL_EXECUTION_ENABLED = False`; el host live es inalcanzable para órdenes; la vista Real del dashboard es solo lectura (GET summary). Detalle: `docs/oanda_adapter.md`.
- Seguridad: cabeceras (HSTS/CSP/X-Frame-Options/nosniff/Referrer-Policy) vía middleware ASGI, redacción de logs, ficheros SQLite 0600, sin IDs/tokens en el repo. Detalle: `docs/security_audit.md`.
- El paper trading sigue intacto y es la única ruta activa hasta que el owner active la demo de broker.
- 2026-10-19 (`feat/demo-from-zero`): con el enrutado ON el dashboard (Overview/Trades/Decisions/experimento) muestra solo el demo OANDA desde 2026-10-18 18:25 ET (`AI_FLOOR_DEMO_EPOCH`), «Día N de 30» desde la primera operación enrutada; los datos PAPER previos se archivan (copia única en `archive/`, nunca se borran). Enrutado OFF ⇒ sin cambios.
- 2026-10-19 (`feat/demo-gates-oanda`, DEC-DEMO-GATE-1): con el enrutado ON el gate PAPER de drawdown 5 % (Risk V2) usa solo el NAV OANDA practice vs la base del demo 99 999,98 (fail-closed si no se lee) y el resumen diario de Slack reporta cifras del demo OANDA. Enrutado OFF ⇒ sin cambios.
- 2026-10-19 (`feat/ops-diag-fixes`, DEC-WATCHDOG-2 / DEC-LATCH-PERSIST-1): watchdog 300 s (volcado 240 s, heartbeat de progreso por símbolo), logs de cierre/breakeven del router, dashboard demo con límite de pérdida diaria, R por operación y «Día N de 30» (tope «completo»), tests de persistencia de latches (ya persistían en SQLite), log `DAILY_SUMMARY_SENT source=OANDA_DEMO`. Sin cambios de env/flags/fingerprint/preflight.
- 2026-10-19 (`feat/summary-trading-day`, DEC-SUMMARY-DAY-1): el resumen diario de Slack cubre el día de trading 17:00 → 17:00 NY (clave = fecha NY de su cierre; sin resúmenes de sábado/domingo; días pendientes tras una caída se envían una vez, máx. 5); PAPER y OANDA agregados sobre esa ventana. Revisión Codex: outbox de resúmenes persistidos sin enviar tras un crash (reclamado sin resultado ⇒ `UNKNOWN`, nunca reenviado); NAV/Balance/abiertas/«Día N» del demo OANDA a la hora de envío «(a las HH:MM ET)»; ganadoras «—» si falta un P&L.
- 2026-10-19 (`feat/pause-xauusd`, DEC-XAU-OFF-1): XAUUSD pausado en el motor PAPER por código (`runtime/symbol_pause.py`); su posición PAPER abierta se cierra a mercado (simulado) con `SYMBOL_PAUSED`. EURUSD, demo OANDA, fingerprint, preflight y env sin cambios.
- 2026-10-22 (`feat/fx-sl-week-hold`, DEC-FX-SL-1): FX (EURUSD; no XAUUSD/índices) con SL ajustado a [45, 60] pips y TP fijo 2R del SL ajustado (sustituye la 3R para FX); config en `core/fx_policy.py`, override opcional por env; fingerprint sin cambios. **Sustituida por DEC-FX-SL-2** (2026-11-03).
- 2026-11-03 (`feat/fx-sl-20-25`, DEC-FX-SL-2): SL FX ajustado a [20, 25] pips, TP fijo 2R (40–50 pips). LIMIT de retroceso EURUSD: SL = invalidación estructural medida desde la LIMIT y ajustada a [20, 25], TP = LIMIT ± 2R; unidades, aprobación y R de parciales/BE/trailing desde la LIMIT. Ruta MARKET con DEC-FILL-ANCHOR-1/2 sin cambios. **Sustituida por DEC-FX-SL-3** (2026-11-03).
- 2026-11-03 (`feat/fx-sl-fixed-25`, DEC-FX-SL-3): LIMIT de retroceso EURUSD a 12,5 pips fijos de la señal para todos los setups (sin ATR). SL fijo 25 pips y TP fijo 50 pips (2R) desde la LIMIT o, en la ruta MARKET, desde la entrada (fill-anchor conserva 25/50); `FX_SL_MIN_PIPS = FX_SL_MAX_PIPS = 25`. `limit_through_stop` solo si la LIMIT queda en o más allá de la invalidación estructural; plan inválido rechazado antes del cierre por reversión. Ejemplo LONG: señal 1.10650 ⇒ LIMIT 1.10525, SL 1.10275, TP 1.11025. Parciales/BE/trailing anclados al precio LIMIT (no al fill). 25/50 no configurable: los env `AI_FLOOR_FX_SL_MIN_PIPS`/`_MAX_PIPS`/`AI_FLOOR_FX_TP_RR` se ignoran con warning `FX_SL_OVERRIDE_IGNORED`. Pendiente: PR, merge y deploy con la cuenta plana.
- 2026-10-22 (`feat/fx-sl-week-hold`, DEC-HOLD-WEEK-1): duración máxima una semana (cierre en lo primero de viernes 16:45 NY y 5 días de trading tras el fill), sin entradas vie 16:45 → dom 17:00 NY; PAPER y router demo; Day-1 < 0.5R desactivado (flag opcional), Day-2 retirado.
- 2026-10-22 (`feat/fx-sl-week-hold`, DEC-REVERSAL-1): setup opuesto con la operación en beneficio ⇒ cerrar y abrir la nueva dirección (todos los gates); en pérdida ⇒ conservar. Demo OANDA: ON por defecto con el enrutado (`AI_FLOOR_DEMO_REVERSAL=0` la apaga). PAPER: valor nuevo `V2_OPPOSITE_SETUP_POLICY=REVERSE_IN_PROFIT`, default sigue `BLOCK` (no fijarlo en Render con la DB actual: cambia el fingerprint).
- 2026-10-22 (`feat/fx-sl-week-hold`, DEC-MANUAL-CLOSE-1): botón «Cerrar operación» en el Floor (owner con contraseña, dos clics, solo enrutado ON en práctica; el router cierra con su ruta de cierre, motivo `MANUAL_CLOSE`, alerta Slack; idempotente).
- 2026-10-22 (`feat/fx-sl-week-hold`, DEC-ALERTS-REDESIGN-1): alertas Slack/email estilo Floor (Block Kit con barra de color y botones de enlace, email HTML oscuro), solo con datos del demo OANDA; sin volcados JSON; alertas macro plegadas en el resumen diario; «Por qué» = una frase de ≤90 caracteres construida con la evidencia estructurada del setup (barrida/niveles 5M, ruptura/retroceso 15M, estructura 1H). Enlace del Floor: `AI_FLOOR_PUBLIC_URL` (o `RENDER_EXTERNAL_URL`).
- 2026-10-22 (`feat/fx-sl-week-hold`, DEC-OANDA-ONLY-1): `AI_FLOOR_RESULTS_SOURCE=OANDA_DEMO` ⇒ dashboard, Floor y resumen de Slack solo con resultados OANDA (PAPER interno); default sin cambios; fingerprint sin cambios. Runbook del domingo actualizado (scheduler/runner a 1, enrutado, clave de resultados, época/base).
- 2026-10-22 (`feat/fx-sl-week-hold`): rama con merge de PR #54 (vista Floor) y runbook `docs/runbooks/sunday_restart_2026-10-25.md` para el reinicio del demo (época nueva). Pendiente del owner: revisión/merge del PR, decisión de reanudar el enrutado (DEC-DEMO-PAUSE-1) y deploy. Sin cambios en Render.

## Abierto (ver `docs/issues.md`)
- ISSUE-008 / ISSUE-009 (bloquean activación de SYSTEM HEALTH).
- Fase 8 cerrada: HIGH-8.1 y M-5 CLOSED. Seguimientos: ISSUE-012 (vela no cerrada en fill pendiente; adaptadores reales la filtran), ISSUE-013 (notas MEDIUM del status_verifier).
- Carry-forwards: H04 restante, H15, trazabilidad deploy/build/config/run, Email Fase 9, stash@{0}, CF-P5-OPENRISK, rollback/compatibility gate Fase 6.

## Decisiones pendientes del owner (ver `docs/decisions.md`)
- [x] DEC-8.18 — APPROVED 2026-10-10 (owner): procedimiento de verificación de estado tal cual (ejes, H5).
- [x] DEC-8.19 — APPROVED 2026-10-10 (owner): opción (a), precondición flat bajo A2.
- [x] Nuevo baseline económico/freeze tras HIGH-8.1 (A2: cuenta PAPER nueva USD 10 000, DB nueva, sealed genesis — DEC-8.20 aprobado como política) — dejado de lado por DEC-13.1 (opción B, 2026-10-14).
- [x] DEC-8.23 — APPROVED 2026-10-10: gates en vivo de Fase 8 → evidencia offline/replay; nada en vivo antes de la Fase 13; la validación en vivo diferida (G2–G5, G8, G11, G15) se hace durante el demo de 30 días de la Fase 13, tras certificar las Fases 8–12 y con aprobación operativa explícita.
- [x] DEC-8.24 — APPROVED 2026-10-10 (Grok Bot, control total delegado): G8/G15 diferidos a Fase 13 (se informa al owner).
- [x] DEC-8.18a — 2026-10-10 (Grok Bot, control delegado): sin firma H5; Q1–Q8 automatizadas (`replay/status_verifier.py`).
- [ ] DEC-8.22-a…j / OP-1…OP-7 (NOT AUTHORIZED).
- [ ] Autorizar `AI_FLOOR_CLOUD_RUNNER` / `AI_FLOOR_SCHEDULER` en Render (hoy `0`): solo junto con `AI_FLOOR_BROKER_DEMO_ROUTING=1` (regla del owner 2026-10-22: nunca ciclos solo-PAPER; ver runbook del domingo).

## Próximos pasos hacia el demo PAPER de 30 días
1. Fase 8 CERTIFIED y mergeada (PR #13).
2. Fase 9 en main (PR #21). #24 (recuperación al reinicio) y #25 (worker aislado) cerrados por la PR de `v2/phase9-alert-worker`. Pendiente: prueba real F09-T18 en Render. Fase 10 en main (PR #23). Siguiente: Fase 11 (17 escenarios de fallo como tests).
3. Owner: secretos en Render (`OPENAI_API_KEY`, `TWELVE_DATA_API_KEY`, `AI_FLOOR_DASHBOARD_PASSWORD`, opcional `SLACK_WEBHOOK_URL`) y aprobación del baseline A2.
4. Orden acordado por el owner (2026-10-10): completar y certificar Fases 8–12 (sin ninguna ejecución en vivo), luego Fase 13 = demo PAPER de 30 días. No se toca Render, flags, scheduler ni deploy hasta entonces.

## Correcciones de seguridad (2026-10-13, draft PR `v2/security-fixes`)

Fixes de la auditoría de seguridad de `main@8b11da0` (M-1, L-1..L-7, I-1..I-5): login del dashboard con rate limit, bloqueo temporal y expiración de sesión; dependencias fijadas con hashes; clave de Twelve Data en cabecera; sin email personal por defecto. Detalle en CHANGELOG_AGENT.md. **Acción del owner antes del próximo deploy:** `AI_FLOOR_DASHBOARD_PASSWORD` ≥ 12 caracteres; para email, `AI_FLOOR_ALERT_EMAIL_FROM`/`_TO`. Sin cambios en Render ni activación.

## Correcciones locales autorizadas (2026-10-11)

Alertas: evidencia 5m read-only, PNG Agg/CID y recuperación cada 60 s. Dashboard: filtros SQL antes del LIMIT y captura DASHBOARD_ERROR. Detalle y validación en fases 09/10 y CHANGELOG_AGENT.md. No cambia certificación ni activa runtime; sin commit/deploy.

## DEC-14.1 — cambio local autorizado (2026-10-11 10:00 ET)

Implementación de política opuesta detrás de `V2_OPPOSITE_SETUP_POLICY` (default `BLOCK`),
owner Jeferson Tejeda. Sin activación, deploy ni cambios en Render. Demo prevé `STRUCTURE_CHANGE`.
Pruebas deterministas nuevas y restart con abandono seguro; detalle en fase-06 y CHANGELOG_AGENT.md.
Replay original no disponible en workspace: `docs/replay/dec14_impact.txt` registra **NO_DATA**;
comparación/certificación quedan pendientes. Review fixes: planner de main restaurado, ruta nueva
solo con OPEN del mismo símbolo sin pendientes, similitud a 0.25 del stop original. Plan V1
del runtime se rechaza antes del cierre; contrato fixed-3R no relajado. Corpus original
Twelve Data ausente, no regenerable offline. Baseline: 1540 tests, cinco fallos de dashboard
y un gate histórico del broker ajustado por la adición exacta close_market; ISSUE-012 esperado.
Review final: ruff PASS; pytest 1541 passed, 5 fallos dashboard preexistentes, 1 xfailed,
1100 subtests passed. Fixes locales listos; sin certificación/activación adicional.

## Historia
El Libro Maestro en Word (versión 1.9, 2026-10-07) queda **archivado/histórico**; no se versiona aquí ni se actualiza más.

## DEC-14.2 — implementación local autorizada (2026-10-11 11:33 ET)

Owner Jeferson Tejeda: `V2_PLANNER_POLICY` implementado localmente, default V1; V2_F3 planifica 3.00R y aplica piso PAPER 2.50R en ambas rutas runtime. Demo configurará `V2_PLANNER_POLICY=V2_F3` con GO operativo; independiente de la política de setups opuestos. Sin activación, merge, deploy ni cambios en Render; Fase 13 sigue NOT STARTED.

Validación DEC-14.2: ruff y suite unittest completa PASS (1520 tests, 1 expected failure). Pytest completo: 1514 passed, 1 xfailed; 5 fallos previos del harness de señales de Fase 8 (`TestCaseFunction.failures`). Commit local pendiente de autorizar la corrección mínima de esos dos tests y obtener pytest verde.

## PR #37 — dashboard follow-up autorizado (2026-10-13)

Implementación en `v2/dashboard-luxury`: origin/main ya integrado (`8b11da0`, merge no-op).
JSON formateado/colapsable, layout móvil hasta 768px, lecturas/tablas/caché acotadas;
Setups y email opcional leen `candle_cache.db` en solo lectura, compatibles con el esquema
pre-demo de cierres 5m (no OHLC inventado). PNG de email mediante Agg, flag
`AI_FLOOR_SETUP_CHART_EMAIL` OFF por defecto. Rama pre-demo inspeccionada, no mergeada.
Detalle/evidencia en fases 09/10 y CHANGELOG_AGENT.md. PR sigue draft; sin certificación,
activación, merge a main, cambios en Render ni deploy.

Validación PR #37: suite completa 1629 tests OK (2 skipped, 1 expected failure); 58 checks
enfocados PASS, Chromium CSS y app móvil PASS, Ruff/diff-check PASS.

PR #37 History review fix (P2, 2026-10-13): tablas separadas por tipo conservan
las páginas SQL de 200 filas sin descartar evidencia. Regresión en memoria y
17 tests Phase 10 PASS; baseline local con dos errores por matplotlib ausente.
Sin cambio de certificación, activación, commit ni deploy.

Validación final del fix History: 1630 tests en 190.121 s; mismos dos errores
preexistentes por matplotlib ausente, 2 skipped, 1 expected failure; sin fallos nuevos.
Suite enfocada: 17 PASS; git diff --check PASS. Ruff no disponible en el entorno.

## Pre-demo fixes — rama `v2/pre-demo-fixes` (2026-10-13, draft PR, sin merge/deploy)

Tarea asignada por el owner: regla de duración de trade (cierre NY 17:00 ET Day-1 < +0.5R / stop a entrada,
salida Day-2 por estructura adversa, cierre forzado Day-2, viernes 17:00 ET cierra todo), macro NO_DATA con
razón clara + alerta + un reintento (sigue NO_DATA => sin trade), sin PARTIAL_AI_FAILURE falso en ciclos WATCH,
alertas de orden/posición con datos reales, caché de velas para gráficos (`AI_FLOOR_CANDLE_CACHE_PATH`
opcional). REAL OFF, NAS100 bloqueado, Fase 13 sigue NOT STARTED. Limitación conocida: el oráculo REX (solo V1)
no modela la regla de duración; los runs donde actúa salen INVALID en `replay.rex_chain`.
Validación: ruff PASS; pytest 1624 passed, 1 skipped, 1 xfailed (baseline 1590 passed, 1 skipped, 1 xfailed).
Revisión Codex (4 hallazgos: 1 HIGH, 3 MED) corregida en la misma rama: salida Day-2 por estructura en orden
temporal con SL/TP (también fuera de sesión), revalidación de frontera en la escritura CAS, precios de la regla
desde evidencia comprometida con catch-up ON, SL de la posición en alertas. pytest 1631 passed, 1 skipped, 1 xfailed.
Seguimiento (misma rama, PR #39): órdenes PENDING canceladas por tiempo en el viernes 17:00 ET o el cierre NY Day-2
tras su envío, lo que ocurra antes (`TIME_CANCEL_FRIDAY_NY_CLOSE` / `TIME_CANCEL_DAY2_NY_CLOSE` en `ORDER_CANCELLED`),
en el pase fuera de sesión y en cada ciclo antes del fill. Setup ID de alertas en la ruta de setup original: se toma
del run que envió la orden (sin registro sigue NO_DATA). pytest 1640 passed, 1 skipped, 1 xfailed (baseline 1631).

Review fixes PR #39 (2026-10-13): el catch-up de posiciones conserva `STALE_PAPER_STATE` tras dos CAS fallidos
de cancelación; no permite fills ni nuevas órdenes en ese ciclo. Signal (UTC) usa `order.as_of`, con fallback
exclusivo al review del run que envió la orden; nunca al run posterior que la cierra. Dos regresiones reproducen
los hallazgos antes del fix. Validación final registrada en CHANGELOG_AGENT.md; Fase 13 sigue NOT STARTED.

Owner-approved gold options 1 y 4 ONLY (2026-10-13, PR #39): caché macro conserva el snapshot anterior
en la frontera de refresco de 6 h, elige una versión por event ID visible al slot y sella evidencia nueva
al completar el fetch (sin lookahead). Auditoría ligera de cada ciclo reclamado en `<trading-db-stem>.cycles.db`
junto al DB: gates existentes, estado por TF, setup/rechazo, reviews AI y motivo de ejecución; retención
30 días y límite 10 000 registros, escritura best effort con timeout 100 ms. INFO a stdout en cloud_runner.
Sin cambios de alineación, estrategia, riesgo, economía, flags ni Render. Fase 13 sigue NOT STARTED;
validación en CHANGELOG_AGENT.md. Cambios locales; sin staging/commit/push, merge o deploy.

## PR #37 — integración de main (2026-10-13)

Owner autoriza merge de origin/main en `v2/dashboard-luxury`, commit y push de la rama.
Dashboard luxury conservado bajo `ui/views`, junto al hardening y fixes pre-demo de main.
Dependencias directas exactas coherentes con el hash lock; email requiere FROM/TO.
Fase 13 sigue NOT STARTED; REAL OFF, NAS100 bloqueado, sin deploy ni merge del PR.

Validación del merge: `TMPDIR=/tmp /workspace/venv/bin/python -m pytest -q` →
1721 passed, 2 skipped, 1 xfailed, 1181 subtests passed (222.50 s).
`git diff --check` PASS; conflictos resueltos. Ruff no instalado en el entorno.

## Halt/shutdown + dashboard fixes locales (2026-10-13)

Owner autoriza implementación y commits en `v2/halt-shutdown-dashboard-fixes`, sin push/merge/deploy.
SIGTERM registra `CLEAN_SHUTDOWN` con las mismas barreras de escritura y bookkeeping atómico;
otras causas conservan `HALT_OBSERVED` y el token exacto. Un shutdown no borra halts de seguridad previos.
Review fix: SIGTERM es un cierre limpio (`CLEAN_SHUTDOWN`); las señales no-SIGTERM son halts
de seguridad (`HALT_OBSERVED`). En startup y antes de comprometer bookkeeping, la causa de
seguridad tiene prioridad independientemente del orden de señales: SIGTERM nunca la degrada,
y una señal no-SIGTERM eleva un SIGTERM pendiente sin cambiar la barrera temporal original.
R realizado requiere `initial_stop` persistido (sin él, NO_DATA) y usa la cantidad propia del trade
cuando está guardada. Correcciones locales sin commit/push/deploy ni cambios de freeze.
Validación de review fixes: `/workspace/venv/bin/python -m pytest -q` → 1739 passed,
2 skipped, 1 xfailed, 1201 subtests passed (215.78 s); `git diff --check` PASS.
Dashboard: razón de cierre, R neto desde riesgo original persistido, MTM de posiciones y evidencia AI
por identidad exacta; gráficos Setups desde caché ya existente, y márgenes del eje Overview corregidos.
Legacy conservado tras inspección; trade EURUSD exacto NO_DATA, comportamiento gap caracterizado sin
cambiar economía. Hallazgos en `/tmp/legacy_findings.md` y `/tmp/eurusd_findings.md`.
Sin cambio de certificación/activación; Fase 13 sigue NOT STARTED. Validación en CHANGELOG_AGENT.md.

## Fase 13 — demo PAPER iniciado (2026-10-14 08:29 ET)

GO explícito del owner Jeferson Tejeda (DEC-13.1). Opción B: el día 1/30 arranca en la DB actual
(`data/runtime/trial/trading_floor.db`), sin DB nueva ni reinicio. Incluye la posición XAUUSD SHORT
abierta (entrada 4139.45, SL 4216.21, TP 3907.85, abierta 2026-10-14 07:40 ET) y el +USD 9.32
realizado del trial (equity 10 009.32). La desviación de DEC-8.20/DEC-8.19 (DB nueva, flat, sealed
genesis) queda aceptada por el owner. El marcador `EXPERIMENT_STARTED` del trial (freeze `8b11da0`)
se conserva; el inicio del demo queda registrado aquí. `AI_FLOOR_V2_POSITION_CATCH_UP=0` se mantiene;
`AI_FLOOR_MACRO_PROVIDER=fxmacrodata` sin cambios. Sin cambios de env/runtime/deploy.
`REAL_EXECUTION_ENABLED=False`, NAS100 bloqueado, solo PAPER. Día 30 aprox. 2026-11-12.
