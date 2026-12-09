"""Outils de test : faux CLI portables (Linux/macOS/Windows) pour simuler claude/codex."""

import os
import stat
import sys
import textwrap


def make_fake_cli(directory: str, name: str, python_code: str) -> str:
    """Crée un faux exécutable `name` qui exécute `python_code` ; retourne son chemin."""
    script = os.path.join(directory, name + "_impl.py")
    with open(script, "w", encoding="utf-8") as f:
        f.write(textwrap.dedent(python_code))
    if os.name == "nt":
        path = os.path.join(directory, name + ".cmd")
        with open(path, "w", encoding="utf-8") as f:
            f.write(f'@echo off\r\n"{sys.executable}" "{script}" %*\r\n')
    else:
        path = os.path.join(directory, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path
