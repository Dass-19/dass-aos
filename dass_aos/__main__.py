"""Allow `python -m dass_aos <command>`."""
from pathlib import Path
import sys

# ponytail: PreInvocation runs on every Antigravity turn; bypass full CLI imports when handling the hook
if sys.argv[1:] == ["refresh", "--hook", "antigravity"]:
    from .constants import configure_utf8_output
    from .native.antigravity import refresh_hook

    configure_utf8_output()
    print(refresh_hook(Path.cwd(), sys.stdin.buffer.read()))
    sys.exit(0)

from .cli import main

sys.exit(main())
