"""Data classes for formalism-agnostic SMC analysis."""

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple


@dataclass(frozen=True)
class CallGraphEdge:
    caller: str
    callee: str
    is_dynamic: bool = False


@dataclass
class CallGraph:
    nodes: Set[str] = field(default_factory=set)
    edges: List[CallGraphEdge] = field(default_factory=list)
    adjacency: Dict[str, Set[str]] = field(default_factory=dict)
    derived_function_nodes: Set[str] = field(default_factory=set)

    def add_edge(self, caller: str, callee: str, is_dynamic: bool = False):
        self.nodes.add(caller)
        self.nodes.add(callee)
        self.edges.append(CallGraphEdge(caller, callee, is_dynamic))
        self.adjacency.setdefault(caller, set()).add(callee)

    def callees(self, node: str) -> Set[str]:
        return self.adjacency.get(node, set())

    def callers(self, node: str) -> Set[str]:
        return {e.caller for e in self.edges if e.callee == node}

    def leaves(self) -> Set[str]:
        return {n for n in self.nodes
                if n not in self.adjacency or not self.adjacency[n]}


@dataclass
class Entity:
    name: str
    rule_names: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class SchedulingWrite:
    source_entity: str
    target_entity: str
    form: str  # "naming", "enabling", "timing", "output"
    delay: float = 0.0
    source_rule: str = ""
    detail: str = ""


@dataclass
class InteractionEdge:
    source: str
    target: str
    weight: float
    write_forms: List[str] = field(default_factory=list)


@dataclass
class InteractionGraph:
    entities: List[Entity]
    edges: List[InteractionEdge] = field(default_factory=list)

    @property
    def entity_names(self) -> List[str]:
        return [e.name for e in self.entities]

    def in_degree(self, entity_name: str) -> int:
        return sum(1 for e in self.edges if e.target == entity_name)

    def out_degree(self, entity_name: str) -> int:
        return sum(1 for e in self.edges if e.source == entity_name)

    def degree_star(self, entity_name: str) -> int:
        return max(1, self.in_degree(entity_name) + self.out_degree(entity_name))


@dataclass
class AgnosticSMCResult:
    model_name: str
    entities: List[Entity]
    edges: List[InteractionEdge]
    rates: Dict[str, float]
    degrees: Dict[str, int]
    het_per_rule: Dict[str, int]
    c_ctrl: float
    c_entity: float
    smc: float
    control_rules: List[str] = field(default_factory=list)
    write_form_counts: Dict[str, int] = field(default_factory=dict)
    scheduling_writes: List[SchedulingWrite] = field(default_factory=list)


@dataclass
class RuleContribution:
    rule_name: str
    path_weight: int
    het: int
    contribution: float


@dataclass
class PureAgnosticSMCResult:
    model_name: str
    smc: float
    num_paths: int
    num_rules_on_paths: int
    arrival_rate: float = 1.0
    sd_cap: int = 3
    het_per_rule: Dict[str, int] = field(default_factory=dict)
    path_weights: Dict[str, int] = field(default_factory=dict)
    sched_degree: Dict[str, int] = field(default_factory=dict)
    breakdown: List[RuleContribution] = field(default_factory=list)
    paths: List[List[str]] = field(default_factory=list)
