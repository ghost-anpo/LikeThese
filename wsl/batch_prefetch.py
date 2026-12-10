"""Submit at most one batch ahead of the inference consumer."""

from concurrent.futures import ThreadPoolExecutor


def prefetch_batches(items, size, decode, *, workers=1, stopped=lambda: False):
    if not items or stopped():
        return
    with ThreadPoolExecutor(max_workers=workers) as pool:
        ready = list(pool.map(decode, items[:size]))
        for start in range(0, len(items), size):
            if stopped():
                break
            end = start + size
            following = [pool.submit(decode, item) for item in items[end:end + size]]
            yield start, items[start:end], ready
            if stopped():
                for future in following:
                    future.cancel()
                break
            ready = [future.result() for future in following]
