"""Instrument specs shared by the Exness runner and the historical PAPER path.

Prices remain observed USD/unit; quantities never convert to lots. This is not the
PAPER execution engine: the live runner only needs the same increment and pip size
the floor already used.
"""
from core.contracts import InstrumentSpec


def paper_instruments():
    return {
        'XAUUSD': InstrumentSpec('XAUUSD', 'metals', 'XAU/USD', 'UTC',
                                 .01, .001, 1.0, ('1h', '15m', '5m')),
        'EURUSD': InstrumentSpec('EURUSD', 'forex', 'EUR/USD', 'UTC',
                                 .00001, 1.0, 1.0, ('1h', '15m', '5m')),
    }
