#!/usr/bin/env python3
"""Reconstruye el índice tema→lección de Jenny desde sus subtítulos .vtt."""
from jenny_index import build

if __name__ == "__main__":
    print(build())
