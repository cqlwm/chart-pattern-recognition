"""CLI demo：用 ETH 2026-10-27 的 case study 跑通 P3-paper + P4 monitor。

用法：
    uv run python -m chart_pattern_recognition.paper_demo

只读公开行情，不写日志、不产生 live 授权。
"""

from __future__ import annotations

from .analysis.cases import ETH_CASE_INTENT, eth_case_card
from .analysis.paper_monitor import PaperOutcome, monitor_trade
from .instruments import Instrument, Market
from .server.binance import fetch_ohlcv


def main() -> None:
    card = eth_case_card()
    result = fetch_ohlcv(Instrument(Market.SPOT, "ETHUSDT"), "15m", 1000)
    frame = result.frame
    monitor = monitor_trade(card, frame)
    last_close = float(frame["close"].iloc[-1])
    current_r = card.direction * (last_close - card.entry_price) / card.risk

    print("H1_MTF_REVERSAL · paper card")
    print(
        f"entry {card.entry_price:.2f} | stop {card.stop_price:.2f} | "
        f"target {card.target_price:.2f} | R:R {card.r_multiple:.2f}"
    )
    print(f"mode={card.mode.value} | evidence={card.evidence_tier} | {card.warning}")
    print(
        f"outcome={monitor.outcome.value} | bars={monitor.bars_held} | "
        f"MFE={monitor.mfe_r:+.2f}R | MAE=-{monitor.mae_r:.2f}R | "
        f"current={current_r:+.2f}R"
    )
    if monitor.outcome is not PaperOutcome.OPEN:
        print(
            f"exit={monitor.exit_price:.2f} | "
            f"r_gross={monitor.r_gross:+.2f} | r_net={monitor.r_net:+.2f}"
        )
    else:
        print(f"entry_time in case={ETH_CASE_INTENT.entry_time} | last_close={last_close:.2f}")


if __name__ == "__main__":
    main()
