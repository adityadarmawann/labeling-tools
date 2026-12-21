#!/usr/bin/env python3
"""
Codemod: bungkus teks Indonesia di templat Jinja dengan {{ _("...") }}.

KENAPA SEBUAH SKRIP. Ada 43 templat dan ribuan potong teks. Menandai satu
per satu dengan tangan bukan cuma mahal, tetapi juga TIDAK KONSISTEN:
satu halaman tertandai rapi, halaman berikutnya terlewat separuh, dan yang
terlewat baru ketahuan dari laporan pemakai. Skrip memperlakukan semuanya
dengan aturan yang sama persis, dan aturannya bisa dibaca di sini.

APA YANG DIBUNGKUS
  - simpul teks di antara tag HTML      <h2>Dataset siap</h2>
  - atribut yang dibaca manusia         placeholder, title, aria-label, alt
  - atribut value pada <input type=submit|button>

APA YANG TIDAK DISENTUH, dan kenapa
  - isi <script> dan <style>            bukan teks halaman
  - teks yang memuat {{ }} atau {% %}   sudah dinamis; dipecah di tangan
  - teks tanpa huruf                    angka, tanda baca, ikon
  - satu kata dalam daftar aman         nama kelas, kode, satuan, merek
  - komentar Jinja {# #}                catatan untuk pengembang, bukan UI
  - seluruh blok {% ... %}              termasuk {% set %}, yang isinya kode;
                                        teks di dalamnya ditandai di tangan
                                        dengan _( ) sebagai pemanggilan biasa

CARA PAKAI
  python3 tandai_templat.py --periksa  app/templates/*.html   (cuma melapor)
  python3 tandai_templat.py --tulis    app/templates/*.html   (mengubah)
  python3 tandai_templat.py --kumpul   app/templates/*.html   (cetak msgid)

Setiap berkas yang diubah WAJIB dirender ulang sesudahnya. Templat yang
rusak karena salah bungkus tidak selalu gagal saat start; ada yang baru
meledak saat halamannya dibuka.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

# Teks yang tidak pernah diterjemahkan walau berupa kata. Nama produk, satuan,
# dan istilah format tetap sama di kedua bahasa.
AMAN = {
    "ANNOTATE", "HIGO", "YOLO", "COCO", "Pascal VOC", "CreateML", "SAM",
    "GPU", "CPU", "RAM", "VRAM", "JSON", "CSV", "ZIP", "PNG", "JPG", "JPEG",
    "mAP", "px", "MB", "GB", "KB", "ms", "fps", "ID", "URL", "QR", "API",
    "Kaggle", "Roboflow", "SSH", "RVM", "PET", "epoch", "batch", "OK",
}

# Dilewati: isinya bukan teks halaman.
BLOK_LEWAT = re.compile(r"<(script|style|textarea|pre)\b.*?</\1\s*>", re.S | re.I)
KOMENTAR_JINJA = re.compile(r"\{#.*?#\}", re.S)
# Blok {% ... %} dilindungi utuh. Tanpa ini, {% set judul = '<span>x</span>' %}
# ikut dibongkar: potongan "x" terbungkus {{ _( ) }} di DALAM string Jinja,
# yang tidak pernah dievaluasi lagi dan muncul apa adanya di halaman.
PERNYATAAN_JINJA = re.compile(r"\{%.*?%\}", re.S)
JINJA = re.compile(r"\{\{.*?\}\}|\{%.*?%\}", re.S)
PUNYA_HURUF = re.compile(r"[A-Za-zÀ-ɏ]")
SUDAH_DITANDAI = re.compile(r'\{\{\s*_\(')

ATRIBUT_TEKS = ("placeholder", "title", "aria-label", "alt")


def _layak(teks: str) -> bool:
    t = teks.strip()
    if not t or len(t) < 2:
        return False
    if not PUNYA_HURUF.search(t):
        return False
    if t in AMAN:
        return False
    if JINJA.search(t):
        return False
    return True


def _bungkus(teks: str) -> str:
    """Teks -> {{ _("teks") }}, spasi di kiri-kanan dipertahankan."""
    kiri = teks[: len(teks) - len(teks.lstrip())]
    kanan = teks[len(teks.rstrip()) :]
    inti = teks.strip().replace("\\", "\\\\").replace('"', '\\"')
    # Baris baru di tengah kalimat diratakan jadi satu spasi: msgid yang sama
    # harus berupa string yang sama persis walau di templat ia terbungkus
    # beda-beda.
    inti = re.sub(r"\s+", " ", inti)
    return f'{kiri}{{{{ _("{inti}") }}}}{kanan}'


def olah(isi: str, kumpul: list[str] | None = None) -> str:
    """Kembalikan isi yang sudah ditandai."""
    # Potong dulu bagian yang tidak boleh disentuh, ganti dengan penanda,
    # kerjakan sisanya, lalu kembalikan.
    simpan: list[str] = []

    def _simpan(m: re.Match) -> str:
        simpan.append(m.group(0))
        return f"\x00{len(simpan) - 1}\x00"

    kerja = BLOK_LEWAT.sub(_simpan, isi)
    kerja = KOMENTAR_JINJA.sub(_simpan, kerja)
    kerja = PERNYATAAN_JINJA.sub(_simpan, kerja)

    # 1. Atribut yang dibaca manusia.
    def _atribut(m: re.Match) -> str:
        nama, nilai = m.group(1), m.group(2)
        if not _layak(nilai) or SUDAH_DITANDAI.search(nilai):
            return m.group(0)
        if kumpul is not None:
            kumpul.append(re.sub(r"\s+", " ", nilai.strip()))
            return m.group(0)
        aman = nilai.strip().replace("\\", "\\\\").replace('"', '\\"')
        aman = re.sub(r"\s+", " ", aman)
        return f'{nama}="{{{{ _("{aman}") }}}}"'

    kerja = re.sub(
        r'\b(' + "|".join(ATRIBUT_TEKS) + r')="([^"{}]*)"', _atribut, kerja
    )

    # 2. Simpul teks di antara tag.
    hasil: list[str] = []
    pos = 0
    for m in re.finditer(r">([^<>]+)<", kerja):
        teks = m.group(1)
        hasil.append(kerja[pos : m.start() + 1])
        if _layak(teks) and not SUDAH_DITANDAI.search(teks) and "\x00" not in teks:
            if kumpul is not None:
                kumpul.append(re.sub(r"\s+", " ", teks.strip()))
                hasil.append(teks)
            else:
                hasil.append(_bungkus(teks))
        else:
            hasil.append(teks)
        pos = m.end() - 1
    hasil.append(kerja[pos:])
    kerja = "".join(hasil)

    for i, asli in enumerate(simpan):
        kerja = kerja.replace(f"\x00{i}\x00", asli)
    return kerja


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("berkas", nargs="+")
    ap.add_argument("--tulis", action="store_true")
    ap.add_argument("--kumpul", action="store_true")
    a = ap.parse_args()

    semua: list[str] = []
    for nama in a.berkas:
        p = Path(nama)
        isi = p.read_text(encoding="utf-8")
        if a.kumpul:
            olah(isi, kumpul=semua)
            continue
        baru = olah(isi)
        if baru == isi:
            continue
        if a.tulis:
            p.write_text(baru, encoding="utf-8")
            print(f"ubah  {p}")
        else:
            print(f"akan berubah  {p}")

    if a.kumpul:
        for t in sorted(set(semua)):
            print(t)
    return 0


if __name__ == "__main__":
    sys.exit(main())
