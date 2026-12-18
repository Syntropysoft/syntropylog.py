# Data masking

slpy masks by **field name**. When a name matches a rule, its value is masked, with everything
nested under it, before any transport sees the entry. Values are never scanned: an email inside the
message, or under a name no rule matches, goes out as written.

Every example here runs in the test suite, and the output shown is what it prints.

## The default rules

```python
import asyncio
from slpy import slpy

async def main():
    await slpy.init()
    log = slpy.get_logger('shop')
    log.info('Signup', email='john@example.com', password='hunter2', phone='+1 (555) 123-4567')
    log.info('Paid', card={'card_number': '4111-1111-1111-1234', 'holder': 'J. Doe'}, amount=299.9)
    log.info('Login', auth={'user': 'john', 'attempts': 3})
    await slpy.shutdown()

asyncio.run(main())
```

```json
{"level":"info","message":"Signup","timestamp":"…","service":"shop","email":"j***@example.com","password":"[REDACTED]","phone":"+* (***) ***-4567"}
{"level":"info","message":"Paid","timestamp":"…","service":"shop","card":{"card_number":"****-****-****-1234","holder":"J. Doe"},"amount":299.9}
{"level":"info","message":"Login","timestamp":"…","service":"shop","auth":{"user":"[REDACTED]","attempts":"[REDACTED]"}}
```

Identifiers (email, card, SSN, phone) keep enough to recognize them. Credentials keep nothing, not
even their length. The README has [the table of names](../README.md#data-masking).

The rules match **part** of a name, so `user_password` is masked, and so is `keyboard`, which
contains `key`. To let one through, write a rule of your own for it.

## Your own rules

They are tried first, in the order you write them, and the first match decides. A rule is a pattern
(a regular expression, matched ignoring case) and one way to mask:

| Key | Masks with |
| :-- | :-- |
| `strategy` | A built-in: `email`, `credit_card`, `ssn`, `phone`, `password`, `token`. The default is `token`. |
| `spec` | A description of the mask, below. |
| `custom_mask` | A function from text to text. It keeps masking on the Python engine. |

```python
import asyncio
from slpy import slpy

async def main():
    await slpy.init({'masking': {'rules': [
        {'pattern': r'^cuit$', 'spec': {'scope': 'digits', 'unmask_end': 1}},
        {'pattern': r'^iban$', 'spec': {'unmask_start': 4, 'unmask_end': 2}},
        {'pattern': r'^keyboard$', 'custom_mask': lambda text: text},
    ]}})
    slpy.get_logger('shop').info('Sale', cuit='20-12345678-9', iban='ES9121000418', keyboard='qwerty')
    await slpy.shutdown()

asyncio.run(main())
```

```json
{"level":"info","message":"Sale","timestamp":"…","service":"shop","cuit":"**-********-9","iban":"ES91******18","keyboard":"qwerty"}
```

A `spec` has these keys, all optional. An empty one masks every character.

| Key | Default | |
| :-- | :-- | :-- |
| `redact` | `False` | Replace the whole value with `[REDACTED]`. Wins over the rest. |
| `unmask_start`, `unmask_end` | `0` | Characters left readable at each end; digits with `scope: 'digits'`. |
| `scope` | `'all'` | `'digits'` masks only digits and keeps the separators. |
| `keep_after` | none | Keep everything from this text on, such as the `@` of an email. |
| `mask_char` | `'*'` | |
| `preserve_length` | `True` | `False` caps the masked part at 8 characters. |

`init()` refuses a rule it cannot honour and says which one: a misspelled key, an invalid pattern, or
a pattern that could take exponential time.

## A sink that needs the real values

An audit ledger may have to keep what the console must not show. Name that transport in the
application's config:

```python
import asyncio
from slpy import AdapterTransport, ConsoleTransport, UniversalAdapter, slpy

ledger = AdapterTransport(name='ledger', adapter=UniversalAdapter(
    executor=lambda entry: print('ledger got', entry['email'])))

async def main():
    await slpy.init({
        'logger': {'transports': [ConsoleTransport(), ledger]},
        'masking': {'exempt_transports': ['ledger']},
    })
    slpy.get_logger('shop').audit('Refund', email='john@example.com')
    await slpy.shutdown()

asyncio.run(main())
```

```text
{"level":"audit","message":"Refund","timestamp":"…","service":"shop","email":"j***@example.com"}
ledger got john@example.com
```

Only the masking is skipped. The Logging Matrix, the sanitizer and the size limits still apply. A name
that is not a configured transport stops `init()`.

## Depth

Masking goes `masking.max_depth` levels down, 10 by default. A dict or a list below that is replaced by
`[MAX_DEPTH]`: going on with the value itself would send it out unmasked.

## When masking fails

A log call never raises. If a rule fails, the entry goes out with `level`, `message`, `timestamp`,
`service` and `_masking_failed: true`, without its fields. The failure is counted in
`get_stats().masking_failures` and handed to `masking.on_masking_error`, which never receives the data.
