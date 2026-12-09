"""Real tests: ICMP pings with a forced source address, all launched in parallel."""

import subprocess
import time


def _ping(source: str, target: str, timeout: int) -> subprocess.Popen | None:
    try:
        return subprocess.Popen(
            ["ping", "-n", "-q", "-c", "1", "-W", str(timeout), "-I", source, target],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:             # no ping command: every test fails
        return None


def probe(sources: list[str], targets: list[str], timeout: int) -> dict:
    """Ping every target from every source at once.

    Returns {source: [(target, answered), ...]}. source is an address or an interface name.
    """
    running = [(source, target, _ping(source, target, timeout))
               for source in sources for target in targets]
    deadline = time.monotonic() + timeout + 2
    results = {source: [] for source in sources}
    for source, target, process in running:
        answered = False
        if process is not None:
            try:
                answered = process.wait(max(0.1, deadline - time.monotonic())) == 0
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        results[source].append((target, answered))
    return results
