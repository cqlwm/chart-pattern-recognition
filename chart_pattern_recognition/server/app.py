"""图表与交易系统 FastAPI 应用：lifespan 与路由装配。"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from ..market.binance import close_shared_client, start_keepalive, stop_keepalive
from .arena import router as arena_router
from .audit import router as audit_router
from .chart_api import router as chart_router
from .convergence import router as convergence_router
from .demo_alpha_zigzag import router as demo_router
from .query_api import health_router as query_health_router
from .query_api import router as query_router
from .replay_api import router as replay_router
from .research_api import router as research_router
from .review import router as review_router
from .social import router as social_router
from .trading import router as trading_router


@asynccontextmanager
async def _lifespan(_: FastAPI) -> AsyncGenerator[None]:
    start_keepalive()
    yield
    stop_keepalive()
    close_shared_client()


app = FastAPI(
    title="Chart Pattern Recognition API",
    version="0.1.0",
    lifespan=_lifespan,
)
app.include_router(arena_router)
app.include_router(audit_router)
app.include_router(convergence_router)
app.include_router(demo_router)
app.include_router(review_router)
app.include_router(trading_router)
app.include_router(query_health_router)
app.include_router(query_router)
app.include_router(chart_router)
app.include_router(research_router)
app.include_router(replay_router)
app.include_router(social_router)
