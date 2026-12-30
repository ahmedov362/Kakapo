"""Run subprocesses while enforcing output and wall-clock limits."""

import os
import selectors
import subprocess
import time


class OutputLimitExceeded(RuntimeError):
    def __init__(self, stream: str):
        super().__init__(f"subprocess {stream} exceeded its output limit")
        self.stream = stream


def run_bounded(
    args,
    *,
    timeout: float,
    max_stdout: int,
    max_stderr: int,
    cwd=None,
    env=None,
    on_stderr_line=None,
) -> subprocess.CompletedProcess:
    process = subprocess.Popen(
        args,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=cwd,
        env=env,
        shell=False,
    )
    buffers = {"stdout": bytearray(), "stderr": bytearray()}
    limits = {"stdout": max_stdout, "stderr": max_stderr}
    selector = selectors.DefaultSelector()
    deadline = time.monotonic() + timeout
    stderr_offset = 0
    try:
        for name in buffers:
            stream = getattr(process, name)
            os.set_blocking(stream.fileno(), False)
            selector.register(stream, selectors.EVENT_READ, name)
        while selector.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(args, timeout)
            events = selector.select(remaining)
            if not events and process.poll() is None:
                raise subprocess.TimeoutExpired(args, timeout)
            for key, _ in events:
                chunk = os.read(key.fileobj.fileno(), 65536)
                if not chunk:
                    selector.unregister(key.fileobj)
                    key.fileobj.close()
                    continue
                target = buffers[key.data]
                if len(target) + len(chunk) > limits[key.data]:
                    raise OutputLimitExceeded(key.data)
                target.extend(chunk)
                if key.data == "stderr" and on_stderr_line is not None:
                    while (end := target.find(b"\n", stderr_offset)) != -1:
                        on_stderr_line(
                            target[stderr_offset:end].decode("utf-8", errors="replace")
                        )
                        stderr_offset = end + 1
        process.wait(timeout=max(0, deadline - time.monotonic()))
    except BaseException:
        if process.poll() is None:
            process.kill()
        process.wait()
        raise
    finally:
        selector.close()
        for stream in (process.stdout, process.stderr):
            if stream and not stream.closed:
                stream.close()
    return subprocess.CompletedProcess(
        args,
        process.returncode,
        stdout=bytes(buffers["stdout"]).decode("utf-8", errors="replace"),
        stderr=bytes(buffers["stderr"]).decode("utf-8", errors="replace"),
    )
