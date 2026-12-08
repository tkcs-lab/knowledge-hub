"""kh-convert: the isolated document converter of the knowledge hub (plan 111, 3.8).

It is a separate top-level package with its own image and pinned requirements. It never imports
``knowledge_hub``, and Docling is imported only inside the functions that run in a conversion child.
"""

__version__ = "0.1.0"
