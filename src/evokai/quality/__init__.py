"""The quality of an agent's answers: are they supported, what is missing, what to change.

- ``claims``, ``judge`` and ``sources``: whether each sentence of an answer is supported by what
  was read in the conversation;
- ``questions``: the questions the knowledge bases could not answer, grouped by subject;
- ``improvements``: changes to an agent drafted from what went wrong, for a person to decide.
"""
