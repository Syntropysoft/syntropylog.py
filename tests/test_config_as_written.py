"""A configuration does what it says, or `init()` refuses it and names the entry.

The same rule sl4n follows (1.4.0 / 1.5.0). Since 2.2.0 a key slpy does not know is refused
too, where the Node reference and sl4n ignore it: `'masking': {'rule': [...]}` started, and
the field it was written for went out in clear.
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
        logger = config.get("logger", {})
        if isinstance(logger, dict):
            logger = dict({"transports": [spy]}, **logger)
        await slpy.init(dict(config, logger=logger))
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


# --- keys slpy does not know ---------------------------------------------------------

@pytest.mark.parametrize("config, where, meant", [
    ({"loging_matrix": {}}, "loging_matrix", "logging_matrix"),
    ({"logger": {"levl": "info"}}, "logger.levl", "level"),
    ({"masking": {"rule": []}}, "masking.rule", "rules"),
    ({"context": {"custom_header": []}}, "context.custom_header", "custom_headers"),
    ({"context": {"targets": {}}}, "context.targets", "outbound"),              # its name until 0.3.1
    ({"context": {"propagation": {}}}, "context.propagation", "outbound"),
    ({"observability": {"enable": False}}, "observability.enable", "enabled"),
    ({"logging_matrix": {"eror": ["*"]}}, "logging_matrix.eror", "error"),
    ({"masking": {"rules": [{"pattern": "^x$", "stategy": "token"}]}},
     r"masking.rules\[0\].*stategy", "strategy"),
    ({"masking": {"rules": [{"pattern": "^x$", "spec": {"unmask_strat": 2}}]}},
     r"masking.rules\[0\].*spec.unmask_strat", "unmask_start"),
], ids=str)
async def test_an_unknown_key_stops_init_and_says_which_one_was_meant(run, config, where, meant):
    with pytest.raises(ValueError, match="{}.*'{}'".format(where, meant)):
        await run(config)
    assert not slpy.is_initialized


async def test_a_retention_policy_with_a_misspelled_unit_stops_init(run):
    """It used to start, and every record went out with no `retention_until`."""
    with pytest.raises(RetentionConfigurationError, match="SOX.*year.*'years'"):
        await run({"retention_policies": {"SOX": {"year": 7}}})


async def test_an_inline_policy_with_a_misspelled_unit_raises(run):
    await run({})
    with pytest.raises(RetentionConfigurationError, match="'years'"):
        slpy.get_logger("svc").with_retention({"year": 7})


async def test_every_unknown_key_is_named_at_once(run):
    with pytest.raises(ValueError, match="(?s)logger.levl.*masking.rule"):
        await run({"logger": {"levl": "info"}, "masking": {"rule": []}})


async def test_a_key_that_resembles_nothing_lists_the_valid_ones(run):
    with pytest.raises(ValueError, match="masking.zzz.*enable_default_rules"):
        await run({"masking": {"zzz": 1}})


async def test_a_matrix_set_at_runtime_follows_the_same_rule(run):
    await run({})
    with pytest.raises(ValueError, match="eror"):
        slpy.reconfigure_logging_matrix({"eror": ["*"]})


async def test_matrix_levels_are_still_read_in_any_case(run):
    await run({"logging_matrix": {"INFO": ["*"], "Default": []}})


async def test_the_names_the_application_chooses_are_never_unknown(run):
    await run({
        "context": {"inbound": {"partner-x": {"tenant": "X-Tenant"}},
                    "outbound": {"kafka": {"tenant": "tenantId"}}},
        "retention_policies": {"Whatever Name": {"days": 1}},
    })


# --- values of the wrong shape ---------------------------------------------------------

@pytest.mark.parametrize("config, where", [
    ({"logger": []}, "logger"),
    ({"masking": None}, "masking"),
    ({"context": "x"}, "context"),
    ({"logging_matrix": ["info"]}, "logging_matrix"),
    ({"retention_policies": ["SOX"]}, "retention_policies"),
    ({"retention_policies": {"SOX": 7}}, "SOX"),
    ({"context": {"custom_headers": "X-Tenant"}}, "context.custom_headers"),
    ({"context": {"custom_headers": [1]}}, "context.custom_headers"),
    ({"context": {"inbound": {"http": ["X-Id"]}}}, "context.inbound"),
    ({"context": {"inbound": {"correlation_id": "X-Id"}}}, "context.inbound"),
    ({"context": {"inbound": []}}, "context.inbound"),
    ({"context": {"outbound": {"http": {"correlation_id": 1}}}}, "context.outbound"),
    ({"masking": {"rules": {"pattern": "^x$"}}}, "masking.rules"),
    ({"masking": {"rules": None}}, "masking.rules"),
    ({"masking": {"exempt_transports": "ledger"}}, "masking.exempt_transports"),
    ({"masking": {"max_depth": 0}}, "masking.max_depth"),
    ({"masking": {"max_depth": "10"}}, "masking.max_depth"),
    ({"masking": {"enable_default_rules": "no"}}, "masking.enable_default_rules"),
    ({"masking": {"on_masking_error": "log"}}, "masking.on_masking_error"),
    ({"masking": {"rules": [{"pattern": "^x$", "preserve_length": "no"}]}}, "preserve_length"),
    ({"logger": {"on_log_failure": "log"}}, "logger.on_log_failure"),
    ({"observability": {"enabled": "no"}}, "observability.enabled"),
    ({"observability": {"transports": [Spy()]}}, r"observability.transports\[0\].*emit"),
    ({"logger": {"transports": Spy()}}, "logger.transports"),
    ({"logger": {"transports": [object()]}}, r"logger.transports\[0\].*log"),
    ({"logger": {"transports": [Spy]}}, r"logger.transports\[0\].*Spy\(\)"),
], ids=lambda value: value if isinstance(value, str) else "")
async def test_a_value_of_the_wrong_shape_stops_init_and_is_named(run, config, where):
    with pytest.raises(ValueError, match=where):
        await run(config)
    assert not slpy.is_initialized


async def test_a_config_that_is_not_a_dict_stops_init(run):
    with pytest.raises(ValueError, match="dict"):
        await slpy.init(["logger"])
    assert not slpy.is_initialized


async def test_what_could_be_left_empty_still_can(run):
    await run({"logging_matrix": None, "retention_policies": None,
               "observability": {"transports": None},
               "masking": {"on_masking_error": None}, "logger": {"on_log_failure": None}})
