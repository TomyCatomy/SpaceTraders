"""What the scripts' command lines share."""
import signal


def stop_on_signals() -> None:
    """Interrupt and terminate both stop the run cleanly. A shell that starts it in the background ignores the
    interrupt, so the default handler is put back; `asyncio.run` then cancels the run on it."""
    signal.signal(signal.SIGINT, signal.default_int_handler)
    signal.signal(signal.SIGTERM, lambda *_: signal.raise_signal(signal.SIGINT))
