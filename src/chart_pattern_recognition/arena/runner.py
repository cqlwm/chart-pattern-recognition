"""tick 引擎常驻运行器：轮询行情、补跑缺失 tick、自动切换 live 状态。"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping

from .bootstrap import initialize_live
from .config import ArenaConfig
from .engine import ArenaEngine, TickReport
from .enums import ArenaDataMode
from .errors import ArenaEngineError
from .feed import TickFeed
from .models import MarketBar
from .store import ArenaStore

__all__ = ["ArenaRunner"]

logger = logging.getLogger(__name__)


class ArenaRunner:
    """把行情 feed 接到 ArenaEngine；负责 live 初始化与缺失 tick 补跑。"""

    def __init__(
        self,
        store: ArenaStore,
        feed: TickFeed,
        config: ArenaConfig | None = None,
        *,
        clock: Callable[[], int] | None = None,
        catchup_bars: int = 120,
    ) -> None:
        self._store = store
        self._feed = feed
        self._config = config if config is not None else ArenaConfig()
        self._clock = clock if clock is not None else (lambda: int(time.time()))
        self._catchup_bars = max(catchup_bars, 1)
        self._engine = ArenaEngine(store, self._config)

    def reset(self, now: int | None = None) -> None:
        """清空游戏库并按当前行情重建 live 赛季。"""
        current = now if now is not None else self._clock()
        history: dict[str, tuple[MarketBar, ...]] = {}
        for symbol in self._config.symbols:
            history[symbol] = tuple(
                self._feed.closed_bars(symbol, self._config.history_bars)
            )
        initialize_live(
            self._store,
            self._config,
            now=current,
            history=history,
        )

    def ensure_initialized(self, now: int | None = None) -> bool:
        """库为空、无 state 或仍为 demo 时自动初始化为 live；返回是否执行了初始化。"""
        state = self._store.state()
        if (
            state is not None
            and state.data_mode is ArenaDataMode.LIVE
            and not self._store.is_empty()
        ):
            return False
        self.reset(now)
        return True

    def run_once(self, now: int | None = None) -> list[TickReport]:
        """拉取最新已收盘 1m K 线，按时间顺序补跑所有新 tick。"""
        current = now if now is not None else self._clock()
        if self.ensure_initialized(current):
            return []
        state = self._store.state()
        if state is None:
            raise ArenaEngineError("游戏库尚未初始化为 live 模式")
        last_bar_time = state.last_bar_time
        bars_by_symbol: dict[str, dict[int, MarketBar]] = {}
        for symbol in self._config.symbols:
            bars = self._feed.closed_bars(symbol, self._catchup_bars)
            bars_by_symbol[symbol] = {
                bar.ts: bar
                for bar in bars
                if bar.ts + self._config.tick_seconds <= current
            }
        if not bars_by_symbol:
            return []
        key_sets = [set(by_ts.keys()) for by_ts in bars_by_symbol.values()]
        common: set[int] = set(key_sets[0])
        for other in key_sets[1:]:
            common &= other
        timestamps = sorted(
            ts
            for ts in common
            if last_bar_time is None or ts > last_bar_time
        )
        reports: list[TickReport] = []
        funding_rates: Mapping[str, float] | None = None
        for ts in timestamps:
            tick_bars = {
                symbol: bars_by_symbol[symbol][ts]
                for symbol in self._config.symbols
            }
            tick_time = ts + self._config.tick_seconds
            if (
                tick_time % self._config.funding_interval_seconds == 0
                and funding_rates is None
            ):
                funding_rates = self._feed.funding_rates(
                    self._config.symbols
                )
            reports.append(self._engine.process_tick(tick_bars, funding_rates))
        return reports

    def run_forever(self, poll_seconds: float = 2.0) -> None:
        """常驻轮询；单轮失败记录日志但不终止进程。"""
        logger.info("arena runner started")
        try:
            while True:
                try:
                    reports = self.run_once()
                    for report in reports:
                        logger.info(
                            "arena tick %s filled=%d rejected=%d trades=%d",
                            report.tick_time,
                            report.filled_orders,
                            report.rejected_orders,
                            report.closed_trades,
                        )
                except Exception:
                    logger.exception("arena tick 处理失败")
                time.sleep(poll_seconds)
        except KeyboardInterrupt:
            logger.info("arena runner stopped")
