"""Routing extension boundary. No language recognition is active in manual mode."""
from dataclasses import dataclass
from typing import Literal, Protocol


@dataclass(frozen=True)
class RoutingRequest:
    text: str
    source: str = "chat"


@dataclass(frozen=True)
class RoutingDecision:
    route: Literal["framework", "dot"]
    reason: str


class RoutingPolicy(Protocol):
    """Future policies implement this contract; not selectable from user input."""
    def decide(self, request: RoutingRequest) -> RoutingDecision: ...


@dataclass(frozen=True)
class ManualRoutingPolicy:
    mode: Literal["off", "force"] = "off"

    def __post_init__(self):
        if self.mode not in ("off", "force"):
            raise ValueError("Only manual off/force policies are enabled")

    def decide(self, request: RoutingRequest) -> RoutingDecision:
        if self.mode == "force":
            return RoutingDecision("dot", "用户已开启强制转发")
        return RoutingDecision("framework", "转发开关已关闭，本地回答")


def route_request(request: RoutingRequest, policy: RoutingPolicy) -> RoutingDecision:
    decision = policy.decide(request)
    if decision.route not in ("framework", "dot"):
        raise ValueError("Unknown routing policy decision")
    return decision
