"""Evokai Desktop: the same service on one person's computer.

Nothing here is another engine: the gateway, the guard, the agents and the console are the
server's. This package holds only what a computer needs:

- :mod:`evokai.desktop.profile`: where the data is, and the settings of a single-person install;
- :mod:`evokai.desktop.tools`: connecting Claude Code and Codex, and putting their settings back;
- :mod:`evokai.desktop.service`: the person's choices (what is protected, what is hidden);
- :mod:`evokai.desktop.straight`: what lets open sessions work while Evokai is closed;
- :mod:`evokai.desktop.command`: ``evokai desktop``.

A feature that is not about the computer belongs in the service, for both.
"""
