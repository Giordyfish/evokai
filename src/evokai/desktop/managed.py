r"""What whoever manages this computer decided for Evokai Desktop: the company's server.

A company that installs the program on its computers (Intune, Jamf, a package) writes one value, in
the place each system has for it and that only an administrator can change. The program then opens
with an invitation to sign in with the work account: nobody types an address or a code. Joining
stays the person's click.

- Windows: ``HKLM\Software\Policies\Evokai``, value ``Server`` (text).
- macOS: a configuration profile for ``io.github.giordyfish.evokai``, key ``Server``.
- Linux: ``/etc/evokai/desktop.json``, ``{"server": "https://..."}``.
"""

from __future__ import annotations

import json
import logging
import plistlib
import sys
from pathlib import Path
from typing import Any
from xml.parsers.expat import ExpatError

log = logging.getLogger("evokai.desktop")

LINUX = Path("/etc/evokai/desktop.json")
MACOS = Path("/Library/Managed Preferences/io.github.giordyfish.evokai.plist")
WINDOWS = r"Software\Policies\Evokai"


def _registry() -> Any:
    """The value in the registry.

    Returns:
        It.
    """
    import winreg  # Windows only

    reg: Any = winreg
    with reg.OpenKey(reg.HKEY_LOCAL_MACHINE, WINDOWS, 0, reg.KEY_READ | reg.KEY_WOW64_64KEY) as k:
        return reg.QueryValueEx(k, "Server")[0]


def server(platform: str = sys.platform) -> str:
    """The address of the server this computer's company uses.

    Returns:
        It, or an empty text when nobody said it (or what is written cannot be read).
    """
    try:
        if platform == "win32":
            said = _registry()
        elif platform == "darwin":
            said = plistlib.loads(MACOS.read_bytes()).get("Server")
        else:
            said = json.loads(LINUX.read_text(encoding="utf-8")).get("server")
    except FileNotFoundError:
        return ""
    except (OSError, ValueError, AttributeError, ExpatError) as e:
        log.warning("managed_settings_unreadable", extra={"error": type(e).__name__})
        return ""
    return said.strip()[:300] if isinstance(said, str) else ""
