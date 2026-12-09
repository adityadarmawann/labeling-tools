"""Satu hasil pindai dipakai bersama semua sesi yang membuka projek yang sama.

Dilaporkan 9 Desember 2026: HIGOLAB sangat lambat berpindah tab, membuka
projek lain, dan membuka batch Anotasi, sementara RAM dan GPU masih longgar.

Yang terukur di prod saat itu:

    buka projek darma/coca-cola (29.907 gambar)   12,8 dtk
    satu salinan daftarnya di memori               866 MB
    proses prod sesudah lima hari                 10,6 GB, swap 2 GB habis
    akibatnya GET / dan GET /anotasi          47 sampai 73 dtk

Sebabnya daftar itu disimpan di Session, dan Session itu satu per login per
projek. Rumus memorinya jadi perkalian tiga faktor: jumlah akun kali projek
terbuka tiap akun kali ukuran projek. Tiga orang yang membuka projek yang
sama memindai 55 ribu berkas tiga kali lalu menyimpan tiga salinan identik.

Aman dibagikan karena daftar itu diturunkan dari DISK, dan disk sama untuk
semua orang. Malah ada bug yang hilang sendiri: dulu kalau satu orang
menandai gambar jadi latar, salinan sesi lain tetap basi.
"""
from __future__ import annotations

import time

import pytest

from app import session as sesi
from app.session import Session


@pytest.fixture
def settings(lingkungan):
    """Setelan yang seluruhnya menunjuk ke tmp_path, lewat fixture bersama."""
    from app.config import get_settings
    return get_settings()


def _projek(tmp_path, nama, n=3):
    """Projek berisi gambar SUNGGUHAN. Berkas .jpg berisi sampah dilewatkan
    pemindai, dan ujinya lalu lulus/gagal karena alasan yang salah."""
    from conftest import buat_dataset
    d = tmp_path / nama
    buat_dataset(d, n, max(0, n - 1))
    return d


def _tambah(d, nama):
    """Satu gambar baru di projek yang sudah ada."""
    import numpy as np, cv2
    cv2.imwrite(str(d / f"{nama}.jpg"),
                np.zeros((8, 8, 3), np.uint8))


def _bersih():
    with sesi._kunci_pindai:
        sesi._pindai.clear()


def test_dua_sesi_memakai_daftar_yang_sama(tmp_path, settings):
    _bersih()
    d = _projek(tmp_path, "p")
    a = Session("darma", settings)
    b = Session("auliafir", settings)
    a.load(d, True)
    b.load(d, True)
    assert a.items is b.items, "daftarnya harus objek yang SAMA, bukan salinan"
    assert a.names is b.names
    assert a.lock is b.lock, "kuncinya ikut dibagi supaya tulis/baca tak berselisih"


def test_sesi_kedua_tak_memindai_ulang(tmp_path, settings, monkeypatch):
    """Yang membuat buka projek jadi 0,02 dtk, bukan 12,8 dtk."""
    _bersih()
    d = _projek(tmp_path, "p")
    a = Session("darma", settings)
    a.load(d, True)

    from app.services import scanner
    n = []
    asli = scanner.scan
    monkeypatch.setattr(scanner, "scan", lambda *x, **k: n.append(1) or asli(*x, **k))

    b = Session("auliafir", settings)
    b.load(d, True)
    assert n == [], "sesi kedua tak boleh memindai apa pun"
    assert len(b.items) == 3


def test_projek_berbeda_tak_tercampur(tmp_path, settings):
    _bersih()
    d1 = _projek(tmp_path, "satu", 2)
    d2 = _projek(tmp_path, "dua", 5)
    a = Session("darma", settings)
    b = Session("auliafir", settings)
    a.load(d1, True)
    b.load(d2, True)
    assert a.items is not b.items
    assert len(a.items) == 2 and len(b.items) == 5


def test_pindai_ulang_tetap_melihat_berkas_baru(tmp_path, settings):
    """Penjaga regresi, dan ini SUDAH pernah rusak saat dikerjakan.

    load() bukan cuma "buka projek", ia juga "pindai ULANG": /rescan
    memanggilnya lewat reload(), dan segarkan()/periksa_disk() memanggilnya
    saat menyimpulkan daftar lama tak bisa diselamatkan. Memakai daftar yang
    sudah ada di jalur itu membuat /rescan berhenti melihat berkas baru.
    """
    _bersih()
    d = _projek(tmp_path, "p", 2)
    a = Session("darma", settings)
    assert len(a.load(d, True)) == 2
    _tambah(d, "baru")
    assert len(a.reload()) == 3, "reload() wajib memindai, bukan memakai yang ada"


def test_bawaan_load_memindai(tmp_path, settings):
    """pakai_yang_ada harus OPT-IN. Bawaan yang salah di sini merusak
    /rescan, segarkan, dan periksa_disk sekaligus."""
    _bersih()
    d = _projek(tmp_path, "p", 2)
    Session("darma", settings).load(d, True)
    _tambah(d, "baru")
    b = Session("auliafir", settings)
    assert len(b.load(d)) == 3, "tanpa argumen, load() wajib memindai"


# ------------------------------------------------- pembuangan yang menganggur

def test_pindai_menganggur_dibuang(tmp_path, settings):
    """Tanpa batas waktu, satu orang yang membuka projek lalu pergi menahan
    866 MB sampai server dimulai ulang. Di prod itu menumpuk jadi 10,6 GB
    dalam lima hari lalu menghabiskan swap."""
    _bersih()
    d = _projek(tmp_path, "p")
    Session("darma", settings).load(d, True)
    assert len(sesi._pindai) == 1
    assert sesi.buang_pindai_menganggur(umur=9999) == [], "yang baru jangan dibuang"
    time.sleep(0.02)
    assert len(sesi.buang_pindai_menganggur(umur=0.01)) == 1
    assert sesi._pindai == {}


def test_yang_masih_dipegang_tak_dibuang(tmp_path, settings):
    """Membuangnya berarti sesi yang masih memakainya memindai ulang 12 detik
    pada permintaan berikutnya."""
    _bersih()
    d = _projek(tmp_path, "p")
    s = Session("darma", settings)
    s.load(d, True)
    time.sleep(0.02)
    kunci = str(d.resolve())
    assert sesi.buang_pindai_menganggur(umur=0.01, dipakai={kunci}) == []
    assert len(sesi._pindai) == 1


# ------------------------------------------------- satu yang memindai saja

def test_buka_bersamaan_hanya_memindai_sekali(tmp_path, settings, monkeypatch):
    """Tiga orang membuka projek DINGIN yang sama pada saat yang sama.

    Tanpa ini ketiganya memindai sendiri-sendiri: tiga kali 13 detik untuk
    pekerjaan yang identik, dan ketiganya membebani disk bersamaan. Yang
    paling terasa justru saat banyak orang mulai bekerja berbarengan di pagi
    hari, yaitu keadaan yang paling tidak boleh lambat.
    """
    import threading
    _bersih()
    d = _projek(tmp_path, "p")

    from app.services import scanner
    n = []
    asli = scanner.scan
    mulai = threading.Barrier(3)

    def pelan(*a, **k):
        n.append(1)
        time.sleep(0.25)                 # pemindaian yang lama
        return asli(*a, **k)

    monkeypatch.setattr(scanner, "scan", pelan)

    hasil = []

    def buka(nama):
        mulai.wait()                     # ketiganya berangkat BERSAMAAN
        s = Session(nama, settings)
        hasil.append(len(s.load(d, True)))

    t = [threading.Thread(target=buka, args=(f"u{i}",)) for i in range(3)]
    for x in t:
        x.start()
    for x in t:
        x.join()

    assert hasil == [3, 3, 3], hasil
    assert len(n) == 1, f"dipindai {len(n)} kali, mestinya sekali"


def test_pindai_ulang_bersamaan_juga_sekali(tmp_path, settings, monkeypatch):
    """Berlaku juga untuk /rescan: yang menunggu di belakang rescan lain tak
    perlu menelusuri disk dua kali, sebab hasil yang baru selesai itu sama
    segarnya dengan hasil yang akan ia buat sendiri."""
    import threading
    _bersih()
    d = _projek(tmp_path, "p")
    s1, s2 = Session("a", settings), Session("b", settings)
    s1.load(d, True)
    s2.load(d, True)

    from app.services import scanner
    n = []
    asli = scanner.scan
    mulai = threading.Barrier(2)
    monkeypatch.setattr(scanner, "scan",
                        lambda *a, **k: (n.append(1), time.sleep(0.25),
                                         asli(*a, **k))[-1])

    def ulang(s):
        mulai.wait()
        s.reload()

    t = [threading.Thread(target=ulang, args=(x,)) for x in (s1, s2)]
    for x in t:
        x.start()
    for x in t:
        x.join()
    assert len(n) == 1, f"dipindai {len(n)} kali, mestinya sekali"


def test_kunci_muat_terpisah_dari_kunci_isi(tmp_path, settings):
    """segarkan() dan periksa_disk() memanggil load() SAMBIL memegang kunci
    isi. Kalau load() mengambil kunci yang sama, utasnya menggantung tanpa
    pesan apa pun, dan servernya diam di 0% CPU."""
    _bersih()
    d = _projek(tmp_path, "p")
    s = Session("darma", settings)
    s.load(d, True)
    assert s._p.kunci_muat is not s._p.lock
    # Dibuktikan, bukan cuma dibaca: memanggil load() sambil memegang kunci
    # isi harus selesai, bukan menggantung.
    with s.lock:
        assert len(s.load(d)) == 3


# ------------------------------------------------- peta kunci gambar

def test_peta_kunci_dihitung_sekali_dan_dipakai_ulang(tmp_path, settings):
    """Kunci gambar itu jalur relatif akar projek, dan untuk satu hasil
    pindai ia tidak pernah berubah. Dulu dihitung ulang atas SELURUH isi
    projek di tiap render halaman Anotasi: terukur pada coca-cola (29.907
    gambar) 501,9 ms dari 612,2 ms persiapan halaman itu, dibayar setiap
    orang setiap kali.
    """
    _bersih()
    d = _projek(tmp_path, "p")
    s = Session("darma", settings)
    s.load(d, True)
    a = s.kunci_peta()
    b = s.kunci_peta()
    assert a is b, "render kedua tak boleh membangunnya lagi"
    assert len(a) == len(s.items)


def test_peta_kunci_isinya_benar(tmp_path, settings):
    """Cepat tidak ada gunanya kalau kuncinya salah."""
    from app.services import tag as svc_tag
    _bersih()
    d = _projek(tmp_path, "p")
    s = Session("darma", settings)
    s.load(d, True)
    peta = s.kunci_peta()
    for it in s.items:
        assert peta[id(it)] == svc_tag.kunci_gambar(d, it["img"])


def test_peta_kunci_ikut_dipakai_sesi_lain(tmp_path, settings):
    _bersih()
    d = _projek(tmp_path, "p")
    a = Session("darma", settings)
    b = Session("auliafir", settings)
    a.load(d, True)
    a.kunci_peta()
    b.load(d, True)
    assert b.kunci_peta() is a.kunci_peta()


def test_peta_kunci_dibuang_saat_daftarnya_diganti(tmp_path, settings):
    """Bagian paling berbahaya, dan alasan pembatalannya tidak boleh
    bersandar pada jumlah item saja.

    Kuncinya id(item). Objek yang sudah dibuang melepaskan id-nya, dan id itu
    bisa dipakai ulang objek baru. Peta lama yang dibiarkan hidup lalu
    menjawab kunci gambar LAIN untuk gambar yang sekarang, dan tak satu pun
    halaman akan terlihat salah sampai seseorang menyadari labelnya tertukar.
    """
    _bersih()
    d = _projek(tmp_path, "p", 3)
    s = Session("darma", settings)
    s.load(d, True)
    s.kunci_peta()
    assert s._p.kunci

    s.items = []                       # jalur yang dipakai deps & routers/projek
    assert s._p.kunci == {}, "peta lama harus dibuang bersama daftarnya"

    # Dan sesudah dipindai ulang, isinya dibangun dari daftar yang BARU.
    _tambah(d, "baru")
    s.reload()
    peta = s.kunci_peta()
    assert len(peta) == len(s.items) == 4
    assert all(id(it) in peta for it in s.items)


# ------------------------------------------------- peta batch

def test_peta_batch_dipakai_ulang_sampai_tagnya_berubah(tmp_path, settings):
    """Peta {gambar: nama batch} diturunkan dari dua hal yang jarang berubah:
    daftar item dan berkas tag. Dulu disusun ulang atas seluruh projek di
    tiap render; terukur 29,9 ms pada coca-cola, dibayar setiap orang."""
    from app.services import tag as svc_tag
    _bersih()
    d = _projek(tmp_path, "p", 3)
    s = Session("darma", settings)
    s.load(d, True)
    nama = [it["img"].name for it in s.items]
    svc_tag.pasang(d, nama, batch="pagi")

    a = s.batch_peta()
    assert set(a.values()) == {"pagi"}
    assert s.batch_peta() is a, "render kedua tak boleh menyusunnya lagi"

    svc_tag.pasang(d, nama, batch="sore")
    b = s.batch_peta()
    assert b is not a, "berkas tag berubah -> wajib disusun ulang"
    assert set(b.values()) == {"sore"}


def test_peta_batch_ikut_berubah_saat_gambar_bertambah(tmp_path, settings):
    """Tandanya menyertakan jumlah item, bukan berkas tag saja: gambar baru
    yang masuk tanpa menyentuh tag tetap harus muncul."""
    from app.services import tag as svc_tag
    _bersih()
    d = _projek(tmp_path, "p", 2)
    s = Session("darma", settings)
    s.load(d, True)
    svc_tag.pasang(d, [it["img"].name for it in s.items], batch="pagi")
    n_awal = len(s.batch_peta())
    _tambah(d, "baru")
    s.reload()
    assert len(s.items) == n_awal + 1
    # Petanya disusun ulang; gambar baru belum punya batch, jadi tak masuk,
    # tetapi yang penting tandanya TIDAK menyatakan masih sepadan.
    assert s._p.batch_tanda is not None
    assert len(s.batch_peta()) == n_awal


def test_peta_batch_dipakai_bersama_sesi_lain(tmp_path, settings):
    from app.services import tag as svc_tag
    _bersih()
    d = _projek(tmp_path, "p")
    a = Session("darma", settings)
    a.load(d, True)
    svc_tag.pasang(d, [it["img"].name for it in a.items], batch="pagi")
    pa = a.batch_peta()
    b = Session("auliafir", settings)
    b.load(d, True)
    assert b.batch_peta() is pa
