import asyncio
import logging
import re
import time
from collections import deque

from market import CRYPTO_PAIRS


logger = logging.getLogger(__name__)


class BrokerError(Exception):
    pass


class BrokerManager:
    """Serializes every access to the unofficial IQ Option websocket client.

    Credentials live in memory only — never persisted to disk or database.
    """

    def __init__(self):
        self.email: str | None = None
        self._password: str | None = None
        self.mode = "PRACTICE"
        self.client = None
        self.connected = False
        self.last_error: str | None = None
        self.suspended_pairs: set[str] = set()
        self.binary_currency_pairs: set[str] = set()
        self.binary_pair_status: dict[str, bool] = {}
        self.binary_pair_status_updated_at = 0.0
        self.auto_reconnect = False
        self.lock = asyncio.Lock()
        self._offsets: deque = deque(maxlen=20)

    def clock_offset(self) -> float:
        """Diferença (s) entre o relógio do servidor da IQ Option e o local.
        Usa o maior desvio recente para compensar o atraso de entrega do timeSync."""
        if self.connected and self.client:
            try:
                ts = self.client.api.timesync.server_timestamp
                if ts:
                    ts = float(ts)
                    ts = ts / 1000 if ts > 1e11 else ts
                    off = ts - time.time()
                    if abs(off) < 300:
                        self._offsets.append(off)
            except Exception:
                pass
        return max(self._offsets) if self._offsets else 0.0

    def now(self) -> float:
        """Horário atual da corretora (epoch em segundos)."""
        return time.time() + self.clock_offset()

    async def connect(self, email: str, password: str, mode: str) -> float:
        async with self.lock:
            try:
                from iqoptionapi.stable_api import IQ_Option
            except Exception as exc:
                self.last_error = "API da corretora indisponível neste servidor"
                raise BrokerError(
                    "A API não oficial da IQ Option não está disponível neste servidor. "
                    "Use o modo simulado — sinais e resultados funcionam normalmente."
                ) from exc

            client = IQ_Option(email, password)
            try:
                ok, err = await asyncio.wait_for(asyncio.to_thread(client.connect), timeout=45)
            except asyncio.TimeoutError:
                self.last_error = "Tempo esgotado ao conectar"
                raise BrokerError("Tempo esgotado ao conectar na IQ Option. Tente novamente.")
            if not ok:
                self.last_error = str(err)
                raw = str(err).lower()
                if "invalid_credentials" in raw or "wrong credentials" in raw:
                    msg = "E-mail ou senha incorretos"
                elif "2fa" in raw or "two" in raw:
                    msg = "Sua conta usa verificação em duas etapas — desative-a na IQ Option para conectar"
                elif "blocked" in raw or "ban" in raw:
                    msg = "Conta bloqueada ou acesso negado pela IQ Option"
                else:
                    msg = "Não foi possível autenticar na IQ Option. Tente novamente em instantes"
                self.last_error = msg
                raise BrokerError(f"Falha na autenticação: {msg}")
            await asyncio.to_thread(client.change_balance, mode)
            self.email, self._password, self.mode = email, password, mode
            self.client = client
            self.connected = True
            self.auto_reconnect = True
            self.suspended_pairs.clear()
            self.binary_currency_pairs.clear()
            self.binary_pair_status.clear()
            self.binary_pair_status_updated_at = 0.0
            self.last_error = None
            await self._persist_credentials()
            return float(await asyncio.to_thread(client.get_balance))

    async def disconnect(self, clear_credentials: bool = True):
        async with self.lock:
            if self.client:
                try:
                    await asyncio.to_thread(self.client.close)
                except Exception:
                    pass
            self.client = None
            self.email = None
            self._password = None
            self.connected = False
            self.suspended_pairs.clear()
            self.binary_pair_status.clear()
            self.binary_currency_pairs.clear()
            self.auto_reconnect = False
            import market

            market.clear_binary_currency_pairs()
            if clear_credentials:
                await self._clear_credentials()

    async def change_mode(self, mode: str):
        async with self.lock:
            if self.client and self.connected:
                await asyncio.to_thread(self.client.change_balance, mode)
            self.mode = mode

    async def _persist_credentials(self):
        if not self.email or not self._password:
            return
        try:
            from dbx import db
            await db.state.update_one(
                {"_id": "broker_credentials"},
                {"$set": {"email": self.email, "password": self._password, "mode": self.mode}},
                upsert=True,
            )
        except Exception as exc:
            logger.warning("não foi possível persistir credenciais da corretora: %s", exc)

    async def _clear_credentials(self):
        try:
            from dbx import db
            await db.state.delete_one({"_id": "broker_credentials"})
        except Exception as exc:
            logger.warning("não foi possível remover credenciais da corretora: %s", exc)

    async def restore_credentials(self):
        try:
            from dbx import db
            cred = await db.state.find_one({"_id": "broker_credentials"}, {"_id": 0})
        except Exception as exc:
            logger.warning("não foi possível restaurar conexão da corretora: %s", exc)
            return False
        if not cred:
            return False
        email = str(cred.get("email") or "")
        password = str(cred.get("password") or "")
        mode = str(cred.get("mode") or "PRACTICE")
        if not email or not password:
            return False
        try:
            await self.connect(email, password, mode)
            try:
                import market

                market.register_binary_currency_pairs(await self.discover_binary_currency_pairs())
            except BrokerError as exc:
                logger.warning("não foi possível restaurar os pares binários: %s", exc)
            return True
        except BrokerError as exc:
            self.last_error = str(exc)
            return False

    async def ensure_connected(self):
        if self.connected and self.client:
            try:
                ok = await asyncio.wait_for(
                    asyncio.to_thread(self.client.check_connect), timeout=15
                )
                if ok:
                    return True
            except Exception:
                pass
            self.connected = False
            self.client = None
        if not self.auto_reconnect:
            restored = await self.restore_credentials()
            if not restored:
                return False
            return True
        try:
            await self.connect(self.email or "", self._password or "", self.mode)
            return True
        except (BrokerError, Exception) as exc:
            self.last_error = str(exc)
            return False

    async def refresh_available_pairs(self, pairs: list[str]) -> set[str]:
        if not self.connected or not self.client:
            return set()
        async with self.lock:
            try:
                open_time = await asyncio.wait_for(
                    asyncio.to_thread(self.client.get_all_open_time), timeout=30
                )
            except Exception as exc:
                logger.warning("não foi possível consultar ativos disponíveis: %s", exc)
                return set(p for p in pairs if p not in self.suspended_pairs)

            def flatten(node, prefix=""):
                found = {}
                if isinstance(node, dict):
                    for key, value in node.items():
                        name = str(key).replace(" ", "")
                        if isinstance(value, dict) and "open" in value:
                            found[name.upper()] = bool(value["open"])
                        found.update(flatten(value, name))
                return found

            available_by_name = flatten(open_time)
            available = set()
            for pair in pairs:
                names = {pair.upper(), pair.replace("-OTC", "").upper()}
                states = [available_by_name[name] for name in names if name in available_by_name]
                if states:
                    if any(states):
                        available.add(pair)
                        self.suspended_pairs.discard(pair)
                        self.binary_pair_status[pair] = True
                    else:
                        self.suspended_pairs.add(pair)
                        self.binary_pair_status[pair] = False
            self.binary_pair_status_updated_at = time.monotonic()
            return available

    async def discover_binary_currency_pairs(self) -> list[str]:
        if not self.connected or not self.client:
            raise BrokerError("Conecte a IQ Option para consultar os pares binários")
        async with self.lock:
            try:
                open_time = await asyncio.wait_for(
                    asyncio.to_thread(self.client.get_all_open_time), timeout=30
                )
            except Exception as exc:
                raise BrokerError(f"Não foi possível consultar os pares binários: {exc}") from exc

        pair_pattern = re.compile(r"^[A-Z]{6}(?:-OTC)?$")
        pairs = set()
        status: dict[str, bool] = {}
        if isinstance(open_time, dict):
            for market_type in ("binary", "turbo"):
                assets = open_time.get(market_type)
                if not isinstance(assets, dict):
                    continue
                for name, details in assets.items():
                    normalized = str(name).replace(" ", "").upper()
                    if not pair_pattern.fullmatch(normalized) or normalized in CRYPTO_PAIRS:
                        continue
                    is_open = isinstance(details, dict) and details.get("open") is True
                    status[normalized] = status.get(normalized, False) or is_open
                    pairs.add(normalized)

        if not pairs:
            raise BrokerError("A IQ Option não retornou pares de moedas binários")
        self.binary_currency_pairs = pairs
        self.binary_pair_status = status
        self.binary_pair_status_updated_at = time.monotonic()
        self.suspended_pairs.difference_update(pair for pair, is_open in status.items() if is_open)
        self.suspended_pairs.update(pair for pair, is_open in status.items() if not is_open)
        return sorted(pairs)

    def binary_pair_is_open(self, pair: str, max_age_seconds: float = 90) -> bool:
        if time.monotonic() - self.binary_pair_status_updated_at > max_age_seconds:
            return False
        if pair in self.binary_pair_status:
            return self.binary_pair_status[pair]
        regular_pair = pair.removesuffix("-OTC")
        if regular_pair in self.binary_pair_status:
            return self.binary_pair_status[regular_pair]
        otc_pair = f"{pair}-OTC"
        if otc_pair in self.binary_pair_status:
            return self.binary_pair_status[otc_pair]
        return False

    async def balance(self) -> float:
        if not self.connected or not self.client:
            raise BrokerError("Corretora não conectada")
        async with self.lock:
            if not await asyncio.to_thread(self.client.check_connect):
                self.connected = False
                raise BrokerError("Conexão com a corretora perdida")
            return float(await asyncio.to_thread(self.client.get_balance))

    async def buy(self, pair: str, direction: str, amount: float, expiry_minutes: int) -> str:
        if not self.connected or not self.client:
            raise BrokerError("Corretora não conectada")
        if pair in self.binary_pair_status and (
            time.monotonic() - self.binary_pair_status_updated_at > 90
        ):
            await self.refresh_available_pairs([pair])
        if pair in self.binary_pair_status and not self.binary_pair_is_open(pair):
            message = f"Ativo {pair} fechado ou suspenso pela corretora; entrada não enviada"
            self.suspended_pairs.add(pair)
            self.last_error = message
            raise BrokerError(message)
        if pair in self.suspended_pairs:
            message = f"Ativo {pair} suspenso pela corretora; entrada não enviada"
            self.last_error = message
            raise BrokerError(message)
        async with self.lock:
            try:
                if not await asyncio.to_thread(self.client.check_connect):
                    self.connected = False
                    self.last_error = "Conexão com a corretora perdida"
                    raise BrokerError(self.last_error)
                ok, order_id = await asyncio.to_thread(
                    self.client.buy, amount, pair, direction.lower(), expiry_minutes
                )
            except BrokerError:
                raise
            except Exception as exc:
                self.last_error = f"Falha ao enviar ordem à IQ Option: {exc}"
                raise BrokerError(self.last_error) from exc
            if not ok or not order_id:
                raw_message = str(order_id or "")
                unavailable_markers = (
                    "suspended",
                    "suspenso",
                    "not available at the moment",
                    "asset is not available",
                    "ativo indisponível",
                    "temporarily unavailable",
                    "indisponível",
                )
                raw_lower = raw_message.lower()
                if any(marker in raw_lower for marker in unavailable_markers):
                    self.suspended_pairs.add(pair)
                    self.last_error = self.format_broker_error(raw_message, pair)
                else:
                    self.last_error = self.format_broker_error(raw_message, pair)
                raise BrokerError(self.last_error)
            self.last_error = None
            return str(order_id)

    def format_broker_error(self, raw_message: str, pair: str | None = None) -> str:
        raw = str(raw_message or "")
        raw_lower = raw.lower()
        if "insufficient" in raw_lower or "saldo insuficiente" in raw_lower:
            return "Saldo insuficiente na corretora para esta entrada"
        if "not available at the moment" in raw_lower or "asset is not available" in raw_lower:
            asset = f" {pair}" if pair else ""
            return f"Ativo{asset} indisponível no momento pela corretora; entrada não enviada"
        if "suspended" in raw_lower or "suspenso" in raw_lower:
            asset = f" {pair}" if pair else ""
            return f"Ativo{asset} suspenso pela corretora; entrada não enviada"
        if "invalid_credentials" in raw_lower or "wrong credentials" in raw_lower:
            return "E-mail ou senha incorretos"
        if not raw:
            return "Ordem rejeitada pela corretora"
        return f"Ordem rejeitada pela corretora: {raw}"

    async def result(self, order_id: str) -> float:
        if not self.connected or not self.client:
            raise BrokerError("Corretora não conectada")
        async with self.lock:
            return float(
                await asyncio.wait_for(
                    asyncio.to_thread(self.client.check_win_v3, int(order_id)), timeout=90
                )
            )

    async def candles(self, pair: str, count: int = 120, size: int = 300, include_forming: bool = False):
        """Candles direto do feed da corretora (necessário para pares OTC).
        size em segundos por vela (300 = 5 min)."""
        import time as _time

        import pandas as pd

        if not self.connected or not self.client:
            raise BrokerError("Corretora não conectada")
        candles_by_timestamp = {}
        end_time = _time.time()
        async with self.lock:
            while len(candles_by_timestamp) < count:
                page_size = min(1000, count - len(candles_by_timestamp))
                page = await asyncio.wait_for(
                    asyncio.to_thread(self.client.get_candles, pair, size, page_size, end_time),
                    timeout=90,
                )
                if not page:
                    break
                valid_timestamps = []
                for candle in page:
                    try:
                        timestamp = float(candle["from"])
                    except (KeyError, TypeError, ValueError):
                        continue
                    candles_by_timestamp[timestamp] = candle
                    valid_timestamps.append(timestamp)
                if not valid_timestamps:
                    break
                oldest = min(valid_timestamps)
                if oldest >= end_time:
                    break
                end_time = oldest - 1
                if len(page) < page_size:
                    break
        if not candles_by_timestamp:
            raise BrokerError(f"Sem candles da corretora para {pair}")
        rows = []
        for c in candles_by_timestamp.values():
            try:
                rows.append(
                    {
                        "ts": pd.to_datetime(float(c["from"]), unit="s", utc=True),
                        "Open": float(c["open"]),
                        "High": float(c.get("max", c["open"])),
                        "Low": float(c.get("min", c["open"])),
                        "Close": float(c["close"]),
                    }
                )
            except (KeyError, TypeError, ValueError):
                continue
        if len(rows) < 60:
            raise BrokerError(f"Candles insuficientes para {pair}")
        df = pd.DataFrame(rows).set_index("ts").sort_index()
        df = df[~df.index.duplicated(keep="last")]
        return df if include_forming else df.iloc[:-1]


broker_manager = BrokerManager()
