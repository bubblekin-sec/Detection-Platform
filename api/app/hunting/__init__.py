"""Hunting queries against the security platforms (docs/plans/assistant-authoring.md, increment 7).

Model-written query text that a person reviews and saves before anything runs it. This package checks and stores the
text; `saved.hunting_tool` is the only code that hands it to a platform client, and only the worker has one.
"""
