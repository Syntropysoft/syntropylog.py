"""
Retention policies for slpy — compliance metadata as data.

Declare named policies once at init(); tag logs with with_retention(name).
Every tagged entry is stamped with `retention` / `retention_class` and, when the
policy declares a period, `retention_until` — the date the mandatory window ends,
materialized at write time so a downstream sweep is a range scan rather than a
policy interpretation. slpy attaches the metadata — storage and expiry are the
transport's job, and `retention_until` is not an expiry: reaching it ends the
obligation, it does not authorize deletion.

    await slpy.init({
        'retention_policies': {
            'SOX_AUDIT_TRAIL': {'years': 7, 'class': 'SOX'},
            'GDPR_ACCESS':     {'days': 90, 'class': 'GDPR'},
        },
    })

    audit = slpy.get_logger('payments').with_retention('SOX_AUDIT_TRAIL')
    audit.audit('Manager override', user_id='u-1')
    # → retention: 'SOX_AUDIT_TRAIL'  retention_class: 'SOX'  retention_until: '2033-08-23'

Prefer the calendar unit. `days` is exact but drifts: 2555 is 7 × 365, misses two
leap days, and ends two days before seven actual years.
"""

from dataclasses import dataclass
from datetime import date, datetime, timezone
from types import MappingProxyType
from typing import Any, Dict, Mapping, Optional, Tuple, Union

from . import retention_window
from .config_check import unknown_keys


class RetentionConfigurationError(ValueError):
    """
    A retention policy that cannot be interpreted. Raised while the registry is
    built — at startup, never from the logging path — because an ambiguous
    compliance window has no safe default: picking one silently would mean
    records swept on a date nobody chose. Failing to start is loud, immediate and
    fixable; the alternative is discovered at audit time.
    """


class RetentionPolicyNotFoundError(KeyError):
    """
    `with_retention(name)` was given a name that is not registered.

    Raised where the logger is BUILT, never from a log call: slpy's promise is
    that logging cannot throw, and this does not touch it. The caller is deciding
    how long to keep a record — a typo that travels silently is a record with no
    retention, discovered at audit time rather than at deploy time.
    """

    def __init__(self, name: str, available: Tuple[str, ...]) -> None:
        self.policy = name
        self.available = available
        hint = (
            "Registered policies: [{}].".format(", ".join(available))
            if available
            else "No retention policies are registered. Set 'retention_policies' in "
                 "init(), or pass an inline dict instead of a name."
        )
        super().__init__("Retention policy '{}' is not registered. {}".format(name, hint))

    def __str__(self) -> str:
        # KeyError's __str__ wraps the message in quotes; the message is already a sentence.
        return self.args[0]


@dataclass(frozen=True)
class RetentionPolicy:
    """
    A named retention policy: how long, and under which compliance class.

    Declare exactly ONE unit. `years` and `months` are calendar periods and
    round long (see `retention_window`); `days` is exact but drifts against a
    calendar window. Declaring more than one is refused when the registry is built.
    """

    days: int = 0
    months: int = 0
    years: int = 0
    klass: str = ""


def _whole(raw: Any, unit: str, label: str) -> int:
    """A count as declared, or RetentionConfigurationError. `int()` alone would cut 1.9
    years to 1 and read True as 1: a window shorter than, or other than, the written one."""
    try:
        if isinstance(raw, bool) or int(raw) != float(raw) or int(raw) < 0:
            raise ValueError(raw)
        return int(raw)
    except (TypeError, ValueError, OverflowError):
        raise RetentionConfigurationError(
            "{}: {} must be a whole number, 0 or more, not {!r}.".format(label, unit, raw)
        ) from None


def parse_policy(
    raw: Union[RetentionPolicy, Dict[str, Any]], label: str = "Inline retention policy"
) -> RetentionPolicy:
    """
    A usable policy, or `RetentionConfigurationError` naming it. Refused: a key that does
    not exist (`{'year': 7}` would expire nothing), more than one unit, a count that is not a whole number, and a window that ends past the last date
    Python can hold (9999-12-31), which would fail on every entry tagged with it.
    """
    if not isinstance(raw, (RetentionPolicy, dict)):
        raise RetentionConfigurationError("{} must be a dict, not {!r}.".format(label, raw))
    if isinstance(raw, RetentionPolicy):
        policy = raw
    else:
        unknown = unknown_keys(raw, ("days", "months", "years", "class"), label + ": ")
        if unknown:
            raise RetentionConfigurationError(" ".join(unknown))
        policy = RetentionPolicy(
            days=_whole(raw.get("days", 0), "days", label),
            months=_whole(raw.get("months", 0), "months", label),
            years=_whole(raw.get("years", 0), "years", label),
            klass=str(raw.get("class", "")),
        )
    declared = "(days={}, months={}, years={})".format(policy.days, policy.months, policy.years)
    if retention_window.has_ambiguous_unit(policy):
        raise RetentionConfigurationError(
            "{} declares more than one unit {}. Declare exactly one.".format(label, declared)
        )
    try:
        retention_window.until(datetime.now(timezone.utc).date(), policy)
    except (OverflowError, ValueError):
        raise RetentionConfigurationError(
            "{} {} ends past 9999-12-31. Declare a shorter window.".format(label, declared)
        ) from None
    return policy


class RetentionRegistry:
    """
    Resolves policy names to `RetentionPolicy` metadata.

    Lookup is case-insensitive for convenience, but the name that travels on the
    entry is always the spelling the policy was REGISTERED with. Everything
    downstream — Loki label matchers, index filters, a sweep's `WHERE` clause —
    matches an exact low-cardinality string, so one policy must not be able to
    appear under two labels depending on how a caller typed it.

    The registry is frozen. A compliance registry that could change after
    construction would let a window be redefined for records already written
    under the old one.
    """

    def __init__(self, policies: Dict[str, RetentionPolicy]) -> None:
        # Two frozen maps over a COPY: lookups by lowercase name, and the
        # canonical spelling each name was registered with.
        normalized: Dict[str, RetentionPolicy] = {}
        canonical: Dict[str, str] = {}
        for name, policy in policies.items():
            key = str(name).lower()
            normalized[key] = policy
            canonical[key] = str(name)
        self._policies = MappingProxyType(normalized)
        self._canonical = MappingProxyType(canonical)

    @classmethod
    def create(cls, raw: Optional[Dict[str, Any]]) -> "RetentionRegistry":
        """
        Build from config. None/empty → an empty registry.

        Raises `RetentionConfigurationError` for a policy that cannot be honoured
        (see `parse_policy`). This runs while the services are built — at startup,
        not on the logging path.
        """
        if not raw:
            return cls({})

        return cls({
            str(name): parse_policy(value, "Retention policy '{}'".format(name))
            for name, value in raw.items()
        })

    @property
    def policies(self) -> Mapping[str, RetentionPolicy]:
        """Every registered policy, keyed by its canonical name. Read-only —
        the return type says so: a `Mapping` has no mutators, and what comes
        back is a `MappingProxyType` that refuses them at runtime too."""
        return MappingProxyType(
            {self._canonical.get(key, key): value for key, value in self._policies.items()}
        )

    def resolve(self, name: str) -> Optional[RetentionPolicy]:
        """The policy, or None. For callers where a miss is a branch, not a bug.

        Unchanged on purpose. sl4n spells the loud form `Resolve` and the quiet
        one `TryResolve`; slpy already shipped `resolve` as the quiet one, and
        making the same name throw would be the worst kind of break — same call,
        same signature, different failure mode. The loud form is `require`.
        """
        return self._policies.get(name.lower())

    def require(self, name: str) -> RetentionPolicy:
        """
        The policy, or `RetentionPolicyNotFoundError` carrying the sorted list of
        registered names. The form for a caller deciding how long to keep a
        record: a None there persists it with no retention at all.
        """
        policy = self._policies.get(name.lower())
        if policy is None:
            raise RetentionPolicyNotFoundError(name, tuple(sorted(self.policies)))
        return policy

    def canonical_name(self, name: str) -> str:
        """The spelling `name` was registered with. Raises if it is not registered."""
        self.require(name)
        return self._canonical.get(name.lower(), name)

    def until(self, name: str, at: datetime) -> Optional[date]:
        """
        The date `name`'s window ends, counted from `at` in UTC — the same answer,
        from the same registry and the same arithmetic, that the logger stamps as
        `retention_until`. For a write path outside the logger that persists
        retention in its own column. Raises if the name is not registered.
        """
        return retention_window.until(utc_date(at), self.require(name))

    def stamp(self, name_or_policy: Union[str, Dict[str, Any]]) -> Dict[str, Any]:
        """
        The static fields a tagged entry carries. Pure. `retention_until` is NOT
        here: it depends on when the entry is written, so the logger computes it
        per entry rather than freezing it into the bindings.

        - Registered name → canonical name + class (+ days, when declared in days).
        - Inline dict → the anonymous policy's fields, with no name to route on.
        - Unregistered name → `RetentionPolicyNotFoundError`.
        """
        if isinstance(name_or_policy, dict):
            return _policy_fields(parse_policy(name_or_policy))

        policy = self.require(name_or_policy)
        return dict(
            retention=self.canonical_name(name_or_policy), **_policy_fields(policy)
        )


def utc_date(at: datetime) -> date:
    """The UTC calendar date of `at`. An aware datetime is converted first: a
    record written at 21:00 in UTC-5 belongs to the NEXT UTC day, and the window
    has to be anchored the same way the logger stamps it or the two answers
    disagree by a day. A naive datetime is taken as given — guessing a zone for
    it would be worse than honouring what the caller passed.
    """
    if at.tzinfo is None:
        return at.date()
    return at.astimezone(timezone.utc).date()


def _policy_fields(policy: RetentionPolicy) -> Dict[str, Any]:
    """Class and, only when the policy is declared in days, the day count. A
    policy declared in years has no day count and slpy will not invent one — the
    materialized `retention_until` is what such a policy travels with."""
    fields: Dict[str, Any] = {"retention_class": policy.klass}
    if policy.days > 0:
        fields["retention_days"] = policy.days
    return fields
