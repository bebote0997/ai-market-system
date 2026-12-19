"""One durable cycle. Explicit dependencies; no network or sample fallback.

``AI_FLOOR_BROKER=exness`` keeps the Exness session, the scheduler tick and the desk
snapshot, and does not import the PAPER execution engine.
"""
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
import logging
import os
import re
import json
import sqlite3
import time
import uuid

from ai.orchestrator import run as run_ai
from ai.outcomes import provider_failure_detail, provider_failure_fields
from ai.provider import DeterministicAIProvider
from ai.runtime import AuditLog
from core.risk_policy import stamp_fx_order
from core.rr_contract import POLICY_V2_F3
from data.macro_news import InMemoryMacroNewsProvider, NoMacroDataProvider
from data.market_evidence import EvidenceError, MarketEvidenceEngine, bars_from_frame
from execution.trade_duration import entries_blocked
from execution.trade_manager import TradeManager
from floor.orchestrator import run as run_floor
from riesgo import crear_configuracion_riesgo_v2
from runtime.config import RuntimeConfig
from runtime import health_hooks, symbol_pause
from runtime.gates import fresh_snapshot, paper_policy
from runtime.halt import HaltGate, HaltRefused, halt_bookkeeping, startup_halt_check, startup_write
from runtime.observability import setup_id as audit_setup_id, setup_log_fields
from runtime.scheduler import session_names, slot_at, slot_key
from storage.codec import parse_utc, utc
from storage.database import Store
from storage.evidence_store import EvidenceBudgetExceeded, EvidenceStore
from ui.adapters import MARKETS, from_ai_report

LOG = logging.getLogger("ai_floor.runtime")
STALE_PAPER_STATE = "STALE_PAPER_STATE"  # B2.3A: submission refused, PAPER state changed under it.
EVIDENCE_UNAVAILABLE = "EVIDENCE_UNAVAILABLE"  # B2.3B: PAPER economics fail closed for this cycle.
# V2 Phase 8 / P1-B (DEC-8.14, design 1.5): observe-only evidence ingestion for enabled symbols OUTSIDE the catch-up
# scope. Never blocks or changes the cycle; bounded lock wait; DEGRADED health after K consecutive failures.
EVIDENCE_OBSERVE_FAILED = "EVIDENCE_OBSERVE_FAILED"
EVIDENCE_OBSERVE_SKIPPED_BUSY = "EVIDENCE_OBSERVE_SKIPPED_BUSY"
OBSERVE_BUSY_TIMEOUT_MS = 500
EVIDENCE_BUSY_TIMEOUT_MS = 10000  # the Evidence Store's own default (restored after every observation)
OBSERVE_DEGRADED_AFTER = 4
# Session-combo entries follow the M5 bar that is open now. Once per 15-minute slot is late.
# The runner already ticks about every 30 s; the 5 s operator poll must not add a second stream.
EXNESS_ENTRY_PACE_SECONDS = 30
# Phase 13 evidence preparation (catch-up OFF, evidence path set): bounds of the end-of-tick observe-only write.
EVIDENCE_OBSERVE_BUDGET_EXCEEDED = "EVIDENCE_OBSERVE_BUDGET_EXCEEDED"
OFF_OBSERVE_TIMEOUT_SECONDS = 0.5
OFF_OBSERVE_BUDGET_SECONDS = 2.0
OFF_OBSERVE_GRACE_SECONDS = 0.5
# Pre-demo: an AI review needed for this cycle returned NO_DATA (retried once; still NO_DATA => no trade).
AI_REVIEW_UNHEALTHY = "AI_REVIEW_UNHEALTHY"
MACRO_NO_DATA_REASON = "AI_REVIEW_UNHEALTHY: macro=NO_DATA"
FRIDAY_FLATTEN_WINDOW = "FRIDAY_FLATTEN_WINDOW"  # DEC-HOLD-WEEK-1: no new entry from Friday 16:45 NY to the reopen


def attach_broker_alerts(router, environ):
    """Best-effort Slack alerts for broker-demo router events: ``router.on_alert`` is set only when the sink exists
    (AI_FLOOR_ALERTS_ENABLED=1 + SLACK_WEBHOOK_URL); never raises."""
    try:
        from runtime.broker_alerts import broker_alert_sink_from_env
        sink = broker_alert_sink_from_env(environ)
        if sink is not None:
            router.on_alert = sink
    except Exception as exc:  # noqa: BLE001 - alerts never affect routing or paper
        LOG.warning("component=broker_demo event=ALERTS_UNAVAILABLE error_type=%s", type(exc).__name__)


def _ema_cross_enabled(router):
    """True only for the real demo router with the EMA flag on. A test double is not inspected."""
    if router is None or type(router).__name__ != "BrokerDemoRouter":
        return False
    return router.ema_cross is True


_AUTO = object()  # broker_router default: built from the environment (None unless AI_FLOOR_BROKER_DEMO_ROUTING=1)


class OperationalRuntime:
    halt_gate = None  # V2 P4a R-HALT: the process HaltGate when v2_rhalt is ON; None = legacy
    broker_router = None  # OANDA practice demo routing (execution/broker_demo_router.py); None = OFF
    exness_session = None  # Exness API; None unless AI_FLOOR_BROKER is exactly exness

    def _audit_safely(self, action, run_id, symbol, category="O"):
        if self.halt_gate is not None and not self.halt_gate.allow(category):
            return  # V2 P4a: decision records / observability are suppressed after T_h (I-R1c)
        try:
            action()
        except Exception as exc:
            LOG.warning("run_id=%s symbol=%s component=observability event=RECORD_FAILED error_type=%s",
                        run_id, symbol, type(exc).__name__)

    def _record_execution_safely(self, at, run_id, symbol, assessment, **outcome):
        """Audit is best effort and must never change a PAPER decision."""
        self._audit_safely(lambda: self.store.record_execution(
            at, run_id, symbol, setup_id=audit_setup_id(assessment), **outcome), run_id, symbol, "D")

    def __init__(self, config=None, *, market_provider=None, ai_provider=None, macro_provider=None,
                 instruments=None, clock=None, risk_config=None, paper_enabled=True,
                 diagnostic_outside_session=False, recovery_stale_after_seconds=120, ai_pricing=None,
                 ai_soft_budget=None, ai_cycle_budget_seconds=120.0, ai_alerts=None, halt_gate=None,
                 sealed_context=None, broker_router=_AUTO):
        self.config = config or RuntimeConfig.from_env()
        # V2 P4a R-HALT (flag OFF -> None: every guard below is a no-op and the legacy path is unchanged).
        self.halt_gate = None
        if self.config.v2_rhalt:
            startup_halt_check(self.config, os.environ)  # read-only; before Store(), recover() or any write
            self.halt_gate = halt_gate if halt_gate is not None else HaltGate()
        self.paper_enabled = bool(paper_enabled)
        # Exact "exness" is the live broker. That process must not construct the PAPER engine.
        self._exness_selected = str(os.environ.get("AI_FLOOR_BROKER") or "oanda").strip().lower() == "exness"
        self.diagnostic_outside_session = bool(diagnostic_outside_session) and not self.paper_enabled
        if market_provider is None and self.config.market_provider_mode == "massive":
            from data.massive_provider import MassiveMarketDataProvider
            market_provider = MassiveMarketDataProvider(timeout=float(os.environ.get("MASSIVE_TIMEOUT_SECONDS", "15")))
        if market_provider is None and self.config.market_provider_mode == "twelve_data":
            from data.twelve_data_provider import TwelveDataMarketDataProvider
            market_provider = TwelveDataMarketDataProvider(timeout=float(os.environ.get("TWELVE_DATA_TIMEOUT_SECONDS", "15")))
        if ai_provider is None and self.config.ai_provider_mode == "openai":
            from ai.openai_provider import OpenAIProvider
            ai_provider = OpenAIProvider(timeout=float(os.environ.get("OPENAI_TIMEOUT_SECONDS", "30")))
        if ai_provider is None and self.config.ai_provider_mode == "xai":
            # Exclusive: a failed xAI call is not replaced with OpenAI. Rollback is the openai mode.
            from ai.provider_policy import build_provider
            ai_provider = build_provider("xai")
        self.market_provider = market_provider
        self.ai_provider = ai_provider or DeterministicAIProvider()
        if macro_provider is None and self.config.macro_provider_mode == "finnhub":
            from data.finnhub_macro_provider import FinnhubMacroDataProvider
            macro_provider = FinnhubMacroDataProvider()
        if macro_provider is None and self.config.macro_provider_mode == "official_hybrid":
            from data.official_macro_provider import OfficialMacroProvider
            macro_provider = OfficialMacroProvider()
        if macro_provider is None and self.config.macro_provider_mode == "fxmacrodata":
            from data.fxmacrodata_provider import FXMacroDataProvider
            macro_provider = FXMacroDataProvider()
        self.macro_provider = macro_provider or (NoMacroDataProvider() if self.config.macro_provider_mode == "none"
                                                 else InMemoryMacroNewsProvider())
        self.instruments = instruments or {}
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        # V2 P7.1 Batch B: optional Owner price table / soft budget for AI_CALL rows (used only when the flag is ON).
        self.ai_pricing, self.ai_soft_budget = ai_pricing, ai_soft_budget
        # V2 P7.1 Batch C (used only when v2_ai_resilience is ON): per-cycle budget, in-process provider health
        # (cross-cycle, so recovery is observed without restart) and optional alerts (None = OFF).
        from ai.provider_health import ProviderHealthTracker
        self.ai_cycle_budget_seconds, self.ai_alerts = ai_cycle_budget_seconds, ai_alerts
        self.ai_health = ProviderHealthTracker()
        self.risk_config = risk_config or crear_configuracion_riesgo_v2()
        if self.config.v2_planner_policy == "V2_F3":
            self.risk_config = dict(self.risk_config, rr_policy=POLICY_V2_F3,
                                    ratio_minimo=3.0, ratio_maximo=3.0)
        # V2 P2b (R-GEN-1b): a sealed runtime cannot be built without the verified context of steps 1-4, which were
        # completed before any SQLite open. OFF: None, and nothing below changes.
        self.sealed_context = None
        if self.config.v2_sealed_genesis:
            from runtime.genesis import require_context
            self.sealed_context = require_context(sealed_context, self.config)
        with startup_write(self.halt_gate, "store_open"):  # V2 P4a MEDIUM-1: opening may create the schema
            if self.sealed_context is not None:  # V2 P2b LOW-1: never create the sealed file (mode=rw)
                from runtime.genesis import SealedStore
                self.store = SealedStore(self.config.db_path)
            else:
                self.store = Store(self.config.db_path)
        self.evidence = None  # B2.3B: opened lazily, only when v2_position_catch_up is ON.
        self._off_observe_pending = {}  # Phase 13: {symbol: (snapshot, slot, run_id)} until flush_evidence_observations
        try:
            if self.sealed_context is not None:
                from runtime.genesis import GenesisSealError, identity_unchanged
                if not identity_unchanged(self.sealed_context, self.config.db_path):  # no swap since step 4
                    raise GenesisSealError("database file identity changed after the sealed context was verified")
            self._startup(market_provider, recovery_stale_after_seconds)
        except Exception as exc:
            from runtime.genesis import GenesisSealError
            if isinstance(exc, (HaltRefused, GenesisSealError)):
                self.store.close()  # V2 P4a / P2b: the constructor stops without any further write
            raise
        self.exness_session = None
        if broker_router is _AUTO:  # Broker demo routing: OFF unless the flag is exactly 1; never affects paper.
            broker_router = None
            # Exact "exness" selects the Exness API and does not also build the OANDA router.
            if str(os.environ.get("AI_FLOOR_BROKER") or "oanda").strip().lower() == "exness":
                try:
                    from execution.exness_session import session_from_env
                    self.exness_session = session_from_env(os.environ)
                except Exception as exc:  # noqa: BLE001 - paper is unchanged when Exness cannot be built
                    LOG.warning("component=exness event=SESSION_UNAVAILABLE error_type=%s", type(exc).__name__)
                if self.exness_session is not None:
                    attach_broker_alerts(self.exness_session, os.environ)
            elif os.environ.get("AI_FLOOR_BROKER_DEMO_ROUTING") == "1":
                try:
                    from execution.broker_demo_router import router_from_env
                    broker_router = router_from_env(os.environ)
                except Exception as exc:  # noqa: BLE001
                    LOG.warning("component=broker_demo event=ROUTER_UNAVAILABLE error_type=%s", type(exc).__name__)
                if broker_router is not None:
                    attach_broker_alerts(broker_router, os.environ)
        self.broker_router = broker_router
        if broker_router is not None:  # DEC-DEMO-GATE-1: evidence of the gate's source (no amounts, no ids)
            LOG.info("component=risk event=PAPER_DRAWDOWN_GATE source=OANDA_DEMO")

    def _recover_open_state(self, recovery_stale_after_seconds):
        """``recover`` at startup. A full disk is logged and raised as a HIGH alert; the process keeps going."""
        try:
            self.store.recover(self.clock(), stale_after_seconds=recovery_stale_after_seconds)
        except sqlite3.OperationalError as exc:
            from storage.disk_guard import is_disk_full, log_disk_full
            if not is_disk_full(exc):
                raise
            log_disk_full("recover")
            from runtime.broker_alerts import notify_high
            notify_high("DISK_FULL", {"reason": "recover"})

    def _startup(self, market_provider, recovery_stale_after_seconds):
        """Process start. With the halt gate every write is a STARTUP site (``startup_write``): refused after T_h,
        and on POSIX a halt signal is deferred across each check + write. OFF: unchanged."""
        gate = self.halt_gate
        with startup_write(gate, "recover"):
            try:
                from storage.disk_guard import maintain_disk
                maintain_disk(self.store)
            except Exception:  # noqa: BLE001 - retention never blocks startup
                pass
            self._recover_open_state(recovery_stale_after_seconds)
        if self.sealed_context is not None:  # V2 P2b gate steps 2-5, before any economic write
            from runtime.genesis import seal_check
            with startup_write(gate, "genesis_seal_check"):
                seal_check(self.store, self.sealed_context, at=self.clock(),
                           process_id=None if gate is None else gate.process_id)
        if not self._exness_selected:
            from execution.opposite_policy import abandon_incomplete
            if self.store.db.execute("SELECT 1 FROM journal WHERE event_type='DEC14_CLOSE' LIMIT 1").fetchone():
                with startup_write(gate, "opposite_policy_recovery"):
                    abandon_incomplete(self.store, self.clock())
        if self.config.v2_opposite_setup_policy_warning:
            with startup_write(gate, "opposite_policy_warning"):
                self.store.event(self.clock(), None, None, "config", "V2_OPPOSITE_SETUP_POLICY_INVALID", "WARNING")
                self.store.set_state("opposite_setup_policy_health", "DEGRADED")
        if not self._exness_selected:
            from execution.contracts import PaperAccount
            from execution.paper_broker import PaperBroker
            account, orders, fills = self.store.load_paper(self.config.account_id)
            if account is None and self.sealed_context is not None:  # I-G17: no creation path in SEALED_RUNTIME
                from runtime.genesis import GenesisSealError
                raise GenesisSealError("genesis_sealed_account_missing")
            if account is None:
                if orders or self.store.db.execute("SELECT 1 FROM paper_positions LIMIT 1").fetchone():
                    with startup_write(gate, "startup_event"):
                        self.store.event(self.clock(), None, None, "recovery", "STATE_INCONSISTENCY", "ERROR", {"reason": "paper_account_missing"})
                    self.store.close()
                    raise RuntimeError("paper state without account")
                account = PaperAccount("1.0", self.config.account_id, self.config.starting_equity,
                                       self.config.starting_equity, self.config.starting_equity)
                # B2.3A: create only if still absent; a concurrent creator's account is never overwritten.
                with startup_write(gate, "account_creation"):  # V2 P4a: no account creation after T_h
                    created = self.store.save_paper(PaperBroker(account),
                                                    expected_state=self.store.paper_state(None, orders, fills))
                if created is False:
                    account, orders, _ = self.store.load_paper(self.config.account_id)
                    if account is None:
                        self.store.close()
                        raise RuntimeError("paper account creation raced without an account")
            for position in account.open_positions.values():
                origin = orders.get(position.origin_order_id)
                if origin is None or origin.status != "FILLED" or origin.symbol != position.symbol or origin.quantity != position.quantity:
                    with startup_write(gate, "startup_event"):
                        self.store.event(self.clock(), position.run_id, position.symbol, "recovery", "STATE_INCONSISTENCY", "ERROR", {"reason": "orphan_position"})
                    self.store.close()
                    raise RuntimeError("inconsistent paper position")
        with startup_write(gate, "startup_state"):
            with self.store.transaction():
                self.store.set_state("account_id", self.config.account_id)
                self.store.set_state("enabled_symbols", json.dumps(self.config.enabled_symbols))
                self.store.set_state("market_provider_mode", self.config.market_provider_mode)
                self.store.set_state("market_data_provider", "NOT CONFIGURED" if market_provider is None else "CONFIGURED")
                self.store.set_state("ai_provider", "DETERMINISTIC" if isinstance(self.ai_provider, DeterministicAIProvider) else "CONFIGURED")
                self.store.set_state("macro_provider", getattr(self.macro_provider, "health", "NOT CONFIGURED"))
                self.store.set_state("macro_provider_mode", self.config.macro_provider_mode)
        with startup_write(gate, "startup_heartbeat"):
            self.store.heartbeat(self.clock(), "STOPPED")

    def close(self):
        self.store.heartbeat(self.clock(), "STOPPED")
        self.store.close()
        if self.evidence is not None:
            self.evidence.store.close()

    def _persist(self, category, action):
        """V2 P4a I-R14 guard of one persistence site (OFF: always runs). After T_h: D / O / S suppressed, L refused
        (the run lifecycle is replaced by the halt bookkeeping), H / P / R allowed."""
        if self.halt_gate is None or self.halt_gate.allow(category):
            return action()
        if category == "L":
            raise HaltRefused("run_lifecycle", "persistence")
        return None

    def _set_states(self, values):
        with self.store.transaction():
            for state_key, value in values:
                self.store.set_state(state_key, value)

    def _halt_run(self, key, run_id, symbol, halt, rex):
        """The H transaction for the halted run (D-1: its symbol lock released in the same transaction)."""
        self._rex_note(rex, "EXIT_HALT", lambda: {"refused_kind": halt.kind, "refused_stage": halt.stage})
        try:
            halt_bookkeeping(self.store, self.halt_gate, run_id=run_id, slot_key=key, symbol=symbol,
                             refused_kind=halt.kind, refused_stage=halt.stage)
        except Exception as exc:  # noqa: BLE001 - rolled back: the halt is NOT confirmed; nothing else is written
            LOG.error("run_id=%s symbol=%s component=halt event=HALT_UNCONFIRMED error_type=%s",
                      run_id, symbol, type(exc).__name__)
            return "HALT_UNCONFIRMED"
        LOG.warning("run_id=%s symbol=%s component=halt event=%s refused=%s stage=%s",
                    run_id, symbol, self.halt_gate.journal_event, halt.kind, halt.stage)
        return "HALTED"

    def _broker(self, symbol):
        from execution.paper_broker import PaperBroker
        account, orders, fills = self.store.load_paper(self.config.account_id)
        broker = PaperBroker(account, self.instruments.get(symbol))
        if self.config.v2_planner_policy == "V2_F3":
            broker.rr_policy = POLICY_V2_F3
        broker.orders = orders
        broker.fills = fills
        return broker

    def _guarded_paper_write(self, symbol, key, apply, store=None, kind="paper_write"):
        """B2.3A: run ``apply(broker)`` on freshly loaded durable PAPER state and persist it only if
        that state is still current (B2.1 ``expected_state``, revalidated under BEGIN IMMEDIATE).

        ``apply`` returns (save, result). On STALE the computation is discarded and redone once from
        a fresh load. Returns (broker, result), or (None, None) when both attempts were stale.
        ``store`` (V2 P3) is the run's REX store proxy, or None (legacy: ``self.store``).
        V2 P4a: with the halt gate, every attempt (each STALE retry included) is admitted at L(W) before its load and
        read again immediately before ``save_paper``; a refusal raises HaltRefused (no call, no effect).
        """
        writer = self.store if store is None else store
        for _ in range(2):
            admission = None if self.halt_gate is None else self.halt_gate.admit(kind)
            broker = self._broker(symbol)
            expected_state = self.store.paper_state(broker.account, broker.orders, broker.fills)
            save, result = apply(broker)
            if save and admission is not None:
                self.halt_gate.pre_save(admission)
            if not save or writer.save_paper(broker, owner_key=key, symbol=symbol,
                                             expected_state=expected_state) is not False:
                return broker, result
        return None, None

    def _evidence_engine(self):
        if self.evidence is None:
            from data.market_evidence import MarketEvidenceEngine
            from storage.evidence_store import EvidenceStore
            self.evidence = MarketEvidenceEngine(EvidenceStore(self.config.market_evidence_path),
                                                 enabled_symbols=self.config.enabled_symbols)
        return self.evidence

    def _ingest_evidence(self, symbol, snapshot, slot):
        """B2.3B: commit this snapshot's closed bars to the separate Evidence Store (closed by the
        slot, the provider's own boundary). Returns None, or the failure reason (fail closed)."""
        try:
            self._last_ingest = self._evidence_engine().ingest_snapshot(symbol, snapshot, as_of=slot)
            return None
        except Exception as exc:  # noqa: BLE001 - any evidence failure blocks PAPER economics
            LOG.warning("symbol=%s component=market_evidence event=%s error_type=%s",
                        symbol, EVIDENCE_UNAVAILABLE, type(exc).__name__)
            return EVIDENCE_UNAVAILABLE

    def _observe_evidence(self, symbol, snapshot, slot, run_id):
        """P1-B (DEC-8.14): observe-only ingestion for an enabled symbol OUTSIDE the catch-up scope. It never returns a
        blocking reason and never raises an Exception: the cycle continues on the legacy path with the same inputs as
        with the flag OFF. The lock wait is bounded (OBSERVE_BUSY_TIMEOUT_MS) and the store's own timeout is always
        restored; if it cannot be restored, the engine is closed so the next use reopens with the default."""
        started = time.monotonic()
        outcome, error_type = "OK", None
        try:
            engine = self._evidence_engine()
            engine.store.db.execute(f"PRAGMA busy_timeout={OBSERVE_BUSY_TIMEOUT_MS}")
            try:
                self._last_ingest = engine.ingest_snapshot(symbol, snapshot, as_of=slot)
            finally:
                try:
                    engine.store.db.execute(f"PRAGMA busy_timeout={EVIDENCE_BUSY_TIMEOUT_MS}")
                except Exception:  # noqa: BLE001 - never keep a shortened timeout for in-scope symbols
                    self._discard_evidence_engine()
        except sqlite3.OperationalError as exc:
            busy = "locked" in str(exc).lower() or "busy" in str(exc).lower()
            outcome = EVIDENCE_OBSERVE_SKIPPED_BUSY if busy else EVIDENCE_OBSERVE_FAILED
            error_type = type(exc).__name__
        except Exception as exc:  # noqa: BLE001 - observe-only: isolate every failure
            outcome, error_type = EVIDENCE_OBSERVE_FAILED, type(exc).__name__
        elapsed_ms = round((time.monotonic() - started) * 1000, 3)
        if outcome != "OK":
            self._last_ingest = None
            LOG.warning("symbol=%s component=market_evidence event=%s error_type=%s", symbol, outcome, error_type)
        self._audit_safely(lambda: self._record_observe(symbol, run_id, outcome, error_type, elapsed_ms), run_id, symbol)

    def _observe_evidence_off(self, symbol, snapshot, slot, run_id):
        """Phase 13 evidence preparation (catch-up OFF, evidence path set): commit this snapshot's closed bars to the
        Evidence Store observe-only, AFTER the cycle's trading/exit work. Bounded: a short-lived store with
        OFF_OBSERVE_TIMEOUT_SECONDS lock waits, every bar in one transaction, and OFF_OBSERVE_BUDGET_SECONDS overall
        (no new bar after it, committed so far kept; SQLite interrupted OFF_OBSERVE_GRACE_SECONDS later). Nothing is
        written to the trading DB and every Exception (MemoryError included) is only logged."""
        started = time.monotonic()
        deadline = started + OFF_OBSERVE_BUDGET_SECONDS
        outcome, error_type, store = "OK", None, None
        try:
            store = EvidenceStore(self.config.market_evidence_path, timeout=OFF_OBSERVE_TIMEOUT_SECONDS,
                                  interrupt=lambda: time.monotonic() > deadline + OFF_OBSERVE_GRACE_SECONDS)
            engine = MarketEvidenceEngine(store, enabled_symbols=self.config.enabled_symbols)
            with store.batch(lambda: time.monotonic() > deadline):
                engine.ingest_snapshot(symbol, snapshot, as_of=slot)
        except EvidenceBudgetExceeded as exc:
            outcome, error_type = EVIDENCE_OBSERVE_BUDGET_EXCEEDED, type(exc).__name__
        except Exception as exc:  # noqa: BLE001 - observe-only: isolate every failure (MemoryError included)
            text = f"{exc} {exc.__cause__}".lower()
            outcome = (EVIDENCE_OBSERVE_BUDGET_EXCEEDED if "interrupted" in text else
                       EVIDENCE_OBSERVE_SKIPPED_BUSY if "locked" in text or "busy" in text else EVIDENCE_OBSERVE_FAILED)
            error_type = type(exc).__name__
        finally:
            try:
                if store is not None:
                    store.close()
            except Exception:  # noqa: BLE001
                pass
        elapsed_ms = round((time.monotonic() - started) * 1000, 3)
        if outcome != "OK":
            LOG.warning("run_id=%s symbol=%s component=market_evidence event=%s error_type=%s elapsed_ms=%s",
                        run_id, symbol, outcome, error_type, elapsed_ms)

    def _discard_evidence_engine(self):
        engine, self.evidence = self.evidence, None
        try:
            if engine is not None:
                engine.store.close()
        except Exception:  # noqa: BLE001
            pass

    def flush_evidence_observations(self):
        """Phase 13 evidence preparation: run the queued catch-up-OFF observe-only writes. Called by the Scheduler
        after the tick's symbol cycles (trading, exits, alerts), so evidence never delays them. Never raises an
        Exception; after T_h (V2 P4a) the queue is dropped (category O)."""
        pending, self._off_observe_pending = self._off_observe_pending, {}
        for symbol, (snapshot, slot, run_id) in pending.items():
            if self.halt_gate is not None and not self.halt_gate.allow("O"):
                return
            self._observe_evidence_off(symbol, snapshot, slot, run_id)

    def _record_observe(self, symbol, run_id, outcome, error_type, elapsed_ms):
        """Non-economic: one WARNING event per failed observation and the per-symbol evidence_observe health state
        (DEGRADED after OBSERVE_DEGRADED_AFTER consecutive failures; a success resets it). Never changes trading."""
        with self.store.transaction():
            raw = self.store.get_state("evidence_observe")
            state = json.loads(raw) if raw else {}
            entry = state.get(symbol, {"consecutive_failures": 0, "state": "OK"})
            failures = 0 if outcome == "OK" else entry.get("consecutive_failures", 0) + 1
            state[symbol] = {"consecutive_failures": failures,
                             "state": "DEGRADED" if failures >= OBSERVE_DEGRADED_AFTER else "OK",
                             "last_outcome": outcome, "last_elapsed_ms": elapsed_ms}
            self.store.set_state("evidence_observe", json.dumps(state, sort_keys=True))
            if outcome != "OK":
                self.store._event(self.clock(), run_id, symbol, "market_evidence", outcome, "WARNING",
                                  {"error_type": error_type, "elapsed_ms": elapsed_ms,
                                   "consecutive_failures": failures})

    def _snapshot_catch_up_applies(self, symbol):
        # Owner F08/HIGH-8.1: replace only the OFF route for the two PAPER symbols.
        # Explicit ON scopes (DEC-8.14) and their Evidence Store policy remain unchanged.
        return not self.config.v2_position_catch_up and symbol in ("XAUUSD", "EURUSD")

    def _catch_up_positions(self, symbol, slot, key, store=None, observer=None, frame=None):
        """B2.3B: every committed closed 5m bar after the open position's durable watermark, oldest
        first, through the accepted B2.1 catch-up (guarded save per bar). Never a newest-bar fallback.
        Returns None, or the reason PAPER economics are blocked for this cycle.
        """
        from execution.position_catch_up import CatchUpEvidenceError, catch_up_position
        for _ in range(2):  # A STALE result resumes from the durable watermark once.
            try:
                result = catch_up_position(self.store if store is None else store,
                                           self.evidence if frame is None else None,
                                           account_id=self.config.account_id,
                                           symbol=symbol, as_of=slot, instrument=self.instruments.get(symbol),
                                           owner_key=key, **({} if observer is None else {"observer": observer}),
                                           **({} if frame is None else {"observed_bars": bars_from_frame(
                                               frame, symbol=symbol, timeframe="5m")}),
                                           **({} if self.halt_gate is None else {"halt_gate": self.halt_gate}))
            except (CatchUpEvidenceError, EvidenceError):
                return EVIDENCE_UNAVAILABLE
            if result.status != "STALE":
                return None
        return STALE_PAPER_STATE

    def _record_revisions(self, symbol, snapshot, run_id):
        from runtime import revision_review
        results = self._last_ingest or {}
        if not any(getattr(r, "revisions", ()) for r in results.values()):
            return
        committed = {(tf, bar.bar_start): {"open": bar.open, "high": bar.high, "low": bar.low, "close": bar.close}
                     for tf, result in results.items() if result.revisions
                     for bar in self.evidence.committed(symbol, tf) if bar.bar_start in result.revisions}
        from data.market_evidence import bars_from_frame
        anomaly_ids = {}  # P8.4F: identity = the evidence database's REVISION anomaly for the presented content
        for tf, result in results.items():
            if result.revisions and tf in snapshot:
                for bar in bars_from_frame(snapshot[tf], symbol=symbol, timeframe=tf):
                    if bar.bar_start in result.revisions:
                        row = self.evidence.store.db.execute(
                            "SELECT anomaly_id FROM evidence_anomalies WHERE kind='REVISION' AND symbol=? AND "
                            "timeframe=? AND bar_start=? AND json_extract(payload,'$.presented_digest')=?",
                            (symbol, tf, bar.bar_start, bar.digest)).fetchone()
                        if row is not None:
                            anomaly_ids[(tf, bar.bar_start)] = row[0]
        account, _, _ = self.store.load_paper(self.config.account_id)
        positions = [] if account is None else [p for p in account.open_positions.values() if p.symbol == symbol]
        records = revision_review.classify(symbol, snapshot, results, committed, positions, anomaly_ids,
                                           in_scope=self.config.catch_up_applies(symbol))
        revision_review.journal(self.store, records, at=self.clock(), run_id=run_id)

    def _committed_bar(self, symbol, start):
        """B2.3C: the committed 5m Evidence bar starting at ``start`` (the current cycle's bar) in the
        dict form ``process_next_bar`` takes, or None. Committed evidence is authoritative (decision 3);
        there is never a snapshot fallback."""
        try:
            bars = self.evidence.committed(symbol, "5m", after=start - timedelta(microseconds=1))
        except Exception:  # noqa: BLE001 - unreadable evidence fails closed
            return None
        bar = next((b for b in bars if b.start == start), None)
        if bar is None or bar.is_closed is not True:
            return None
        return {"symbol": bar.symbol, "timestamp": bar.start, "open": bar.open, "high": bar.high,
                "low": bar.low, "close": bar.close, "is_closed": True}

    def _gate_pending_orders(self, gate, symbol, slot, key, store=None, observer=None):
        """B2.3C: pending orders progress only through the accepted B2.2 ``gate_pending_orders`` (P1).
        A STALE result is retried once from fresh durable state. Returns None, or the reason PAPER
        economics are blocked for this cycle."""
        from execution.pending_order_gate import PendingGateEvidenceError, gate_pending_orders
        for _ in range(2):
            try:
                result = gate_pending_orders(self.store if store is None else store, self.evidence,
                                             account_id=self.config.account_id,
                                             symbol=symbol, as_of=slot, gate=gate,
                                             instrument=self.instruments.get(symbol), owner_key=key,
                                             **({"rr_policy": POLICY_V2_F3}
                                                if self.config.v2_planner_policy == "V2_F3" else {}),
                                             **({} if observer is None else {"observer": observer}),
                                             **({} if self.halt_gate is None else {"halt_gate": self.halt_gate}))
            except PendingGateEvidenceError:
                return EVIDENCE_UNAVAILABLE
            if result.status != "STALE":
                return None
        return STALE_PAPER_STATE

    def _duration_write(self, symbol, key, position_id, boundary, decide, store=None, kind="trade_duration"):
        """One guarded CAS write of the trade-duration rule on the still-open ``position_id``, revalidated inside the
        write: if another writer already moved that position past ``boundary`` (e.g. the Day-1 stop move), nothing is
        saved and the result is ``MOVED`` so the caller re-reads the position and its next boundary."""
        from execution import trade_duration as td

        def apply(fresh):
            position = fresh.account.open_positions.get(symbol)
            if position is None or position.position_id != position_id or position.status != "OPEN":
                return False, None
            if td.next_boundary(position) != boundary:
                return False, "MOVED"
            return decide(fresh, position)
        return self._guarded_paper_write(symbol, key, apply, store, kind)

    def _duration_evidence(self, symbol, snapshot):
        """The 5m bars the duration rule prices with, from the same source as SL/TP management: committed evidence
        when the evidence catch-up applies (authoritative; a provider revision never re-prices a decision), else the
        cycle's snapshot. Returns (MarketBars, None), or (None, reason) when evidence is unreadable."""
        if self.config.catch_up_applies(symbol) and not self._snapshot_catch_up_applies(symbol):
            try:
                return self._evidence_engine().committed(symbol, "5m"), None
            except Exception:  # noqa: BLE001 - unreadable evidence fails closed
                return None, EVIDENCE_UNAVAILABLE
        if "5m" not in snapshot:
            return None, None
        try:
            return bars_from_frame(snapshot["5m"], symbol=symbol, timeframe="5m"), None
        except EvidenceError:
            return (), None

    def _enforce_trade_duration(self, symbol, slot, key, snapshot, store=None, observer=None, closed=None):
        """DEC-HOLD-WEEK-1 trade-duration rule up to ``slot`` (execution.trade_duration): the week-rule boundary
        (Friday 16:45 NY / max trading days) and, when ON, the legacy Day-1 NY close.

        Before acting at a boundary, SL/TP management first runs up to that moment only (the same catch-up route as
        the cycle): an earlier stop/target wins, and a later bar can never stop out a position the rule had already
        closed. Returns None, or the reason PAPER economics are blocked for this cycle."""
        from execution import trade_duration as td
        for _ in range(3):  # optional Day-1 close, then the week boundary; one re-read after a MOVED write
            position = self._broker(symbol).account.open_positions.get(symbol)
            if position is None:
                return None
            boundary = td.next_boundary(position)
            if boundary > slot:
                return None
            if self._snapshot_catch_up_applies(symbol):
                blocked = self._catch_up_positions(symbol, boundary, key, store, observer, snapshot["5m"])
            elif self.config.catch_up_applies(symbol):
                blocked = self._catch_up_positions(symbol, boundary, key, store, observer)
            else:
                blocked = None  # legacy newest-bar route (no enabled PAPER symbol uses it)
            if blocked is not None:
                return blocked
            bars, blocked = self._duration_evidence(symbol, snapshot)
            if blocked is not None:
                return blocked
            bar = td.price_bar((b for b in bars or () if b.closed_at(slot)), position, boundary)
            if bar is None:
                LOG.warning("symbol=%s component=trade_duration event=TRADE_DURATION_NO_DATA boundary=%s",
                            symbol, utc(boundary))
                self._persist("O", lambda: self.store.event(self.clock(), position.run_id, symbol, "trade_duration",
                                                            "TRADE_DURATION_NO_DATA", "WARNING",
                                                            {"boundary_utc": utc(boundary)}))
                return None

            def decide(fresh, position, boundary=boundary, bar=bar):
                action, reason = td.boundary_decision(position, boundary, bar.close)
                details = {"boundary_utc": utc(boundary), "price": bar.close, "price_bar_start": utc(bar.start),
                           "unrealized_r": None if (r := td.unrealized_r(position, bar.close)) is None else str(r)}
                if action == "CLOSE":
                    fresh.close_market(symbol, bar.close, bar.end, exit_reason=reason, decision_run_id=position.run_id)
                    fresh._event(bar.end, position.run_id, symbol, position.position_id, "TRADE_DURATION_EXIT",
                                 {**details, "exit_reason": reason})
                    LOG.info("symbol=%s component=trade_duration event=POSITION_CLOSED reason=%s", symbol, reason)
                else:
                    td.move_stop_to_entry(position)
                    fresh._event(bar.end, position.run_id, symbol, position.position_id, td.STOP_MOVED_TO_ENTRY,
                                 {**details, "initial_stop": position.initial_stop, "stop": position.stop})
                    LOG.info("symbol=%s component=trade_duration event=STOP_MOVED_TO_ENTRY", symbol)
                return True, action
            fresh, action = self._duration_write(symbol, key, position.position_id, boundary, decide, store)
            if fresh is None:
                return STALE_PAPER_STATE
            if action == "CLOSE" and closed is not None:
                closed.append(symbol)
        return None

    @staticmethod
    def _due_orders(orders, symbol, slot):
        """[(order, boundary, reason)] of ``symbol``'s PENDING orders whose time-cancel boundary is at or before
        ``slot`` (execution.trade_duration.order_cancel_boundary)."""
        from execution import trade_duration as td
        due = []
        for order in orders.values():
            if order.symbol == symbol and order.status == "PENDING" and order.as_of is not None:
                boundary, reason = td.order_cancel_boundary(order)
                if boundary <= slot:
                    due.append((order, boundary, reason))
        return due

    def _cancel_due_orders(self, symbol, slot, key, store=None):
        """Pre-demo: cancel every PENDING order of ``symbol`` whose NY-close boundary (Friday 17:00 ET, or the Day-2
        close after submission) is at or before ``slot``. Runs before any fill evaluation of the slot, in one guarded
        CAS write (none when nothing is due). Returns (cancelled order ids, None), or ((), STALE_PAPER_STATE) when the
        write lost twice (nothing cancelled)."""
        if not self._due_orders(self._broker(symbol).orders, symbol, slot):
            return (), None

        def cancel(fresh):
            cancelled = []
            for order, boundary, reason in self._due_orders(fresh.orders, symbol, slot):
                order.status = "CANCELLED"
                fresh._event(boundary, order.run_id, symbol, order.order_id, "ORDER_CANCELLED",
                             {"reason": reason, "boundary_utc": utc(boundary)})
                LOG.info("symbol=%s component=trade_duration event=ORDER_CANCELLED order_id=%s reason=%s",
                         symbol, order.order_id, reason)
                cancelled.append(order.order_id)
            return bool(cancelled), tuple(cancelled)
        fresh, cancelled = self._guarded_paper_write(symbol, key, cancel, store, "order_time_cancel")
        return ((), STALE_PAPER_STATE) if fresh is None else (cancelled, None)

    def manage_trade_duration(self, at):
        """Out-of-session pass so the NY-close rule acts at 17:00 ET and the Day-2 structure exit at every 15m close,
        when no cycle runs. No slot claim and no run row: every write is the same guarded CAS save as in a cycle.
        Returns {symbol: outcome}."""
        from execution import trade_duration as td
        if self.broker_router is not None and not (self.halt_gate is not None and self.halt_gate.halted):
            try:  # Broker demo trades are managed even with paper disabled; never changes the paper results.
                self.broker_router.manage(at)
            except Exception as exc:  # noqa: BLE001
                LOG.warning("component=broker_demo event=MANAGE_FAILED error_type=%s", type(exc).__name__)
        if self.exness_session is not None and not (self.halt_gate is not None and self.halt_gate.halted):
            try:
                from execution.manual_close import drain_cuenta1_on_cycle
                drain_cuenta1_on_cycle(os.environ, self.exness_session, now=self._exness_manage_at(at))
            except Exception as exc:  # noqa: BLE001 - a close mailbox must not stop the paper pass
                LOG.warning("component=exness event=CUENTA1_DRAIN_FAILED error_type=%s", type(exc).__name__)
            try:
                # The scheduler passes the 15-minute boundary. The open M5 bar follows the real clock.
                self.exness_session.manage(self._exness_manage_at(at))
            except Exception as exc:  # noqa: BLE001
                LOG.warning("component=exness event=MANAGE_FAILED error_type=%s detail=%s", type(exc).__name__, _exness_detail(exc))
        results = {}
        if getattr(self, "_exness_selected", False) or not self.paper_enabled:
            return results
        slot = slot_at(at, self.config.cadence_minutes)
        account, orders, _ = self.store.load_paper(self.config.account_id)
        for symbol in self.config.enabled_symbols:
            if self.halt_gate is not None and self.halt_gate.halted:
                break
            if symbol_pause.is_paused(symbol):  # DEC-XAU-OFF-1: flatten instead of managing
                try:
                    outcome = self._close_paused(symbol, slot)
                except HaltRefused:
                    break
                if outcome is not None:
                    results[symbol] = outcome
                continue
            if self._due_orders(orders, symbol, slot):  # pending orders: Friday flatten / max hold (no data needed)
                try:
                    cancelled, blocked = self._cancel_due_orders(symbol, slot, None)
                    results[symbol] = blocked or ("ORDERS_CANCELLED" if cancelled else "CHECKED")
                except HaltRefused:
                    break
                except Exception as exc:  # noqa: BLE001 - retried at the next tick; a cycle also cancels
                    LOG.warning("symbol=%s component=trade_duration event=ORDER_CANCEL_FAILED error_type=%s",
                                symbol, type(exc).__name__)
                    results[symbol] = "ERROR"
            position = None if account is None else account.open_positions.get(symbol)
            if position is None or self.market_provider is None:
                continue
            if td.next_boundary(position) > slot:
                continue
            try:
                snapshot = self.market_provider.load_snapshot(symbol, slot)
                if self.config.catch_up_applies(symbol):
                    blocked = self._ingest_evidence(symbol, snapshot, slot)
                    if blocked is not None:
                        results[symbol] = blocked
                        continue
                results[symbol] = self._enforce_trade_duration(symbol, slot, None, snapshot) or "CHECKED"
            except HaltRefused:
                break
            except Exception as exc:  # noqa: BLE001 - retried at the next tick; a cycle also enforces the rule
                LOG.warning("symbol=%s component=trade_duration event=TRADE_DURATION_FAILED error_type=%s",
                            symbol, type(exc).__name__)
                results[symbol] = "ERROR"
        return results

    def _exness_manage_at(self, at):
        """Real clock when ``at`` is only the start of the current 15-minute slot.

        Outside London and New York the scheduler passes that boundary. From 02:00 to 03:00 ET the
        session combo would otherwise keep the M5 bar that opened on the boundary.
        """
        if not isinstance(at, datetime) or at.tzinfo is None or at.utcoffset() is None:
            return at
        try:
            now = self.clock()
        except Exception:  # noqa: BLE001
            return at
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
            return at
        try:
            same_slot = slot_at(now, self.config.cadence_minutes) == slot_at(at, self.config.cadence_minutes)
        except (TypeError, ValueError):
            return at
        if same_slot and now >= at:
            return now
        return at

    def refresh_exness_link(self, at):
        """Reescribe el enlace con las cotizaciones ya en memoria. No llama al broker."""
        session = getattr(self, "exness_session", None)
        broker = getattr(session, "broker", None)
        transport = getattr(broker, "_transport", None)
        quotes = getattr(transport, "quotes", None)
        if quotes is None or not hasattr(quotes, "fresh"):
            return None
        from execution.exness_brakes import touch_link
        from execution.exness_broker import _stale_seconds
        limit = _stale_seconds(getattr(broker, "_env", {}) or {})
        try:
            fresh = bool(limit) and quotes.fresh(at, limit) is True
        except Exception:  # noqa: BLE001
            return None
        store = getattr(getattr(broker, "_brakes", None), "_store", None)
        if store is None:
            return None
        touch_link(store, fresh=fresh, at=at)
        return fresh

    def refresh_chart_cache(self, at):
        """Publish the read-only chart cache. The poll already runs every few seconds; the cache itself waits 30 s.

        A missing session, or ``AI_FLOOR_CHART_CACHE=0``, does nothing. Orders, size and windows stay as they are.
        """
        session = getattr(self, "exness_session", None)
        refresh = getattr(session, "refresh_chart", None)
        if refresh is None:
            return None
        try:
            return refresh(at)
        except Exception as exc:  # noqa: BLE001
            LOG.warning("component=exness event=CHART_CACHE_FAILED error_type=%s detail=%s",
                        type(exc).__name__, _exness_detail(exc))
            return None

    def drain_cuenta1_manual_close(self, at):
        """One Account 1 mailbox row on every tick and every 5-second poll.

        Session hours and the London or fix entry window do not matter. The flag
        stays off unless it is exactly ``1``. A halted gate does not close.
        """
        if self.exness_session is None or (self.halt_gate is not None and self.halt_gate.halted):
            return None
        try:
            from execution.manual_close import drain_cuenta1_on_cycle
            return drain_cuenta1_on_cycle(os.environ, self.exness_session, now=self._exness_manage_at(at))
        except Exception as exc:  # noqa: BLE001 - the next tick or poll retries the mailbox
            LOG.warning("component=exness event=CUENTA1_DRAIN_FAILED error_type=%s", type(exc).__name__)
            return None

    def refresh_overnight_book(self, at):
        """One account read during 17:00–03:00 ET. The scheduler calls this only when the flag is exactly ``1``."""
        session = getattr(self, "exness_session", None)
        refresh = getattr(session, "refresh_account_desk", None) if session is not None else None
        if refresh is None:
            return None
        try:
            return refresh(at)
        except Exception as exc:  # noqa: BLE001
            LOG.warning("component=exness event=OVERNIGHT_BOOK_FAILED error_type=%s", type(exc).__name__)
            return None

    def pace_exness(self, at):
        """One session-combo ``manage`` during the live entry window, at most every 30 seconds.

        From 03:00 to 05:00 ET a claimed slot never reaches ``on_cycle`` again, and the 5-second
        operator poll used to skip Exness. Later polls share ``last_manage_at`` so they do not
        each read the account.
        """
        session = self.exness_session
        if session is None or (self.halt_gate is not None and self.halt_gate.halted):
            return None
        when = self._exness_manage_at(at)
        from execution.session_combo import entry_window
        if not entry_window(when):
            return None
        last = getattr(session, "last_manage_at", None)
        if isinstance(last, datetime) and getattr(last, "tzinfo", None) is not None and when.tzinfo is not None:
            gap = (when - last).total_seconds()
            if 0 <= gap < EXNESS_ENTRY_PACE_SECONDS:
                return None
        try:
            from execution.manual_close import drain_cuenta1_on_cycle
            drain_cuenta1_on_cycle(os.environ, session, now=when)
        except Exception as exc:  # noqa: BLE001
            LOG.warning("component=exness event=CUENTA1_DRAIN_FAILED error_type=%s", type(exc).__name__)
        try:
            session.last_manage_at = when
            return session.manage(when)
        except Exception as exc:  # noqa: BLE001
            LOG.warning("component=exness event=MANAGE_FAILED error_type=%s detail=%s", type(exc).__name__, _exness_detail(exc))
            return None

    def process_operator_requests(self, at):
        """Dashboard requests (Floor «Cerrar operación», emergency flatten, provider transition) between cycles.

        The provider step uses the router that already polls this mailbox. It never sends an order, including when
        the halt latch is set. An in-session tick inside an already claimed slot is DUPLICATE and never reaches
        ``router.on_cycle``. The same poll paces an Exness entry window without a request every 5 seconds.
        Never raises. Returns {client_id: outcome}."""
        self._consume_provider_transition(at)
        if self.halt_gate is not None and self.halt_gate.halted:
            return {}
        self.drain_cuenta1_manual_close(at)
        self.pace_exness(at)
        self.refresh_chart_cache(at)
        if self.broker_router is None:
            return {}
        try:
            return self.broker_router.process_operator_requests(at)
        except Exception as exc:  # noqa: BLE001
            LOG.warning("component=broker_demo event=OPERATOR_POLL_FAILED error_type=%s", type(exc).__name__)
            return {}

    def _consume_provider_transition(self, at):
        """One queued dashboard request, through the router that already owns the state mailbox. Never raises."""
        if self.broker_router is None:
            return
        try:
            self.broker_router.consume_provider_transition(self.store, self.config, os.environ, at)
        except Exception as exc:  # noqa: BLE001 - the next poll retries a still-queued request
            LOG.warning("component=provider_transition event=CONSUME_FAILED error_type=%s", type(exc).__name__)

    def close_paused_symbols(self, at):
        """DEC-XAU-OFF-1: flatten every paused enabled symbol in PAPER (simulated; never the broker router), called by
        the Scheduler at the start of each in-session tick (the manage pass does it out of session). Idempotent: a
        flat symbol does nothing. Returns {symbol: outcome} of the symbols acted on; never raises an Exception."""
        results = {}
        if not self.paper_enabled or getattr(self, "_exness_selected", False):
            return results
        slot = slot_at(at, self.config.cadence_minutes)
        for symbol in self.config.enabled_symbols:
            if not symbol_pause.is_paused(symbol):
                continue
            if self.halt_gate is not None and self.halt_gate.halted:
                break
            try:
                outcome = self._close_paused(symbol, slot)
            except HaltRefused:
                break
            if outcome is not None:
                results[symbol] = outcome
        return results

    def _close_paused(self, symbol, slot):
        """Cancel the paused ``symbol``'s PENDING orders and close its open PAPER position at the close of the latest
        closed 5m bar by ``slot`` (``close_market``, exit reason SYMBOL_PAUSED), each in one guarded CAS write. SL/TP
        management first runs up to the slot on the same catch-up route as the trade-duration rule, so an earlier
        stop/target wins. Returns None when already flat, else the outcome; a failure (no data, STALE, error) is
        logged and retried at the next tick. Only HaltRefused propagates."""
        from execution import trade_duration as td
        reason = symbol_pause.EXIT_REASON
        try:
            broker = self._broker(symbol)
            outcome = None
            if any(o.symbol == symbol and o.status == "PENDING" for o in broker.orders.values()):
                def cancel(fresh):
                    cancelled = []
                    for order in fresh.orders.values():
                        if order.symbol == symbol and order.status == "PENDING":
                            order.status = "CANCELLED"
                            fresh._event(slot, order.run_id, symbol, order.order_id, "ORDER_CANCELLED",
                                         {"reason": reason})
                            LOG.info("symbol=%s component=symbol_pause event=ORDER_CANCELLED order_id=%s reason=%s",
                                     symbol, order.order_id, reason)
                            cancelled.append(order.order_id)
                    return bool(cancelled), tuple(cancelled)
                if self._guarded_paper_write(symbol, None, cancel, None, "symbol_pause_cancel")[0] is None:
                    return STALE_PAPER_STATE
                outcome = "ORDERS_CANCELLED"
            if broker.account.open_positions.get(symbol) is None:
                return outcome
            if self.market_provider is None:
                LOG.warning("symbol=%s component=symbol_pause event=PAUSED_CLOSE_NO_DATA reason=no_provider", symbol)
                return "NO_DATA"
            snapshot = self.market_provider.load_snapshot(symbol, slot)
            if self.config.catch_up_applies(symbol):
                blocked = self._ingest_evidence(symbol, snapshot, slot)
                if blocked is not None:
                    return blocked
            if self._snapshot_catch_up_applies(symbol):
                blocked = self._catch_up_positions(symbol, slot, None, frame=snapshot["5m"])
            elif self.config.catch_up_applies(symbol):
                blocked = self._catch_up_positions(symbol, slot, None)
            else:
                blocked = None  # legacy newest-bar route (no enabled PAPER symbol uses it)
            if blocked is not None:
                return blocked
            position = self._broker(symbol).account.open_positions.get(symbol)
            if position is None:
                return "CLOSED_BY_MANAGEMENT"  # SL/TP up to the slot closed it first
            bars, blocked = self._duration_evidence(symbol, snapshot)
            if blocked is not None:
                return blocked
            bar = td.price_bar((b for b in bars or () if b.closed_at(slot)), position, slot)
            if bar is None:
                LOG.warning("symbol=%s component=symbol_pause event=PAUSED_CLOSE_NO_DATA slot=%s", symbol, utc(slot))
                return "NO_DATA"

            def close(fresh):
                current = fresh.account.open_positions.get(symbol)
                if current is None or current.position_id != position.position_id or current.status != "OPEN":
                    return False, None
                watermark = getattr(current, "last_processed_at", None)
                try:  # never close on a bar older than the durable valuation watermark (Codex P2): retry next tick
                    stale = watermark is not None and (parse_utc(watermark) if isinstance(watermark, str)
                                                       else watermark) > bar.end
                except (TypeError, ValueError):
                    stale = True
                if stale:
                    LOG.warning("symbol=%s component=symbol_pause event=PAUSED_CLOSE_STALE_BAR", symbol)
                    return False, "STALE_BAR"
                fresh.close_market(symbol, bar.close, bar.end, exit_reason=reason, decision_run_id=current.run_id)
                fresh._event(bar.end, current.run_id, symbol, current.position_id, "SYMBOL_PAUSED_EXIT",
                             {"exit_reason": reason, "price": bar.close, "price_bar_start": utc(bar.start),
                              "decision": "DEC-XAU-OFF-1"})
                LOG.info("symbol=%s component=symbol_pause event=POSITION_CLOSED reason=%s", symbol, reason)
                return True, "POSITION_CLOSED"
            fresh, action = self._guarded_paper_write(symbol, None, close, None, "symbol_pause_close")
            return STALE_PAPER_STATE if fresh is None else (action or outcome)
        except HaltRefused:
            raise
        except Exception as exc:  # noqa: BLE001 - retried at the next tick
            LOG.warning("symbol=%s component=symbol_pause event=PAUSED_CLOSE_FAILED error_type=%s",
                        symbol, type(exc).__name__)
            return "ERROR"

    def _macro_review_matters(self, ai, deterministic, symbol):
        """Macro AI review NO_DATA in a cycle where it gates something: a PLAN_READY plan or a pending order."""
        if ai.ai_macro is None or ai.ai_macro.status != "NO_DATA":
            return False
        if deterministic.final_status == "PLAN_READY":
            return True
        _, orders, _ = self.store.load_paper(self.config.account_id)
        return any(o.symbol == symbol and o.status == "PENDING" for o in orders.values())

    def _note_ai_review_health(self, run_id, symbol, payload):
        """Journal AI_REVIEW_UNHEALTHY (``payload``) or a recovery (None). Alerts are sent on transitions only
        (``notify``), so a long macro outage alerts once and its recovery once. Observability: never a decision."""
        state_key = f"ai_review_health:{symbol}"

        def write():
            with self.store.transaction():
                previous = self.store.get_state(state_key)
                if payload is not None:
                    self.store._event(self.clock(), run_id, symbol, "ai", AI_REVIEW_UNHEALTHY, "WARNING",
                                      {**payload, "notify": previous != "UNHEALTHY"})
                    if previous != "UNHEALTHY":
                        self.store.set_state(state_key, "UNHEALTHY")
                elif previous == "UNHEALTHY":
                    self.store._event(self.clock(), run_id, symbol, "ai", "AI_REVIEW_RECOVERED", "INFO",
                                      {"reason": "AI_REVIEW_RECOVERED: macro", "agent": "macro_ai"})
                    self.store.set_state(state_key, "OK")
        self._audit_safely(write, run_id, symbol)

    def _retry_macro_review(self, deterministic, ai, audit, ai_provider, floor_once, symbol, run_id):
        """Macro AI review NO_DATA: clear reason, alert, and ONE retry in the same cycle. The deterministic floor is
        rerun (it re-reads the macro provider; everything else is deterministic on the same snapshot) and the AI
        floor is rerun only if the macro evidence is now usable. Still NO_DATA => the cycle cannot trade.
        Returns (deterministic, ai, audit, still_unhealthy)."""
        LOG.warning("run_id=%s symbol=%s component=ai event=%s macro=NO_DATA attempt=1 action=RETRY",
                    run_id, symbol, AI_REVIEW_UNHEALTHY)
        self._note_ai_review_health(run_id, symbol, {"reason": MACRO_NO_DATA_REASON, "agent": "macro_ai",
                                                     "status": "NO_DATA", "attempt": 1, "action": "RETRY",
                                                     "final_status": ai.final_status})
        from runtime.paper_contracts import apply_paper_quantity_increment
        retried = apply_paper_quantity_increment(floor_once(), self.instruments.get(symbol))
        macro = retried.macro_news_report
        if macro is not None and macro.status in {"OK", "PARTIAL"} and macro.evidence and any(
                macro.evidence[0].get(k) for k in ("macro_events", "news_items")):
            retry_audit = AuditLog()
            retried_ai = run_ai(retried, ai_provider, retry_audit)
            if retried_ai.ai_macro is not None and retried_ai.ai_macro.status in {"OK", "PARTIAL"}:
                LOG.info("run_id=%s symbol=%s component=ai event=AI_REVIEW_RETRY outcome=RECOVERED", run_id, symbol)
                self._note_ai_review_health(run_id, symbol, None)
                return retried, retried_ai, retry_audit, False
            deterministic, ai, audit = retried, retried_ai, retry_audit
        LOG.warning("run_id=%s symbol=%s component=ai event=%s macro=NO_DATA attempt=2 action=NO_TRADE",
                    run_id, symbol, AI_REVIEW_UNHEALTHY)
        self._note_ai_review_health(run_id, symbol, {"reason": MACRO_NO_DATA_REASON, "agent": "macro_ai",
                                                     "status": "NO_DATA", "attempt": 2, "action": "NO_TRADE",
                                                     "final_status": ai.final_status})
        return deterministic, ai, audit, True

    def _record_ai_health(self, events, run_id, symbol):
        """Observability only: journal provider health transitions; alerts only if an alerts object was supplied."""
        for event in events:
            self.store.event(self.clock(), run_id, symbol, "ai_provider_health", "AI_" + event["event"],
                             "WARNING" if event["event"] != "PROVIDER_RECOVERED" else "INFO", event)
        if self.ai_alerts is not None:
            self.ai_alerts.process(events, symbol=symbol)

    def _record_ai_calls(self, audit, ai, deterministic, symbol, key):
        from ai.call_audit import build_records, evaluate_soft_budget, persist
        records = build_records(audit.entries, run_id=ai.run_id, symbol=symbol,
                                setup_id=audit_setup_id(deterministic.setup_assessment), pricing=self.ai_pricing)
        at = self.clock()
        persist(self.store, records, at=at, owner_key=key, symbol=symbol)
        evaluate_soft_budget(self.store, records, self.ai_soft_budget, at=at)

    def _snapshot(self, vm):
        plan = None if vm.plan is None else {k: getattr(vm.plan, k) for k in
            ("entry", "stop", "target", "risk_reward", "side", "invalidation")}
        risk = None if vm.risk_decision is None else {k: getattr(vm.risk_decision, k) for k in
            ("status", "reason", "equity_at_decision", "risk_fraction", "quantity", "capital_at_risk")}
        body = {"schema_version": "1.0", "run_id": vm.run_id, "symbol": vm.symbol,
                "as_of": utc(vm.as_of) if vm.as_of else None, "state": vm.state,
                "setup_status": vm.setup_status, "setup_side": vm.setup_side,
                "setup_evidence": vm.setup_evidence, "setup_invalidation": vm.setup_invalidation,
                "risk_status": vm.risk_status, "plan": plan, "risk_decision": risk,
                "warnings": vm.warnings, "facts": vm.facts,
                "interpretation": vm.interpretation, "freshness": vm.freshness,
                "agents": [vars(a) for a in vm.agents], "prompt_versions": vm.prompt_versions}
        return self._with_desk(body)

    def _status_snapshot(self, symbol, slot, state, warning, run_id=None):
        return self._with_desk({"schema_version": "1.0", "run_id": run_id, "symbol": symbol, "as_of": utc(slot),
                "state": state, "setup_status": "NO_SETUP", "setup_side": None,
                "setup_evidence": [], "setup_invalidation": None, "risk_status": "NOT CALLED",
                "warnings": [warning], "facts": [f"{symbol}: {state}", "Risk Engine: NOT CALLED"],
                "interpretation": [], "freshness": state, "agents": [], "prompt_versions": []})

    def _with_desk(self, payload):
        session = self.exness_session
        desk = getattr(session, "desk", None) if session is not None else None
        if not isinstance(desk, dict):
            return payload
        prior = None
        try:
            prior = self.store.load_snapshot(payload.get("symbol"))
        except Exception:  # noqa: BLE001 - a missing store leaves the curve at this cycle's point
            prior = None
        from execution.exness_desk import attach_desk
        return attach_desk(payload, desk, prior)

    # -- V2 P3 REX (flag v2_rex, OFF by default): evidence only; every helper is a no-op when ``rex`` is None ------
    def _new_rex(self, run_id, key, symbol, slot):
        if not self.config.v2_rex:
            return None
        try:
            from execution.pending_order_gate import BLOCKING_FINAL_STATUSES
            from runtime.rex import RexRecorder, code_sha, rule_identity
            identity = {"rule_identity": rule_identity(
                            extra_files=("execution/pending_order_gate.py",),
                            extra_constants={"gate_blocking_final_statuses": sorted(BLOCKING_FINAL_STATUSES)}),
                        "code_sha": code_sha(), "config_fingerprint": self.config.fingerprint(),
                        "enabled_symbols": list(self.config.enabled_symbols), "sessions": list(self.config.sessions),
                        "cadence_minutes": self.config.cadence_minutes, "max_age_seconds": self.config.max_age_seconds,
                        "v2_position_catch_up": self.config.v2_position_catch_up,
                        "catch_up_scope": list(self.config.v2_position_catch_up_symbols),
                        "catch_up_applies": self.config.catch_up_applies(symbol),
                        "snapshot_catch_up_applies": self._snapshot_catch_up_applies(symbol),
                        "v2_ai_resilience": self.config.v2_ai_resilience, "paper_enabled": self.paper_enabled,
                        "diagnostic_outside_session": self.diagnostic_outside_session,
                        "broker_rr_policy": (POLICY_V2_F3 if self.config.v2_planner_policy == "V2_F3" else None),
                        "risk_config": dict(self.risk_config or {}),
                        "instrument": self.instruments.get(symbol), "account_id": self.config.account_id}
            recorder = RexRecorder(self.store, account_id=self.config.account_id, run_id=run_id, slot_key=key,
                                   symbol=symbol, slot=slot, identity=identity)
            recorder.halt_gate = self.halt_gate
            return recorder
        except Exception as exc:  # noqa: BLE001 - no REX for this run (the chain verifier reports it uncovered)
            LOG.warning("run_id=%s symbol=%s component=rex event=REX_UNAVAILABLE error_type=%s",
                        run_id, symbol, type(exc).__name__)
            return None

    @staticmethod
    def _rex_note(rex, stage, build):
        """Record stage evidence built by ``build()``; never raises and never runs when REX is OFF."""
        if rex is None:
            return
        try:
            rex.stage(stage, build())
        except Exception as exc:  # noqa: BLE001 - defence in depth: REX never changes the cycle
            try:
                rex.fail(f"stage:{stage}", exc)
            except Exception:  # noqa: BLE001
                LOG.warning("component=rex event=REX_FAILURE_NOT_RECORDED stage=%s", stage)

    @staticmethod
    def _rex_context(rex, stage, build):
        if rex is None:
            return
        try:
            rex.context(stage, build())
        except Exception as exc:  # noqa: BLE001 - defence in depth: REX never changes the cycle
            try:
                rex.fail(f"context:{stage}", exc)
                rex.context(stage, {"context_build_failed": True})
            except Exception:  # noqa: BLE001
                LOG.warning("component=rex event=REX_FAILURE_NOT_RECORDED stage=%s", stage)

    def _rex_floor(self, report, symbol, equity):
        setup = report.setup_assessment
        return {"equity": equity, "final_status": report.final_status, "warnings": list(report.warnings),
                "setup": None if setup is None else {"status": setup.status, "side": setup.side,
                                                     "warnings": list(setup.warnings)},
                "trade_plan": report.trade_plan, "risk_decision": report.risk_decision,
                "target_decision": report.target_decision, "risk_config": dict(self.risk_config or {}),
                "instrument": self.instruments.get(symbol)}

    @staticmethod
    def _rex_ai(ai, audit):
        def identity(response):
            return None if response is None else {
                "schema_version": response.schema_version, "run_id": response.run_id, "symbol": response.symbol,
                "as_of": response.as_of, "agent_name": response.agent_name, "status": response.status,
                "recommendation": response.recommendation, "bias": response.bias, "confidence": response.confidence,
                "warnings": list(response.warnings)}
        return {"responses": {"ai_structure": ai.ai_structure, "ai_liquidity": ai.ai_liquidity, "ai_macro": ai.ai_macro,
                              "ai_setup_review": ai.ai_setup_review, "ai_trade_review": ai.ai_trade_review},
                "final_status": ai.final_status, "warnings": list(ai.warnings),
                "trade_plan_present": ai.trade_plan is not None, "risk_decision": ai.risk_decision,
                "audit": [{"run_id": e.get("run_id"), "agent": e.get("agent"), "prompt_version": e.get("prompt_version"),
                           "evidence_ids": list(e.get("evidence_ids") or ()), "validation": e.get("validation"),
                           "outcome": e.get("outcome"), "evidence_fingerprint": e.get("evidence_fingerprint"),
                           "called": (e.get("call") or {}).get("called"), "response": identity(e.get("response"))}
                          for e in audit.entries]}

    def run_cycle(self, symbol, scheduled_at):
        rex_holder = []  # V2 P3: the run's REX recorder, created only after the claim (flag ON)
        cycle_context = {}
        try:
            returned = self._run_cycle(symbol, scheduled_at, rex_holder, cycle_context)
            off_observe = cycle_context.pop("_off_observe", None)
            h1_bars = cycle_context.pop("_h1_bars", None)  # not part of the recorded cycle (no candle payload)
            ema_m15 = cycle_context.pop("_ema_m15", None)
            ema_h1 = cycle_context.pop("_ema_h1", None)
            if off_observe is not None:  # the newest per symbol only: a missed flush never accumulates snapshots
                self._off_observe_pending[symbol] = (*off_observe, cycle_context.get("run_id"))
            if cycle_context and returned not in {"DUPLICATE", "HALT_REFUSED"}:
                def record_cycle():
                    from runtime.cycle_records import record
                    record(self.config.db_path, cycle_context, returned, paper_enabled=self.paper_enabled)
                self._audit_safely(record_cycle, cycle_context["run_id"], symbol)
            router = self.broker_router
            if (router is not None and cycle_context and returned not in {"DUPLICATE", "HALT_REFUSED"}
                    and not (self.halt_gate is not None and self.halt_gate.halted)):
                def call_router():
                    try:
                        router.sync_transition_fence(self.store)
                    except Exception as exc:  # noqa: BLE001 - a failed sync leaves the previous fence in place
                        LOG.warning("component=provider_transition event=FENCE_SYNC_FAILED error_type=%s",
                                    type(exc).__name__)
                    if _ema_cross_enabled(router):
                        return router.on_cycle(cycle_context, returned, self.clock(), h1_bars=h1_bars,
                                               m15_bars=ema_m15, h1_closes=ema_h1)
                    return router.on_cycle(cycle_context, returned, self.clock(), h1_bars=h1_bars)
                self._audit_safely(call_router, cycle_context.get("run_id"), symbol)  # never raises, never changes `returned`
            session = self.exness_session
            if (session is not None and cycle_context and returned not in {"DUPLICATE", "HALT_REFUSED"}
                    and not (self.halt_gate is not None and self.halt_gate.halted)):
                def call_exness():
                    return session.on_cycle(cycle_context, returned, self.clock(), h1_bars=h1_bars,
                                            m15_bars=ema_m15, h1_closes=ema_h1)
                self._audit_safely(call_exness, cycle_context.get("run_id"), symbol)  # never raises, never changes `returned`
            if rex_holder and rex_holder[0] is not None:
                try:
                    rex_holder[0].finish(returned)
                except Exception as exc:  # noqa: BLE001 - REX never changes the cycle result
                    LOG.warning("component=rex event=REX_FINISH_FAILED error_type=%s", type(exc).__name__)
        finally:
            if self.halt_gate is not None:
                self.halt_gate.active_run = None  # V2 P4a: no run in flight any more (R evidence closes with it)
        return returned

    def _drawdown_basis(self):
        """Router's OANDA demo drawdown basis; a failing router yields an error basis (fail closed), never raises."""
        try:
            return self.broker_router.drawdown_basis()
        except Exception as exc:  # noqa: BLE001
            return {"source": "OANDA_DEMO", "error": f"basis_failed:{type(exc).__name__}"}

    def _run_cycle(self, symbol, scheduled_at, rex_holder, cycle_context):
        if symbol not in MARKETS:
            raise ValueError("unsupported operational symbol")
        if symbol not in self.config.enabled_symbols:
            raise ValueError("symbol disabled by configuration")
        if symbol_pause.is_paused(symbol):  # DEC-XAU-OFF-1: no claim, no run, no AI call, nothing persisted
            symbol_pause.log_paused_once(symbol)
            return "SYMBOL_PAUSED"
        slot = slot_at(scheduled_at, self.config.cadence_minutes)
        key = slot_key(symbol, slot, self.config.cadence_minutes)
        run_id = str(uuid.uuid5(uuid.NAMESPACE_URL, key))
        if self.halt_gate is not None and self.halt_gate.halted:
            return "HALT_REFUSED"  # V2 P4a: no new claim (no run, no write) once T_h happened
        if not self.store.claim_slot(key, symbol, slot, self.clock(), run_id=run_id):
            return "DUPLICATE"
        if self.halt_gate is not None:
            self.halt_gate.active_run = run_id  # V2 P4a: the only run whose REX evidence R may record after T_h
        rex = self._new_rex(run_id, key, symbol, slot)
        rex_store = None
        if rex is not None:
            try:
                from runtime.rex import RexStore
                rex_store = RexStore(self.store, rex)
            except Exception as exc:  # noqa: BLE001 - no REX for this run (reported uncovered by the verifier)
                LOG.warning("component=rex event=REX_UNAVAILABLE error_type=%s", type(exc).__name__)
                rex = None
        rex_holder.append(rex)
        stage = "startup"
        try:
            account_for_metadata, _, _ = self.store.load_paper(self.config.account_id)
            commit = os.environ.get("AI_FLOOR_GIT_COMMIT")
            if commit is not None and not re.fullmatch(r"[0-9a-fA-F]{7,40}", commit):
                raise ValueError("invalid AI_FLOOR_GIT_COMMIT")
            starting_equity = (account_for_metadata.starting_equity if account_for_metadata is not None
                               else self.config.starting_equity)
            self._persist("L", lambda: self.store.save_run_metadata(
                key, self.config.fingerprint(), starting_equity, git_commit=commit))
            session_clock = None  # V2 P3: the same single clock() call as before, kept for REX evidence
            if (not self.diagnostic_outside_session and
                    (not set(session_names(slot)) & set(self.config.sessions) or
                     not set(session_names((session_clock := self.clock()))) & set(self.config.sessions))):
                self._rex_note(rex, "EXIT_SESSION", lambda: {
                    "slot": slot, "session_clock": session_clock, "sessions": list(self.config.sessions),
                    "slot_sessions": list(session_names(slot)),
                    "clock_sessions": None if session_clock is None else list(session_names(session_clock))})
                self._persist("O", lambda: self.store.event(self.clock(), run_id, symbol, "scheduler", "SESSION_SKIPPED"))
                self._persist("L", lambda: self.store.finish(key, self.clock(), "COMPLETED", "NO_DATA"))
                cycle_context["session"] = "FAILED"
                return "SESSION_SKIPPED"
            cycle_context["session"] = "PASSED"
            if not set(session_names(slot)) & set(self.config.sessions):
                self._persist("O", lambda: self.store.event(self.clock(), run_id, symbol, "scheduler",
                                                            "DIAGNOSTIC_OUTSIDE_SESSION", "INFO"))
            if getattr(self, "_exness_selected", False):
                # Exness orders come from session.manage. This cycle does not load Twelve Data,
                # the PAPER floor, or macro news, so PROVIDER_FAILURE source=macro_news cannot fire.
                self._persist("O", lambda: self.store.save_snapshot(
                    symbol, self._status_snapshot(symbol, slot, "CURRENT", "exness_cycle", run_id)))
                if not self._persist("L", lambda: self.store.finish(key, self.clock(), "COMPLETED", "EXNESS")):
                    return "ERROR"
                return "EXNESS"
            if self.market_provider is None:
                self._rex_note(rex, "EXIT_NO_PROVIDER", lambda: {"market_provider_configured": False})
                self._persist("O", lambda: self.store.event(self.clock(), run_id, symbol, "market_data",
                                                            "DATA_UNAVAILABLE", "WARNING"))
                self._persist("O", lambda: self.store.save_snapshot(symbol, self._status_snapshot(
                    symbol, slot, "NO_DATA", "provider_not_configured", run_id)))
                self._persist("L", lambda: self.store.finish(key, self.clock(), "COMPLETED", "NO_DATA"))
                return "NO_DATA"
            stage = "market_data"
            try:
                snapshot = self.market_provider.load_snapshot(symbol, slot)
            except Exception as provider_error:
                from data.massive_provider import MassiveProviderError
                from data.twelve_data_provider import TwelveDataProviderError
                if not isinstance(provider_error, (MassiveProviderError, TwelveDataProviderError)):
                    raise
                provider_state = provider_error.kind
                self._rex_note(rex, "EXIT_PROVIDER_ERROR", lambda: {"provider_state": provider_state})
                self._persist("O", lambda: self._set_states((("market_data_provider", provider_state),)))
                self._persist("O", lambda: self.store.event(self.clock(), run_id, symbol, "market_data",
                                                            provider_state, "WARNING"))
                self._persist("O", lambda: self.store.save_snapshot(symbol, self._status_snapshot(
                    symbol, slot, "NO_DATA", provider_state, run_id)))
                self._persist("L", lambda: self.store.finish(key, self.clock(), "COMPLETED", "NO_DATA"))
                return "NO_DATA"
            if self.config.candle_cache_path is not None:  # pre-demo: alert charts; best effort, never a decision
                from runtime import candle_cache
                self._audit_safely(lambda: candle_cache.record(self.config.candle_cache_path, symbol,
                                                               snapshot.get("5m"), slot), run_id, symbol)
            paper_blocked = None  # B2.3B: reason PAPER economics are blocked this cycle (in-scope symbols only).
            if self.config.v2_position_catch_up:
                self._last_ingest = None
                if self.config.catch_up_applies(symbol):
                    paper_blocked = self._persist("O", lambda: self._ingest_evidence(symbol, snapshot, slot))
                else:  # P1-B: outside the scope, evidence is observe-only and never blocks the legacy path
                    self._persist("O", lambda: self._observe_evidence(symbol, snapshot, slot, run_id))
                if paper_blocked is None and self._last_ingest is not None:
                    # V2 P8.4 R4: REVISION visibility; observability only, never a decision
                    self._audit_safely(lambda: self._record_revisions(symbol, snapshot, run_id), run_id, symbol)
            elif self.config.market_evidence_path is not None:
                # Phase 13 evidence preparation: with catch-up OFF, every enabled symbol's snapshot is committed
                # observe-only (all closed bars, so an in-session cycle back-fills the off-session window) by
                # flush_evidence_observations after the tick. Never a decision input, never a trading-DB write.
                cycle_context["_off_observe"] = (snapshot, slot)
            self._rex_note(rex, "ST1", lambda: {"v2_position_catch_up": self.config.v2_position_catch_up,
                                                "catch_up_applies": self.config.catch_up_applies(symbol),
                                                "paper_blocked": paper_blocked})
            fresh, data_state, last_bar = fresh_snapshot(snapshot, symbol, slot, self.config.max_age_seconds)
            if fresh:
                # The slot bounds evidence; wall time bounds execution freshness.
                fresh, data_state, last_bar = fresh_snapshot(snapshot, symbol, self.clock(), self.config.max_age_seconds)
            if getattr(self.market_provider, "health_by_asset", {}).get(
                {"XAUUSD": "METAL", "EURUSD": "FOREX", "NAS100": "INDEX"}[symbol]
            ) == "STALE":
                fresh, data_state = False, "STALE_DATA"
            self._rex_note(rex, "DATA", lambda: {"fresh": fresh, "data_state": data_state})
            self._persist("O", lambda: self._set_states((("market_data_provider", "CURRENT" if fresh else data_state),)))
            self._persist("O", lambda: self.store.event(self.clock(), run_id, symbol, "market_data", "DATA_CHECK",
                                                        "INFO" if fresh else "WARNING", {"state": data_state}))
            # Passive SYSTEM HEALTH hook (V2 Phase 1): observes the already-decided verdict; never raises.
            health_hooks.emit("market_data_observed", symbol=symbol, slot=slot, snapshot=snapshot,
                              data_state=data_state, provider_mode=self.config.market_provider_mode)
            if not fresh:
                self._rex_note(rex, "EXIT_DATA", lambda: {"data_state": data_state})
                self._persist("O", lambda: self.store.event(
                    self.clock(), run_id, symbol, "market_data",
                    "DATA_STALE" if data_state == "STALE_DATA" else "DATA_UNAVAILABLE", "WARNING"))
                self._persist("O", lambda: self.store.save_snapshot(symbol, self._status_snapshot(
                    symbol, slot, data_state, "freshness_gate_blocked", run_id)))
                self._persist("L", lambda: self.store.finish(key, self.clock(), "COMPLETED", data_state))
                return data_state
            if not self.store.owns_slot(key, symbol):
                raise RuntimeError("slot ownership lost")
            # A previously authorized paper order may progress only after this
            # cycle's AI review is available and no provider failure is present.
            bar = {"symbol": symbol, "timestamp": snapshot["5m"].index.max().to_pydatetime(),
                   "open": float(last_bar["Open"]), "high": float(last_bar["High"]),
                   "low": float(last_bar["Low"]), "close": float(last_bar["Close"]), "is_closed": True}

            if getattr(self, "_exness_selected", False):
                # Live Exness orders come from session.manage / on_cycle. This branch does not load the PAPER
                # broker, the quantity adapter, or pending-order catch-up. The desk snapshot still uses the book
                # already on the session.
                self._persist("O", lambda: self.store.save_snapshot(
                    symbol, self._status_snapshot(symbol, slot, "CURRENT", "exness_cycle", run_id)))
                if not self._persist("L", lambda: self.store.finish(key, self.clock(), "COMPLETED", "EXNESS")):
                    return "ERROR"
                return "EXNESS"

            duration_closed = []  # Pre-demo trade-duration rule up to this slot (NY closes, Day-2 structure exit)
            if self.paper_enabled and paper_blocked is None:
                paper_blocked = self._enforce_trade_duration(symbol, slot, key, snapshot, rex_store,
                                                             None if rex is None else rex.observer, duration_closed)
            if self.paper_enabled and paper_blocked is None:  # pending orders past their Friday / Day-2 NY close
                paper_blocked = self._cancel_due_orders(symbol, slot, key, rex_store)[1]

            def manage_positions(fresh):
                had_open = bool(fresh.account.open_positions)
                self._rex_note(rex, "ST2L_INPUT", lambda: {"had_open": had_open, "paper_enabled": self.paper_enabled,
                                                           "open_positions": list(fresh.account.open_positions)})
                if self.paper_enabled:
                    TradeManager(fresh.account, fresh).process_bar(bar)
                return self.paper_enabled and (had_open or bool(fresh.journal)), None
            if self._snapshot_catch_up_applies(symbol):
                if self.paper_enabled:
                    catch_up_blocked = self._catch_up_positions(
                        symbol, slot, key, rex_store, None if rex is None else rex.observer, snapshot["5m"])
                    # Position management cannot clear an earlier duration/cancellation failure.
                    if paper_blocked is None:
                        paper_blocked = catch_up_blocked
                if paper_blocked is not None:
                    self._persist("O", lambda: self.store.event(self.clock(), run_id, symbol, "market_data",
                                                                paper_blocked, "ERROR"))
                broker = self._broker(symbol)
            elif not self.config.catch_up_applies(symbol):  # P1-B: explicit ON scope exclusions stay legacy
                self._rex_context(rex, "ST2L", lambda: {"bar": bar, "paper_enabled": self.paper_enabled})
                broker, _ = self._guarded_paper_write(symbol, key, manage_positions, rex_store, "management")
                if broker is None:
                    raise RuntimeError("stale paper state")  # Fail closed: nothing of this cycle written.
            else:  # B2.3B replaces the newest-bar TradeManager step; it never falls back to it.
                if self.paper_enabled and paper_blocked is None:
                    paper_blocked = self._catch_up_positions(symbol, slot, key, rex_store,
                                                             None if rex is None else rex.observer)
                if paper_blocked is not None:
                    self._persist("O", lambda: self.store.event(self.clock(), run_id, symbol, "market_evidence",
                                                                paper_blocked, "ERROR"))
                broker = self._broker(symbol)
            decision_equity = broker.account.equity
            self._rex_note(rex, "ST3", lambda: {
                "path": ("SNAPSHOT_CATCH_UP" if self._snapshot_catch_up_applies(symbol) else
                         "CATCH_UP" if self.config.catch_up_applies(symbol) else "LEGACY"),
                "paper_blocked": paper_blocked, "decision_equity": decision_equity,
                "account": {k: getattr(broker.account, k) for k in ("starting_equity", "cash", "equity",
                                                                    "realized_pnl", "unrealized_pnl")},
                "open_positions": list(broker.account.open_positions),
                "pending_on_symbol": [o.order_id for o in broker.orders.values()
                                      if o.symbol == symbol and o.status == "PENDING"]})
            stage = "deterministic"
            def floor_once():  # the single deterministic floor call site (also used by the macro retry)
                return run_floor(snapshot, slot, symbol, self.macro_provider,
                                 self.instruments.get(symbol), self.risk_config,
                                 equity=decision_equity, run_id=run_id,
                                 **({"planner_policy": POLICY_V2_F3}
                                    if self.config.v2_planner_policy == "V2_F3" else {}))
            deterministic = floor_once()
            self._rex_note(rex, "ST4", lambda: self._rex_floor(deterministic, symbol, decision_equity))
            from runtime.paper_contracts import apply_paper_quantity_increment
            deterministic = apply_paper_quantity_increment(deterministic, self.instruments.get(symbol))
            self._rex_note(rex, "F1B", lambda: {
                "final_status": deterministic.final_status, "risk_decision": deterministic.risk_decision,
                "warnings": list(deterministic.warnings),
                "quantity_increment": getattr(self.instruments.get(symbol), "quantity_increment", None)})
            self._persist("O", lambda: self._set_states(
                (("macro_provider", getattr(self.macro_provider, "health", "NOT CONFIGURED")),)))
            macro_report = deterministic.macro_news_report
            if macro_report and macro_report.status == "ERROR":
                self._persist("O", lambda: self.store.event(self.clock(), run_id, symbol, "macro_news",
                                                            "PROVIDER_FAILURE", "ERROR",
                                                            {"provider": self.config.macro_provider_mode}))
                LOG.warning("run_id=%s symbol=%s component=runtime event=PROVIDER_FAILURE source=macro_news %s",
                            run_id, symbol, provider_failure_fields({"provider": self.config.macro_provider_mode}))
            if (self.config.macro_provider_mode in {"finnhub", "official_hybrid", "fxmacrodata"} and macro_report and
                    macro_report.status in {"OK", "PARTIAL"} and macro_report.evidence):
                self._audit_safely(lambda: self.store.record_macro_awareness(
                    self.clock(), run_id, symbol, macro_report.evidence[0].get("macro_events", ())),
                    run_id, symbol, "D")
            stage = "ai"
            audit = AuditLog()
            ai_provider = self.ai_provider
            if self.config.v2_ai_resilience:  # V2 P7.1: fail-closed short-circuit + time budget for THIS cycle only
                from ai.resilience import AICycleGuard, GuardedProvider
                ai_provider = GuardedProvider(self.ai_provider, AICycleGuard(self.ai_cycle_budget_seconds),
                                              self.ai_health, clock=self.clock)
            if rex is not None:
                try:
                    from runtime.rex import RexProviderProbe
                    ai_provider = RexProviderProbe(ai_provider, rex)
                except Exception as exc:  # noqa: BLE001 - the unwrapped provider; REX notes the gap
                    rex.fail("ai_probe", exc)
            observing = nullcontext()
            if rex is not None:
                try:
                    from ai.runtime import observe_requests
                    observing = observe_requests(rex.ai_observation)
                except Exception as exc:  # noqa: BLE001 - no observation; G14 then fails closed for this run
                    rex.fail("ai_observer", exc)
            with observing:
                ai = run_ai(deterministic, ai_provider, audit)
                macro_unhealthy = self._macro_review_matters(ai, deterministic, symbol)
                if macro_unhealthy:  # pre-demo: log + alert, then ONE retry of the macro review in this cycle
                    deterministic, ai, audit, macro_unhealthy = self._retry_macro_review(
                        deterministic, ai, audit, ai_provider, floor_once, symbol, run_id)
                elif ai.ai_macro is not None and ai.ai_macro.status in {"OK", "PARTIAL"}:
                    self._note_ai_review_health(run_id, symbol, None)
            self._rex_note(rex, "ST5", lambda: self._rex_ai(ai, audit))
            if self.config.v2_ai_resilience:
                health_events = self.ai_health.drain()
                self._audit_safely(lambda: self._record_ai_health(health_events, run_id, symbol), run_id, symbol)
            if not self.store.owns_slot(key, symbol):
                raise RuntimeError("slot ownership lost")
            self._persist("D", lambda: self.store.save_reports(key, deterministic, ai, audit.entries))
            self._audit_safely(lambda: self.store.record_analysis_events(self.clock(), deterministic, ai),
                               run_id, symbol, "D")
            if self.config.v2_ai_call_audit:  # V2 P7.1: observability only; a failure never changes the cycle.
                self._audit_safely(lambda: self._record_ai_calls(audit, ai, deterministic, symbol, key),
                                   run_id, symbol)
            provider_failed = any(r is not None and r.status == "ERROR" for r in (ai.ai_structure, ai.ai_liquidity, ai.ai_macro, ai.ai_setup_review, ai.ai_trade_review))
            self._persist("O", lambda: self._set_states((("ai_provider", "ERROR" if provider_failed else "DETERMINISTIC"
                                                          if isinstance(self.ai_provider, DeterministicAIProvider)
                                                          else "CONFIGURED"),)))
            if provider_failed:
                failure = provider_failure_detail(audit.entries)
                self._persist("O", lambda: self.store.event(self.clock(), ai.run_id, symbol, "ai_provider",
                                                            "PROVIDER_FAILURE", "ERROR", failure))
                LOG.warning("run_id=%s symbol=%s component=runtime event=PROVIDER_FAILURE source=ai_provider %s "
                            "outcome=%s agents=%s", ai.run_id, symbol, provider_failure_fields(failure),
                            failure.get("outcome") or "-", ",".join(failure.get("agents", ())) or "-")
            # Provider/AI latency may cross a freshness or session boundary.
            # Recheck before progressing any pending order or submitting a new one.
            execution_at = self.clock()
            execution_fresh, execution_state, _ = fresh_snapshot(
                snapshot, symbol, execution_at, self.config.max_age_seconds)
            session_open = self.diagnostic_outside_session or bool(
                set(session_names(execution_at)) & set(self.config.sessions))
            if not session_open:
                execution_state = "SESSION_SKIPPED"
                execution_fresh = False
            self._rex_note(rex, "ST6", lambda: {"execution_at": execution_at, "execution_fresh": execution_fresh,
                                                "execution_state": execution_state, "session_open": session_open})
            if not execution_fresh:
                self._rex_note(rex, "EXIT_EXECUTION_GATE", lambda: {"execution_state": execution_state})
                self._persist("O", lambda: self.store.event(execution_at, run_id, symbol, "runtime",
                                                            "EXECUTION_GATE_BLOCKED", "WARNING",
                                                            {"state": execution_state}))
                self._record_execution_safely(execution_at, run_id, symbol,
                                              deterministic.setup_assessment,
                                              status="SKIPPED", reason=execution_state)
                self._persist("O", lambda: self.store.save_snapshot(symbol, self._status_snapshot(
                    symbol, slot, execution_state, "execution_time_gate_blocked", run_id)))
                self._persist("L", lambda: self.store.finish(key, execution_at, "COMPLETED", execution_state))
                return execution_state
            ai_healthy = all(r is not None and r.status in {"OK", "PARTIAL"} for r in
                (ai.ai_structure, ai.ai_liquidity, ai.ai_macro, ai.ai_setup_review))
            blocked_before_st7 = paper_blocked
            if self.config.catch_up_applies(symbol):  # P1-B: outside the scope, the legacy pending path below
                # B2.3C: the existing V1 gate values of THIS cycle plus its committed Evidence bar;
                # B2.2 decides. No snapshot fallback, no approval from another cycle.
                if self.paper_enabled and paper_blocked is None:
                    if not self.store.owns_slot(key, symbol):
                        raise RuntimeError("slot ownership lost")
                    committed = self._committed_bar(symbol, bar["timestamp"])
                    if committed is None:
                        paper_blocked = EVIDENCE_UNAVAILABLE
                    else:
                        from execution.pending_order_gate import CurrentCycleGate
                        gate = CurrentCycleGate(run_id=run_id, symbol=symbol, bar=committed,
                                                paper_enabled=self.paper_enabled, execution_fresh=execution_fresh,
                                                session_open=session_open, ai_healthy=ai_healthy,
                                                ai_final_status=ai.final_status)
                        self._rex_note(rex, "ST7_GATE", lambda: {"gate": gate, "gate_passed": gate.passed()})
                        paper_blocked = self._gate_pending_orders(gate, symbol, slot, key, rex_store,
                                                                  None if rex is None else rex.observer)
                    if paper_blocked is not None:
                        self._persist("O", lambda: self.store.event(self.clock(), run_id, symbol, "market_evidence",
                                                                    paper_blocked, "ERROR"))
            elif (self.paper_enabled and paper_blocked is None and ai_healthy
                    and ai.final_status not in {"AI_CAUTION", "ERROR", "RISK_REJECTED"}):
                if not self.store.owns_slot(key, symbol):
                    raise RuntimeError("slot ownership lost")

                def progress_pending(fresh):
                    self._rex_note(rex, "ST7_ORDERS", lambda: {"order_ids": [
                        o.order_id for o in fresh.orders.values() if o.symbol == symbol and o.status == "PENDING"],
                        "current_equity": fresh.account.equity})
                    for order in tuple(fresh.orders.values()):
                        if order.symbol == symbol and order.status == "PENDING" and bar["timestamp"] > order.as_of:
                            fresh.process_next_bar(order, bar)
                    return bool(fresh.journal), None
                self._rex_context(rex, "ST7", lambda: {"path": "LEGACY", "bar": bar})
                if self._guarded_paper_write(symbol, key, progress_pending, rex_store, "pending_fill")[0] is None:
                    raise RuntimeError("stale paper state")  # Fail closed: no pending-order effect written.
            self._rex_note(rex, "ST7", lambda: {
                "path": "CATCH_UP" if self.config.catch_up_applies(symbol) else "LEGACY",
                "paper_enabled": self.paper_enabled, "paper_blocked_before": blocked_before_st7,
                "paper_blocked": paper_blocked, "ai_healthy": ai_healthy, "final_status": ai.final_status,
                "ai_healthy_statuses": [None if r is None else r.status for r in
                                        (ai.ai_structure, ai.ai_liquidity, ai.ai_macro, ai.ai_setup_review)]})
            broker = self._broker(symbol)  # B2.3A: later decisions read durable state, never a stale broker.
            eligible = paper_policy(ai)
            self._rex_note(rex, "ST8", lambda: {
                "eligible": eligible, "paper_enabled": self.paper_enabled, "paper_blocked": paper_blocked,
                "pending_on_symbol": sorted(o.order_id for o in broker.orders.values()
                                            if o.symbol == symbol and o.status == "PENDING"),
                "open_on_symbol": None if symbol not in broker.account.open_positions
                else broker.account.open_positions[symbol].position_id})
            stage = "paper"
            execution_status, execution_reason = "SKIPPED", "POLICY_NOT_READY"
            blocking_position_id = blocking_order_id = submitted_order_id = None
            if eligible and not self.paper_enabled:
                self._audit_safely(lambda: self.store.event(
                    self.clock(), run_id, symbol, "policy", "PAPER_DIAGNOSTIC_BLOCKED", "INFO"),
                    run_id, symbol)
                execution_reason = "PAPER_DIAGNOSTIC_BLOCKED"
            elif eligible and paper_blocked is not None:
                execution_reason = paper_blocked  # B2.3B: no submission over unreconciled positions.
            elif eligible and duration_closed:
                execution_reason = "TRADE_DURATION_EXIT"  # no new entry in the cycle that time-closed a position
            elif deterministic.final_status == "PLAN_READY" and entries_blocked(execution_at):
                execution_reason = FRIDAY_FLATTEN_WINDOW  # DEC-HOLD-WEEK-1: Friday 16:45 NY -> Sunday 17:00 NY
            elif (self.config.v2_opposite_setup_policy in ("STRUCTURE_CHANGE", "REVERSE_IN_PROFIT")
                  and deterministic.final_status == "PLAN_READY" and self.paper_enabled
                  and paper_blocked is None
                  and symbol in broker.account.open_positions
                  and broker.account.open_positions[symbol].status == "OPEN"
                  and not any(o.symbol == symbol and o.status == "PENDING" for o in broker.orders.values())):
                from execution.opposite_policy import execute
                # DEC-DEMO-GATE-1: routing ON -> Risk V2's drawdown gate uses the OANDA demo account. Read only here,
                # where Risk V2 decides (the normal entry path has no PAPER drawdown gate; the router has its own).
                drawdown_basis = None if self.broker_router is None else self._drawdown_basis()
                outcome = execute(self, deterministic, snapshot, key=key, at=execution_at,
                                  ai_allowed=eligible and ai_healthy, writer=rex_store,
                                  **({} if drawdown_basis is None else {"drawdown_basis": drawdown_basis}))
                execution_status, execution_reason, submitted_order_id = outcome.status, outcome.reason, outcome.order_id
                position = broker.account.open_positions.get(symbol)
                if position is not None and outcome.status != "SUBMITTED":
                    blocking_position_id = position.position_id
            elif eligible and not any(o.symbol == symbol and o.status == "PENDING" for o in broker.orders.values()) and symbol not in broker.account.open_positions:
                if not self.store.owns_slot(key, symbol):
                    raise RuntimeError("slot ownership lost")

                def submit(fresh):
                    # The approved Risk decision stays valid only for the state it was sized on:
                    # never resubmit after eligibility or equity changed, and never rerun Risk/AI.
                    self._rex_note(rex, "ST9_RECHECK", lambda: {
                        "pending_on_symbol": any(o.symbol == symbol and o.status == "PENDING"
                                                 for o in fresh.orders.values()),
                        "open_on_symbol": symbol in fresh.account.open_positions,
                        "equity": fresh.account.equity, "decision_equity": decision_equity,
                        "run_order_ids": [o.order_id for o in fresh.orders.values() if o.run_id == run_id]})
                    if (any(o.symbol == symbol and o.status == "PENDING" for o in fresh.orders.values())
                            or symbol in fresh.account.open_positions or fresh.account.equity != decision_equity):
                        return False, STALE_PAPER_STATE
                    order = stamp_fx_order(fresh.submit_plan(deterministic, snapshot, slot),
                                           deterministic.trade_plan)  # DEC-FX-SL-1
                    return order is not None, order
                self._rex_context(rex, "ST9", lambda: {"decision_equity": decision_equity, "slot": slot})
                fresh, order = self._guarded_paper_write(symbol, key, submit, rex_store, "submit")
                if fresh is None or order is STALE_PAPER_STATE:
                    self._audit_safely(lambda: self.store.event(
                        self.clock(), ai.run_id, symbol, "policy", STALE_PAPER_STATE, "WARNING"),
                        run_id, symbol)
                    execution_reason = STALE_PAPER_STATE
                elif order:
                    self._audit_safely(lambda: self.store.event(
                        self.clock(), ai.run_id, symbol, "policy", "PAPER_ORDER_SUBMITTED"),
                        run_id, symbol)
                    execution_status, execution_reason, submitted_order_id = "SUBMITTED", "ORDER_SUBMITTED", order.order_id
                else:
                    execution_reason = "BROKER_DECLINED_PLAN"
            elif ai.final_status == "AI_CAUTION":
                self._audit_safely(lambda: self.store.event(
                    self.clock(), ai.run_id, symbol, "policy", "AI_CAUTION", "WARNING"),
                    run_id, symbol)
                execution_reason = "AI_CAUTION"
            elif eligible:
                pending = next((o for o in broker.orders.values()
                                if o.symbol == symbol and o.status == "PENDING"), None)
                if pending:
                    execution_reason, blocking_order_id = "PENDING_ORDER", pending.order_id
                else:
                    position = broker.account.open_positions.get(symbol)
                    execution_reason, blocking_position_id = "EXISTING_POSITION", position.position_id
            elif macro_unhealthy and ai.final_status == "PLAN_READY":
                execution_reason = AI_REVIEW_UNHEALTHY  # macro review still NO_DATA after the retry: no trade
            else:
                execution_reason = ai.final_status if ai.final_status != "PLAN_READY" else "POLICY_REVIEW_UNAVAILABLE"
            self._rex_note(rex, "ST10", lambda: {
                "execution_status": execution_status, "execution_reason": execution_reason,
                "blocking_position_id": blocking_position_id, "blocking_order_id": blocking_order_id,
                "submitted_order_id": submitted_order_id, "final_status": ai.final_status})
            self._record_execution_safely(self.clock(), run_id, symbol,
                                          deterministic.setup_assessment,
                                          status=execution_status, reason=execution_reason,
                                          blocking_position_id=blocking_position_id,
                                          blocking_order_id=blocking_order_id,
                                          order_id=submitted_order_id)
            self._audit_safely(lambda: self.store.save_snapshot(
                symbol, self._snapshot(from_ai_report(ai, now=slot))), run_id, symbol)
            if not self._persist("L", lambda: self.store.finish(key, self.clock(), "COMPLETED", ai.final_status)):
                return "ERROR"
            from execution.eurusd_pullback import entry_offset_mode, limit_management_v2
            completed = ("run_id=%s symbol=%s scheduled_slot=%s component=runtime event=RUN_COMPLETED status=%s "
                         "setup_status=%s side=%s setup_warnings=%s")
            completed_fields = (ai.run_id, symbol, utc(slot), ai.final_status,
                                *setup_log_fields(deterministic.setup_assessment))
            mode = entry_offset_mode(os.environ)
            if limit_management_v2(os.environ) or mode != "legacy":
                LOG.info(completed + " limit_management_v2=%s entry_offset_mode=%s", *completed_fields,
                         "1" if limit_management_v2(os.environ) else "0", mode)
            else:
                LOG.info(completed, *completed_fields)
            return ai.final_status
        except HaltRefused as halt:  # V2 P4a: an admission or the run lifecycle was refused after T_h
            return self._halt_run(key, run_id, symbol, halt, rex)
        except Exception as exc:
            if self.halt_gate is not None and self.halt_gate.halted:  # no failure writes after T_h: bookkeeping only
                return self._halt_run(key, run_id, symbol, HaltRefused("error_after_halt", type(exc).__name__), rex)
            LOG.error("run_id=%s symbol=%s scheduled_slot=%s component=runtime event=RUN_FAILED status=ERROR error_type=%s",
                      run_id, symbol, utc(slot), type(exc).__name__)
            self._rex_note(rex, "EXIT_ERROR", lambda exc=exc: {"stage": stage, "error_type": type(exc).__name__})
            try:
                if stage in {"market_data", "ai"}:
                    self._persist("O", lambda: self._set_states(
                        (("market_data_provider" if stage == "market_data" else "ai_provider", "ERROR"),)))
                self._persist("L", lambda exc=exc: self.store.finish(key, self.clock(), "FAILED", "ERROR", type(exc).__name__))
            except HaltRefused as halt:  # T_h arrived while recording the failure: bookkeeping replaces it
                return self._halt_run(key, run_id, symbol, halt, rex)
            return "ERROR"
        finally:
            # Scalar verdicts plus references to the already-built reports; no
            # snapshots, candles or raw AI payloads enter the cycle database.
            evidence = locals()
            cycle_context.update({name: evidence[name] for name in (
                "symbol", "slot", "run_id", "stage", "deterministic", "ai", "fresh", "data_state",
                "execution_fresh", "execution_state", "session_open", "ai_healthy", "eligible",
                "paper_blocked", "execution_status", "execution_reason") if name in evidence})
            snapshot = evidence.get("snapshot")
            if isinstance(snapshot, dict):  # closed H1 bars for the demo limit; popped before the cycle record
                try:
                    from execution.eurusd_pullback import bars_from_frame
                    cycle_context["_h1_bars"] = bars_from_frame(snapshot.get("1h"))
                except Exception:  # noqa: BLE001 - missing bars skip the limit; they never fail the paper cycle
                    cycle_context["_h1_bars"] = None
                router = getattr(self, "broker_router", None)
                if _ema_cross_enabled(router):
                    try:
                        from datetime import timedelta
                        from execution.ema_cross import closes_from_frame
                        cycle_context["_ema_m15"] = closes_from_frame(snapshot.get("15m"), timedelta(minutes=15))
                        cycle_context["_ema_h1"] = closes_from_frame(snapshot.get("1h"), timedelta(hours=1))
                    except Exception:  # noqa: BLE001 - missing bars skip the EMA entry; the paper cycle is unchanged
                        cycle_context["_ema_m15"] = None
                        cycle_context["_ema_h1"] = None


def _exness_detail(exc):
    """Status, Exness code and endpoint of a failed Exness read (never host, key or account)."""
    from execution.exness_client import safe_detail
    return safe_detail(exc)
