import subprocess
import sys

import pytest

from knowledge_hub.catalog_view import build_labels

pytestmark = pytest.mark.unit


def test_build_labels_sorted_without_archived():
    labels = {"zeta": "Z", "alpha": "A", "old": "O"}
    assert build_labels(labels, frozenset({"old"})) == [
        {"name": "alpha", "description": "A"},
        {"name": "zeta", "description": "Z"},
    ]


def test_module_imports_no_mcp():
    code = (
        "import sys, knowledge_hub.catalog_view; "
        "sys.exit(1 if any(m == 'mcp' or m.startswith('mcp.') for m in sys.modules) else 0)"
    )
    assert subprocess.run([sys.executable, "-I", "-c", code]).returncode == 0
