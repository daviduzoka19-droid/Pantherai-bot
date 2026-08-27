"""
MT5 connection wrapper.

IMPORTANT REAL-WORLD CONSTRAINT: the official `MetaTrader5` Python package
only works on Windows (it talks to a locally-running MT5 terminal over a
local IPC channel) - or on Linux/Mac via Wine running the Windows MT5
terminal underneath. There is no way to run this against MT5 from a plain
Linux box without Wine. If your VPS is Linux, you'll need to either:
  (a) run it inside Wine with the Windows MT5 terminal installed, or
  (b) use a Windows VPS.
This file cannot be executed or tested in the sandbox this was built in
(no network, no MT5 terminal installed) - it's written to the documented
MetaTrader5 package API and needs to be verified against your real terminal.
"""
import time
from dataclasses import dataclass
from typing import List, Optional
import pandas as pd

from . import config

try:
    import MetaTrader5 as mt5
except ImportError:
    mt5 = None  # allows the rest of the codebase to import this module for testing


TIMEFRAME_MAP = {
    "M1": "TIMEFRAME_M1", "M3": "TIMEFRAME_M3", "M5": "TIMEFRAME_M5",
    "M15": "TIMEFRAME_M15", "M30": "TIMEFRAME_M30",
    "H1": "TIMEFRAME_H1", "H4": "TIMEFRAME_H4", "D1": "TIMEFRAME_D1",
}


@dataclass
class Position:
    ticket: int
    symbol: str
    direction: str  # "buy" | "sell"
    volume: float
    price_open: float
    sl: float
    tp: float
    profit: float


class MT5Client:
    def __init__(self):
        if mt5 is None:
            raise ImportError(
                "MetaTrader5 package not installed or not importable on this platform. "
                "pip install MetaTrader5  (Windows only - see module docstring)."
            )
        self._connected = False

    def connect(self) -> bool:
        kwargs = {}
        if config.MT5_TERMINAL_PATH:
            kwargs["path"] = config.MT5_TERMINAL_PATH
        if not mt5.initialize(**kwargs):
            raise ConnectionError(f"MT5 initialize() failed: {mt5.last_error()}")

        if config.MT5_LOGIN and config.MT5_PASSWORD and config.MT5_SERVER:
            authorized = mt5.login(
                login=int(config.MT5_LOGIN), password=config.MT5_PASSWORD, server=config.MT5_SERVER
            )
            if not authorized:
                raise ConnectionError(f"MT5 login failed: {mt5.last_error()}")

        self._connected = True
        return True

    def disconnect(self):
        if mt5 is not None:
            mt5.shutdown()
        self._connected = False

    def get_account_info(self) -> dict:
        info = mt5.account_info()
        if info is None:
            raise RuntimeError(f"account_info() failed: {mt5.last_error()}")
        return info._asdict()

    def get_ohlcv(self, symbol: str, timeframe: str, count: int = 300) -> pd.DataFrame:
        tf_const = getattr(mt5, TIMEFRAME_MAP[timeframe])
        rates = mt5.copy_rates_from_pos(symbol, tf_const, 0, count)
        if rates is None or len(rates) == 0:
            raise RuntimeError(f"copy_rates_from_pos returned nothing for {symbol}/{timeframe}: {mt5.last_error()}")
        df = pd.DataFrame(rates)
        df["time"] = pd.to_datetime(df["time"], unit="s")
        return df[["time", "open", "high", "low", "close", "tick_volume"]]

    def get_symbol_info(self, symbol: str) -> dict:
        info = mt5.symbol_info(symbol)
        if info is None:
            raise RuntimeError(f"symbol_info({symbol}) returned None - check the symbol name "
                                f"matches your broker's naming exactly (see config.SYMBOL_SUFFIX).")
        return info._asdict()

    def list_index_symbols(self) -> List[str]:
        """Pulls the broker's FULL symbol list and heuristically filters to
        what look like indices, excluding anything matching
        config.INDEX_EXCLUDE_KEYWORDS (Boom/Crash). Broker categorization
        varies, so this is a best-effort filter - review the returned list
        once and hardcode it into config if you want tighter control."""
        all_symbols = mt5.symbols_get()
        if all_symbols is None:
            return []
        results = []
        for s in all_symbols:
            path = (s.path or "").lower()
            name = s.name.lower()
            if "index" in path or "indices" in path or "indices" in name:
                if not any(kw in name for kw in config.INDEX_EXCLUDE_KEYWORDS):
                    results.append(s.name)
        return results

    def get_open_positions(self) -> List[Position]:
        positions = mt5.positions_get()
        if positions is None:
            return []
        out = []
        for p in positions:
            out.append(Position(
                ticket=p.ticket, symbol=p.symbol,
                direction="buy" if p.type == mt5.ORDER_TYPE_BUY else "sell",
                volume=p.volume, price_open=p.price_open, sl=p.sl, tp=p.tp, profit=p.profit,
            ))
        return out

    def place_order(self, symbol: str, direction: str, lot_size: float,
                     stop_loss: float, take_profit: float, comment: str = "panther-ai") -> dict:
        symbol_info = mt5.symbol_info(symbol)
        if symbol_info is None:
            raise RuntimeError(f"Unknown symbol {symbol}")
        if not symbol_info.visible:
            mt5.symbol_select(symbol, True)

        order_type = mt5.ORDER_TYPE_BUY if direction == "bullish" else mt5.ORDER_TYPE_SELL
        price = mt5.symbol_info_tick(symbol).ask if direction == "bullish" else mt5.symbol_info_tick(symbol).bid

        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": symbol,
            "volume": lot_size,
            "type": order_type,
            "price": price,
            "sl": stop_loss,
            "tp": take_profit,
            "deviation": 20,
            "magic": 20260827,
            "comment": comment,
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": mt5.ORDER_FILLING_IOC,
        }
        result = mt5.order_send(request)
        if result.retcode != mt5.TRADE_RETCODE_DONE:
            raise RuntimeError(f"order_send failed: retcode={result.retcode} comment={result.comment}")
        return result._asdict()

    def close_position(self, ticket: int) -> dict:
        positions = mt5.positions_get(ticket=ticket)
        if not positions:
            raise RuntimeError(f"No open position with ticket {ticket}")
        pos = positions[0]
        close_type = mt5.ORDER_TYPE_SELL if pos.type == mt5.ORDER_TYPE_BUY else mt5.ORDER_TYPE_BUY
        price = mt5.symbol_info_tick(pos.symbol).bid if close_type == mt5.ORDER_TYPE_SELL \
            else mt5.symbol_info_tick(pos.symbol).ask

        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": pos.symbol,
            "volume": pos.volume,
            "type": close_type,
            "position": ticket,
            "price": price,
            "deviation": 20,
            "magic": 20260827,
            "comment": "panther-ai-close",
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": mt5.ORDER_FILLING_IOC,
        }
        result = mt5.order_send(request)
        if result.retcode != mt5.TRADE_RETCODE_DONE:
            raise RuntimeError(f"close order_send failed: retcode={result.retcode} comment={result.comment}")
        return result._asdict()

    def close_all_positions(self) -> List[dict]:
        """Used by the app's 'Close All Trades' button (after the user has
        already confirmed in the UI - this function does NOT ask again)."""
        results = []
        for pos in self.get_open_positions():
            try:
                results.append(self.close_position(pos.ticket))
            except RuntimeError as e:
                results.append({"ticket": pos.ticket, "error": str(e)})
        return results
