"""Keep Windows from sleeping (and the display from turning off) while ``browse`` runs.

Uses ``SetThreadExecutionState``; the request is tied to the calling thread and is released on
exit, also when the process ends. Does nothing on other systems.
"""

import contextlib
import logging
import sys

log = logging.getLogger(__name__)

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002


def _set_state(flags: int) -> bool:
    import ctypes

    return ctypes.windll.kernel32.SetThreadExecutionState(flags) != 0


@contextlib.contextmanager
def keep_awake(enabled: bool = True):
    active = False
    if enabled and sys.platform == "win32":
        try:
            active = _set_state(ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED)
        except Exception as e:  # pragma: no cover - only on broken Windows setups
            log.warning("could not keep the PC awake: %s", e)
        if active:
            log.info("keeping the PC and display awake while browsing")
        else:
            log.warning("could not keep the PC awake – check the power settings for long runs")
    try:
        yield active
    finally:
        if active:
            _set_state(ES_CONTINUOUS)
