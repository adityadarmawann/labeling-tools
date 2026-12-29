"""
Uji inti augmentasi pose (Langkah 5a) — di CPU, TANPA training.

Yang dijaga: keypoint ikut ter-transform; horizontal flip memakai flip_idx
(tukar identitas kiri-kanan + cermin x); titik yang keluar bingkai jadi absen;
dan penulisan label YOLO-pose dari instance ter-aug.
"""
from __future__ import annotations

import numpy as np

from app.services import olah


def _img(w=100, h=80):
    return np.zeros((h, w, 3), np.uint8)


def _inst(kelas, kp):
    return {"kelas": kelas, "kp": [tuple(t) for t in kp]}


def test_identitas_tanpa_pipeline_tanpa_flip():
    inst = _inst(0, [(0.2, 0.3, 2), (0.7, 0.4, 1), (0.0, 0.0, 0)])
    img2, out = olah.augmentasi_pose_sekali(_img(), [inst], None, flip_idx=None)
    assert img2.shape == (80, 100, 3)
    kp = out[0]["kp"]
    assert kp[0] == (0.2, 0.3, 2)
    assert kp[1] == (0.7, 0.4, 1)
    assert kp[2] == (0.0, 0.0, 0)            # absen tetap absen


def test_flip_horizontal_pakai_flip_idx():
    # flip_idx [1,0]: slot0<->slot1 (mis. pasangan kiri-kanan).
    inst = _inst(0, [(0.2, 0.3, 2), (0.7, 0.4, 1)])
    _, out = olah.augmentasi_pose_sekali(
        _img(), [inst], None, flip_idx=[1, 0], p_flip=1.0)
    kp = out[0]["kp"]
    # slot0 kini isi dari slot1 lama, x dicermin: (1-0.7, 0.4, 1)
    assert kp[0] == (0.3, 0.4000000000000001, 1) or abs(kp[0][0] - 0.3) < 1e-6
    assert abs(kp[0][0] - 0.3) < 1e-6 and kp[0][2] == 1
    # slot1 kini isi dari slot0 lama: (1-0.2, 0.3, 2)
    assert abs(kp[1][0] - 0.8) < 1e-6 and kp[1][2] == 2


def test_flip_identitas_tanpa_pasangan():
    # flip_idx identitas [0,1]: hanya mencermin x, slot tetap.
    inst = _inst(0, [(0.2, 0.3, 2), (0.7, 0.4, 2)])
    _, out = olah.augmentasi_pose_sekali(
        _img(), [inst], None, flip_idx=[0, 1], p_flip=1.0)
    kp = out[0]["kp"]
    assert abs(kp[0][0] - 0.8) < 1e-6         # 1-0.2
    assert abs(kp[1][0] - 0.3) < 1e-6         # 1-0.7


def test_instance_tanpa_titik_terlihat_dibuang():
    inst = _inst(0, [(0.0, 0.0, 0), (0.0, 0.0, 0)])
    hasil = olah.augmentasi_pose_sekali(_img(), [inst], None)
    assert hasil is None


def test_tulis_label_pose_format(tmp_path):
    inst = _inst(0, [(0.2, 0.3, 2), (0.0, 0.0, 0), (0.5, 0.6, 1)])
    p = tmp_path / "x.txt"
    n = olah.tulis_label_pose(p, [inst], K=3)
    assert n == 1
    parts = p.read_text().strip().split()
    assert parts[0] == "0"
    assert len(parts) == 5 + 3 * 3
    # bbox dari titik v>=1 (0.2,0.3)&(0.5,0.6): cx=0.35 cy=0.45
    assert abs(float(parts[1]) - 0.35) < 1e-6
    assert abs(float(parts[2]) - 0.45) < 1e-6
    assert parts[5:8] == ["0.200000", "0.300000", "2"]
    assert parts[8:11] == ["0.000000", "0.000000", "0"]   # absen di-pad
    assert parts[11:14] == ["0.500000", "0.600000", "1"]


def test_bangun_versi_pose(tmp_path):
    """Build versi projek pose: data.yaml kpt_shape/flip_idx + label pose +
    augmentasi di train (aug-balancer keypoint-aware)."""
    import cv2
    from app.services import buatversi

    d = tmp_path / "proj"
    d.mkdir()
    for i in range(2):
        cv2.imwrite(str(d / f"img{i}.jpg"),
                    (np.random.rand(60, 60, 3) * 255).astype(np.uint8))

    def _item(i):
        pt = lambda nm, x, y, v: {"label": nm, "type": "point", "group_id": 0,
                                  "flags": {"v": v},
                                  "pts": np.array([[x, y]], np.float32)}
        return {"img": d / f"img{i}.jpg", "W": 60, "H": 60, "shapes": [
            pt("a", 12, 12, 2), pt("b", 24, 36, 1),
            {"label": "botol", "type": "rectangle", "group_id": 0, "flags": {},
             "pts": np.array([[6, 6], [30, 42]], np.float32)}]}

    items = [_item(0), _item(1)]
    skel = {"kelas": "botol", "titik": ["a", "b"], "edge": [[0, 1]],
            "flip_idx": [0, 1], "tata": []}
    peta = {"img0": "train", "img1": "valid"}
    resep = {"volume": {"per_gambar": 3}}      # train: asli + 3 aug
    job = buatversi.Pekerjaan(d, 1, items, {}, resep, peta, kunci="t",
                              jenis="kerangka", skeleton=skel)
    r = job.jalankan()

    dirv = buatversi.dir_versi(d, 1)
    yaml = (dirv / "data.yaml").read_text()
    assert "kpt_shape: [2, 3]" in yaml
    assert "flip_idx: [0, 1]" in yaml
    assert "names: ['botol']" in yaml
    # train = img0 asli + 3 salinan; valid = img1 asli (1). Angkanya PERSIS,
    # bukan ">=": `per_gambar` yang meleset satu salinan dulu lolos di sini.
    train = list((dirv / "train" / "labels").glob("*.txt"))
    valid = list((dirv / "valid" / "labels").glob("*.txt"))
    assert len(train) == 4 and len(valid) == 1, (len(train), len(valid))
    p = sorted(train)[0].read_text().strip().split()
    assert p[0] == "0" and len(p) == 5 + 2 * 3   # cls + bbox + K*3
    assert r["jenis"] == "kerangka" and r["keypoint"] == 2


# ===================================================== saklar flip pose
#
# Jalur pose melewati flip_h/flip_v di albumentations dan mencerminkan sendiri
# memakai flip_idx. Sampai 29 Des 2026 peluangnya TIDAK pernah dibaca dari
# resep: buatversi memanggil augmentasi_pose_sekali tanpa p_flip, jadi yang
# berlaku selalu bawaan 0,5. Terukur pada court-badminton, 226 dari 400 olahan
# (56,5%) tercermin padahal resepnya berisi flip_h aktif:false.

def test_p_flip_pose_mengikuti_saklar_dan_peluang_di_resep():
    pas = [1, 0]                                   # pasangan cermin SUNGGUHAN
    assert olah.p_flip_pose({"aug": {"flip_h": {"aktif": False}}}, pas) == 0.0
    # Peluang 0 yang disetel orang dihormati apa adanya, bukan dianggap kosong
    # lalu dikembalikan ke bawaan 0,5 (pola `p or 0.5`).
    assert olah.p_flip_pose({"aug": {"flip_h": {"aktif": True, "p": 0.0}}}, pas) == 0.0
    assert olah.p_flip_pose({"aug": {"flip_h": {"aktif": True, "p": 1.0}}}, pas) == 1.0
    assert olah.p_flip_pose({"aug": {"flip_h": {"p": 0.25}}}, pas) == 0.25
    # Tak disebut = aktif, sama seperti saklar v14 lain.
    assert olah.p_flip_pose({"aug": {}}, pas) == 0.5
    assert olah.p_flip_pose({}, pas) == 0.5


def test_p_flip_pose_mati_tanpa_pasangan_cermin():
    """flip_idx kosong / identitas = templat tak punya kiri-kanan."""
    nyala = {"aug": {"flip_h": {"aktif": True, "p": 1.0}}}
    assert olah.p_flip_pose(nyala, []) == 0.0
    assert olah.p_flip_pose(nyala, [0, 1, 2]) == 0.0
    assert olah.p_flip_pose(nyala, list(range(30))) == 0.0
    assert olah.p_flip_pose(nyala, [1, 0, 2]) == 1.0
    # None = pemanggil tak menyebut templat -> jangan diperiksa.
    assert olah.p_flip_pose(nyala, None) == 1.0


def test_p_flip_pose_ikut_mode_warna_kunci_rona():
    """Mode warna/gerbang mematikan flip; flip manual pose jangan menerobos."""
    from app.services import mode_warna

    nyala = {"aug": {"flip_h": {"aktif": True, "p": 1.0}}}
    for mode in mode_warna.MODE_KUNCI_RONA:
        r = {**nyala, "warna": {"mode": mode}}
        assert olah.p_flip_pose(r, [1, 0]) == 0.0, mode
    assert olah.p_flip_pose({**nyala, "warna": {"mode": "bentuk"}}, [1, 0]) == 1.0


def test_flip_dua_kali_kembali_ke_semula():
    kp = [(0.2, 0.3, 2), (0.7, 0.4, 1), (0.5, 0.9, 2)]
    fi = [1, 0, 2]
    a = olah.augmentasi_pose_sekali(_img(), [_inst(0, kp)], None, fi, p_flip=1.0)
    b = olah.augmentasi_pose_sekali(_img(), [a[1][0]], None, fi, p_flip=1.0)
    for (x0, y0, v0), (x1, y1, v1) in zip(kp, b[1][0]["kp"]):
        assert abs(x0 - x1) < 1e-6 and abs(y0 - y1) < 1e-6 and v0 == v1


def _img_asimetris(w=64, h=64):
    """Gambar yang kiri dan kanannya BEDA, supaya cermin terlihat di pikselnya."""
    im = np.zeros((h, w, 3), np.uint8)
    im[:, : w // 4] = 255
    return im


def test_flip_dinilai_dari_gambarnya_bukan_titiknya():
    """Uji 3 & 4 harus membandingkan GAMBAR: sesudah flip_idx benar, titiknya
    selalu tampak benar justru karena nomornya ikut tertukar."""
    img = _img_asimetris()
    inst = _inst(0, [(0.2, 0.3, 2), (0.7, 0.4, 2)])
    rng = np.random.default_rng(7)
    for p_flip, harus_cermin in ((0.0, False), (1.0, True)):
        out, _ = olah.augmentasi_pose_sekali(img, [inst], None, [1, 0],
                                             p_flip=p_flip, rng=rng)
        assert np.array_equal(out, img[:, ::-1]) is harus_cermin, p_flip
        assert np.array_equal(out, img) is (not harus_cermin), p_flip


# ============================== saklar flip pose, dari ujung ke ujung
#
# Uji p_flip_pose di atas TIDAK cukup: bug aslinya ada di pemanggilnya, yang
# tak pernah menyerahkan p_flip sama sekali. Yang di bawah ini membangun versi
# sungguhan, lalu menilai GAMBAR yang ditulis ke disk.

def _projek_pose(tmp_path, n=2):
    """Projek dua gambar, kiri dan kanannya sengaja BEDA (seperempat kiri
    putih) supaya cermin bisa dinilai dari pikselnya."""
    import cv2

    d = tmp_path / "proj"
    d.mkdir()
    im = _img_asimetris()
    for i in range(n):
        cv2.imwrite(str(d / f"img{i}.jpg"), im)

    def _item(i):
        pt = lambda nm, x, y, v: {"label": nm, "type": "point", "group_id": 0,
                                  "flags": {"v": v},
                                  "pts": np.array([[x, y]], np.float32)}
        return {"img": d / f"img{i}.jpg", "W": 64, "H": 64,
                "shapes": [pt("kiri", 10, 20, 2), pt("kanan", 50, 20, 2)]}

    return d, [_item(i) for i in range(n)], im


def _bangun(d, items, skel, resep, nomor=1):
    from app.services import buatversi

    job = buatversi.Pekerjaan(d, nomor, items, {}, resep, PETA,
                              kunci=f"t{nomor}", jenis="kerangka", skeleton=skel)
    r = job.jalankan()
    return buatversi.dir_versi(d, nomor), r


# Resep yang HANYA menyalakan flip: semua transform lain mati, jadi tiap
# salinan hanya bisa berbeda karena dicermin. Ini juga yang memastikan resep
# flip-saja tetap menghasilkan salinan -- bangun_pipeline_pose melewati flip,
# jadi Compose-nya kosong (None) dan dulu tak ada satu berkas pun ditulis.
def _resep_flip_saja(par_flip, per=2):
    from app.services import olah as _o

    aug = {k: {"aktif": False} for k, _s, _b in _o.AUG_V14}
    aug["flip_h"] = par_flip
    return {"pra": {"resize": {"aktif": False}}, "aug": aug,
            "volume": {"per_gambar": per}, "warna": {"mode": "bentuk"}}


def _tercermin(dirv, asli):
    """Berapa gambar aug di train yang isinya cermin kiri-kanan dari aslinya."""
    import cv2

    n = 0
    for p in sorted((dirv / "train" / "images").glob("*_aug*.jpg")):
        out = cv2.imread(str(p)).astype(np.int16)
        lurus = float(np.mean(np.abs(out - asli)))
        cermin = float(np.mean(np.abs(out - asli[:, ::-1])))
        n += int(cermin < lurus)
    return n


# Nama berkas PENUH: perkirakan() hanya mengenal it["img"].name, sedangkan
# build menerima nama maupun stem. Dengan stem, kedua gambar jatuh ke train di
# perkiraan dan angkanya tak lagi bisa dibandingkan dengan hasil build.
PETA = {"img0.jpg": "train", "img1.jpg": "valid"}

SKEL_PASANGAN = {"kelas": "court", "titik": ["kiri", "kanan"],
                 "edge": [[0, 1]], "flip_idx": [1, 0], "tata": []}


def test_build_pose_mencerminkan_saat_flip_nyala(tmp_path):
    d, items, asli = _projek_pose(tmp_path)
    dirv, _ = _bangun(d, items, SKEL_PASANGAN,
                      _resep_flip_saja({"aktif": True, "p": 1.0}))
    aug = sorted((dirv / "train" / "images").glob("*_aug*.jpg"))
    assert len(aug) == 2, [p.name for p in aug]      # resep flip-saja TETAP jalan
    assert _tercermin(dirv, asli.astype(np.int16)) == 2
    # Nomor titik ikut tertukar: slot "kiri" tetap di sebelah kiri gambar.
    baris = (dirv / "train" / "labels" / f"{aug[0].stem}.txt").read_text().split()
    x_kiri, x_kanan = float(baris[5]), float(baris[8])
    assert x_kiri < x_kanan, (x_kiri, x_kanan)


def test_build_pose_tidak_mencerminkan_saat_flip_dimatikan(tmp_path):
    d, items, _ = _projek_pose(tmp_path)
    dirv, _ = _bangun(d, items, SKEL_PASANGAN,
                      _resep_flip_saja({"aktif": False}))
    assert list((dirv / "train" / "images").glob("*_aug*.jpg")) == []


def test_build_pose_tidak_mencerminkan_tanpa_pasangan_cermin(tmp_path):
    """Templat tanpa flip_idx: gambar TIDAK boleh tercermin, karena nomor
    titiknya tak punya padanan untuk ditukar."""
    d, items, _ = _projek_pose(tmp_path)
    skel = {**SKEL_PASANGAN, "flip_idx": []}
    dirv, _ = _bangun(d, items, skel, _resep_flip_saja({"aktif": True, "p": 1.0}))
    assert list((dirv / "train" / "images").glob("*_aug*.jpg")) == []


def test_salinan_per_gambar_pose_sama_dengan_perkiraan(tmp_path):
    """3 salinan = 3 berkas aug, dan perkiraan di form menyebut angka yang sama.
    Dulu `range(per - 1)`: 3 menghasilkan 2, sementara form menjanjikan 3."""
    from app.services import buatversi

    d, items, _ = _projek_pose(tmp_path)
    resep = _resep_flip_saja({"aktif": True, "p": 1.0}, per=3)
    dirv, r = _bangun(d, items, SKEL_PASANGAN, resep)
    assert len(list((dirv / "train" / "images").glob("*_aug*.jpg"))) == 3
    assert r["n"] == 5                                # 1 asli train + 3 aug + 1 valid
    e = buatversi.perkirakan(items, {}, resep, PETA, True)
    assert e["n"] == r["n"], (e["n"], r["n"], e["rincian"])


def test_perkiraan_pose_tak_menghitung_fase_lanjutan(tmp_path):
    """Jalur pose tak menjalankan crop/zoom, seimbangkan ukuran/kelas, maupun
    porsi negatif. Perkiraan yang menjumlahkannya menjanjikan gambar yang tak
    pernah ditulis."""
    from app.services import buatversi

    d, items, _ = _projek_pose(tmp_path)
    resep = _resep_flip_saja({"aktif": True, "p": 1.0}, per=1)
    pose = buatversi.perkirakan(items, {}, resep, PETA, True)
    umum = buatversi.perkirakan(items, {}, resep, PETA, False)
    assert set(pose["rincian"]) == {"aug"}
    assert umum["n"] > pose["n"]
    assert set(umum["rincian"]) > {"aug"}


def test_wizard_memperingatkan_flip_tanpa_pasangan_cermin():
    """Flip yang menyala tetapi diam harus DIKATAKAN, bukan ditemukan sendiri
    setelah satu versi penuh dibangun."""
    from pathlib import Path

    js = Path("app/static/versi.js").read_text(encoding="utf-8")
    assert "wz-aug-flip-pose" in js, \
        "peringatan flip pose tanpa pasangan cermin hilang dari wizard"
    assert "flip_pasangan" in js, \
        "wizard tak lagi membaca flip_pasangan dari /api/versi/estimasi"
    rt = Path("app/routers/datasets.py").read_text(encoding="utf-8")
    assert '"flip_pasangan"' in rt, \
        "/api/versi/estimasi tak lagi mengirim flip_pasangan"


def test_readme_ekspor_pose_menyebut_pasangan_cermin():
    """ZIP pose dilatih orang DI LUAR aplikasi ini, tempat fliplr tak dijaga."""
    import zipfile, io
    from pathlib import Path as _P
    from app.services import export

    it = {"img": _P("a.jpg"), "W": 64, "H": 64, "shapes": [
        {"label": "kiri", "type": "point", "group_id": 0, "flags": {"v": 2},
         "pts": np.array([[10, 20]], np.float32)},
        {"label": "kanan", "type": "point", "group_id": 0, "flags": {"v": 2},
         "pts": np.array([[50, 20]], np.float32)}]}
    tpl = {"kelas": "court", "titik": ["kiri", "kanan"]}

    def _readme(flip):
        z = export.zip_yolo_pose([it], "ds", {**tpl, "flip_idx": flip},
                                 sertakan_gambar=False)
        with zipfile.ZipFile(io.BytesIO(z)) as f:
            return f.read("README.txt").decode()

    kosong = _readme([])
    assert "fliplr=0" in kosong, kosong
    assert "fliplr=0" not in _readme([1, 0])


def test_titik_di_luar_bingkai_jadi_absen_di_kedua_jalur():
    """Build versi dan ekspor ZIP harus sepakat: titik di luar foto = absen,
    bukan ditempel ke tepi (build) dan bukan ditulis negatif (ekspor)."""
    from pathlib import Path as _P
    from app.services import buatversi, export

    pt = lambda nm, x, y: {"label": nm, "type": "point", "group_id": 0,
                           "flags": {"v": 2},
                           "pts": np.array([[x, y]], np.float32)}
    it = {"img": _P("a.jpg"), "W": 64, "H": 64,
          "shapes": [pt("kiri", 10, 20), pt("kanan", -8, 20)]}   # kanan di LUAR
    tpl = {"kelas": "court", "titik": ["kiri", "kanan"], "flip_idx": [1, 0]}

    baris, = export.baris_yolo_pose(it, tpl)
    bagian = baris.split()
    assert bagian[5:8] == ["0.156250", "0.312500", "2"]
    assert bagian[8:11] == ["0.000000", "0.000000", "0"], bagian[8:11]

    job = buatversi.Pekerjaan.__new__(buatversi.Pekerjaan)
    job.skeleton = tpl
    inst, = job._item_ke_pose(it)
    assert inst["kp"][1] == (0.0, 0.0, 0), inst["kp"]
    assert inst["kp"][0][2] == 2
