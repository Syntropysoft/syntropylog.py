"""
Example 10 — Library logs through slpy.

`capture_stdlib` takes over Python's own `logging` until shutdown(), so what uvicorn,
SQLAlchemy or any other library writes gets the same context, masking and transports.
"""

import asyncio
import logging

from slpy import slpy


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    library = logging.getLogger('sqlalchemy.engine')
    library.info('before init: the usual format')

    await slpy.init({'logger': {'level': 'info', 'capture_stdlib': True}})

    async with slpy.context(request_id='req-001'):
        library.info('login', extra={'email': 'john@example.com'})
        library.info('user %(email)s signed in', {'email': 'john@example.com'})
        try:
            1 / 0
        except ZeroDivisionError:
            library.exception('query failed')

    await slpy.shutdown()
    library.info('after shutdown: the usual format again')


if __name__ == '__main__':
    asyncio.run(main())
