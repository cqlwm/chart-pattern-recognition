"""冻结窗口验收：引擎必须复现离线报告的口径。

默认跳过（需要 `.data/klines/spot/` 的两年语料，跑一次约 20 秒）：

```bash
CPR_ACCEPTANCE=1 uv run pytest tests/test_strategy_acceptance.py -q
```
"""

from __future__ import annotations

import os
from datetime import UTC, datetime

import pytest

from chart_pattern_recognition.core.instruments import Instrument, Market
from chart_pattern_recognition.evaluation.alpha_breakout_5m import (
    SYMBOLS,
    build_trades,
    load_5m,
)
from chart_pattern_recognition.strategy import BacktestQuery, run_query

_START = datetime(2024, 11, 1, tzinfo=UTC)
_END = datetime(2025, 11, 1, tzinfo=UTC)

pytestmark = pytest.mark.skipif(
    os.environ.get("CPR_ACCEPTANCE") != "1",
    reason="验收测试需要本地 5m 语料，设置 CPR_ACCEPTANCE=1 后运行",
)


def test_full_window_matches_legacy_flip_report() -> None:
    for symbol in SYMBOLS:
        run = run_query(
            BacktestQuery(
                strategy_id="alpha_breakout_flip",
                instrument=Instrument(Market.SPOT, symbol),
                interval="5m",
                segment="full",
                start=_START,
                end=_END,
            )
        )
        frame = load_5m(symbol, _START, _END)
        legacy = build_trades(symbol, frame)

        assert run.stats.n == len(legacy), f"{symbol} 成交数不一致"
        assert run.stats.total_net == pytest.approx(
            sum(trade.net for trade in legacy), rel=1e-9
        ), f"{symbol} 总收益不一致"
