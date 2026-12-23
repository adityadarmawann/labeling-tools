"""
Uji PERKAKAS halaman labeler klip (/aksi/labeli) -- yang dibawa dari kanvas
gambar supaya orang yang berpindah projek tidak belajar dua alat.

Yang dijaga di sini bukan pelabelannya (itu test_aksi_label), melainkan
kelengkapan halamannya: akun + panduan, tong sampah dengan haknya sendiri,
urungkan/ulangi, menu View, dok zoom, dan garis bantu silang.

Satu alasan kenapa ini diuji sama sekali: tiga potong ini (akun, panduan,
tong sampah) pernah cuma ada di kanvas gambar, dan halaman klip terasa
setengah jadi justru karena perkakas kecil inilah yang hilang.
"""
from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import quote

from app.services import klip_scan, klip_tag, tugas
from tests.conftest import PW_ANGGI, PW_PAUL, klien_baru, masuk
from tests.test_aksi_label import _buat_video_aksi, _klip

REL = "klip/b1/shoot_a_0001.mp4"


def _halaman(klien, ds: str, rel: str = REL) -> str:
    r = klien.get(f"/aksi/labeli?ds={quote(ds)}&klip={quote(rel)}")
    assert r.status_code == 200, r.status_code
    return r.text


# ======================================================== perkakas kepala
def test_kepala_punya_akun_panduan_dan_riwayat(klien, lingkungan):
    """Akun, panduan, urungkan/ulangi, View: paritas dengan kanvas gambar."""
    masuk(klien, "paul", PW_PAUL)
    _buat_video_aksi(klien, "akl-kepala", kelas=("shoot",))
    _klip(lingkungan["ruang"] / "akl-kepala", REL)
    html = _halaman(klien, "akl-kepala")

    # Akun dibawa dari _akun.html yang sama dengan kepala biasa, bukan disalin:
    # kalau disalin, avatar/tema/Kelola akun cepat atau lambat lepas sinkron.
    assert 'id="akun-tombol"' in html and 'id="akun-menu"' in html
    # Panduan duduk DI DALAM menu akun, sama seperti halaman lain.
    assert 'id="btn-panduan"' in html, "Panduan tak ada di menu akun"
    assert 'id="panduan"' in html, "dialog panduannya tak ikut dirender"
    assert "_panduan_klip_labeli" not in html, "nama berkas partial bocor ke halaman"
    assert "Memotong frame" in html, "isi panduannya tak ikut dirender"

    assert 'id="akl-undo"' in html and 'id="akl-redo"' in html
    assert 'id="menu-view"' in html and 'id="v-silang"' in html


def test_dok_bawah_dan_garis_silang_ada(klien, lingkungan):
    """Zoom, koordinat, keadaan, dan garis bantu -- dok yang sama dengan kanvas.

    Dok memakai kelas .lab-dok milik label.css: satu bentuk, satu tempat, jadi
    memperbaiki yang satu memperbaiki keduanya."""
    masuk(klien, "paul", PW_PAUL)
    _buat_video_aksi(klien, "akl-dok", kelas=("shoot",))
    _klip(lingkungan["ruang"] / "akl-dok", REL)
    html = _halaman(klien, "akl-dok")

    assert 'class="lab-dok"' in html
    for id_ in ("akl-zout", "akl-zin", "akl-fit", "akl-zoom", "akl-koord",
                "akl-keadaan", "akl-silang"):
        assert f'id="{id_}"' in html, f"{id_} tak ada di dok"
    # Dok harus berada DI DALAM pembungkus panggung, bukan di kolom tengah:
    # di kolom tengah ia mengambang tepat di atas baris label klipnya.
    assert html.index('class="akl-area"') < html.index('class="lab-dok"')
    assert html.index('class="lab-dok"') < html.index('class="akl-kaki"')


def test_garis_silang_tak_menghalangi_apa_pun():
    """Lapisan di atas video wajib tembus tarikan.

    Kalau tidak, ia menelan klik yang dimaksudkan untuk kontrol pemutar dan
    untuk menggambar kotak potong -- dan gejalanya ("tombol putar tak bisa
    ditekan") tak pernah menunjuk ke garis bantu."""
    css = (Path(__file__).resolve().parents[1] / "app" / "static"
           / "aksi_labeli.css").read_text()
    blok = css.split(".akl-silang {", 1)[1].split("}", 1)[0]
    assert "pointer-events: none" in blok


# =========================================================== tong sampah
def test_tong_sampah_cuma_untuk_pemilik_atau_editor(klien, aplikasi, lingkungan):
    """Pelabel tidak melihat tombolnya, dan rutenya menolaknya juga.

    Dua-duanya diuji: tombol yang disembunyikan tanpa rute yang menolak cuma
    menyembunyikan pintu yang masih terbuka."""
    masuk(klien, "paul", PW_PAUL)
    _buat_video_aksi(klien, "akl-buang-hak", kelas=("shoot",))
    proj = lingkungan["ruang"] / "akl-buang-hak"
    _klip(proj, REL)
    tugas.undang(proj, "paul", "anggi", peran="pelabel", akses="semua")

    assert 'id="akl-buang"' in _halaman(klien, "akl-buang-hak")

    anggi = klien_baru(aplikasi, "anggi", PW_ANGGI)
    assert 'id="akl-buang"' not in _halaman(anggi, "paul/akl-buang-hak")
    r = anggi.post("/api/aksi/hapus-klip",
                   params={"ds": "paul/akl-buang-hak", "klip": REL}).json()
    assert not r["ok"], r
    assert (proj / REL).is_file(), "klipnya ikut hilang padahal ditolak"


def test_buang_klip_pindah_ke_keranjang_bukan_dihapus(klien, lingkungan):
    """Berkasnya dipindah, tak pernah dihapus: klip yang terlanjur dibuang
    masih bisa dipulihkan, sama seperti gambar di _sampah-gambar."""
    masuk(klien, "paul", PW_PAUL)
    _buat_video_aksi(klien, "akl-buang", kelas=("shoot",))
    proj = lingkungan["ruang"] / "akl-buang"
    _klip(proj, REL)
    klip_tag.set_label(proj, REL, "shoot", batch="b1")

    r = klien.post("/api/aksi/hapus-klip",
                   params={"ds": "akl-buang", "klip": REL}).json()
    assert r["ok"] and r["dibuang"] == 1, r
    assert not (proj / REL).exists(), "berkasnya masih di tempat lama"
    sampah = list((proj / "klip" / ".sampah").rglob("*.mp4"))
    assert len(sampah) == 1, sampah

    # Keranjangnya berawalan titik, jadi klip itu hilang dari kisi seketika.
    assert REL not in klip_scan.pindai(proj)["semua"]
    # Catatan sidecar-nya ikut dirapikan, tak menunjuk klip yang sudah pindah.
    assert REL not in klip_tag.baca(proj)["klip"]


def test_buang_klip_yang_sudah_di_dataset_ditolak(klien, lingkungan):
    """Klip yang sudah masuk dataset tak boleh lenyap dari bawah kaki versi
    yang sedang dibangun; ia harus dikeluarkan dari dataset lebih dulu."""
    masuk(klien, "paul", PW_PAUL)
    _buat_video_aksi(klien, "akl-buang-ds", kelas=("shoot",))
    proj = lingkungan["ruang"] / "akl-buang-ds"
    _klip(proj, REL)
    klip_tag.set_label(proj, REL, "shoot", batch="b1")
    masuk_r = klien.post("/api/aksi/dataset", params={"ds": "akl-buang-ds"},
                         json={"klip": [REL]}).json()
    assert masuk_r["ok"], masuk_r

    r = klien.post("/api/aksi/hapus-klip",
                   params={"ds": "akl-buang-ds", "klip": REL}).json()
    assert not r["ok"], r
    assert "dataset" in r["error"]
    assert (proj / REL).is_file()


# ======================================================= urungkan/ulangi
def test_riwayat_memakai_jalan_tulis_yang_sama():
    """Urungkan menulis lewat terapkanLabel/terapkanCrop, bukan jalannya
    sendiri.

    Kalau ia menulis sendiri, cepat atau lambat yang satu memperbarui hitungan
    "sekian dari sekian klip berlabel" dan yang lain lupa -- dan angka di kaki
    halaman diam-diam melenceng dari kenyataan."""
    js = (Path(__file__).resolve().parents[1] / "app" / "static"
          / "aksi_labeli.js").read_text()
    blok = js.split("async function pakaiLangkah", 1)[1].split("\n}", 1)[0]
    assert "terapkanLabel" in blok and "terapkanCrop" in blok
    assert "catatLangkah" not in blok, "urungkan mencatat dirinya sendiri"
    # Melangkah baru sesudah mengurungkan membuang cabang yang di depan.
    assert "riwayat.tumpuk.length = riwayat.pos;" in js


# ================================================= jejak siapa & kapan
def test_jejak_pelabel_ikut_mati_bersama_labelnya(tmp_path):
    """Siapa & kapan adalah jejak KEPUTUSAN pelabelan, bukan metadata berkas.

    Klip yang labelnya dihapus harus kembali bersih seperti belum pernah
    disentuh; kalau tidak, berkas pendampingnya menyimpan baris "oleh siapa"
    selamanya untuk keputusan yang sudah tak ada, dan klip belum-dilabeli jadi
    punya pemilik."""
    klip_tag.set_label(tmp_path, REL, "shoot", batch="b1", oleh="anggi")
    rec = klip_tag.baca(tmp_path)["klip"][REL]
    assert rec["oleh"] == "anggi" and rec["pada"] > 0

    klip_tag.set_label(tmp_path, REL, "", oleh="anggi")
    sisa = klip_tag.baca(tmp_path)["klip"].get(REL) or {}
    assert "oleh" not in sisa and "pada" not in sisa
    assert sisa.get("batch") == "b1", "batch ikut hilang; ia metadata asal klip"


def test_jejak_sampai_ke_halaman_lewat_muatan_yang_sama(klien, lingkungan):
    """Satu permintaan cukup: labelnya DAN jejaknya datang bersama.

    Kalau jejaknya butuh permintaan kedua, kepala halaman akan menyebut
    pelabel sebelumnya sampai halaman dimuat ulang."""
    masuk(klien, "paul", PW_PAUL)
    _buat_video_aksi(klien, "akl-jejak", kelas=("shoot",))
    _klip(lingkungan["ruang"] / "akl-jejak", REL)

    r = klien.post("/api/aksi/label",
                   params={"ds": "akl-jejak", "klip": REL, "label": "shoot"}).json()
    assert r["ok"] and r["oleh"] == "paul" and r["pada"] > 0, r

    ket = klien.get("/api/aksi/keterangan?ds=akl-jejak&per=6").json()
    satu = [k for k in ket["klips"] if k["rel"] == REL][0]
    assert satu["oleh"] == "paul" and satu["pada"] > 0


def test_kepala_punya_ukuran_lompat_dan_samakan(klien, lingkungan):
    """Tiga potong terakhir dari paritas kanvas gambar: ukuran berkas, nomor
    urut yang bisa diketik, dan Gandakan (di sini: samakan dengan klip
    sebelumnya)."""
    masuk(klien, "paul", PW_PAUL)
    _buat_video_aksi(klien, "akl-kepala2", kelas=("shoot",))
    _klip(lingkungan["ruang"] / "akl-kepala2", REL)
    html = _halaman(klien, "akl-kepala2")
    for id_ in ("akl-ukuran", "akl-jejak", "akl-pos-ke", "akl-sama"):
        assert f'id="{id_}"' in html, f"{id_} tak ada di kepala"
    # Nomornya harus bisa dicapai papan ketik, bukan cuma tetikus.
    assert 'id="akl-pos" role="button" tabindex="0"' in html


# ============================================== layar sempit & keadaan View
def _css() -> str:
    return (Path(__file__).resolve().parents[1] / "app" / "static"
            / "aksi_labeli.css").read_text()


def test_panggung_dibatasi_lebar_bukan_cuma_tinggi():
    """Bingkai klip harus muat di KOLOMNYA, bukan cuma di tinggi jendela.

    Dengan batas tinggi saja, klip 1:1 jadi 558 piksel lebar di kolom 390
    piksel: sisi kanannya terpotong dan orang harus menggeser panggung untuk
    melihat bagian klip yang sedang ia labeli."""
    blok = _css().split(".akl-bingkai {", 1)[1].split("}", 1)[0]
    assert "min(100%" in blok, blok
    # --zoom tetap mengalikan hasilnya, jadi zoom masih bisa melewati kolom
    # (lalu digulir) alih-alih mentok di 100%.
    assert "var(--zoom" in blok


def test_layar_sempit_memangkas_kepala():
    """Di 390 piksel kepala halaman harus dua baris, bukan tiga.

    Semua yang dilepas punya jalan lain: nama projek di panah kembali, kata
    "View" di ikon matanya, nama akun di dalam menunya."""
    sempit = _css().split("@media (max-width: 620px)", 1)[1]
    for aturan in (".lab-projek", "#view-tombol span", ".whoami-nama",
                   ".lab-jejak"):
        assert aturan in sempit, f"{aturan} tak dilepas di layar sempit"


def test_semua_panel_mati_tak_meninggalkan_kolom_kosong():
    """Mematikan panel terakhir harus ikut menutup kolom sisinya.

    Kalau tidak, tinggal satu kolom kosong selebar 280 piksel yang tak bisa
    ditutup dari mana pun, dan panel terakhir yang aktif tetap terlihat
    padahal tombol relnya sudah tak ada."""
    js = (Path(__file__).resolve().parents[1] / "app" / "static"
          / "aksi_labeli.js").read_text()
    blok = js.split("function pakaiView()", 1)[1].split("\n}", 1)[0]
    assert "sisi.hidden = !hidup.length" in blok
    assert "removeAttribute('data-aktif')" in blok
    # Kotak potong tetap terlihat selama menggambar, walau penandanya dimatikan.
    assert "!view.kotak && !cropOn" in blok


def test_tombol_kotak_potong_menyebut_yang_digerakkannya():
    """"+" dan "−" telanjang terbaca sebagai tambah dan hapus, bukan ukuran.

    Keduanya duduk di panel yang penuh daftar kelas, tempat tombol "+" memang
    biasanya menambah sesuatu. Tombolnya sekarang harus menyebut bendanya,
    yaitu kotak potongnya, dan bukan isi atau tampilan."""
    html = (Path(__file__).resolve().parents[1] / "app" / "templates"
            / "aksi_labeli.html").read_text()
    blok = html.split('id="pan-crop"', 1)[1].split('id="pan-setelan"', 1)[0]
    assert 'id="akl-crop-kecil"' in blok
    assert 'id="akl-crop-besar"' in blok
    assert '_("Perkecil kotak")' in blok
    assert '_("Perbesar kotak")' in blok
    # Glyph telanjang sebagai SATU-SATUNYA isi tombol: itu yang dikeluhkan.
    assert ">+<" not in blok
    assert ">−<" not in blok


def test_pintasan_zoom_sama_dengan_kanvas_gambar():
    """+ dan − telanjang harus zoom tampilan, persis seperti kanvas gambar.

    Dulu keduanya mengubah kotak potong, sementara zoom tampilan duduk di
    Ctrl dan + yang justru diambil peramban untuk zoom halamannya sendiri:
    jadi tangan yang sudah hafal kanvas gambar menekan + lalu mendapat
    akibat yang sama sekali lain, dan zoom halaman ini tak punya pintasan
    yang benar-benar sampai."""
    js = (Path(__file__).resolve().parents[1] / "app" / "static"
          / "aksi_labeli.js").read_text()
    blok = js.split("document.addEventListener('keydown'", 1)[1]
    # Ctrl tidak lagi memperebutkan +, -, dan F dengan peramban.
    ctrl = blok.split("if (e.ctrlKey || e.metaKey || e.altKey) return;", 1)[0]
    assert "pakaiZoom" not in ctrl, ctrl
    telanjang = blok.split("if (e.ctrlKey || e.metaKey || e.altKey) return;", 1)[1]
    assert "if (e.key === '+' || e.key === '=') { pakaiZoom" in telanjang
    assert "if (e.key === '-') { pakaiZoom" in telanjang
    # Kotak potong pindah ke kurung siku, dan arahnya ikut arah kurungnya.
    assert "if (e.key === ']') { zoomCrop(1 / 0.88)" in telanjang
    assert "if (e.key === '[') { zoomCrop(0.88)" in telanjang


def test_kepala_labeler_tak_menandai_keadaan_dataset():
    """Penanda "di dataset" tak boleh ada di kepala labeler klip.

    Penanda yang datang dan pergi per klip menggeser penunjuk urutan di
    sebelahnya, jadi panah "berikutnya" pindah dari bawah kursor orang justru
    saat ia sedang menyusuri klip satu per satu. Keadaan itu tetap ada di
    tempat yang memang memakainya: penyaring dan lencana di kisi klip."""
    html = (Path(__file__).resolve().parents[1] / "app" / "templates"
            / "aksi_labeli.html").read_text()
    js = (Path(__file__).resolve().parents[1] / "app" / "static"
          / "aksi_labeli.js").read_text()
    assert 'id="akl-dataset"' not in html
    assert "akl-dataset" not in js
    # Kisi klip tetap memilah sudah dan belum masuk dataset.
    kisi = (Path(__file__).resolve().parents[1] / "app" / "static"
            / "aksi.js").read_text()
    assert "it.di_dataset" in kisi


def test_kolom_identitas_dipaku_supaya_nomor_tak_bergeser():
    """Penunjuk "2 / 172" harus diam di tempat saat klip berganti.

    Lebar kolom identitas mengikuti panjang nama berkasnya, dan nama klip
    panjangnya jauh berbeda satu sama lain. Tanpa lebar yang dipaku, tombol
    panah bergeser beberapa puluh piksel setiap kali klip berganti."""
    judul = _css().split(".akl .lab-judul {", 1)[1].split("}", 1)[0]
    assert "flex: 0 0" in judul, judul
    # Yang mengalah di dalam kolom itu namanya, bukan ukuran atau jejaknya.
    berkas = _css().split(".akl .lab-berkas {", 1)[1].split("}", 1)[0]
    assert "flex: 0 1 auto" in berkas
    assert "max-width: none" in berkas
