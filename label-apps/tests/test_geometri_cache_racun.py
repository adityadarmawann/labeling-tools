"""
Cache pindai tak boleh pernah menyimpan `pts: None`, dan tak boleh
memasangnya kembali kalau terlanjur ada.

KEJADIANNYA DI PRODUKSI. Perbaikan sebelumnya menutup `KeyError: 'pts'`:
bentuk yang datang dari cache ramping tak punya kunci `pts`, dan jalur kanvas
maupun thumbnail kini menjamin geometrinya lebih dulu. Preview di kisi dataset
TETAP kosong, dan galatnya berganti rupa:

    TypeError: unsupported operand type(s) for *: 'NoneType' and 'float'
    app/services/render.py:271  pts = np.round(s["pts"] * sc).astype(np.int32)

Kuncinya ada; isinya None. Penjagaan "kuncinya ada" karena itu menyatakan
bentuk seperti itu sudah beres, lalu melepasnya ke penggambar.

DARI MANA None-NYA. `load()` punya jalur rekonsiliasi: folder berubah ->
pindai ulang dengan PETA dari cache, supaya gambar yang tak berubah dipakai
ulang dan hanya yang berubah dibaca ulang. Item cache itu RAMPING -- tanpa
geometri. Jalur itu menandai hasilnya `geo_ada = True` ("hasil pindai selalu
bergeometri"), dan dari sanalah kesalahannya menyebar:

  1. `geo_dimuat` jadi True, jadi tak ada yang akan mengisi geometrinya;
  2. cache berikutnya ditulis DARI daftar campuran itu, dan `_lepas_geometri`
     memakai `s.get(k)` -> `pts: None` ikut tersimpan;
  3. buka berikutnya memasang None itu kembali sebagai kalau ia titik sah.

Jadi tetap, bukan balapan waktu. Terukur pada cache produksi: dari 13 berkas,
dua di antaranya 99,8% dan 100% bentuknya ber-`pts` None (19.873 dari 19.904,
dan 33.751 dari 33.754).
"""
from __future__ import annotations

import re
from pathlib import Path

import cv2
import numpy as np

from app import session as S
from conftest import PW_PAUL, masuk

AKAR = Path(__file__).resolve().parents[1]

BENTUK = [
    {"label": "botol", "shape_type": "polygon",
     "points": [[5, 5], [50, 5], [50, 60]]},
    {"label": "kaleng", "shape_type": "rectangle",
     "points": [[60, 5], [110, 60]]},
]


def _bentuk_lengkap(n: int) -> dict:
    titik = [[float(n + i), float(n * 2 + i)] for i in range(4)]
    return {"label": "botol", "type": "polygon", "idx": n,
            "group_id": None, "flags": {},
            "pts": np.array(titik, np.float32), "pts_asli": titik}


def _item_lengkap(n: int, jml=2) -> dict:
    return {"rp": f"images/g{n}.jpg", "W": 100, "H": 80, "issues": [],
            "perlu_dicek": False,
            "shapes": [_bentuk_lengkap(n * 10 + k) for k in range(jml)]}


def _projek(tmp: Path, n=3, W=120, H=100) -> Path:
    """Projek kecil berisi n gambar berlabel."""
    import json
    d = tmp / "racun"
    d.mkdir(parents=True, exist_ok=True)
    for i in range(n):
        ip = d / f"uji{i}.jpg"
        cv2.imwrite(str(ip), np.full((H, W, 3), 60, np.uint8))
        ip.with_suffix(".json").write_text(json.dumps({
            "version": "0.4.36", "flags": {}, "shapes": BENTUK,
            "imagePath": ip.name, "imageData": None,
            "imageHeight": H, "imageWidth": W,
        }))
    return d


def _sesi_klien(klien):
    from app.security import COOKIE_NAME
    from app.session import store
    sid = klien.cookies.get(COOKIE_NAME)
    ak = store.akun(sid)
    assert ak is not None, "klien belum masuk"
    return store.tampilan(sid, ak.kunci_ds(None))


# ------------------------------------------------------- pemeriksa kelengkapan

def test_geometri_lengkap_melihat_isi_bukan_kunci():
    utuh = [_item_lengkap(1), _item_lengkap(2)]
    assert S._geometri_lengkap(utuh) is True

    # Persis bentuk racunnya: kuncinya ADA, isinya None.
    racun = [_item_lengkap(1), _item_lengkap(2)]
    racun[1]["shapes"][0]["pts"] = None
    assert S._geometri_lengkap(racun) is False, (
        "kunci `pts` yang berisi None dianggap lengkap -- itulah penjagaan "
        "yang melepaskan None ke render.py:271")

    # Kunci hilang sama sekali (cache ramping) juga belum lengkap.
    hilang = [_item_lengkap(1)]
    del hilang[0]["shapes"][0]["pts"]
    assert S._geometri_lengkap(hilang) is False


def test_gambar_tanpa_bentuk_tetap_dihitung_lengkap():
    """Sampel negatif (label kosong) itu DISENGAJA ada. Kalau ia dihitung
    'tak lengkap', projek yang berisi negatif tak akan pernah punya cache
    geometri, dan tiap ekspor membaca ulang puluhan ribu berkas percuma."""
    assert S._geometri_lengkap([_item_lengkap(1, jml=0)]) is True
    assert S._geometri_lengkap([{"rp": "a.jpg"}]) is True


# ------------------------------------------------------------- menolak racunnya

def test_pasang_geometri_menolak_nilai_none():
    """Cache v4 yang terlanjur beracun harus DITOLAK seluruhnya.

    Menolak berarti `geo_dimuat` tetap False dan geometrinya dibaca ulang dari
    berkas anotasi -- lambat, tetapi benar. Memasangnya berarti mengubah
    keadaan yang masih bisa diperbaiki jadi kerusakan yang tampak sah.
    """
    items = [_item_lengkap(1), _item_lengkap(2)]
    ramping, geo = S._lepas_geometri(items)
    assert S._pasang_geometri(ramping, geo) is True, "prasyarat: yang utuh lolos"

    ramping2, geo2 = S._lepas_geometri(items)
    geo2[1][0] = [None, None]
    assert S._pasang_geometri(ramping2, geo2) is False, (
        "geometri berisi None dipasang -- itu persis yang membuat setiap buka "
        "projek memasang kembali kerusakan yang sama")
    # Dan tak satu pun bentuk ikut tercemar oleh percobaan yang ditolak itu.
    for it in ramping2:
        for s in it["shapes"]:
            assert s.get("pts") is None or isinstance(s["pts"], np.ndarray)


def test_cache_tak_menulis_geometri_separuh(tmp_path, monkeypatch):
    """Daftar campuran -> berkasnya mengaku tak punya geometri sama sekali."""
    from app.config import Settings
    monkeypatch.setattr(S, "_CACHE_PINDAI_MIN", 0)
    st = Settings(datasets_root=str(tmp_path), uploads_root=str(tmp_path / "u"),
                  users_file=str(tmp_path / "users.json"),
                  thumb_root=str(tmp_path / "t"))
    src = tmp_path / "projek"

    items = [_item_lengkap(i) for i in range(4)]
    # Satu item dipakai ulang dari cache ramping: tanpa geometri.
    for s in items[2]["shapes"]:
        s.pop("pts", None)
        s.pop("pts_asli", None)

    S.tulis_cache_pindai(st, src, items, {0: "botol"}, sigs={})
    assert S._berkas_cache_pindai(st, src).exists(), \
        "prasyarat: cachenya memang ditulis"

    sasaran = [_item_lengkap(i) for i in range(4)]
    for it in sasaran:
        for s in it["shapes"]:
            s.pop("pts", None)
            s.pop("pts_asli", None)
    assert S.muat_geometri_pindai(st, src, sasaran) is False, (
        "cache menyerahkan geometri separuh; pemanggilnya lalu mengira "
        "geometrinya sudah terpasang")
    assert S._geometri_lengkap(sasaran) is False
    for it in sasaran:
        for s in it["shapes"]:
            assert "pts" not in s, "None bocor ke bentuk yang sasaran"


def test_cache_utuh_tetap_dipakai(tmp_path, monkeypatch):
    """Perbaikannya tidak boleh mematikan jalur cepatnya."""
    from app.config import Settings
    monkeypatch.setattr(S, "_CACHE_PINDAI_MIN", 0)
    st = Settings(datasets_root=str(tmp_path), uploads_root=str(tmp_path / "u"),
                  users_file=str(tmp_path / "users.json"),
                  thumb_root=str(tmp_path / "t"))
    src = tmp_path / "projek"
    items = [_item_lengkap(i) for i in range(4)]
    S.tulis_cache_pindai(st, src, items, {0: "botol"}, sigs={})

    ramping, _ = S._lepas_geometri(items)
    assert S.muat_geometri_pindai(st, src, ramping) is True
    assert S._geometri_lengkap(ramping) is True
    assert np.array_equal(np.asarray(ramping[1]["shapes"][0]["pts"]),
                          np.asarray(items[1]["shapes"][0]["pts"]))


# ------------------------------------------------- penjagaan di sisi pemakainya

def test_pastikan_geometri_item_memulihkan_pts_yang_bernilai_none(
        klien, lingkungan):
    """Penjagaan sebelumnya memakai `"pts" not in s` dan lolos begitu saja."""
    d = _projek(lingkungan["roots"], n=1)
    masuk(klien, "paul", PW_PAUL)
    klien.post(f"/setsrc?path={d}")

    sess = _sesi_klien(klien)
    it = sess.items[0]
    for s in it["shapes"]:
        s["pts"] = None
        s["pts_asli"] = None

    sess.pastikan_geometri_item(it)
    for s in it["shapes"]:
        assert s.get("pts") is not None, (
            "bentuk ber-pts None dibiarkan lewat -- render.py lalu "
            "mengalikan None dengan skala")
        assert len(s["pts"]) >= 2


def test_thumbnail_tidak_500_saat_pts_bernilai_none(klien, lingkungan):
    """Gejala yang dilihat orang: kisi tab Dataset kosong, kotak abu-abu saja.

    784 dari galatnya datang dari jalur ini, bukan dari kanvas.
    """
    d = _projek(lingkungan["roots"], n=1)
    masuk(klien, "paul", PW_PAUL)
    klien.post(f"/setsrc?path={d}")

    sess = _sesi_klien(klien)
    it = sess.items[0]
    for s in it["shapes"]:
        s["pts"] = None
        s["pts_asli"] = None

    from app.services import scanner
    r = klien.get("/thumb", params={"path": scanner.rp(it), "side": 160})
    assert r.status_code == 200, (
        f"preview kisi gagal dibuat: {r.status_code} {r.text[:200]}")
    assert r.headers["content-type"] == "image/jpeg"
    assert len(r.content) > 200, "thumbnail kosong"


# -------------------------------------------------------- jalur rekonsiliasinya

def test_pindai_ulang_dengan_peta_cache_tetap_bergeometri(klien, lingkungan,
                                                          monkeypatch):
    """Jalur yang sebenarnya merusak: buka projek -> ada yang berubah -> pindai
    ulang dengan peta dari cache ramping.

    Diuji lewat `load()` sungguhan, bukan dengan memanggil bagian-bagiannya
    satu-satu, karena yang salah dulu justru sambungan antarbagiannya.
    """
    monkeypatch.setattr(S, "_CACHE_PINDAI_MIN", 0)   # projek uji memang kecil
    d = _projek(lingkungan["roots"], n=3)
    masuk(klien, "paul", PW_PAUL)
    klien.post(f"/setsrc?path={d}")

    sess = _sesi_klien(klien)
    st, src = sess.settings, sess.src

    # Cache ramping seperti yang ditulis jalur pindai pertama.
    S.tulis_cache_pindai(st, src, sess.items, sess.names, sigs=sess._p.sigs)
    assert S._berkas_cache_pindai(st, src).exists()

    # Projeknya berubah (satu gambar baru) -> jalur rekonsiliasi, DAN sesinya
    # dingin supaya petanya datang dari cache, bukan dari memori.
    import json
    ip = d / "baru.jpg"
    cv2.imwrite(str(ip), np.full((100, 120, 3), 90, np.uint8))
    ip.with_suffix(".json").write_text(json.dumps({
        "version": "0.4.36", "flags": {}, "shapes": BENTUK,
        "imagePath": ip.name, "imageData": None,
        "imageHeight": 100, "imageWidth": 120,
    }))
    p = S.pindai_bersama(src)
    p.items, p.sigs, p._by_path = [], {}, {}
    monkeypatch.setattr(S.Session, "_isi_geometri_di_latar", lambda self: None)

    items = sess.load(str(d))
    assert len(items) == 4, "prasyarat: gambar barunya terbaca"
    assert S._geometri_lengkap(items) is True, (
        "item yang dipakai ulang dari peta cache masuk tanpa geometri; "
        "utas latar sengaja dimatikan, jadi tak ada yang akan menambalnya")

    # Dan cache yang ditulis dari daftar itu tidak menularkan None ke siapa pun.
    S.tulis_cache_pindai(st, src, items, sess.names, sigs=sess._p.sigs)
    sasaran, _ = S._lepas_geometri(items)
    assert S.muat_geometri_pindai(st, src, sasaran) is True
    assert S._geometri_lengkap(sasaran) is True


# ------------------------------------------------------------------- ratchet

def test_geo_ada_tidak_lagi_diterka():
    """`geo_ada = True` di jalur rekonsiliasi adalah seluruh sebabnya."""
    teks = (AKAR / "app" / "session.py").read_text(encoding="utf-8")
    teks = re.sub(r'""".*?"""', "", teks, flags=re.S)
    teks = re.sub(r"#.*", "", teks)
    assert not re.search(r"^\s*geo_ada\s*=\s*True\s*$", teks, re.M), (
        "geo_ada kembali ditetapkan True tanpa diperiksa; itu menandai "
        "daftar campuran sebagai bergeometri dan meracuni cache berikutnya")
    assert "_geometri_lengkap(items)" in teks, \
        "kelengkapan geometri tak lagi diperiksa di load()"


def test_versi_cache_dinaikkan_supaya_berkas_beracun_dibuang():
    """Berkas v4 di server masih memuat `pts: None`. Selama namanya masih
    dibaca, tiap buka projek memasangnya kembali."""
    assert S._CACHE_PINDAI_VER >= 5


# ------------------------------------- tiap pintu ke kanvas, bukan cuma satu

def test_api_label_data_tidak_500_saat_pts_bernilai_none(klien, lingkungan):
    """Jalur panah kiri/kanan di kanvas, dan ia TERLEWAT di perbaikan pertama.

    Dari log prod: `AttributeError: 'NoneType' object has no attribute
    'tolist'` di annotate.py:175, lewat `/label` maupun `/api/label-data`.
    Yang pertama sudah dijaga; yang kedua justru lebih sering dipanggil, sebab
    setiap pindah gambar memakai jalur ini dan bukan memuat ulang halaman.
    """
    d = _projek(lingkungan["roots"], n=2)
    masuk(klien, "paul", PW_PAUL)
    klien.post(f"/setsrc?path={d}")

    sess = _sesi_klien(klien)
    for it in sess.items:
        for s in it["shapes"]:
            s["pts"] = None
            s["pts_asli"] = None

    from app.services import scanner
    r = klien.get("/api/label-data",
                  params={"path": scanner.rp(sess.items[1])})
    assert r.status_code == 200, (
        f"pindah gambar di kanvas gagal: {r.status_code} {r.text[:200]}")
    d = r.json()
    assert d.get("ok") is True, d
    titik = [b["points"] for b in d["shapes"]]
    assert titik and all(t for t in titik), \
        "bentuknya sampai tanpa titik; anotasi orang hilang dari kanvas"
    assert [[5.0, 5.0], [50.0, 5.0], [50.0, 60.0]] in titik


def test_tiap_pemanggil_bentuk_untuk_kanvas_menjamin_geometri():
    """Ratchet. Dua kali berturut-turut perbaikannya menutup satu pintu dan
    meninggalkan pintu lain terbuka: pertama thumbnail yang terlewat, lalu
    `/api/label-data`. Yang dijaga di sini bukan satu pintu, melainkan
    aturannya: fungsi yang memanggil `bentuk_untuk_kanvas` HARUS menjamin
    geometrinya lebih dulu, siapa pun yang menambahnya nanti.
    """
    import ast
    berkas = AKAR / "app" / "routers" / "annotate.py"
    pohon = ast.parse(berkas.read_text(encoding="utf-8"))

    def nama_panggilan(simpul):
        out = set()
        for n in ast.walk(simpul):
            if isinstance(n, ast.Name):
                out.add(n.id)
            elif isinstance(n, ast.Attribute):
                out.add(n.attr)
        return out

    diperiksa = 0
    for f in ast.walk(pohon):
        if not isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if f.name == "bentuk_untuk_kanvas":
            continue
        nama = nama_panggilan(f)
        if "bentuk_untuk_kanvas" not in nama:
            continue
        diperiksa += 1
        assert "pastikan_geometri_item" in nama or "pastikan_geometri" in nama, (
            f"{f.name}() (baris {f.lineno}) menggambar kanvas tanpa menjamin "
            "geometrinya lebih dulu; bentuk dari cache ramping akan sampai ke "
            "bentuk_untuk_kanvas tanpa titik")
    assert diperiksa >= 2, (
        f"hanya {diperiksa} pemanggil bentuk_untuk_kanvas yang ketemu; "
        "ratchet-nya berhenti mengawasi apa pun")


def test_rekonsiliasi_dari_memori_ramping_tak_kehilangan_geometri(
        klien, lingkungan, monkeypatch):
    """Celah terakhir: projek dibuka lewat JALUR CEPAT, lalu isinya berubah.

    Jalur cepat memberi item ramping dan `geo_dimuat` False; geometrinya diisi
    utas latar beberapa detik kemudian. Kalau ada yang menyimpan sebuah gambar
    sebelum utas itu selesai, rekonsiliasi memakai ulang item ramping dari
    MEMORI, dan cache yang ditulis sesudahnya kehilangan geometrinya.

    Sesudah perbaikan, kehilangan itu tak merusak data (cachenya mengaku tak
    punya geometri, bukan menyimpan None), tetapi ia memelihara dirinya
    sendiri: tiap ekspor dan pembuatan versi lalu membaca ulang satu berkas
    per gambar, berulang, sampai ada yang memindai penuh.
    """
    monkeypatch.setattr(S, "_CACHE_PINDAI_MIN", 0)
    d = _projek(lingkungan["roots"], n=3)
    masuk(klien, "paul", PW_PAUL)
    klien.post(f"/setsrc?path={d}")

    sess = _sesi_klien(klien)
    st, src = sess.settings, sess.src
    S.tulis_cache_pindai(st, src, sess.items, sess.names, sigs=sess._p.sigs)

    # Keadaan persis sesudah jalur cepat: item memori RAMPING, geo_dimuat
    # False, dan utas latar sengaja dimatikan supaya ia tak menolong.
    monkeypatch.setattr(S.Session, "_isi_geometri_di_latar", lambda self: None)
    ramping, _ = S._lepas_geometri(sess._p.items)
    for it, r in zip(sess._p.items, ramping):
        it["shapes"] = r["shapes"]
    sess._p.geo_dimuat = False
    assert S._geometri_lengkap(sess._p.items) is False, "prasyarat"

    # Satu gambar berubah di disk -> rekonsiliasi dengan peta DARI MEMORI.
    import json
    ip = d / "uji0.jpg"
    ip.with_suffix(".json").write_text(json.dumps({
        "version": "0.4.36", "flags": {},
        "shapes": BENTUK + [{"label": "botol", "shape_type": "rectangle",
                             "points": [[1, 1], [20, 20]]}],
        "imagePath": ip.name, "imageData": None,
        "imageHeight": 100, "imageWidth": 120,
    }))
    sess._sidik = None                       # paksa jalur pindai ulang
    items = sess.load(str(d))

    assert S._geometri_lengkap(items) is True, (
        "item yang dipakai ulang dari memori ramping masuk tanpa geometri; "
        "cache berikutnya ditulis tanpa geometri, dan projek itu membaca "
        "ulang satu berkas per gambar selamanya")

    S.tulis_cache_pindai(st, src, items, sess.names, sigs=sess._p.sigs)
    sasaran, _ = S._lepas_geometri(items)
    assert S.muat_geometri_pindai(st, src, sasaran) is True, \
        "cache tetap ditulis tanpa geometri; jalur cepatnya hilang permanen"
