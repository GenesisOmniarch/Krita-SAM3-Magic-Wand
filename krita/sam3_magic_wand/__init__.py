"""Krita SAM3 Magic Wand: an object-aware magic wand on the canvas (SAM 3.1).

Registers an action (Tools > Scripts > SAM3 Magic Wand, shortcut assignable
in Settings > Configure Krita > Keyboard Shortcuts) and a docker with the
tool options.  The model runs in a child process that talks to Krita through
pipes only (no server, no port).
"""

from .extension import register

register()
