"""
Uji template skeleton (keypoint/pose) tingkat projek — langkah 3k-a.

Yang dijaga: template disimpan & disaring konsisten (edge menunjuk titik yang
ada, flip_idx panjangnya = jumlah titik), jumlah/nama keypoint BEBAS per projek
(court 33, botol 4 — bukan angka tetap), dan menyimpan template menandai projek
jadi jenis 'kerangka'. Plus rute: pemilik boleh set, anggota boleh baca.
"""
from __future__ import annotations

import json

import pytest

from app.services import tugas


def _projek(tmp_path, nama="p"):
    d = tmp_path / nama
    d.mkdir(parents=True, exist_ok=True)
    return d


# ------------------------------------------------------------ _sah_skeleton

def test_sah_skeleton_menyaring_konsisten():
    raw = {
        "kelas": "  court  ",
        "titik": ["tl", "tr", "tl", "", "  bl  "],     # dup & kosong dibuang
        "edge": [[0, 1], [1, 0], [0, 0], [0, 9], [1, 2]],  # dup/self/luar dibuang
        "flip_idx": [1, 0, 2],                          # panjang 3 == K -> dipakai
        "warna": ["#fff", "#000", "#abc", "#xxx"],      # dipotong ke K
    }
    sk = tugas._sah_skeleton(raw)
    assert sk["kelas"] == "court"
    assert sk["titik"] == ["tl", "tr", "bl"]            # K = 3
    assert sk["edge"] == [[0, 1], [1, 2]]
    assert sk["flip_idx"] == [1, 0, 2]
    assert len(sk["warna"]) == 3


def test_flip_idx_salah_panjang_jadi_identitas():
    sk = tugas._sah_skeleton({"titik": ["a", "b", "c"], "flip_idx": [1, 0]})
    assert sk["flip_idx"] == []                         # != K -> dikosongkan
    sk2 = tugas._sah_skeleton({"titik": ["a", "b"], "flip_idx": [1, 5]})
    assert sk2["flip_idx"] == []                        # nilai di luar rentang


def test_flip_idx_wajib_involusi():
    """flip_idx yang bukan involusi (tukar-balik) ditolak -> identitas, supaya
    flip horizontal tak menukar identitas keypoint dengan salah."""
    # [1,1] bukan involusi (slot 0 tak pernah tertukar balik).
    assert tugas._sah_skeleton({"titik": ["a", "b"], "flip_idx": [1, 1]})["flip_idx"] == []
    # siklus 3 bukan involusi.
    assert tugas._sah_skeleton({"titik": ["a", "b", "c"],
                                "flip_idx": [1, 2, 0]})["flip_idx"] == []
    # involusi sah dipakai.
    assert tugas._sah_skeleton({"titik": ["a", "b"], "flip_idx": [1, 0]})["flip_idx"] == [1, 0]
    assert tugas._sah_skeleton({"titik": ["a", "b", "c"],
                                "flip_idx": [0, 2, 1]})["flip_idx"] == [0, 2, 1]


def test_sah_skeleton_data_rusak_jadi_kosong():
    assert tugas._sah_skeleton(None)["titik"] == []
    assert tugas._sah_skeleton("bukan dict")["titik"] == []
    assert tugas._sah_skeleton({"titik": "bukan list"})["titik"] == []


# ------------------------------------------------------------ set_skeleton

def test_set_skeleton_tersimpan_dan_tandai_kerangka(tmp_path):
    d = _projek(tmp_path)
    r = tugas.set_skeleton(d, {"kelas": "court", "titik": ["a", "b", "c"],
                               "edge": [[0, 1], [1, 2]], "flip_idx": [0, 1, 2]},
                           pemilik="own")
    assert r["ok"]
    data = tugas.baca(d, "own")
    assert data["skeleton"]["titik"] == ["a", "b", "c"]
    assert data["skeleton"]["edge"] == [[0, 1], [1, 2]]
    assert tugas.skeleton_aktif(data) is True
    # Punya titik -> otomatis jenis 'kerangka'.
    assert data["jenis_anotasi"] == "kerangka"


def test_kosongkan_skeleton_lepas_dari_kerangka(tmp_path):
    d = _projek(tmp_path)
    tugas.set_skeleton(d, {"titik": ["a", "b"]}, pemilik="own")
    assert tugas.baca(d, "own")["jenis_anotasi"] == "kerangka"
    tugas.set_skeleton(d, {"titik": []}, pemilik="own")      # dikosongkan
    data = tugas.baca(d, "own")
    assert tugas.skeleton_aktif(data) is False
    assert data["jenis_anotasi"] == ""                  # lepas dari kerangka


def _tulis_json(d, nama, shapes):
    (d / nama).write_text(json.dumps(
        {"version": "0.4.36", "flags": {}, "shapes": shapes, "imagePath": "f.jpg"}))


def test_ganti_nama_slot_merelabel_anotasi_json(tmp_path):
    """Ganti NAMA slot (jumlah sama) ikut mengganti nama titik pada anotasi
    .json yang SUDAH tersimpan — supaya rangka tak putus di frame yang pernah
    disunting. Frame YOLO (.txt) tak perlu disentuh (namanya diberi template saat
    dibaca); kasus utamanya: court diimpor "01".."33", lalu owner ganti ke nomor
    Roboflow dan frame yang sudah disunting ikut berpindah nama."""
    d = _projek(tmp_path)
    tugas.set_skeleton(d, {"kelas": "court", "titik": ["01", "02", "03"],
                           "edge": [[0, 1], [1, 2]], "flip_idx": []}, pemilik="own")
    _tulis_json(d, "f.json", [
        {"label": "court", "shape_type": "rectangle", "group_id": 0, "points": [[0, 0], [9, 9]]},
        {"label": "01", "shape_type": "point", "group_id": 0, "points": [[1, 1]]},
        {"label": "02", "shape_type": "point", "group_id": 0, "points": [[2, 2]]},
        {"label": "03", "shape_type": "point", "group_id": 0, "points": [[3, 3]]},
    ])
    tugas.set_skeleton(d, {"kelas": "court", "titik": ["1", "2", "4"],
                           "edge": [[0, 1], [1, 2]], "flip_idx": []}, pemilik="own")
    lab = [s["label"] for s in json.loads((d / "f.json").read_text())["shapes"]]
    assert lab == ["court", "1", "2", "4"]             # titik berpindah, kotak tetap


def test_ganti_jumlah_titik_tak_merelabel(tmp_path):
    """Kalau JUMLAH titik berubah (perubahan STRUKTUR, bukan ganti nama), anotasi
    .json tidak disentuh — memetakan nama lama ke baru per posisi tak bermakna."""
    d = _projek(tmp_path)
    tugas.set_skeleton(d, {"titik": ["01", "02", "03"]}, pemilik="own")
    _tulis_json(d, "f.json", [
        {"label": "01", "shape_type": "point", "group_id": 0, "points": [[1, 1]]}])
    tugas.set_skeleton(d, {"titik": ["a", "b"]}, pemilik="own")       # K 3 -> 2
    assert json.loads((d / "f.json").read_text())["shapes"][0]["label"] == "01"


def test_kunci_thumbnail_ikut_berubah_saat_rangka_berubah(tmp_path):
    """Kunci cache thumbnail WAJIB berubah saat template skeleton berubah (mis.
    menambah `edge`). Tanpa ini, frame YOLO (.txt, tanpa .json sidecar) terus
    memakai thumbnail lama TANPA garis rangka — kunci_isi cuma melihat gambar +
    .json, bukan .tugas.json. Projek non-pose tak ketambahan sidik apa pun."""
    import time

    from app.services import render

    d = _projek(tmp_path)
    (d / "f.jpg").write_bytes(b"\xff\xd8\xff\xd9")        # cukup untuk stat
    it = {"img": d / "f.jpg"}
    tugas.set_skeleton(d, {"kelas": "x", "titik": ["01", "02", "03"],
                           "edge": [], "flip_idx": []}, pemilik="own")
    k1 = render.nama_thumb(it, 320)
    time.sleep(0.01)                                     # pastikan mtime beda
    tugas.set_skeleton(d, {"kelas": "x", "titik": ["01", "02", "03"],
                           "edge": [[0, 1], [1, 2]], "flip_idx": []}, pemilik="own")
    k2 = render.nama_thumb(it, 320)
    assert k1 != k2, "kunci thumbnail tak berubah saat rangka ditambah"

    # Projek biasa (tanpa .tugas.json skeleton) -> nama tanpa sidik skeleton.
    d2 = _projek(tmp_path, "p2")
    (d2 / "g.jpg").write_bytes(b"\xff\xd8\xff\xd9")
    assert render.nama_thumb({"img": d2 / "g.jpg"}, 320).endswith(
        f"v{render.RENDER_VERSI}.jpg")


def test_jumlah_keypoint_bebas_per_projek(tmp_path):
    """Inti: tiap projek punya K sendiri — bukan angka tetap 33."""
    botol = _projek(tmp_path, "botol")
    court = _projek(tmp_path, "court")
    tugas.set_skeleton(botol, {"kelas": "botol",
                               "titik": ["tutup", "leher", "badan", "dasar"]},
                       pemilik="own")
    tugas.set_skeleton(court, {"kelas": "court",
                               "titik": [f"k{i}" for i in range(33)]},
                       pemilik="own")
    assert len(tugas.baca(botol, "own")["skeleton"]["titik"]) == 4
    assert len(tugas.baca(court, "own")["skeleton"]["titik"]) == 33


def test_kerangka_jenis_anotasi_sah():
    assert "kerangka" in tugas.JENIS_ANOTASI


# ------------------------------------------------------------ rute HTTP

def test_rute_skeleton_pemilik_set_anggota_baca(klien, aplikasi, lingkungan):
    import pathlib

    from conftest import klien_baru
    from tests.test_data import masuk, PW_ANGGI, PW_PAUL
    from tests.test_projek import _projek as buat_projek

    masuk(klien, "paul", PW_PAUL)
    ruang = pathlib.Path(klien.get("/api/projek/daftar").json()["ruang"])
    d = buat_projek(ruang, "pose-uji", n=2, label=False)
    klien.post(f"/setsrc?path={d}")
    tugas.undang(d, "paul", "anggi", peran="pelabel", akses="semua")

    # Pemilik menyetel template.
    r = klien.post("/api/tugas/skeleton?ds=pose-uji", json={"skeleton": {
        "kelas": "botol", "titik": ["tutup", "leher", "dasar"],
        "edge": [[0, 1], [1, 2]], "flip_idx": [0, 1, 2]}}).json()
    assert r["ok"] and r["skeleton"]["titik"] == ["tutup", "leher", "dasar"]

    # Anggota (pelabel) boleh MEMBACA (butuh nama keypoint untuk melabeli).
    anggi = klien_baru(aplikasi, "anggi", PW_ANGGI)
    anggi.get("/?ds=paul/pose-uji")
    g = anggi.get("/api/tugas/skeleton?ds=paul/pose-uji").json()
    assert g["ok"] and g["jenis"] == "kerangka"
    assert g["skeleton"]["titik"] == ["tutup", "leher", "dasar"]
    assert g["boleh_ubah"] is False

    # Tapi tak boleh MENGUBAH.
    r2 = anggi.post("/api/tugas/skeleton?ds=paul/pose-uji",
                    json={"skeleton": {"titik": ["x"]}}).json()
    assert r2["ok"] is False and "pemilik" in r2["error"]


def test_skeleton_tanpa_ds_pakai_projek_terbuka(klien, lingkungan):
    """Dari kanvas /label, rute dipanggil tanpa ds -> pakai sess.src."""
    import pathlib

    from tests.test_data import masuk, PW_PAUL
    from tests.test_projek import _projek as buat_projek

    masuk(klien, "paul", PW_PAUL)
    ruang = pathlib.Path(klien.get("/api/projek/daftar").json()["ruang"])
    d = buat_projek(ruang, "pose-src", n=2, label=False)
    klien.post(f"/setsrc?path={d}")
    r = klien.post("/api/tugas/skeleton", json={"skeleton": {
        "kelas": "x", "titik": ["a", "b"], "edge": [[0, 1]],
        "flip_idx": [1, 0]}}).json()
    assert r["ok"] and r["skeleton"]["titik"] == ["a", "b"]
    g = klien.get("/api/tugas/skeleton").json()
    assert g["ok"] and g["skeleton"]["flip_idx"] == [1, 0]


def test_label_page_bawa_template_dan_tombol_editor(klien, lingkungan):
    """Halaman /label menyertakan template keypoint di data awal + tombol editor
    untuk pemilik."""
    import pathlib

    from tests.test_data import masuk, PW_PAUL
    from tests.test_projek import _projek as buat_projek

    masuk(klien, "paul", PW_PAUL)
    ruang = pathlib.Path(klien.get("/api/projek/daftar").json()["ruang"])
    d = buat_projek(ruang, "pose-label", n=2, label=False)
    klien.post(f"/setsrc?path={d}")
    tugas.set_skeleton(d, {"kelas": "botol",
                           "titik": ["tutup", "leher", "dasar"],
                           "edge": [[0, 1], [1, 2]]}, pemilik="paul")
    g = sorted(str(q) for q in d.glob("*.jpg"))
    h = klien.get(f"/label?path={g[0]}").text
    assert "tutup" in h and "leher" in h            # template di #data-awal
    assert 'id="btn-skeleton-tpl"' in h             # tombol editor (pemilik)


def test_pose_simpan_muat_round_trip(klien, lingkungan):
    """Anotasi keypoint (titik + visibilitas + group_id + bbox) bertahan lewat
    /api/simpan -> .json -> dibuka lagi. Menunggangi skema shape yang ada."""
    import json
    import pathlib

    from tests.test_data import masuk, PW_PAUL
    from tests.test_projek import _projek as buat_projek

    masuk(klien, "paul", PW_PAUL)
    ruang = pathlib.Path(klien.get("/api/projek/daftar").json()["ruang"])
    d = buat_projek(ruang, "pose-rt", n=1, label=False)
    klien.post(f"/setsrc?path={d}")
    tugas.set_skeleton(d, {"kelas": "botol", "titik": ["a", "b"],
                           "edge": [[0, 1]]}, pemilik="paul")
    g = sorted(str(q) for q in d.glob("*.jpg"))[0]
    pt = lambda nm, x, y, v: {"label": nm, "shape_type": "point",
                              "points": [[x, y]], "group_id": 0,
                              "flags": {"v": v}, "text": "", "titipan": {}}
    shapes = [pt("a", 8, 8, 2), pt("b", 8, 18, 1),
              {"label": "botol", "shape_type": "rectangle",
               "points": [[4, 4], [18, 22]], "group_id": 0,
               "flags": {}, "text": "", "titipan": {"kp_auto": True}}]
    assert klien.post("/api/simpan", json={"path": g, "shapes": shapes}).json()["ok"]

    # .json yang ditulis mempertahankan tipe, visibilitas, group_id, bbox.
    data = json.loads(pathlib.Path(g).with_suffix(".json").read_text())
    byl = {s["label"]: s for s in data["shapes"]}
    assert byl["a"]["shape_type"] == "point" and byl["a"]["group_id"] == 0
    assert byl["a"]["flags"]["v"] == 2 and byl["b"]["flags"]["v"] == 1
    assert byl["botol"]["shape_type"] == "rectangle" and byl["botol"]["group_id"] == 0
    # Dibuka lagi ke kanvas: keypoint + visibilitas ikut ke data awal.
    h = klien.get(f"/label?path={g}").text
    assert '"v"' in h and '"group_id"' in h


# ================================ pasangan cermin diturunkan dari susunan
#
# ANNOTATE dipakai banyak projek pose, dan tiap template sudah menyimpan
# susunan kanoniknya. Pasangan cermin tak perlu diketik ulang per projek:
# kalau susunannya simetri kiri-kanan, pasangannya sudah tertulis di sana.

def test_flip_dari_tata_court_enam_baris():
    """Pola court: 6 baris x 5 kolom, arah baris berselang-seling seperti
    court-badminton sungguhan (baris 3 dan 5 ditulis kanan ke kiri)."""
    kolom = [0.08, 0.14, 0.48, 0.82, 0.88]
    baris = [0.04, 0.10, 0.37, 0.64, 0.90, 0.96]
    tata = []
    for b, y in enumerate(baris):
        urut = kolom if b not in (2, 4) else list(reversed(kolom))
        tata += [[x, y] for x in urut]
    flip = tugas.flip_dari_tata(tata)
    assert flip == [4, 3, 2, 1, 0, 9, 8, 7, 6, 5, 14, 13, 12, 11, 10,
                    19, 18, 17, 16, 15, 24, 23, 22, 21, 20, 29, 28, 27, 26, 25]
    assert [i for i in range(30) if flip[i] == i] == [2, 7, 12, 17, 22, 27]


def test_flip_dari_tata_memakai_sumbu_susunan_bukan_setengah():
    """Susunan tak harus terpusat di kanvas. Dipatok 0,5 akan meleset satu
    kolom penuh pada susunan yang menempel ke kiri."""
    tata = [[0.10, 0.5], [0.20, 0.5], [0.30, 0.5]]      # sumbu 0,20, bukan 0,50
    assert tugas.flip_dari_tata(tata) == [2, 1, 0]


def test_flip_dari_tata_menolak_susunan_tak_simetri():
    """Lebih baik tanpa pasangan (flip mati) daripada pasangan yang salah."""
    assert tugas.flip_dari_tata([[0.1, 0.1], [0.9, 0.1], [0.4, 0.8]]) == []
    assert tugas.flip_dari_tata([[0.5, 0.5]]) == []          # satu titik
    assert tugas.flip_dari_tata([[0.3, 0.1], [0.3, 0.9]]) == []   # lebar nol
    assert tugas.flip_dari_tata([]) == []


def test_skeleton_menurunkan_pasangan_saat_flip_idx_kosong():
    sk = tugas._sah_skeleton({
        "kelas": "court", "titik": ["a", "b", "c"], "edge": [],
        "flip_idx": [], "tata": [[0.1, 0.5], [0.5, 0.5], [0.9, 0.5]]})
    assert sk["flip_idx"] == [2, 1, 0]


def test_skeleton_tidak_menimpa_pasangan_yang_sudah_ada():
    """Yang sudah disetel orang menang; turunan hanya mengisi yang kosong."""
    sk = tugas._sah_skeleton({
        "kelas": "x", "titik": ["a", "b", "c"], "edge": [],
        "flip_idx": [1, 0, 2], "tata": [[0.1, 0.5], [0.5, 0.5], [0.9, 0.5]]})
    assert sk["flip_idx"] == [1, 0, 2]


def test_skeleton_tanpa_tata_tetap_tanpa_pasangan():
    sk = tugas._sah_skeleton({"kelas": "x", "titik": ["a", "b"], "flip_idx": []})
    assert sk["flip_idx"] == []
