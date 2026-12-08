"""Policy synthesis and the human approval interrupt."""

import ipaddress
import re
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml
from langgraph.types import interrupt

from orchestrator.state import DeltaEvent, GraphState, Policy

POLICY_FILE = Path(__file__).with_name("policy.yaml")


@lru_cache(maxsize=1)
def load_policy() -> dict[str, Any]:
    config = yaml.safe_load(POLICY_FILE.read_text())
    if config.get("version") != "v1":
        raise ValueError("unsupported policy version")
    from orchestrator.provenance import verify_badlist

    verify_badlist(config)  # refuse to load if the pinned badlist was edited or removed
    return config


_HOSTNAME = re.compile(
    r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)*[a-z]([a-z0-9-]{0,61}[a-z0-9])?\.?$"
)


def _is_port(text: str) -> bool:
    return text.isascii() and text.isdigit() and 0 < int(text) <= 65535


def _go_form(value: ipaddress.IPv4Network | ipaddress.IPv6Network | Any) -> str:
    """Spell an address or range as Go's netip does, independent of the CPython release.

    CPython 3.12.12 and 3.13 began printing IPv4-mapped IPv6 with a dotted tail
    (`::ffff:192.0.2.7`); earlier releases print hex (`::ffff:c000:207`). Go always uses
    the dotted tail, so pin that form here.
    """
    address = getattr(value, "network_address", value)
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        mapped = f"::ffff:{address.ipv4_mapped}"
        return f"{mapped}/{value.prefixlen}" if value is not address else mapped
    return str(value)


def classify_target(target: str, config: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Derive kind, prefix length, breadth and the bare target from the target alone.

    Nothing in the event's attributes and no first-character guess is consulted.
    Returns None when the target is not an address, a range or a hostname. The rules
    mirror `enforcerd.Breadth.Derive`, which re-derives breadth from `target` and is the
    authority (I7): an IPv4-mapped range is judged at its IPv4 width and one wider than
    the mapped block is refused, as is a zoned address.
    """
    config = config or load_policy()
    text = target.strip()
    if "://" in text:
        text = urlsplit(text).hostname or ""
    elif "/" not in text and text.count(":") == 1:
        text, port = text.rsplit(":", 1)  # host:port
        if not _is_port(port):
            return None
    elif text.startswith("[") and "]" in text:
        close = text.index("]")
        rest = text[close + 1 :]  # [v6] or [v6]:port
        if rest and not (rest.startswith(":") and _is_port(rest[1:])):
            return None
        text = text[1:close]
    if not text:
        return None
    try:
        network = ipaddress.ip_network(text, strict=False)
    except ValueError:
        network = None
    if network is not None:
        # Judge the address as written, before masking, so ::ffff:0:0/80 is seen as mapped.
        written = ipaddress.ip_address(text.split("/", 1)[0])
        if isinstance(written, ipaddress.IPv6Address) and written.scope_id:
            return None
        bits, width, limit = (
            network.prefixlen,
            network.max_prefixlen,
            config["broad_prefix_threshold"]
            if network.version == 4
            else config["broad_prefix_threshold_v6"],
        )
        if isinstance(written, ipaddress.IPv6Address) and written.ipv4_mapped is not None:
            if bits < 96:
                return None  # straddles the IPv4-mapped block
            bits, width, limit = bits - 96, 32, config["broad_prefix_threshold"]
        # A range at or below the threshold is broad, so a /24 needs an operator.
        broad = bits < width and bits <= limit
        bare = _go_form(network) if "/" in text else _go_form(network.network_address)
        return {"kind": "nftables", "prefix_len": network.prefixlen, "broad": broad, "target": bare}
    name = text.lower()
    if _HOSTNAME.fullmatch(name):  # fullmatch: Python's $ would allow a trailing newline
        return {"kind": "rpz", "prefix_len": None, "broad": False, "target": name}
    return None


def synthesize_policy(state: GraphState) -> dict[str, Any]:
    config = load_policy()
    event = DeltaEvent.model_validate(state["event"])
    if state["intel"]["confidence"] < config["mitigation_confidence"]:
        return {
            "policy": {
                "action": "observe",
                "approved": False,
                "ttl_seconds": 0,
                "reason": "insufficient staging confidence",
            }
        }

    derived = classify_target(event.target, config)
    if derived is None:
        return {
            "policy": {
                "action": "observe",
                "approved": False,
                "ttl_seconds": 0,
                "reason": "target is not a parseable address, range or hostname",
            }
        }
    broad = derived["broad"]
    policy: Policy = {
        "action": "mitigate",
        "action_id": f"mit-{event.event_id}",
        # The bare form that was classified, so enforcerd judges the same string (SHR-001).
        "target": derived["target"],
        "kind": derived["kind"],
        "broad": broad,
        # Only a narrow action can skip the operator, and only when policy allows it.
        "approved": (not broad) and bool(config.get("auto_approve_narrow", False)),
        "ttl_seconds": config["default_ttl_seconds"],
    }
    return {"policy": policy}


INVALID_MOVE_REASON = "operator move was malformed; failed closed"
_MOVE_KEYS = frozenset({"approved", "ttl_seconds"})


def parse_move(decision: Any) -> dict[str, Any] | None:
    """Return the operator's move if it is in the closed set, else None.

    Legal moves: `{"approved": False}` (reject) and `{"approved": True}` with an optional
    positive integer `ttl_seconds` (approve). Types are exact: `"false"` and `1` are not
    booleans, `True` is not a TTL. Unknown keys are refused, so a move cannot carry a new
    target, breadth or kind into the resumed state (ADR 0008).
    """
    if not isinstance(decision, dict) or not decision.keys() <= _MOVE_KEYS:
        return None
    approved = decision.get("approved")
    if not isinstance(approved, bool):
        return None
    if not approved:
        return {"approved": False} if "ttl_seconds" not in decision else None
    if "ttl_seconds" not in decision:
        return {"approved": True}
    ttl = decision["ttl_seconds"]
    if isinstance(ttl, bool) or not isinstance(ttl, int) or ttl <= 0:
        return None
    return {"approved": True, "ttl_seconds": ttl}


def apply_decision(policy: Policy, decision: Any, config: dict[str, Any]) -> Policy:
    """Return a new policy reflecting an operator decision, leaving the input untouched.

    A move outside the closed set fails closed: the action becomes `observe`, never approved.
    """
    move = parse_move(decision)
    if move is None:
        return {
            **policy,
            "action": "observe",
            "approved": False,
            "ttl_seconds": 0,
            "reason": INVALID_MOVE_REASON,
        }
    if not move["approved"]:
        return {
            **policy,
            "action": "observe",
            "approved": False,
            "ttl_seconds": 0,
            "reason": "operator rejected mitigation",
        }
    requested_ttl = move.get("ttl_seconds", config["default_ttl_seconds"])
    return {
        **policy,
        "approved": True,
        "ttl_seconds": min(
            max(requested_ttl, config["min_approved_ttl_seconds"]),
            config["max_approved_ttl_seconds"],
        ),
    }


def approve_policy(state: GraphState) -> dict[str, Any]:
    """Pause for a named decision on any unapproved action, then record the outcome."""
    policy = state["policy"]
    if policy["action"] != "mitigate" or policy["approved"]:
        return {}
    config = load_policy()
    proposal = state.get("proposal") or {}
    decision = interrupt(
        {
            "type": "approval_required",
            "action_id": policy["action_id"],
            "target": policy["target"],
            "broad": policy["broad"],
            "confidence": state["intel"]["confidence"],
            "max_ttl_seconds": config["max_approved_ttl_seconds"],
            # The ledger record the operator reviews (ADR 0005); absent when no ledger is wired.
            **{key: proposal[key] for key in ("ledger_seq", "evidence_digest") if key in proposal},
        }
    )
    return {"policy": apply_decision(policy, decision, config)}
