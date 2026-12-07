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


# The business function a signal is about. Shared by the extraction schema
# (what research may write) and the strategy validator (what plays may match),
# so producer and consumer can't drift apart. "engineering_technology" from one
# run and "data_engineering" in a play would otherwise never match.
FUNCTIONS: Final[tuple[str, ...]] = (
    "data",
    "data_engineering",
    "analytics",
    "engineering",
    "product",
    "sales",
    "marketing",
    "finance",
    "executive",
    "other",
)


# Industries an account can be filed under. Same contract as FUNCTIONS: ICPs
# match on these exact words, so research may only write these words.
INDUSTRIES: Final[tuple[str, ...]] = (
    "software",
    "internet",
    "fintech",
    "banking",
    "insurance",
    "healthcare",
    "ecommerce",
    "media",
    "other",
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
}

# ICP fit is not a stored relation: reasoning.py computes it when asked, because
# a stored fit would go stale the moment a new headcount or strategy edit landed.

# What happened when a play was run. Recorded per account, play and ICP.
OUTCOMES: Final[tuple[str, ...]] = ("success", "failure")
