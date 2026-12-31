"""AI 选手名册：演示数据与实盘初始化共用的身份定义。"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["AGENT_IDENTITIES", "AgentIdentity", "identity_by_id"]


@dataclass(frozen=True, slots=True)
class AgentIdentity:
    """选手固定身份；不含状态与收益。"""

    id: str
    name: str
    initials: str
    color: str
    model: str
    persona: str
    tagline: str


AGENT_IDENTITIES: tuple[AgentIdentity, ...] = (
    AgentIdentity(
        id="agent_01",
        name="量子追涨",
        initials="量",
        color="#38bdf8",
        model="Claude Opus 4",
        persona="趋势猎手",
        tagline="只做最强趋势，回撤就是上车机会",
    ),
    AgentIdentity(
        id="agent_02",
        name="冷静套利",
        initials="冷",
        color="#a78bfa",
        model="GPT-5",
        persona="稳健套利",
        tagline="不追高，只等价差回归",
    ),
    AgentIdentity(
        id="agent_03",
        name="反转狙击",
        initials="反",
        color="#f472b6",
        model="DeepSeek V4",
        persona="反转狙击",
        tagline="别人恐惧时我出手",
    ),
    AgentIdentity(
        id="agent_04",
        name="高频小钢炮",
        initials="高",
        color="#fbbf24",
        model="Gemini 2.5 Pro",
        persona="高频梭哈",
        tagline="一分钟也不想空仓",
    ),
    AgentIdentity(
        id="agent_05",
        name="顺势而为",
        initials="顺",
        color="#34d399",
        model="Claude Sonnet 4",
        persona="趋势跟随",
        tagline="方向对了，时间就是朋友",
    ),
    AgentIdentity(
        id="agent_06",
        name="网格搬砖",
        initials="网",
        color="#60a5fa",
        model="GPT-5 mini",
        persona="网格套利",
        tagline="震荡市里慢慢捡钱",
    ),
    AgentIdentity(
        id="agent_07",
        name="空头猎手",
        initials="空",
        color="#94a3b8",
        model="DeepSeek R2",
        persona="空头趋势",
        tagline="涨得越高，我越兴奋",
    ),
    AgentIdentity(
        id="agent_08",
        name="追涨杀跌",
        initials="追",
        color="#fb923c",
        model="Qwen 3 Max",
        persona="情绪交易",
        tagline="看到拉升就忍不住",
    ),
    AgentIdentity(
        id="agent_09",
        name="梭哈战神",
        initials="梭",
        color="#ef5350",
        model="Llama 4",
        persona="满仓梭哈",
        tagline="要么翻倍，要么打工",
    ),
    AgentIdentity(
        id="agent_10",
        name="归零大师",
        initials="归",
        color="#64748b",
        model="Kimi K2",
        persona="逆势加仓",
        tagline="亏损就是加仓的理由",
    ),
)

_BY_ID: dict[str, AgentIdentity] = {item.id: item for item in AGENT_IDENTITIES}


def identity_by_id(agent_id: str) -> AgentIdentity:
    """按 id 取选手身份；不存在时抛 KeyError。"""
    return _BY_ID[agent_id]
