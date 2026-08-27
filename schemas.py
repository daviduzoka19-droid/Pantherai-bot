"""API request/response schemas."""
from pydantic import BaseModel
from typing import Optional, Dict, List


class SetupOut(BaseModel):
    id: str
    symbol: str
    timeframe: str
    direction: str
    entry: float
    stop_loss: float
    take_profit: float
    confidence: float
    rr: float
    reasoning: str
    factors: Dict[str, str]
    lot_size: float
    status: str
    seconds_remaining: int


class PositionOut(BaseModel):
    ticket: int
    symbol: str
    direction: str
    volume: float
    price_open: float
    sl: float
    tp: float
    profit: float


class AccountOut(BaseModel):
    balance: float
    equity: float
    daily_pnl_pct: float
    weekly_pnl_pct: float
    open_trades: int
    max_open_trades: int


class CloseAllRequest(BaseModel):
    confirm: bool = False


class CloseAllResponse(BaseModel):
    confirmed: bool
    message: str
    results: Optional[List[dict]] = None
    open_position_count: Optional[int] = None


class PushSubscriptionIn(BaseModel):
    endpoint: str
    keys: Dict[str, str]


class JournalEntryOut(BaseModel):
    id: int
    symbol: str
    direction: str
    entry: float
    stop_loss: float
    take_profit: float
    lot_size: float
    confidence: float
    rr: float
    reasoning: str
    opened_at: str
    closed_at: Optional[str]
    outcome: Optional[str]
    pnl: Optional[float]
    auto_executed: bool
