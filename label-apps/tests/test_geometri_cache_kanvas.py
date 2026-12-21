"""
Kanvas harus tetap bisa dibuka walau geometri cache belum selesai diisi.

LATAR KEJADIANNYA. Commit "Buka projek: perbaiki cache yang tak pernah
tertulis, dan pisahkan geometri" membuat cache pindai TIDAK lagi menyimpan
`pts`/`pts_asli` di bagian yang dibongkar saat projek dibuka. Itu memang
mempercepat 27x, dan keputusan itu benar. Yang tidak ikut terpasang adalah
jaringnya: geometri diisi kembali oleh SATU utas latar, sementara orang yang
baru saja menekan "Perbaiki" sampai di halaman kanvas beberapa ratus milidetik
kemudian. Yang datang duluan mendapat bentuk tanpa titik, dan
`bentuk_untuk_kanvas` membaca `s["pts"]` tanpa penjagaan.

Akibatnya di produksi: 1.520 kali `KeyError: 'pts'` -> "Internal Server Error"
sejak deploy 18 Desember 2026, tepat di jalur yang paling sering dipakai.

Lebih buruk dari balapan waktunya: kalau `muat_geometri_pindai` GAGAL cocok,
`geo_dimuat` tetap False selamanya dan tak ada satu pun yang mencoba lagi,
sebab `pastikan_geometri()` -- yang docstring-nya menulis "WAJIB dipanggil" --
tidak punya pemanggil seorang pun di seluruh repo.

Tes di sini memakai `_lepas_geometri` PRODUKSI untuk membentuk keadaan
pasca-cache, bukan tiruan buatan tangan, supaya ia ikut berubah kalau bentuk
cache-nya berubah.
"""
from pathlib import Path

import cv2
import numpy as np
import pytest

from conftest import PW_PAUL, masuk

BENTUK = [
    {"label": "botol", "shape_type": "polygon",
     "points": [[5, 5], [50, 5], [50, 60]]},
    {"label": "kaleng", "shape_type": "rectangle",
     "points": [[60, 5], [110, 60]]},
]


def _projek(tmp: Path, W=120, H=100) -> tuple[Path, Path]:
    import json
    d = tmp / "geo"
    d.mkdir(parents=True, exist_ok=True)
    ip = d / "uji.jpg"
    cv2.imwrite(str(ip), np.full((H, W, 3), 60, np.uint8))
    ip.with_suffix(".json").write_text(json.dumps({
        "version": "0.4.36", "flags": {}, "shapes": BENTUK,
        "imagePath": ip.name, "imageData": None,
        "imageHeight": H, "imageWidth": W,
    }))
    return d, ip


def _sesi_klien(klien):
    """Sesi yang SAMA dengan yang dipakai permintaan klien ini."""
    from app.security import COOKIE_NAME
    from app.session import store
    sid = klien.cookies.get(COOKIE_NAME)
    ak = store.akun(sid)
    assert ak is not None, "klien belum masuk"
    return store.tampilan(sid, ak.kunci_ds(None))


def _jadikan_seperti_dari_cache(sess) -> int:
    """Bikin item sesi persis seperti baru dibongkar dari cache versi 4.

    Memakai `_lepas_geometri` produksi: kalau suatu hari cache menyimpan
    geometrinya lagi, fungsi ini tak lagi membuang apa pun dan tes ini
    berhenti menguji keadaan yang sudah tak ada -- bukan diam-diam lolos
    sambil menguji hal lain.
    """
    from app.session import _lepas_geometri
    ramping, _geo = _lepas_geometri(sess.items)
    n = 0
    for it, r in zip(sess.items, ramping):
        it["shapes"] = r["shapes"]
        n += len(r["shapes"])
    sess._p.geo_dimuat = False
    return n


# --------------------------------------------------------------- jalur halaman

def test_kanvas_tidak_500_saat_geometri_cache_belum_diisi(klien, lingkungan):
    """Inilah yang dilaporkan: klik Perbaiki -> Internal Server Error."""
    d, ip = _projek(lingkungan["roots"])
    masuk(klien, "paul", PW_PAUL)
    klien.post(f"/setsrc?path={d}")

    sess = _sesi_klien(klien)
    assert _jadikan_seperti_dari_cache(sess) == 2, \
        "prasyarat: dua bentuk kehilangan geometrinya"
    assert all("pts" not in s for s in sess.items[0]["shapes"])

    from app.services import scanner
    r = klien.get("/label", params={"path": scanner.rp(sess.items[0])})
    assert r.status_code == 200, (
        f"kanvas gagal dibuka saat geometri belum diisi: {r.status_code}")


def test_titik_yang_sampai_ke_kanvas_persis_isi_berkasnya(klien, lingkungan):
    """Bukan sekadar 200: titiknya harus benar, bukan kosong atau tertukar.

    Tanpa pemeriksaan ini, "perbaikan" yang sekadar melewati bentuk tanpa
    titik juga akan lolos -- dan diam-diam mengosongkan anotasi orang.
    """
    d, ip = _projek(lingkungan["roots"])
    masuk(klien, "paul", PW_PAUL)
    klien.post(f"/setsrc?path={d}")

    sess = _sesi_klien(klien)
    _jadikan_seperti_dari_cache(sess)

    from app.routers import annotate
    it = sess.items[0]
    sess.pastikan_geometri_item(it)
    kanvas = annotate.bentuk_untuk_kanvas(
        it, annotate.baca_mentah(ip.with_suffix(".json")))

    oleh = {b["label"]: b for b in kanvas}
    assert oleh["botol"]["points"] == [[5.0, 5.0], [50.0, 5.0], [50.0, 60.0]]
    # Rectangle tetap 2 titik: dimekarkan jadi 4 lalu disimpan begitu, berkasnya
    # tak bisa dibuka lagi di AnyLabeling.
    assert oleh["kaleng"]["points"] == [[60.0, 5.0], [110.0, 60.0]]
    assert oleh["kaleng"]["shape_type"] == "rectangle"


# ------------------------------------------------------- jaminan per satu item

def test_pastikan_geometri_item_memulihkan_pts_dan_pts_asli(klien, lingkungan):
    d, ip = _projek(lingkungan["roots"])
    masuk(klien, "paul", PW_PAUL)
    klien.post(f"/setsrc?path={d}")

    sess = _sesi_klien(klien)
    _jadikan_seperti_dari_cache(sess)
    it = sess.items[0]

    sess.pastikan_geometri_item(it)
    for s in it["shapes"]:
        assert "pts" in s and "pts_asli" in s
        assert len(s["pts"]) >= 2


def test_pastikan_geometri_item_tak_membaca_disk_kalau_sudah_lengkap(
        klien, lingkungan, monkeypatch):
    """Dipanggil di SETIAP buka kanvas, jadi jalur normalnya harus nol baca.

    Kalau ia membaca ulang berkas tiap kali, halaman kanvas kehilangan
    kecepatan yang justru jadi alasan geometri dipisahkan dari cache.
    """
    d, ip = _projek(lingkungan["roots"])
    masuk(klien, "paul", PW_PAUL)
    klien.post(f"/setsrc?path={d}")

    sess = _sesi_klien(klien)
    it = sess.items[0]
    assert all("pts" in s for s in it["shapes"]), "prasyarat: sudah lengkap"

    dipanggil = {"n": 0}
    asli = type(sess).muat_ulang_item

    def dihitung(self, item):
        dipanggil["n"] += 1
        return asli(self, item)

    monkeypatch.setattr(type(sess), "muat_ulang_item", dihitung)
    sess.pastikan_geometri_item(it)
    assert dipanggil["n"] == 0


def test_item_tanpa_bentuk_sama_sekali_aman(klien, lingkungan):
    """Gambar tanpa anotasi itu SENGAJA ada (sampel negatif). Jangan sampai
    jaminan ini membacanya ulang dari disk tiap kali dibuka."""
    d, ip = _projek(lingkungan["roots"])
    masuk(klien, "paul", PW_PAUL)
    klien.post(f"/setsrc?path={d}")

    sess = _sesi_klien(klien)
    it = sess.items[0]
    it["shapes"] = []
    sess.pastikan_geometri_item(it)          # tak boleh meledak
    assert it["shapes"] == []


# ------------------------------------------------------------ jaring pengaman

def test_jalur_kanvas_tidak_bergantung_pada_utas_latar(klien, lingkungan,
                                                       monkeypatch):
    """Utas latar DIMATIKAN total, kanvas tetap harus benar.

    Ini yang membedakan perbaikan sungguhan dari yang kebetulan lolos karena
    utasnya keburu selesai duluan di mesin uji yang cepat.
    """
    from app.session import Session

    monkeypatch.setattr(Session, "_isi_geometri_di_latar", lambda self: None)

    d, ip = _projek(lingkungan["roots"])
    masuk(klien, "paul", PW_PAUL)
    klien.post(f"/setsrc?path={d}")

    sess = _sesi_klien(klien)
    _jadikan_seperti_dari_cache(sess)

    from app.services import scanner
    r = klien.get("/label", params={"path": scanner.rp(sess.items[0])})
    assert r.status_code == 200
    assert "50" in r.text, "titik poligon tak sampai ke halaman"


def test_pastikan_geometri_punya_pemanggil_sungguhan():
    """`pastikan_geometri` pernah ditulis lengkap dengan docstring "WAJIB
    dipanggil" dan tidak dipanggil siapa pun selama tiga hari di produksi.

    Tes ini menjaga supaya jaring itu benar-benar terpasang, bukan sekadar
    tertulis. Yang dihitung hanya pemanggilan sungguhan, bukan penyebutan di
    komentar atau docstring.
    """
    import re
    akar = Path(__file__).resolve().parents[1] / "app"
    # Tanpa tanda kurung: jalur kanvas mengopernya ke asyncio.to_thread,
    # jadi namanya disebut tanpa langsung dipanggil di situ.
    pola = re.compile(r"\.pastikan_geometri(_item)?\b")
    pemanggil = []
    for p in akar.rglob("*.py"):
        teks = p.read_text(encoding="utf-8")
        # Buang docstring dan komentar supaya penyebutan di prosa tak dihitung.
        teks = re.sub(r'""".*?"""', "", teks, flags=re.S)
        teks = re.sub(r"#.*", "", teks)
        if pola.search(teks):
            pemanggil.append(p.name)
    assert pemanggil, (
        "tak ada satu pun pemanggil pastikan_geometri/_item di app/ -- "
        "jaringnya tertulis tapi tak terpasang, persis keadaan yang membuat "
        "kanvas 500 selama tiga hari")


# ------------------------------------------------- jalur massal (ekspor/versi)

@pytest.mark.parametrize("rute,kirim", [
    ("/ekspor", "get"),
    ("/api/versi/buat", "post"),
])
def test_jalur_penulis_label_menjamin_geometri_lebih_dulu(
        klien, lingkungan, monkeypatch, rute, kirim):
    """Ekspor dan pembuatan versi MENULIS berkas label dari `pts`.

    Tanpa jaminan ini keduanya menerima bentuk tanpa titik, dan akibatnya
    berbeda tetapi sama buruknya: ekspor melempar KeyError, sedangkan
    pembuatan versi MELEWATI bentuk itu tanpa bersuara (`if pts is None:
    continue`) sehingga versinya jadi dengan label kosong dan tak ada satu pun
    tanda bahwa anotasinya hilang.

    Diuji sebagai pemasangan, bukan hasil akhir: membangun versi sungguhan
    makan menit, dan yang ingin dijaga di sini memang cuma satu hal, yaitu
    jaringnya terpasang di jalur itu.
    """
    masuk(klien, "paul", PW_PAUL)
    # Di RUANG KERJA sendiri, bukan folder bersama: versi hanya boleh diurus
    # pemilik projek, dan folder bersama tak punya pemilik -- rutenya berhenti
    # di penjaga hak sebelum sampai ke jaring yang sedang diuji.
    ruang = Path(klien.get("/api/projek/daftar").json()["ruang"])
    d, ip = _projek(ruang)
    klien.post(f"/setsrc?path={d}")
    klien.post("/api/tugas/dataset", json={"gambar": [str(ip)]})

    from app.session import Session
    dipanggil = {"n": 0}
    asli = Session.pastikan_geometri

    def dicatat(self, settings):
        dipanggil["n"] += 1
        return asli(self, settings)

    monkeypatch.setattr(Session, "pastikan_geometri", dicatat)
    r = getattr(klien, kirim)(rute, params={"split": "8:1:1"})
    assert dipanggil["n"] >= 1, (
        f"{rute} mengambil sess.items tanpa memastikan geometrinya lebih "
        f"dulu (jawaban rute: {r.status_code})")


def test_splitting_sengaja_TIDAK_menunggu_geometri(klien, lingkungan,
                                                   monkeypatch):
    """Kebalikannya, dan ini ikut dijaga supaya tak 'dirapikan' nanti.

    Splitting membagi per GAMBAR dan tak membaca satu titik pun. Memasang
    jaminan geometri di situ cuma menambah tunggu 4,78 detik pada projek besar
    untuk hasil yang sama persis.
    """
    d, ip = _projek(lingkungan["roots"])
    masuk(klien, "paul", PW_PAUL)
    klien.post(f"/setsrc?path={d}")

    from app.session import Session
    dipanggil = {"n": 0}
    asli = Session.pastikan_geometri

    def dicatat(self, settings):
        dipanggil["n"] += 1
        return asli(self, settings)

    monkeypatch.setattr(Session, "pastikan_geometri", dicatat)
    klien.post("/api/split/jalankan")
    assert dipanggil["n"] == 0


def test_split_py_memang_tak_membaca_titik():
    """Dasar klaim tes di atas, diperiksa pada kodenya sendiri.

    Kalau suatu hari splitting mulai membaca geometri, tes ini gagal lebih
    dulu dan memaksa keputusannya ditinjau ulang -- bukan dibiarkan membagi
    dengan titik yang belum tentu ada.
    """
    sumber = (Path(__file__).resolve().parents[1]
              / "app" / "services" / "split.py").read_text(encoding="utf-8")
    assert "pts" not in sumber


# ------------------------------------------------------------------ thumbnail

def test_thumbnail_tidak_500_saat_geometri_belum_diisi(klien, lingkungan):
    """Gejalanya: buka projek, tab Dataset terbuka sendiri, semua kotak
    preview kosong.

    Thumbnail MENGGAMBAR anotasinya di atas gambar, jadi ia pembaca geometri
    juga -- dan jalur inilah yang paling cepat tiba sesudah projek dibuka,
    sebab satu halaman grid meminta puluhan thumbnail sekaligus. Terlewat saat
    kanvas diperbaiki, lalu muncul di produksi sebagai `KeyError: 'pts'` di
    render.py:271.

    Endpoint-nya hanya menangkap OSError, jadi KeyError lolos jadi 500 dan
    bukan 404 -- artinya kotaknya tak sekadar kosong, permintaannya gagal.
    """
    from app.services import scanner

    d, ip = _projek(lingkungan["roots"])
    masuk(klien, "paul", PW_PAUL)
    klien.post(f"/setsrc?path={d}")

    sess = _sesi_klien(klien)
    assert _jadikan_seperti_dari_cache(sess) == 2

    r = klien.get("/thumb", params={"path": scanner.rp(sess.items[0]), "s": 320})
    assert r.status_code == 200, f"thumbnail gagal: {r.status_code}"
    assert r.headers["content-type"] == "image/jpeg"
    assert len(r.content) > 200, "thumbnail kosong"


def test_thumbnail_tetap_benar_tanpa_utas_latar(klien, lingkungan, monkeypatch):
    from app.session import Session
    from app.services import scanner

    monkeypatch.setattr(Session, "_isi_geometri_di_latar", lambda self: None)

    d, ip = _projek(lingkungan["roots"])
    masuk(klien, "paul", PW_PAUL)
    klien.post(f"/setsrc?path={d}")
    sess = _sesi_klien(klien)
    _jadikan_seperti_dari_cache(sess)

    r = klien.get("/thumb", params={"path": scanner.rp(sess.items[0]), "s": 320})
    assert r.status_code == 200


# ------------------------------------------------------- daftar pembaca (ratchet)
#
# Komentar di session.py menulis: "Geometri dibaca dari 23 tempat di aplikasi
# ini, dan menambal satu per satu berarti cepat atau lambat ada yang terlewat".
# Itu persis yang terjadi: kanvas diperbaiki, thumbnail terlewat, dan
# gejalanya baru kelihatan di produksi.
#
# Daftar di bawah membuat kelalaian itu tidak bisa diam. Berkas BARU yang
# membaca `pts` menggagalkan tes ini, dan yang menambahkannya harus memilih
# satu dari tiga: jaminan per item, jaminan penuh, atau alasan kenapa tak
# perlu -- lalu menuliskannya di sini.

PEMBACA_GEOMETRI = {
    # Jalur per gambar, pakai pastikan_geometri_item: murah, tak boleh
    # menunggu seluruh projek.
    "app/services/render.py": "dijamin di routers/review.py (thumb) per item",
    "app/routers/annotate.py": "dijamin di halaman() per item",
    # Jalur massal, pakai pastikan_geometri: pekerjaannya memang bermenit-menit.
    "app/services/export.py": "dijamin di routers/datasets.py (ekspor)",
    "app/services/buatversi.py": "dijamin di routers/datasets.py (versi_buat)",
    # Tak perlu dijamin.
    "app/services/scanner.py": "ia sendiri yang membuat pts; selalu lengkap",
    "app/services/tugas.py": "_tata_dari_pose memakai scanner.scan segar",
}


def test_tak_ada_pembaca_geometri_baru_yang_tak_dijamin():
    import re
    akar = Path(__file__).resolve().parents[1]
    pola = re.compile(r'\["pts(_asli)?"\]|\.get\("pts(_asli)?"\)')
    ketemu = set()
    for p in (akar / "app").rglob("*.py"):
        teks = p.read_text(encoding="utf-8")
        teks = re.sub(r'""".*?"""', "", teks, flags=re.S)   # buang docstring
        teks = re.sub(r"#.*", "", teks)                      # buang komentar
        if pola.search(teks):
            ketemu.add(str(p.relative_to(akar)))
    ketemu.discard("app/session.py")        # pemilik mekanismenya sendiri

    baru = sorted(ketemu - set(PEMBACA_GEOMETRI))
    assert not baru, (
        "berkas ini membaca geometri bentuk tapi belum tercatat: "
        f"{baru}.\nPastikan jalurnya memanggil pastikan_geometri_item (per "
        "gambar) atau pastikan_geometri (massal), lalu catat di "
        "PEMBACA_GEOMETRI dengan alasannya. Bentuk tanpa `pts` TIDAK selalu "
        "meledak: buatversi melewatinya diam-diam dan hasilnya label kosong.")

    hilang = sorted(set(PEMBACA_GEOMETRI) - ketemu)
    assert not hilang, (
        f"tercatat sebagai pembaca geometri tapi sudah tidak membacanya: "
        f"{hilang}. Hapus dari PEMBACA_GEOMETRI supaya daftarnya tetap jujur.")
