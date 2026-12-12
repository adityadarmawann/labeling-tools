"""
Dua pembuatan versi yang dimulai berdekatan tidak boleh mendarat di folder
yang sama.

LATAR BELAKANG

Di projek coca-cola, enam klik "Buat versi" masuk dalam rentang satu menit.
Penjaganya memeriksa `kemajuan(user)["jalan"]`, tapi tanda itu baru dipasang
30-40 detik kemudian, sesudah bahan dimuat dan splitnya dihitung -- jadi
keenamnya lolos. `versi.nomor_berikut` membaca .versi/v*.json yang baru ada
SESUDAH pekerjaan selesai, jadi keenamnya juga mendapat nomor 1. Tiga di
antaranya kebagian giliran (SERENTAK=3) dan menulis ke .versi/v1 bersamaan,
sementara `jalankan()` dibuka dengan buang_hasil -- yang belakangan menghapus
hasil yang sedang ditulis yang terdahulu.

Akibatnya di disk: data.yaml hilang, 37.749 gambar train vs 37.771 label, dan
2,4 GB tersisa dari 15,9 GB yang tercatat. Tanpa data.yaml, halaman Training
tidak menganggap versinya siap dan panel detail tidak punya contoh gambar.
"""
import shutil
import threading
import time
from pathlib import Path

from app.services import buatversi


def _ds(tmp_path):
    d = tmp_path / "projek"
    (d / ".versi").mkdir(parents=True)
    return d


def test_pesan_nomor_tidak_pernah_memberi_nomor_sama(tmp_path):
    ds = _ds(tmp_path)
    try:
        a = buatversi.pesan_nomor(ds, 1)
        b = buatversi.pesan_nomor(ds, 1)
        c = buatversi.pesan_nomor(ds, 1)
        assert sorted([a, b, c]) == [1, 2, 3]
        for n in (a, b, c):
            assert buatversi.dir_versi(ds, n).is_dir()
    finally:
        for n in (1, 2, 3):
            buatversi.lepas_nomor(ds, n)


def test_pesan_nomor_serentak_dari_banyak_utas(tmp_path):
    """Enam utas sekaligus, seperti enam klik yang datang bersamaan."""
    ds = _ds(tmp_path)
    hasil, galat = [], []

    def ambil():
        try:
            hasil.append(buatversi.pesan_nomor(ds, 1))
        except Exception as e:                     # noqa: BLE001
            galat.append(e)

    utas = [threading.Thread(target=ambil) for _ in range(6)]
    try:
        for u in utas:
            u.start()
        for u in utas:
            u.join()
        assert not galat, galat
        assert sorted(hasil) == [1, 2, 3, 4, 5, 6]
        assert len(set(hasil)) == 6
    finally:
        for n in hasil:
            buatversi.lepas_nomor(ds, n)


def test_nomor_dilepas_boleh_dipakai_ulang(tmp_path):
    """Pekerjaan yang gagal melepas pesanannya, dan nomornya tidak hangus."""
    ds = _ds(tmp_path)
    n = buatversi.pesan_nomor(ds, 1)
    assert n == 1
    buatversi.buang_hasil(ds, n)        # seperti penangan galat di rutenya
    buatversi.lepas_nomor(ds, n)
    try:
        assert buatversi.pesan_nomor(ds, 1) == 1
    finally:
        buatversi.lepas_nomor(ds, 1)


def test_nomor_yang_sudah_jadi_versi_tidak_dipakai_ulang(tmp_path):
    """vN.json yang sudah ada berarti nomornya milik versi jadi."""
    ds = _ds(tmp_path)
    (ds / ".versi" / "v1.json").write_text("{}")
    buatversi.dir_versi(ds, 1).mkdir(parents=True)
    (buatversi.dir_versi(ds, 1) / "data.yaml").write_text("names: []")
    try:
        assert buatversi.pesan_nomor(ds, 1) == 2
        # Folder v1 yang sudah jadi TIDAK boleh tersentuh.
        assert (buatversi.dir_versi(ds, 1) / "data.yaml").exists()
    finally:
        buatversi.lepas_nomor(ds, 2)


def test_sisa_pekerjaan_mati_dipakai_ulang(tmp_path):
    """Folder tanpa vN.json = sisa pekerjaan yang mati; nomornya boleh ulang.

    Kalau tidak, nomornya hangus selamanya dan sampahnya menetap di disk tiap
    kali servernya direstart di tengah pembuatan versi.
    """
    ds = _ds(tmp_path)
    d = buatversi.dir_versi(ds, 1)
    (d / "train" / "images").mkdir(parents=True)
    (d / "train" / "images" / "sisa.jpg").write_bytes(b"x")
    try:
        assert buatversi.pesan_nomor(ds, 1) == 1
        assert not (d / "train").exists()      # sisanya dibersihkan
    finally:
        buatversi.lepas_nomor(ds, 1)


def test_mulai_sekali_menolak_klik_kedua(tmp_path):
    buatversi.bersihkan_maju("uji-akun")
    try:
        assert buatversi.mulai_sekali("uji-akun") is True
        assert buatversi.mulai_sekali("uji-akun") is False
        assert buatversi.kemajuan("uji-akun")["jalan"] is True
        buatversi.catat_maju("uji-akun", jalan=False, selesai=True)
        # Sesudah beres, klik berikutnya boleh -- dan sisa "selesai" dari
        # pembuatan sebelumnya tidak boleh terbawa, karena panel kemajuan akan
        # melaporkan pekerjaan baru sebagai sudah selesai.
        assert buatversi.mulai_sekali("uji-akun") is True
        assert "selesai" not in buatversi.kemajuan("uji-akun")
    finally:
        buatversi.bersihkan_maju("uji-akun")


def test_pekerjaan_dipesan_tidak_menghapus_foldernya(tmp_path):
    """dipesan=True: jalankan() tidak boleh membuka dengan buang_hasil.

    Itu persis langkah yang membuat tiga pekerjaan serentak saling merusak.
    """
    ds = _ds(tmp_path)
    n = buatversi.pesan_nomor(ds, 1)
    penanda = buatversi.dir_versi(ds, n) / "penanda.txt"
    penanda.write_text("milik pekerjaan ini")
    job = buatversi.Pekerjaan(ds, n, [], {}, {}, {}, kunci="uji",
                              dipesan=True)
    job.jalankan()
    assert penanda.exists(), "folder yang sudah dipesan ikut terhapus"
    # Sebaliknya, tanpa pesanan perilaku lamanya dipertahankan: foldernya
    # dibersihkan supaya pengulangan tidak bercampur sisa yang lama.
    job2 = buatversi.Pekerjaan(ds, n, [], {}, {}, {}, kunci="uji")
    job2.jalankan()
    assert not penanda.exists()
    buatversi.lepas_nomor(ds, n)


def test_isi_versi_mengaku_rusak_kalau_data_yaml_hilang(tmp_path):
    """Versi yang hasilnya tidak lengkap tidak boleh tampil seperti normal."""
    ds = _ds(tmp_path)
    d = buatversi.dir_versi(ds, 1)
    (d / "train" / "images").mkdir(parents=True)
    (d / "train" / "images" / "a.jpg").write_bytes(b"x")
    assert buatversi.isi_versi(ds, 1) == {"rusak": True}
    # Versi lama yang memang tak pernah punya berkas hasil: bukan rusak.
    assert buatversi.isi_versi(ds, 9) == {}


# --------------------------------------------------------------- sisi tombol
#
# Separuh penyebabnya ada di peramban: tombol "Buat versi" tidak berubah
# sedikit pun selama 30-40 detik permintaan persiapan, jadi tampak tidak
# berfungsi dan orang menekannya berkali-kali. Penjaga sisi server menolak
# klik kedua, tapi tombol yang diam tetap salah: orang tidak boleh harus
# menebak apakah kliknya masuk.

def test_tombol_buat_versi_langsung_memberi_tanggapan():
    js = Path("app/static/versi.js").read_text(encoding="utf-8")
    blok = js.split("el('wz-buat').onclick")[1].split("function pantauKerja")[0]
    # Tombolnya mati dan panel kemajuan dibuka SEBELUM fetch ditunggu.
    i_mati = blok.index("tombol.disabled = true")
    i_panel = blok.index("el('wz-kerja').hidden = false")
    i_fetch = blok.index("await fetch(")
    assert i_mati < i_fetch, "tombol baru mati sesudah jawabannya datang"
    assert i_panel < i_fetch, "panel kemajuan baru muncul sesudah jawabannya datang"
    # Klik kedua di jendela yang sama tidak mengirim permintaan lagi.
    assert "if (tombol.disabled) return;" in blok
    # Kalau permintaannya ditolak, wizardnya kembali bisa dipakai -- panel
    # kemajuan yang menetap tanpa pekerjaan lebih buruk daripada tombol diam.
    assert "siap();" in blok


# ----------------------------------------------------------- lewat rutenya
def test_rute_menolak_klik_kedua_seketika(klien, lingkungan):
    """Penjaga di /api/versi/mulai menolak sebelum menyentuh persiapan.

    Diuji dengan menandai akunnya sedang berjalan lebih dulu: itu keadaan yang
    sama dengan klik kedua yang datang selagi klik pertama masih menyiapkan.
    Penolakannya harus TIDAK menghapus tanda yang sedang dipegang pekerjaan
    yang berjalan -- kalau terhapus, klik ketiga lolos lagi.
    """
    from tests.test_versi_buat import PW_PAUL, _ds, _mulai, masuk
    masuk(klien, "paul", PW_PAUL)
    _ds(klien, n_botol=4, n_kaleng=2, n_negatif=2)
    buatversi.bersihkan_maju("paul")
    assert buatversi.mulai_sekali("paul") is True
    try:
        r = _mulai(klien)
        assert r["ok"] is False
        assert "berjalan" in r["error"]
        assert buatversi.kemajuan("paul").get("jalan") is True
    finally:
        buatversi.bersihkan_maju("paul")


def test_rute_melepas_tanda_kalau_persiapan_gagal(klien, lingkungan):
    """Penolakan di tengah persiapan tidak boleh meninggalkan tanda "jalan".

    Kalau ditinggalkan, akun itu tidak bisa membuat versi lagi sampai
    servernya direstart -- penjaga yang justru menghalangi pemakainya.
    Dipicu dengan tidak membuka dataset apa pun: itu jalan keluar lebih awal
    yang pasti, bukan yang bergantung pada isi dataset uji.
    """
    from tests.test_versi_buat import PW_PAUL, _mulai, masuk
    masuk(klien, "paul", PW_PAUL)
    buatversi.bersihkan_maju("paul")
    r = _mulai(klien)
    assert r["ok"] is False
    assert not buatversi.kemajuan("paul").get("jalan"), (
        "tanda 'jalan' tertinggal sesudah permintaan ditolak")
    # Dan karena tandanya lepas, permintaan berikutnya tidak ikut terhalang.
    assert buatversi.mulai_sekali("paul") is True
    buatversi.bersihkan_maju("paul")


# ------------------------------------------------- halaman Training mengaku
def test_bahan_latih_menyebut_alasan_versi_tak_siap(klien, lingkungan):
    """Versi yang tersaring dari pemilih sumber harus membawa alasannya.

    Tanpa ini, halaman Training berkata "Buat versi lebih dulu di halaman
    Versi" pada projek yang jelas-jelas sudah punya v1 -- dan orang membuat
    versi kedua yang gagal dengan cara yang sama.
    """
    from tests.test_versi_buat import PW_PAUL, _ds, _mulai, masuk
    masuk(klien, "paul", PW_PAUL)
    d = _ds(klien, n_botol=6, n_kaleng=3, n_negatif=3)
    klien.post(f"/setsrc?path={d}")
    buatversi.bersihkan_maju("paul")
    r = _mulai(klien)
    assert r["ok"], r
    nomor = r["nomor"]
    for _ in range(600):
        k = buatversi.kemajuan("paul")
        if k.get("selesai") or k.get("galat"):
            break
        time.sleep(0.1)
    assert buatversi.kemajuan("paul").get("selesai"), buatversi.kemajuan("paul")

    bahan = klien.get("/api/latih/bahan").json()
    v = [x for x in bahan["versi"] if x["nomor"] == nomor][0]
    assert v["siap"] is True and v["alasan"] == ""

    # Rusakkan seperti kerusakan nyata: data.yaml hilang, isinya tetap ada.
    (buatversi.dir_versi(d, nomor) / "data.yaml").unlink()
    v = [x for x in klien.get("/api/latih/bahan").json()["versi"]
         if x["nomor"] == nomor][0]
    assert v["siap"] is False
    assert "terputus" in v["alasan"], v["alasan"]

    # Versi lama yang memang tak punya berkas hasil dibedakan dari yang rusak.
    shutil.rmtree(buatversi.dir_versi(d, nomor))
    v = [x for x in klien.get("/api/latih/bahan").json()["versi"]
         if x["nomor"] == nomor][0]
    assert "membekukan pembagian" in v["alasan"], v["alasan"]


def test_pemilih_sumber_menyebut_versi_yang_ada():
    js = Path("app/static/latih.js").read_text(encoding="utf-8")
    blok = js.split("const siap = BAHAN.versi.filter")[1][:1400]
    assert "v.alasan" in blok, "alasan dari server tidak dipakai"
    assert "tidak ada yang bisa dilatih" in blok
