"""A configuration does what it says, or `init()` refuses it and names the entry.

The same rule sl4n follows (1.4.0 / 1.5.0). Unknown keys are still ignored, as in the
Node reference and sl4n: this is about values slpy reads and cannot honour.
"""

import pytest

from slpy import MaskingRule, MaskingStrategy, RetentionConfigurationError, slpy


class Spy:
    def __init__(self):
        self.entries = []

    def log(self, entry):
        self.entries.append(entry)


@pytest.fixture(params=["native", "python"])
async def run(request, monkeypatch):
    """Start slpy with a config and return the entry of one log call."""
    if request.param == "python":
        monkeypatch.setattr("slpy.masking._native", None)

    async def _run(config, **fields):
        spy = Spy()
        await slpy.init(dict(config, logger={"transports": [spy]}))
        slpy.get_logger("svc").info("m", **fields)
        return spy.entries[0]

    if slpy.is_initialized:
        await slpy.shutdown()
    yield _run
    if slpy.is_initialized:
        await slpy.shutdown()


def rules(*items):
    return {"masking": {"rules": list(items)}}


# --- masking rules ---------------------------------------------------------------

async def test_a_custom_rule_decides_its_field_over_a_default_one(run):
    entry = await run(rules({"pattern": "^phone$", "strategy": "password"}), phone="+14155551234")
    assert entry["phone"] == "[REDACTED]"


async def test_custom_rules_keep_their_declared_order(run):
    entry = await run(rules({"pattern": "^phone$", "strategy": "email"},
                            {"pattern": "phone", "strategy": "password"}), phone="john@b.com")
    assert entry["phone"] == "j***@b.com"


async def test_a_rule_can_describe_its_own_mask(run):
    entry = await run(rules({"pattern": "^cuit$",
                             "spec": {"scope": "digits", "unmask_start": 2, "unmask_end": 1}}),
                      cuit="20-12345678-9")
    assert entry["cuit"] == "20-********-9"


async def test_an_empty_spec_masks_every_character(run):
    assert (await run(rules({"pattern": "^cvv$", "spec": {}}), cvv="123"))["cvv"] == "***"


async def test_a_rule_can_carry_its_own_function(run):
    entry = await run(rules({"pattern": "^iban$", "custom_mask": lambda v: v[:2] + "…"}), iban="ES91")
    assert entry["iban"] == "ES…"


@pytest.mark.parametrize("rule", [
    {"patterns": "^cvv$"},
    {"pattern": ""},
    {"pattern": "   "},
    {"pattern": ["^cvv$"]},
    {"pattern": "(", "strategy": "token"},
    {"pattern": "^cvv$", "strategy": "99"},
    {"pattern": "^cvv$", "mask_char": ""},
    {"pattern": "^cvv$", "custom_mask": "nope"},
    {"pattern": "^cvv$", "spec": "digits"},
    {"pattern": "^cvv$", "spec": {"scope": "letters"}},
    {"pattern": "^cvv$", "spec": {"unmask_end": -1}},
    {"pattern": "^cvv$", "spec": {"unmask_end": True}},
    {"pattern": "^cvv$", "spec": {"redact": [True]}},
    {"pattern": "^cvv$", "spec": {"mask_char": ""}},
    "^cvv$",
], ids=str)
async def test_a_rule_that_cannot_be_honoured_stops_init_and_is_named(run, rule):
    with pytest.raises(ValueError, match=r"masking\.rules\[1\]"):
        await run(rules({"pattern": "^ok$"}, rule))
    assert not slpy.is_initialized


def test_a_rule_built_in_code_needs_a_pattern_too():
    with pytest.raises(ValueError):
        MaskingRule(pattern="", strategy=MaskingStrategy.TOKEN)


# --- matrix ----------------------------------------------------------------------

@pytest.mark.parametrize("fields", ["correlation_id", "*", None, [1], {"a": 1}], ids=str)
async def test_a_matrix_level_must_be_a_list_of_names(run, fields):
    with pytest.raises(ValueError, match="logging_matrix.*info"):
        await run({"logging_matrix": {"info": fields}})


async def test_an_empty_matrix_level_still_drops_the_context(run):
    await run({"logging_matrix": {"info": []}})


# --- context -----------------------------------------------------------------------

async def test_two_fields_cannot_share_one_outbound_name(run):
    with pytest.raises(ValueError, match="(?s)http.*correlation_id.*request_id"):
        await run({"context": {"outbound": {"http": {"correlation_id": "X-Id", "request_id": "x-id"}}}})


# --- retention --------------------------------------------------------------------

@pytest.mark.parametrize("policy", [
    {"years": 9999}, {"months": 10 ** 9}, {"days": 10 ** 12},
    {"years": "seven"}, {"years": 1.9}, {"years": True}, {"years": -1}, {"years": None},
], ids=str)
async def test_a_window_that_cannot_be_computed_stops_init(run, policy):
    with pytest.raises(RetentionConfigurationError, match="SOX"):
        await run({"retention_policies": {"SOX": policy}})
    assert not slpy.is_initialized


@pytest.mark.parametrize("policy", [{"years": 1000}, {"years": "7"}, {"years": 7.0}, {"class": "X"}], ids=str)
async def test_a_window_that_can_be_honoured_still_starts(run, policy):
    await run({"retention_policies": {"SOX": policy}})


@pytest.mark.parametrize("policy", [{"years": 1, "days": 5}, {"years": 9999}], ids=str)
async def test_an_inline_policy_follows_the_same_rules(run, policy):
    await run({})
    with pytest.raises(RetentionConfigurationError):
        slpy.get_logger("svc").with_retention(policy)
