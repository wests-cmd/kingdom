"""Small pytest entry point shared by source and frozen Kingdom deployments.

The desktop backend and this runner are separate frozen executables. Keeping
pytest in this runner lets the packaged app execute its governed QA task without
assuming a system Python installation.
"""
from __future__ import annotations

import sys

import pytest


def main(argv=None):
    arguments = sys.argv[1:] if argv is None else list(argv)
    return int(pytest.main(arguments))


if __name__ == "__main__":
    raise SystemExit(main())
