# A-7 — inventario de dependencias PAPER (corte preparado, 2026-12-12)

Borrador para el 16 dic. No es un deploy. No renombra infraestructura. No cambia órdenes, frenos ni estrategia Exness.

El proceso vivo es `AI_FLOOR_BROKER=exness`. Ese proceso debe arrancar y dar un tick sin cargar el motor PAPER. La suite histórica (fases 1–12, replay, OANDA practice) sigue importando `PaperBroker` cuando el broker no es Exness. Borrar ese archivo hoy rompería esa suite; este corte lo saca del camino Exness y deja escrito qué se puede borrar después.

## Qué cuenta como motor PAPER

Módulos que simulan órdenes, fills o el tamaño PAPER. Con el broker Exness no entran en `sys.modules` al importar `runtime.cloud` / `runtime.service`, al construir `OperationalRuntime` ni en un tick de sesión:

| Módulo | Papel | Este PR |
|---|---|---|
| `execution/paper_broker.py` | `PaperBroker`: submit, fill, `save_paper` | Sigue en el árbol. Solo se importa dentro de `_broker` y del arranque que no es Exness. |
| `execution/paper_broker_adapter.py` | Envoltorio `BrokerPort` sin cablear | **Borrado**, con `test_broker_paper_adapter.py`. |
| `runtime/paper_contracts.py` | `apply_paper_quantity_increment` y `paper_instruments` | **Byte-idéntico a `main`.** `test_phase8_p4b.py:611` rechaza cualquier diff de este archivo desde `979e1e6`. El runner Exness no lo importa: usa `runtime/instruments.py`. |
| `execution/pending_order_gate.py` | Evaluación de órdenes PENDING vía `PaperBroker` | Import perezoso. El tick Exness vuelve antes. |
| `execution/position_catch_up.py` | Catch-up de posiciones PAPER | Igual. |
| `execution/risk_reservation.py` | Reserva que construye `PaperBroker` | Solo entra por `opposite_policy` → `conflict_path`. El arranque Exness ya no importa esa cadena. |

`execution/contracts.py` (`PaperAccount`, `PaperOrder`, …) **no** es el motor. `storage/codec.py` lo usa para leer filas ya guardadas. Sigue cargándose. No simula fills.

## `runtime/service.py` — cada uso

| Sitio | Qué hace | Categoría |
|---|---|---|
| Arranque, `AI_FLOOR_BROKER=exness` | No importa `PaperBroker` ni `opposite_policy`. No crea cuenta PAPER. Sigue el recover, el estado y el latido. | (a) apartado del camino vivo |
| Arranque, otro broker | Igual que antes: crea `PaperAccount` con `PaperBroker` si falta, y comprueba posiciones huérfanas. | (a) se conserva para la suite |
| `_broker` | Import perezoso de `PaperBroker`. | (a) |
| `manage_trade_duration` | Primero `exness_session.manage`. Si el broker es Exness, no entra al bucle PAPER. | Exness (b); bucle PAPER (a) |
| `close_paused_symbols` | Con Exness no llama a `_broker`. La pregunta `symbol_pause.is_paused` sí corre en el scheduler y en el ciclo: XAUUSD no entra. El aplanado simulado es PAPER. | predicado (b); escritura PAPER (a), saltada en Exness |
| `_run_cycle`, datos frescos, broker Exness | Guarda instantánea de escritorio (`_with_desk`) y termina `EXNESS`. Luego `run_cycle` llama a `on_cycle` → `manage`. No llama a `apply_paper_quantity_increment`, al catch-up ni a `submit_plan`. | (b) el manage Exness; (a) el resto del ciclo PAPER |
| `_run_cycle`, otro broker | Ciclo PAPER completo, imports perezosos en el mismo sitio de siempre. | (a) se conserva |
| `pace_exness`, `refresh_exness_link`, `refresh_chart_cache` | Cadencia, enlace y gráfica. No usan `PaperBroker`. | (b) |
| `paper_policy` (`runtime/gates.py`) | Elegibilidad de una orden PAPER. El tick Exness vuelve antes de llamarla. El módulo `gates` sí se importa por `fresh_snapshot`. | función (a); módulo compartido (b) |
| `from runtime.gates import fresh_snapshot, paper_policy` | Import de módulo al cargar `service`. No carga `paper_broker`. | (b) |

Líneas de referencia tras este corte (el archivo se movió al hacer perezosos los imports): arranque Exness en `runtime/service.py` junto a `_exness_selected`; `_broker`; la vuelta `EXNESS` dentro de `_run_cycle`; `apply_paper_quantity_increment` solo en el camino que no es Exness.

## (a) Se puede borrar por completo — motor y pruebas solo PAPER

No se borran en este PR, salvo el adaptador, porque la suite certificada los ejecuta cuando el broker no es Exness.

Motor y apoyo directo:

- `execution/paper_broker.py`
- `execution/pending_order_gate.py`
- `execution/position_catch_up.py`
- `execution/risk_reservation.py`
- `runtime/paper_contracts.py` (`apply_paper_quantity_increment` y la copia congelada de `paper_instruments`). No se borra y no se edita: tiene que seguir byte-idéntico a `main`.
- `execution/opposite_policy.py` y `execution/conflict_path.py` en la parte que solo cierra una operación PAPER. El arranque Exness no los importa (`runtime/service.py` solo entra ahí si el broker no es Exness). Ningún módulo `exness_*`, el scheduler ni el panel los importan.
- `runtime/genesis_prepare.py` (cuenta génesis PAPER; comando aparte, no el ciclo vivo)

`runtime/symbol_pause.py` **no** está en esta lista. Exness lo usa en vivo. Ver (b).

Pruebas y replay que importan `PaperBroker` o `apply_paper_quantity_increment` (no las de Exness):

- `test_paper_contracts.py`, `test_execution.py`, `test_runtime.py`, `test_runtime_catch_up.py`, `test_runtime_pending_gate.py`
- `test_pending_order_gate.py`, `test_pending_order_time_cancel.py`, `test_position_catch_up.py`, `test_position_catch_up_concurrency.py`
- `test_pause_xauusd.py`, `test_trade_duration.py`, `test_hold_week.py`, `test_reversal.py`, `test_stale_safe_writers.py`
- `test_phase1_isolation.py` … `test_phase12_e2e.py`, `test_phase8_*` de REX / catch-up / génesis, `test_dec14_opposite_policy.py`, `test_fx_sl_clamp.py`
- `replay/risk_audit.py`, `replay/conflict_audit.py`, `replay/rex_oracle.py`, `replay/opposite_policy_impact.py`, `replay/engine.py`, `replay/lab_run.py`, `replay/fill_audit.py`

**Borrado en este PR (nadie más lo importaba):**

- `execution/paper_broker_adapter.py`
- `test_broker_paper_adapter.py`

`test_broker_wiring.py` sigue tratando el nombre `paper_broker_adapter` como prohibido en `runtime/`, `floor/` y `ui/`.

## (b) Helper compartido — Exness lo sigue necesitando

Hay que conservarlo. `paper_instruments` del runner es una copia en `runtime/instruments.py`; `runtime/paper_contracts.py` no se toca.

| Helper | Dónde queda | Por qué Exness lo usa |
|---|---|---|
| `paper_instruments()` | `runtime/instruments.py`, copia independiente. `runtime/paper_contracts.py` no lo importa y no cambia. `runtime/cloud_runner.py` importa el módulo nuevo. | Mismos incrementos que ya recibía `DemoRunner`, sin cargar el adaptador de cantidad. |
| `runtime.symbol_pause.is_paused` | `runtime/symbol_pause.py` | El tick vivo no abre ciclo de XAUUSD. `runtime/scheduler.py:6,59-60`, `runtime/service.py:29,704,866,885,1212`, `ui/state.py:53`, `ui/floor_payload.py:684`, `ui/i18n_es.py:687`, `ui/views/luxury.py:712`. El aplanado PAPER de esa pausa no corre cuando el broker es Exness. |
| `entries_blocked` | `execution/trade_duration.py` | `ExnessSession.manage` (viernes). |
| `fresh_snapshot` | `runtime/gates.py` | El ciclo sigue leyendo frescura antes de la vuelta Exness. |
| Tipos `PaperAccount` / órdenes | `execution/contracts.py`, `storage/codec.py` | Filas ya escritas. El arranque Exness no crea una cuenta nueva. |
| Tablas `paper_*` | `storage/database.py` | `runtime/exness_purge.py` las vacía con confirmación. El tick Exness no llama a `save_paper`. |
| Sesión, combo, frenos, panel | `execution/exness_*.py`, `execution/session_combo.py`, `ui/` | El tick llama a `manage`. La instantánea lleva el escritorio que la sesión ya tenía. |
| `runtime/cloud.py` | El preflight Exness no exige una fila en `paper_accounts` (`runtime/cloud.py:246-251`). El resto del preflight no cambia. | Un disco nuevo o una purga dejarían la tabla vacía y el resume fallaría. |

El panel (`ui/views/luxury.py`, `ui/i18n_es.py`, `ui/exness_present.py`, `test_ui_no_paper_label.py`, `test_exness_dashboard.py`) se queda. Parte del texto dice PAPER como histórico o como etiqueta de seguridad. No es el motor.

## (c) Identificadores de infraestructura — no se tocan

Renombrarlos rompe el servicio ya desplegado o el disco ya montado. Este PR no edita `render.yaml`.

| Identificador | Dónde | Motivo |
|---|---|---|
| Servicio `ai-market-system-paper` | `render.yaml` | Nombre del servicio Render. No renombrar. |
| Disco `paper-state` | `render.yaml` (`mountPath` `data/runtime`) | Disco ya creado. No renombrar. |
| `account_id` por defecto `paper-main` | `runtime/config.py` | Clave de filas ya guardadas. El arranque Exness no la reescribe como cuenta nueva. |
| Comprobación `paper_only` / `paper_mode` | `runtime/cloud.py`, `runtime/config.py` | Nombre de preflight. Cambiarlo cambia el fingerprint. Fuera de este corte. |

Tampoco se tocan variables de entorno vivas, reglas del session combo ni el estado de la base o del disco.

## Documentos

`docs/archive/**`, `docs/decisions.md`, `docs/phases/phase-00.md` … `phase-12.md` y el runbook del 2026-10-25 describen el motor PAPER histórico. No son código de ejecución. No se reescriben en este corte. `docs/phases/phase-13.md` y `docs/STATUS.md` anotan el corte. `docs/broker_skeleton.md` registra que el adaptador ya no está.

## Qué hace el tick Exness después de este corte

1. `Scheduler.tick` en sesión no aplana XAUUSD por el broker PAPER.
2. `run_cycle` reclama el slot, exige datos frescos y, si el broker es Exness, guarda la instantánea y termina el run con `status=COMPLETED` y `final_status=EXNESS` (`runtime/service.py:1339-1347`, `store.finish`). `last_cycle_final_status` del resumen diario es esa cadena y el ciclo cuenta (no es `SESSION_SKIPPED`). El panel de salud deja el texto `EXNESS` (`ui/i18n_es.status_text`: un código sin `_` no se reescribe). Liquid lo muestra como «Exness» (`ui/liquid/model._status_text`). No entra en `{ERROR, CRITICAL, FAILED}`. `last_success` sí se escribe, porque `EXNESS` no está en la lista que `Store.finish` excluye (`storage/database.py:270`).
3. `run_cycle` llama a `session.on_cycle`, que llama a `manage` (combo, frenos, viernes). Un plan del motor no se convierte en orden Exness (`session_combo_only`), igual que antes.
4. Fuera de sesión, `manage_trade_duration` llama a `manage` y no recorre órdenes PAPER.

Las órdenes del combo salen de `ExnessSession.manage`, no de `PaperBroker.submit_plan`.

## Prueba

`test_a7_paper_removed.py` abre un intérprete limpio con `AI_FLOOR_BROKER=exness` y sin claves. Comprueba:

- import, init y tick no cargan los módulos del motor;
- el tick devuelve `EXNESS` y `manage` corre una vez;
- `runtime/service.py` no importa el motor en el tope del archivo;
- no queda ningún import de `execution.paper_broker_adapter`;
- `runtime/instruments.paper_instruments()` coincide con el de `runtime/paper_contracts.py`, y ese archivo no importa `runtime.instruments`;
- el preflight Exness resume sin fila en `paper_accounts` (`test_cloud_resume.py`);
- un run `COMPLETED` / `EXNESS` no rompe el resumen diario ni el panel.
