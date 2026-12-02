"""Test-only stand-in for aiousbwatcher (Linux only)."""


class InotifyNotAvailableError(Exception):
    pass


class AIOUSBWatcher:
    def __init__(self, *a, **k):
        pass

    def async_start(self, *a, **k):
        raise InotifyNotAvailableError

    def async_register_callback(self, *a, **k):
        return lambda: None
