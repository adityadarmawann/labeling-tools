"""
Uji inti augmentasi pose (Langkah 5a) — di CPU, TANPA training.

Yang dijaga: keypoint ikut ter-transform; horizontal flip memakai flip_idx
(tukar identitas kiri-kanan + cermin x); titik yang keluar bingkai jadi absen;
dan penulisan label YOLO-pose dari instance ter-aug.
"""
from __future__ import annotations

import cv2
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


# ======================== titik yang mendarat di tambalan tanpa foto
#
# Satu transform geometri saja TAK PERNAH bisa menaruh titik di atas isian:
# piksel di posisi akhir sebuah titik selalu berasal dari piksel asalnya.
# Terukur 0 dari 21.651 (Rotate sendiri) dan 0 dari 19.665 (Affine sendiri).
#
# DUA yang disusun bisa. remove_invisible=False menahan titik yang terdorong
# keluar bingkai tetap hidup, lalu transform berikutnya menariknya masuk lagi,
# sementara isi gambar yang dulu bersamanya sudah terpotong batas kanvas.
# Terukur 873 dari 19.238 (4,54%) untuk Rotate lalu Affine, dan pada versi 1
# court-badminton yang sudah dibangun 103 dari 8.725 titik v>0 di berkas _aug
# (1,18%; gambar aslinya 0 dari 10.048).

ISIAN_UJI = (0, 0, 0)          # hitam: gambar ujinya sengaja tak punya hitam


def _foto_tanpa_hitam(sisi=160):
    """Gambar 'berisi foto' yang tak memuat satu piksel hitam pun, supaya
    'piksel hitam' = tambalan, tanpa perlu menebak warna isian projek."""
    r = np.random.default_rng(3)
    return r.integers(40, 256, (sisi, sisi, 3), dtype=np.uint8)


def _susun(urut):
    import albumentations as A

    return A.Compose(urut, keypoint_params=A.KeypointParams(
        format="xy", label_fields=["kp_label"], remove_invisible=False))


def _pipa_bawaan():
    """Geometri BAWAAN aplikasi (AUG_V14: rotasi 25, affine skala 0,72-1,10
    geser 0,25), dipaksa p=1. Inilah yang benar-benar dipakai projek pose, dan
    yang paling kuat memunculkan bugnya: 428 dari 7.750 titik (5,5%) tanpa
    masker, di 160x160 dengan 200 gambar."""
    import albumentations as A

    return _susun([
        A.Rotate(limit=25, p=1.0, border_mode=cv2.BORDER_CONSTANT, fill=ISIAN_UJI),
        A.Affine(scale=(0.72, 1.10),
                 translate_percent={"x": (-0.25, 0.25), "y": (-0.25, 0.25)},
                 rotate=0, shear=0, p=1.0,
                 border_mode=cv2.BORDER_CONSTANT, fill=ISIAN_UJI),
    ])


def _pipa_laporan(sisi):
    """Resep yang diminta laporan: rotasi 7, geser 0,08, zoom 0,8-1,25,
    shear 5, crop 0,7, semuanya p=1. Jauh lebih lembut daripada bawaan
    aplikasi, dan ia hanya memunculkan bugnya pada SKALA yang disebut laporan:
    42 dari 29.837 titik (0,14%) di 256x256 dengan 400 gambar, tetapi 0 dari
    5.979 di 160x160 dengan 200 gambar. Karena itu ukuran dan jumlahnya tak
    boleh dikecilkan di sini -- mengecilkannya membuat ujinya lulus tanpa
    menguji apa pun."""
    import albumentations as A

    return _susun([
        A.Rotate(limit=7, p=1.0, border_mode=cv2.BORDER_CONSTANT, fill=ISIAN_UJI),
        A.Affine(scale=(0.8, 1.25),
                 translate_percent={"x": (-0.08, 0.08), "y": (-0.08, 0.08)},
                 rotate=0, shear=0, p=1.0,
                 border_mode=cv2.BORDER_CONSTANT, fill=ISIAN_UJI),
        A.Affine(shear={"x": (-5, 5), "y": (-5, 5)}, p=1.0,
                 border_mode=cv2.BORDER_CONSTANT, fill=ISIAN_UJI),
        A.RandomResizedCrop(size=(sisi, sisi), scale=(0.7, 0.7),
                            ratio=(0.9, 1.1), p=1.0),
    ])


def _kisi(sisi=160, langkah=24):
    return [(x / sisi, y / sisi, 2)
            for y in range(8, sisi, langkah) for x in range(8, sisi, langkah)]


def _hitam(img_bgr, xn, yn):
    """Piksel di titik ternormalkan itu tambalan hitam polos?"""
    h, w = img_bgr.shape[:2]
    x, y = int(round(xn * (w - 1))), int(round(yn * (h - 1)))
    pot = img_bgr[max(0, y - 1):y + 2, max(0, x - 1):x + 2]
    return bool(pot.size and pot.max() <= 8)


def _hitung_di_tambalan(pipa, sisi, n, pakai_masker):
    """(titik v>0 di tambalan, titik v>0 seluruhnya) untuk n gambar.

    `pakai_masker=False` memanggil albumentations LANGSUNG, tanpa masker --
    yaitu persis perilaku sebelum perbaikan. Itu yang membuat tiap uji di
    bawah membawa penjaganya sendiri: kalau resepnya tak lagi memunculkan
    bugnya, assert-nya gagal alih-alih lulus diam-diam."""
    import random

    rgb = _foto_tanpa_hitam(sisi)
    img = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    kisi = _kisi(sisi)
    inst = {"kelas": 0, "kp": kisi}
    kena = hidup = 0
    for s in range(n):
        random.seed(s)
        np.random.seed(s)
        if pakai_masker:
            hasil = olah.augmentasi_pose_sekali(img, [inst], pipa, None, 0.0,
                                                np.random.default_rng(s))
            if hasil is None:
                continue
            out, binst = hasil
            for (x, y, v) in binst[0]["kp"]:
                if v == 0:
                    continue
                hidup += 1
                kena += int(_hitam(out, x, y))
        else:
            h = pipa(image=rgb,
                     keypoints=[(x * sisi, y * sisi) for x, y, _ in kisi],
                     kp_label=list(range(len(kisi))))
            out = cv2.cvtColor(h["image"], cv2.COLOR_RGB2BGR)
            ah, aw = out.shape[:2]
            for (x, y) in h["keypoints"]:
                if 0 <= x <= aw - 1 and 0 <= y <= ah - 1:
                    hidup += 1
                    kena += int(_hitam(out, x / (aw - 1), y / (ah - 1)))
    return kena, hidup


def test_titik_di_tambalan_jadi_absen():
    """Geometri bawaan aplikasi, yang benar-benar dipakai projek pose."""
    sebelum, _ = _hitung_di_tambalan(_pipa_bawaan(), 160, 200, False)
    assert sebelum > 0, ("resep ini tak lagi memunculkan titik di tambalan; "
                         "ujinya jadi hampa, bukan lulus")
    kena, hidup = _hitung_di_tambalan(_pipa_bawaan(), 160, 200, True)
    assert hidup > 1000, f"uji jadi hampa, cuma {hidup} titik bertahan"
    assert kena == 0, f"{kena} dari {hidup} titik v>0 masih di tambalan"


def test_titik_di_tambalan_jadi_absen_resep_laporan():
    """Resep dan SKALA yang diminta laporan: 400 gambar 256x256, rotasi 7,
    geser 0,08, zoom 0,8-1,25, shear 5, crop 0,7, semuanya p=1."""
    sebelum, _ = _hitung_di_tambalan(_pipa_laporan(256), 256, 400, False)
    assert sebelum > 0, ("resep laporan tak lagi memunculkan titik di "
                         "tambalan pada skala ini; ujinya jadi hampa")
    kena, hidup = _hitung_di_tambalan(_pipa_laporan(256), 256, 400, True)
    assert hidup > 10000, f"uji jadi hampa, cuma {hidup} titik bertahan"
    assert kena == 0, f"{kena} dari {hidup} titik v>0 masih di tambalan"


def test_masker_tidak_menghapus_titik_yang_masih_di_atas_foto():
    """Warna, blur, dan derau tak menyentuh masker, jadi tak satu titik pun
    boleh hilang karenanya."""
    import random
    import albumentations as A

    sisi = 160
    img = cv2.cvtColor(_foto_tanpa_hitam(sisi), cv2.COLOR_RGB2BGR)
    kp = _kisi(sisi)
    inst = {"kelas": 0, "kp": kp}
    pipa = A.Compose([
        A.RandomBrightnessContrast(p=1.0),
        A.Blur(blur_limit=(3, 5), p=1.0),
        A.GaussNoise(std_range=(0.02, 0.04), p=1.0),
        A.HueSaturationValue(p=1.0),
    ], keypoint_params=A.KeypointParams(format="xy", label_fields=["kp_label"],
                                        remove_invisible=False))
    for s in range(20):
        random.seed(s)
        np.random.seed(s)
        _, binst = olah.augmentasi_pose_sekali(img, [inst], pipa, None, 0.0,
                                               np.random.default_rng(s))
        absen = [i for i, (_, _, v) in enumerate(binst[0]["kp"]) if v == 0]
        assert not absen, f"benih {s}: titik {absen} terhapus tanpa geometri"


def test_bawaan_albumentations_mengisi_masker_dengan_nol():
    """Perbaikan ini bersandar pada dua bawaan albumentations: tepi masker
    diisi 0 dan interpolasinya nearest. Kalau versi barunya mengubah salah
    satu, tambalan jadi bernilai 255 dan titiknya lolos lagi."""
    import inspect
    import albumentations as A

    for nama in ("Rotate", "Affine"):
        par = inspect.signature(getattr(A, nama).__init__).parameters
        assert par["fill_mask"].default == 0, nama
        assert par["mask_interpolation"].default == cv2.INTER_NEAREST, nama
    par = inspect.signature(A.RandomResizedCrop.__init__).parameters
    assert par["mask_interpolation"].default == cv2.INTER_NEAREST


def test_kotak_dihitung_ulang_dari_titik_yang_bertahan():
    """Instance hasil augmentasi tak membawa `box`, jadi kotaknya dihitung dari
    hull titik v>=1 -- yaitu hanya bagian yang masih ada fotonya."""
    inst = {"kelas": 0, "kp": [(0.10, 0.10, 2), (0.90, 0.90, 2),
                              (0.50, 0.50, 2)]}
    penuh = olah._baris_pose(inst, 3).split()
    sebagian = dict(inst)
    sebagian["kp"] = [(0.10, 0.10, 2), (0.0, 0.0, 0), (0.50, 0.50, 2)]
    kecil = olah._baris_pose(sebagian, 3).split()
    assert float(kecil[3]) < float(penuh[3])      # lebar menyusut
    assert float(kecil[4]) < float(penuh[4])      # tinggi menyusut
