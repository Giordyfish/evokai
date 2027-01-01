"""What the chats need from the computer: a trusted certificate and the address of the PAC file.

Both belong to the person, not to the computer, and need no administrator: the certificate goes in
the person's own store, the PAC in their own network settings. Both are put back: the network
setting whenever Evokai pauses or quits, the certificate when the chats are turned off or Evokai is
removed. A proxy that was already set (a company's, a VPN's) is never replaced.

- Linux: the certificate stores of Chrome, Chromium and Firefox (``certutil`` of the NSS tools),
  the session's ``NODE_EXTRA_CA_CERTS`` for the editors and the command line tools, and the
  network settings of GNOME (and the desktops that share them) or KDE.
- macOS: the login keychain, and every network service.
- Windows: the person's root store, and their Internet settings.
"""

from __future__ import annotations

import contextlib
import logging
import os
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] (fixed commands, no shell)
import sys
from pathlib import Path
from typing import Any

from evokai.desktop.tools import ClaudeCode, ToolError

log = logging.getLogger("evokai.desktop")

NAME = "Evokai Desktop"
PATH_MARK = "/v1/desktop/proxy.pac"
"""How a PAC address is recognised as Evokai's, also after a crash."""


class NotPossible(RuntimeError):
    """The computer's settings cannot be changed; ``code`` says why."""

    def __init__(self, code: str, message: str = "") -> None:
        """Say why (``other_proxy``, ``desktop``, ``nss_tools``, ``refused``)."""
        super().__init__(message or code)
        self.code = code


def _env() -> dict[str, str]:
    """The environment for the system's own programs: without what an AppImage adds.

    Returns:
        The variables.
    """
    mount = os.environ.get("APPDIR")
    env = {k: v for k, v in os.environ.items() if not (mount and mount in v) or k == "PATH"}
    if mount:
        env["PATH"] = os.pathsep.join(
            p for p in os.environ.get("PATH", "").split(os.pathsep) if mount not in p
        )
    return env


def _run(*command: str, timeout: float = 20) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] (our commands)
            command,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            check=False,
            env=_env(),
            stdin=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError) as e:
        raise NotPossible("refused", f"{Path(command[0]).name}: {type(e).__name__}") from e


def _must(*command: str, timeout: float = 20) -> str:
    done = _run(*command, timeout=timeout)
    if done.returncode != 0:
        said = (done.stderr or done.stdout).strip().splitlines()
        why = said[-1][:200] if said else f"exit code {done.returncode}"
        raise NotPossible("refused", f"{Path(command[0]).name}: {why}")
    return done.stdout


def ours(url: str) -> bool:
    """Whether a PAC address is Evokai Desktop's.

    Returns:
        True when it is.
    """
    return url.startswith("http://127.0.0.1:") and PATH_MARK in url


# The PAC file


class Gnome:
    """GNOME's settings, which Chrome, Firefox and most apps read there."""

    SCHEMA = "org.gnome.system.proxy"

    def _get(self, key: str) -> str:
        return _must("gsettings", "get", self.SCHEMA, key).strip().strip("'")

    @staticmethod
    def _mine(now: dict[str, Any]) -> bool:
        return now["mode"] == "auto" and ours(now["url"])

    def current(self) -> dict[str, Any]:
        """What is set now.

        Returns:
            mode, url.
        """
        return {"mode": self._get("mode"), "url": self._get("autoconfig-url")}

    def pointed(self) -> bool:
        """Whether the apps are told to come through Evokai now.

        Returns:
            True when they are.
        """
        return self._mine(self.current())

    def check(self) -> None:
        """Whether nobody else's proxy is set.

        Raises:
            NotPossible: One is (``other_proxy``).
        """
        now = self.current()
        if now["mode"] != "none" and not self._mine(now):
            raise NotPossible("other_proxy")

    def set(self, url: str) -> None:
        """Send the AI hosts to Evokai."""
        self.check()
        _must("gsettings", "set", self.SCHEMA, "autoconfig-url", url)
        _must("gsettings", "set", self.SCHEMA, "mode", "auto")

    def clear(self) -> None:
        """Take Evokai's address away."""
        now = self.current()
        if self._mine(now):
            _must("gsettings", "set", self.SCHEMA, "mode", "none")
        if ours(now["url"]):  # with another mode, chosen since, only the address goes
            _must("gsettings", "reset", self.SCHEMA, "autoconfig-url")


class Kde:
    """KDE's settings (``kioslaverc``), which Chrome reads there."""

    GROUP = ("--file", "kioslaverc", "--group", "Proxy Settings", "--key")

    def __init__(self) -> None:
        """Find the version's commands.

        Raises:
            NotPossible: They are not there (``desktop``).
        """
        found = next((v for v in ("6", "5") if shutil.which(f"kwriteconfig{v}")), None)
        if found is None:
            raise NotPossible("desktop")
        self.read, self.write = f"kreadconfig{found}", f"kwriteconfig{found}"

    @staticmethod
    def _mine(now: dict[str, Any]) -> bool:
        return now["mode"] == "2" and ours(now["url"])

    def current(self) -> dict[str, Any]:
        """What is set now.

        Returns:
            mode (``0``: no proxy, ``2``: a PAC file), url.
        """
        return {
            "mode": _must(self.read, *self.GROUP, "ProxyType").strip() or "0",
            "url": _must(self.read, *self.GROUP, "Proxy Config Script").strip(),
        }

    def pointed(self) -> bool:
        """Whether the apps are told to come through Evokai now.

        Returns:
            True when they are.
        """
        return self._mine(self.current())

    def check(self) -> None:
        """Whether nobody else's proxy is set.

        Raises:
            NotPossible: One is (``other_proxy``).
        """
        now = self.current()
        if now["mode"] != "0" and not self._mine(now):
            raise NotPossible("other_proxy")

    def set(self, url: str) -> None:
        """Send the AI hosts to Evokai."""
        self.check()
        _must(self.write, *self.GROUP, "Proxy Config Script", url)
        _must(self.write, *self.GROUP, "ProxyType", "2")
        self._tell()

    def clear(self) -> None:
        """Take Evokai's address away."""
        now = self.current()
        if self._mine(now):
            _must(self.write, *self.GROUP, "ProxyType", "0")
        if ours(now["url"]):
            _must(self.write, *self.GROUP, "Proxy Config Script", "")
            self._tell()

    @staticmethod
    def _tell() -> None:
        with contextlib.suppress(NotPossible):  # programs already open read it again
            _run(
                "dbus-send",
                "--type=signal",
                "/KIO/Scheduler",
                "org.kde.KIO.Scheduler.reparseSlaveConfiguration",
                "string:",
            )


class Mac:
    """Every network service of a Mac."""

    TOOL = "/usr/sbin/networksetup"

    def _services(self) -> list[str]:
        lines = _must(self.TOOL, "-listallnetworkservices").splitlines()[1:]
        return [s for s in lines if s and not s.startswith("*")]  # an asterisk: turned off

    def _auto(self, service: str) -> tuple[str, bool]:
        said = dict(
            line.split(": ", 1)
            for line in _must(self.TOOL, "-getautoproxyurl", service).splitlines()
            if ": " in line
        )
        url = said.get("URL", "")
        return ("" if url == "(null)" else url), said.get("Enabled") == "Yes"

    def _other(self, service: str) -> bool:
        url, on = self._auto(service)
        if on and not ours(url):
            return True
        return any(
            "Enabled: Yes" in _must(self.TOOL, kind, service).splitlines()
            for kind in ("-getsecurewebproxy", "-getsocksfirewallproxy")
        )

    def pointed(self) -> bool:
        """Whether the apps are told to come through Evokai now.

        Returns:
            True when they are.
        """
        now = [self._auto(s) for s in self._services()]
        return bool(now) and all(on and ours(url) for url, on in now)

    def check(self) -> None:
        """Whether nobody else's proxy is set.

        Raises:
            NotPossible: One is (``other_proxy``).
        """
        if any(self._other(s) for s in self._services()):
            raise NotPossible("other_proxy")

    def set(self, url: str) -> None:
        """Send the AI hosts to Evokai."""
        self.check()
        for s in self._services():
            _must(self.TOOL, "-setautoproxyurl", s, url)
            _must(self.TOOL, "-setautoproxystate", s, "on")

    def clear(self) -> None:
        """Take Evokai's address away."""
        for s in self._services():
            if ours(self._auto(s)[0]):
                _must(self.TOOL, "-setautoproxyurl", s, " ")
                _must(self.TOOL, "-setautoproxystate", s, "off")


class Windows:
    """The person's Internet settings."""

    KEY = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
    VALUE = "AutoConfigURL"

    def _read(self, name: str) -> Any:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.KEY) as k:  # ty: ignore[missing-attribute]
            try:
                return winreg.QueryValueEx(k, name)[0]  # ty: ignore[missing-attribute]
            except FileNotFoundError:
                return None

    def _write(self, url: str | None) -> None:
        import ctypes
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.KEY, 0, winreg.KEY_SET_VALUE) as k:  # ty: ignore[missing-attribute]
            if url is None:
                with contextlib.suppress(FileNotFoundError):
                    winreg.DeleteValue(k, self.VALUE)  # ty: ignore[missing-attribute]
            else:
                winreg.SetValueEx(k, self.VALUE, 0, winreg.REG_SZ, url)  # ty: ignore[missing-attribute]
        changed, refresh = 39, 37
        for option in (changed, refresh):  # programs already open read it again
            ctypes.windll.wininet.InternetSetOptionW(0, option, 0, 0)  # ty: ignore[missing-attribute]

    def pointed(self) -> bool:
        """Whether the apps are told to come through Evokai now.

        Returns:
            True when they are.
        """
        return ours(str(self._read(self.VALUE) or ""))

    def check(self) -> None:
        """Whether nobody else's proxy is set.

        Raises:
            NotPossible: One is (``other_proxy``).
        """
        now = str(self._read(self.VALUE) or "")
        if self._read("ProxyEnable") or (now and not ours(now)):
            raise NotPossible("other_proxy")

    def set(self, url: str) -> None:
        """Send the AI hosts to Evokai."""
        self.check()
        self._write(url)

    def clear(self) -> None:
        """Take Evokai's address away."""
        if ours(str(self._read(self.VALUE) or "")):
            self._write(None)


def network(platform: str = sys.platform) -> Any:
    """The network settings of this computer (``check()``, ``set(url)``, ``clear()``).

    Returns:
        Them.

    Raises:
        NotPossible: A desktop whose settings Evokai does not know (``desktop``).
    """
    if platform == "win32":
        return Windows()
    if platform == "darwin":
        return Mac()
    names = os.environ.get("XDG_CURRENT_DESKTOP", "").upper().split(":")
    if "KDE" in names:
        return Kde()
    shares = {"GNOME", "UNITY", "X-CINNAMON", "CINNAMON", "MATE", "BUDGIE", "PANTHEON", "COSMIC"}
    if shares & set(names) and shutil.which("gsettings"):
        return Gnome()
    raise NotPossible("desktop")


# The certificate


def _named(root: Path) -> str:
    """Whose a certificate says it is: Evokai has one for the AIs, and one for OneDrive.

    Returns:
        The name it goes by in a store.
    """
    from cryptography import x509
    from cryptography.x509.oid import NameOID

    try:
        cert = x509.load_pem_x509_certificate(root.read_bytes())
        return str(cert.subject.get_attributes_for_oid(NameOID.ORGANIZATION_NAME)[0].value)
    except (OSError, ValueError, IndexError):
        return NAME


class EditorsEnv:
    """The certificate for the programs of a Linux session that read no store of the person's.

    Editors (VS Code, Cursor, Windsurf, Kiro) and command line tools run on Node, which trusts one
    more file named by ``NODE_EXTRA_CA_CERTS``. The session's own settings name it: programs opened
    after the next sign-in see it (those the session's manager starts, at once). A value the
    person, or another program, already gave is left alone.
    """

    NAME = "NODE_EXTRA_CA_CERTS"

    @staticmethod
    def file() -> Path:
        """Where the session reads it.

        Returns:
            The file, of Evokai alone.
        """
        base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
        return Path(base) / "environment.d" / "60-evokai-desktop.conf"

    def add(self, root: Path) -> None:
        """Name the certificate."""
        now = os.environ.get(self.NAME, "")
        if now and now != str(root):
            return
        file = self.file()
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(
            f"# Evokai Desktop: the certificate of this computer.\n{self.NAME}={root}\n"
        )
        self._tell("set-environment", f"{self.NAME}={root}")

    def remove(self) -> None:
        """Name it no more."""
        file = self.file()
        if file.is_file():
            file.unlink()
            self._tell("unset-environment", self.NAME)

    @staticmethod
    def _tell(what: str, value: str) -> None:
        if shutil.which("systemctl"):
            with contextlib.suppress(NotPossible):  # no session manager: from the next sign-in
                _run("systemctl", "--user", what, value)


class NssStores:
    """The certificate stores of Chrome, Chromium and Firefox on Linux."""

    def __init__(self) -> None:
        """Find ``certutil``.

        Raises:
            NotPossible: It is not installed (``nss_tools``).
        """
        if shutil.which("certutil") is None:
            raise NotPossible("nss_tools")

    @staticmethod
    def stores() -> list[Path]:
        """The folders that hold a store.

        Returns:
            Them, the browsers' shared one first (made when there is none).
        """
        home = Path.home()
        shared = [home / ".pki" / "nssdb", home / ".local" / "share" / "pki" / "nssdb"]
        found = [p for p in shared if (p / "cert9.db").is_file()]
        if not found:
            shared[0].mkdir(parents=True, exist_ok=True, mode=0o700)
            _must("certutil", "-N", "-d", f"sql:{shared[0]}", "--empty-password")
            found = [shared[0]]
        found += [
            db.parent
            for base in (
                ".mozilla/firefox",
                ".config/mozilla/firefox",
                "snap/firefox/common/.mozilla/firefox",
                ".var/app/org.mozilla.firefox/.mozilla/firefox",
            )
            for db in (home / base).glob("*/cert9.db")
        ]
        found += [db.parent for db in home.glob("snap/chromium/current/.pki/nssdb/cert9.db")]
        return found

    def add(self, root: Path) -> None:
        """Trust the certificate for web sites."""
        name = _named(root)
        for store in self.stores():
            _run("certutil", "-D", "-d", f"sql:{store}", "-n", name)
            _must("certutil", "-A", "-d", f"sql:{store}", "-t", "C,,", "-n", name, "-i", str(root))
        if name != NAME:
            return  # the programs that read no store of the person's have one place, for the AIs
        EditorsEnv().add(root)
        try:
            if not ClaudeCode().trust(root, _backups(root)):
                log.info("claude_code_certificate_not_named")
        except (ToolError, OSError) as e:
            log.warning("claude_code_certificate_not_named", extra={"error": str(e)[:200]})

    def remove(self, root: Path) -> None:
        """Trust it no more."""
        name = _named(root)
        if name == NAME:
            EditorsEnv().remove()
            with contextlib.suppress(ToolError, OSError):
                ClaudeCode().distrust(root, _backups(root))
        for store in self.stores():
            _run("certutil", "-D", "-d", f"sql:{store}", "-n", name)


def _backups(root: Path) -> Path:
    """Where the program keeps the settings it changed, next to the certificate's folder.

    Returns:
        The folder.
    """
    return root.parent.parent / "backups"


class Keychain:
    """The person's login keychain on a Mac. The system asks them to confirm."""

    TOOL = "/usr/bin/security"

    @staticmethod
    def _keychain() -> str:
        return str(Path.home() / "Library" / "Keychains" / "login.keychain-db")

    def add(self, root: Path) -> None:
        """Trust the certificate for web sites."""
        if _run(self.TOOL, "verify-cert", "-c", str(root), "-p", "ssl", "-l").returncode == 0:
            return
        where = ("-k", self._keychain())
        _must(
            self.TOOL,
            "add-trusted-cert",
            "-r",
            "trustRoot",
            "-p",
            "ssl",
            *where,
            str(root),
            timeout=300,
        )

    def remove(self, root: Path) -> None:
        """Trust it no more."""
        name = _named(root)
        if root.is_file():
            _run(self.TOOL, "remove-trusted-cert", str(root), timeout=300)
        _run(self.TOOL, "delete-certificate", "-c", f"{name} gateway proxy root CA")


class RootStore:
    """The person's root store on Windows. The system asks them to confirm."""

    @staticmethod
    def _tool() -> str:
        return str(Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32" / "certutil.exe")

    @staticmethod
    def _thumbprint(root: Path) -> str:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes

        cert = x509.load_pem_x509_certificate(root.read_bytes())
        return cert.fingerprint(hashes.SHA1()).hex()  # ruff: ignore[suspicious-insecure-hash-usage] (the store's name)

    def add(self, root: Path) -> None:
        """Trust the certificate."""
        known = _run(self._tool(), "-user", "-store", "Root", self._thumbprint(root))
        if known.returncode != 0:
            _must(self._tool(), "-user", "-addstore", "Root", str(root), timeout=300)

    def remove(self, root: Path) -> None:
        """Trust it no more."""
        if root.is_file():
            thumb = self._thumbprint(root)
            _run(self._tool(), "-user", "-delstore", "Root", thumb, timeout=300)


def trust(platform: str = sys.platform) -> Any:
    """The person's certificate store (``add(root)``, ``remove(root)``).

    Returns:
        It (making it says ``nss_tools`` on a Linux without ``certutil``).
    """
    if platform == "win32":
        return RootStore()
    if platform == "darwin":
        return Keychain()
    return NssStores()
