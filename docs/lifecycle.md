# Lifecycle

`await slpy.init(config)` once, at startup. Log from anywhere. `await slpy.shutdown()` at the end.

Every example here runs in the test suite, and the output shown is what it prints.

```python
import asyncio
from slpy import slpy

async def main():
    await slpy.init({'logger': {'level': 'warn'}})
    log = slpy.get_logger('shop')
    log.info('Not written')
    slpy.set_level('info')
    log.info('Written')
    print(slpy.get_stats().logs_processed, slpy.is_initialized)
    await slpy.shutdown()
    print(slpy.is_initialized)

asyncio.run(main())
```

```text
{"level":"info","message":"Written","timestamp":"…","service":"shop"}
1 True
False
```

## Starting

`init()` checks the whole config and raises before anything starts. A config that starts is one slpy
can honour:

```python
import asyncio
from slpy import slpy

async def main():
    try:
        await slpy.init({'masking': {'rule': []}, 'logger': {'transports': 'console'}})
    except ValueError as error:
        print(str(error).replace('; ', '\n'))

asyncio.run(main())
```

```text
logger.transports must be a list of transports, not 'console'
masking.rule is not a key slpy knows. Did you mean 'rules'?
```

- Calling it twice raises `RuntimeError`; so does using slpy before it. `slpy.is_initialized` is the
  only thing you can read at any time.
- The environment variable `SLPY_LOG_LEVEL` wins over `logger.level`.

## In a web application

Start slpy in the `lifespan`. By then uvicorn has configured its own logging, which is what
`capture_stdlib` needs in order to take it over.

```python
from contextlib import asynccontextmanager
from fastapi import FastAPI
from slpy import slpy
from slpy.fastapi import SyntropyMiddleware

@asynccontextmanager
async def lifespan(app):
    await slpy.init({
        'logger': {'capture_stdlib': True},
        'context': {'inbound': {'default': {'correlation_id': 'X-Correlation-ID'}}},
    })
    yield
    await slpy.shutdown()

app = FastAPI(lifespan=lifespan)
app.add_middleware(SyntropyMiddleware)
```

A request that arrives before `init()` is served, without context.

## While running

Two things can change, and both reach the loggers that already exist: `slpy.set_level(level)` and
[`slpy.reconfigure_logging_matrix(matrix)`](logger_matrix.md). Everything else is fixed until the next
`init()`.

Nothing that fails after `init()` reaches your code. `slpy.get_stats()` counts it, and
`logger.on_log_failure` hears about it.

## Stopping

`shutdown()` forgets the configuration and, with `capture_stdlib`, gives Python's `logging` back as it
was. It can be called more than once, and `init()` can follow it.

It does not wait for async deliveries on their way. If your transport sends in the background, wait for
it before you stop.
