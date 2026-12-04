"""Capstan shared UI toolkit: theme client, typography, text, style, trim, edges.

This is a pkgutil namespace package. The full-screen player UI lives in
capstan_player_ui (capstan-widgets); capstan-widgets still ships deprecated
capstan_ui.<module> aliases for it in this namespace.
"""
from pkgutil import extend_path

__path__ = extend_path(__path__, __name__)

from ._version import __version__ as __version__   # the one version source
