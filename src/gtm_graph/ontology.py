"""The graph's controlled vocabulary: which node types exist and how they may relate.

Every fact written to the store is checked against RELATIONS, so a typo or a
made-up relation fails loudly instead of becoming a silent new edge type.
"""

from dataclasses import dataclass
from typing import Final, Literal

NodeType = Literal["account", "icp", "play", "objective"]
NODE_TYPES: Final[frozenset[str]] = frozenset({"account", "icp", "play", "objective"})

SourceKind = Literal["web_research", "vendor", "strategy", "manual"]
SOURCE_KINDS: Final[frozenset[str]] = frozenset(
    {"web_research", "vendor", "strategy", "manual"}
)

SignalKind = Literal[
    "hiring", "funding", "leadership_change", "incident", "product_launch"
]
SIGNAL_KINDS: Final[frozenset[str]] = frozenset(
    {"hiring", "funding", "leadership_change", "incident", "product_launch"}
)


@dataclass(frozen=True)
class Relation:
    """One allowed relation. `object_type` None means the object is a value."""

    subject_type: NodeType
    object_type: NodeType | None
    description: str


RELATIONS: Final[dict[str, Relation]] = {
    # Account layer: facts about a company, each with its own source.
    "industry": Relation("account", None, "The account's industry, lowercase."),
    "employee_count": Relation("account", None, "Headcount as an integer."),
    "uses_tech": Relation("account", None, "A data tool the account uses."),
    "signal": Relation("account", None, "A dated event: hiring, funding, etc."),
    # Strategy layer: how plays, ICPs and objectives connect.
    "serves_objective": Relation("play", "objective", "The goal a play advances."),
    "applies_to_icp": Relation("play", "icp", "An ICP the play is meant for."),
    # Derived: written by the reasoning step, not by research.
    "matches_icp": Relation("account", "icp", "The account fits this ICP."),
}
