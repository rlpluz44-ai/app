export type Direction = "CALL" | "PUT";

export interface AppConfig {
  auto_trade: boolean;
  bankroll: number;
  stake: number;
  payout: number;
  max_daily_loss: number;
  expiry_minutes: number;
  min_confidence: number;
  aggressive_mode: boolean;
  pairs: string[];
  timeframe: string;
  account_mode: "PRACTICE" | "REAL";
  broker_email: string | null;
  schedule_enabled: boolean;
  daily_profit_target: number;
  soros_enabled: boolean;
  sell_on_red_candle: boolean;
  schedule: { start: string; end: string }[];
  updated_at: string;
}

export interface Signal {
  signal_id: string;
  pair: string;
  direction: Direction;
  confidence: number;
  price: number;
  candle_at: string | null;
  indicators: Record<string, number | string>;
  status: "pending" | "executed" | "expired" | "no_trade" | "failed";
  error?: string | null;
  trade_id: string | null;
  broker?: "simulated" | "iqoption" | null;
  mode?: string | null;
  order_id?: string | null;
  created_at: string;
  expires_at: string;
}

export interface Trade {
  trade_id: string;
  signal_id: string | null;
  pair: string;
  direction: Direction;
  amount: number;
  broker: "simulated" | "iqoption";
  mode: string;
  status: "open" | "won" | "lost" | "draw" | "error";
  payout: number;
  entry_price: number | null;
  exit_price: number | null;
  profit: number | null;
  order_id: string | null;
  soros_level?: number;
  opened_at: string;
  expires_at: string;
  closed_at: string | null;
}

export interface NeuralModelInfo {
  key: string;
  pair: string;
  timeframe: string;
  accuracy: number;
  samples: number;
  selective_accuracy?: number;
  coverage?: number;
  threshold?: number;
  selective_samples?: number;
  version?: number;
  trained_at: string;
}

export interface NeuralStatus {
  models: NeuralModelInfo[];
  training: boolean;
  progress: string;
}

export interface BrokerStatus {
  connected: boolean;
  broker: string;
  email: string | null;
  mode: string;
  balance: number | null;
  simulated_balance: number;
  last_error: string | null;
}

export interface Quote {
  price: number | null;
  change_pct: number | null;
  fresh: boolean;
}

export interface Candle {
  time: string;
  open: number;
  high: number;
  low: number;
  close: number;
}

export interface Stats {
  balance: number;
  simulated: boolean;
  daily_pl: number;
  win_rate: number;
  wins: number;
  losses: number;
  total: number;
  neural_performance: {
    wins: number;
    losses: number;
    draws: number;
    samples: number;
    win_rate: number;
  };
  open_trades: number;
  equity_curve: number[];
  recent_trades: Trade[];
}

export interface NeuralScanStatus {
  scan: {
    at: string | null;
    candle_at: string | null;
    note: string;
    best: string | null;
    opened: string[];
    pairs: {
      pair: string;
      direction: string | null;
      confidence: number;
      decisao: string;
      indicators?: Record<string, unknown>;
    }[];
  };
  broker_time: number;
  clock_source: string;
  clock_offset_ms: number;
  next_candle_in: number;
  timeframe: string;
  entry_window_seconds: number;
  max_entries_per_candle: number;
}
