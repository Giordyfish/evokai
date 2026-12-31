"""Personal data in the pictures the tools of this computer send: the switch and its download.

The choice is in the gateway's policy (``pii.model.pictures``), the person's or their company's. The
networks that read the pictures (18 MB) are downloaded the first time it is on; until they are here
a picture cannot be read, and «Unread requests» (``input.unread``) says what happens to it.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from evokai import policies
from evokai.gateway import rules
from evokai.guard import SecurityPolicy, attached, ocr_files

if TYPE_CHECKING:
    from evokai.db import models as m

log = logging.getLogger("evokai.desktop")


@dataclass
class Download:
    """The download of the networks."""

    done: int = 0
    error: str = ""
    stop: bool = False
    task: asyncio.Task[None] | None = field(default=None, repr=False)

    @property
    def running(self) -> bool:
        """Whether it goes on now."""
        return self.task is not None and not self.task.done()


@dataclass
class Pictures:
    """The reading of pictures on this computer."""

    desk: Any
    download: Download = field(default_factory=Download)

    @property
    def folder(self) -> Path:
        """Where the networks are."""
        return self.desk.home / "models" / "ocr"

    def _on(self, gw: m.Application) -> bool:
        return attached.asked(rules.policy(self.desk.svc.guard, gw))

    async def choose(self, on: bool) -> None:
        """Turn the reading of pictures on or off."""
        self.desk.company.deciding()
        gw = await self.desk._gateway()
        said = SecurityPolicy.model_validate(gw.security or {}).stored() or {}
        pii = dict(said.get("pii") or {})
        model = {k: v for k, v in (pii.get("model") or {}).items() if k != "pictures"}
        security = SecurityPolicy.model_validate({
            **said,
            "pii": {**pii, "model": {**model, **({"pictures": True} if on else {})}},
        })
        await policies.save_application(
            self.desk.svc,
            gw,
            policies.PolicyContent(security=security, data_protection=None),
            by="desktop",
            force=True,
            parts=("security",),
        )
        self.desk.svc.gateway.forget(gw.id)
        self.follow(await self.desk._gateway())

    def follow(self, gw: m.Application) -> None:
        """Use the networks if the policy of now asks for them, after downloading them."""
        reader = self.desk.svc.guard.pictures
        if not self._on(gw):
            self.stop()
            if reader.model is not None:
                reader.point_at(None)
        elif ocr_files.present(self.folder):
            if reader.model != str(self.folder):
                reader.point_at(str(self.folder))
        elif self.download.running:
            self.download.stop = False
        else:
            self._fetch()

    def _fetch(self) -> None:
        run = self.download = Download()

        def progress(done: int) -> bool:
            run.done = done
            return not run.stop

        async def fetch() -> None:
            try:
                await asyncio.to_thread(ocr_files.fetch, self.folder, progress)
            except ocr_files.FetchError as e:
                run.error = "" if run.stop else str(e)
                log.warning("ocr_not_downloaded", extra={"error": str(e)[:200]})
                return
            self.follow(await self.desk._gateway())

        run.task = asyncio.create_task(fetch())

    def stop(self) -> None:
        """Stop a download."""
        self.download.stop = True

    async def view(self) -> dict[str, Any]:
        """What the Protection page shows.

        Returns:
            on, ready, downloading, done, size, error.
        """
        d = self.download
        return {
            "on": self._on(await self.desk._gateway()),
            "ready": ocr_files.present(self.folder),
            "downloading": d.running and not d.stop,
            "done": d.done,
            "size": ocr_files.SIZE,
            "error": d.error,
        }
