# Fase 13 — Long Paper Validation

**Estado:** STARTED 2026-10-14 08:29 ET (DEC-13.1, opción B).

2026-12-29, protección SL/TP del session combo (borrador, sin merge ni deploy): el Fix no reemplaza un SL ya correcto solo porque el TP a 2R difiere. El replace no cancela el `sltp` anterior sin un order id nuevo visible. El reintento del mismo paso exige `orders` presente y ningún `sltp` ligado. Si el nuevo aparece tarde, el manage siguiente cancela el anterior. `runtime/paper_contracts.py` sigue byte-idéntico a `main`. Sin cambio de `render.yaml`.

2026-12-22, límites REST y enlace de la cuenta 2 (borrador, sin merge ni deploy): las velas D1 cerradas se reutilizan hasta las 17:00 NY. Un GET espera un bloqueo local corto tras un 429; una orden no. La cuenta 2 renueva el enlace en cada sondeo con la hora del reloj al terminar el ciclo. El panel marca «Sin conexión» a los 180 s, o al momento si el enlace está en `0`. `runtime/paper_contracts.py` sigue byte-idéntico a `main`. Sin cambio de `render.yaml`.

2026-12-21, swing CADJPY de la cuenta 2 (borrador, sin merge ni deploy): las velas D1 de CADJPY se parsean sin `ValueError`. El session combo no incorpora CADJPY. `AI_FLOOR_LAUNCH_RESET_TOKEN_2` reinicia solo el estado de la cuenta 2, una vez, con equity vivo positivo. `runtime/paper_contracts.py` sigue byte-idéntico a `main`. Sin cambio de `render.yaml`.

2026-12-19, rango de deals de `LIVE_HISTORY` (borrador, sin merge ni deploy): el GET compartido recorta `to` a ahora y parte un lookback más largo que el tope de Exness. El sábado 19 dic el pedido crudo devolvía `REQUEST_INVALID_TIME_RANGE`. `runtime/paper_contracts.py` sigue byte-idéntico a `main`. Sin cambio de `render.yaml`.

2026-12-19, reauditoría HQ del borrador #142 (sin merge ni deploy): un rechazo no consume la semana del swing, el ticket guardado es el del libro, y un `Date` a más de 30 s no mueve la firma. `runtime/paper_contracts.py` sigue byte-idéntico a `main`. Sin cambio de `render.yaml`.

2026-12-19, auditoría HQ del borrador #142 (sin merge ni deploy): un replace de protección en `UNKNOWN` deja `protection_after` y el seguimiento puede cerrar. La firma Exness sigue el `Date` del servidor y manda las cabeceras `EXN-*` sin retitular. El swing CADJPY, apagado salvo `1`, sale por EMA(5) o 10 velas y no se aplana con comentario vacío. `runtime/paper_contracts.py` sigue byte-idéntico a `main`. Sin cambio de `render.yaml`.

2026-12-12, A-7 v2 (borrador, sin merge ni deploy): `runtime/paper_contracts.py` queda byte-idéntico a `main`. La pausa de símbolo sigue en el ciclo Exness. El preflight Exness no exige cuenta PAPER. Sin cambio de estrategia, frenos, env ni `render.yaml`.

2026-12-12, A-7 (borrador, sin merge ni deploy): inventario de dependencias PAPER en `docs/a7_paper_removal_inventory.md`. Con el broker Exness el ciclo no carga el motor PAPER. El nombre del servicio en `render.yaml` no se toca. Sin cambio de estrategia, frenos ni env.

2026-12-12, paquete de endurecimiento v2 (borrador, sin merge ni deploy): base diaria desde el balance real en el corte de las 17:00 ET; si los deals fallan, la caída máxima igual aplana. P/L del ciclo desde deals cerrados más flotante, con un refresco vivo aparte del backfill de una sola vez. Libro entre 17:00 y 03:00 ET. Flags `AI_FLOOR_EXNESS_DAILY_BASE`, `AI_FLOOR_CYCLE_PNL_FROM_DEALS` y `AI_FLOOR_OVERNIGHT_BOOK_POLL`, apagadas salvo el valor exacto `1`. Una lectura de 8 páginas que sigue abierta no cuenta como el set completo. Commission y swap se guardan cuando el deal los trae. El match por ticket queda en #134, no aquí. Sin cambio de estrategia ni de env de producción.

2026-12-08, salida del Fix (sin merge ni deploy): si el libro ya muestra el fill, la pata queda `filled` con salida a 30 min y no vuelve a `armed`. Un `_commit` falso deja el motivo. Cada ciclo cierra un `combo-fix-` o `combo-lon-` vencido aunque el flag no esté `filled`, y anota en el historial la posición que ya no está en el libro. El ticket 686858 lleva el texto del cierre manual pedido por el owner. Sin cambio de estrategia, frenos ni env.

2026-11-27, pata Londres atascada en `filled` (sin merge ni deploy): si el broker ya no tiene la posición, el backfill del ciclo la marca `exited`, guarda el id y el P/L cuando el deal se cruza, y `london_book_count` no repite la alerta ni cuenta un `open_time` vacío.

2026-11-21, salida de Londres por el libro (sobre #101, sin merge ni deploy): lado de la bandera, apertura 02:00-05:00 ET, y (menos de dos minutos o `sltp`). Cero o más de una: alerta HIGH y no cierra. Un día hecho no cierra.

2026-11-21, purga paper (sobre #100, sin merge ni deploy): el catch-up y la escritura paper siguen. La purga es un comando en seco por defecto; `--apply` no se ejecuta sin orden del CEO. No corre al desplegar.

2026-11-20, endurecimiento de operación (sobre #98, sin merge ni deploy): alertas suaves de xAI/fxmacro, disco lleno sin tumbar el proceso, etiqueta `EXNESS` en el resumen, un reintento ante 401 de clave, adopt de `combo_lon` por comando confirmado, y el watchdog ya no marca obsoleto un latido de edad 0.

2026-11-21, la `sltp` nueva se manda antes de cancelar la vieja. Un cierre de protección que falla no se da por hecho: se reintenta y avisa en HIGH. Sin merge ni deploy.

2026-11-20, seguimientos del session combo (apilados sobre #97, sin merge ni deploy): pausa real entre lecturas del fill, cierre 202 confirmado por relectura, `sltp` recordado entre reinicios, redondeo y lado del stop, y el chequeo de protección de #96 (un replace y luego un cierre).

2026-11-15, presentación del panel con el broker Exness: rótulos, saldo USC, frenos en solo lectura y día 1 en la primera orden real. La práctica OANDA queda como histórico. Sin cambio de ejecución ni de flags. Sin merge ni deploy.

2026-11-14, DEC-EXNESS-LAUNCH-1, solo preparado y apilado sobre el ritmo de entrada: el tope por trade puede salir de `AI_FLOOR_EXNESS_RISK_CAP` y, si no, sigue en 100 USC o 5 USD. El reinicio de lanzamiento está apagado. Con token, el arranque copia y corta por fecha; no borra. Sin merge ni deploy.

Demo iniciado con GO del owner sobre la DB actual (sin DB nueva ni sealed genesis); ver DEC-13.1 y el runbook.

2026-11-07, DEC-EMA-1, solo preparado: el cruce EMA 10/21 puede añadirse al demo con `AI_FLOOR_EMA_CROSS=1` y no está activado. El demo en curso y DEC-FX-SL-3 no cambian. Ver `docs/ema_cross.md`.

2026-11-07, DEC-XAI-1, solo preparado y apilado encima: xAI no cambia el proveedor en marcha. El owner puede pedir el paso desde el panel; el runner lo anota solo con la cuenta plana, y el arranque no lo hace. Ver `docs/provider_migration.md`.

2026-11-12, DEC-EXNESS-PACE-1, solo preparado y apilado sobre la preparación en vivo: el hueco de 100 ms espera, la reconexión no firma cada segundo, y el combo de 02:00 a 05:00 ET mira el reloj real como mucho cada 30 s. Sigue apagado. Sin merge ni deploy.

2026-11-12, DEC-EXNESS-STREAM-1, solo preparado y apilado sobre la cuenta USC: el proceso abre el socket de ticks, `candles()` devuelve velas M5, y un plan del motor no puede mandar una orden Exness. `cryptography` está en el lock de Render. Sigue apagado. Sin merge ni deploy.

2026-11-12, DEC-EXNESS-USC-1, solo preparado y apilado sobre el feed M5: la cuenta centavo USC usa sus campos vivos. Frenos 200/1000 USC y tope 100 USC sobre 10,000 USC. La ejecución real sigue apagada. Ver `docs/exness_api.md`.

2026-11-11, DEC-EXNESS-M5-1, solo preparado y apilado sobre el session combo: velas M5 desde ticks de Exness, apagadas. `AI_FLOOR_EXNESS_M5_FEED` no arma órdenes reales. Ver `docs/exness_m5.md`.

2026-11-11, DEC-SESSION-COMBO-1, solo preparado y apilado sobre el adaptador Exness: rango asiático USDJPY y fade del fix de Londres. `AI_FLOOR_SESSION_COMBO` apagado. No envía órdenes sin las dos claves reales. Ver `docs/session_combo.md`.

2026-11-11, DEC-EXNESS-1, solo preparado: adaptador de la API oficial de Exness, apagado. No sustituye al demo OANDA. Ver `docs/exness_api.md`.

2026-11-11, DEC-EMA-ONLY-1, solo preparado: `AI_FLOOR_EMA_ONLY` apagado. Con `1` en practice el router no envía el plan del motor y cancela una LIMIT de retroceso sin fill (`EMA_ONLY`). EMA y la gestión no cambian. Sin merge ni deploy.

2026-11-11, DEC-XAI-429-1, solo preparado: `XAI_RATE_LIMIT_V2` apagado. Con `1`, las llamadas a xAI van de una en una y un HTTP 429 espera (backoff y `Retry-After`) dentro de 90 s por llamada y 180 s por ciclo, contando el HTTP; si no cabe otro intento, el ciclo sigue en fallo cerrado. Sin cambio de estrategia, riesgo, órdenes, cadencia ni Render.

PR #39, gold options 1 y 4 autorizadas por el owner (2026-10-13): fix de continuidad macro en refrescos
de 6 h, sin backdating de fetched_at/known_at; auditoría SQLite por ciclo, acotada a 30 días / 10 000 filas,
con gates y estados 1h/15m/5m, y logging INFO a stdout. Alineación y lógica de estrategia intactas.
Fallos de auditoría nunca cambian el ciclo; DUPLICATE no sobrescribe el registro y R-HALT suprime escrituras.
Sin activación ni deploy; validación y limitaciones en CHANGELOG_AGENT.md.

Pre-demo PR #39, review fixes locales (2026-10-13): conservar el bloqueo PAPER de cancelación tras dos CAS
fallidos aunque el catch-up posterior tenga éxito; señal de alertas desde la orden original o su review de envío.
Regresiones de cancelación sin fill y cierre iniciado por otro run; validación en CHANGELOG_AGENT.md.
Sin activación, merge ni deploy; el GO del owner sigue pendiente.

**Tareas (Libro v1.9):** **30 días** (decisión del owner 2026-10-10; el Libro v1.9 decía 60 días con auditorías Day 30 y Day 60 — cambio registrado en `docs/decisions.md`). Auditoría final al Day 30. Incluye la validación en vivo diferida desde Fase 8 (DEC-8.23). Métricas: ciclos, setups, trades, wins/losses, win rate, R:R medio, PnL, drawdown, exposición, fallos API/datos/email, uptime, coste y uso de proveedor, multi-posición, duplicados, recuperación, V1 vs V2, suficiencia de evidencia (F13-T01…T21). No autoriza ejecución real.

**Gate:** requiere fase anterior CERTIFIED y autorización explícita del owner.

DEC-14.2 (owner, 2026-10-11 11:33 ET): el demo habilitará `V2_PLANNER_POLICY=V2_F3` para planificar a 3.00R y aceptar fills PAPER ≥ 2.50R (DEC-4.7). Default V1 hasta la activación operativa autorizada. Independiente de `V2_OPPOSITE_SETUP_POLICY`; no cambia el GO requerido ni activa Render. El oráculo REX existente solo verifica V1: con F3 identifica la política efectiva y reporta `UNSUPPORTED_RR_POLICY`, sin certificar esa ejecución.
## DEC-14.1 — política de setups opuestos

El demo PAPER habilitará `V2_OPPOSITE_SETUP_POLICY=STRUCTURE_CHANGE` (decisión del owner
Jeferson Tejeda, 2026-10-11 10:00 ET). **No está habilitado todavía**: default `BLOCK`, sin
cambio de env, Render, scheduler ni deploy. GO operativo y evidencia/certificación siguen pendientes.
Pre-flight: tests de DEC-14.1, replay con corpus original disponible, warning fail-closed para valores
inválidos y verificación del cierre/reverse/abandono en journal y alertas. Diseño/restart en fase-06.

## 2026-10-17 · Demo de broker OANDA (fuera de las fases certificadas)
Ver `docs/oanda_adapter.md` y `docs/security_audit.md`. Sin cambios en el estado de las fases 0–13.

## 2026-10-30 · DEC-EURUSD-PULLBACK-1 (borrador, sin certificación)

Entrada límite EURUSD solo en el router del demo OANDA practice (`execution/eurusd_pullback.py`,
`execution/broker_demo_router.py`). No cambia el planner, el Risk Engine ni el filtro de noticias.
Flag `AI_FLOOR_EURUSD_LIMIT_PULLBACK`: ON si no está definido; `0` vuelve a la orden de mercado.
Las posiciones ya abiertas no se re-gestionan. Fase 13 sigue STARTED. Sin merge, sin deploy, sin Render.
Detalle en `docs/decisions.md` y `CHANGELOG_AGENT.md`.
