"""Keanggotaan dataset dan penugasan dicari lewat himpunan, bukan disisir.

LATAR BELAKANG. Pada 11 Desember 2026 pukul 17:58 dua permintaan GET / di prod
memakan 114 detik. Mula-mula tampak rebutan CPU dengan dua deteksi teks yang
masing-masing ~52 detik, tetapi pengukuran menunjukkan sebab yang lebih dalam:
SATU render kisi Dataset pada darma/coca-cola (35.874 gambar) memang memakan
8,51 detik, bahkan saat tak ada apa pun yang berubah di disk. Itu dibayar
setiap orang, setiap kali membuka halaman; 114 detik cuma angka yang sama di
bawah mesin yang sedang sibuk.

Profilnya menunjuk dua baris, dan keduanya pencarian LINEAR di dalam
perulangan:

    di_dataset       3,26 dtk / 35.874 panggilan   kunci in data["dataset"]
    pelabel_gambar   2,54 dtk / 28.825 panggilan   menyisir daftar tiap job

`data["dataset"]` daftar berisi 28.478 kunci, jadi yang pertama O(n kuadrat).
Yang kedua menyisir daftar gambar SETIAP job dari awal untuk tiap gambar.

Keduanya tidak salah untuk satu gambar -- memang itu gunanya -- melainkan
untuk dipanggil puluhan ribu kali. Jadi yang ditambahkan bukan pengganti,
melainkan bentuk JAMAK-nya: set_dimasukkan(), set_dataset(), peta_pelabel().

Terukur sesudahnya pada projek yang sama:

    pilih_dataset   4,40 -> 0,63 dtk
    fakta           3,67 -> 0,92 dtk
    satu render     8,51 -> 1,97 dtk
"""
from __future__ import annotations

from app.services import konteks_kisi as kk
from app.services import tugas as svc


def _data(n_dataset=50, n_job=3):
    d = svc.kosong("paul")
    d["kurasi"] = True
    d["dataset"] = [f"g{i:04d}.jpg" for i in range(n_dataset)]
    for j in range(n_job):
        d["tugas"][f"t{j}"] = {
            "pelabel": f"orang{j}",
            "gambar": [f"g{i:04d}.jpg" for i in range(j * 20, j * 20 + 30)],
        }
    return d


# ------------------------------------------------- jawaban yang sama persis

def test_set_dimasukkan_sama_dengan_sudah_dimasukkan():
    d = _data()
    s = svc.set_dimasukkan(d)
    for k in [f"g{i:04d}.jpg" for i in range(80)]:
        assert (k in s) == svc.sudah_dimasukkan(d, k), k


def test_set_dataset_mengikuti_aturan_kurasi():
    """di_dataset menjawab True untuk SEMUA gambar selama kurasi belum mulai.
    Bentuk jamaknya harus menjawab hal yang sama, dan None-lah caranya."""
    d = _data()
    d["kurasi"] = False
    assert svc.set_dataset(d) is None
    assert svc.di_dataset(d, "apa-saja.jpg") is True

    d["kurasi"] = True
    s = svc.set_dataset(d)
    for k in [f"g{i:04d}.jpg" for i in range(80)]:
        assert (k in s) == svc.di_dataset(d, k), k


def test_peta_pelabel_sama_dengan_pelabel_gambar():
    d = _data()
    peta = svc.peta_pelabel(d)
    for k in [f"g{i:04d}.jpg" for i in range(100)]:
        assert peta.get(k, "") == svc.pelabel_gambar(d, k), k


def test_job_pertama_menang_sama_seperti_pelabel_gambar():
    """pelabel_gambar berhenti di kecocokan PERTAMA. Kalau bentuk jamaknya
    membiarkan job terakhir menang, gambar yang kebetulan ada di dua job
    berganti pemilik diam-diam."""
    d = svc.kosong("paul")
    d["tugas"]["t1"] = {"pelabel": "duluan", "gambar": ["x.jpg"]}
    d["tugas"]["t2"] = {"pelabel": "belakangan", "gambar": ["x.jpg"]}
    assert svc.peta_pelabel(d)["x.jpg"] == svc.pelabel_gambar(d, "x.jpg")
    assert svc.peta_pelabel(d)["x.jpg"] == "duluan"


def test_peta_pelabel_tanpa_tugas_tak_meledak():
    assert svc.peta_pelabel({}) == {}
    assert svc.peta_pelabel({"tugas": {}}) == {}


# ------------------------------------- jalur panas tak lagi menyisir per gambar

def _projek(lingkungan, n=40):
    import json
    import cv2
    import numpy as np
    d = lingkungan["ruang"] / "cepat"
    d.mkdir(parents=True, exist_ok=True)
    for i in range(n):
        ip = d / f"g{i:03d}.jpg"
        cv2.imwrite(str(ip), np.full((30, 40, 3), 40 + i, np.uint8))
        ip.with_suffix(".json").write_text(json.dumps({
            "version": "0.4.36", "flags": {},
            "shapes": [{"label": "botol", "shape_type": "polygon",
                        "points": [[2, 2], [30, 2], [30, 20], [2, 20]]}],
            "imagePath": ip.name, "imageData": None,
            "imageHeight": 30, "imageWidth": 40}))
    return d


def test_pilih_dataset_tak_memanggil_di_dataset_per_gambar(lingkungan,
                                                           monkeypatch):
    """Penjaga bentuknya, bukan waktunya: uji berbasis detik akan goyah di
    mesin yang sedang sibuk, sedangkan jumlah panggilan tak pernah bohong."""
    import app.session as sm
    from app.config import get_settings

    sm.buang_pindai_menganggur(umur=0.0)
    d = _projek(lingkungan)
    st = get_settings()
    s = sm.Session("paul", st)
    s.load(d)
    svc.mulai_kurasi(d, "paul")
    kd = s.kunci_peta()
    svc.masukkan(d, [kd[id(it)] for it in s.items], "paul")

    n = {"di_dataset": 0}
    asli = svc.di_dataset
    monkeypatch.setattr(svc, "di_dataset",
                        lambda *a, **k: n.__setitem__(
                            "di_dataset", n["di_dataset"] + 1) or asli(*a, **k))

    dalam, hit = kk.pilih_dataset(list(s.items), d, st.uploads_root, "di")
    assert len(dalam) == len(s.items), (len(dalam), len(s.items))
    assert n["di_dataset"] == 0, (
        f"di_dataset dipanggil {n['di_dataset']} kali; bentuk jamaknya "
        "yang harus dipakai di perulangan")


def test_fakta_tak_memanggil_pelabel_gambar_per_gambar(lingkungan,
                                                       monkeypatch):
    import app.session as sm
    from app.config import get_settings
    from app.services import tag as svc_tag

    sm.buang_pindai_menganggur(umur=0.0)
    d = _projek(lingkungan)
    st = get_settings()
    s = sm.Session("paul", st)
    s.load(d)
    # Kurasi dinyalakan dan satu job dibuat. Tanpa keduanya projeknya
    # "warisan", cabang `aku` tak pernah dijalankan, dan ujinya lulus tanpa
    # menguji apa pun -- itu terjadi sungguhan saat berkas ini ditulis.
    svc.mulai_kurasi(d, "paul")
    kd = s.kunci_peta()
    svc.tugaskan(d, "paul", "paul", [kd[id(it)] for it in s.items])
    data = svc.baca_projek(d, st.uploads_root)
    assert not data.get("warisan"), "projek ujinya masih warisan"

    n = {"pel": 0}
    asli = svc.pelabel_gambar
    monkeypatch.setattr(svc, "pelabel_gambar",
                        lambda *a, **k: n.__setitem__("pel", n["pel"] + 1)
                        or asli(*a, **k))

    fk = kk.fakta(list(s.items), d, "paul", data, svc_tag.baca_cepat(d), "")
    assert len(fk) == len(s.items)
    assert all(f["aku"] for f in fk), "penugasannya tak terbaca, ujinya hampa"
    assert n["pel"] == 0, (
        f"pelabel_gambar dipanggil {n['pel']} kali; peta_pelabel() yang harus "
        "dipakai di perulangan")


def test_gambar_konteks_job_tak_menyisir_daftar_dataset(lingkungan,
                                                        monkeypatch):
    """Jalur ini dipanggil TIAP tekan panah kiri/kanan di kanvas."""
    import app.session as sm
    from app.config import get_settings

    sm.buang_pindai_menganggur(umur=0.0)
    d = _projek(lingkungan)
    st = get_settings()
    s = sm.Session("paul", st)
    s.load(d)
    kd = s.kunci_peta()
    kunci = [kd[id(it)] for it in s.items]
    r = svc.tugaskan(d, "paul", "paul", kunci)
    data = svc.baca_projek(d, st.uploads_root)
    tid = next(iter(data.get("tugas") or {}))
    assert len(data["tugas"][tid].get("gambar") or []) == len(kunci), r

    n = {"sudah": 0}
    asli = svc.sudah_dimasukkan
    monkeypatch.setattr(svc, "sudah_dimasukkan",
                        lambda *a, **k: n.__setitem__("sudah", n["sudah"] + 1)
                        or asli(*a, **k))
    svc.gambar_konteks_job(list(s.items), data, d, tid, dsf="belum")
    assert n["sudah"] == 0, f"sudah_dimasukkan dipanggil {n['sudah']} kali"
