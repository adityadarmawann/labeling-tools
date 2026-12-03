"""Mengeluarkan dari dataset tidak boleh ikut membubarkan penugasannya.

Dilaporkan dari prod 3 Desember 2026, akun darma, projek coca-cola. Satu job
berisi 260 gambar yang semuanya sudah "Di dataset" dan ditugaskan ke auliafir.
Beberapa dipilih lalu ditekan "Keluarkan dari dataset", dengan maksud
memeriksanya lagi. Yang terjadi: gambarnya KELUAR dari kartu batch induknya
dan jatuh ke "Belum ditugaskan", seolah tak pernah ada yang mengerjakannya.

Sebabnya satu fungsi mengerjakan DUA keputusan yang berbeda sekaligus:
kurasi isi dataset, dan penugasan. Itu benar untuk grid Dataset, yang
tombolnya memang berbunyi "Kembalikan ke Anotasi" dan konfirmasinya menyebut
"kembali ke kolom Belum ditugaskan". Itu salah untuk halaman job, tempat
orang menarik gambar keluar supaya diperiksa lagi oleh pelabel yang SAMA.

Yang benar di halaman job: gambarnya tinggal di batch itu dan kembali
terhitung "siap ke dataset".
"""
from __future__ import annotations

import pathlib

from app.services import tugas

AKAR = pathlib.Path(__file__).resolve().parents[1]
JOBJS = (AKAR / "app" / "static" / "job.js").read_text()
APPJS = (AKAR / "app" / "static" / "app.js").read_text()
JOBHTML = (AKAR / "app" / "templates" / "job.html").read_text()


def _ds(tmp_path):
    d = tmp_path / "p"
    d.mkdir()
    for n in ("a.jpg", "b.jpg", "c.jpg"):
        (d / n).write_bytes(b"x")
    return d


def _job_punya(d, berkas):
    data = tugas.baca(d, "darma")
    return any(berkas in (t.get("gambar") or []) for t in data["tugas"].values())


def test_tanpa_lepas_tugas_gambar_tinggal_di_jobnya(tmp_path):
    """Inti perbaikannya."""
    d = _ds(tmp_path)
    tugas.tugaskan(d, "darma", "auliafir", ["a.jpg", "b.jpg"])
    tugas.masukkan(d, ["a.jpg", "b.jpg"], "darma")

    r = tugas.keluarkan(d, ["a.jpg"], "darma", lepas_tugas=False)

    assert r["dikeluarkan"] == 1
    assert r["diunassign"] == 0, "penugasannya tak boleh ikut lepas"
    data = tugas.baca(d, "darma")
    assert not tugas.di_dataset(data, "a.jpg"), "harus keluar dari dataset"
    assert _job_punya(d, "a.jpg"), "harus TETAP di job-nya"
    # Yang lain tak tersentuh.
    assert tugas.di_dataset(data, "b.jpg")
    assert _job_punya(d, "b.jpg")


def test_bawaannya_tetap_melepas_penugasan(tmp_path):
    """Grid Dataset bergantung pada perilaku ini, dan konfirmasinya
    menyebutkannya. Pemanggil lama tak boleh berubah diam-diam."""
    d = _ds(tmp_path)
    tugas.tugaskan(d, "darma", "auliafir", ["a.jpg"])
    tugas.masukkan(d, ["a.jpg"], "darma")

    r = tugas.keluarkan(d, ["a.jpg"], "darma")       # tanpa argumen

    assert r["dikeluarkan"] == 1 and r["diunassign"] == 1
    assert not _job_punya(d, "a.jpg")


def test_rute_meneruskan_pilihan(klien, lingkungan):
    """Diuji lewat HTTP, bukan hanya lewat fungsinya."""
    from conftest import buat_dataset, masuk
    from tests.test_data import PW_PAUL

    masuk(klien, "paul", PW_PAUL)
    d = buat_dataset(lingkungan["ruang"] / "kd-rute", 2, 2)
    klien.post(f"/setsrc?path={d}")
    gambar = [str(p) for p in sorted(d.glob("*.jpg"))]

    klien.post("/api/tugas/bagi", json={"pelabel": "paul", "gambar": gambar})
    assert klien.post("/api/tugas/dataset",
                      json={"gambar": gambar}).json()["ditambah"] == 2

    j = klien.post("/api/tugas/dataset",
                   json={"gambar": gambar[:1], "keluarkan": True,
                         "lepas_tugas": False}).json()
    assert j["ok"] and j["dikeluarkan"] == 1
    assert j["diunassign"] == 0, j


def test_halaman_job_mengirim_lepas_tugas_false():
    """Penjaga regresi: satu baris yang hilang mengembalikan bugnya, dan
    gejalanya baru terlihat sesudah gambar keluar dari kartu batch."""
    assert "lepas_tugas: false" in JOBJS


def test_grid_dataset_ikut_tak_melepas_penugasan():
    """Halaman ini mula-mula dibiarkan apa adanya, dan pemakaian di dev
    menunjukkan itu keliru: dua gejala yang dilaporkan keduanya datang dari
    sini, bukan dari halaman job. Lihat
    test_nama_job_hilang_kalau_penugasannya_dilepas."""
    assert "lepas_tugas: false" in APPJS
    assert "lepas_tugas: true" not in APPJS
    i = APPJS.index("pb-kembalikan")
    # Komentar dibuang: yang diuji teks yang DILIHAT orang, bukan catatan
    # kenapa perilakunya berubah (yang memang menyebut kolom itu).
    blok = "\n".join(b for b in APPJS[i:i + 1600].splitlines()
                     if not b.strip().startswith("//"))
    assert "Belum ditugaskan" not in blok, \
        "konfirmasinya tak boleh lagi menjanjikan Belum ditugaskan"


def test_tooltip_tak_lagi_menjanjikan_belum_ditugaskan():
    i = JOBHTML.index("jb-keluarkan")
    blok = JOBHTML[i:i + 400]
    assert "belum ditugaskan" not in blok.lower()
    assert "siap ke dataset" in blok.lower()


def test_kartu_batch_turun_dari_dataset_ke_dikerjakan(tmp_path):
    """Yang diminta, dinyatakan lewat papan Anotasi.

    Keadaan kartu job menentukan kolomnya. SELESAI (kolom Dataset) menuntut
    SELURUH gambarnya sudah masuk dataset dan sudah dilabeli. Begitu sebagian
    dikeluarkan tetapi TETAP di job, syarat itu tak lagi terpenuhi dan
    kartunya turun ke JALAN, yaitu kolom "Dikerjakan" -- persis seperti
    sebelum batch itu dimasukkan ke dataset.

    Dulu kartunya tidak turun melainkan MENYUSUT: gambarnya lepas dari job
    lalu pindah ke "Belum ditugaskan".
    """
    d = _ds(tmp_path)
    semua = {"a.jpg", "b.jpg", "c.jpg"}          # c.jpg memang tak pernah dibagi
    berlabel = {"a.jpg", "b.jpg"}
    tugas.tugaskan(d, "darma", "auliafir", ["a.jpg", "b.jpg"])
    tugas.masukkan(d, ["a.jpg", "b.jpg"], "darma")

    p = tugas.papan(tugas.baca(d, "darma"), berlabel=berlabel, semua=semua)
    assert [k["keadaan"] for k in p["kartu"]] == [tugas.SELESAI]
    belum_awal = p["belum_ditugaskan"]

    tugas.keluarkan(d, ["a.jpg"], "darma", lepas_tugas=False)

    p = tugas.papan(tugas.baca(d, "darma"), berlabel=berlabel, semua=semua)
    kartu = p["kartu"]
    assert len(kartu) == 1, "kartunya tak boleh hilang"
    assert kartu[0]["keadaan"] == tugas.JALAN, "harus turun ke Dikerjakan"
    assert kartu[0]["pelabel"] == "auliafir", "pelabelnya tak boleh hilang"
    assert p["belum_ditugaskan"] == belum_awal, \
        "tak boleh ada yang jatuh ke Belum ditugaskan"


def test_dengan_lepas_tugas_kartunya_justru_menyusut(tmp_path):
    """Perilaku lama, yang masih dipakai grid Dataset: gambarnya memang
    dilepas dari job dan menambah kolom Belum ditugaskan."""
    d = _ds(tmp_path)
    semua = {"a.jpg", "b.jpg", "c.jpg"}
    berlabel = {"a.jpg", "b.jpg"}
    tugas.tugaskan(d, "darma", "auliafir", ["a.jpg", "b.jpg"])
    tugas.masukkan(d, ["a.jpg", "b.jpg"], "darma")
    belum_awal = tugas.papan(tugas.baca(d, "darma"), berlabel=berlabel,
                             semua=semua)["belum_ditugaskan"]

    tugas.keluarkan(d, ["a.jpg"], "darma")       # bawaan: lepas_tugas=True

    p = tugas.papan(tugas.baca(d, "darma"), berlabel=berlabel, semua=semua)
    assert p["belum_ditugaskan"] == belum_awal + 1


def test_nama_job_hilang_kalau_penugasannya_dilepas(tmp_path):
    """Akibat KEDUA yang baru terlihat saat dipakai, dan alasan jalur grid
    ikut diubah.

    Judul kartu job diturunkan dari nama batch gambar yang SEDANG
    dimilikinya, dan hanya dipakai kalau job itu tak menyimpan judul sendiri.
    Melepas seluruh gambarnya mengosongkan job, sehingga tak ada lagi yang
    bisa diturunkan dan judulnya jatuh ke tanggal.

    Terukur pada data dev (projek paragon, job tanpa judul tersimpan):
    'Folder sesi-pagi' dengan 40 gambar menjadi 'Dibagi 2026-08-31' dengan 0,
    dan kolom Belum ditugaskan naik dari 111 ke 151.
    """
    d = _ds(tmp_path)
    semua = {"a.jpg", "b.jpg", "c.jpg"}
    berlabel = {"a.jpg", "b.jpg"}
    bd = {"a.jpg": "Folder sesi-pagi", "b.jpg": "Folder sesi-pagi"}
    tugas.tugaskan(d, "darma", "auliafir", ["a.jpg", "b.jpg"])   # tanpa judul
    tugas.masukkan(d, ["a.jpg", "b.jpg"], "darma")

    def judul():
        p = tugas.papan(tugas.baca(d, "darma"), berlabel=berlabel,
                        semua=semua, batch_dari=bd)
        return p["kartu"][0]["judul"], p["kartu"][0]["jumlah"]

    assert judul() == ("Folder sesi-pagi", 2)

    tugas.keluarkan(d, ["a.jpg", "b.jpg"], "darma", lepas_tugas=False)
    assert judul() == ("Folder sesi-pagi", 2), "nama dan isinya harus utuh"


def test_nama_job_memang_hilang_pada_perilaku_lama(tmp_path):
    """Sisi sebaliknya, supaya sebabnya tercatat: dengan lepas_tugas=True
    namanya memang hilang. Bukan kebetulan, dan bukan salah tulis."""
    d = _ds(tmp_path)
    semua = {"a.jpg", "b.jpg", "c.jpg"}
    berlabel = {"a.jpg", "b.jpg"}
    bd = {"a.jpg": "Folder sesi-pagi", "b.jpg": "Folder sesi-pagi"}
    tugas.tugaskan(d, "darma", "auliafir", ["a.jpg", "b.jpg"])
    tugas.masukkan(d, ["a.jpg", "b.jpg"], "darma")

    tugas.keluarkan(d, ["a.jpg", "b.jpg"], "darma", lepas_tugas=True)

    p = tugas.papan(tugas.baca(d, "darma"), berlabel=berlabel,
                    semua=semua, batch_dari=bd)
    k = p["kartu"][0]
    assert k["jumlah"] == 0
    assert k["judul"].startswith("Dibagi "), k["judul"]
