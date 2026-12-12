"""Clock-injected 15-minute slots and DST-aware analysis windows."""
from datetime import timezone
import logging
from zoneinfo import ZoneInfo

from runtime import symbol_pause
from storage.codec import utc

LOG = logging.getLogger("ai_floor.runtime")
ZONES = {"LONDON": ZoneInfo("Europe/London"), "NEW_YORK": ZoneInfo("America/New_York")}


def slot_at(at, cadence_minutes=15):
    if at.tzinfo is None or at.utcoffset() is None:
        raise ValueError("aware scheduler timestamp required")
    at = at.astimezone(timezone.utc)
    return at.replace(minute=(at.minute // cadence_minutes) * cadence_minutes, second=0, microsecond=0)


def session_names(at):
    if at.tzinfo is None or at.utcoffset() is None:
        raise ValueError("aware scheduler timestamp required")
    active = []
    for name, zone in ZONES.items():
        local = at.astimezone(zone)
        if local.weekday() < 5 and 8 <= local.hour < 17:
            active.append(name)
    return tuple(active)


def slot_key(symbol, slot, cadence_minutes):
    return f"{symbol}:{utc(slot)}:{cadence_minutes}m"


class Scheduler:
    def __init__(self, runtime, clock):
        self.runtime = runtime
        self.clock = clock

    def tick(self):
        now = self.clock()
        config = self.runtime.config
        gate = getattr(self.runtime, "halt_gate", None)  # V2 P4a R-HALT; None = legacy (flag OFF)
        self.runtime.store.heartbeat(now, "RUNNING" if config.scheduler_enabled else "DISABLED")  # P: allowed
        # Account 1 manual close does not wait for an entry window or for the session to end.
        self._drain_cuenta1(now)
        if not config.scheduler_enabled:
            return []
        slot = slot_at(now, config.cadence_minutes)
        previous = self.runtime.store.get_state("scheduler_slot")
        if previous:
            from storage.codec import parse_utc
            missed = int((slot - parse_utc(previous)).total_seconds() // (config.cadence_minutes * 60)) - 1
            if missed > 0 and (gate is None or gate.allow("O")):
                self.runtime.store.event(now, None, None, "scheduler", "SLOTS_MISSED", "WARNING", {"count": missed})
        if gate is None or gate.allow("O"):
            with self.runtime.store.transaction():
                self.runtime.store.set_state("scheduler_slot", utc(slot))
        symbols = []
        for symbol in config.enabled_symbols:
            if symbol_pause.is_paused(symbol):  # DEC-XAU-OFF-1: never a cycle (no claim, no AI, no alerts)
                symbol_pause.log_paused_once(symbol)
            else:
                symbols.append(symbol)
        if not set(session_names(slot)) & set(config.sessions):
            # Pre-demo trade-duration rule: the 17:00 NY close falls outside every session, so open positions
            # are checked here too (no cycle, no slot claim). Never raises into the scheduler.
            manage = getattr(self.runtime, "manage_trade_duration", None)
            if manage is not None and (gate is None or not gate.halted):
                try:
                    manage(slot)
                except Exception as exc:  # noqa: BLE001
                    LOG.warning("component=trade_duration event=TRADE_DURATION_FAILED error_type=%s",
                                type(exc).__name__)
            self._poll_overnight_book(slot)
            return []
        # DEC-XAU-OFF-1: flatten paused symbols (PAPER, simulated) before the cycles; out of session the
        # manage pass above does it. Never raises into the scheduler.
        close_paused = getattr(self.runtime, "close_paused_symbols", None)
        if close_paused is not None and (gate is None or not gate.halted):
            try:
                close_paused(slot)
            except Exception as exc:  # noqa: BLE001
                LOG.warning("component=symbol_pause event=PAUSED_CLOSE_FAILED error_type=%s", type(exc).__name__)
        results = []
        for symbol in symbols:
            if gate is not None and gate.halted:  # design 3.8 row 6: no new claim once T_h happened (non-economic check)
                break
            results.append(self.runtime.run_cycle(symbol, slot))
            self._progress_heartbeat()
        flush = getattr(self.runtime, "flush_evidence_observations", None)
        if flush is not None:  # Phase 13: catch-up-OFF observe-only evidence, after every cycle of the tick
            flush()
        # A duplicate 15-minute slot never reaches Exness. The entry window still needs the real clock.
        # pace_exness throttles this so the 5-second poll does not become a request burst.
        self._pace_exness(now)
        return results

    def _drain_cuenta1(self, now):
        """One queued Account 1 close. Off unless ``AI_FLOOR_CUENTA1_MANUAL_CLOSE`` is exactly ``1``."""
        gate = getattr(self.runtime, "halt_gate", None)
        if gate is not None and getattr(gate, "halted", False):
            return
        drain = getattr(self.runtime, "drain_cuenta1_manual_close", None)
        if drain is None:
            return
        try:
            drain(now)
        except Exception as exc:  # noqa: BLE001 - the next tick retries the mailbox
            LOG.warning("component=exness event=CUENTA1_DRAIN_FAILED error_type=%s", type(exc).__name__)

    def _poll_overnight_book(self, slot):
        """One book refresh from 17:00 to 03:00 ET, only when the flag is exactly ``1``.

        The flag off leaves this as a no-op: no call, no GET, no write.
        """
        from runtime.overnight_book import enabled, in_window
        env = getattr(self.runtime, "environ", None)
        if env is None:
            import os
            env = os.environ
        if not enabled(env) or not in_window(slot):
            return
        refresh = getattr(self.runtime, "refresh_overnight_book", None)
        if refresh is None:
            return
        try:
            refresh(slot)
        except Exception as exc:  # noqa: BLE001
            LOG.warning("component=scheduler event=OVERNIGHT_BOOK_FAILED error_type=%s", type(exc).__name__)

    def _pace_exness(self, now):
        pace = getattr(self.runtime, "pace_exness", None)
        if pace is None:
            return
        gate = getattr(self.runtime, "halt_gate", None)
        if gate is not None and getattr(gate, "halted", False):
            return
        try:
            pace(now)
        except Exception as exc:  # noqa: BLE001
            LOG.warning("component=exness event=PACE_FAILED error_type=%s", type(exc).__name__)

    def _progress_heartbeat(self):
        """DEC-WATCHDOG-2: a completed symbol cycle is real progress; a hung cycle never reaches this line."""
        try:
            self.runtime.store.heartbeat(self.clock(), "RUNNING")
        except Exception as exc:  # noqa: BLE001 - the tick-start heartbeat stays the authoritative one
            LOG.warning("component=scheduler event=PROGRESS_HEARTBEAT_FAILED error_type=%s", type(exc).__name__)
