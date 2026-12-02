"""Test-only stand-in for fcntl on Windows."""

LOCK_SH, LOCK_EX, LOCK_NB, LOCK_UN = 1, 2, 4, 8
F_GETFL = F_SETFL = F_GETFD = F_SETFD = 0


def fcntl(*_a, **_k):
    return 0


def flock(*_a, **_k):
    return None


def lockf(*_a, **_k):
    return None


def ioctl(*_a, **_k):
    return 0
