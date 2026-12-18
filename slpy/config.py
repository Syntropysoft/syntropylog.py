"""
Configuration for slpy.

Declarative config — declare once at init(), framework handles the rest.
"""

import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .config_check import config_problems
from .limits import Limits

VALID_LEVELS = ("debug", "info", "warn", "error", "audit", "silent")


def validate_level(level: Any) -> None:
    if level not in VALID_LEVELS:
        raise ValueError(
            "Invalid log level '{}'. Valid levels: {}".format(level, ", ".join(VALID_LEVELS))
        )


@dataclass
class LoggerConfig:
    level: str = "info"
    transports: List[Any] = field(default_factory=list)
    # Called when a transport raises: on_log_failure(exc, transport). Never raises.
    on_log_failure: Optional[Any] = None
    # Take over Python's `logging` while slpy is initialized (see stdlib_capture.py).
    capture_stdlib: bool = False
    # How much of a value one line carries; 0 is no limit. A cut text ends in `...`, a cut
    # list or dict says how much is missing, and `exception` is never cut.
    max_string_length: int = Limits.max_string_length
    max_list_items: int = Limits.max_list_items
    max_dict_keys: int = Limits.max_dict_keys


@dataclass
class ContextConfig:
    # Per-source inbound: source name → {conceptual field → header name}
    inbound: Dict[str, Dict[str, str]] = field(default_factory=dict)
    # Per-target outbound: target name → {conceptual field → wire name}
    # Use 'http' for the default HTTP target (used by get_propagation_headers() with no arg)
    outbound: Dict[str, Dict[str, str]] = field(default_factory=dict)
    # Custom headers to extract from inbound requests and propagate as-is
    custom_headers: List[str] = field(default_factory=list)
    # Longest inbound header value taken, in characters (a UUID is 36). A longer one is
    # discarded, never cut: a cut id would not match the caller's. 0 disables the cap.
    max_inbound_length: int = 128
    # With no usable correlation_id header, take the trace id of a W3C `traceparent`
    # before generating one. Same default as SyntropyLog.
    parse_traceparent: bool = True


@dataclass
class ObservabilityConfig:
    transports: List[Any] = field(default_factory=list)
    enabled: bool = True


@dataclass
class MaskingConfig:
    enable_default_rules: bool = True
    rules: List[Dict[str, Any]] = field(default_factory=list)
    max_depth: int = 10
    # Called when masking fails (never receives the raw payload). Never raises.
    on_masking_error: Optional[Any] = None
    # Transports that receive the entry UNMASKED, by name. Declared here, in app
    # config — never by a transport about itself. An unknown name fails at init().
    exempt_transports: List[str] = field(default_factory=list)


@dataclass
class Config:
    logger: LoggerConfig = field(default_factory=LoggerConfig)
    context: ContextConfig = field(default_factory=ContextConfig)
    masking: MaskingConfig = field(default_factory=MaskingConfig)
    observability: ObservabilityConfig = field(default_factory=ObservabilityConfig)
    # Per-level whitelist of context fields: {'default': [...], 'info': [...], 'error': ['*']}
    logging_matrix: Dict[str, List[str]] = field(default_factory=dict)
    # Named retention policies: {'SOX_AUDIT_TRAIL': {'years': 7, 'class': 'SOX'}}
    # Exactly one unit per policy — days | months | years. Prefer the calendar
    # unit: 2555 days is 7 x 365 and ends two days before seven actual years.
    retention_policies: Dict[str, Any] = field(default_factory=dict)


def _duplicate_wire_names(outbound: Dict[str, Dict[str, str]]) -> List[str]:
    """Targets where two fields travel under one name, so one would overwrite the other.
    Compared ignoring case, as HTTP header names are."""
    problems = []
    for target, names in outbound.items():
        taken: Dict[str, str] = {}
        for field_name, wire_name in names.items():
            key = str(wire_name).lower()
            if key in taken:
                problems.append("context.outbound['{}'] maps '{}' and '{}' to the same name '{}'".format(
                    target, taken[key], field_name, wire_name))
            taken.setdefault(key, field_name)
    return problems


def _section(raw: Any, name: str) -> Dict[str, Any]:
    """A section as written, or an empty one when it is not a dict: `validate` says so."""
    section = raw.get(name, {}) if isinstance(raw, dict) else {}
    return section if isinstance(section, dict) else {}


class ConfigManager:
    def __init__(self, raw: Dict[str, Any]):
        self._raw = raw
        logger_raw  = _section(raw, "logger")
        context_raw = _section(raw, "context")
        masking_raw = _section(raw, "masking")
        obs_raw     = _section(raw, "observability")

        level = os.getenv("SLPY_LOG_LEVEL", logger_raw.get("level", "info"))

        self._config = Config(
            logger=LoggerConfig(
                level=level,
                transports=logger_raw.get("transports", []),
                on_log_failure=logger_raw.get("on_log_failure"),
                capture_stdlib=logger_raw.get("capture_stdlib", False),
                max_string_length=logger_raw.get("max_string_length", Limits.max_string_length),
                max_list_items=logger_raw.get("max_list_items", Limits.max_list_items),
                max_dict_keys=logger_raw.get("max_dict_keys", Limits.max_dict_keys),
            ),
            context=ContextConfig(
                inbound=context_raw.get("inbound", {}),
                outbound=context_raw.get("outbound", {}),
                custom_headers=context_raw.get("custom_headers", []),
                max_inbound_length=context_raw.get("max_inbound_length", 128),
                parse_traceparent=context_raw.get("parse_traceparent", True),
            ),
            masking=MaskingConfig(
                enable_default_rules=masking_raw.get("enable_default_rules", True),
                rules=masking_raw.get("rules", []),
                max_depth=masking_raw.get("max_depth", 10),
                on_masking_error=masking_raw.get("on_masking_error"),
                exempt_transports=masking_raw.get("exempt_transports", []),
            ),
            observability=ObservabilityConfig(
                transports=obs_raw.get("transports", []),
                enabled=obs_raw.get("enabled", True),
            ),
            logging_matrix=_section(raw, "logging_matrix"),
            retention_policies=_section(raw, "retention_policies"),
        )

    def validate(self) -> None:
        validate_level(self._config.logger.level)
        # The names can only be compared once their shape is known to be right.
        problems = config_problems(self._raw) or _duplicate_wire_names(self._config.context.outbound)
        if problems:
            raise ValueError("; ".join(problems))

    @property
    def limits(self) -> Limits:
        return Limits(
            max_string_length=self._config.logger.max_string_length,
            max_list_items=self._config.logger.max_list_items,
            max_dict_keys=self._config.logger.max_dict_keys,
            max_depth=self._config.masking.max_depth,
        )

    @property
    def logger(self) -> LoggerConfig:
        return self._config.logger

    @property
    def context(self) -> ContextConfig:
        return self._config.context

    @property
    def masking(self) -> MaskingConfig:
        return self._config.masking

    @property
    def observability(self) -> ObservabilityConfig:
        return self._config.observability

    @property
    def logging_matrix(self) -> Dict[str, List[str]]:
        return self._config.logging_matrix

    @property
    def retention_policies(self) -> Dict[str, Any]:
        return self._config.retention_policies
