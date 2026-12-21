"""
Satu pintu untuk membaca setelan dari environment.

Namanya sekarang `ANNOTATE_*`. Sampai 21 Desember 2026 namanya `LABELAPP_*`,
dan nama lama itu MASIH DIBACA sebagai cadangan. Itu bukan setengah hati,
melainkan syarat supaya pergantian nama tidak memutus yang sedang berjalan:

  - `env/rahasia.env` (kredensial SMTP, kunci SSH remote, token Kaggle) TIDAK
    dilacak git. Berkas itu hidup di server dan tidak ikut berpindah saat
    deploy, jadi isinya masih bernama lama. Tanpa cadangan ini, undangan
    lewat surel berhenti terkirim pada deploy berikutnya, dan tak ada uji
    yang bisa menangkapnya sebab berkasnya memang tidak ada di repo.
  - Proses yang SEDANG hidup (training terlepas, kernel Kaggle, run di mesin
    remote) mewarisi environment dengan nama lama dari induk yang
    meluncurkannya.

Yang BARU selalu menang kalau keduanya ada, sehingga memasang nama baru di
server cukup untuk berpindah, tanpa perlu menghapus yang lama lebih dulu.

Cadangan ini boleh dicabut sesudah `rahasia.env` di server ditulis ulang
dengan `ANNOTATE_`. Yang menjaga pencabutannya aman adalah
tests/test_nama_env.py.
"""
from __future__ import annotations

import os

AWALAN = "ANNOTATE_"
AWALAN_LAMA = "LABELAPP_"


def env(nama: str, bawaan: str = "") -> str:
    """Nilai setelan `nama`, tanpa awalan. Kosong berarti tidak diset.

    Sengaja mengembalikan string kosong (bukan None) untuk yang tidak ada,
    sebab seluruh pemanggilnya memang memakai pola `env("X") or 15`, dan tak
    satu pun yang membedakan "tidak diset" dari "diset kosong".
    """
    v = os.environ.get(AWALAN + nama)
    if v is None:
        v = os.environ.get(AWALAN_LAMA + nama)
    return bawaan if v is None else v


def pasang(nama: str, nilai: str) -> None:
    """Pasang setelan dengan nama BARU saja.

    Yang lama sengaja tidak ikut dipasang: menulis dua nama sekaligus
    membuat sumber kebenarannya jadi dua, dan nanti tak ada yang berani
    mencabut yang mana.
    """
    os.environ[AWALAN + nama] = nilai


def nama_env(nama: str) -> str:
    """Nama lengkap variabel, untuk pesan galat dan dokumentasi."""
    return AWALAN + nama
