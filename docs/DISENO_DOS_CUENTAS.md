# Diseño — dos cuentas Exness, un panel

_Fase 1, diseño, 2026-12-08. La implementación quedó en la misma rama, detrás de la bandera, sin deploy antes del 16 dic 2026._

## Ajustes de HQ sobre este diseño

1. La cuenta 2 muestra las mismas tarjetas que la cuenta 1 (balance, equity, P/L de hoy, día del ciclo, operaciones) y, además, el indicador MODO Manual.
2. «Cerrar ahora» se desactiva mientras el cierre va en vuelo. Después muestra el precio y el P/L, o el error del bróker.
3. El historial de la cuenta 2 tiene la columna Motivo con `sl`, `tp`, `time` o `manual`. La comparación cuenta los cierres manuales y su P/L frente al P/L que habría dado el cierre del programa (se escala el P/L real con los dos precios; si falta el precio del programa, queda sin precio).
4. Un reinicio de Render (SIGTERM de deploy) no aplana la Cuenta 2: el SL/TP se queda en el bróker. Un arranque sin el archivo `cuenta2_stop.request` no aplana. Si ese archivo aparece con el proceso ya en marcha y el aplanado sigue permitido, aplana una vez y se detiene, y el archivo se queda: no se borra solo. Con el aplanado permitido el supervisor no lanza mientras el archivo exista. Con `AI_FLOOR_ACCOUNT_2_FLATTEN_ON_STOP=0` sí lo lanza, solo en salidas, y lo relanza si se cae. Para volver a operar la Cuenta 2 hay que borrar `cuenta2_stop.request` y reiniciar el servicio en Render. El panel no tiene un botón de parada; «Cerrar ahora» sigue siendo por posición. Si `AI_FLOOR_ACCOUNT_2_FLATTEN_ON_STOP=0`, el archivo no aplana: el bucle sigue solo con salidas (cierre manual, 11:00 ET, 30 min) y no abre entradas. `AI_FLOOR_EXNESS_RISK_CAP_2` se deja vacío para heredar `AI_FLOOR_EXNESS_RISK_CAP` de la Cuenta 1. No se fija un número distinto.

Este documento describe cómo pasar de una cuenta Exness Standard Cent (USC) a dos, con un solo panel y un selector, sin cambiar el comportamiento de la cuenta que ya opera. La salida a producción queda para después del 16 de diciembre de 2026, y solo con un GO explícito del owner.

El repositorio es público. Aquí no hay secretos, identificadores de cuenta, hosts ni claves. Los valores viven en el entorno del servicio, nunca en git. Las cifras del panel de ejemplo (incluida una base de 31,000.00 USC) son ficticias: sirven para enseñar la comparación, no son una lectura del bróker.

## 1. Qué se pide

Una plataforma, dos cuentas, un panel.

- **Cuenta 1.** La cuenta de hoy, tal cual. El panel no muestra botones de acción. El servidor rechaza cualquier cierre manual que la apunte, aunque alguien fabrique la petición.
- **Cuenta 2.** Otra cuenta Exness Standard Cent, misma estrategia, mismos pares, mismo 1 % y los mismos frenos. Cada posición abierta lleva un botón «Cerrar ahora», con confirmación. El cierre se guarda con precio, hora y motivo exacto `manual`.
- **Aislamiento.** Credenciales (solo por nombre de variable), flags `combo_*`, freno, saldo, historial, contabilidad y alertas van por cuenta. Un fallo de la cuenta 2 no bloquea ni altera la cuenta 1: otro proceso, otro límite de peticiones, otra base, y las excepciones se quedan en su lado.
- **Entradas a la vez.** La misma señal, con la misma hora, en las dos cuentas. Cada una la ejecuta por su cuenta: si una orden falla, la otra no se deshace.
- **Panel.** Selector, vistas por cuenta y una comparación que parte de la base de cada cuenta: P/L en USC y en %, más las dos curvas de equity superpuestas. El owner prevé fondear las dos con el mismo capital, del orden de 31,000 USC.
- **Estándares de la fase de implementación.** Pruebas, lint y CI en verde. Esta fase no los ejecuta sobre código nuevo porque no lo hay.

## 2. Fuera de alcance

- El motor PAPER y `macro_ai`. Se retiran el 16 de diciembre de 2026. La cuenta 2 no los importa ni los llama. Este diseño no adelanta esa retirada.
- La rama que hoy corrige la salida del Fix y añade la conciliación con el bróker. No se tocan esos ficheros en esta fase. El cierre manual no reescribe `_close_leg`, `_close_london_by_book` ni el cruce de deals.
- NAS100 sigue apagado.
- `REAL_EXECUTION_ENABLED` en `runtime/demo_runner.py` sigue `False`. La vía real que ya existe es la doble clave de Exness documentada en `docs/exness_api.md`. Este diseño no la debilita ni la enciende.
- No hay merge, deploy ni cambio de variables en Render en esta fase.

## 3. Arquitectura actual

Hoy hay una sola cuenta. El panel lee lo que el ciclo ya guardó. Las órdenes salen de un solo `ExnessSession`.

### 3.1 Procesos

`runtime/cloud.py`, función `serve`, arranca los hijos y los vigila.

- Si `AI_FLOOR_CLOUD_RUNNER` es exactamente `1`, un hijo es `python -m runtime.cloud_runner`.
- El otro hijo es siempre Streamlit (`ui/asgi_app.py`, o `ui/app.py` si `AI_FLOOR_SECURITY_HEADERS` es `0`).
- Si **cualquier** hijo termina, `serve` lanza `cloud child process stopped` y en el `finally` mata al resto. Un proceso extra que muera, con el código de hoy, tumbaría también el panel y el runner de la cuenta 1. El diseño de la cuenta 2 no puede engancharse a esa lista.

`runtime/cloud_runner.py` es el bucle de la cuenta 1: un tick cada 30 s y, entre medias, cada 5 s, `process_operator_requests`. Ese sondeo llama a `pace_exness` (`runtime/service.py`). `pace_exness` llama a `ExnessSession.manage` como mucho cada 30 s dentro de la ventana de entrada. El scheduler de 15 minutos (`runtime/scheduler.py`) también acaba en `manage` fuera de esa ventana, por `manage_trade_duration`.

El runner toma un candado exclusivo sobre el fichero de la base de trading (`*.runner.lock` junto a `AI_FLOOR_DB_PATH`). Ese candado es la prueba de que no hay dos autoridades del ciclo PAPER. La cuenta 2 no debe tomarlo.

`RuntimeService` (`runtime/service.py`) construye **una** sesión:

```text
AI_FLOOR_BROKER == "exness"  →  session_from_env(os.environ)
```

Si esa construcción falla, el ciclo PAPER sigue y la sesión queda en `None`. Con el bróker Exness no se construye a la vez el router de OANDA.

### 3.2 Estrategia

`execution/session_combo.py`, detrás de `AI_FLOOR_SESSION_COMBO=1` y `AI_FLOOR_BROKER=exness`. La bandera sola no manda órdenes: hacen falta las dos claves de ejecución real.

| Pata | Par | Ventana | Salida |
|---|---|---|---|
| Londres | `USDJPY` (`LONDON_SYMBOL`) | 02:00–05:00 America/New_York, ruptura del rango asiático | 11:00 ET, motivo `london_1100` |
| Fix | `GBPUSD` y, si no hay señal, `EURUSD` (`FIX_SYMBOLS`) | primeros 5 minutos de las 16:00 Europe/London | 30 minutos después, motivo `fix_30m` |

El riesgo es el menor entre el 1 % del equity, el 1 % del balance y el tope de la divisa (`execution/exness_sizing.py`: `RISK_FRACTION_CAP`, 100 USC si no hay `AI_FLOOR_EXNESS_RISK_CAP`). Una sola posición entre todos los pares. Como mucho una pata de Londres y una del fix por día.

El estado del día va en flags `combo_lon_YYYY-MM-DD` y `combo_fix_YYYY-MM-DD`, en el mismo almacén que el freno. Los campos ya incluyen `exit_price`, `pnl` y `exit_reason`.

`execution/exness_session.py` abre el socket de ticks, pide las velas y publica el estado del panel. `on_cycle` rechaza los planes del motor (`session_combo_only`): solo el combo abre órdenes Exness.

### 3.3 Bróker, límite de peticiones y freno

| Pieza | Fichero | Qué hace hoy |
|---|---|---|
| Firma y REST | `execution/exness_client.py` | Un cliente, un candado, una ventana por operación. Velas y snapshot: 2 por segundo. Hueco mínimo 100 ms (`AI_FLOOR_EXNESS_MIN_INTERVAL_MS`). Un HTTP 429 no se reintenta y bloquea el envío hasta `Retry-After`. |
| Órdenes | `execution/exness_broker.py` | Abrir, y cerrar con `close_market` → `DELETE` de la posición. El motivo que se le pasa se descarta (`del reason`): el motivo vive en el flag, no en el cuerpo. |
| Freno | `execution/exness_brakes.py` | Pérdida diaria y drawdown en la divisa de la cuenta. USC: 200 y 1000 si no hay override. Se queda puesto hasta `RESUME_EXNESS`. Flags `exness_brake_*` y últimas lecturas `exness_last_balance`, `exness_last_equity`, `exness_last_currency`. |
| Almacén | `SqliteFlags` en el mismo módulo | Un fichero, tabla `flags(key TEXT PRIMARY KEY, value TEXT NOT NULL)`. Ruta: `AI_FLOOR_EXNESS_STATE_DB_PATH` o, si falta, `data/runtime/exness_state.db`. Modo 0600. |
| Velas del gráfico | `execution/chart_cache.py` | Publica el JSON en el flag `chart_feed` de ese mismo fichero. Comparte el cliente y, por tanto, la ventana de 2/s. |
| Historial | `execution/combo_history.py` | Lectura de deals. Rellena precio y P/L sin pisar un campo ya escrito. El mapa de tickets antiguos es de la cuenta 1: la cuenta 2 no lo hereda. |

### 3.4 Panel

El panel vivo es Liquid Glass, no el botón viejo de OANDA.

- Entrada: `ui/liquid/page.py`. Pestañas Inicio, Posiciones, Historial, Riesgo, Sistema. Cada 20 s se sustituyen los números, no el gráfico.
- HTML: `ui/liquid/render.py` (`_book_body`, `_positions_page`). No hay botones de cierre.
- Datos: `ui/liquid/model.py` `build_dashboard`, leyendo los flags de Exness.
- Gráfico: `GET /chart/<SYMBOL>.json` en `ui/liquid/chart_feed.py`. Solo GET. La cookie `aif_remember` (`ui/auth.py`, `ui/client_script.py`: `SameSite=Lax`) es la misma sesión que abre la contraseña del panel. El cuerpo no lleva clave, cuenta ni host. POST responde 405.
- El cierre manual que ya existe (`ui/views/floor_actions.py`, motivo `MANUAL_CLOSE`) es el de la práctica OANDA. Con Exness, `render_manual_close` lo esconde bajo el bloque histórico. No se reutiliza para ninguna de las dos cuentas.

### 3.5 Alertas

`runtime/broker_alerts.py`. Un `BrokerAlertSink` por proceso: como mucho un mensaje igual por minuto y 20 por hora, cola de 20. El prefijo de los eventos `EXNESS_*` es `[Exness]`. `RuntimeService` lo engancha con `attach_broker_alerts` solo a esa sesión. Si las dos cuentas compartieran el sumidero, los avisos de la cuenta 2 gastarían el cupo de la cuenta 1.

### 3.6 Lo que el panel y el ciclo comparten

Un solo entorno de proceso. Las variables sin sufijo (`EXN_API_KEY`, `EXN_PRIVATE_KEY`, `EXN_ACCOUNT_ID`, `EXN_DISCOVERY_BASE_URL`, los frenos, la ruta de la base) son la cuenta 1. Están nombradas en `.env.example` y en `docs/exness_api.md`. El disco durable del servicio ya está declarado en `render.yaml` (`AI_FLOOR_DURABLE_MOUNT`). Sigue habiendo una sola instancia (`numInstances: 1`, `AI_FLOOR_INSTANCE_COUNT=1`). Dos instancias mandarían las entradas dos veces.

## 4. Estructura interna propuesta

La cuenta 1 sigue construyéndose con `session_from_env(os.environ)` dentro de `RuntimeService`. No se mueve a otro módulo ni a otro proceso.

La cuenta 2 es un programa aparte que reutiliza las mismas clases, con otro entorno y otro fichero.

```text
runtime/cloud.py
  hijos críticos (lista de hoy, sin cambios de política)
    cloud_runner     → cuenta 1, DemoRunner, ExnessSession(os.environ)
    streamlit        → panel
  hijo reiniciable, solo si AI_FLOOR_ACCOUNT_2_ENABLED es exactamente "1"
    runtime.cuenta2_runner
      entorno ya mapeado y sin las variables EXN_* de la cuenta 1
      ExnessSession(entorno_mapeado)
      bucle propio: buzón de cierre, luego manage
```

Módulos nuevos en la fase de implementación (no se crean ahora):

| Módulo | Papel |
|---|---|
| `execution/account_env.py` | Traduce los nombres `_2` a los nombres que ya leen el cliente, el combo, el freno y el gráfico. Rechaza dos rutas de base iguales. |
| `runtime/cuenta2_runner.py` | Proceso de la cuenta 2. No importa `DemoRunner`, `floor.orchestrator`, el bróker de papel ni `macro_ai`. |
| `execution/manual_close.py` | Encola, ejecuta y registra el cierre. Llama a `ExnessBroker.close_market`. No edita las salidas por tiempo. |
| `ui/liquid/close_feed.py` | POST del cierre, al lado del middleware del gráfico. |

El único punto de contacto previsto con `execution/session_combo.py` es de lectura: el runner de la cuenta 2 marca la pata `exited` con `exit_reason=manual` **antes** de `manage`, usando el almacén de flags que el combo ya entiende. `manage` ya salta una pata con `exited` y no vuelve a cerrarla. Así el arreglo de la salida del Fix y este cierre no se pisan.

`execution/exness_brakes.py` y `runtime/broker_alerts.py` ganan un parámetro con el valor de hoy por defecto (frase de reanudación, prefijo). Sin ese argumento, la cuenta 1 no cambia.

## 5. Nombres de entorno

La cuenta 1 sigue leyendo los nombres de siempre. No se renombran.

La cuenta 2 usa el sufijo `_2`. El proceso hijo construye un diccionario donde esos valores ocupan los nombres sin sufijo, porque `ExnessClient`, `ExnessBrakes` y `SessionCombo` no aprenden un segundo lector. En el entorno del hijo **no están** `EXN_API_KEY`, `EXN_PRIVATE_KEY`, `EXN_ACCOUNT_ID` ni `EXN_DISCOVERY_BASE_URL` de la cuenta 1: se quitan antes de arrancar y se sustituyen por los de la cuenta 2. Un fallo que lea `os.environ` dentro del hijo no puede firmar por la cuenta 1.

Tampoco se copia al hijo `AI_FLOOR_LAUNCH_RESET_TOKEN` ni `AI_FLOOR_EXNESS_RESUME` de la cuenta 1.

| Nombre nuevo | Obligatoria para operar | Si falta |
|---|---|---|
| `AI_FLOOR_ACCOUNT_2_ENABLED` | Sí. Exacto `1` enciende el proceso. Exacto `exits` lo deja solo en salidas y cierres manuales. Cualquier otro valor, o ausente, no arranca el proceso. | La cuenta 1 igual que hoy. |
| `EXN_API_KEY_2` | Sí | El proceso queda en pie, registra `CUENTA2_NO_ARRANCA` una vez y no llama al bróker. |
| `EXN_PRIVATE_KEY_2` | Sí | Igual. |
| `EXN_ACCOUNT_ID_2` | Sí. Solo dígitos, como ya exige el cliente. | Igual. |
| `EXN_DISCOVERY_BASE_URL_2` | Sí. La pone el owner en el servicio. | Igual. |
| `AI_FLOOR_SESSION_COMBO_2` | Sí, exacto `1` | No hay combo y no hay órdenes. |
| `AI_FLOOR_EXNESS_REAL_EXECUTION_2` | Sí, exacto `1` | El adaptador solo lee, como hoy. |
| `AI_FLOOR_EXNESS_REAL_CONFIRM_2` | Sí. El mismo texto de confirmación que ya documenta `docs/exness_api.md` para la cuenta 1. | Igual: sin órdenes. |
| `AI_FLOOR_EXNESS_STATE_DB_PATH_2` | Sí. Fichero nuevo, en el disco durable, distinto del de la cuenta 1. | No arranca. No cae al fichero de la cuenta 1. |

Opcionales, salvo el tope de riesgo. Si no están, los frenos y el resto usan las constantes de código, no el valor de la Cuenta 1. `AI_FLOOR_EXNESS_RISK_CAP_2` vacío no usa un número propio: el hijo copia `AI_FLOOR_EXNESS_RISK_CAP` de la Cuenta 1. Si ese también está vacío, las dos usan el tope de la divisa que ya está en el código. No se escribe aquí un valor de producción.

- `AI_FLOOR_EXNESS_DAILY_LOSS_USD_2`
- `AI_FLOOR_EXNESS_MAX_DRAWDOWN_USD_2`
- `AI_FLOOR_EXNESS_RISK_CAP_2` (vacío = el mismo `AI_FLOOR_EXNESS_RISK_CAP` de la Cuenta 1; no se elige otro número)
- `AI_FLOOR_EXNESS_START_BALANCE_2` (vacío = el primer equity que lea la cuenta 2)
- `AI_FLOOR_EXNESS_COMMISSION_PER_LOT_SIDE_2`
- `AI_FLOOR_EXNESS_MIN_INTERVAL_MS_2`
- `AI_FLOOR_EXNESS_QUOTE_STALE_SECONDS_2`
- `AI_FLOOR_EXNESS_M5_FEED_2`
- `AI_FLOOR_EXNESS_RESUME_2` (solo en el momento de levantar el freno; no se deja puesta)
- `AI_FLOOR_CHART_CACHE_2` (vacío = encendida, igual que la cuenta 1; exacto `0` apaga los GET de velas de la cuenta 2)

Pares, ventanas y 1 % no tienen variable. Salen de `LONDON_SYMBOL`, `FIX_SYMBOLS` y `RISK_FRACTION_CAP`. Darles una variable sería cambiar la estrategia.

La contraseña del panel sigue siendo `AI_FLOOR_DASHBOARD_PASSWORD`. No hay una segunda.

## 6. Base de datos

### 6.1 La cuenta 1 no se migra

No hay `ALTER`, no hay columna `account_id`, no hay copia de filas y no hay `VACUUM` sobre el fichero de la cuenta 1. Sus flags `combo_*`, el freno, el gráfico y los deals siguen donde están.

El motivo: esa tabla es la que el ciclo vivo escribe. Una migración a medias la dejaría a medias. Un fichero nuevo no la abre.

`execution/launch_reset.py` no ve el fichero de la cuenta 2. El token de la cuenta 1 no lo reinicia. La purga de `runtime/exness_purge.py` tampoco.

### 6.2 Fichero nuevo

Lo crea el proceso de la cuenta 2 la primera vez, con `CREATE TABLE IF NOT EXISTS`, modo 0600, WAL, `busy_timeout` de 2 segundos. Si la ruta resuelta es la misma que `AI_FLOOR_EXNESS_STATE_DB_PATH`, el proceso no arranca.

```sql
CREATE TABLE IF NOT EXISTS flags (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS close_mailbox (
  request_id TEXT PRIMARY KEY,
  ticket TEXT NOT NULL,
  enqueued_at TEXT NOT NULL,
  actor TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS manual_closes (
  request_id TEXT PRIMARY KEY,
  ticket TEXT NOT NULL,
  symbol TEXT,
  side TEXT,
  requested_at TEXT NOT NULL,
  closed_at TEXT,
  price TEXT,
  reason TEXT NOT NULL CHECK (reason = 'manual'),
  status TEXT NOT NULL,
  actor TEXT NOT NULL
);
```

`flags` usa el mismo vocabulario que la cuenta 1 (`combo_lon_*`, `combo_fix_*`, `exness_brake_*`, `chart_feed`, `exness_closed_deals`, `exness_last_*`). Así `SessionCombo` y `ExnessBrakes` corren sin un segundo esquema.

El buzón y el registro van en tablas propias para que un `set_flag` del combo no borre un cierre pedido.

Un flag `schema_version` con valor `1` marca el fichero. Si el número es mayor, la cuenta 2 no arranca (fallo cerrado) y la cuenta 1 sigue.

El historial de la cuenta 2 nace vacío. No se importan los deals ni el mapa de tickets de `execution/combo_history.py`. El día de inicio es el primer día en que el proceso llega a leer la cuenta, guardado en su propio flag, no una fecha fija de la cuenta 1.

### 6.3 Quién escribe qué

| Quién | Cuenta 1 | Cuenta 2 |
|---|---|---|
| `cloud_runner` | Igual que hoy | No abre el fichero |
| `cuenta2_runner` | No recibe la ruta | Flags, consumo del buzón, `manual_closes` |
| Panel | Igual que hoy (`chart_view` incluido) | Solo `chart_view` de su fichero, y el POST inserta en `close_mailbox` |
| Endpoint de cierre | No lo abre. Responde 403 antes | Inserta una fila y cierra la transacción |

El panel abre la cuenta 2 en transacciones cortas. Si el candado no sale en 2 s, el POST responde 503 y no reintenta en bucle.

## 7. Aislamiento del bucle

### 7.1 Proceso

`cuenta2_runner` es un hijo de `serve`, en una lista distinta de la de los hijos críticos.

- Con la bandera apagada esa lista está vacía. La condición que hoy mata a todos si un hijo crítico muere no se toca.
- Si el hijo de la cuenta 2 sale con una excepción no capturada, el padre lo vuelve a lanzar con esperas de 1, 2, 4, 8 y 30 segundos. No manda `terminate` al runner ni a Streamlit.
- Tras 5 arranques en 10 minutos, deja de relanzar y pide una alerta HIGH una sola vez. La cuenta 1 sigue.
- El hijo no importa el preflight del experimento (OpenAI, Twelve Data, macro). Un fallo de ese preflight no decide si la cuenta 2 opera, y un fallo de la cuenta 2 no decide si el servicio pasa el preflight.
- Candado propio, junto a su fichero de estado. No usa `*.runner.lock` de la base de trading.
- El volcado de atasco de `cloud_runner` (`faulthandler`, 240 s) es del proceso de la cuenta 1. El hijo tiene el suyo. Una `manage` lenta de la cuenta 2 no dispara el watchdog de la cuenta 1.
- Queda un riesgo de proceso único: el padre es el mismo. Si el servicio entero se queda sin memoria, Render reinicia los dos. No comparten candados ni colas, así que un bloqueo de la cuenta 2 no es, por sí solo, un bloqueo de la cuenta 1.

### 7.2 Bucle

Cadencia parecida a la de hoy, con reloj propio: sondeo cada 5 s, `manage` como mucho cada 30 s en la ventana de entrada, y el reloj real para la vela M5, igual que `pace_exness`.

Orden de cada vuelta, dentro de un `try` que no sale del bucle:

1. Drenar como mucho un cierre manual.
2. `session.manage`.
3. Refresco del gráfico, con el cliente de esta cuenta, saltándoselo si la ventana de 2/s ya está llena (la regla que ya tiene `chart_cache.py`).

Una excepción se registra como `MANAGE_FAILED` con `cuenta=cuenta2` y el tipo, usando `safe_detail`. La vuelta siguiente lo reintenta. No hay llamada a `RuntimeService.run_cycle`.

### 7.3 Límite de peticiones

Cada `ExnessClient` ya guarda `_recent`, `_lock` y `_blocked_until_ms` en la instancia (`execution/exness_client.py`). Otro proceso es otra ventana: un HTTP 429 de la cuenta 2 no pone en espera a la cuenta 1, y los GET de velas del gráfico de la cuenta 2 no consumen los 2/s de la cuenta 1.

El cierre manual espera hueco en el cliente de la cuenta 2. No usa el otro.

### 7.4 Modo `exits`

`AI_FLOOR_ACCOUNT_2_ENABLED=exits` arranca el mismo proceso, pero `manage` no abre patas nuevas. Siguen el SL/TP que ya esté en el bróker, las salidas de las 11:00 y de 30 minutos, la protección y el cierre manual.

`0` o ausente no arranca el proceso. El SL/TP que el bróker ya tenga se queda; la salida por reloj dejaría de ejecutarse. Por eso apagar del todo, con una posición abierta, es una decisión del owner (sección 16), no el camino por defecto para «parar entradas».

### 7.5 La misma señal, a la vez, en las dos cuentas

Las dos cuentas operan en paralelo. Cuando hay entrada, es la misma: mismo par, mismo lado, misma hora de señal. La ejecución es independiente. Una no espera a que la otra confirme el fill.

Hoy `SessionCombo.manage` calcula el rango, el cruce y el fix con las velas y el bid/ask de su propia sesión. Si cada proceso lo hiciera solo, un GET vacío, un tick más viejo o un despertar a destiempo darían dos decisiones distintas. Eso no vale.

La señal se calcula **una vez** y se publica **antes** de que nadie mande la orden.

1. Al empezar el `manage` de la cuenta 1, la función que ya decide el cruce (rango asiático, vela M5 abierta, fix de las 16:00) produce un objeto o nada. La cuenta 1 es quien calcula porque ya tiene el feed M5. La cuenta 2 no vuelve a calcular el rango ni el movimiento del fix.
2. Si hay señal, se escribe en un fichero aparte del de los flags, en el disco durable, con reemplazo atómico (fichero temporal y rename). Nombre previsto: el que fije `AI_FLOOR_COMBO_SIGNAL_PATH`, por defecto junto al estado de la cuenta 1, fichero nuevo, no su tabla `flags`. La cuenta 2 solo lo lee. No lleva identificador de cuenta, clave ni host.
3. El objeto lleva `signal_id` (una Londres y un fix por día), `kind` (`london` o `fix`), `symbol`, `side`, `trigger_at` (apertura de la vela M5 en UTC, la hora compartida), los dos precios del rango o el movimiento del fix, y `schema`. Ese objeto no se reescribe: otro cruce el mismo día no cambia el `signal_id` ya publicado.
4. Las dos cuentas guardan ese `signal_id` y ese `trigger_at` en su propio flag. La hora de la decisión es la de la señal, igual en las dos. La hora del fill es la de cada ejecución y puede separarse unos segundos.
5. Cada proceso, en su propio cliente y sin esperar el HTTP de la otra, manda su orden en cuanto ve la señal y sigue dentro de la ventana (Londres hasta las 05:00 ET, fix los primeros 5 minutos). El desfase típico es el del sondeo, unos segundos, dentro de la misma vela. No comparten candado en el `submit`.
6. El tamaño sale del equity, el balance, el contrato y el bid/ask **de esa cuenta**. Con la misma base y el mismo tope, los lotes coinciden. Si más adelante el equity se separa, los lotes se separan: eso es tamaño, no otra señal. El SL de Londres es el otro lado del rango compartido. El TP a 2R y el SL de 30 pips del fix se miden desde el fill de cada cuenta, así que esos precios pueden diferir en el tick del fill.

Si una orden falla, la otra sigue:

| Qué pasa | Cuenta que falla | La otra |
|---|---|---|
| `REJECTED` o lote por debajo del mínimo | El flag del día queda terminal (`rejected` o `skipped`) con ese `signal_id`. Ese día no hay segundo intento, para no entrar luego con otra vela. | Su orden no se cancela ni se reabre. |
| HTTP 202 / desconocido | Sigue el sondeo que ya existe, solo en esa cuenta, hasta ver la posición o agotar el reintento. | No espera. |
| Cotización vieja o ventana ya cerrada cuando le toca leer la señal | No envía. El flag anota `missed_window` con el `signal_id`. | Puede haber llenado ya. La diferencia se ve en la comparación. No se manda un trade para igualarlas. |
| El proceso de la cuenta 1 no llega a publicar | No hay señal. La cuenta 2 no inventa una entrada. Sus salidas y su cierre manual siguen. | — |

La cuenta 2 no abre una pata cuyo `signal_id` no esté en el fichero. Así no se adelanta ni se desfasa.

## 8. Freno por cuenta

`ExnessBrakes.from_env` ya recibe un almacén y un entorno. La cuenta 2 le pasa su `SqliteFlags` y el entorno mapeado.

- Un `exness_brake_halt=1` en el fichero de la cuenta 2 no se escribe en el de la cuenta 1, ni al revés.
- Los importes por defecto USC siguen 200 y 1000. Los overrides salen solo de las variables `_2`.
- La frase de reanudación de la cuenta 2 es distinta (`RESUME_EXNESS_2`), leída solo de `AI_FLOOR_EXNESS_RESUME_2`. La cuenta 1 sigue en `RESUME_EXNESS`.
- El equity de arranque de la cuenta 2 es el suyo. No se copia `exness_brake_start` de la cuenta 1.
- El panel de Riesgo lee el freno del fichero de la cuenta seleccionada. En la comparación se ven los dos, en solo lectura.

## 9. Alertas por cuenta

La cuenta 1 conserva `attach_broker_alerts(session, os.environ)` y el prefijo `[Exness]`.

La cuenta 2 construye **otro** `BrokerAlertSink`: otra cola, otro deque de 20 por hora, otra deduplicación de 60 s. El prefijo es `[Cuenta 2]`. Un descarte en un sumidero no incrementa el contador del otro.

El cierre manual avisa con el tipo que ya existe, `MANUAL_CLOSE`, y el detalle lleva `reason=manual`, el par y el ticket enmascarado a los últimos 4 caracteres (`mask_id`). El motivo guardado en la operación es `manual`, no `MANUAL_CLOSE`. No se añade un canal ni un webhook.

Los textos pasan por el mismo filtro: sin URLs, sin rachas largas de dígitos, sin el identificador de cuenta. `execution/log_redaction.py` se instala también en el hijo.

## 10. API

El gráfico sigue siendo de solo lectura. El cierre es otra ruta, en otro middleware, registrado en `ui/asgi_app.py` después de `ChartFeedMiddleware`.

### 10.1 Cierre

```text
POST /cuentas/cuenta2/cierres
Content-Type: application/json
X-Floor-Action: cerrar
Cookie: aif_remember=...

{"confirm":"CERRAR","request_id":"<hex de 32 a 64>","ticket":"<id de posición>"}
```

El ticket va en el cuerpo, no en la ruta, para que un log de accesos no lo guarde en el path. El manejador no escribe el cuerpo en el log. Si anota algo, anota `cuenta2`, los últimos 4 del ticket y el estado.

Autenticación, en este orden:

1. La misma función `authorized` de `ui/liquid/chart_feed.py`: cookie `aif_remember` firmada con `AI_FLOOR_DASHBOARD_PASSWORD`. Si no vale, **401**. `SameSite=Lax` ya impide que un sitio ajeno mande la cookie en un POST.
2. Cabecera exacta `X-Floor-Action: cerrar`. Sin ella, **403**. Un formulario cruzado no la pone.
3. `confirm` exacto `CERRAR`. Si no, **403**.

Guardia de la cuenta 1, antes de abrir ninguna base y antes de construir un cliente:

- La ruta tiene que ser exactamente `/cuentas/cuenta2/cierres`.
- `cuenta1`, vacío, un número, un identificador de cuenta o cualquier otro segmento → **403** `{"error":"cierre_manual_no_permitido"}`.
- Un campo `cuenta` en el JSON distinto de `cuenta2`, o ausente cuando se manda, → **403**. El servidor no acepta el identificador numérico como selector.
- Esta respuesta no llama a `close_market`, no abre el fichero de la cuenta 1 y no inserta en ningún buzón.

Con la bandera distinta de `1` y de `exits`, la ruta responde **404**. No queda un cierre a medias.

Después de la guardia:

| Caso | Código |
|---|---|
| Ticket que no está en la última foto de posiciones abiertas de la cuenta 2 | 404 |
| `request_id` repetido | 409, sin segundo cierre |
| Más de 5 encolados por minuto en este proceso | 429 (tope del panel, aparte del límite del bróker) |
| Base de la cuenta 2 ocupada más de 2 s | 503 |
| Fila insertada | 202 `{"status":"queued","request_id":"..."}` |

GET, PUT, PATCH y DELETE sobre esa ruta responden 405. El manejador no importa `ExnessClient` ni `close_market`. Quien cierra es el bucle de la cuenta 2.

`GET /chart/<SYMBOL>.json` acepta `?cuenta=cuenta2` solo con la bandera encendida, y lee el `chart_feed` de ese fichero. Sin el parámetro, la respuesta es la de hoy. Sigue sin aceptar POST.

### 10.2 Qué hace el bucle con la fila

En el hilo del proceso de la cuenta 2, una fila por vuelta:

1. Lee el libro de **esa** cuenta. Si el ticket ya no está, guarda `manual_closes` con estado `ya_cerrada`, precio nulo y hora de la lectura, y borra el buzón. No manda otro DELETE.
2. Si está, llama a `close_market(ticket, reason="manual", client_id="manual-<request_id>")`. La clave de idempotencia sale de ese `client_id`, así un reintento no reenvía el mismo DELETE (`ExnessClient` no repite una clave).
3. Vuelve a leer el libro.
4. Si el ticket desapareció: en la misma transacción escribe `manual_closes` (`reason` exacto `manual`, `status=closed`, `closed_at` en UTC, `actor=dashboard`), marca la pata del combo si el ticket coincide (`exited`, `exit_reason=manual`) y borra el buzón.
5. El precio no se inventa. `close_market` hoy no devuelve precio de ejecución. Se rellena con la lectura de deals que ya hace `remember_exit` (solo lectura, cliente de la cuenta 2), en esa vuelta o en una posterior, sin pisar un precio ya guardado. Hasta entonces `price` queda nulo y el panel dice «sin precio».
6. Si el DELETE vuelve `REJECTED`, estado `rejected`, sin marcar la pata como hecha, y alerta `MANUAL_CLOSE_FAILED`.
7. Si vuelve desconocido (incluido un HTTP 202) y el ticket sigue, se deja la fila y se reintenta con la misma clave. A los 2 minutos, una sola clave nueva `manual-<request_id>-r2`, en la línea de la alerta que ya existe para una salida desconocida. No hay un tercer intento automático.

El P/L realizado sale del deal, como en el resto de cierres, y solo se suma en la contabilidad de la cuenta 2.

## 11. Panel

Con la bandera apagada, `ui/liquid/page.py` y `render.py` pintan el mismo HTML de hoy: sin selector, sin «Cerrar ahora» y sin pestaña Comparar. La selección guardada en `sessionStorage` se ignora.

Con la bandera en `1` o en `exits`:

### 11.1 Selector

En la cabecera, tres opciones: Cuenta 1, Cuenta 2, Comparar. La elección va al parámetro `cuenta` (`cuenta1`, `cuenta2`, `comparar`) y a `sessionStorage` (`liquid_cuenta`), igual que la pestaña y el par ya se conservan entre refrescos de 20 s. El valor por defecto es `cuenta1`. Un valor raro vuelve a `cuenta1`.

El selector no lleva el identificador numérico. En pantalla solo se leen «Cuenta 1» y «Cuenta 2».

### 11.2 Vistas por cuenta

Las cinco pestañas se arman con `build_dashboard` sobre el fichero de la cuenta elegida. Saldo, equity, freno, historial, curva y gráfico son los de esa cuenta. Si la foto no está, el estado es `NO_DATA` en esa cuenta y la otra se sigue pintando.

La cuenta 1 no tiene botones. El HTML de sus posiciones no contiene «Cerrar ahora». Inicio, Posiciones, Historial, Riesgo y Sistema quedan en solo lectura, como ahora.

La cuenta 2, en Inicio y en Posiciones, pone «Cerrar ahora» en cada fila abierta. El libro vacío no muestra el botón. En modo `exits` el botón sigue, porque cerrar es parte de ese modo.

### 11.3 Confirmación

1. «Cerrar ahora» abre un cuadro de esa fila: par, lado, lotes y los últimos 4 del ticket, y la frase «¿Cerrar ahora esta posición a mercado en la Cuenta 2?».
2. «Cancelar» cierra el cuadro y no envía nada.
3. «Confirmar» manda un solo POST. El `request_id` nace en el navegador y se reutiliza si el usuario pulsa otra vez antes de la respuesta, para no encolar dos cierres.
4. Con un 202 el botón pasa a «Cierre pedido» y no se puede pulsar.
5. Cuando la posición sale del libro, el Historial de la cuenta 2 muestra la fila con el precio (o «sin precio»), la hora UTC y el motivo `manual`.
6. 401 vuelve al login. 403, 404, 409, 429 y 503 se dicen en una línea, sin reintentar solos.

La comparación no lleva botones. El cierre solo está en las filas de la cuenta 2.

### 11.4 Comparación

Dos columnas, Cuenta 1 y Cuenta 2, leídas de las dos fotos ya publicadas. No hay un GET nuevo al bróker. El owner prevé dejar en las dos el mismo capital, del orden de 31,000 USC. La pantalla no supone que las bases coincidan: cada % usa la base de **esa** cuenta.

La base es la que ya guarda el freno al primer equity (`exness_brake_start`), con su fecha. No se copia la base de la cuenta 1 a la cuenta 2. Si las dos arrancan en 31,000.00 USC, las dos curvas salen del mismo punto y el % es comparable. Si una base falta, esa columna dice `NO_DATA` y no toma el número de la otra.

En cada columna, desde su propia base:

- Base de inicio, en USC, y la fecha.
- Equity actual.
- P/L en USC: equity menos esa base. El realizado y el flotante se distinguen; el P/L de la comparación que se pone al lado del % es el de equity contra la base.
- P/L en %: ese mismo P/L dividido por la base de la cuenta. Cero si la base no es un importe positivo.
- Posición abierta (par, lado, hora de la señal compartida). Sin ticket completo.
- Freno: en marcha, o el motivo (`daily_loss`, `drawdown`).

Debajo, una sola gráfica con las dos series superpuestas. El eje es equity en USC. Las dos polilíneas usan la serie que cada cuenta ya guarda para su Historial, reescalada para que el primer punto de cada una sea su base. No se inventan puntos: si a una le falta la serie, se dibuja solo la otra y la leyenda lo dice. Leyenda: Cuenta 1 y Cuenta 2.

Una columna sin foto muestra `NO_DATA` en sus cifras y no rellena con la otra.

### 11.5 Maquetas

Estáticas, en `docs/mockups/`. Mismo cristal que `ui/static/liquid/glass.css` (tema claro). Cifras ficticias, con la franja «EJEMPLO · cifras ficticias · no es una cuenta real». La base de ejemplo es 31,000.00 USC el 16 dic 2026 en las dos. La segunda fila de posiciones solo está para ver el botón en cada una: en vivo sigue habiendo como mucho una posición.

| Vista | Escritorio (~1440 px) | Móvil (~390 px) |
|---|---|---|
| Selector abierto | [selector-escritorio.png](mockups/selector-escritorio.png) | [selector-movil.png](mockups/selector-movil.png) |
| Cuenta 1, sin botones, «Solo programa» | [cuenta1-escritorio.png](mockups/cuenta1-escritorio.png) | [cuenta1-movil.png](mockups/cuenta1-movil.png) |
| Cuenta 2, «Cerrar ahora» en cada fila y confirmación | [cuenta2-escritorio.png](mockups/cuenta2-escritorio.png) | [cuenta2-movil.png](mockups/cuenta2-movil.png) |
| Comparar: base, USC, % y curvas superpuestas | [comparar-escritorio.png](mockups/comparar-escritorio.png) | [comparar-movil.png](mockups/comparar-movil.png) |

HTML de cada vista: `selector.html`, `cuenta1.html`, `cuenta2.html`, `comparar.html`, más `mock.css`. No los sirve el panel.

![Selector, escritorio, ejemplo](mockups/selector-escritorio.png)

![Cuenta 1, escritorio, ejemplo](mockups/cuenta1-escritorio.png)

![Cuenta 2 con confirmación, escritorio, ejemplo](mockups/cuenta2-escritorio.png)

![Comparar, escritorio, ejemplo](mockups/comparar-escritorio.png)

## 12. Plan de pruebas

Fichero nuevo `test_dos_cuentas.py`. Transportes falsos, como `test_exness_rate_limits.py`. Sin red, sin claves reales, sin identificadores reales: los de prueba son cadenas fijas del test, no de una cuenta.

La suite sigue siendo la de `docs/WORKFLOW.md` (`python -m unittest discover -q` con los proveedores en `none` / `deterministic`). Lint con ruff, como en CI. No se commitea con pruebas en rojo.

| Prueba | Qué demuestra |
|---|---|
| Bandera ausente | `cuenta2_runner` no se construye. `serve` no añade un hijo. El HTML del panel no trae selector ni «Cerrar ahora». |
| Excepción en `manage` de la cuenta 2 | El flag, el freno y `last_manage_at` de la cuenta 1 no cambian. Una `manage` de la cuenta 1 después sigue su curso. |
| Ventanas de peticiones | Llenar la ventana de velas del cliente 2 no cambia `_blocked_until_ms` ni `_recent` del cliente 1. |
| Rutas de base | Si las dos rutas coinciden, la cuenta 2 no abre el fichero. Un ciclo de la cuenta 2 no modifica el hash del fichero de la cuenta 1. |
| El hijo no ve las claves de la cuenta 1 | El entorno que recibiría `Popen` no contiene los cuatro `EXN_*` sin sufijo de la cuenta 1, y sí los valores `_2` ya mapeados. El test usa literales de prueba. |
| Rechazo de la cuenta 1 | POST a `/cuentas/cuenta1/cierres`, a una ruta con un número, y un JSON con `cuenta` distinta de `cuenta2`: 403, cero llamadas a `close_market`, cero filas nuevas en cualquiera de las dos bases. |
| Sin sesión | POST válido de la cuenta 2 sin cookie: 401, y tampoco hay fila. |
| Sin cabecera | Cookie buena y sin `X-Floor-Action: cerrar`: 403. |
| Botón | El HTML de la cuenta 1 no contiene «Cerrar ahora». El de la cuenta 2 lo contiene una vez por posición abierta. |
| Registro | Tras confirmar, hay una fila en el buzón. El consumidor llama a `close_market` una vez. `manual_closes.reason` es `manual`, `closed_at` está en UTC y el precio queda nulo hasta el deal falso, que entonces lo rellena sin inventar otro. |
| Idempotencia | El mismo `request_id` no manda un segundo cierre (409 la segunda vez). |
| Rechazo del bróker | Estado `rejected` en la cuenta 2. La cuenta 1 intacta. |
| Freno | `evaluate` que dispara `daily_loss` en la cuenta 2 deja `exness_brake_halt` solo en su fichero. |
| Alertas | Veinte avisos de la cuenta 2 no aumentan `dropped` del sumidero de la cuenta 1. |
| Comparación | Con la foto de la cuenta 2 ausente, la columna dice `NO_DATA` y la cuenta 1 pinta sus cifras. El % de cada una sale de su base, no de la otra. Con las dos bases en 31000 de prueba, las curvas comparten el origen. |
| Señal única | El mismo `signal_id` y el mismo `trigger_at` quedan en los dos flags. Un `REJECTED` en la cuenta 2 no cancela la orden de la cuenta 1 ni abre otra entrada ese día en la cuenta 2. Sin fichero de señal, la cuenta 2 no abre. |
| Modo `exits` | No se llama a la apertura. Un cierre encolado sí se ejecuta. |

Los tests de regresión del panel (`test_liquid_glass.py` y los de fase) siguen pasando con la bandera apagada: el HTML de la cuenta 1 no gana nodos de acción.

## 13. Salida a producción

Orden, después de que el owner acepte este diseño. Nada de esto ocurre en este PR.

1. La otra rama (salida del Fix y conciliación) se revisa aparte. La implementación de las dos cuentas no parte de un `session_combo.py` a medias: o espera a que esa rama entre, o limita el contacto a `manual_close.py` y al flag `exited`.
2. PR de implementación, también en borrador hasta que las pruebas y CI estén verdes. `render.yaml` no pone la bandera en `1` ni copia valores. Las claves nuevas, si se declaran, van `sync: false`.
3. El 16 de diciembre de 2026 sigue siendo la fecha de la retirada PAPER / `macro_ai`. Este trabajo no se despliega antes, aunque el código ya esté en `main` con la bandera apagada.
4. Deploy con `AI_FLOOR_ACCOUNT_2_ENABLED` sin definir. Se comprueba que la cuenta 1 opera igual: mismas ventanas, mismo fichero, mismos logs `SESSION_COMBO_ON` / `MANAGE`. El panel no muestra selector.
5. El owner crea las variables de la sección 16 en el servicio. Sigue sin la bandera.
6. GO del owner. Entonces, y solo entonces, `AI_FLOOR_ACCOUNT_2_ENABLED=1`. La cuenta 2 tiene que estar plana.
7. Primera sesión en observación: Londres o el fix, el que toque. Si el proceso de la cuenta 2 falla, la cuenta 1 no se reinicia por eso.
8. Para quitar entradas sin abandonar las salidas por reloj: `exits`. Para apagar del todo: antes, cuenta 2 plana, o el owner acepta que el reloj de las 11:00 y de los 30 minutos deja de correr y que solo queda el SL/TP ya puesto en el bróker.
9. Vuelta atrás del deploy: la bandera fuera y el servicio anterior. El fichero nuevo se deja en el disco. No se borra el de la cuenta 1.

`numInstances` sigue en 1.

## 14. Riesgos

| Riesgo | Qué se hace |
|---|---|
| El supervisor de hoy mata a todos los hijos si uno muere | La cuenta 2 va en otra lista. Con la bandera apagada esa lista no existe y la política actual no cambia. |
| El hijo hereda la clave de la cuenta 1 | El `Popen` recibe un entorno donde esos cuatro nombres se han sustituido. Hay un test. |
| Dos rutas de base iguales y la cuenta 2 escribe el historial de la cuenta 1 | Guardia al arrancar y en el POST. El POST de la cuenta 1 ni siquiera abre un fichero. |
| Un cierre manual y la salida de las 11:00 a la vez | El buzón se drena antes de `manage` y la pata queda `exited`. El combo ya no cierra esa pata. |
| Precio de cierre que el DELETE no trae | Se deja nulo hasta el deal. No se guarda el bid/ask como si fuera el fill. |
| La conciliación de la otra rama reclasifica el cierre | El motivo `manual` es terminal. Quien concilie no lo sustituye ni manda otro cierre. Este diseño no implementa esa conciliación. |
| El cupo de alertas de uno calla al otro | Dos sumideros. |
| Un 429 de la cuenta 2 para las entradas de la cuenta 1 | Dos clientes, dos procesos, dos ventanas. |
| Apagar la bandera con una posición abierta | Modo `exits`, o aplanar antes. Documentado en el checklist. El SL/TP del bróker no se cancela al parar el proceso. |
| El panel escribe `chart_view` en el fichero vivo | Igual que hoy en la cuenta 1. En la cuenta 2 la escritura es corta y con WAL. Un 503 es preferible a bloquear `manage`. |
| Dos instancias del servicio | Sigue prohibido. Doblaría las dos cuentas. |
| Disco efímero | El fichero nuevo va al mismo disco durable. Sin ese disco no se enciende la cuenta 2. |
| Choque con el arreglo del Fix | El cierre nuevo no edita `_close_leg` ni el libro de Londres. |
| Cada cuenta calcula su propia entrada y se desfasan | La señal se publica una vez, con `trigger_at` de la vela. La cuenta 2 no recalcula el rango. Un fallo de orden no se copia a la otra ni se corrige con un trade de más. |
| La cuenta 1 caída deja a la cuenta 2 sin entradas nuevas | Es a propósito: mejor no entrar que inventar otra señal. Las salidas de la cuenta 2 siguen. |
| Filtrar secretos en el diff | Revisión del PR: nombres de variable sí, valores no. `git diff --check`. |

El riesgo que no se elimina: un fallo del nodo (memoria, reinicio de Render) para las dos a la vez. Separarlas en dos servicios sería otro coste y otra aprobación. No entra en esta fase.

## 15. Estimación

Horas de implementación, cuando el owner autorice la fase 2. No son un calendario.

| Componente | Horas |
|---|---|
| Adaptador de entorno, entorno del hijo y guardia de rutas | 4 |
| Proceso `cuenta2_runner` y supervisor que no tumba a la cuenta 1 | 8 |
| Señal única, fichero compartido y ejecución en paralelo | 5 |
| Fichero SQLite, buzón y registro | 4 |
| Freno y frase de reanudación por cuenta | 3 |
| Cierre manual: consumo, idempotencia, precio desde el deal | 8 |
| Endpoint, sesión y rechazo de la cuenta 1 | 5 |
| Panel: selector, vistas y botón con confirmación | 10 |
| Vista Comparar, % sobre la base de cada cuenta y curvas superpuestas | 6 |
| Gráfico leído del flag de la cuenta elegida | 3 |
| Sumidero de alertas propio | 3 |
| Pruebas de la sección 12 | 8 |
| Ruff, CI y nota de despliegue | 3 |
| **Total** | **70** |

Lo más delicado es el supervisor (8 h), el cierre con el precio real (8 h) y la señal única (5 h): tiene que salir antes de las dos órdenes y no puede convertirse en un segundo cálculo dentro de la cuenta 2. El panel es largo porque el HTML actual no tiene acciones y el refresco de 20 s no puede perder la confirmación a medias.

## 16. Qué tiene que aportar el owner

Nada de esto se escribe en el repositorio, en el PR ni en un chat.

1. Abrir una segunda cuenta Exness Standard Cent, en USC, distinta de la cuenta 1. Completar el KYC que Exness pida para poder crear la clave.
2. Fondear la cuenta 2 con el mismo capital que la cuenta 1. La previsión del owner es del orden de 31,000 USC en cada una. El tamaño de la orden es el mismo cálculo que la Cuenta 1: el menor entre el 1 % del equity, el 1 % del balance y el tope efectivo de esa cuenta. `AI_FLOOR_EXNESS_RISK_CAP_2` se deja vacío para heredar `AI_FLOOR_EXNESS_RISK_CAP`. Si el lote mínimo arriesga más que ese tope, esa entrada no se envía. La comparación usará la base que lea cada cuenta al arrancar; si las dos quedan en la misma cifra, el % y las curvas salen del mismo punto.
3. Crear una clave de API nueva, solo de esa cuenta, con permiso de operar. No sirve la clave de la cuenta 1 ni una clave de solo lectura. Si el formulario pide direcciones de salida, autorizar las mismas que ya usa la cuenta 1. La privada se muestra una vez: va al entorno del servicio y a ningún otro sitio.
4. Crear en el mismo servicio, sin commitear los valores, estas variables:
   - `EXN_API_KEY_2`
   - `EXN_PRIVATE_KEY_2`
   - `EXN_ACCOUNT_ID_2`
   - `EXN_DISCOVERY_BASE_URL_2`
   - `AI_FLOOR_SESSION_COMBO_2` = `1`
   - `AI_FLOOR_EXNESS_REAL_EXECUTION_2` = `1`
   - `AI_FLOOR_EXNESS_REAL_CONFIRM_2` = el texto de confirmación que ya está en `docs/exness_api.md` para la cuenta 1
   - `AI_FLOOR_EXNESS_STATE_DB_PATH_2` = un fichero nuevo dentro del disco durable, con otro nombre que el de la cuenta 1
   - `AI_FLOOR_ACCOUNT_2_ENABLED` sin definir hasta el GO posterior al 16 de diciembre de 2026; entonces, el valor exacto `1`
5. `AI_FLOOR_EXNESS_RISK_CAP_2` se deja sin definir. Vacío, la Cuenta 2 usa el mismo `AI_FLOOR_EXNESS_RISK_CAP` que la Cuenta 1. Solo se escribe si el valor es exactamente el de la Cuenta 1. No se elige otro número. El resto, solo si la Cuenta 1 no usa los frenos de serie:
   - `AI_FLOOR_EXNESS_DAILY_LOSS_USD_2`
   - `AI_FLOOR_EXNESS_MAX_DRAWDOWN_USD_2`
   - `AI_FLOOR_EXNESS_START_BALANCE_2` (vacío deja el primer equity de la cuenta 2)
   - `AI_FLOOR_EXNESS_COMMISSION_PER_LOT_SIDE_2`
   - `AI_FLOOR_EXNESS_MIN_INTERVAL_MS_2`
   - `AI_FLOOR_EXNESS_QUOTE_STALE_SECONDS_2`
6. No hace falta otra contraseña de panel ni otro webhook. Siguen `AI_FLOOR_DASHBOARD_PASSWORD`, `SLACK_WEBHOOK_URL` y el correo que ya estén.
7. Confirmar que el disco durable sigue montado y que el servicio sigue en una sola instancia.
8. Dejar la cuenta 2 plana antes del primer arranque con la bandera en `1`.
9. Dar el GO de deploy después del 16 de diciembre de 2026. La cuenta 1 no hace falta aplanarla: su fichero no se migra.
10. Decidir, por escrito, qué hacer el día que haya que apagar la cuenta 2 con una posición todavía abierta: modo `exits`, o aplanar y luego `0`.
11. No pegar valores de estas variables en issues, PR ni en este documento.

## 17. Esta fase

Este PR añade este fichero y las maquetas de `docs/mockups/` (HTML, CSS y PNG). No cambia `docs/STATUS.md`, el código de producción, las flags ni Render. No se mergea desde aquí.
