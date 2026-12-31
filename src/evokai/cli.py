"""Command line: serve, migrate, bootstrap, generate keys, types of an agent's tools."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import os
import sys
from pathlib import Path
from typing import Any
from urllib.parse import quote

from evokai.core.config import Settings, get_settings


def _migrate(settings: Settings) -> None:
    from alembic import command
    from alembic.config import Config

    root = Path(__file__).resolve().parents[2]
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    cfg.attributes["settings"] = settings
    command.upgrade(cfg, "head")


def _db_setup(settings: Settings) -> None:
    """Create the runtime role and the schema, migrate, grant. Idempotent.

    Run with an owner ``EVOKAI_DATABASE_URL``. On Postgres: role ``EVOKAI_APP_DB_ROLE`` (created
    with ``EVOKAI_APP_DB_PASSWORD``, password reset on every run), schema ``EVOKAI_DATABASE_SCHEMA``
    (default ``evokai``) owned by the owner, migrations into it, then USAGE on the schema and CRUD
    on its tables for the role. Elsewhere it only migrates.
    """
    from evokai.db.engine import async_url
    from evokai.db.setup import grant, prepare

    if not async_url(settings.database_url).startswith("postgresql"):
        _migrate(settings)
        return
    settings = settings.model_copy(update={"database_schema": settings.database_schema or "evokai"})
    asyncio.run(prepare(settings))
    _migrate(settings)
    asyncio.run(grant(settings))


def _prepare(settings: Settings, *, rotate: bool, migrate: bool, show_key: bool = True) -> Settings:
    """Keys from the state directory, then the migrations when asked.

    The keys are generated on first use; the operator key is printed when created only with
    ``show_key`` (``evokai init``): the server says how to read it instead.

    Returns:
        The settings with their keys.
    """
    from evokai.core.state import apply_state, banner

    state = apply_state(settings, rotate_operator=rotate)
    settings = state.settings
    if migrate:
        if settings.database_url.startswith("sqlite"):
            _migrate(settings)
        else:
            _db_setup_or_migrate(settings)
    if state.created or settings.state_dir:
        sys.stdout.write(banner(settings, state.operator_key, show_key=show_key) + "\n")
        sys.stdout.flush()
    return settings


def _db_setup_or_migrate(settings: Settings) -> None:
    """Migrate; on Postgres with a schema, create the schema first (the owner runs the service)."""
    from evokai.db.engine import async_url

    if settings.database_schema and async_url(settings.database_url).startswith("postgresql"):
        from evokai.db.setup import prepare

        asyncio.run(prepare(settings, role=False))
    _migrate(settings)


def _connectors(args: argparse.Namespace) -> int:
    """``evokai connectors list|check|serve``.

    Returns:
        Exit code.
    """
    import yaml

    from evokai.agents.bootstrap import expand_env
    from evokai.connectors import build, describe
    from evokai.core.errors import AppError

    if args.action == "list":
        for d in describe():
            keys = ", ".join(
                f"{k}{'*' if k in d['schema'].get('required', []) else ''}"
                for k in d["schema"].get("properties", {})
            )
            sys.stdout.write(f"{d['kind']:<16} {d['title']}\n{'':<16} {keys}\n")
        sys.stdout.write("(* required; keys ending in _env name environment variables)\n")
        return 0
    spec = yaml.safe_load(expand_env(Path(args.file).read_text(encoding="utf-8"))) or {}
    try:
        connector = build(args.name, str(spec.get("connector")), spec.get("config"))
    except AppError as e:
        sys.stderr.write(e.message + "\n")
        return 2
    if args.action == "check":
        tools = asyncio.run(connector.list_tools())
        for t in tools:
            sys.stdout.write(
                f"{t.name:<28} {'writes' if t.mutating else 'reads'}  {t.description}\n"
            )
        asyncio.run(connector.close())
        return 0
    import uvicorn

    from evokai.connectors.server import mcp_app

    token = os.environ.get(args.token_env, "") if args.token_env else None
    if args.token_env and not token:
        sys.stderr.write(f"{args.token_env} is empty\n")
        return 2
    uvicorn.run(mcp_app(connector, token), host=args.host, port=args.port, log_config=None)
    return 0


def _module(args: argparse.Namespace, settings: Settings) -> int:
    """``evokai module purge <applications|gateway>``: a module's data, for good (module off).

    Dry run first (counts), then an optional export, then the confirmation: typing the module's
    name, or ``--yes`` for scripts.

    Returns:
        Exit code.
    """
    import getpass

    from evokai import module_purge
    from evokai.services import build_services

    out = sys.stdout.write

    async def run() -> int:
        svc = build_services(settings)
        try:
            try:
                plan = await module_purge.plan(svc.store, args.module)
            except module_purge.PurgeRefused as e:
                sys.stderr.write(f"{e}\n")
                return 2
            out(f"Module {plan.module}: {len(plan.ids)} rows of its kind")
            out(f" ({', '.join(plan.slugs[:20])}{', ...' if len(plan.slugs) > 20 else ''})\n")
            for table, n in sorted(plan.counts.items()):
                out(f"  {table:<36} {n}\n")
            out(f"  live keys to revoke: {plan.keys}\n")
            out("Outside Evokai, these stay and are yours to remove:\n")
            for item in module_purge.OUTSIDE[plan.module]:
                out(f"  - {item}\n")
            if not plan.ids:
                out("Nothing to purge.\n")
                return 0
            interactive = sys.stdin.isatty() and not args.yes
            export = args.export
            if export is None and interactive:
                export = input("Export the rows first? A file path, or empty to skip: ").strip()
            if export:
                n = await module_purge.export(svc.store, plan, Path(export))
                out(f"Exported {n} rows to {export}\n")
            if args.dry_run:
                out("Dry run: nothing deleted.\n")
                return 0
            if not args.yes:
                if not interactive:
                    sys.stderr.write("Not a terminal: pass --yes to delete.\n")
                    return 2
                typed = input(f"Type {plan.module} to delete all of this for good: ").strip()
                if typed != plan.module:
                    out("Not confirmed: nothing deleted.\n")
                    return 1
            by = f"cli:{getpass.getuser()}"
            deleted = await module_purge.purge(
                svc.store, plan, by, end_sandboxes=svc.code.ender(svc.keyring)
            )
            out(f"Purged module {plan.module}: {sum(deleted.values())} rows deleted, ")
            out(f"{plan.keys} keys revoked.\n")
            return 0
        finally:
            await svc.close()

    return asyncio.run(run())


def _types(args: argparse.Namespace) -> int:
    """``evokai types``: the ``.d.ts`` of an agent's tools (``GET /v1/admin/agents/{name}/types``).

    Returns:
        Exit code.
    """
    import httpx

    key = os.environ.get(args.key_env, "")
    if not key:
        sys.stderr.write(f"{args.key_env} is empty: set it to the application's admin key\n")
        return 2
    url = f"{args.url.rstrip('/')}/v1/admin/agents/{quote(args.agent, safe='')}/types"
    headers = {"Authorization": f"Bearer {key}"}
    if args.credential_env:
        headers["X-Evokai-Credential"] = os.environ.get(args.credential_env, "")
    try:
        r = httpx.get(url, headers=headers, timeout=60)
    except httpx.HTTPError as e:
        sys.stderr.write(f"{url}: {type(e).__name__}\n")
        return 1
    if r.status_code != 200:
        sys.stderr.write(f"{url}: {r.status_code} {r.text[:500]}\n")
        return 1
    if args.out:
        Path(args.out).write_text(r.text, encoding="utf-8")
    else:
        sys.stdout.write(r.text)
    return 0


def _rekey(settings: Settings, *, check: bool) -> int:
    """``evokai rekey``: stored secrets encrypted again with the current encryption key.

    Returns:
        0, or 1 when a value no configured key decrypts was found (it is left as it is).
    """
    from evokai.rekey import rekey
    from evokai.services import build_services

    async def run() -> Any:
        svc = build_services(settings)
        try:
            return await rekey(svc.db, svc.keyring, dry_run=check)
        finally:
            await svc.close()

    report = asyncio.run(run())
    verb = "would encrypt" if check else "encrypted"
    sys.stdout.write(f"{verb} {report.rotated} stored secrets again with the current key\n")
    for where in report.unreadable:
        sys.stdout.write(f"unreadable with every configured key: {where}\n")
    return 1 if report.unreadable else 0


def _audit(args: argparse.Namespace, settings: Settings) -> int:
    """Check the audit log's hash chains, or erase who made some changes.

    Returns:
        0; 1 when a chain is broken or nothing was done; 2 for a wrong argument.
    """
    from evokai import audit_chain
    from evokai.services import build_services

    out = sys.stdout.write

    async def verify() -> int:
        svc = build_services(settings)
        try:
            slugs = {x.id: x.slug for x in await svc.store.applications.all(kind=None)}
            if args.application or args.expect:
                found = [k for k, slug in slugs.items() if slug == args.application]
                if args.application and not found:
                    sys.stderr.write("unknown application\n")
                    return 2
                chains = found or [audit_chain.DEPLOYMENT]
            else:
                chains = await audit_chain.chains(svc.db)
            broken = False
            for chain in chains:
                app_id = None if chain == audit_chain.DEPLOYMENT else chain
                r = await svc.store.audit.verify(app_id, args.expect)
                broken |= not r.ok
                out(
                    f"{slugs.get(chain, chain)}: {'intact' if r.ok else 'BROKEN'}, "
                    f"{r.checked} checked, {r.before} from before the chain, "
                    f"{r.erased} with the person erased, deleted up to {r.deleted}, "
                    f"head {r.head or '-'}\n"
                )
                for p in r.problems:
                    out(f"  {p['kind']} at {p['seq'] or '-'} (entry {p['id'] or '-'})\n")
            return int(broken)
        except ValueError as e:
            sys.stderr.write(f"{e}\n")
            return 2
        finally:
            await svc.close()

    async def forget() -> int:
        svc = build_services(settings)
        try:
            n = await svc.store.audit.forget(args.actor, "cli")
        finally:
            await svc.close()
        out(f"erased the person from {n} entries\n")
        return 0 if n else 1

    if args.action == "verify":
        return asyncio.run(verify())
    if not args.yes:
        out("This cannot be undone. Type yes to erase who made these changes: ")
        sys.stdout.flush()
        if sys.stdin.readline().strip() != "yes":
            out("nothing erased\n")
            return 1
    return asyncio.run(forget())


def main(argv: list[str] | None = None) -> int:
    """Entry point.

    Args:
        argv: Arguments (defaults to sys.argv).

    Returns:
        Exit code.
    """
    parser = argparse.ArgumentParser(prog="evokai")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve", help="run the HTTP server")
    init = sub.add_parser(
        "init", help="generate the keys in EVOKAI_STATE_DIR (first start) and migrate the database"
    )
    init.add_argument(
        "--rotate-operator-key", action="store_true", help="replace the operator key (shown once)"
    )
    sub.add_parser(
        "operator-key", help="print the operator key kept in EVOKAI_STATE_DIR (never logged)"
    )
    sub.add_parser("migrate", help="apply database migrations")
    sub.add_parser(
        "db-setup", help="owner URL: create the runtime role and schema, migrate, grant (Postgres)"
    )
    boot = sub.add_parser("bootstrap", help="create or update an application from a YAML file")
    boot.add_argument("file")
    keys = sub.add_parser("keygen", help="print a new key")
    keys.add_argument("kind", choices=["srv", "adm", "signing", "encryption"])
    sub.add_parser("selftest", help="import everything and exit")
    sub.add_parser(
        "updater",
        help="install the versions the console asks for (a container apart, with the socket)",
    )
    sub.add_parser("purge", help="delete conversations past their time to live (for cron)")
    rekey = sub.add_parser(
        "rekey",
        help="encrypt every stored secret again with the first key of EVOKAI_ENCRYPTION_KEYS",
    )
    rekey.add_argument(
        "--check", action="store_true", help="count only: change nothing, report unreadable values"
    )
    conn = sub.add_parser("connectors", help="ready connectors: list, check a configuration, serve")
    conn_sub = conn.add_subparsers(dest="action", required=True)
    conn_sub.add_parser("list", help="the connector kinds and their configuration keys")
    for action in ("check", "serve"):
        c = conn_sub.add_parser(
            action,
            help="check a configuration and list its tools"
            if action == "check"
            else "run one connector as a standalone MCP server",
        )
        c.add_argument("file", help="a YAML file: {connector: <kind>, config: {...}}")
        c.add_argument("--name", default="connector")
        if action == "serve":
            c.add_argument("--port", type=int, default=8790)
            c.add_argument("--host", default="127.0.0.1")
            c.add_argument("--token-env", help="require this variable's value as a bearer token")
    types = sub.add_parser(
        "types", help="TypeScript types of an agent's tools, from a running Evokai (admin key)"
    )
    types.add_argument("--agent", required=True, help="the agent's name")
    types.add_argument("--out", help="write to this file instead of stdout")
    types.add_argument(
        "--url",
        default=os.environ.get("EVOKAI_URL", "http://localhost:8787/agent"),
        help="Evokai's base URL, with its path prefix (default $EVOKAI_URL or the local one)",
    )
    types.add_argument(
        "--credential-env",
        help="a variable holding a person's credential, for MCP servers that forward it",
    )
    types.add_argument(
        "--key-env",
        default="EVOKAI_ADMIN_KEY",
        help="the variable that holds the application's admin key (default EVOKAI_ADMIN_KEY)",
    )
    log = sub.add_parser(
        "audit", help="the audit log: check its hash chain, erase who made changes"
    )
    log_sub = log.add_subparsers(dest="action", required=True)
    check = log_sub.add_parser(
        "verify", help="check the hash chains; exits with 1 and says where when one is broken"
    )
    check.add_argument("--application", help="only this application (its slug)")
    check.add_argument(
        "--expect",
        help="a head noted at an earlier check (number:mac), of --application or the deployment",
    )
    erase = log_sub.add_parser(
        "forget", help="erase who made some changes and from where (the changes stay)"
    )
    erase.add_argument("actor", help="as the log names them, for example sso:<e-mail>")
    erase.add_argument("--yes", action="store_true", help="erase without asking (scripts)")
    mod = sub.add_parser("module", help="modules (applications, gateway): purge one that is off")
    mod_sub = mod.add_subparsers(dest="action", required=True)
    purge_mod = mod_sub.add_parser(
        "purge", help="delete a module's data for good (only while it is off; dry run first)"
    )
    purge_mod.add_argument("module", choices=["applications", "gateway"])
    purge_mod.add_argument("--yes", action="store_true", help="delete without asking (scripts)")
    purge_mod.add_argument("--dry-run", action="store_true", help="count only, delete nothing")
    purge_mod.add_argument("--export", help="write the rows to this JSON file before deleting")

    from evokai.desktop import command as desktop_command
    from evokai.gateway.proxy import run as proxy_run

    proxy_run.add_parser(sub)
    desktop_command.add_parser(sub)
    spec = sub.add_parser("openapi", help="print the OpenAPI schema (voice routes included)")
    spec.add_argument("--out", help="write to this file instead of stdout")
    args = parser.parse_args(argv)
    if args.cmd == "desktop":  # before the settings: a server's environment is not its own
        return desktop_command.run(args)
    settings = get_settings()

    if args.cmd == "init":
        settings = _prepare(settings, rotate=args.rotate_operator_key, migrate=True)
        return 0
    if args.cmd == "operator-key":
        from evokai.core.state import stored_operator_key

        if settings.operator_key:
            sys.stderr.write("The operator key comes from EVOKAI_OPERATOR_KEY.\n")
            return 1
        key = stored_operator_key(settings)
        if key is None:
            sys.stderr.write("No operator key in EVOKAI_STATE_DIR: run `evokai init`.\n")
            return 1
        sys.stdout.write(key + "\n")
        return 0
    if args.cmd == "serve":
        import uvicorn

        from evokai.main import create_app
        from evokai.observability.logging import setup_logging

        settings = _prepare(settings, rotate=False, migrate=settings.auto_migrate, show_key=False)
        setup_logging()
        app = create_app(settings)

        class Server(uvicorn.Server):
            """Lets the waiting computers go before it waits for the open requests to end."""

            def handle_exit(self, sig: int, frame: Any) -> None:
                super().handle_exit(sig, frame)
                app.state.services.changed.stop()

        server = Server(
            uvicorn.Config(
                app,
                host="0.0.0.0",  # ruff: ignore[hardcoded-bind-all-interfaces] (inside the container network)
                port=settings.port,
                log_config=None,
                proxy_headers=True,
            )
        )
        with contextlib.suppress(KeyboardInterrupt):
            server.run()
        return 0 if server.started else 3
    if args.cmd == "updater":
        from evokai.updates import updater

        return updater.main(settings.updates_dir, settings.update_releases_url)
    if args.cmd == "migrate":
        _migrate(settings)
        return 0
    if args.cmd == "db-setup":
        _db_setup(settings)
        return 0
    if args.cmd == "bootstrap":
        from evokai.agents.bootstrap import bootstrap, bootstrap_apps
        from evokai.services import build_services

        async def run() -> str:
            svc = build_services(settings)
            try:
                keys = {"srv": settings.bootstrap_server_key, "adm": settings.bootstrap_admin_key}
                app_id = await bootstrap(svc.store, svc.keyring, args.file, keys)
                await bootstrap_apps(svc.store, settings.bootstrap_apps)
                return app_id
            finally:
                await svc.close()

        sys.stdout.write(asyncio.run(run()) + "\n")
        return 0
    if args.cmd == "keygen":
        if args.kind in {"srv", "adm"}:
            from evokai.core.security import generate_key

            sys.stdout.write(generate_key(args.kind).value + "\n")
        elif args.kind == "encryption":
            from cryptography.fernet import Fernet

            sys.stdout.write(Fernet.generate_key().decode() + "\n")
        else:
            import secrets

            sys.stdout.write(secrets.token_urlsafe(48) + "\n")
        return 0
    if args.cmd == "rekey":
        return _rekey(settings, check=args.check)
    if args.cmd == "purge":
        from evokai import policies
        from evokai.services import build_services

        async def purge() -> tuple[int, int, int, int, int, int, int]:
            svc = build_services(settings)
            try:
                await policies.load_system(svc.store)  # the times to live it sets
                conversations = await svc.store.sessions.purge_expired(
                    end_sandboxes=svc.code.ender(svc.keyring)
                )
                traces = await svc.store.traces.purge()
                await svc.store.quality.purge()
                events = await svc.store.security_events.purge(settings.security_event_ttl_days)
                entries = await svc.store.audit.purge(settings.audit_ttl_days)
                documents = await svc.store.knowledge.purge()
                records = await svc.store.capabilities.purge()
                idle = (
                    await svc.connections.purge_idle(settings.connection_idle_days)
                    if svc.connections is not None
                    else 0
                )
                return conversations, traces, events, entries, documents, records, idle
            finally:
                await svc.close()

        conversations, traces, events, entries, documents, records, idle = asyncio.run(purge())
        sys.stdout.write(
            f"purged {conversations} conversations, {traces} traces, {events} security events, "
            f"{entries} audit entries, {documents} knowledge documents, "
            f"{records} capability records, {idle} idle connections\n"
        )
        return 0
    if args.cmd == "proxy":
        return proxy_run.main(args, settings)
    if args.cmd == "connectors":
        return _connectors(args)
    if args.cmd == "types":
        return _types(args)
    if args.cmd == "module":
        return _module(args, settings)
    if args.cmd == "audit":
        return _audit(args, settings)
    if args.cmd == "openapi":
        import json

        from evokai.main import create_app

        app = create_app(settings.model_copy(update={"voice_enabled": True}))
        text = json.dumps(app.openapi(), indent=2, ensure_ascii=False, sort_keys=True) + "\n"
        if args.out:
            Path(args.out).write_text(text, encoding="utf-8")
        else:
            sys.stdout.write(text)
        return 0
    if args.cmd == "selftest":
        import importlib.util

        from evokai.main import create_app

        probe = settings.model_copy(
            update={"production": False, "database_url": "sqlite+aiosqlite:///:memory:"}
        )
        create_app(probe)
        voice = importlib.util.find_spec("pipecat") is not None
        if voice:
            from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3
            from pipecat.audio.vad.silero import SileroVADAnalyzer

            from evokai.audio.voice.pipeline import VoiceServer  # ruff: ignore[unused-import]

            SileroVADAnalyzer()  # the bundled models load offline, on a read-only root
            LocalSmartTurnAnalyzerV3()

        guard = "no"
        if settings.prompt_guard_model:
            # An image built with Prompt Guard must load and run it offline, on a read-only root.
            from evokai.guard.classifiers.prompt_guard import PromptGuard

            pg = PromptGuard.from_settings(settings)
            try:
                asyncio.run(pg.warm_up())
            except Exception as e:
                sys.stderr.write(f"prompt_guard: {pg.status().reason or e}\n")
                return 1
            finally:
                pg.close()
            guard = "yes"
        personal = "no"
        if settings.pii_model:
            from evokai.guard.detector import PiiDetector

            detector = PiiDetector.from_settings(settings)
            try:
                asyncio.run(detector.warm_up())
            except Exception as e:
                sys.stderr.write(f"pii_model: {detector.status().reason or e}\n")
                return 1
            finally:
                detector.close()
            personal = "yes"
        read = "no"
        if settings.ocr_model:
            from evokai.guard.ocr import NotRead
            from evokai.guard.pictures import PictureReader

            reader = PictureReader.from_settings(settings)
            try:
                reader.warm_up()
            except NotRead as e:
                sys.stderr.write(f"ocr_model: {reader.status().reason or e}\n")
                return 1
            finally:
                reader.close()
            read = "yes"
        flavour = settings.image_flavour or "dev"
        sys.stdout.write(
            f"ok flavour={flavour} voice={'yes' if voice else 'no'} prompt_guard={guard} "
            f"pii_model={personal} ocr_model={read}\n"
        )
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
