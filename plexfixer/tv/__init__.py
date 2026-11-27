"""Plex Fixer for TV shows (python3 -B -m plexfixer.tv scan|apply|undo).

Modules: parse (episode/season/show names, pure), scan (read-only walk of a TV
folder), plan (duplicates, Plex layout, operations -> tv-plan.json), apply
(apply/undo with the holding folder and an undo list), cli (command line and
--json-progress events).
"""
