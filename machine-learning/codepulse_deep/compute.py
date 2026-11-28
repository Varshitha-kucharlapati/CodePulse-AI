from contextlib import contextmanager
from threading import Event, Thread
from time import perf_counter, process_time

import psutil

MIB = 1024 * 1024


@contextmanager
def measure():
    process = psutil.Process()
    start_rss = process.memory_info().rss
    highest = [start_rss]
    stop = Event()

    def poll():
        while not stop.wait(0.01):
            highest[0] = max(highest[0], process.memory_info().rss)

    watcher = Thread(target=poll, daemon=True)
    watcher.start()
    start, cpu = perf_counter(), process_time()
    result = {}
    try:
        yield result
    finally:
        end_rss = process.memory_info().rss
        stop.set()
        watcher.join()
        peak = max(highest[0], end_rss)
        result.update(
            wall_seconds=perf_counter() - start,
            cpu_seconds=process_time() - cpu,
            rss_start_mib=start_rss / MIB,
            rss_peak_mib=peak / MIB,
            rss_increase_mib=(peak - start_rss) / MIB,
        )
