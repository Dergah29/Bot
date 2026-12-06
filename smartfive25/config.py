from dataclasses import dataclass, field

STRATEGIES = ('S0', 'S1', 'S2', 'S3', 'S4', 'S5', 'S6', 'S7', 'Q1', 'G1', 'D1', 'S0F')
# data each strategy needs at decision time; a strategy is skipped (and the reason logged) if any is missing or stale
NEEDS = {'S0': ('h1', 'oi'), 'S1': ('h1',), 'S2': ('h1',), 'S3': ('h1',), 'S4': ('h1', 'taker'), 'S5': ('h1', 'oi', 'funding'),
         'S6': ('h1', 'm5', 'm1'), 'S7': ('h1', 'oi'), 'Q1': ('h1', 'm1', 'taker'), 'G1': ('h1', 'm1'), 'D1': ('h1', 'oi'), 'S0F': ('h1', 'oi', 'm5')}

@dataclass
class Cfg:
    symbols: tuple = ('BTCUSDC', 'ETHUSDC', 'SOLUSDC', 'BNBUSDC', 'XRPUSDC')
    strategies: tuple = ('S0', 'S3', 'S5', 'S7')   # S1, S2, S4, S6 rejected (see V25 report); each runs in its OWN virtual account
    leverage: int = 125                 # exchange setting (cross); a MARGIN requirement, not a sizing input
    max_margin: float = 50.0            # HARD CAP on margin per trade -> max notional 6250
    equity: float = 500.0
    risk_pct: float = 0.01              # 1R = 1 % of equity
    z_thr: float = 1.5
    z_win: int = 500
    atr_mult: float = 1.5
    tp_R: float = 1.5
    ttl_min: int = 3
    max_hold_min: int = 1440
    stop_min: float = 0.003
    stop_max: float = 0.03
    maker_bps: float = 0.0              # USDC-M maker; verify on the account fee page
    taker_bps: float = 4.0
    slip_bps: float = 2.0
    fill_through_bps: float = 0.0       # maker fill needs price to trade THROUGH the limit by this much (queue-position proxy)
    max_cost_R: float = 0.25
    vol_halve: float = 1.4
    max_trades_day: int = 2               # 0 = no daily trade-count limit
    max_positions: int = 1
    day_stop_R: float = -2.0
    week_stop_R: float = -4.0
    loss_cap: float = 100.0             # cumulative realized loss -> permanent halt (manual reset only)
    loss_cap_mode: str = 'gross'          # 'gross' = sum of losing trades, 'net' = net realized PnL <= -loss_cap
    risk_usdc: float = 0.0                # >0: fixed max loss per trade in quote currency (overrides risk_pct)
    trail_be_R: float = 0.0               # >0: move stop to breakeven at +trail_be_R, then trail
    trail_R: float = 1.0                  # trailing distance in R
    kill_n: int = 50
    mmr: float = 0.004                  # maintenance margin rate assumption (lowest tier, approx.)
    liq_buffer: float = 2.0             # liquidation distance must be >= 2 x stop distance
    live_enabled: bool = False          # never True in V25
    qty_step: dict = field(default_factory=lambda: {'BTC': 0.001, 'ETH': 0.001, 'SOL': 1.0, 'BNB': 0.01, 'XRP': 0.1})
    min_notional: dict = field(default_factory=lambda: {'BTC': 50.0, 'ETH': 20.0, 'SOL': 5.0, 'BNB': 5.0, 'XRP': 5.0})
    oi_max_age_s: int = 1800
    monitor: bool = True                # 1m/5m/15m/1h structure snapshot (monitoring only, no trading effect)
    monitor_every_min: int = 1            # OI snapshot older than this at decision time -> data_missing
    def __post_init__(self): self.validate()
    def validate(self):
        assert not self.live_enabled, 'V25 is shadow-only'
        assert 0 < self.risk_pct <= 0.02, 'risk per trade must be in (0, 2 %]'
        assert 0 <= self.risk_usdc <= 25, 'fixed risk per trade must be <= 25'
        assert self.max_margin * self.leverage <= 6250 + 1e-9, 'max notional above 6250'
        assert 0 < self.stop_min < self.stop_max <= 0.05 and self.tp_R > 0 and self.ttl_min >= 1
        assert self.day_stop_R < 0 and self.week_stop_R < 0 and self.loss_cap > 0 and self.max_trades_day >= 0 and 1 <= self.max_positions <= 3 and self.loss_cap_mode in ('gross', 'net')
        assert set(self.strategies) <= set(STRATEGIES), 'unknown strategy'
    @property
    def exit_cost_bps(self): return self.taker_bps + self.slip_bps
    @property
    def max_notional(self): return self.max_margin * self.leverage
