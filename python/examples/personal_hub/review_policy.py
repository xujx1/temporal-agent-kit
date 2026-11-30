"""Allow-listed review policy tool and its validated argument type."""

from typing import Literal

from pydantic import BaseModel, ConfigDict

from temporal_agent_kit import agent


class PolicyQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    topic: Literal["damaged", "delivery", "general"]


@agent.activity_tool_defn(inherently_safe=True)
async def lookup_policy(topic: str) -> str:
    """Look up the approved wording for a customer review."""
    return {
        "damaged": "请客户通过订单客服提供破损照片和订单号，由客服核实处理。",
        "delivery": "请客户通过订单客服查询物流进度，避免承诺具体到货时间。",
        "general": "感谢反馈，如需协助请通过订单客服联系我们。",
    }[PolicyQuery(topic=topic).topic]
