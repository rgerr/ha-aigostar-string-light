"""Test-only stand-in for resource on Windows."""

RLIMIT_NOFILE = 7
RLIM_INFINITY = -1


def getrlimit(_r):
    return (8192, 8192)


def setrlimit(_r, _l):
    return None
