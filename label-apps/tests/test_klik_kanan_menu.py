"""Menu bawaan peramban tidak boleh menutupi menu klik kanan kanvas.

Dilaporkan 2 Desember 2026 dari prod: klik kanan untuk "Ubah kelas" selalu
memunculkan menu Edge (Back, Refresh, Save as, ...) alih-alih menu kanvas.

Sebabnya urutan peristiwa yang berbeda antar sistem. Di Linux, Chrome
memunculkan contextmenu saat tombol DITEKAN; di Windows ia menyusul sesudah
DILEPAS. Pada urutan Windows:

    mousedown(kanan) -> mouseup -> contextmenu

mouseup lebih dulu memanggil klikKanan() yang membuka #ctx TEPAT DI BAWAH
KURSOR, sehingga ketika contextmenu menyusul, elemen di bawah kursor sudah
#ctx. #ctx berada di LUAR pembungkus kanvas (label.html, sebelah akhir
berkas), jadi penahan yang hanya menempel di elemen <canvas> tak pernah
terpanggil dan menu peramban terbuka di atas menu aplikasi.

Komentar di kode hanya memikirkan urutan Linux, dan di sanalah ia lolos.
"""
from __future__ import annotations

import pathlib
import re

AKAR = pathlib.Path(__file__).resolve().parents[1]
JS = (AKAR / "app" / "static" / "label.js").read_text()
HTML = (AKAR / "app" / "templates" / "label.html").read_text()


def test_ctx_memang_di_luar_pembungkus_kanvas():
    """Dasar bugnya. Kalau suatu saat #ctx dipindah KE DALAM #wrap, penahan
    di kanvas sudah cukup dan uji ini yang harus ditinjau ulang."""
    i_wrap = HTML.index('id="wrap"')
    i_ctx = HTML.index('id="ctx"')
    assert i_ctx > i_wrap
    # Pembungkusnya ditutup sebelum #ctx muncul.
    assert "</div>" in HTML[i_wrap:i_ctx]


def test_penahan_di_tingkat_dokumen():
    assert "document.addEventListener('contextmenu'" in JS


def test_penahan_tak_lagi_hanya_di_kanvas():
    """Penahan yang hanya di kanvas itulah bugnya; ia tak boleh jadi
    satu-satunya lagi."""
    assert "c.addEventListener('contextmenu'" not in JS


def test_kolom_isian_dikecualikan():
    """Di kolom isian menu bawaan memang berguna (salin, tempel, ejaan), dan
    tak ada gerakan kanvas yang dimulai dari sana."""
    i = JS.index("document.addEventListener('contextmenu'")
    blok = JS[i:i + 400]
    assert "input" in blok and "textarea" in blok
    assert "return" in blok, "pengecualiannya harus keluar lebih dulu"
    assert "preventDefault()" in blok


def test_ubah_kelas_memang_ada_di_menu_kanvas():
    """Yang dicari orangnya saat klik kanan. Kalau butirnya hilang, menu yang
    benar pun tak menolong."""
    i = JS.index("function bukaMenu(")
    blok = JS[i:i + 1200]
    assert "'Ubah kelas'" in blok
    assert re.search(r"ubahKelasTerpilih", blok)
