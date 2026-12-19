"""Capturas con los nueve deals reales. El panel en vivo no importa este módulo.

La curva no se inyecta: sale del P/L realizado, anclada al inicio del Historial (brake_start más el P/L anterior al 18 nov).
"""
from datetime import datetime, timezone
import json

BANNER = "DATOS DE EJEMPLO · no son la cuenta · no usar estas cifras"

_NOW = datetime(2026, 11, 27, 21, 0, tzinfo=timezone.utc)


def _deal(symbol, side, pnl, ticket, lots, entry, exit_price, reason, opened, closed):
    return json.dumps({
        "status": "done", "exited": True, "symbol": symbol, "side": side,
        "position_id": ticket, "volume": lots, "pnl": pnl,
        "entry": entry, "exit_price": exit_price, "exit_reason": reason,
        "opened_at": opened, "exit_at": closed,
    })


def example_view(now=None):
    from ui.liquid.model import build_dashboard
    now = _NOW if now is None else now
    stamp = now.isoformat()
    # Nine real Exness deals. Times below are ET converted to UTC (EST, UTC−5).
    # Cycle card: equity 30644.6 − brake_start 30086 = +558.60. The curve starts at
    # 30085.93 (30086 plus the −0.07 close of 17 nov) so the last point is 30644.60.
    flags = {
        "exness_launch_start": "2026-11-16T21:00:00+00:00",
        "exness_brake_start": "30086",
        "exness_closed_deals": json.dumps([
            {"type": "open", "position_id": "332845", "instrument": "EURUSD", "direction": "buy",
             "volume": "0.01", "price": "1.10152", "profit": {"amount": "0", "currency": "USC"},
             "create_time": "2026-11-17T16:50:47+00:00"},
            {"type": "close", "position_id": "332845", "instrument": "EURUSD", "direction": "buy",
             "volume": "0.01", "price": "1.10145", "profit": {"amount": "-0.07", "currency": "USC"},
             "create_time": "2026-11-17T16:50:50+00:00"},
        ]),
        "exness_brake_day_equity": "30644.6",
        "exness_brake_halt": "0",
        "exness_link": "1",
        "exness_link_at": stamp,
        "exness_live_marks": json.dumps({"at": stamp, "positions": []}),
        "combo_lon_2026-11-27": _deal(
            "USDJPY", "LONG", "181.46", "473902", "1.88", "159.39", "159.544", "london_1100",
            "2026-11-27T07:38:54+00:00", "2026-11-27T16:00:08+00:00"),
        "combo_lon_2026-11-25": _deal(
            "USDJPY", "SHORT", "-20.19", "440549", "1.19", "159.092", "159.119", "hq_manual",
            "2026-11-25T07:30:39+00:00", "2026-11-25T16:07:49+00:00"),
        "combo_lon_2026-11-24": _deal(
            "USDJPY", "LONG", "-139.89", "424576", "0.77", "159.36", "159.071", "london_1100",
            "2026-11-24T07:00:08+00:00", "2026-11-24T16:00:03+00:00"),
        "combo_fix_2026-11-23": _deal(
            "GBPUSD", "LONG", "-13", "415945", "1", "1.30193", "1.3018", "fix_30m",
            "2026-11-23T16:00:09+00:00", "2026-11-23T16:31:11+00:00"),
        "combo_lon_2026-11-23": _deal(
            "USDJPY", "LONG", "380.76", "409759", "1.71", "159.067", "159.422", "london_1100",
            "2026-11-23T08:02:04+00:00", "2026-11-23T16:00:03+00:00"),
        "combo_fix_2026-11-20": _deal(
            "GBPUSD", "LONG", "-9", "382026", "1", "1.31016", "1.31007", "hq_manual",
            "2026-11-20T16:00:13+00:00", "2026-11-20T16:05:17+00:00"),
        "combo_lon_2026-11-20": _deal(
            "USDJPY", "SHORT", "116.42", "375978", "0.6", "159.046", "158.738", "london_1100",
            "2026-11-20T07:32:23+00:00", "2026-11-20T16:00:08+00:00"),
        "combo_lon_2026-11-19": _deal(
            "USDJPY", "LONG", "146.19", "357063", "1.32", "159.628", "159.805", "london_1100",
            "2026-11-19T07:05:08+00:00", "2026-11-19T16:00:07+00:00"),
        "combo_lon_2026-11-18": _deal(
            "USDJPY", "SHORT", "-84.08", "341984", "0.93", "159.15", "159.294", "london_1100",
            "2026-11-18T09:04:25+00:00", "2026-11-18T16:00:13+00:00"),
        "combo_fix_2026-11-27": json.dumps({"status": "skipped", "exit_reason": "window_closed"}),
        "combo_fix_2026-11-26": json.dumps({"status": "done"}),
    }
    snapshot = {"as_of": stamp,
                "account_state": {"balance": "30644.6", "equity": "30644.6", "currency": "USC"}}
    view = build_dashboard(
        env={"AI_FLOOR_BROKER": "exness", "AI_FLOOR_EXNESS_STATE_DB_PATH": "/nonexistent/exness.db",
             "AI_FLOOR_EXNESS_RISK_CAP": "300", "AI_FLOOR_EXNESS_DAILY_LOSS_USD": "600",
             "AI_FLOOR_EXNESS_MAX_DRAWDOWN_USD": "3000",
             "RENDER_GIT_COMMIT": "c4e8d21a9b0c4f6e",
             "AI_FLOOR_EXNESS_REAL_EXECUTION": "1", "AI_FLOOR_EXNESS_REAL_CONFIRM": "EXNESS_REAL_AUTHORIZED"},
        now=now, flags=flags, snapshot=snapshot,
        health={"runtime_heartbeat": stamp, "scheduler": "RUNNING", "status": "ONLINE",
                "last_cycle_status": "COMPLETED", "last_run": stamp},
        errors=[])
    view["banner"] = BANNER
    return view


def shot_view(*, stale=False):
    """Dec 10 example whose equity is the balance plus the open floating P/L.

    The header date is this snapshot, not the November history clock.
    """
    from datetime import timedelta
    from decimal import Decimal
    import json
    from execution.exness_sizing import floating_pnl, spec_from_conditions
    from ui.exness_present import money_line
    from ui.liquid.model import _kpi, _signed, apply_panel_state, format_price
    now = datetime(2026, 12, 10, 14, 44, 35, tzinfo=timezone.utc)
    book_bid = Decimal("161.370") if stale else Decimal("161.583")
    quote_bid = Decimal("161.585") if stale else book_bid
    spec, reason = spec_from_conditions(
        {"volume_min": "0.01", "volume_max": "200", "volume_step": "0.01", "point_digits": 3,
         "contract_size": "1000", "quote_currency": "JPY", "base_currency": "USD"},
        "USC", book_bid)
    if reason:
        raise RuntimeError(reason)
    profit = floating_pnl("LONG", Decimal("161.175"), book_bid, Decimal("1.08"), spec).quantize(Decimal("0.01"))
    balance = Decimal("31080.65")
    day_base = Decimal("30948.81")
    equity = balance + profit
    today = equity - day_base
    cycle = equity - Decimal("30086")
    view = example_view(now)
    text, tone = _signed(profit, "USC")
    view["positions"] = {
        "state": "rows", "note": "", "floating": text, "floating_tone": tone,
        "rows": [{
            "symbol": "USDJPY", "side": "Compra", "side_tone": "buy", "lots": "1.08",
            "entry": "161.175", "current": format_price(book_bid, "USDJPY"),
            "sl": "160.800", "tp": "162.300", "floating": text, "floating_tone": tone,
            "ticket": "723463", "close": "cierre 11:00 ET",
        }],
    }
    view["active"] = "1"
    view["kpis"]["balance"] = _kpi(money_line(balance, "USC"), "Saldo de la cuenta")
    view["kpis"]["equity"] = _kpi(money_line(equity, "USC"), "Marca del libro")
    today_text, today_tone = _signed(today, "USC")
    total_text, total_tone = _signed(cycle, "USC")
    view["kpis"]["today"] = _kpi(today_text, "Respecto a la base del día", today_tone)
    view["kpis"]["total"] = _kpi(total_text, "Desde el inicio del ciclo", total_tone)
    at = now - timedelta(seconds=90) if stale else now
    snap = {
        "v": 1, "seq": 7, "at": at.isoformat(),
        "state": {"stale": stale, "stale_reason": "quotes" if stale else None, "market_closed": False},
        "account": {
            "currency": "USC", "balance": format(balance, "f"), "equity_live": format(equity, "f"),
            "today_pl": format(today, "f"), "cycle_pl": format(cycle, "f"),
        },
        "positions": [{
            "ticket": "723463", "symbol": "USDJPY", "side": "LONG", "lots": "1.08",
            "entry": "161.175", "mark": format(quote_bid if stale else book_bid, "f"),
            "floating": format(profit, "f"), "sl": "160.800", "tp": "162.300",
        }],
        "quotes": {"USDJPY": {
            "bid": format(quote_bid, "f"), "ask": format(quote_bid + Decimal("0.012"), "f")}},
    }
    view = apply_panel_state(view, json.dumps(snap), now)
    pairs = (view.get("strategy") or {}).get("pairs") or []
    if pairs:
        pairs[0]["state"] = "En curso"
        pairs[0]["tone"] = "run"
        for item in pairs[1:]:
            item["state"] = "sin señal hoy"
            item["tone"] = "na"
    from ui.i18n_es import datetime_et
    from zoneinfo import ZoneInfo
    local = now.astimezone(ZoneInfo("America/New_York"))
    point = {
        "at": datetime_et(now), "equity": format(equity, "f"), "text": money_line(equity, "USC"),
        "epoch": str(int(now.timestamp())), "axis": f"{local.day:02d}/{local.month:02d}",
        "y": f"{equity:,.2f}",
    }
    curve = view.get("curve") or {}
    for block in [curve, *((curve.get("ranges") or {}).values())]:
        if isinstance(block, dict) and block.get("state") == "ok" and isinstance(block.get("points"), list):
            block["points"].append(dict(point))
    view["banner"] = BANNER
    view["shot_balance"] = format(balance, "f")
    view["shot_equity"] = format(equity, "f")
    view["shot_floating"] = format(profit, "f")
    view["shot_today"] = format(today, "f")
    view["shot_day_base"] = format(day_base, "f")
    return view
