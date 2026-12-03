"""
Regresi navigasi kanvas (annotate._nav).

Dulu `_nav` memanggil `items.index(it)` untuk mencari posisi gambar yang sedang
dibuka. Tiap item memuat bentuk ber-`pts` ARRAY NUMPY, dan list.index memakai
`==` yang pada array numpy melempar
"ValueError: The truth value of an array with more than one element is
ambiguous" — jadi halaman Anotasi 500 untuk projek yang bentuknya tersimpan
sebagai array (terlihat sungguhan di log prod: darma/action-basket). `it` selalu
objek yang SAMA dari sess.items, maka pencarian identitas (`is`) benar + cepat +
tak pernah menyentuh perbandingan array.
"""
from __future__ import annotations

import threading
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from app.routers import annotate


def _sess(items):
    # _nav (cabang daftar penuh) hanya butuh .lock + .items; src=None supaya
    # job diabaikan dan jalur items.index lama yang dipakai.
    return SimpleNamespace(lock=threading.Lock(), items=items, src=None)


def _sess_job(items, byp, find=None):
    """Sesi tiruan untuk cabang job: menyimpan BEBERAPA snapshot, berkunci.

    Memakai pengakses yang sama dengan Session sungguhan (nav_ambil /
    nav_simpan), sebab yang diuji di sini justru bahwa dua konteks berbeda
    tidak lagi saling membuang.
    """
    simpanan: dict[str, dict] = {}
    s = SimpleNamespace(
        lock=threading.Lock(), items=items, src=Path("/proj"),
        find=find or (lambda p: byp.get(p)),
        nav_ambil=lambda k: simpanan.get(k),
        nav_simpan=lambda k, b: (simpanan.pop(k, None) if b is None
                                 else simpanan.__setitem__(k, b)))
    s.simpanan = simpanan
    return s


def test_nav_item_ber_array_numpy_tak_crash():
    a = {"img": "a.jpg", "shapes": [{"pts": np.array([[1., 2.], [3., 4.]])}]}
    b = {"img": "b.jpg", "shapes": [{"pts": np.array([[5., 6.]])}]}
    c = {"img": "c.jpg", "shapes": []}
    sess = _sess([a, b, c])
    prev, nxt, pos, daftar = annotate._nav(sess, b, job="")
    assert prev is a and nxt is c
    assert pos == (2, 3)
    assert daftar == [a, b, c]


def test_nav_ujung_dan_tunggal():
    a = {"img": "a.jpg", "shapes": [{"pts": np.array([[1., 2.]])}]}
    b = {"img": "b.jpg", "shapes": []}
    sess = _sess([a, b])
    prev, nxt, pos, _ = annotate._nav(sess, a, job="")      # pertama: tak ada prev
    assert prev is None and nxt is b and pos == (1, 2)
    prev, nxt, pos, _ = annotate._nav(sess, b, job="")      # terakhir: tak ada next
    assert prev is a and nxt is None and pos == (2, 2)
    prev, nxt, pos, _ = annotate._nav(_sess([a]), a, job="")  # satu item
    assert prev is None and nxt is None and pos == (1, 1)


def test_nav_it_tak_ada_tak_crash():
    a = {"img": "a.jpg", "shapes": [{"pts": np.array([[1., 2.]])}]}
    lain = {"img": "x.jpg", "shapes": [{"pts": np.array([[9., 9.]])}]}
    prev, nxt, pos, daftar = annotate._nav(_sess([a]), lain, job="")
    assert prev is None and nxt is None and pos == (0, 1) and daftar == [a]


def test_nav_beku_jumlah_tetap_saat_item_dilabeli(monkeypatch):
    """Masuk dari "belum dianotasi" (mis. 600) -> panah tetap menyusuri 600 walau
    gambar dilabeli dan keluar dari filter live. Jumlah TAK menyusut & posisi tak
    hilang sampai keluar ke papan lalu buka lagi (bekukan ulang)."""
    from pathlib import Path
    from app.services import tugas

    mk = lambda n: {"img": Path(n), "shapes": []}
    a, b, cc = mk("a.jpg"), mk("b.jpg"), mk("c.jpg")
    semua = [a, b, cc]
    byp = {str(x["img"].resolve()): x for x in semua}
    sess = _sess_job(semua, byp)
    monkeypatch.setattr(tugas, "baca_projek", lambda *a, **k: {})
    subset = [a, b, cc]                                   # "belum" awal = 3
    monkeypatch.setattr(tugas, "gambar_konteks_job", lambda *a, **k: list(subset))

    # masuk labeler di b -> BEKUKAN snapshot (3)
    prev, nxt, pos, daftar = annotate._nav(
        sess, b, job="J", saring="belum", uploads_root=None, bekukan=True)
    assert pos == (2, 3) and prev is a and nxt is cc
    assert len(next(iter(sess.simpanan.values()))["nama"]) == 3

    # b DILABELI -> subset live menyusut jadi [a, cc]; snapshot TETAP 3
    subset[:] = [a, cc]
    prev, nxt, pos, daftar = annotate._nav(
        sess, b, job="J", saring="belum", uploads_root=None)   # bekukan=False
    assert pos == (2, 3), f"jumlah menyusut, mestinya tetap 3: {pos}"
    assert prev is a and nxt is cc and len(daftar) == 3

    # maju ke cc -> masih dalam snapshot 3
    prev, nxt, pos, _ = annotate._nav(
        sess, cc, job="J", saring="belum", uploads_root=None)
    assert pos == (3, 3) and prev is b and nxt is None

    # ganti konteks (saring beda) -> snapshot disegarkan ke subset live sekarang
    prev, nxt, pos, _ = annotate._nav(
        sess, a, job="J", saring="sudah", uploads_root=None)
    assert pos[1] == 2                                   # subset live kini [a, cc]


def test_gambar_404_kalau_berkas_hilang_di_tengah_jalan(klien, lingkungan):
    """Frame ADA saat sesi memindai, lalu terhapus/terpindah (dibuang ke sampah,
    re-ekstraksi) SEBELUM /gambar membacanya. Dulu read_bytes melempar
    FileNotFoundError -> 500 'server error' tiap pindah ke gambar berikutnya
    (terlihat di log prod court-badminton saat churn ekstraksi). Harus 404
    bersih; navigasi lain tetap jalan."""
    import pathlib

    from tests.test_data import masuk, PW_PAUL
    from tests.test_projek import _projek

    masuk(klien, "paul", PW_PAUL)
    ruang = pathlib.Path(klien.get("/api/projek/daftar").json()["ruang"])
    d = _projek(ruang, "hilang-ditengah", n=2, label=False)
    klien.post(f"/setsrc?path={d}")
    g = sorted(d.glob("*.jpg"))
    path = str(g[0])
    assert klien.get("/gambar", params={"path": path}).status_code == 200
    g[0].unlink()                              # terhapus di tengah labeling
    r = klien.get("/gambar", params={"path": path})
    assert r.status_code == 404, f"harus 404 bersih, bukan {r.status_code}"
    # Frame KEDUA yang masih ada tetap terlayani -> satu frame hilang tak
    # mematikan navigasi.
    assert klien.get("/gambar", params={"path": str(g[1])}).status_code == 200


def test_daftar_tak_dibangun_kalau_tak_dipakai(monkeypatch):
    """Panel Files dikirim SEKALI oleh /label; /api/label-data membuangnya.

    Membangunnya tetap mahal: tiap path di snapshot diselesaikan lewat
    sess.find, dan find memanggil Path.resolve yang satu syscall. Diukur pada
    projek prod darma/coca-cola (24.827 gambar): 23 mikrodetik per berkas,
    572 ms hanya untuk resolve, 1.166 ms untuk seluruh pembangunan daftarnya.
    Median /api/label-data yang tercatat lambat 1 Desember 2026 adalah 1,93
    detik, dan sebagian besar isinya pekerjaan ini -- yang hasilnya dibuang
    di baris pemanggilnya juga.

    Yang wajib TIDAK berubah: prev, next, dan posisi.
    """
    from pathlib import Path
    from app.services import tugas

    mk = lambda n: {"img": Path(n), "shapes": []}
    a, b, cc = mk("a.jpg"), mk("b.jpg"), mk("c.jpg")
    semua = [a, b, cc]
    byp = {str(x["img"].resolve()): x for x in semua}
    dicari: list[str] = []

    def _find(p):
        dicari.append(p)
        return byp.get(p)

    sess = _sess_job(semua, byp, find=_find)
    monkeypatch.setattr(tugas, "baca_projek", lambda *a, **k: {})
    monkeypatch.setattr(tugas, "gambar_konteks_job", lambda *a, **k: list(semua))

    prev, nxt, pos, daftar = annotate._nav(
        sess, b, job="J", saring="belum", uploads_root=None, bekukan=True,
        perlu_daftar=False)

    assert pos == (2, 3)
    assert prev is a and nxt is cc, "tetangga wajib tetap benar"
    assert daftar == []
    # find masih dipakai untuk prev/next saja, bukan untuk SELURUH snapshot.
    assert len(dicari) <= 2, f"masih menyapu seluruh snapshot: {len(dicari)}"


def test_label_data_tak_meminta_daftar():
    """Penjaga regresi: satu `perlu_daftar` yang hilang mengembalikan 1,2 detik
    per perpindahan gambar, dan tak ada yang akan melihatnya di layar."""
    import inspect
    src = inspect.getsource(annotate.label_data)
    assert "perlu_daftar=False" in src


def test_halaman_label_tetap_meminta_daftar():
    """/label mengisi panel Files, jadi di sana daftarnya memang dipakai."""
    import inspect
    src = inspect.getsource(annotate.halaman)
    assert "perlu_daftar" not in src        # memakai bawaan True
    assert "posisi, daftar = _nav(" in src


def test_dua_job_bergantian_tak_saling_membuang(monkeypatch):
    """Satu slot snapshot membuat dua job yang dikerjakan bergantian saling
    membuang, dan tiap pergantian membangun ulang atas SELURUH projek.

    Terukur di prod 2 Desember 2026: extension auto-label memegang dua job
    sekaligus, dan 346 dari 500 permintaan /api/label-data (69%) berganti job
    dari permintaan sebelumnya. Pada projek 24.827 gambar itu terbaca sebagai
    /api/label-data yang 2,2 detik, tercatat lambat 4.072 kali.
    """
    from app.services import tugas

    mk = lambda n: {"img": Path(n), "shapes": []}
    a, b, cc = mk("a.jpg"), mk("b.jpg"), mk("c.jpg")
    semua = [a, b, cc]
    byp = {str(x["img"].resolve()): x for x in semua}
    sess = _sess_job(semua, byp)
    monkeypatch.setattr(tugas, "baca_projek", lambda *a, **k: {})
    bangun: list[str] = []

    def _konteks(items, data, src, job, **k):
        bangun.append(job)
        return list(semua)

    monkeypatch.setattr(tugas, "gambar_konteks_job", _konteks)

    for i in range(10):                       # J1, J2, J1, J2, ...
        job = "J1" if i % 2 == 0 else "J2"
        prev, nxt, pos, _ = annotate._nav(
            sess, b, job=job, uploads_root=None, perlu_daftar=False)
        assert pos == (2, 3), f"posisi salah di putaran {i}"

    assert sorted(bangun) == ["J1", "J2"], (
        f"snapshot dibangun {len(bangun)} kali untuk 2 job: {bangun}")


def test_snapshot_lama_dibuang_kalau_terlalu_banyak():
    """Ingatannya dibatasi: tiap entri memegang dua daftar string sepanjang
    isi projek, jadi ia tak boleh tumbuh tanpa batas."""
    from app.session import Session, MAKS_NAV_BEKU

    s = Session.__new__(Session)
    s._nav_beku = __import__("collections").OrderedDict()
    for i in range(MAKS_NAV_BEKU + 3):
        s.nav_simpan(f"k{i}", {"kunci": f"k{i}", "nama": [], "paths": []})
    assert len(s._nav_beku) == MAKS_NAV_BEKU
    assert s.nav_ambil("k0") is None, "yang terlama harus terbuang"
    assert s.nav_ambil(f"k{MAKS_NAV_BEKU + 2}") is not None


def test_yang_baru_dipakai_bertahan():
    """Urutan buangnya pakai-terakhir, bukan masuk-pertama: dua job yang
    dipakai bergantian harus sama-sama bertahan."""
    from app.session import Session, MAKS_NAV_BEKU

    s = Session.__new__(Session)
    s._nav_beku = __import__("collections").OrderedDict()
    for i in range(MAKS_NAV_BEKU):
        s.nav_simpan(f"k{i}", {"kunci": f"k{i}"})
    s.nav_ambil("k0")                               # k0 dipakai lagi
    s.nav_simpan("baru", {"kunci": "baru"})         # mendorong satu keluar
    assert s.nav_ambil("k0") is not None, "yang baru dipakai jangan dibuang"
    assert s.nav_ambil("k1") is None
