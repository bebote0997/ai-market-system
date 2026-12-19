"""Instrument specs for the Exness runner.

Independent copy of ``runtime.paper_contracts.paper_instruments``. That module stays
byte-identical to ``main`` (``test_phase8_p4b``). The live runner imports this file
so it does not load the PAPER quantity adapter.
"""
from core.contracts import InstrumentSpec


def paper_instruments():
    """Prices remain observed USD/unit; quantities never convert to lots."""
    return {
        'XAUUSD': InstrumentSpec('XAUUSD', 'metals', 'XAU/USD', 'UTC',
                                 .01, .001, 1.0, ('1h', '15m', '5m')),
        'EURUSD': InstrumentSpec('EURUSD', 'forex', 'EUR/USD', 'UTC',
                                 .00001, 1.0, 1.0, ('1h', '15m', '5m')),
    }
