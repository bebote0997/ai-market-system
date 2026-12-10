"""Restart only the cuenta 2 process. An empty slot does nothing to the other children."""
import subprocess
import sys
import time

from execution.account_env import MODE, account2_enabled, child_environ, flatten_disabled
from execution.manual_close import publish_operator_mode, stop_requested


class Account2Slot:
    def __init__(self, env, popen=subprocess.Popen, clock=time.monotonic):
        self.env = env
        self._popen = popen
        self._clock = clock
        self.child = None
        self.failures = []
        self.gave_up = False

    def start(self):
        self._publish_mode()
        if self.gave_up or not account2_enabled(self.env):
            return None
        # Flatten still armed: the marker means stay down. Flatten off: keep exits alive.
        exits_only = stop_requested(self.env) and flatten_disabled(self.env)
        if stop_requested(self.env) and not exits_only:
            return None
        child_env = child_environ(self.env)
        if child_env is None:
            self.gave_up = True
            return None
        if exits_only:
            child_env[MODE] = "exits"
        self.child = self._popen([sys.executable, "-m", "runtime.cuenta2_runner"], env=child_env)
        return self.child

    def tend(self):
        """Restart after a crash. Five exits in ten minutes and it stays down.

        Also publishes the live flag so a running child can see an intentional stop.
        """
        self._publish_mode()
        if self.child is None or self.gave_up:
            return
        try:
            code = self.child.poll()
        except Exception:  # noqa: BLE001
            return
        if code is None:
            return
        if stop_requested(self.env) and not flatten_disabled(self.env):
            self.child = None
            return
        now = self._clock()
        self.failures = [stamp for stamp in self.failures if now - stamp < 600]
        self.failures.append(now)
        if len(self.failures) >= 5:
            self.gave_up = True
            self.child = None
            return
        self.start()

    def _publish_mode(self):
        from execution.account_env import account2_mode
        mode = account2_mode(self.env)
        if mode == getattr(self, "_published_mode", None):
            return
        publish_operator_mode(self.env)
        self._published_mode = mode

    def stop(self):
        child = self.child
        if child is None:
            return
        try:
            if child.poll() is None:
                child.terminate()
        except Exception:  # noqa: BLE001
            return


def slot_for(env, popen=subprocess.Popen):
    """None while the flag is off, so the supervisor list stays empty."""
    if not account2_enabled(env):
        return None
    return Account2Slot(env, popen=popen)
