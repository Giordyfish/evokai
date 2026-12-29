"""New versions: a notice in the console, and an update button for single-server installs.

Everything about updates lives in this package, behind two questions:

- ``available(settings)``: does this install have anything to do with updates at all? When it says
  no, nothing is asked over the network, no job runs, the routes answer ``available: false`` and
  the console shows nothing.
- ``installable(settings)``: may the console ask the updater to install a version? Only a Docker
  Compose install that opted in (``EVOKAI_UPDATES_DIR``, docker-compose.updates.yml).

The parts:

- ``releases``: the published releases, read from the project's release list, and their notes as
  plain text;
- ``notice``: the check every few hours, what the console shows, the owner's choices;
- ``channel``: the files through which the service and the updater talk;
- ``routes``: the console's routes;
- ``updater``: the separate program (``evokai updater``) that alone holds the Docker socket, with
  ``docker`` (the Engine API) and ``database`` (backup and restore).
"""

from evokai.updates.switch import available, installable

__all__ = ["available", "installable"]
