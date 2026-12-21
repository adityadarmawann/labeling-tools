"""
Simpanan baca() berkas tugas, dan satu-satunya cara ia boleh salah.

MASALAHNYA. `tolak_tulis()` membaca berkas tugas DAN berkas tag untuk setiap
gambar, dan ia dipanggil di dalam perulangan dari sepuluh tempat. Pada
darma/basket-object-detection, 39.828 gambar di satu berkas tag, itu berarti
puluhan json.loads penuh hanya untuk menggambar satu halaman kisi. Terukur
lewat py-spy di prod 18 Desember 2026: sembilan dari lima belas potret
tumpukan berada di frame yang sama persis selama satu permintaan 39,93 detik.

Terukur sesudah ditambal: 120 kartu, 4,25 detik jadi 0,05 detik.

YANG DIJAGA UJI INI bukan kecepatannya, melainkan satu-satunya cara simpanan
seperti ini merusak: menyajikan keadaan SEBELUM tulisan yang baru saja
terjadi. Tanda (mtime, ukuran) saja tidak cukup, sebab granularitas mtime
sistem berkas bisa lebih kasar daripada jarak dua penulisan, dan dua tulisan
berukuran sama akan bertanda identik. Di labeler, gagal seperti itu muncul
sebagai "gagal menyimpan" yang tak bisa dijelaskan.
"""
from __future__ import annotations

import os

from app.services import tugas


def _data(pemilik: str) -> dict:
    d = tugas.kosong(pemilik)
    d.pop("warisan", None)
    return d


def test_simpanan_menjawab_tanpa_membaca_ulang(tmp_path, monkeypatch):
    """Gunanya memang ini. Kalau hilang, kisi kembali 40 detik."""
    tugas._tulis(tmp_path, _data("a@x.id"))
    assert tugas.baca_cepat(tmp_path)["pemilik"] == "a@x.id"

    cacah = {"n": 0}
    asli = tugas.json.loads

    def hitung(*a, **k):
        cacah["n"] += 1
        return asli(*a, **k)

    monkeypatch.setattr(tugas.json, "loads", hitung)
    for _ in range(50):
        tugas.baca_cepat(tmp_path)
    assert cacah["n"] == 0, "simpanan dilewati, berkasnya dibaca ulang terus"


def test_tulis_membatalkan_walau_tanda_berkasnya_IDENTIK(tmp_path):
    """Inti ujinya.

    Dua penulisan dipaksa bertanda sama persis: ukurannya memang sama, dan
    mtime-nya dikembalikan dengan os.utime. Itulah yang terjadi sendiri saat
    sistem berkas bergranularitas kasar. Tanpa pembatalan eksplisit di
    _tulis, pembacaan di bawah ini akan mengembalikan pemilik yang LAMA.
    """
    p = tmp_path / tugas.BERKAS

    tugas._tulis(tmp_path, _data("aaa@x.id"))
    st = p.stat()
    assert tugas.baca_cepat(tmp_path)["pemilik"] == "aaa@x.id"

    # Panjangnya sengaja sama, jadi ukuran berkasnya pun sama.
    tugas._tulis(tmp_path, _data("bbb@x.id"))
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert p.stat().st_size == st.st_size, "uji ini butuh ukuran yang sama"
    assert p.stat().st_mtime_ns == st.st_mtime_ns

    assert tugas.baca_cepat(tmp_path)["pemilik"] == "bbb@x.id", \
        "simpanan menyajikan keadaan sebelum tulisan"


def test_pembatalan_mengenai_semua_pemilik(tmp_path):
    """Kuncinya memuat `pemilik`, sebab isi yang dikembalikan baca() ikut
    bergantung padanya saat berkasnya belum ada. Membuang satu kunci saja
    akan meninggalkan entri basi untuk pemanggil dengan pemilik lain."""
    tugas.baca_cepat(tmp_path, "p1@x.id")          # belum ada berkas: warisan
    tugas.baca_cepat(tmp_path, "p2@x.id")
    tugas._tulis(tmp_path, _data("nyata@x.id"))

    for pemilik in ("p1@x.id", "p2@x.id", ""):
        d = tugas.baca_cepat(tmp_path, pemilik)
        assert d["pemilik"] == "nyata@x.id", f"entri basi untuk {pemilik!r}"
        assert not d.get("warisan"), "masih dianggap belum pernah ada"


def test_perubahan_dari_luar_tetap_tertangkap(tmp_path):
    """Lapis pertama: suntingan dari luar aplikasi tidak lewat _tulis sama
    sekali, jadi hanya (mtime, ukuran) yang bisa menangkapnya."""
    tugas._tulis(tmp_path, _data("a@x.id"))
    assert tugas.baca_cepat(tmp_path)["pemilik"] == "a@x.id"

    p = tmp_path / tugas.BERKAS
    d = tugas.json.loads(p.read_text(encoding="utf-8"))
    d["pemilik"] = "disunting-dari-luar@x.id"
    p.write_text(tugas.json.dumps(d), encoding="utf-8")

    assert tugas.baca_cepat(tmp_path)["pemilik"] == "disunting-dari-luar@x.id"


def test_simpanan_tak_tumbuh_tanpa_batas(tmp_path):
    """866 MB per projek sudah cukup. Simpanan ini tak boleh menambahi."""
    for i in range(tugas.MAKS_CACHE_BACA * 3):
        d = tmp_path / f"p{i}"
        d.mkdir()
        tugas._tulis(d, _data(f"o{i}@x.id"))
        tugas.baca_cepat(d)
    assert len(tugas._cache_baca) <= tugas.MAKS_CACHE_BACA


def test_tolak_tulis_memakai_jalur_bersimpanan(tmp_path):
    """Kalau pemanggilan ini kembali ke baca() biasa, seluruh perbaikannya
    hilang tanpa satu pun uji lain yang gagal."""
    import inspect
    src = inspect.getsource(tugas.tolak_tulis)
    assert "baca_cepat(ds)" in src, "tolak_tulis tak lagi lewat simpanan"
    assert "_tag.baca_cepat(ds)" in src, "berkas tag masih dibaca penuh"
