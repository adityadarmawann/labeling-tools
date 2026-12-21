"""
Pembatas tebak-sandi tidak boleh bisa dilewati dengan memalsukan header.

MASALAHNYA. ANNOTATE kini terbuka di internet lewat annotate.higo.id, dan
halaman masuknya ikut terbuka. Yang menahan tebak-beruntun adalah pembatas
per-IP di routers/auth.py: sepuluh kegagalan dalam lima menit lalu alamat itu
ditahan lima menit.

Pembatas itu dulu menentukan "alamat" dari entri PERTAMA X-Forwarded-For.
Padahal nginx memasang header itu dengan `$proxy_add_x_forwarded_for`, yang
MENAMBAHKAN alamat asli di BELAKANG apa pun yang dikirim klien. Jadi
permintaan dengan `X-Forwarded-For: 1.2.3.4` tiba sebagai
"1.2.3.4, <alamat asli>", dan entri pertamanya sepenuhnya milik penyerang.
Dengan mengganti header itu tiap permintaan, ia mendapat jatah baru terus
dan pembatasnya tidak pernah menggigit.

Uji ini meniru persis yang dipasang nginx di produksi.
"""
from __future__ import annotations

import pytest

from app.routers import auth


# Alamat asli penyerang. Inilah yang nginx tambahkan sendiri, dan satu-satunya
# yang tidak bisa disetir dari luar.
ASLI = "203.0.113.9"


@pytest.fixture(autouse=True)
def _bersihkan_catatan():
    """Pembatasnya menyimpan catatan di memori proses, dan uji lain ikut
    memakai proses yang sama. Dibersihkan supaya hitungannya mulai dari nol."""
    auth._gagal_login.clear()
    yield
    auth._gagal_login.clear()


def _seperti_nginx(palsu: str | None = None) -> dict[str, str]:
    """Header persis seperti yang dipasang nginx annotate.higo.id.

    X-Forwarded-For memakai $proxy_add_x_forwarded_for, jadi isi kiriman
    klien dipertahankan dan alamat asli ditambahkan di belakangnya.
    X-Real-IP memakai $remote_addr, jadi selalu ditimpa.
    """
    xff = f"{palsu}, {ASLI}" if palsu else ASLI
    return {"X-Forwarded-For": xff, "X-Real-IP": ASLI,
            "X-Forwarded-Proto": "https"}


def test_alamat_diambil_dari_yang_tak_bisa_dipalsukan():
    """Entri pertama X-Forwarded-For milik penyerang; jangan dipakai."""
    # Headers milik Starlette TIDAK peka huruf besar-kecil, sedangkan dict
    # biasa peka. Memakai yang asli supaya ujinya menguji keadaan sebenarnya,
    # bukan tiruan yang lebih ketat daripada kenyataan.
    from starlette.datastructures import Headers

    class Req:
        def __init__(self, h):
            self.headers = Headers(h)
            self.client = None

    assert auth._klien_ip(Req(_seperti_nginx("1.2.3.4"))) == ASLI
    assert auth._klien_ip(Req(_seperti_nginx())) == ASLI
    # Tanpa X-Real-IP pun, entri TERAKHIR yang dipakai, bukan yang pertama.
    assert auth._klien_ip(
        Req({"X-Forwarded-For": f"1.2.3.4, 9.9.9.9, {ASLI}"})) == ASLI


def test_header_palsu_berganti_ganti_tetap_kena_batas(klien):
    """Inti ujinya: penyerang mengganti X-Forwarded-For tiap permintaan.

    Kalau pembatasnya memakai entri pertama, tiap permintaan terlihat datang
    dari alamat baru dan ia tidak pernah tertahan. Yang benar: semuanya
    dihitung sebagai SATU alamat, lalu ditahan.
    """
    tertahan = False
    for i in range(auth._RL_MAKS + 3):
        r = klien.post("/login",
                       data={"user": "anggi", "pw": "sandi-salah"},
                       headers=_seperti_nginx(f"10.0.0.{i}"),
                       follow_redirects=False)
        if r.headers.get("Retry-After"):
            tertahan = True
            break
    assert tertahan, (
        "Pembatas tidak pernah menggigit walau sudah lebih dari "
        f"{auth._RL_MAKS} kegagalan: header palsu masih bisa dipakai "
        "mendapat jatah baru.")


def test_alamat_berbeda_sungguhan_tidak_saling_menghukum(klien):
    """Jangan sampai perbaikannya berlebihan: satu alamat yang kena blokir
    tidak boleh ikut memblokir orang lain yang memang beda alamat."""
    for i in range(auth._RL_MAKS + 2):
        klien.post("/login", data={"user": "anggi", "pw": "sandi-salah"},
                   headers=_seperti_nginx(f"10.0.0.{i}"),
                   follow_redirects=False)
    # Alamat asli yang berbeda: masih boleh mencoba.
    lain = {"X-Forwarded-For": "198.51.100.7", "X-Real-IP": "198.51.100.7",
            "X-Forwarded-Proto": "https"}
    r = klien.post("/login", data={"user": "anggi", "pw": "sandi-salah"},
                   headers=lain, follow_redirects=False)
    assert not r.headers.get("Retry-After"), \
        "Alamat lain ikut terblokir, padahal bukan dia yang menebak."
