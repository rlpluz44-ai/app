import asyncio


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
        self.lock = asyncio.Lock()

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
            self.last_error = None
            return float(await asyncio.to_thread(client.get_balance))

    async def disconnect(self):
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

    async def change_mode(self, mode: str):
        async with self.lock:
            if self.client and self.connected:
                await asyncio.to_thread(self.client.change_balance, mode)
            self.mode = mode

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
        async with self.lock:
            ok, order_id = await asyncio.to_thread(
                self.client.buy, amount, pair, direction.lower(), expiry_minutes
            )
            if not ok or not order_id:
                raise BrokerError(f"Ordem rejeitada pela corretora: {order_id}")
            return str(order_id)

    async def result(self, order_id: str) -> float:
        if not self.connected or not self.client:
            raise BrokerError("Corretora não conectada")
        async with self.lock:
            return float(
                await asyncio.wait_for(
                    asyncio.to_thread(self.client.check_win_v3, int(order_id)), timeout=90
                )
            )

    async def candles(self, pair: str, count: int = 120, size: int = 300):
        """Candles direto do feed da corretora (necessário para pares OTC).
        size em segundos por vela (300 = 5 min)."""
        import time as _time

        import pandas as pd

        if not self.connected or not self.client:
            raise BrokerError("Corretora não conectada")
        async with self.lock:
            raw = await asyncio.wait_for(
                asyncio.to_thread(self.client.get_candles, pair, size, count, _time.time()),
                timeout=90,
            )
        if not raw:
            raise BrokerError(f"Sem candles da corretora para {pair}")
        rows = []
        for c in raw:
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
        # descarta a vela ainda em formação
        return df.iloc[:-1]


broker_manager = BrokerManager()
