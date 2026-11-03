"""最小示例：用 plotext 在终端画 100 根 K 线。

数据取自本地缓存 `.data/klines/spot/BTCUSDT_1d.parquet`，不访问网络。

运行：`uv run python demos/plotext_demo.py`
"""

from __future__ import annotations

from pathlib import Path

import plotext as plt
from pandas import DataFrame, read_parquet

BARS = 100
CACHE = (
    Path(__file__).resolve().parents[1]
    / ".data"
    / "klines"
    / "spot"
    / "BTCUSDT_1d.parquet"
)


def load_candles(bars: int = BARS) -> DataFrame:
    """读取缓存中最近的 `bars` 根 K 线，按时间升序。"""
    if not CACHE.exists():
        raise SystemExit(f"找不到 K 线缓存：{CACHE}")
    frame = read_parquet(CACHE).sort_values("time").tail(bars).reset_index(drop=True)
    if len(frame) < bars:
        raise SystemExit(f"缓存只有 {len(frame)} 根 K 线，不足 {bars} 根")
    return frame


def main() -> None:
    frame = load_candles()

    fig = plt.figure
    fig.clear()
    fig.theme("dark")
    # 缓存里的 time 是 epoch 秒；origin=0 让刻度按真实日期显示。
    fig.date("x").activate(form="%Y-%m-%d", origin=0, zone=0)
    fig.plot_size(110, 28)

    signal = fig.candlestick(
        {
            "date": frame["time"].tolist(),
            "open": frame["open"].tolist(),
            "high": frame["high"].tolist(),
            "low": frame["low"].tolist(),
            "close": frame["close"].tolist(),
        }
    )
    fig.draw(signal)
    fig.title(f"BTCUSDT 1d · 最近 {len(frame)} 根")
    fig.label("price", "y")
    fig.show()


if __name__ == "__main__":
    main()
