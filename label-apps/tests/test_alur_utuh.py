"""Seluruh alur kerja ditelusuri sekali jalan, dari login sampai simpan.

Ditulis saat tujuh langkah pembenahan manajemen memori dan pemindaian
selesai di dev (lihat test_pindai_bersama, test_tag_cepat, test_indeks).
Perubahan itu menyentuh inti Session: hasil pindai kini dipakai BERSAMA
antar sesi, kuncinya ikut dibagi, dan beberapa peta turunan disimpan.

Suite yang ada menguji tiap bagian sendiri-sendiri. Yang belum ada: bukti
bahwa SATU ORANG bisa berjalan dari ujung ke ujung tanpa menemui jalan
buntu. Itu pertanyaan yang berbeda, dan jawabannya tak bisa disimpulkan
dari bagian-bagiannya.

Yang dijaga di sini bukan isi halamannya melainkan SAMBUNGANNYA: tiap
langkah menjawab, dan apa yang dihasilkan langkah sebelumnya benar-benar
terbaca langkah berikutnya.
"""
from __future__ import annotations

from conftest import buat_dataset, masuk
from tests.test_data import PW_PAUL

BENTUK = [{"label": "botol", "shape_type": "rectangle",
           "points": [[4, 4], [20, 20]], "text": "", "group_id": None,
           "flags": {}, "titipan": {}}]


def test_alur_dari_login_sampai_simpan(klien, lingkungan):
    """Satu orang, satu projek, dari awal sampai anotasinya tersimpan."""
    masuk(klien, "paul", PW_PAUL)

    # 1. Pilih projek -------------------------------------------------------
    r = klien.get("/pilih")
    assert r.status_code == 200

    d = buat_dataset(lingkungan["ruang"] / "alur", 6, 2)
    r = klien.post(f"/setsrc?path={d}").json()
    assert r["ok"] is True and r["n"] == 6, r

    # 2. Grid Dataset -------------------------------------------------------
    r = klien.get("/")
    assert r.status_code == 200
    assert r.text.count('class="card"') == 6, "grid tak menampilkan isinya"

    # 3. Papan Anotasi ------------------------------------------------------
    assert klien.get("/anotasi").status_code == 200

    # 4. Bagi tugas ---------------------------------------------------------
    assert klien.get("/bagi").status_code == 200
    gambar = [str(p) for p in sorted(d.glob("*.jpg"))]
    j = klien.post("/api/tugas/bagi",
                   json={"pelabel": "paul", "gambar": gambar}).json()
    assert j.get("ok") is not False, j
    tid = j.get("id")
    assert tid, j

    # 5. Rincian job --------------------------------------------------------
    r = klien.get(f"/tugas/{tid}")
    assert r.status_code == 200

    # 6. Kanvas labeler -----------------------------------------------------
    satu = gambar[0]
    r = klien.get(f"/label?path={satu}")
    assert r.status_code == 200

    # 7. Pindah gambar tanpa muat ulang halaman -----------------------------
    j = klien.get(f"/api/label-data?path={satu}").json()
    assert j["ok"] is True, j
    assert j["path"] and j["posisi"][1] == 6, j
    dasar = j.get("disunting") or 0

    # 8. Simpan, lalu angkanya ikut berubah ---------------------------------
    j = klien.post("/api/simpan", json={"path": satu, "shapes": BENTUK,
                                        "dasar": dasar}).json()
    assert j["ok"] is True, j
    assert j["n"] == 1

    # 9. Masuk dataset ------------------------------------------------------
    j = klien.post("/api/tugas/dataset", json={"gambar": [satu]}).json()
    assert j["ok"] is True and j["ditambah"] == 1, j

    # 10. Pindai ulang melihat keadaan terbaru ------------------------------
    assert klien.post("/rescan").json()["n"] == 6

    # 11. Halaman lanjutannya masih terbuka ---------------------------------
    for r_ in ("/unggah", "/latih", "/anotasi", "/"):
        assert klien.get(r_).status_code == 200, r_


def test_dua_akun_satu_projek_tak_saling_mengganggu(klien, aplikasi, lingkungan):
    """Pindai dipakai BERSAMA sejak langkah 2, jadi inilah yang paling pantas
    diragukan: apakah dua orang di projek yang sama masih saling bebas.

    Yang diperiksa dua hal sekaligus. Pertama, orang kedua melihat apa yang
    ditulis orang pertama (memang satu daftar). Kedua, keduanya tetap punya
    sesi sendiri: yang satu berpindah projek tidak menyeret yang lain.
    """
    from conftest import klien_baru
    from tests.test_data import PW_ANGGI

    # Dataset BERSAMA, bukan ruang pribadi salah satu akun: projek di
    # _unggahan/<akun>/ memang hanya bisa dibuka pemiliknya, dan itu aturan
    # izin yang benar, bukan hal yang perlu diakali uji ini.
    d = buat_dataset(lingkungan["roots"] / "berdua", 4, 0)
    masuk(klien, "paul", PW_PAUL)
    assert klien.post(f"/setsrc?path={d}").json()["ok"] is True

    k2 = klien_baru(aplikasi, "anggi", PW_ANGGI)
    assert k2.post(f"/setsrc?path={d}").json()["ok"] is True

    # Orang pertama menyimpan; orang kedua melihatnya.
    satu = str(sorted(d.glob("*.jpg"))[0])
    assert klien.post("/api/simpan",
                      json={"path": satu, "shapes": BENTUK}).json()["ok"]
    j = k2.get(f"/api/label-data?path={satu}").json()
    assert j["ok"] is True and len(j["shapes"]) == 1, \
        "orang kedua tak melihat tulisan orang pertama"

    # Orang pertama pindah projek; orang kedua tetap di projeknya.
    lain = buat_dataset(lingkungan["roots"] / "berdua-lain", 2, 0)
    assert klien.post(f"/setsrc?path={lain}").json()["n"] == 2
    j = k2.get(f"/api/label-data?path={satu}").json()
    assert j["ok"] is True, "sesi kedua ikut terseret pindah projek"


def test_projek_kedua_dibuka_tanpa_memindai_ulang(klien, lingkungan, monkeypatch):
    """Janji langkah 2 dan 3, diuji lewat HTTP bukan lewat objeknya."""
    from app.services import scanner
    from conftest import klien_baru  # noqa: F401  (dipakai lewat aplikasi)

    d = buat_dataset(lingkungan["ruang"] / "sekali", 5, 0)
    masuk(klien, "paul", PW_PAUL)
    assert klien.post(f"/setsrc?path={d}").json()["n"] == 5

    n = []
    asli = scanner.scan
    monkeypatch.setattr(scanner, "scan",
                        lambda *a, **k: n.append(1) or asli(*a, **k))

    # Membuka projek yang SAMA lagi tak boleh memindai apa pun.
    assert klien.post(f"/setsrc?path={d}").json()["n"] == 5
    assert n == [], "projek yang sudah dimuat dipindai ulang"

    # Tetapi /rescan tetap memindai: itu memang gunanya.
    assert klien.post("/rescan").json()["n"] == 5
    assert len(n) == 1, "rescan wajib memindai"
