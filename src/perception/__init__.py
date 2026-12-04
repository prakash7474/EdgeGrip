"""Compatibility shim for the M1 perception package.

The implementation lives in ``edgegrip.perception``; this package exposes the
same public API at the top level requested by the M1 specification.
"""

from edgegrip.perception import *  # noqa: F401,F403
from edgegrip.perception import (  # noqa: F401
    __all__ as _edgegrip_all,
)

__all__ = list(_edgegrip_all)
