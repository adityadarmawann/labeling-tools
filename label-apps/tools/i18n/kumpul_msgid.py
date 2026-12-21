#!/usr/bin/env python3
"""Kumpulkan msgid dari templat yang sudah ditandai: _("...") dan _('...')."""
import re, sys, json
from pathlib import Path

POLA = re.compile(r'_\(\s*(?:"((?:[^"\\]|\\.)*)"|\'((?:[^\'\\]|\\.)*)\')\s*\)')
keluar = []
for nama in sys.argv[1:]:
    for m in POLA.finditer(Path(nama).read_text(encoding="utf-8")):
        teks = m.group(1) if m.group(1) is not None else m.group(2)
        teks = teks.replace('\\"', '"').replace("\\'", "'").replace("\\\\", "\\")
        if teks not in keluar:
            keluar.append(teks)
print(json.dumps(keluar, ensure_ascii=False, indent=1))
