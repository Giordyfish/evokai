"""A mailbox, whoever reads it: the e-mail channel, a workflow's trigger, a connector's tools.

- ``message``: reading a message, its sender's authentication, loop protection, replies;
- ``imap``: polling a folder from where the last poll stopped, folder names, finding a message;
- ``smtp``: sending, telling a refusal from a message that may have left;
- ``ledger``: what was already started or done, so nothing is done twice after a crash;
- ``store``: the watched folders (their position, their health) and the ledger, in the database.
"""
