# Logging Matrix

Context travels by itself: what you put in `slpy.context(...)` reaches every log inside it. The matrix
decides which of those fields each level writes.

Every example here runs in the test suite, and the output shown is what it prints.

```python
import asyncio
from slpy import slpy

async def main():
    await slpy.init({'logging_matrix': {
        'default': ['request_id'],
        'info': ['request_id', 'user_id'],
        'error': ['*'],
    }})
    log = slpy.get_logger('shop')
    async with slpy.context(request_id='req-7', user_id='u-1', tenant='acme'):
        log.info('Paid', amount=10)
        log.warn('Slow')
        log.error('Failed')
    await slpy.shutdown()

asyncio.run(main())
```

```json
{"level":"info","message":"Paid","timestamp":"…","service":"shop","request_id":"req-7","user_id":"u-1","amount":10}
{"level":"warn","message":"Slow","timestamp":"…","service":"shop","request_id":"req-7"}
{"level":"error","message":"Failed","timestamp":"…","service":"shop","request_id":"req-7","user_id":"u-1","tenant":"acme"}
```

`amount` is not in the matrix and is written anyway. The matrix filters **only the context**: what you
pass to the call, or bind with `child()`, is there because you put it there.

## The rules

1. With no matrix, every context field passes.
2. A level in the matrix writes the fields it lists. `'*'` is all of them, `[]` is none.
3. A level that is not in it uses `default`.
4. With no `default` either, it writes **no context at all**. Always declare `default`.

The levels are `debug`, `info`, `warn`, `error` and `audit`, in any case. `init()` refuses a level that
does not exist (`'eror'`) and one that is not a list (`'error': '*'`).

## Changing it while running

```python
import asyncio
from slpy import slpy

async def main():
    await slpy.init({'logging_matrix': {'default': ['request_id']}})
    log = slpy.get_logger('shop')
    async with slpy.context(request_id='req-7', tenant='acme'):
        log.info('Before')
        slpy.reconfigure_logging_matrix({'default': ['*']})
        log.info('After')
    await slpy.shutdown()

asyncio.run(main())
```

```json
{"level":"info","message":"Before","timestamp":"…","service":"shop","request_id":"req-7"}
{"level":"info","message":"After","timestamp":"…","service":"shop","request_id":"req-7","tenant":"acme"}
```

It replaces the whole matrix, for every logger that already exists. It cannot touch the masking, the
level or the transports.
