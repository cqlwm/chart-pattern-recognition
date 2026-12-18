"""live 赛季初始化：清空演示数据，建立账户、统计、配置与历史 K 线。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from .config import (
    DEFAULT_AGENT_MAX_STEPS,
    DEFAULT_AGENT_MODEL_ID,
    DEFAULT_AGENT_PROVIDER_ID,
    ArenaConfig,
)
from .enums import AgentStatus, ArenaDataMode, LeaderboardPeriod
from .models import (
    Agent,
    AgentConfig,
    ArenaState,
    MarketBar,
    PeriodStat,
    Season,
)
from .roster import AGENT_IDENTITIES
from .store import ArenaStore

__all__ = ["initialize_live"]

_SEASON_ID = "season_live_01"
_SEASON_NAME = "Season 01"


def initialize_live(
    store: ArenaStore,
    config: ArenaConfig,
    *,
    now: int,
    history: Mapping[str, Sequence[MarketBar]] | None = None,
) -> None:
    """清空游戏库并建立 live 初始状态；`history` 为已收盘 1m K 线。"""
    store.clear_all()

    bars = [
        bar
        for symbol in config.symbols
        for bar in (history or {}).get(symbol, ())
    ]
    last_bar_time: int | None = None
    benchmark_start: float | None = None
    if bars:
        last_bar_time = max(bar.ts for bar in bars)
        world_time = last_bar_time + config.tick_seconds
        btc_bars = list((history or {}).get("BTCUSDT", ()))
        if btc_bars:
            benchmark_start = btc_bars[-1].close
    else:
        world_time = now - now % config.tick_seconds

    store.save_season(
        Season(
            id=_SEASON_ID,
            name=_SEASON_NAME,
            day=1,
            started_at=world_time,
            tick_seconds=config.tick_seconds,
        )
    )
    for index, identity in enumerate(AGENT_IDENTITIES):
        agent_config = store.get_agent_config(identity.id)
        if agent_config is None:
            agent_config = AgentConfig(
                agent_id=identity.id,
                provider=DEFAULT_AGENT_PROVIDER_ID,
                model=DEFAULT_AGENT_MODEL_ID,
                system_prompt=None,
                enabled=True,
                cadence_ticks=1,
                temperature=None,
                max_steps=DEFAULT_AGENT_MAX_STEPS,
            )
            store.save_agent_config(agent_config)
        model_entry = store.get_model(agent_config.provider, agent_config.model)
        display_model = (
            model_entry.display_name if model_entry is not None else identity.model
        )
        store.insert_agent(
            Agent(
                id=identity.id,
                name=identity.name,
                initials=identity.initials,
                color=identity.color,
                model=display_model,
                persona=identity.persona,
                tagline=identity.tagline,
                status=AgentStatus.TRADING,
                initial_balance=config.initial_balance,
                balance=config.initial_balance,
                equity=config.initial_balance,
                streak=0,
                created_at=world_time,
            )
        )
        for period in LeaderboardPeriod:
            store.upsert_period_stat(
                PeriodStat(
                    agent_id=identity.id,
                    period=period,
                    pnl=0.0,
                    pnl_pct=0.0,
                    max_drawdown_pct=0.0,
                    win_rate=0.0,
                    profit_factor=0.0,
                    trades_count=0,
                    previous_rank=index + 1,
                )
            )
        store.insert_equity_point(identity.id, world_time, config.initial_balance)
    store.insert_benchmark_point(world_time, config.initial_balance)
    if bars:
        store.upsert_bars(bars)
    store.save_state(
        ArenaState(
            data_mode=ArenaDataMode.LIVE,
            world_time=world_time,
            last_bar_time=last_bar_time,
            benchmark_start=benchmark_start,
            updated_at=now,
        )
    )
