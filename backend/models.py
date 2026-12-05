from datetime import datetime, timezone
from typing import Annotated, Any, Optional

from bson import ObjectId
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field


def _coerce_oid(value: Any) -> Any:
    if isinstance(value, ObjectId):
        return str(value)
    return value


PyObjectId = Annotated[str, BeforeValidator(_coerce_oid)]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class BaseDocument(BaseModel):
    """Base for every Mongo document: maps _id -> id (string), never leaks raw ObjectId."""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    id: Optional[PyObjectId] = Field(default=None, alias="_id")

    def to_mongo(self) -> dict:
        data = self.model_dump(by_alias=True, exclude_none=True)
        if not data.get("_id"):
            data.pop("_id", None)
        return data

    @classmethod
    def from_mongo(cls, doc: Optional[dict]):
        if not doc:
            return None
        doc = dict(doc)
        if "_id" in doc:
            doc["_id"] = str(doc["_id"])
        return cls(**doc)


DEFAULT_PAIRS = [
    "EURUSD",
    "GBPUSD",
    "USDJPY",
    "AUDUSD",
    "USDCAD",
    "USDCHF",
    "EURJPY",
    "EURGBP",
]


class AppConfig(BaseDocument):
    auto_trade: bool = True
    bankroll: float = 200.0
    stake: float = 2.0
    payout: float = 0.85
    max_daily_loss: float = 40.0
    expiry_minutes: int = 1
    min_confidence: float = 0.65
    aggressive_mode: bool = False
    pairs: list[str] = Field(default_factory=lambda: list(DEFAULT_PAIRS))
    timeframe: str = "1m"
    account_mode: str = "PRACTICE"  # PRACTICE | REAL
    broker_email: Optional[str] = None
    schedule_enabled: bool = True
    daily_profit_target: float = 0.0  # 0 = desativado
    soros_enabled: bool = False
    sell_on_red_candle: bool = False
    schedule: list[dict[str, str]] = Field(
        default_factory=lambda: [
            {"start": "07:00", "end": "11:00"},
            {"start": "14:00", "end": "18:00"},
            {"start": "20:00", "end": "22:00"},
        ]
    )
    updated_at: datetime = Field(default_factory=utcnow)


class Signal(BaseDocument):
    signal_id: str
    pair: str
    direction: str  # CALL | PUT
    confidence: float
    price: float
    candle_at: Optional[datetime] = None
    indicators: dict[str, Any] = Field(default_factory=dict)
    status: str = "pending"  # pending | executed | no_trade | expired
    trade_id: Optional[str] = None
    broker: Optional[str] = None
    mode: Optional[str] = None
    order_id: Optional[str] = None
    created_at: datetime = Field(default_factory=utcnow)
    expires_at: datetime = Field(default_factory=utcnow)


class Trade(BaseDocument):
    trade_id: str
    signal_id: Optional[str] = None
    pair: str
    direction: str  # CALL | PUT
    amount: float
    broker: str  # simulated | iqoption
    mode: str  # PRACTICE | REAL | SIMULATED
    status: str = "open"  # open | won | lost | draw | error
    payout: float = 0.85
    entry_price: Optional[float] = None
    exit_price: Optional[float] = None
    profit: Optional[float] = None
    order_id: Optional[str] = None
    soros_level: int = 0
    opened_at: datetime = Field(default_factory=utcnow)
    expires_at: datetime = Field(default_factory=utcnow)
    closed_at: Optional[datetime] = None


class NeuralModel(BaseDocument):
    key: str
    pair: str
    timeframe: str
    accuracy: float
    samples: int
    selective_accuracy: float = 0.0
    coverage: float = 0.0
    threshold: float = 0.55
    selective_samples: int = 0
    version: int = 1
    horizon: int = 3
    trained_at: datetime = Field(default_factory=utcnow)
