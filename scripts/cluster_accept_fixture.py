"""Publish only inside disposable K3s test Pods backed by a fresh wfstest database."""

# The PostgreSQL acceptance driver requires localhost/wfstest. The relay's peer
# is the privately networked, labelled PostgreSQL container from this test run.
DB_LOOPBACK = """
import asyncio, sys
async def handle(reader, writer):
    remote, sink = await asyncio.open_connection(sys.argv[1], 5432)
    async def pump(source, target):
        while data := await source.read(65536):
            target.write(data)
            await target.drain()
        if target.can_write_eof():
            target.write_eof()
    try:
        await asyncio.gather(pump(reader, sink), pump(remote, writer))
    finally:
        sink.close()
        writer.close()
async def main():
    async with await asyncio.start_server(handle, '127.0.0.1', 15432) as server:
        await server.serve_forever()
asyncio.run(main())
"""
