"""Where posting rules register themselves. One file per business area in
posting/rules/ adds its rules with the @rule decorator."""

from dataclasses import dataclass

_RULES = {}


@dataclass(frozen=True)
class RuleSpec:
    event_type: str
    func: object
    required: tuple
    description: str


def rule(event_type, *, required=(), description=""):
    def register(func):
        if event_type in _RULES:
            raise RuntimeError(f"Posting rule for '{event_type}' is defined twice")
        _RULES[event_type] = RuleSpec(event_type, func, tuple(required), description)
        return func

    return register


def get_rule(event_type):
    return _RULES.get(event_type)


def all_rules():
    return dict(_RULES)
