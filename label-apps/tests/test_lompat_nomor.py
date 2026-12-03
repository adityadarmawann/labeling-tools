"""Nomor "gambar ke-N dari M" bisa diklik lalu diketik untuk melompat.

Diminta dari pemakaian 3 Desember 2026: pada job 690 gambar, berpindah dari
gambar ke-1 ke gambar ke-500 lewat panah berarti 499 kali tekan, dan di
halaman labeler tak ada jalan lain sama sekali.

Yang penting dijaga: urutan yang dipakai lompatan HARUS daftar yang sama
dengan yang dipakai panah kiri/kanan (D.berkas). Memakai urutan lain yang
kebetulan juga ada di halaman ini -- misalnya hasil saringan panel Berkas --
membuat "gambar ke-500" berarti dua hal berbeda di satu layar.
"""
from __future__ import annotations

import pathlib

AKAR = pathlib.Path(__file__).resolve().parents[1]
JS = (AKAR / "app" / "static" / "label.js").read_text()
CSS = (AKAR / "app" / "static" / "label.css").read_text()
HTML = (AKAR / "app" / "templates" / "label.html").read_text()


def test_nomornya_bisa_difokus_dan_diklik():
    i = HTML.index('id="lab-urut-n"')
    blok = HTML[max(0, i - 200):i + 300]
    assert 'role="button"' in blok
    assert 'tabindex="0"' in blok, "harus bisa dicapai tanpa tetikus"
    assert "title=" in blok, "harus menjelaskan dirinya saat disentuh kursor"


def test_kolom_isiannya_ada_dan_numerik():
    i = HTML.index('id="lab-urut-ke"')
    blok = HTML[i:i + 300]
    assert "hidden" in blok, "tersembunyi sampai diklik"
    assert 'inputmode="numeric"' in blok, "papan ketik ponsel langsung angka"
    assert "aria-label=" in blok


def test_urutannya_sama_dengan_panah():
    """Inti yang dijaga. D.berkas itu daftar yang dipakai panah kiri/kanan
    dan pra-ambil tetangga."""
    i = JS.index("function lompatKe(")
    blok = JS[i:i + 900]
    assert "D.berkas[v - 1]" in blok
    assert "D.berkas.length" in blok


def test_nomor_di_luar_jangkauan_ditolak():
    i = JS.index("function lompatKe(")
    blok = JS[i:i + 900]
    assert "v < 1 || v > total" in blok
    assert "toast(" in blok, "ditolak dengan suara, bukan diam"
    assert "return false" in blok


def test_hanya_angka_yang_dibaca():
    """Menempel nomor dari tempat lain sering membawa spasi, titik ribuan,
    atau "/ 690" sekalian."""
    i = JS.index("function lompatKe(")
    assert "replace(/[^0-9]/g, '')" in JS[i:i + 900]


def test_enter_melompat_escape_membatalkan():
    i = JS.index("k.addEventListener('keydown'")
    blok = JS[i:i + 600]
    assert "'Enter'" in blok and "lompatKe(k.value)" in blok
    assert "'Escape'" in blok and "lompatTutup()" in blok


def test_klik_ke_luar_membatalkan_bukan_melompat():
    """Nomor yang separuh diketik tidak pernah berarti "bawa saya ke sana"."""
    i = JS.index("k.addEventListener('blur'")
    assert "lompatTutup" in JS[i:i + 120]


def test_ditutup_saat_gambarnya_berganti():
    """Kalau dibiarkan terbuka, penunjuk posisinya tetap tersembunyi di
    belakangnya dan nomor barunya tak pernah terlihat."""
    i = JS.index("el('lab-urut-n').textContent")
    assert "lompatTutup();" in JS[i:i + 400]


def test_pintasan_papan_ketik_tak_menelan_ketikan():
    """A dan D itu pintasan panah. Tanpa penjaga ini, mengetik nomor yang
    memuat huruf apa pun justru memindahkan gambar."""
    assert "function sedangMengetik(t)" in JS
    assert "t.tagName === 'INPUT'" in JS
    # Pintasan panah ada di SALAH SATU dari beberapa pendengar keydown; yang
    # diuji pendengar yang memuatnya, dan bahwa penjaganya ada sebelum itu.
    i_d = JS.index("sk === 'd'")
    i_jaga = JS.rindex("if (sedangMengetik(ev.target)) return;", 0, i_d)
    i_dengar = JS.rindex("addEventListener('keydown'", 0, i_d)
    assert i_dengar < i_jaga < i_d, "penjaganya harus di awal pendengar itu"


def test_gayanya_ada_dan_lebarnya_tetap():
    """Bilah atasnya tidak boleh bergeser saat nomornya berganti rupa."""
    assert ".lab-urut-ke" in CSS
    i = CSS.index(".lab-urut-ke {")
    assert "width:" in CSS[i:i + 300]
    assert ".lab-urut-n:focus-visible" in CSS, "fokus papan ketik harus terlihat"


def test_templatnya_masih_sah():
    import jinja2
    jinja2.Environment(loader=jinja2.FileSystemLoader(
        str(AKAR / "app" / "templates"))).parse(HTML)
