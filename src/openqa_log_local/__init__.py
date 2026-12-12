"""openqa_log_local.

A library and CLI for locally caching and inspecting openQA job logs.

.. include:: ../../README.md

.. include:: ../../docs/architecture.md

# Glossary

.. include:: ../../docs/GLOSSARY.md
   :start-line: 4
"""

from .cli import cli
from .main import openQA_log_local

__all__ = ["openQA_log_local", "cli"]
