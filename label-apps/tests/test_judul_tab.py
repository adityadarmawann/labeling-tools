"""Judul tab peramban menyebut projek yang sedang dibuka.

Satu akun membuka beberapa projek sekaligus, satu per tab. Selama judulnya
cuma "ANNOTATE", sederet tab terbaca sama persis dan satu-satunya cara
mengetahui isi masing-masing adalah mengkliknya satu per satu.
"""
import pathlib

from conftest import buat_dataset, masuk
from tests.test_data import PW_PAUL

AKAR = pathlib.Path(__file__).resolve().parents[1]
TEMPLAT = AKAR / "app" / "templates"


def _judul(html: str) -> str:
    return html.split("<title>")[1].split("</title>")[0].strip()


def _projek(klien, nama: str) -> pathlib.Path:
    masuk(klien, "paul", PW_PAUL)
    ruang = pathlib.Path(klien.get("/api/projek/daftar").json()["ruang"])
    return buat_dataset(ruang / nama, 2, 1)


def test_grid_anotasi_menyebut_projeknya(klien, lingkungan):
    _projek(klien, "coca-cola")
    judul = _judul(klien.get("/?ds=coca-cola").text)
    assert judul.endswith("- coca-cola"), judul


def test_nama_ditulis_apa_adanya(klien, lingkungan):
    """Sama persis dengan yang tertera di sidebar. Mempercantiknya berarti tab
    dan halaman menyebut projek yang sama dengan dua ejaan berbeda."""
    _projek(klien, "pet-v3")
    assert _judul(klien.get("/?ds=pet-v3").text).endswith("- pet-v3")


def test_halaman_tanpa_projek_tidak_berbuntut_kosong(klien, lingkungan):
    """Beranda akun, /akun, /admin: tak ada projek yang dibuka. Judul yang
    berakhir dengan "- " kosong lebih buruk daripada tidak ada tambahan."""
    masuk(klien, "paul", PW_PAUL)
    judul = _judul(klien.get("/").text)
    assert not judul.rstrip().endswith("-"), judul
    assert judul.replace("-DEV", "") == "ANNOTATE", judul


def test_awalan_pemilik_tidak_ikut_ke_tab(klien, lingkungan):
    """?ds=darma/coca-cola -> tab cukup "coca-cola". Lebar justru yang paling
    langka di sana, dan nama pemiliknya sudah ada di sidebar."""
    _projek(klien, "coca-cola")
    r = klien.get("/?ds=orang-lain/coca-cola")
    assert "/" not in _judul(r.text), _judul(r.text)


def test_kanvas_label_ikut_walau_routernya_tak_mengirim_pr():
    """label.html tidak pernah menerima `pr`; kalau judulnya mengandalkan itu
    saja, halaman tempat orang paling lama berada justru yang tak kebagian."""
    isi = (TEMPLAT / "label.html").read_text(encoding="utf-8")
    assert "_judul_tab.html" in isi


def test_rumusnya_di_templat_bukan_di_python():
    """Sengaja, dan bukan kerapian: templat dibaca ulang tiap permintaan, kode
    Python hanya sesudah prosesnya diganti. Sebagai fungsi Python, judul ini
    bahkan tak bisa naik ke prod dengan selamat tanpa restart -- templatnya
    naik lebih dulu, memanggil nama yang belum ada di proses lama, dan Jinja
    menjawabnya dengan 500 di SETIAP halaman.
    """
    py = (AKAR / "app" / "templating.py").read_text(encoding="utf-8")
    assert "nama_tab" not in py, "rumus judul tab balik jadi kode Python"


def test_satu_rumus_untuk_semua_halaman():
    """Halaman yang menulis <head>-nya sendiri gampang ketinggalan. Halaman
    PUBLIK dikecualikan dengan sengaja: nama projek adalah nama KLIEN, dan
    daftar klien bukan milik kami untuk dipajang di halaman publik.
    """
    publik = {"_publik.html", "unggah_hp.html"}
    salah = []
    for p in TEMPLAT.glob("*.html"):
        isi = p.read_text(encoding="utf-8")
        if "<title>" not in isi or p.name in publik:
            continue
        if "_judul_tab.html" not in _judul(isi):
            salah.append(p.name)
    assert not salah, f"judul tab dirakit sendiri: {salah}"


def test_halaman_publik_tidak_pernah_menyebut_projek():
    """Penjaga arah sebaliknya: beranda dan Fitur dibuka siapa saja."""
    isi = (TEMPLAT / "_publik.html").read_text(encoding="utf-8")
    assert "_judul_tab.html" not in isi
